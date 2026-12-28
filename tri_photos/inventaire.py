"""
inventaire — Étape 1 (LECTURE SEULE) du tri photo : inventaire complet -> SQLite.

Ne modifie, ne déplace, ne renomme AUCUN fichier source. Tout atterrit dans une base
SQLite (un seul fichier, interrogeable, reprenable) qui sert d'entrée à la classification.

    python trier.py scan  D:\\Photos E:\\VieuxDisque
    python trier.py scan  F:\\          (un autre disque, plus tard)
    python trier.py rapport

Le scan est reprenable : relancé, il ne refait que les fichiers nouveaux ou modifiés
(taille ou mtime différents) et retente les échecs. Ctrl+C sans risque.
Plusieurs disques peuvent être scannés en plusieurs fois dans la même base.

Fichiers OneDrive « disponibles en ligne uniquement » : répertoriés mais NON ouverts
(sinon Windows les télécharge tous). Rendez-les disponibles hors connexion pour les inclure.

Prérequis : Python 3.10+ (3.12+ conseillé sous Windows), exiftool >= 12.58 dans le PATH.
  Windows : `winget install OliverBetz.ExifTool`, ou exiftool.org en renommant
            "exiftool(-k).exe" en "exiftool.exe".
"""

import os
import re
import sys
import json
import stat
import time
import queue
import shutil
import sqlite3
import hashlib
import argparse
import threading
import subprocess
import tempfile
import platform
from collections import Counter, defaultdict
from datetime import datetime, timezone

from . import socle as _S_
from . import chemins as P
from . import volumes as V
from . import socle as S

IS_NT = os.name == "nt"

# ----------------------------------------------------------------------------- règles

SKIP_DIRS = {"$recycle.bin", "system volume information", "@eadir", ".thumbnails",
             ".trash", ".trashes", ".git", "node_modules", ".spotlight-v100", ".fseventsd",
             ".en_cours",     # copies temporaires (non vérifiées) de « telephone copier »
             "$sysreset"}     # journaux de réinitialisation de Windows (jamais de photos, souvent verrouillés)
# Fichiers système (mémoire virtuelle, hibernation, vidage) : énormes, toujours verrouillés, jamais une photo.
SKIP_FILES = {"pagefile.sys", "hiberfil.sys", "swapfile.sys", "dumpstack.log", "dumpstack.log.tmp"}
# Caches régénérables, reconnus par la FIN de leur chemin (un dossier « uv » ou « huggingface » ailleurs
# reste parcouru) : paquets Python d'uv (des dizaines de milliers de liens durs), modèles Hugging Face.
SKIP_SUFFIXES = (("appdata", "local", "uv"), (".cache", "huggingface"))
# Dossiers temporaires des tests de l'outil (pytest), reconnus par leur nom ET leur parent : jamais des photos,
# mais pleins de fausses photos d'appareil et de jonctions. Le reste de Temp reste parcouru.
SKIP_PREFIXES = ((("appdata", "local", "temp"), "pytest-of-"),)
JUNK_NAMES = {"thumbs.db", "desktop.ini", ".ds_store", "ehthumbs.db", "picasa.ini", ".picasa.ini"}

PHOTO_EXT = {".jpg", ".jpeg", ".jpe", ".jfif", ".heic", ".heif", ".hif", ".tif", ".tiff", ".mpo"}
RAW_EXT = {".dng", ".cr2", ".cr3", ".crw", ".nef", ".nrw", ".arw", ".srf", ".sr2", ".orf", ".rw2",
           ".raf", ".pef", ".srw", ".x3f", ".3fr", ".iiq", ".rwl", ".raw"}
IMAGE_EXT = {".png", ".gif", ".bmp", ".webp", ".avif", ".jxl"}           # souvent PAS des photos
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".avi", ".3gp", ".3g2", ".mkv", ".mts", ".m2ts", ".mpg",
             ".mpeg", ".wmv", ".webm", ".hevc", ".vob", ".mod", ".tod", ".flv"}
AUDIO_EXT = {".m4a", ".m4b", ".aac", ".3ga", ".amr", ".mp3", ".wav", ".ogg", ".opus", ".flac", ".wma"}
SIDECAR_EXT = {".xmp", ".aae", ".thm", ".lrv"}                    # .thm/.lrv : vignettes de caméras
SOFTWARE_EXT = {".exe", ".dll", ".pak", ".so", ".dylib", ".jar", ".unity3d", ".assets",
                ".sys", ".msi", ".pck", ".vpk", ".esp", ".bsa", ".uasset", ".wad"}
MEDIA_EXT = PHOTO_EXT | RAW_EXT | IMAGE_EXT | VIDEO_EXT
# Jamais ouverts ni classés, mais ANNONCÉS : ils peuvent contenir des photos (export Google Photos en .zip…)
NON_GERES_EXT = {".zip", ".rar", ".7z", ".tar", ".tgz", ".gz", ".psd", ".psb", ".xcf", ".rm", ".rmvb"}

MEDIA_KINDS = {"photo", "raw", "image", "video"}
TO_IDENTIFY = "a_identifier"      # extension média, contenu non reconnu : exiftool tranche

EXIF_TAGS = ["DateTimeOriginal", "SubSecDateTimeOriginal", "CreateDate", "CreationDate",
             "MediaCreateDate", "TrackCreateDate", "ModifyDate", "OffsetTimeOriginal", "GPSDateTime",
             "Make", "Model", "Software", "ImageWidth", "ImageHeight", "Duration",
             "MIMEType", "FileType", "ContentIdentifier"]       # ContentIdentifier = paire Live Photo
EXIF_TIMEOUT = 300           # secondes max par appel exiftool avant de le tuer et réessayer
MIN_EXIFTOOL = 12.58         # ImageDataHash

# Windows : attributs des fichiers cloud non téléchargés (OneDrive Files On-Demand, etc.)
_RECALL_ON_DATA_ACCESS = 0x00400000   # OneDrive « en ligne uniquement »
_OFFLINE = 0x00001000
_RECALL_ON_OPEN = 0x00040000          # ATTENTION : même valeur que FILE_ATTRIBUTE_EA (attributs étendus),
_REPARSE_POINT = 0x00000400           # très courant sur des fichiers locaux -> exige aussi un point d'analyse


def ident(st):
    """Identité physique en texte préfixé : les ID de fichiers Windows (64 bits non signés,
    voire 128 bits) débordent l'INTEGER signé de SQLite, et un texte purement numérique
    serait converti (avec perte) par SQLite."""
    return f"d{st.st_dev:x}", f"i{st.st_ino:x}"


def is_cloud_placeholder(st):
    a = getattr(st, "st_file_attributes", 0)
    if a & (_RECALL_ON_DATA_ACCESS | _OFFLINE):
        return True
    return bool(a & _RECALL_ON_OPEN and a & _REPARSE_POINT)


# ----------------------------------------------------------------------------- détection

_QT_ATOMS = {b"moov", b"mdat", b"wide", b"free", b"skip", b"pnot", b"junk", b"uuid"}


def sniff(path):
    """Type réel d'après les premiers octets. None = illisible (à retenter)."""
    try:
        with open(path, "rb") as f:
            h = f.read(1024)
    except OSError:
        return None
    return sniff_bytes(h)


def sniff_bytes(h):
    """Type réel d'après les premiers octets déjà lus (utilisé aussi pour le téléphone)."""
    if h.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if h.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if h[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if h[:2] == b"BM" and len(h) > 14 and h[6:10] == b"\0\0\0\0":
        return "bmp"
    if h[:4] == b"RIFF":
        return {b"WEBP": "webp", b"AVI ": "avi", b"WAVE": "wav"}.get(h[8:12], "inconnu")
    if h[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"            # TIFF et la plupart des RAW (CR2, NEF, ARW, DNG)
    if h[:12] == b"\0\0\0\x0cJXL \r\n\x87\n":
        return "jxl"             # (la forme nue, FF 0A, est trop courte pour décider : .jxl -> exiftool tranche)
    if h[:4] == b"FLV\x01":
        return "flv"
    if h[:4] == b"\x1aE\xdf\xa3":
        return "mkv"
    if h[:4] == b"\x00\x05\x16\x07":
        return "appledouble"     # fichiers "._xxx" de macOS : PAS des photos
    if h[4:8] == b"ftyp":
        brand = h[8:12]
        if brand in (b"heic", b"heix", b"heim", b"heis", b"mif1", b"msf1", b"hevc"):
            return "avif" if b"avif" in h[16:64] and b"heic" not in h[16:64] else "heic"
        if brand in (b"avif", b"avis"):
            return "avif"
        if brand == b"crx ":
            return "cr3"
        if brand in (b"M4A ", b"M4B ", b"M4P "):
            return "m4a"
        if brand == b"qt  ":
            return "mov"
        return "mp4"
    if h[4:8] in _QT_ATOMS:
        return "mov"             # vieux QuickTime sans atome ftyp
    # MPEG-TS : octet de synchro 0x47 sur 4 paquets consécutifs (sinon tout texte commençant par G…)
    if len(h) > 3 * 188 and all(h[i * 188] == 0x47 for i in range(4)):
        return "mpegts"
    if len(h) > 4 + 3 * 192 and all(h[4 + i * 192] == 0x47 for i in range(4)):
        return "mpegts"          # m2ts (paquets de 192 octets)
    if h[:4] == b"\x00\x00\x01\xba":
        return "mpeg"
    if h[:3] == b"ID3" or (len(h) > 1 and h[0] == 0xFF and (h[1] & 0xE0) == 0xE0):
        return "mp3"
    if h[:4] in (b"OggS", b"fLaC") or h[:6] == b"#!AMR\n":
        return "audio"
    if h[:4] == b"0&\xb2u":
        return "wmv"             # conteneur ASF (wmv/wma)
    return "inconnu"


EXPECTED_EXT = {
    "jpeg": {".jpg", ".jpeg", ".jpe", ".jfif", ".mpo"}, "png": {".png"}, "gif": {".gif"},
    "bmp": {".bmp", ".dib"}, "webp": {".webp"}, "avif": {".avif"}, "heic": {".heic", ".heif", ".hif"},
    "tiff": {".tif", ".tiff"} | RAW_EXT, "cr3": {".cr3"},
    "mp4": {".mp4", ".m4v", ".3gp", ".3g2", ".hevc"}, "mov": {".mov", ".qt"}, "avi": {".avi"},
    "mkv": {".mkv", ".webm"}, "mpegts": {".mts", ".m2ts", ".ts"}, "mpeg": {".mpg", ".mpeg", ".vob", ".mod", ".tod"},
    "wmv": {".wmv", ".asf"}, "jxl": {".jxl"}, "flv": {".flv"},
}
VISUAL = {"jpeg": "photo", "heic": "photo", "cr3": "raw", "png": "image", "gif": "image",
          "bmp": "image", "webp": "image", "avif": "image", "jxl": "image", "flv": "video",
          "mp4": "video", "mov": "video", "avi": "video", "mkv": "video", "mpegts": "video",
          "mpeg": "video", "wmv": "video"}
AUDIO_MAGIC = {"mp3", "m4a", "wav", "audio"}


def classify_kind(name, ext, magic):
    """Le CONTENU décide, pas l'extension (un MP4 nommé mov.mp3 est une vidéo).
    Provisoire : affiné ensuite par exiftool (refine_kind)."""
    low = name.lower()
    if low in JUNK_NAMES or low.startswith("._") or magic == "appledouble":
        return "junk"
    if ext in SIDECAR_EXT:
        return "sidecar"
    if ext == ".json" and (os.path.splitext(low[:-5])[1] in MEDIA_EXT
                           or low.endswith(".supplemental-metadata.json")):
        return "sidecar"         # Google Takeout : IMG_1234.jpg.json
    if magic is None:
        return TO_IDENTIFY if ext in MEDIA_EXT else "autre"
    if magic == "tiff":
        return "raw" if ext in RAW_EXT else "photo"
    if magic in VISUAL:
        return VISUAL[magic]
    if magic in AUDIO_MAGIC:
        return "audio"
    if ext in MEDIA_EXT:
        return TO_IDENTIFY       # RAW propriétaire, format exotique, ou fichier corrompu
    return "autre"


def refine_kind(kind, ext, exif):
    """Second avis d'exiftool, qui lit vraiment la structure du fichier."""
    mime = (exif.get("MIMEType") or "").lower()
    ftype = (exif.get("FileType") or "").upper()
    if kind == TO_IDENTIFY:
        if mime.startswith("video/"):
            return "video"
        if mime.startswith("image/"):
            if ext in RAW_EXT or ftype in {"CR2", "CR3", "CRW", "NEF", "NRW", "ARW", "SR2", "SRF", "ORF",
                                           "RW2", "RAF", "PEF", "SRW", "X3F", "3FR", "IIQ", "RWL", "DNG"}:
                return "raw"
            return "photo" if ftype in {"JPEG", "HEIC", "HEIF", "TIFF", "MPO"} else "image"
        return "corrompu?"
    if kind in MEDIA_KINDS and mime and not mime.startswith(("image/", "video/", "application/")):
        return "audio" if mime.startswith("audio/") else "autre"     # ex. texte pris pour du MPEG-TS
    if kind == "video" and mime and not exif.get("ImageWidth") and not exif.get("ImageHeight"):
        return "audio"           # MP4/3GP sans piste vidéo (mémo vocal), quelle que soit l'extension
    return kind


def disguise(ext, magic, kind):
    """'' si l'extension est cohérente, sinon une explication courte."""
    if kind not in MEDIA_KINDS or magic not in EXPECTED_EXT:
        return ""
    if not ext:
        return f"sans extension (contenu {magic})"
    if ext not in EXPECTED_EXT[magic]:
        return f"extension {ext} mais contenu {magic}"
    return ""


LOCATION_HINTS = [
    ("cache navigateur/appli", re.compile(r"[\\/](cache|caches|code cache|gpucache|cache_data|inetcache|"
                                         r"temporary internet files|thumbnails?|thumbcache)[\\/]", re.I)),
    ("dossier temporaire", re.compile(r"[\\/](temp|tmp)[\\/]", re.I)),
    ("AppData / config", re.compile(r"[\\/](appdata|application data|\.config|\.local|library)[\\/]", re.I)),
    ("programme / jeu", re.compile(r"[\\/](program files( \(x86\))?|programdata|steam(apps)?|"
                                   r"epic games|gog games|windows|saved games|mods?)[\\/]", re.I)),
    ("dossier caché", re.compile(r"[\\/]\.[^\\/.][^\\/]*[\\/]")),
]


def rel_racine(path, root):
    """Chemin de path relatif à sa racine de scan, SANS jamais d'erreur. Un fichier d'un disque débranché a un
    chemin mis de côté (« [disque débranché …]\\… », relatif) : os.path.relpath le résoudrait depuis le dossier
    courant, et lèverait ValueError sous Windows si celui-ci est sur un autre lecteur que la racine (outil lancé
    depuis G:, racine sur C:)."""
    if V.is_parked(path):
        return path.split("]", 1)[1].lstrip("\\/")      # relatif au disque débranché : assez pour l'indice
    try:
        return os.path.relpath(path, root)
    except ValueError:                                     # autre lecteur
        return os.path.splitdrive(path)[1].lstrip("\\/")


def location_hint(relpath):
    """relpath : chemin RELATIF à la racine scannée, précédé d'un séparateur."""
    for label, rx in LOCATION_HINTS:
        if rx.search(relpath):
            return label
    return ""


# ----------------------------------------------------------------------------- dates

YEAR_MIN = 1990


def plausible(dt):
    return dt is not None and YEAR_MIN <= dt.year <= datetime.now().year + 1


def safe_ts(t):
    """Timestamp -> datetime local, ou None si absurde (Windows lève OSError avant 1970)."""
    try:
        if t is None or t != t or not (0 < t < 4e9):
            return None
        dt = datetime.fromtimestamp(t)
    except (OverflowError, OSError, ValueError):
        return None
    return dt if plausible(dt) else None


_FN_DATE = re.compile(
    r"(?<![\dxX])(?P<y>19[89]\d|20[0-4]\d)(?P<s1>[-_.]?)(?P<mo>0[1-9]|1[0-2])(?P=s1)(?P<d>0[1-9]|[12]\d|3[01])"
    r"(?:[-_. T]?(?P<h>[01]\d|2[0-3])[-_.:h]?(?P<mi>[0-5]\d)[-_.:m]?(?P<s>[0-5]\d)(?:\d{3})?)?(?![\dxX])")
_FN_EPOCH_MS = re.compile(r"(?<!\d)(1[2-7]\d{11})(?!\d)")    # 13 chiffres : timestamp ms (2008-2026)
_FN_UTC_PREFIX = re.compile(r"^PXL_", re.I)                    # Google Pixel : nom en heure UTC


def date_from_filename(name):
    stem = os.path.splitext(name)[0]
    m = _FN_DATE.search(stem)
    if m:
        g = {k: int(v) if v and v.isdigit() else 0 for k, v in m.groupdict().items()}
        try:
            dt = datetime(g["y"], g["mo"], g["d"], g["h"], g["mi"], g["s"])
        except ValueError:
            dt = None
        if dt and _FN_UTC_PREFIX.match(stem) and m.group("h"):
            dt = dt.replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None)
        if plausible(dt):
            return dt
    m = _FN_EPOCH_MS.search(stem)
    if m:
        return safe_ts(int(m.group(1)) / 1000)
    return None


def parse_exif_date(value):
    """'2023:07:14 15:32:10[.123][+02:00]' -> datetime naïf = heure locale vécue sur place."""
    if not value or not isinstance(value, str):
        return None
    m = re.match(r"(\d{4})[:\-](\d{2})[:\-](\d{2})[ T](\d{2}):(\d{2}):(\d{2})", value)
    if not m:
        return None
    try:
        dt = datetime(*map(int, m.groups()))
    except ValueError:
        return None
    return dt if plausible(dt) else None


# Ordre de confiance des balises. CreationDate (QuickTime Keys, iPhone) porte le vrai fuseau ;
# CreateDate/MediaCreateDate des vidéos sont en UTC, convertis dans le fuseau du PC (QuickTimeUTC).
EXIF_DATE_TAGS = ["SubSecDateTimeOriginal", "DateTimeOriginal", "CreationDate",
                  "CreateDate", "MediaCreateDate", "TrackCreateDate"]


def suspicious_exif(dt):
    """Horloge d'appareil jamais réglée (elle continue de tourner après la remise à zéro) :
    avant le 3 janvier 2000, ou un 1er janvier entre 0 h et 1 h."""
    return dt < datetime(2000, 1, 3) or (dt.month == 1 and dt.day == 1 and dt.hour == 0)


def date_candidates(row, exif):
    """Toutes les dates candidates d'UNE copie, triables par confiance."""
    out = []
    for tag in EXIF_DATE_TAGS:
        dt = parse_exif_date(exif.get(tag))
        if dt:
            out.append(("exif:" + tag, dt))
    fn = date_from_filename(row["name"])
    if fn:
        out.append(("nom_fichier", fn))
    # Date système : la PLUS ANCIENNE de mtime/birthtime (une copie Windows remet la création à "maintenant")
    fs = [d for d in (safe_ts(row["mtime"]), safe_ts(row["birthtime"])) if d]
    if fs:
        out.append(("systeme", min(fs)))
    return out


def _rank(c):
    src, dt = c
    if src.startswith("exif:"):
        tier = 3 if suspicious_exif(dt) else 0         # date par défaut : après le nom de fichier
        return (tier, EXIF_DATE_TAGS.index(src[5:]), dt)
    return ({"nom_fichier": 1, "systeme": 4}[src], 0, dt)


def best_date(copies):
    """Meilleure date d'un contenu présent en 1..n copies. Les candidats de toutes les copies
    sont fusionnés. Retourne (source, date, candidats, alertes)."""
    cands = []
    for r in copies:
        exif = json.loads(r["exif_json"]) if r["exif_json"] else {}
        cands += date_candidates(r, exif)
    if not cands:
        return None, None, [], ["aucune date"]
    cands.sort(key=_rank)
    src, dt = cands[0]
    alerts = []
    fn = [d for s, d in cands if s == "nom_fichier"]
    if src.startswith("exif") and fn and abs((dt - fn[0]).days) > 2:
        alerts.append(f"EXIF {dt:%Y-%m-%d} ≠ nom {fn[0]:%Y-%m-%d}")
    if src.startswith("exif") and suspicious_exif(dt):
        alerts.append("date EXIF par défaut (horloge non réglée ?)")
    if src == "systeme":
        alerts.append("seule la date système est connue")
    return src, dt, cands, alerts


# ----------------------------------------------------------------------------- base

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    path        TEXT PRIMARY KEY,   -- chemin absolu
    root        TEXT NOT NULL,      -- racine de scan d'origine
    dir         TEXT NOT NULL,
    name        TEXT NOT NULL,
    ext         TEXT NOT NULL,
    size        INTEGER NOT NULL,
    mtime       REAL NOT NULL,
    birthtime   REAL,
    dev         TEXT,               -- identité physique : même (dev, ino) = même fichier
    ino         TEXT,               -- en texte : sous Windows, l'ID de fichier dépasse l'entier SQLite
    magic       TEXT,               -- NULL = pas encore lu (illisible, cloud) : retenté au run suivant
    kind        TEXT,
    sha256      TEXT,
    exif_json   TEXT,               -- sortie brute exiftool (NULL = pas encore lu)
    exif_error  TEXT,
    seen_run    INTEGER NOT NULL    -- dernier run où le fichier a été vu
);
CREATE INDEX IF NOT EXISTS ix_sha ON files(sha256);
CREATE INDEX IF NOT EXISTS ix_dir ON files(dir);
CREATE INDEX IF NOT EXISTS ix_ident ON files(dev, ino, seen_run);
CREATE TABLE IF NOT EXISTS runs (id INTEGER PRIMARY KEY, started TEXT, roots TEXT, finished TEXT);
CREATE TABLE IF NOT EXISTS errors (run INTEGER, path TEXT, stage TEXT, message TEXT);
CREATE TABLE IF NOT EXISTS alias (          -- autres chemins d'un fichier déjà dans « files » (liens durs)
    path  TEXT PRIMARY KEY, root TEXT NOT NULL,
    cible TEXT NOT NULL,                    -- files.path du même fichier physique
    run   INTEGER NOT NULL
);
"""


def this_machine():
    return S.machine_name()


def machine_message(stored, path):
    here = this_machine()
    if stored.lower() == here.lower():
        return (f"Cette base a été créée sur un ordinateur nommé « {stored} », comme celui-ci, mais l'identifiant de "
                "Windows a changé (réinstallation ? autre PC du même nom ?).\n"
                f"Si c'est bien LE MÊME ordinateur et le même disque : « {P.CMD} rattacher » (confirmation demandée).\n"
                "Sinon, repars d'une base neuve (LISEZMOI, « Travailler sur un autre ordinateur »). Rien n'a été modifié.")
    return (f"Cette base a été créée sur l'ordinateur « {stored} », et tu es sur « {here} ».\n"
            "Ses chemins (C:\\…, lettres de disques) ne valent que là-bas : ici, il faut une base NEUVE.\n"
            f"Renomme le dossier « {os.path.dirname(os.path.abspath(path))} » (par exemple en travail_{stored}), "
            "puis relance : une nouvelle base sera créée au premier scan. (LISEZMOI, « Travailler sur un autre "
            "ordinateur ».) Rien n'a été modifié.")


def check_machine(db, path):
    """Note l'ordinateur à la première ouverture (nom + identifiant Windows, qui survit à un renommage) ;
    refuse ensuite une base venue d'un autre ordinateur."""
    S.schema(db)
    meta = dict(db.execute("SELECT cle, valeur FROM meta WHERE cle IN ('ordinateur','ordinateur_id','base_id')"))
    if "ordinateur" not in meta:
        db.execute("INSERT INTO meta VALUES ('ordinateur', ?)", (this_machine(),))
    elif not S.same_machine(meta["ordinateur"], meta.get("ordinateur_id")):
        db.close()
        sys.exit(machine_message(meta["ordinateur"], path))
    guid = S.machine_guid()
    if guid and not meta.get("ordinateur_id"):
        db.execute("INSERT OR REPLACE INTO meta VALUES ('ordinateur_id', ?)", (guid,))
    if "base_id" not in meta:
        import uuid
        db.execute("INSERT INTO meta VALUES ('base_id', ?)", (uuid.uuid4().hex[:12],))
    db.commit()


def other_machine(path):
    """Lecture seule : nom de l'autre ordinateur si la base vient d'ailleurs, sinon None."""
    import pathlib
    if not os.path.isfile(path):
        return None
    try:
        db = _S_.connecter(pathlib.Path(os.path.abspath(path)).as_uri() + "?mode=ro", uri=True, timeout=30)
        meta = dict(db.execute("SELECT cle, valeur FROM meta WHERE cle IN ('ordinateur','ordinateur_id')"))
        db.close()
    except sqlite3.Error:
        return None
    if "ordinateur" not in meta:
        return None
    return None if S.same_machine(meta["ordinateur"], meta.get("ordinateur_id")) else meta["ordinateur"]


def cmd_rattacher(args):
    """Réinstallation de Windows sur le MÊME ordinateur : rattache la base à la nouvelle identité."""
    if not os.path.isfile(args.db):
        sys.exit(f"Base introuvable : {args.db}")
    db = _S_.connecter(args.db, timeout=300)
    S.schema(db)
    meta = dict(db.execute("SELECT cle, valeur FROM meta"))
    print(f"Base créée sur « {meta.get('ordinateur', '?')} » ; ici : « {this_machine()} ».")
    print("Ne rattache QUE s'il s'agit du même ordinateur (Windows réinstallé) et des mêmes disques : sur un autre\n"
          "ordinateur, les chemins de la base seraient faux.")
    if input("Tape RATTACHER pour confirmer : ").strip() != "RATTACHER":
        sys.exit("Abandon : rien n'a été modifié.")
    db.execute("INSERT OR REPLACE INTO meta VALUES ('ordinateur', ?)", (this_machine(),))
    guid = S.machine_guid()
    if guid:
        db.execute("INSERT OR REPLACE INTO meta VALUES ('ordinateur_id', ?)", (guid,))
    else:
        db.execute("DELETE FROM meta WHERE cle='ordinateur_id'")
    db.commit()
    print("Base rattachée à cet ordinateur.")


def open_db(path, create=True):
    exists = os.path.isfile(path)
    if not exists:
        old = P.ancienne_base(path)
        if old:          # base d'avant le point d'entrée unique, pas encore déplacée dans travail\
            sys.exit(f"Une base existe encore à l'ancien emplacement : {old}\n"
                     f"Déplacez-la (avec ses fichiers -wal et -shm s'ils existent) dans : {os.path.dirname(path)}\n"
                     "puis relancez. (LISEZMOI, annexe « Historique ».) Rien n'a été créé.")
    if not create and not exists:
        sys.exit(f"Base introuvable : {path}  (aucun scan encore fait ? « {P.CMD} scan <dossier> » "
                 f"ou « {P.CMD} telephone scan »)")
    if create and not exists:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        print(f"Nouvelle base créée : {os.path.abspath(path)}")
    db = _S_.connecter(path, timeout=300)     # attend (5 min max) qu'un autre script ait fini d'écrire
    S.verrou_base_creee(path)                   # base neuve : le verrou demandé avant sa création est pris maintenant
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    db.execute("PRAGMA journal_mode=WAL")
    check_machine(db, path)                     # une base par ordinateur
    V.suivre(db, _swap)                         # disque changé de lettre / débranché : chemins remis d'accord
    return db


def printable(p):
    """Chemin stockable même s'il contient des octets invalides."""
    return p.encode("utf-8", "backslashreplace").decode("utf-8")


def log_error(db, run, path, stage, msg):
    db.execute("INSERT INTO errors VALUES (?,?,?,?)", (run, printable(str(path)), stage, printable(str(msg))))
    from . import journal
    journal.note(f"erreur {stage} : {printable(str(path))} : {printable(str(msg))}")


def _migrer_runs(db):
    """Colonnes ajoutées à « runs » : exclusions du scan, nombre de fichiers compté (reprise sans recompter), et
    alias=1 si le scan note les autres chemins d'un même fichier (table alias)."""
    cols = {r[1] for r in db.execute("PRAGMA table_info(runs)")}
    for col, typ in (("exclure", "TEXT"), ("total", "INTEGER"), ("alias", "INTEGER")):
        if col not in cols:
            db.execute(f"ALTER TABLE runs ADD COLUMN {col} {typ}")
    db.commit()


def total_connu(db, roots):
    """Nombre de fichiers compté lors d'un scan précédent des MÊMES racines (pour le pourcentage), sinon None."""
    want = sorted(os.path.normcase(r) for r in roots)
    for (rs, tot) in db.execute("SELECT roots, total FROM runs WHERE total IS NOT NULL ORDER BY id DESC"):
        try:
            if sorted(os.path.normcase(r) for r in json.loads(rs or "[]")) == want:
                return tot
        except ValueError:
            continue
    return None


def exclusions_connues(db, roots):
    """Exclusions (--exclure) du dernier scan qui couvrait chacune de ces racines : à réutiliser pour reprendre
    ou rescanner (sinon, un rescan de C: entier repasserait dans Windows et les programmes)."""
    out, vus = [], set()
    for r in roots:
        k = os.path.normcase(r)
        for rs, ex in db.execute("SELECT roots, exclure FROM runs ORDER BY id DESC"):
            try:
                if k in {os.path.normcase(x) for x in json.loads(rs or "[]")}:
                    for x in json.loads(ex or "[]"):
                        if os.path.normcase(x) not in vus:
                            vus.add(os.path.normcase(x))
                            out.append(x)
                    break
            except ValueError:
                continue
    return out


def _derniers_runs(db):
    """{racine : dernier run TERMINÉ qui la couvre (0 si aucun)}"""
    last = {}
    for r in db.execute("SELECT id, roots, finished FROM runs ORDER BY id"):
        for root in json.loads(r["roots"]):
            if r["finished"] or root not in last:
                last[root] = r["id"] if r["finished"] else last.get(root, 0)
    return last


def autres_chemins(db):
    """{chemin inventorié : [(autre chemin, racine)]} : le même fichier physique (lien dur), vu au dernier scan."""
    last, out = _derniers_runs(db), defaultdict(list)
    for r in db.execute("SELECT path, root, cible, run FROM alias ORDER BY path"):
        if r["run"] >= last.get(r["root"], 0):
            out[r["cible"]].append((r["path"], r["root"]))
    return out


def autres_noms(r, liens):
    """Les lignes « files » que ce fichier aurait eues sous ses autres chemins."""
    return [{**dict(r), "path": p, "root": root, "dir": os.path.dirname(p), "name": os.path.basename(p),
             "ext": os.path.splitext(p)[1].lower()} for p, root in liens.get(r["path"], ())]


def liens_orphelins(db, present):
    """Liens durs dont le fichier inventorié n'est plus là (supprimé, puis sa racine rescannée sans l'autre) : l'autre
    chemin existe peut-être toujours, mais aucune ligne « files » ne le porte."""
    la = {r["path"] for r in present}
    out = []
    for cible, autres in autres_chemins(db).items():
        if cible not in la:
            r = db.execute("SELECT * FROM files WHERE path=?", (cible,)).fetchone()
            out += [{"sha256": r["sha256"] if r else None, "path": p, "root": root} for p, root in autres]
    return out


def alias_non_notes(db):
    """Nombre de liens durs vus par un scan encore valable, mais d'une version qui ne notait pas leurs chemins :
    un lien rangé dans un dossier gardé a pu être confondu avec celui d'un dossier exclu."""
    from .bilan import poids_erreur
    if "alias" in {r[1] for r in db.execute("PRAGMA table_info(runs)")}:
        vieux = {i for (i,) in db.execute("SELECT id FROM runs WHERE alias IS NULL")}
    else:
        vieux = {i for (i,) in db.execute("SELECT id FROM runs")}
    return sum(poids_erreur(m) for i in vieux & set(_derniers_runs(db).values())
               for (m,) in db.execute("SELECT message FROM errors WHERE run=? AND stage='alias'", (i,)))


def present_rows(db):
    """Fichiers présents = vus lors du dernier run TERMINÉ couvrant leur racine.
    Permet de scanner D:\\ puis E:\\ en plusieurs fois sans que l'un efface l'autre."""
    last = _derniers_runs(db)
    present, gone = [], []
    for r in db.execute("SELECT * FROM files"):
        (present if r["seen_run"] >= last.get(r["root"], 0) else gone).append(r)
    return present, gone


# ----------------------------------------------------------------------------- racines

def normalize_root(r, nt=IS_NT):
    if nt and re.fullmatch(r"[A-Za-z]:", r):
        r += "\\"                # "D:" = dossier courant de D:, pas la racine du disque
    if nt:
        return r if not os.path.isdir(r) else os.path.realpath(r)
    return os.path.realpath(r)


def dedupe_roots(roots):
    """Retire les racines contenues dans une autre (sinon double parcours)."""
    out = []
    for r in sorted(set(roots), key=lambda x: len(x)):
        key = os.path.normcase(r).rstrip("\\/") + os.sep
        if not any(key.startswith(os.path.normcase(o).rstrip("\\/") + os.sep) for o in out):
            out.append(r)
    return out


class Progress:
    """Ligne de progression réécrite sur place (au plus 2 fois/s) : avancement, %, débit, reste estimé."""

    def __init__(self, label, total=None, unit="fichiers", total_bytes=None):
        self.label, self.total, self.unit, self.total_bytes = label, total, unit, total_bytes
        self.n = self.bytes = 0
        self.t0 = self.last = time.time()
        self.tty = sys.stdout.isatty()
        self.width = max(60, shutil.get_terminal_size((120, 20)).columns - 1)

    def update(self, n=1, size=0, extra="", force=False):
        self.n += n
        self.bytes += size
        now = time.time()
        if not force and now - self.last < (0.5 if self.tty else 30):
            return
        self.last = now
        el = now - self.t0
        parts = [f"  {self.label} : {self.n:,}".replace(",", " ")]
        frac = None
        if self.total_bytes:
            parts.append(f"/ {self.total:,} {self.unit}".replace(",", " ") if self.total else self.unit)
            parts.append(f"({self.bytes / 2**30:.1f}/{self.total_bytes / 2**30:.1f} Go)")
            frac = self.bytes / self.total_bytes
        elif self.total:
            parts.append(f"/ {self.total:,} {self.unit}".replace(",", " "))
            frac = self.n / self.total
        else:
            parts.append(self.unit)
        if frac is not None:
            frac = min(frac, 0.999 if self.n < (self.total or 0) else 1.0)
            parts.append(f"{100 * frac:4.1f} %")
            if 0.01 < frac < 1 and el > 3:
                parts.append(f"reste ~{_duree(el * (1 - frac) / frac)}")
        parts.append(f"[{_duree(el)}]")
        line = " ".join(parts) + (f"  {extra}" if extra else "")
        if len(line) > self.width:
            line = line[: self.width - 1] + "…"
        if self.tty:
            print("\r" + line.ljust(self.width), end="", flush=True)
        else:
            print(line, flush=True)

    def done(self):
        self.update(0, force=True)
        if self.tty:
            print()


def _duree(sec):
    sec = int(sec)
    if sec < 60:
        return f"{sec} s"
    if sec < 3600:
        return f"{sec // 60} min {sec % 60:02d}"
    return f"{sec // 3600} h {sec % 3600 // 60:02d}"


def _short(path, n=60):
    return path if len(path) <= n else "…" + path[-(n - 1):]


def _cache_regenerable(full):
    """Vrai si le chemin se termine par un des SKIP_SUFFIXES, ou si son dernier nom commence par le préfixe
    d'un SKIP_PREFIXES sous le parent attendu (casse et séparateurs indifférents)."""
    parts = [c for c in re.split(r"[\\/]+", full.lower()) if c]
    if any(tuple(parts[-len(suf):]) == suf for suf in SKIP_SUFFIXES):
        return True
    return bool(parts) and any(parts[-1].startswith(pre) and tuple(parts[-1 - len(parent):-1]) == parent
                               for parent, pre in SKIP_PREFIXES)


def _travail_outil():
    """Dossier travail\\ de l'outil (base, journaux, exports, verrou) : jamais une source de photos."""
    try:                       # chemin RÉEL, comme les racines (normalize_root) : lecteur substitué, jonction…
        return os.path.normcase(os.path.realpath(P.TRAVAIL))
    except (OSError, ValueError):
        return os.path.normcase(os.path.abspath(P.TRAVAIL))


def fichiers_base(db_path):
    """La base et ses fichiers annexes (SQLite, verrou) : jamais inventoriés, où qu'elle soit."""
    if not db_path:
        return frozenset()
    db_abs = os.path.normcase(os.path.abspath(db_path))
    return frozenset(db_abs + s for s in ("", "-wal", "-shm", "-journal", ".lock"))


TEMPORAIRE = ".part~"          # nom provisoire d'une copie en cours (classer.PART, gardés égaux par un test)


def fichiers_parcourus(dirpath, filenames, db_files=frozenset(), temporaires=None):
    """Fichiers d'un dossier que le scan examine (mêmes règles pour le comptage et le parcours).
    Les copies inachevées (« ….part~ ») d'une PHOTOTHÈQUE ne sont pas des photos : inventoriées, elles prenaient
    la place de l'original dans le plan (contrôle COMPLET avec une photo nommée « .jpg.part~ »). Ailleurs, un
    fichier de ce nom n'est pas le nôtre : il est examiné comme les autres. temporaires : liste où les noter."""
    out = [fn for fn in filenames
           if fn.lower() not in SKIP_FILES and os.path.normcase(os.path.join(dirpath, fn)) not in db_files]
    restes = [fn for fn in out if fn.lower().endswith(TEMPORAIRE)]
    if restes and (S.protected_ancestor(os.path.join(dirpath, restes[0])) or ("", ""))[1] == "phototheque":
        out = [fn for fn in out if fn not in restes]
        if temporaires is not None:
            temporaires += [os.path.join(dirpath, fn) for fn in restes]
    return out


def prune(dirpath, dirnames, seen_dirs, excludes, log=None, sautes=None):
    """Filtre les sous-dossiers à parcourir (mêmes règles pour le comptage et le parcours).
    sautes : liste où noter les dossiers sautés où l'utilisateur a pu laisser des photos.
    Retourne False si dirpath lui-même est déjà vu (boucle)."""
    try:
        dst = os.stat(dirpath)
        key = (dst.st_dev, dst.st_ino)
        if dst.st_ino and key in seen_dirs:
            dirnames[:] = []
            return False
        seen_dirs.add(key)
    except OSError:
        pass
    keep = []
    travail = _travail_outil()
    for d in dirnames:
        full = os.path.join(dirpath, d)
        if d.lower() in SKIP_DIRS or os.path.normcase(full) in excludes:
            if sautes is not None and d.lower() in SAUTES_ANNONCES and os.path.normcase(full) not in excludes:
                sautes.append((full, SAUTES_ANNONCES[d.lower()]))
            continue
        if os.path.normcase(full) == travail or _cache_regenerable(full):
            if sautes is not None and os.path.normcase(full) == travail:
                sautes.append((full, SAUTE_TRAVAIL))
            continue
        if d == S.QUARANTAINE or S.is_marked_backup(full):    # quarantaine du ménage, sauvegarde : jamais
            continue
        if os.path.islink(full) or (hasattr(os.path, "isjunction") and os.path.isjunction(full)):
            if log:
                log(full, "lien/jonction non suivi")
            continue
        keep.append(d)
    dirnames[:] = keep
    return True


SAUTE_TRAVAIL = "travail\\ de l'outil"
SAUTES_ANNONCES = {"$recycle.bin": "corbeille", ".trash": "corbeille", ".trashes": "corbeille",
                   "node_modules": "node_modules"}


def medias_dans_sautes(sautes):
    """{sorte de dossier sauté : nombre de photos et vidéos d'après l'EXTENSION} (rien n'est ouvert)."""
    out = Counter()
    for top, sorte in sautes:
        exts = MEDIA_EXT - IMAGE_EXT if sorte == "node_modules" else MEDIA_EXT     # (icônes des paquets : du bruit)
        for dp, dns, fns in os.walk(top):
            if sorte == SAUTE_TRAVAIL and dp == top:
                dns[:] = [d for d in dns if not d.startswith("retires_")]      # mises à l'écart de « retirer »
            out[sorte] += sum(os.path.splitext(f)[1].lower() in exts and not f.lower().startswith("$i") for f in fns)
    return +out


def count_files(roots, excludes, db_path=None):
    """Comptage rapide (noms seulement, aucun fichier ouvert) pour afficher un pourcentage."""
    pr = Progress("comptage", unit="fichiers")
    db_files = fichiers_base(db_path)
    seen = set()
    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root, onerror=lambda e: None):
            if prune(dirpath, dirnames, seen, excludes):
                pr.update(len(fichiers_parcourus(dirpath, filenames, db_files)), extra=_short(dirpath))
    pr.done()
    return pr.n


# ----------------------------------------------------------------------------- passe 1 : parcours

def _dans_un_dossier_saute(path, root):
    """Vrai si un dossier entre la racine (exclue : une racine donnée est toujours parcourue) et path est
    sauté d'office (travail\\ de l'outil, cache, dossier des tests, $SysReset), ou si c'est un fichier système.
    Mêmes règles que prune / fichiers_parcourus, appliquées après coup. Faux si path n'est pas SOUS la racine
    (on ne juge jamais les dossiers au-dessus d'elle)."""
    racine = os.path.normcase(root.rstrip("\\/"))
    if not os.path.normcase(path).startswith(racine + os.sep):
        return False
    if os.path.basename(path).lower() in SKIP_FILES:
        return True
    travail = _travail_outil()
    d = os.path.dirname(path)
    while True:
        parent = os.path.dirname(d)
        if parent == d or os.path.normcase(d.rstrip("\\/")) == racine:
            return False
        if os.path.basename(d).lower() in SKIP_DIRS or os.path.normcase(d) == travail or _cache_regenerable(d):
            return True
        d = parent


def medias_desormais_sautes(db, run, roots):
    """Médias de ces racines encore présents d'après le dernier scan TERMINÉ (present_rows), mais pas revus par
    celui-ci car situés dans un dossier sauté d'office : ceux qui sortent du plan MAINTENANT. Un nombre, sans
    aucun nom (tolérance zéro : rien ne sort du plan en silence). Ceux déjà sortis à un scan précédent ne sont
    pas recomptés : la ligne ⓘ ne revient pas à chaque scan."""
    dernier = {}                                  # dernier scan terminé de chaque racine, avant celui-ci
    for r in db.execute("SELECT id, roots FROM runs WHERE finished IS NOT NULL AND id<? ORDER BY id", (run,)):
        for root in json.loads(r["roots"]):
            dernier[root] = r["id"]
    n = 0
    marks = ",".join("?" * len(roots))
    kinds = sorted(MEDIA_KINDS | {TO_IDENTIFY, "audio", "cloud"})
    for path, root, vu, kind in db.execute(f"SELECT path, root, seen_run, kind FROM files WHERE root IN ({marks}) AND seen_run<? "
                                     f"AND kind IN ({','.join('?' * len(kinds))})", (*roots, run, *kinds)):
        if kind == "cloud" and os.path.splitext(path)[1].lower() not in MEDIA_EXT | AUDIO_EXT:
            continue
        if vu >= dernier.get(root, 0) and _dans_un_dossier_saute(path, root):
            n += 1
    return n


def noter_alias(db, run, dirpath, alias):
    """Alias d'un dossier dans « errors » : la ligne d'origine s'il n'y en a qu'un, sinon UNE ligne pour le
    dossier (un cache de liens durs en donnait des dizaines de milliers). Le message commence par le mot-clé
    de la cause, et l'exemple est en chemins complets (retirés avant le classement : bilan.categorie_erreur)."""
    if len(alias) == 1:
        log_error(db, run, alias[0][0], "alias", f"même fichier physique que {alias[0][1]}")
    elif alias:
        log_error(db, run, dirpath, "alias", f"même fichier physique : {len(alias)} fichiers de ce dossier déjà "
                  f"vus par un autre chemin, ex. {alias[0][0]} = {alias[0][1]}")


def walk(db, run, roots, db_path, total=None, excludes=frozenset(), sautes=None, temporaires=None):
    n_new = n_same = n_alias = n_media = 0
    db_files = fichiers_base(db_path)
    seen_dirs = set()
    pr = Progress("parcours", total=total, unit="fichiers")

    def onerror(e):
        log_error(db, run, getattr(e, "filename", ""), "walk", e)

    for root in roots:
        for dirpath, dirnames, filenames in os.walk(root, onerror=onerror):
            if not prune(dirpath, dirnames, seen_dirs, excludes,
                         log=lambda p, m: log_error(db, run, p, "walk", m), sautes=sautes):
                continue
            alias_dossier = []                         # (chemin, chemin déjà vu) : une ligne par dossier
            for fn in fichiers_parcourus(dirpath, filenames, db_files, temporaires):
                p = os.path.join(dirpath, fn)
                pr.update(1, extra=f"médias : {n_media}  {_short(dirpath)}")
                if pr.n % 2000 == 0:
                    db.commit()
                try:
                    p.encode("utf-8")                         # nom non représentable -> erreur, on continue
                    st = os.stat(p, follow_symlinks=False)
                    if not stat.S_ISREG(st.st_mode):           # lien, tube, socket, périphérique
                        log_error(db, run, p, "walk", "pas un fichier ordinaire, ignoré")
                        continue
                    dev, ino = ident(st)
                    if st.st_ino:
                        alias = db.execute("SELECT path, kind FROM files WHERE dev=? AND ino=? AND seen_run=? AND path<>?",
                                           (dev, ino, run, p)).fetchone()
                        if alias:                              # même fichier physique (lien dur, lecteur substitué…)
                            alias_dossier.append((p, alias["path"]))
                            if alias["kind"] not in ("autre", "junk", "sidecar"):
                                db.execute("INSERT OR REPLACE INTO alias (path, root, cible, run) VALUES (?,?,?,?)",
                                           (p, root, alias["path"], run))
                            n_alias += 1
                            continue
                    birth = getattr(st, "st_birthtime", None)
                    if birth is None and IS_NT:
                        birth = st.st_ctime
                    ext = os.path.splitext(fn)[1].lower()
                    old = db.execute("SELECT size, mtime, magic, kind FROM files WHERE path=?", (p,)).fetchone()
                    if old and old["kind"] == "autre" and old["magic"] == "inconnu" and ext in MEDIA_EXT:
                        old = None                             # format reconnu depuis (.jxl, .flv…) : à relire
                    if old and old["size"] == st.st_size and abs(old["mtime"] - st.st_mtime) < 1e-3 \
                            and old["magic"] is not None:
                        db.execute("UPDATE files SET seen_run=?, root=?, dev=?, ino=? WHERE path=?",
                                   (run, root, dev, ino, p))
                        n_same += 1
                        if old["kind"] in MEDIA_KINDS:
                            n_media += 1
                        continue
                    if is_cloud_placeholder(st):
                        magic, kind = None, "cloud"            # ne PAS ouvrir : déclencherait le téléchargement
                    else:
                        magic = sniff(p)
                        if magic is None:
                            log_error(db, run, p, "lecture", "illisible (verrouillé ? droits ?) : retenté au prochain scan")
                        kind = classify_kind(fn, ext, magic)
                    if kind in MEDIA_KINDS or kind == TO_IDENTIFY:
                        n_media += 1
                    db.execute("""INSERT OR REPLACE INTO files
                        (path, root, dir, name, ext, size, mtime, birthtime, dev, ino, magic, kind,
                         sha256, exif_json, exif_error, seen_run)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,NULL,NULL,NULL,?)""",
                               (p, root, dirpath, fn, ext, st.st_size, st.st_mtime, birth,
                                dev, ino, magic, kind, run))
                    n_new += 1
                except Exception as e:          # UN fichier ne doit JAMAIS arrêter le scan
                    log_error(db, run, p, "walk", f"{type(e).__name__}: {e}")
            noter_alias(db, run, dirpath, alias_dossier)
    db.commit()
    pr.done()
    print(f"Parcours terminé : {n_new} nouveaux/modifiés, {n_same} inchangés"
          + (f", {n_alias} chemins en double vers un même fichier" if n_alias else "") + ".")


# ----------------------------------------------------------------------------- passe 2 : exiftool

class ExifTool:
    """exiftool -stay_open : un seul processus, chemins en UTF-8 via stdin (pas de limite de
    longueur de ligne de commande Windows, accents OK), avec délai maximal par appel."""

    def __init__(self, exe):
        self.err = tempfile.TemporaryFile()
        self.p = subprocess.Popen([exe, "-stay_open", "True", "-@", "-"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.err)
        self.q = queue.Queue()
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self):
        for line in iter(self.p.stdout.readline, b""):
            self.q.put(line)
        self.q.put(None)

    def run(self, args, timeout):
        start_err = self.err.tell() if not self.err.closed else 0
        self.p.stdin.write(("\n".join(args + ["-execute"]) + "\n").encode("utf-8"))
        self.p.stdin.flush()
        buf, deadline = [], time.time() + timeout
        while True:
            try:
                line = self.q.get(timeout=max(0.1, deadline - time.time()))
            except queue.Empty:
                raise TimeoutError(f"exiftool sans réponse après {timeout}s")
            if line is None:
                raise RuntimeError("exiftool s'est arrêté")
            if line.strip() == b"{ready}":
                break
            buf.append(line)
        self.err.seek(start_err)
        stderr = self.err.read().decode("utf-8", "replace").strip()
        self.err.seek(0, 2)
        return b"".join(buf).decode("utf-8", errors="replace"), stderr

    def close(self, force=False):
        try:
            if not force:
                self.p.stdin.write(b"-stay_open\nFalse\n")
                self.p.stdin.flush()
                self.p.wait(timeout=10)
        except Exception:
            pass
        if self.p.poll() is None:
            self.p.kill()
        self.err.close()


def norm(p):
    return os.path.normcase(os.path.normpath(p))


def find_exiftool():
    exe = shutil.which("exiftool")
    if not exe:
        sys.exit("ERREUR : exiftool introuvable dans le PATH. Installez-le avant de lancer le scan "
                 "(winget install OliverBetz.ExifTool).")
    try:
        ver = float(subprocess.run([exe, "-ver"], capture_output=True, text=True, timeout=30).stdout.strip())
    except (ValueError, OSError, subprocess.TimeoutExpired):
        sys.exit(f"ERREUR : impossible d'exécuter {exe}")
    if ver < MIN_EXIFTOOL:
        print(f"ATTENTION : exiftool {ver} < {MIN_EXIFTOOL} : les copies à métadonnées modifiées "
              "ne seront pas détectées. Mettez exiftool à jour.")
    return exe


def exif_pass(db, run, batch, exe):
    kinds = MEDIA_KINDS | {TO_IDENTIFY}
    todo = db.execute(f"""SELECT path, kind, ext, dir FROM files WHERE seen_run=? AND exif_json IS NULL
                          AND kind IN ({','.join('?' * len(kinds))})""", (run, *kinds)).fetchall()
    if not todo:
        return 0
    common = ["-json", "-charset", "filename=utf8", "-api", "QuickTimeUTC=1", "-api", "LargeFileSupport=1",
              "-m"] + [f"-{t}" for t in EXIF_TAGS]
    # ImageDataHash relit tout le fichier : utile pour les photos, trop coûteux pour des vidéos de plusieurs Go
    photo_args = common + ["-api", "ImageHashType=SHA256", "-ImageDataHash"]
    by_args = defaultdict(list)
    for r in todo:
        if "\n" in r["path"] or "\r" in r["path"]:
            log_error(db, run, r["path"], "exif", "retour à la ligne dans le nom : non transmissible à exiftool")
            db.execute("UPDATE files SET exif_error='nom invalide pour exiftool' WHERE path=?", (r["path"],))
            continue
        by_args["video" if r["kind"] == "video" else "photo"].append(r)

    et = ExifTool(exe)
    pr = Progress("exif", total=len(todo), unit="médias")
    try:
        for group, items in by_args.items():
            args = common if group == "video" else photo_args
            for i in range(0, len(items), batch):
                chunk = items[i:i + batch]
                got, stderr_all = {}, ""
                try:
                    out, stderr_all = et.run(args + [r["path"] for r in chunk], EXIF_TIMEOUT)
                    for entry in (json.loads(out) if out.strip() else []):
                        got[norm(entry.pop("SourceFile", ""))] = entry
                except (json.JSONDecodeError, RuntimeError, TimeoutError, OSError):
                    et.close(force=True)
                    et = ExifTool(exe)
                    got = {}
                    for r in chunk:          # repli fichier par fichier pour isoler le coupable
                        try:
                            o, e = et.run(args + [r["path"]], EXIF_TIMEOUT)
                            if o.strip():
                                got[norm(r["path"])] = json.loads(o)[0]
                            elif e:
                                got[norm(r["path"])] = e
                        except Exception as ex:
                            got[norm(r["path"])] = f"{type(ex).__name__}: {ex}"
                            et.close(force=True)
                            et = ExifTool(exe)
                for r in chunk:
                    entry = got.get(norm(r["path"]))
                    if isinstance(entry, dict):
                        new_kind = refine_kind(r["kind"], r["ext"], entry)
                        db.execute("UPDATE files SET exif_json=?, exif_error=NULL, kind=? WHERE path=?",
                                   (json.dumps(entry, ensure_ascii=False), new_kind, r["path"]))
                    else:
                        msg = entry or _stderr_for(stderr_all, r["path"]) or "non lu par exiftool"
                        new_kind = "corrompu?" if r["kind"] == TO_IDENTIFY else r["kind"]
                        db.execute("UPDATE files SET exif_error=?, kind=? WHERE path=?",
                                   (printable(msg)[:500], new_kind, r["path"]))
                        log_error(db, run, r["path"], "exif", msg)
                db.commit()
                pr.update(len(chunk), extra=_short(chunk[-1]["dir"] if "dir" in chunk[-1].keys() else ""))
    finally:
        et.close()
        pr.done()
    return len(todo)


def _stderr_for(stderr, path):
    name = os.path.basename(path)
    lines = [ln for ln in stderr.splitlines() if name in ln]
    return lines[0] if lines else ""


# ----------------------------------------------------------------------------- passe 3 : empreintes

def hash_file(path, bufsize=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(bufsize):
            h.update(chunk)
    return h.hexdigest()


def hash_pass(db, run):
    todo = db.execute(f"""SELECT path, size FROM files WHERE seen_run=? AND sha256 IS NULL
                          AND kind IN ({','.join('?' * len(MEDIA_KINDS))})""",
                      (run, *MEDIA_KINDS)).fetchall()
    if not todo:
        return 0
    pr = Progress("empreintes", total=len(todo), unit="médias", total_bytes=sum(r["size"] for r in todo))
    for i, r in enumerate(todo, 1):
        try:
            db.execute("UPDATE files SET sha256=? WHERE path=?", (hash_file(r["path"]), r["path"]))
        except Exception as e:
            log_error(db, run, r["path"], "hash", f"{type(e).__name__}: {e}")
        pr.update(1, size=r["size"])
        if i % 200 == 0:
            db.commit()
    db.commit()
    pr.done()
    return len(todo)


# ----------------------------------------------------------------------------- commande scan

def cmd_scan(args):
    roots = []
    for r in args.roots:
        n = normalize_root(r)
        if not os.path.isdir(n):
            sys.exit(f"Dossier introuvable : {r}")
        prot = S.protected_ancestor(os.path.join(n, "x"))
        if prot and prot[1] in ("quarantaine", "sauvegarde"):
            sys.exit(f"« {r} » est dans une {prot[1]} TriPhotos : on ne l'inventorie jamais "
                     "(ce n'est pas une source). Rien n'a été fait.")
        roots.append(n)
    roots = dedupe_roots(roots)
    excludes, excludes_orig = set(), set()
    for x in args.exclure:
        n = normalize_root(x)
        if not os.path.isdir(n):
            sys.exit(f"Dossier à exclure introuvable : {x}")
        excludes.add(os.path.normcase(n.rstrip("\\/")))
        excludes_orig.add(n.rstrip("\\/"))
    exe = find_exiftool()                       # échoue AVANT des heures de travail
    db = open_db(args.db)
    _migrer_runs(db)                            # seul le scan écrit dans « runs » : lui seul ajoute les colonnes
    V.record(db, roots)                         # numéro de série du disque de chaque racine
    S.bump(db, "inventaire")                    # l'inventaire change : plans et contrôles antérieurs périmés
    connu = total_connu(db, roots)
    cur = db.execute("INSERT INTO runs (started, roots, exclure, alias) VALUES (?,?,?,1)",
                     (datetime.now().isoformat(timespec="seconds"), json.dumps(roots),
                      json.dumps(sorted(excludes_orig))))
    run = cur.lastrowid
    db.commit()
    total = None
    durees = []
    t = time.time()
    if not args.sans_comptage:
        print("0/3 Comptage des fichiers (rapide, pour estimer la durée)")
        try:
            total = count_files(roots, excludes, args.db)
            db.execute("UPDATE runs SET total=? WHERE id=?", (total, run))
            db.commit()
        except KeyboardInterrupt:
            print("\nComptage interrompu : on continue sans pourcentage.")
        durees.append(("comptage", time.time() - t))
    elif connu:
        total = connu
        db.execute("UPDATE runs SET total=? WHERE id=?", (total, run))
        db.commit()
        print(f"0/3 Comptage sauté : environ {connu:,} fichiers d'après le scan précédent des mêmes dossiers".replace(",", " "))
    etape = ""
    try:
        etape, t = "parcours", time.time()
        print("1/3 Parcours des dossiers")
        sautes, temporaires = [], []
        walk(db, run, roots, args.db, total, excludes, sautes, temporaires)
        if temporaires:
            print(f"  ⓘ {len(temporaires)} copie(s) inachevée(s) (« …{TEMPORAIRE} ») dans la photothèque, non inventoriée(s) : "
                  "refais le plan puis la copie : l'original, s'il est inventorié, est recopié sous son vrai nom. "
                  "N'efface pas ces fichiers toi-même (LISEZMOI, section 5, « Cas particuliers »).")
        dedans = medias_dans_sautes(sautes)
        if dedans:
            print("  ⓘ Dossiers sautés d'office qui contiennent des photos ou vidéos (d'après l'extension) : "
                  + ", ".join(f"{k} {n}" for k, n in dedans.most_common())
                  + ". Elles ne sont PAS inventoriées : s'il y en a à garder, mets-les ailleurs puis rescanne.")
        n_saute = medias_desormais_sautes(db, run, roots)
        if n_saute:
            print(f"  ⓘ {n_saute} média(s) vu(s) lors d'un scan précédent sont dans un dossier désormais sauté "
                  "(travail\\ de l'outil, cache régénérable, dossier des tests, dossier système) : ils sortent du plan, rien n'est "
                  "touché sur le disque (LISEZMOI, section 5, « Cas particuliers »).")
        durees.append((etape, time.time() - t))
        etape, t = "métadonnées", time.time()
        print("2/3 Métadonnées exiftool (et identification des formats douteux)")
        n = exif_pass(db, run, args.batch, exe)
        if not n:
            print("  rien à lire : tous les médias ont déjà leurs métadonnées (ou une erreur notée)")
        durees.append((etape, time.time() - t))
        if not args.no_hash:
            etape, t = "empreintes", time.time()
            print("3/3 Empreintes SHA-256 (détection des doublons)")
            n = hash_pass(db, run)
            if not n:
                print("  rien à calculer : tous les médias ont déjà leur empreinte")
            durees.append((etape, time.time() - t))
    except KeyboardInterrupt:
        try:
            db.commit()
        except sqlite3.Error:
            pass
        print("\n\nInterrompu" + (f" pendant l'étape « {etape} »" if etape else "")
              + ". Le travail déjà fait est conservé dans la base : relancez la MÊME commande "
              "pour reprendre (les fichiers déjà traités sont sautés ; --sans-comptage évite de recompter).")
        sys.exit(130)
    db.execute("UPDATE runs SET finished=? WHERE id=?", (datetime.now().isoformat(timespec="seconds"), run))
    db.commit()
    n_err = db.execute("SELECT COUNT(*) FROM errors WHERE run=?", (run,)).fetchone()[0]
    print(f"\nTerminé. Base : {args.db}  —  erreurs ce run : {n_err} (table 'errors')")
    print("Récapitulatif : " + " · ".join(f"{e} {_duree(d)}" for e, d in durees))
    if n_err:
        from .bilan import categorie_erreur, poids_erreur
        c = Counter()
        for (m,) in db.execute("SELECT message FROM errors WHERE run=?", (run,)):
            c[categorie_erreur(m)] += poids_erreur(m)
        print("Erreurs par cause : " + ", ".join(f"{k} {v}" for k, v in c.most_common())
              + f"   (liste : {P.CMD} exporter erreurs{P.opt_db(args.db)})")
    if P.HINTS:
        print(P.suite(f"{P.CMD} rapport{P.opt_db(args.db)}"))


# ----------------------------------------------------------------------------- commande rapport

def human(n):
    for u in ("o", "Ko", "Mo", "Go", "To"):
        if abs(n) < 1024:
            return f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} Po"


def _exif(r):
    return json.loads(r["exif_json"]) if r["exif_json"] else {}


PHONE_PREFIX = "android://"


def _phone_summary(phone, pc_rows):
    """Résumé des téléphones : combien de leurs médias ont déjà une copie identique sur le PC."""
    pc_shas = {r["sha256"] for r in pc_rows if r["sha256"]}
    by_serial = defaultdict(list)
    for r in phone:
        by_serial[r["root"][len(PHONE_PREFIX):].split("/", 1)[0]].append(r)
    print(f"=== Téléphones : {len(phone)} fichiers, {human(sum(r['size'] for r in phone))}"
          f" (sur {len(by_serial)} téléphone{'s' if len(by_serial) > 1 else ''}) ===")
    for serial, rs in sorted(by_serial.items()):
        m = [r for r in rs if r["kind"] in MEDIA_KINDS]
        on_pc = sum(1 for r in m if r["sha256"] and r["sha256"] in pc_shas)
        no_sha = sum(1 for r in m if not r["sha256"])
        only = len(m) - on_pc - no_sha
        print(f"    {serial} : {len(m)} médias — {on_pc} déjà sur le PC (contenu identique),"
              f" {only} seulement sur le téléphone" + (f", {no_sha} sans empreinte" if no_sha else ""))


def _montre(path, args):
    """Chemin d'un fichier à l'écran : son DOSSIER seulement, sauf --exemples (aucun nom de photo affiché)."""
    if getattr(args, "exemples", False):
        return path
    return os.path.join(os.path.dirname(path), "…")


def cmd_rapport(args):
    db = open_db(args.db, create=False)
    if not db.execute("SELECT 1 FROM runs WHERE finished IS NOT NULL LIMIT 1").fetchone():
        print("ATTENTION : aucun scan n'est allé jusqu'au bout ; chiffres partiels.")
    rows, gone = present_rows(db)
    # Les lignes android://… (« trier.py telephone scan ») décrivent ce qui est SUR le téléphone, pas des
    # fichiers du PC : elles sont résumées à part et exclues des statistiques de doublons, sinon chaque
    # photo copiée du téléphone vers le PC compterait comme un « doublon récupérable ».
    phone = [r for r in rows if r["root"].startswith(PHONE_PREFIX)]
    rows = [r for r in rows if not r["root"].startswith(PHONE_PREFIX)]
    roots = sorted({r["root"] for r in rows})
    print(f"=== Inventaire : {len(rows)} fichiers, {human(sum(r['size'] for r in rows))}"
          + (f" — {len(gone)} fichiers vus avant mais disparus" if gone else ""))
    if not args.exemples:
        print("    (noms de fichiers masqués, dossiers seulement : --exemples pour les voir)")
    for root in roots:
        rr = [r for r in rows if r["root"] == root]
        print(f"    {root}  : {len(rr)} fichiers, {human(sum(r['size'] for r in rr))}")
    if phone:
        _phone_summary(phone, rows)
        print("    (les statistiques ci-dessous portent sur les fichiers du PC uniquement)")

    print("\n--- Par nature (d'après le contenu, pas l'extension) ---")
    by_kind = defaultdict(lambda: [0, 0])
    for r in rows:
        by_kind[r["kind"]][0] += 1
        by_kind[r["kind"]][1] += r["size"]
    for k, (n, s) in sorted(by_kind.items(), key=lambda x: -x[1][1]):
        print(f"  {k:12s} {n:8d}  {human(s):>10s}")
    if by_kind.get("cloud"):
        cl = [r for r in rows if r["kind"] == "cloud"]
        print(f"  ⚠ {len(cl)} fichiers en ligne uniquement (OneDrive…) : non analysés.")
        print("    Pour les inclure : clic droit sur le dossier > « Toujours conserver sur cet appareil », puis rescan.")
        exts = Counter(r["ext"] or "(sans)" for r in cl)
        print("    Types : " + ", ".join(f"{e} {n}" for e, n in exts.most_common(8)))
        for d, n in Counter(r["dir"] for r in cl).most_common(5):
            print(f"    {n:5d}  {d}")
    if by_kind.get(TO_IDENTIFY):
        print(f"  ⚠ {by_kind[TO_IDENTIFY][0]} fichiers pas encore identifiés (scan interrompu ?).")

    media = [r for r in rows if r["kind"] in MEDIA_KINDS]

    disguised = [(r, disguise(r["ext"], r["magic"], r["kind"])) for r in media]
    disguised = [(r, why) for r, why in disguised if why]
    print(f"\n--- Médias déguisés (extension absente ou trompeuse) : {len(disguised)} ---")
    for why, n in Counter(w for _, w in disguised).most_common(args.top):
        ex = next(r for r, w in disguised if w == why)
        print(f"  {n:6d}  {why:40s} ex. {_montre(ex['path'], args)}")

    located = defaultdict(list)
    for r in media:
        hint = location_hint(os.sep + rel_racine(r["path"], r["root"]))
        if hint:
            located[hint].append(r)
    print(f"\n--- Médias dans des emplacements techniques : {sum(len(v) for v in located.values())} ---")
    for hint, rs in sorted(located.items(), key=lambda x: -len(x[1])):
        print(f"  {len(rs):6d}  {hint:24s} {human(sum(r['size'] for r in rs)):>10s}")
        for d, n in Counter(r["dir"] for r in rs).most_common(3):
            print(f"            {n:5d}  {d}")

    groups = defaultdict(list)
    for r in media:
        if r["sha256"]:
            groups[r["sha256"]].append(r)
    dups = [g for g in groups.values() if len(g) > 1]
    wasted = sum(g[0]["size"] * (len(g) - 1) for g in dups)
    print(f"\n--- Doublons exacts : {len(dups)} groupes, {sum(len(g) - 1 for g in dups)} copies en trop,"
          f" {human(wasted)} récupérables ---")
    for g in sorted(dups, key=lambda g: -g[0]["size"] * len(g))[:args.top]:
        print(f"  {len(g)}× {human(g[0]['size'])}")
        for r in g[:4]:
            print(f"     {_montre(r['path'], args)}")
    no_hash = sum(1 for r in media if not r["sha256"])
    if no_hash:
        print(f"  ({no_hash} médias sans empreinte : --no-hash, scan interrompu ou erreurs de lecture)")

    by_pixels = defaultdict(set)
    for sha, g in groups.items():
        for r in g:
            ih = _exif(r).get("ImageDataHash")
            if ih:
                by_pixels[ih].add(sha)
    meta_dups = [shas for shas in by_pixels.values() if len(shas) > 1]
    print(f"\n--- Même photo, métadonnées modifiées : {len(meta_dups)} groupes"
          f" ({sum(len(s) - 1 for s in meta_dups)} versions en trop, non comptées ci-dessus) ---")
    for shas in meta_dups[:args.top]:
        for sha in shas:
            g = groups[sha]
            print(f"     {_montre(g[0]['path'], args)}" + (f"  (+{len(g) - 1} copies exactes)" if len(g) > 1 else ""))
        print()

    print("--- Meilleure source de date (contenus uniques) ---")
    by_content = defaultdict(list)
    for r in media:
        by_content[r["sha256"] or r["path"]].append(r)
    src_count, alerts = Counter(), Counter()
    examples = {}
    for copies in by_content.values():
        src, _, _, al = best_date(copies)
        src_count[src.split(":")[0] if src else "aucune"] += 1
        for a in al:
            k = a.split(" ")[0] if a.startswith("EXIF") else a
            alerts[k] += 1
            examples.setdefault(k, (copies[0]["path"], a))
    labels = {"exif": "EXIF / métadonnées (fiable)", "nom_fichier": "nom de fichier (assez fiable)",
              "systeme": "date système (PEU fiable)", "aucune": "aucune"}
    for s, n in src_count.most_common():
        print(f"  {labels[s]:32s} {n:8d}")
    if alerts:
        print("  Dates à vérifier :")
        for k, n in alerts.most_common():
            p, a = examples[k]
            print(f"    {n:6d}  {a if k == 'EXIF' else k}\n            ex. {_montre(p, args)}")

    print(f"\n--- Dossiers suspects (probablement pas des souvenirs) — top {args.top} ---")
    by_dir = defaultdict(list)
    for r in rows:
        by_dir[r["dir"]].append(r)
    suspects = []
    for d, fs in by_dir.items():
        m = [r for r in fs if r["kind"] in MEDIA_KINDS]
        if not m:
            continue
        reasons = []
        soft = sum(1 for r in fs if r["ext"] in SOFTWARE_EXT)
        if soft:
            reasons.append(f"{soft} fichiers logiciels (.exe/.dll/.pak…)")
        small = [r for r in m if r["size"] < 50 * 1024]
        if len(m) >= 5 and len(small) / len(m) > 0.8:
            reasons.append(f"{len(small)}/{len(m)} médias < 50 Ko")
        if len(m) >= 5 and all(r["kind"] == "image" and not _exif(r).get("Model") for r in m):
            reasons.append("uniquement PNG/GIF/BMP sans appareil photo")
        if reasons:
            suspects.append((len(m), d, reasons))
    for n, d, reasons in sorted(suspects, reverse=True)[:args.top]:
        print(f"  {n:6d} médias  {d}\n           -> {', '.join(reasons)}")

    last = db.execute("SELECT MAX(id) FROM runs").fetchone()[0]
    errs = db.execute("SELECT stage, COUNT(*) FROM errors WHERE run=? GROUP BY stage", (last,)).fetchall()
    if errs:
        print("\n--- Erreurs du dernier scan ---")
        for e in errs:
            print(f"  {e[0]:8s} {e[1]}")
        print("  Détail : SELECT * FROM errors;  (DB Browser for SQLite, ou sqlite3)")


# ----------------------------------------------------------------------------- commande deplacer

def _swap(path, old, new):
    """Remplace le préfixe old par new si path est dedans (comparaison insensible à la casse sous Windows)."""
    if path is None:
        return None
    if os.path.normcase(path) == os.path.normcase(old):
        return new
    o = old.rstrip("\\/") + os.sep
    if os.path.normcase(path).startswith(os.path.normcase(o)):
        return new.rstrip("\\/") + os.sep + path[len(o):]
    return path


def cmd_deplacer(args):
    """Après avoir déplacé des dossiers à la main : met à jour les chemins dans la base, au lieu de
    tout rescanner. Ne touche à AUCUN fichier."""
    old = S.chemin_saisi(args.ancien)
    new = normalize_root(args.nouveau)
    if not os.path.isdir(new):
        sys.exit(f"Nouveau dossier introuvable : {args.nouveau}")
    if os.path.isdir(old):
        sys.exit(f"L'ancien dossier existe encore : {old}\nDéplace-le d'abord (ou vérifie les chemins).")
    prot = S.protected_ancestor(os.path.join(new, "x"))
    if prot and prot[1] in ("quarantaine", "sauvegarde") or os.path.basename(new.rstrip("\\/")) == S.QUARANTAINE:
        sys.exit(f"« {new} » est dans une {prot[1] if prot else 'quarantaine'} TriPhotos : ses fichiers ne doivent "
                 "jamais redevenir des sources. Rien n'a été modifié.")
    db = open_db(args.db, create=False)
    tables = {t for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    n, n_copies, n_lib = V.remap_prefix(db, old, new, _swap, tables)
    if n == 0 and n_copies == 0 and n_lib == 0:   # rien sous l'ancien dossier (fichiers, copies, photothèque)
        db.rollback()
        sys.exit(f"Aucun fichier de la base n'est sous {old} : rien à faire.")
    if "plan" in tables:
        db.execute("DELETE FROM plan")                 # les chemins ont changé : le plan est à refaire
    S.bump(db, "inventaire")
    db.commit()
    print(f"Base mise à jour : {n} fichiers, {n_copies} copies du téléphone"
          + (f", photothèque ({n_lib} entrées du journal d'application)" if n_lib else "") + f" : {old}  ->  {new}")
    print(f"Contrôle conseillé (rapide, ne refait que ce qui aurait changé) :\n"
          f"  {P.CMD} scan \"{new}\"{P.opt_db(args.db)}\n"
          f"Le plan est à refaire ({P.CMD} plan) : l'ancien plan.csv contient encore les anciens chemins.")


# ----------------------------------------------------------------------------- main

@_S_.ferme_bases
def main_args(argv):
    ap = argparse.ArgumentParser(prog="trier.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan", help="Inventorie un ou plusieurs dossiers (lecture seule)")
    s.add_argument("roots", nargs="+")
    s.add_argument("--db", default=P.DB)
    s.add_argument("--batch", type=int, default=100, help="fichiers par appel exiftool")
    s.add_argument("--no-hash", action="store_true", help="sauter les empreintes (pas de doublons)")
    s.add_argument("--exclure", action="append", default=[], metavar="DOSSIER",
                   help="dossier à ne pas parcourir (répétable), ex. --exclure C:\\Windows")
    s.add_argument("--sans-comptage", action="store_true", help="ne pas pré-compter (pas de pourcentage)")
    s.set_defaults(func=cmd_scan)
    d = sub.add_parser("deplacer", help="Après un déplacement de dossier : met à jour les chemins dans la base")
    d.add_argument("--ancien", required=True, help="ancien emplacement (qui n'existe plus)")
    d.add_argument("--nouveau", required=True, help="nouvel emplacement")
    d.add_argument("--db", default=P.DB)
    d.set_defaults(func=cmd_deplacer)
    t = sub.add_parser("rattacher", help="Windows réinstallé sur le même PC : rattacher la base")
    t.add_argument("--db", default=P.DB)
    t.set_defaults(func=cmd_rattacher)
    r = sub.add_parser("rapport", help="Synthèse de la base")
    r.add_argument("--db", default=P.DB)
    r.add_argument("--top", type=int, default=15)
    r.add_argument("--exemples", action="store_true", help="afficher les noms de fichiers (sinon : leur dossier)")
    r.set_defaults(func=cmd_rapport)
    args = ap.parse_args(argv)
    from . import journal as _J_
    _J_.demarrer(args.cmd, getattr(args, "db", None), argv)
    with S.Verrou(args.db):                         # une seule commande écrit dans la base à la fois
        args.func(args)


@_S_.ferme_bases
def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")   # console Windows
    main_args(sys.argv[1:] if argv is None else argv)

