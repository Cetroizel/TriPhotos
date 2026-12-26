"""
classer — Étape 3 : le PLAN de classement (rien n'est copié ni déplacé).

Lit inventaire.db + regles.toml et décide, pour chaque photo/vidéo :
  - si elle est classée, écartée (doublon) ou exclue (cache, dossier exclu, catégorie ignorée) ;
  - sa date (la plus fiable parmi toutes ses copies) et sa catégorie ;
  - son chemin de destination, unique et compatible Windows.

    python trier.py plan

Produit :
  - un résumé à l'écran (que des NOMBRES : aucun nom de fichier) ;
  - plan.csv à ouvrir dans Excel (une ligne par fichier, reste sur ton PC) ;
  - la table « plan » dans la base, qu'utilisera l'étape « appliquer ».
Relance-le autant de fois que tu veux après avoir modifié regles.toml.
"""

import os
import re
import sys
import csv
import json
import shutil
import argparse
import sqlite3
import hashlib
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from . import socle as _S_
from . import inventaire as I
from . import chemins as P
from . import volumes as V

try:
    import tomllib
except ImportError:                       # Python < 3.11
    sys.exit("Python 3.11 ou plus récent est nécessaire (module tomllib).")

PLACEHOLDER = "A_DEFINIR"
CLASSABLE = I.MEDIA_KINDS | {"audio"}
CATEGORY_ORDER = ["corbeille", "stickers", "captures", "whatsapp", "videos", "photos", "images", "audio"]
DEFAULT_CATEGORIES = {"corbeille": "ignorer", "stickers": "ignorer", "captures": "2 Captures d'écran\\{annee}",
                      "whatsapp": "1 Photos et vidéos\\{base}", "videos": "1 Photos et vidéos\\{base}",
                      "photos": "1 Photos et vidéos\\{base}", "images": "3 Images diverses\\{annee}", "audio": "ignorer"}
EXT_FOR_MAGIC = {"jpeg": ".jpg", "png": ".png", "gif": ".gif", "webp": ".webp", "heic": ".heic",
                 "avif": ".avif", "bmp": ".bmp", "mp4": ".mp4", "mov": ".mov", "avi": ".avi",
                 "mkv": ".mkv", "mpegts": ".mts", "mpeg": ".mpg", "wmv": ".wmv", "cr3": ".cr3",
                 "jxl": ".jxl", "flv": ".flv"}
WIN_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
WIN_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
SCREENSHOT = re.compile(r"(^|[\\/])(screenshots?|captures? d.écran|capture d.écran)([\\/]|$)", re.I)
SCREENSHOT_NAME = re.compile(r"^(screenshot|capture d.écran|capture)[ _-]", re.I)
WHATSAPP = re.compile(r"whatsapp", re.I)
WHATSAPP_NAME = re.compile(r"^(IMG|VID|PTT|AUD|STK)-\d{8}-WA\d+", re.I)
STICKERS = re.compile(r"(^|[\\/])[^\\/]*stickers[^\\/]*([\\/]|$)|^STK-\d{8}-WA", re.I)

PHONE_COPY = re.compile(r"[\\/]sdcard[\\/]", re.I)      # copies faites par « trier.py telephone copier »
CSV_COLUMNS = ["action", "categorie", "date", "source_date", "alerte", "source", "destination",
               "taille_octets", "groupe", "raison"]

PLAN_SCHEMA = """
DROP TABLE IF EXISTS plan;
CREATE TABLE plan (
    src         TEXT PRIMARY KEY,
    action      TEXT NOT NULL,     -- copier | en_place | doublon | exclu
    categorie   TEXT,
    dest        TEXT,              -- chemin final (copier) ; NULL sinon
    sha256      TEXT,
    size        INTEGER,
    date        TEXT,
    date_source TEXT,
    alerte      TEXT,
    groupe      TEXT,              -- empreinte courte du contenu
    raison      TEXT,
    garde       TEXT               -- pour un doublon : le fichier conservé à sa place
);
CREATE TABLE IF NOT EXISTS plan_info (cle TEXT PRIMARY KEY, valeur TEXT);
"""


# ----------------------------------------------------------------------------- règles

CAT_RANK = {"photos": 0, "videos": 0, "whatsapp": 0, "captures": 1, "images": 2, "stickers": 3,
            "audio": 4, "corbeille": 5}
LOCAL_TIME_NAMES = [r"^G[XHP]\d", r"^GOPR", r"^DJI_"]       # GoPro, DJI


def _check_strings(obj, where=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            _check_strings(v, f"{where}.{k}" if where else k)
    elif isinstance(obj, list):
        for v in obj:
            _check_strings(v, where)
    elif isinstance(obj, str) and re.search(r"[\x00-\x1f]", obj):
        sys.exit(f"Erreur dans les règles ({where}) : caractère invisible dans « {obj!r} ».\n"
                 "Entre guillemets doubles, \\t \\n \\b… sont des codes spéciaux : écris le chemin entre "
                 "apostrophes 'C:\\temp', ou double les \\ (\"C:\\\\temp\").")


class Rules:
    def __init__(self, path):
        if not os.path.isfile(path):
            sys.exit(f"Fichier de règles introuvable : {path}")
        try:
            with open(path, "rb") as f:
                raw = tomllib.load(f)
        except tomllib.TOMLDecodeError as e:
            sys.exit(f"Erreur dans {path} : {e}\n(astuce : chemins entre apostrophes 'C:\\...')")
        _check_strings(raw)
        d, s = raw.get("destination", {}), raw.get("sources", {})
        self.racine = d.get("racine", PLACEHOLDER)
        self.racine_ok = bool(self.racine) and self.racine != PLACEHOLDER
        if self.racine_ok and not os.path.isabs(self.racine):
            sys.exit(f"racine doit être un chemin complet (ex. 'D:\\Phototheque'), pas « {self.racine} ».")
        self.dossier = d.get("dossier", "{annee}\\{annee}-{mois}")
        self.nom = d.get("nom", "{date}_{heure}_{nom}")
        self.exclure_emplacements = set(s.get("exclure_emplacements", []))
        self.exclure_dossiers = [_ncase(x) for x in s.get("exclure_dossiers", [])]
        self.inclure_toujours = [_ncase(x) for x in s.get("inclure_toujours", [])]
        self.categories = {**DEFAULT_CATEGORIES, **raw.get("categories", {})}
        self.par_dossier = {k.lower(): v for k, v in raw.get("categories_par_dossier", {}).items()}
        bad = {v for v in self.par_dossier.values() if v not in DEFAULT_CATEGORIES}
        if bad:
            sys.exit(f"categories_par_dossier : catégorie inconnue {', '.join(sorted(bad))} "
                     f"(possibles : {', '.join(DEFAULT_CATEGORIES)})")
        dt = raw.get("dates", {})
        self.date_systeme_seule = dt.get("date_systeme_seule", "9 À vérifier\\{base}")
        self.desaccord_jours = dt.get("desaccord_jours", 2)
        self.desaccord = dt.get("desaccord", "9 À vérifier\\{base}")
        self.heure_locale_marques = [m.lower() for m in dt.get("heure_locale_videos_marques", [])]
        self.date_telephone = bool(dt.get("date_telephone_fiable", True))
        self.heure_locale_noms = [re.compile(x, re.I) for x in dt.get("heure_locale_videos_noms", LOCAL_TIME_NAMES)]
        self.meme_image = raw.get("doublons", {}).get("meme_image_metadonnees_differentes", "plus_recente")
        if self.meme_image not in ("plus_recente", "toutes"):
            sys.exit(f"meme_image_metadonnees_differentes : « {self.meme_image} » inconnu "
                     "(valeurs possibles : 'plus_recente' ou 'toutes').")
        unknown = set(raw.get("categories", {})) - set(DEFAULT_CATEGORIES)
        if unknown:
            print(f"⚠ catégories inconnues dans les règles (ignorées) : {', '.join(sorted(unknown))}")


def _key(p):
    return os.path.normcase(os.path.normpath(p)).lower()


def _ncase(p):
    return os.path.normcase(os.path.normpath(p)).rstrip("\\/") + os.sep


def under(path, prefixes):
    p = os.path.normcase(os.path.normpath(path)) + os.sep
    return any(p.startswith(x) for x in prefixes)


# ----------------------------------------------------------------------------- décisions

def exclusion(r, rules):
    if rules.inclure_toujours and under(r["path"], rules.inclure_toujours):
        return None, None
    if under(r["path"], rules.exclure_dossiers):
        return "dossier exclu", None
    hint = I.location_hint(os.sep + I.rel_racine(r["path"], r["root"]))
    if hint and hint in rules.exclure_emplacements:
        return f"emplacement exclu : {hint}", hint
    return None, None


def category(r, rules=None):
    name, path = r["name"], r["path"]
    if name.lower().startswith(".trashed-"):
        return "corbeille"
    if rules is not None and rules.par_dossier and r["kind"] != "audio":
        parts = [p.lower() for p in re.split(r"[\\/]", os.path.dirname(path))]
        for motif, cat in rules.par_dossier.items():
            if any(motif in p for p in parts):
                return cat
    if r["kind"] in ("image", "photo") and (STICKERS.search(os.path.dirname(path)) or STICKERS.search(name)):
        return "stickers"
    if r["kind"] in ("image", "photo") and (SCREENSHOT.search(os.path.dirname(path)) or SCREENSHOT_NAME.match(name)):
        return "captures"
    if r["kind"] != "audio" and (WHATSAPP_NAME.match(name) or WHATSAPP.search(os.path.dirname(path))):
        return "whatsapp"
    return {"video": "videos", "photo": "photos", "raw": "photos", "image": "images", "audio": "audio"}[r["kind"]]


def exif(r):
    if "_exif" not in r:
        r["_exif"] = json.loads(r["exif_json"]) if r["exif_json"] else {}
    return r["_exif"]


def has_shot_date(r):
    e = exif(r)
    return bool(e.get("DateTimeOriginal") or e.get("SubSecDateTimeOriginal") or e.get("CreationDate"))


def fix_local_video_time(dt, src, keeper, rules):
    """Caméras (GoPro, DJI…) qui écrivent l'heure LOCALE là où la norme veut de l'UTC : exiftool
    a « converti » une heure déjà locale -> on annule cette conversion."""
    if not (src.split(":")[-1] in ("CreateDate", "MediaCreateDate", "TrackCreateDate") and keeper["kind"] == "video"):
        return dt, None
    e = exif(keeper)
    brand = f"{e.get('Make') or ''} {e.get('Model') or ''}".lower()
    if not (any(m in brand for m in rules.heure_locale_marques)
            or any(rx.search(keeper["name"]) for rx in rules.heure_locale_noms)):
        return dt, None
    fixed = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return fixed, "heure locale caméra corrigée (à vérifier)"


def choose_keeper(copies, rules):
    """Copie conservée parmi celles dont la catégorie n'est PAS ignorée : catégorie « souvenir »
    d'abord, puis date de prise de vue présente, plus grande (moins recompressée), hors emplacement
    technique, la plus récente (= version retouchée), puis le chemin (ordre stable)."""
    eligible = [r for r in copies if rules.categories.get(category(r, rules), "ignorer") != "ignorer"]

    def score(r):
        technical = bool(I.location_hint(os.sep + I.rel_racine(r["path"], r["root"])))
        return (CAT_RANK[category(r, rules)], not has_shot_date(r), -r["size"], technical, -r["mtime"], r["path"])
    return (sorted(eligible, key=score)[0] if eligible else None), eligible


def safe(name):
    n = WIN_BAD.sub("_", name).rstrip(" .") or "_"
    if os.path.splitext(n)[0].upper() in WIN_RESERVED:
        n = "_" + n
    return n


def dest_name(r, dt, rules):
    stem, ext = os.path.splitext(r["name"].rstrip(" ."))
    real = EXT_FOR_MAGIC.get(r["magic"])
    if real and (not ext or ext.lower() not in I.EXPECTED_EXT.get(r["magic"], {real})):
        if ext and not re.fullmatch(r"\.[A-Za-z0-9]{1,5}", ext):
            stem = r["name"].rstrip(" .")                 # « IMG-…-WA0014 » : pas une vraie extension
        ext = real                                        # « img9.png » (JPEG) -> « img9.jpg »
    fields = {"date": dt.strftime("%Y-%m-%d"), "heure": dt.strftime("%H%M%S"), "nom": stem,
              "annee": f"{dt.year:04d}", "mois": f"{dt.month:02d}"}
    return safe(rules.nom.format(**fields) + ext.lower())


def dest_dir(template, dt, rules):
    base = rules.dossier.format(annee=f"{dt.year:04d}", mois=f"{dt.month:02d}")
    rel = template.format(base=base, annee=f"{dt.year:04d}", mois=f"{dt.month:02d}")
    return os.path.join(*[safe(p) for p in re.split(r"[\\/]+", rel) if p])


class Unique:
    """Noms finaux uniques, sans tenir compte de la casse (NTFS), y compris face aux fichiers
    DÉJÀ présents dans la photothèque."""

    def __init__(self, taken=()):
        self.taken = {t.lower() for t in taken}

    def get(self, path):
        stem, ext = os.path.splitext(path)
        cand, i = path, 1
        while cand.lower() in self.taken:
            i += 1
            cand = f"{stem} ({i}){ext}"
        self.taken.add(cand.lower())
        return cand


def _ratio_ok(a, b):
    """Même image, tailles comparables : une modif de métadonnées ajoute quelques Ko ; une Motion Photo
    (photo + vidéo ajoutée) en ajoute des Mo -> ce n'est pas la « même » photo, on ne fusionne pas."""
    return abs(a - b) <= 128 * 1024


# ----------------------------------------------------------------------------- plan

def already_placed(db, rules):
    """{empreinte: chemin} des fichiers déjà placés dans CETTE photothèque par une application non annulée,
    et toujours présents avec la bonne taille. Sans cela, refaire le plan après une application (sans
    rescanner la photothèque) redonnerait de nouveaux noms « (2) » à tout ce qui est déjà copié."""
    if not rules.racine_ok or not db.execute("SELECT 1 FROM sqlite_master WHERE name='journal'").fetchone():
        return {}
    lib = _key(rules.racine)
    out = {}
    for d, sh, sz, mt, rac in db.execute("""SELECT j.dest, j.sha256, j.size, j.mtime, s.racine FROM journal j
                                   JOIN sessions s ON s.id=j.session
                                   WHERE s.annulee IS NULL AND j.status IN ('copie','deja_present')
                                   AND j.sha256 IS NOT NULL ORDER BY j.rowid"""):
        if sh in out or _key(rac or "") != lib:          # seulement CETTE photothèque (pas un essai)
            continue
        try:
            st = os.stat(d)
            if st.st_size == sz and (mt is None or abs(st.st_mtime - mt) <= 2):   # intact depuis la copie
                out[sh] = d
        except OSError:
            pass
    return out


def own_outputs(db, rows):
    """Dossiers PRODUITS par l'outil, à ne jamais reprendre comme sources : photothèques d'essai
    (sessions à échantillon) et tirages de souvenirs (dossier X accompagné de X_etat\\tirage.json).
    Sinon, inventorier tout un disque ferait entrer des copies d'essai ou des photos allégées."""
    out = []
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='sessions'").fetchone():
        for rac, filtre in db.execute("SELECT DISTINCT racine, filtre FROM sessions"):
            if rac and is_trial_filter(filtre):
                out.append((_ncase(rac), "photothèque d'essai (créée par l'outil)"))
    seen = {}

    def is_tirage(d):
        if d not in seen:
            seen[d] = os.path.isfile(os.path.join(d + "_etat", "tirage.json"))
        return seen[d]
    for d in {r["dir"] for r in rows}:
        cur = d
        for _ in range(6):                          # le tirage est à plat : quelques niveaux suffisent
            if is_tirage(cur):
                out.append((_ncase(cur), "tirage de souvenirs (photos allégées)"))
                break
            parent = os.path.dirname(cur)
            if parent == cur:
                break
            cur = parent
    return list(dict.fromkeys(out))


def build_plan(db, rules):
    present, _ = I.present_rows(db)
    lib_prefix = _ncase(rules.racine) if rules.racine_ok else None
    media = [dict(r) for r in present if not r["root"].startswith("android://") and r["kind"] in CLASSABLE]
    out = []

    def row(r, action, **kw):
        out.append({"src": r["path"], "action": action, "sha256": r["sha256"], "size": r["size"],
                    "groupe": "g-" + (r["sha256"] or "")[:12], **kw})

    # 0) ce qui est DÉJÀ dans la photothèque : sert de référence, n'est jamais recopié
    library = [r for r in media if lib_prefix and under(r["path"], [lib_prefix])]
    lib_by_sha = {r["sha256"]: r for r in library if r["sha256"]}
    for r in library:
        row(r, "en_place", raison="déjà dans la photothèque", categorie=category(r, rules))
    taken = [r["path"] for r in library]
    if lib_prefix and os.path.isdir(rules.racine):
        for dp, _, fns in os.walk(rules.racine):
            taken += [os.path.join(dp, f) for f in fns]

    # 1) exclusions ; un original UNIQUE d'appareil photo n'est jamais exclu en silence
    others = [r for r in media if not (lib_prefix and under(r["path"], [lib_prefix]))]
    excluded, candidates = [], []
    liens = I.autres_chemins(db)
    own = own_outputs(db, others + [a for r in others for a in I.autres_noms(r, liens)])

    def motif(r):
        why, hint = exclusion(r, rules)
        return why or next((label for p, label in own if under(r["path"], [p])), None), hint

    def ignoree(r):
        return rules.categories[category(r, rules)] == "ignorer"
    for r in others:
        why, hint = motif(r)
        (excluded if why else candidates).append((r, why, hint))
        if why or ignoree(r):                          # le même fichier est-il AUSSI rangé dans un dossier gardé ?
            autre = next((a for a in I.autres_noms(r, liens) if not motif(a)[0] and not ignoree(a)
                          and not (lib_prefix and under(a["path"], [lib_prefix]))), None)
            if autre:
                candidates.append((autre, None, None))
    kept_sha = {r["sha256"] for r, _, _ in candidates if r["sha256"]} | set(lib_by_sha)
    pool = [r for r, _, _ in candidates]
    for r, why, hint in excluded:
        if hint and exif(r).get("Model") and r["sha256"] not in kept_sha:
            r["_sauve"] = hint
            pool.append(r)
            kept_sha.add(r["sha256"])
        else:
            row(r, "exclu", raison=why, categorie=category(r, rules))

    # 2) doublons exacts
    groups = defaultdict(list)
    for r in pool:
        groups[r["sha256"] or "sans:" + r["path"]].append(r)
    # 3) même image, métadonnées différentes : fusion seulement si tailles comparables
    #    (une Motion Photo = même image + une vidéo ajoutée : beaucoup plus grosse -> PAS fusionnée)
    if rules.meme_image != "toutes":
        by_pix = defaultdict(list)
        for key, rs in groups.items():
            ih = next((exif(r).get("ImageDataHash") for r in rs if exif(r).get("ImageDataHash")), None)
            if ih:
                by_pix[ih].append(key)
        for keys in by_pix.values():
            keys.sort(key=lambda k: -max(r["size"] for r in groups[k]))
            while len(keys) > 1:
                head = keys.pop(0)
                hsize = max(r["size"] for r in groups[head])
                for k in [k for k in keys if _ratio_ok(hsize, max(r["size"] for r in groups[k]))]:
                    keys.remove(k)
                    for r in groups.pop(k):
                        r["_meta_of"] = head
                        groups[head].append(r)

    # 4) décisions (les noms sont attribués ensuite, dans un ordre stable)
    decisions = []
    for key, rs in groups.items():
        lib = lib_by_sha.get(rs[0]["sha256"]) if not key.startswith("sans:") else None
        if lib is None:
            lib = next((lib_by_sha[r["sha256"]] for r in rs if r["sha256"] in lib_by_sha), None)
        if lib is not None:
            for r in rs:
                row(r, "doublon", raison="déjà dans la photothèque", garde=lib["path"], categorie=category(r, rules))
            continue
        keeper, eligible = choose_keeper(rs, rules)
        if keeper is None:                                  # toutes les copies sont d'une catégorie ignorée
            for r in rs:
                row(r, "exclu", raison=f"catégorie « {category(r, rules)} » ignorée", categorie=category(r, rules))
            continue
        src, dt, cands, _ = I.best_date(rs)                  # la date vient de TOUTES les copies
        alerts = []
        cat = category(keeper, rules)
        if src == "systeme" and rules.date_telephone and any(PHONE_COPY.search(r["path"]) for r in rs):
            src = "telephone"          # date d'enregistrement sur le téléphone, conservée à la copie
        if dt is None:
            dt, src = datetime(1970, 1, 1), "aucune"
            alerts.append("aucune date")
        dt, fixed = fix_local_video_time(dt, src or "", keeper, rules)
        if fixed:
            alerts.append(fixed)
        ex = [d for s, d in cands if s.startswith("exif")]
        fn = [d for s, d in cands if s == "nom_fichier"]
        if src and src.startswith("exif") and fn and ex:
            gap = (fn[0] - ex[0]).days                      # > 0 : le nom est postérieur à la prise de vue
            received = any(WHATSAPP_NAME.match(r["name"]) or WHATSAPP.search(os.path.dirname(r["path"])) for r in rs)
            if (gap < -rules.desaccord_jours) or (gap > rules.desaccord_jours and not received):
                alerts.append(f"EXIF ≠ nom de fichier ({abs(gap)} j)")
        if src and src.startswith("exif") and I.suspicious_exif(dt):
            alerts.append("date EXIF par défaut (horloge non réglée ?)")
        target = rules.categories[cat]
        if "_sauve" in keeper:
            target, reason = rules.date_systeme_seule, f"seul exemplaire, trouvé dans : {keeper['_sauve']}"
        elif src in ("systeme", "aucune") and cat not in ("captures", "images", "stickers"):
            target, reason = rules.date_systeme_seule, "date peu fiable"
        elif any(a.startswith(("EXIF ≠", "date EXIF par défaut", "heure locale")) for a in alerts):
            target, reason = rules.desaccord, "dates à vérifier"
        else:
            reason = None
        decisions.append((dt, keeper["path"], keeper, rs, cat, src, alerts, target, reason))

    uniq = Unique(taken)
    root = rules.racine if rules.racine_ok else "<racine>"
    placed = already_placed(db, rules)
    for dt, _, keeper, rs, cat, src, alerts, target, reason in sorted(decisions, key=lambda d: (d[0], d[1])):
        # déjà copié par une application précédente (et toujours là) : même destination, pas de « (2) »
        # (empreinte du fichier GARDÉ seulement : une variante « métadonnées différentes » n'est pas lui)
        dest = placed.get(keeper["sha256"]) if keeper["sha256"] else None
        dest = dest or \
            uniq.get(os.path.join(root, dest_dir(target, dt, rules), dest_name(keeper, dt, rules)))
        common = dict(categorie=cat, date=dt.isoformat(sep=" ", timespec="seconds"), source_date=src,
                      alerte="; ".join(alerts))
        row(keeper, "copier", destination=dest, raison=reason, **common)
        for r in rs:
            if r["path"] == keeper["path"]:
                continue
            why = "même image, métadonnées différentes" if "_meta_of" in r else "doublon exact"
            row(r, "doublon", raison=why, garde=keeper["path"], **common)
    return out


def phone_orphans(db, plan, details=None):
    """Contenu du téléphone qui n'arriverait PAS dans la photothèque (hors catégories ignorées).
    details : liste à remplir de (raison, chemin sur le téléphone) pour les exports."""
    present, _ = I.present_rows(db)
    phone_rows = defaultdict(list)
    for r in present:
        if r["root"].startswith("android://") and r["sha256"] and r["kind"] in CLASSABLE and r["kind"] != "corbeille":
            phone_rows[r["sha256"]].append(r["path"])
    phone = set(phone_rows)
    # Copie réussie vers le PC et toujours présente : son sort est décidé par le plan ou signalé
    # ailleurs (« contenu illisible », audio sans empreinte côté PC…) -> pas « absent du PC ».
    copied_present = set()
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='android_copies2'").fetchone():
        pc_sha = {_key(r["path"]): r["sha256"] for r in present if not r["root"].startswith("android://")}
        # la copie doit être là ET ne pas avoir été modifiée depuis (empreinte différente = contenu perdu)
        copied_present = {(src, ver) for src, ver, d in
                          db.execute("SELECT src, version, dest FROM android_copies2 WHERE status='ok'")
                          if d and _key(d) in pc_sha and pc_sha[_key(d)] in (None, ver)}
    by_sha = defaultdict(list)
    for p in plan:
        if p["sha256"]:
            by_sha[p["sha256"]].append(p)
    # copies faites depuis un téléphone : si c'est CETTE copie que tes règles excluent, c'est un choix
    phone_copies = set()
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='android_copies2'").fetchone():
        phone_copies = {_key(d) for (d,) in db.execute("SELECT dest FROM android_copies2 WHERE status='ok'")}
    # contenus confiés au ménage (leur copie a pu être écartée) : dans la photothèque pour toujours
    try:
        confied = I.S.confies(db)
    except I.S.RegistreIllisible:
        confied = set()
    if confied and db.execute("SELECT 1 FROM sqlite_master WHERE name='journal'").fetchone():
        # seulement s'il est encore DANS la photothèque (une perte doit rester signalée)
        here = {sh for d, sh in db.execute("SELECT dest, sha256 FROM journal WHERE status IN ('copie','deja_present')")
                if sh in confied and d and os.path.isfile(d)}
        confied = here
    out = Counter()
    # Média du téléphone SANS empreinte (scan --sans-empreinte, lot en échec) : seule une copie réussie, encore là
    # avec la même taille (ou déjà classée dans la photothèque), prouve qu'il est arrivé.
    tailles_pc = {_key(r["path"]): r["size"] for r in present if not r["root"].startswith("android://")}
    a_journal = db.execute("SELECT 1 FROM sqlite_master WHERE name='journal'").fetchone()
    a_menage = db.execute("SELECT 1 FROM sqlite_master WHERE name='menage_fichiers'").fetchone()
    copies = defaultdict(list)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='android_copies2'").fetchone():
        for src, d in db.execute("SELECT src, dest FROM android_copies2 WHERE status='ok'"):
            copies[src].append(d)

    def arrive(r):
        for d in copies[r["path"]]:
            if tailles_pc.get(_key(d)) == r["size"]:
                return True
            if a_menage and db.execute("SELECT 1 FROM menage_fichiers WHERE src=? COLLATE NOCASE AND taille=? "
                                       "AND etat IN ('ecarte','purge')", (d, r["size"])).fetchone():
                return True                              # écartée par le ménage : son contenu est confié, donc suivi
            if a_journal and any(os.path.isfile(x) and os.path.getsize(x) == r["size"] for (x,) in db.execute(
                    "SELECT dest FROM journal WHERE src=? AND size=? AND status IN ('copie','deja_present')",
                    (d, r["size"]))):
                return True
        return False
    sans = "média du téléphone sans empreinte, copie non faite ou disparue"
    for r in present:
        if r["root"].startswith("android://") and not r["sha256"] and r["kind"] in CLASSABLE and not arrive(r):
            out[sans] += 1
            if details is not None:
                details.append((sans, r["path"]))
    for s in phone:
        if s in confied:
            continue
        ps = by_sha.get(s)
        if not ps:
            if not any((src, s) in copied_present for src in phone_rows[s]):
                out["contenu du téléphone absent du PC (copie non faite ?)"] += 1
                if details is not None:
                    details.append(("contenu du téléphone absent du PC (copie non faite ?)", phone_rows[s][0]))
        elif not any(p["action"] in ("copier", "doublon", "en_place") for p in ps) and \
                not any((p.get("raison") or "").startswith("catégorie") for p in ps) and \
                not any(_key(p["src"]) in phone_copies for p in ps):
            out["contenu du téléphone exclu par un dossier/emplacement exclu"] += 1
            if details is not None:
                details.append(("contenu du téléphone exclu par un dossier/emplacement exclu", phone_rows[s][0]))
    return out


def write_outputs(db, plan, rules, csv_path, orphans, missing=None):
    order = {"copier": 0, "en_place": 1, "doublon": 2, "exclu": 3}
    tmp = csv_path + ".tmp"
    try:
        os.makedirs(os.path.dirname(os.path.abspath(csv_path)), exist_ok=True)
        with open(tmp, "w", newline="", encoding="utf-8-sig") as f:      # utf-8-sig : accents OK dans Excel
            w = csv.writer(f, delimiter=";")                              # ; : séparateur d'Excel en français
            w.writerow(CSV_COLUMNS)
            for p in sorted(plan, key=lambda p: (order[p["action"]], p.get("destination") or "", p["src"])):
                w.writerow([p["action"], p.get("categorie") or "", p.get("date") or "", p.get("source_date") or "",
                            p.get("alerte") or "", p["src"], p.get("destination") or p.get("garde") or "",
                            p["size"], p["groupe"], p.get("raison") or ""])
        os.replace(tmp, csv_path)
    except PermissionError:
        try:
            os.remove(tmp)
        except OSError:
            pass
        sys.exit(f"Impossible d'écrire {csv_path} : il est sans doute ouvert dans Excel. Ferme-le et relance.\n"
                 "(Le plan précédent n'a pas été modifié.)")
    except OSError as e:
        try:
            os.remove(tmp)
        except OSError:
            pass
        sys.exit(f"Impossible d'écrire {csv_path} ({e.strerror or type(e).__name__}) : vérifiez le dossier "
                 "ou le disque, ou choisissez un autre --csv. (Le plan précédent n'a pas été modifié.)")
    # la base n'est mise à jour qu'APRÈS le CSV : les deux restent toujours d'accord
    db.executescript(PLAN_SCHEMA)
    db.executemany("""INSERT INTO plan (src, action, categorie, dest, sha256, size, date, date_source, alerte,
                      groupe, raison, garde) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                   [(p["src"], p["action"], p.get("categorie"), p.get("destination"), p["sha256"], p["size"],
                     p.get("date"), p.get("source_date"), p.get("alerte"), p["groupe"], p.get("raison"),
                     p.get("garde")) for p in plan])
    db.executemany("INSERT OR REPLACE INTO plan_info VALUES (?,?)",
                   [("cree", datetime.now().isoformat(timespec="seconds")), ("racine", rules.racine),
                    ("racine_definie", "1" if rules.racine_ok else "0"),
                    ("orphelins_telephone", str(sum(orphans.values()))),
                    ("non_pris_en_compte", json.dumps(dict(missing or {}), ensure_ascii=False)),
                    ("epoque_inventaire", str(I.S.epoque(db, "inventaire")))])
    I.S.bump(db)
    db.commit()


LIENS_ANCIENS = "liens durs vus par un scan d'une ancienne version (relance le scan de ces disques, puis le plan)"


def unclassified(db, rules=None):
    """Médias que le plan ne peut pas prendre en compte (hors dossiers et emplacements exclus par les règles)."""
    present, _ = I.present_rows(db)
    out, liens = Counter(), I.autres_chemins(db)
    n = I.alias_non_notes(db)
    if n:
        out[LIENS_ANCIENS] = n
    garde = {r["sha256"] for r in present if r["sha256"] and (rules is None or not exclusion(r, rules)[0])}
    for r in I.liens_orphelins(db, present):
        if r["sha256"] not in garde and (rules is None or not exclusion(r, rules)[0]):
            out["liens durs dont l'autre nom a disparu (relance le scan de TOUS les disques sources, puis le plan)"] += 1
    for r in present:
        if r["root"].startswith("android://"):
            continue
        if rules is not None and all(exclusion(x, rules)[0] for x in [r, *I.autres_noms(r, liens)]):
            continue
        if r["kind"] == "autre" and r["ext"] in I.NON_GERES_EXT:
            out["archives et formats non gérés (.zip, .psd…), jamais ouverts : ils peuvent contenir des photos"] += 1
        elif r["kind"] == "cloud" and os.path.splitext(r["name"])[1].lower() in I.MEDIA_EXT:
            out["en ligne uniquement (OneDrive…), extension média"] += 1
        elif r["kind"] == I.TO_IDENTIFY:
            out["pas encore identifiés (scan interrompu ?)"] += 1
        elif r["kind"] == "corrompu?":
            out["extension média mais contenu illisible (ex. stickers animés WhatsApp)"] += 1
        elif r["kind"] in I.MEDIA_KINDS and r["magic"] is None:
            out["illisibles au dernier scan"] += 1
    return out


def summary(plan, rules, missing=None):
    H = I.human
    acts = Counter(p["action"] for p in plan)
    size = Counter()
    for p in plan:
        size[p["action"]] += p["size"]
    print(f"=== Plan : {len(plan)} fichiers examinés ===")
    print(f"  à classer      : {acts['copier']:7d}  {H(size['copier']):>10s}")
    if acts["en_place"]:
        print(f"  déjà classés   : {acts['en_place']:7d}  {H(size['en_place']):>10s}")
    print(f"  doublons       : {acts['doublon']:7d}  {H(size['doublon']):>10s}   (une seule copie gardée)")
    print(f"  exclus         : {acts['exclu']:7d}  {H(size['exclu']):>10s}")

    print("\n--- Où iraient les fichiers classés ---")
    dest = Counter()
    for p in plan:
        if p["action"] == "copier":
            rel = os.path.relpath(p["destination"], rules.racine if rules.racine_ok else "<racine>")
            dest[rel.split(os.sep)[0]] += 1
    for d, n in dest.most_common():
        print(f"  {n:7d}  {d}")

    print("\n--- Par année (fichiers classés) ---")
    years = Counter(p["date"][:4] for p in plan if p["action"] == "copier")
    print("  " + "   ".join(f"{y}: {n}" for y, n in sorted(years.items())))

    print("\n--- Source de la date (fichiers classés) ---")
    for s, n in Counter((p["source_date"] or "").split(":")[0] for p in plan if p["action"] == "copier").most_common():
        print(f"  {n:7d}  {s}")

    alerts = Counter()
    for p in plan:
        if p["action"] == "copier":
            for a in filter(None, (p.get("alerte") or "").split("; ")):
                alerts[re.sub(r"\(\d+ j\)", "", a).strip()] += 1
    if alerts:
        print("\n--- Alertes (fichiers classés) ---")
        for a, n in alerts.most_common():
            print(f"  {n:7d}  {a}")
    rescued = sum(1 for p in plan if p["action"] == "copier" and (p.get("raison") or "").startswith("seul exemplaire"))
    if rescued:
        print(f"  {rescued:7d}  photos d'appareil trouvées SEULEMENT dans un emplacement exclu -> « À vérifier »")

    print("\n--- Exclusions ---")
    for r, n in Counter(p["raison"] for p in plan if p["action"] == "exclu").most_common():
        print(f"  {n:7d}  {r}")

    if missing:
        print("\n--- ⚠ NON pris en compte par le plan (à regarder) ---")
        for k, n in missing.most_common():
            print(f"  {n:7d}  {k}")

    longp = sum(1 for p in plan if p["action"] == "copier" and len(p["destination"]) > 240)
    if longp:
        print(f"\n⚠ {longp} chemins de destination dépassent 240 caractères : raccourcis la racine ou le modèle de nom.")
    if rules.racine_ok:
        probe = rules.racine
        while probe and not os.path.isdir(probe) and os.path.dirname(probe) != probe:
            probe = os.path.dirname(probe)
        if os.path.isdir(probe):
            free = shutil.disk_usage(probe).free
            print(f"\nEspace libre sur la destination : {H(free)} pour {H(size['copier'])} à copier -> "
                  + ("suffisant" if free > size["copier"] + 2 * 2**30 else "INSUFFISANT"))
    else:
        print("\n⚠ racine non définie dans regles.toml : le plan est un aperçu ; « appliquer » sera refusé.")


def check_racine(db, rules):
    """La photothèque ne doit pas CONTENIR un dossier scanné (sinon les sources seraient prises pour
    des fichiers déjà classés)."""
    if not rules.racine_ok:
        return
    lib = _ncase(rules.racine)
    for (roots,) in db.execute("SELECT roots FROM runs"):
        for r in json.loads(roots):
            if not r.startswith("android://") and _ncase(r).startswith(lib) and _ncase(r) != lib:
                sys.exit(f"La racine « {rules.racine} » contient un dossier scanné (« {r} »).\n"
                         "Choisis une racine À CÔTÉ des sources, par exemple un autre dossier ou un autre disque.")


def moved_racine_message(db, racine):
    new = V.moved_library(db, racine)
    if new:
        return (f"la photothèque déjà commencée est maintenant sous {new} (le disque a changé de lettre), "
                f"mais regles.toml dit encore racine = '{racine}' : corrige-le, puis relance le plan")
    return None


def cmd_plan(args):
    rules = Rules(args.regles)
    db = I.open_db(args.db, create=False)
    check_racine(db, rules)
    msg = moved_racine_message(db, rules.racine) if rules.racine_ok else None
    if msg:
        print(f"⚠ {msg}.")
    plan = build_plan(db, rules)
    if not plan:
        sys.exit("Aucun média à classer dans la base (lancez d'abord « trier.py scan »).")
    if rules.racine_ok and os.path.isdir(rules.racine) and not I.S.is_marked_P(rules.racine) and \
            db.execute("SELECT 1 FROM sqlite_master WHERE name='sessions'").fetchone() and any(
                not is_trial_filter(f) and _key(r or "") == _key(rules.racine)
                for r, f in db.execute("SELECT racine, filtre FROM sessions WHERE annulee IS NULL")):
        try:                                          # photothèque créée avant les marqueurs : on la marque
            I.S.poser_marqueur_P(rules.racine, db.execute("SELECT valeur FROM meta WHERE cle='base_id'").fetchone()[0])
        except OSError as e:
            print(f"⚠ Impossible de poser le marqueur de la photothèque ({type(e).__name__}).")
    orphans = phone_orphans(db, plan)
    missing = unclassified(db, rules)
    write_outputs(db, plan, rules, args.csv, orphans, missing)
    missing = missing + orphans
    summary(plan, rules, missing)
    print(f"\nDétail fichier par fichier : {os.path.abspath(args.csv)}  (s'ouvre dans Excel)")
    print("Rien n'a été copié ni déplacé. Modifie regles.toml et relance pour ajuster.")


# ----------------------------------------------------------------------------- appliquer

JOURNAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY, started TEXT, finished TEXT, racine TEXT, filtre TEXT, annulee TEXT
);
CREATE TABLE IF NOT EXISTS journal (
    session INTEGER, src TEXT, dest TEXT,
    sha256 TEXT,          -- empreinte du fichier PLACÉ (toujours calculée)
    size INTEGER, mtime REAL,
    status TEXT,          -- en_cours | copie | deja_present | erreur | annule | retire | retire_dp
    message TEXT, at TEXT
);
CREATE INDEX IF NOT EXISTS ix_journal_dest ON journal(dest);
CREATE INDEX IF NOT EXISTS ix_journal_session ON journal(session);
"""
PART = ".part~"
LOCK = ".appliquer.lock"


def sha_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _inside(path, root):
    try:
        return os.path.commonpath([_key(path), _key(root)]) == _key(root)
    except ValueError:                       # lecteurs différents
        return False


def _err(e):
    """Message d'erreur SANS chemin de fichier (confidentialité, et lisible)."""
    if isinstance(e, OSError):
        return f"{type(e).__name__}: {e.strerror or e.errno}"
    return str(e)


def sample(rows, per_group):
    """Échantillon représentatif et STABLE : jusqu'à N fichiers par (catégorie, année, à vérifier ?)."""
    groups = defaultdict(list)
    for r in rows:
        groups[(r["categorie"], (r["date"] or "")[:4], bool(r["raison"]))].append(r)
    out = []
    for key in sorted(groups):
        g = sorted(groups[key], key=lambda r: hashlib.md5(r["src"].encode("utf-8", "replace"), usedforsecurity=False).hexdigest())
        out += g[:per_group]
    return out


def remap(dest, old_root, new_root):
    """Chemin du plan -> même chemin relatif sous une autre racine, sans jamais en sortir."""
    if not new_root:
        return dest
    rel = os.path.relpath(os.path.normpath(dest), os.path.normpath(old_root))
    if os.path.isabs(rel) or rel == os.pardir or rel.startswith(os.pardir + os.sep):
        raise ValueError("destination hors de la racine du plan")
    out = os.path.join(new_root, rel)
    if not _inside(out, new_root):
        raise ValueError("destination hors de la racine d'essai")
    return out


def _place(tmp, dest):
    """Met tmp à sa place SANS jamais écraser (échoue si dest existe, même apparu entre-temps)."""
    if os.name == "nt":
        os.rename(tmp, dest)                 # Windows : FileExistsError si dest existe
    else:
        try:
            os.link(tmp, dest)               # échoue si dest existe
            os.unlink(tmp)
        except (OSError, NotImplementedError):
            if os.path.lexists(dest):
                raise FileExistsError(17, "destination apparue entre-temps")
            os.rename(tmp, dest)


def _copy_birthtime(src, dest):
    """Windows : la date de CRÉATION de la copie = celle de l'original (best effort)."""
    if os.name != "nt":
        return
    try:
        import ctypes
        from ctypes import wintypes
        st = os.stat(src)
        t = getattr(st, "st_birthtime", None) or st.st_ctime
        ft = int(t * 10_000_000) + 116444736000000000
        k32 = ctypes.windll.kernel32
        k32.CreateFileW.restype = wintypes.HANDLE
        h = k32.CreateFileW(dest, 0x0100, 0x7, None, 3, 0x02000000, None)   # FILE_WRITE_ATTRIBUTES
        if h in (None, wintypes.HANDLE(-1).value):
            return
        try:
            c = wintypes.FILETIME(ft & 0xFFFFFFFF, ft >> 32)
            k32.SetFileTime(h, ctypes.byref(c), None, None)
        finally:
            k32.CloseHandle(h)
    except Exception:
        pass


def _owned_elsewhere(db, dest, session):
    """Une AUTRE session encore active compte-t-elle sur ce fichier ?"""
    for (other,) in db.execute("""SELECT j.session FROM journal j JOIN sessions s ON s.id=j.session
                                  WHERE j.dest=? COLLATE NOCASE AND j.session<>? AND s.annulee IS NULL
                                  AND j.status IN ('copie','deja_present','en_cours')""", (dest, session)):
        return other
    return None


def _lock(racine):
    path = os.path.join(racine, LOCK)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, f"{os.getpid()} {_now()}".encode())
        os.close(fd)
        return path
    except FileExistsError:
        sys.exit(f"Une autre application semble en cours sur cette photothèque (verrou {LOCK} présent).\n"
                 f"Si ce n'est pas le cas (plantage, fenêtre fermée), supprime ce fichier :\n  {path}")


def journal_schema(db):
    db.executescript(JOURNAL_SCHEMA)
    if "racine_origine" not in {r[1] for r in db.execute("PRAGMA table_info(sessions)")}:
        # racine au moment de la création (sessions.racine suit le disque s'il change de lettre)
        db.execute("ALTER TABLE sessions ADD COLUMN racine_origine TEXT")
        db.commit()


def _oter_temporaire(p):
    """Retire NOTRE fichier temporaire, même en lecture seule (attribut hérité de l'original)."""
    import stat as st_
    if os.path.lexists(p):
        os.chmod(p, st_.S_IWRITE | st_.S_IREAD)
        os.remove(p)


def _autre_phototheque_garee(db, racine):
    """LA photothèque de ce plan (même chemin) vit sur un disque débranché : on n'en commence pas une seconde. Une
    copie faite sous un AUTRE chemin (essai complet sur une clé…) ne bloque pas."""
    def fin(p):
        return os.sep + os.path.normcase(p.split("]", 1)[1] if V.is_parked(p) else os.path.splitdrive(p)[1]).strip("\\/")
    for i, rac, filtre, orig in db.execute(
            "SELECT id, racine, filtre, racine_origine FROM sessions WHERE annulee IS NULL ORDER BY id DESC"):
        if V.is_parked(rac) and not is_trial_filter(filtre) and (
                (orig and _key(orig) == _key(racine)) or fin(racine).endswith(fin(rac))):
            return (f"ta photothèque (session {i}) est sur un disque débranché : {rac}. Rebranche-le. Pour en commencer "
                    f"exprès une AUTRE sous {racine}, ajoute --forcer")
    return None


def cmd_appliquer(args):
    db = I.open_db(args.db, create=False)
    journal_schema(db)
    info = dict(db.execute("SELECT cle, valeur FROM plan_info").fetchall()) if \
        db.execute("SELECT 1 FROM sqlite_master WHERE name='plan_info'").fetchone() else {}
    rows = db.execute("SELECT * FROM plan WHERE action='copier'").fetchall() if info else []
    if not rows:
        sys.exit("Aucun plan à appliquer : lance d'abord « trier.py plan ».")
    plan_root = info.get("racine", "")
    trial_root = _S_.chemin_saisi(args.racine) if args.racine else None
    if trial_root and info.get("racine_definie") == "1" and _key(trial_root) == _key(plan_root):
        trial_root = None                                  # même racine que le plan : pas un essai
    if trial_root and info.get("racine_definie") == "1" and (_inside(trial_root, plan_root) or _inside(plan_root, trial_root)):
        sys.exit("La racine d'essai doit être À CÔTÉ de la vraie photothèque, ni dedans ni au-dessus.")
    if args.echantillon and not trial_root:
        sys.exit("Un échantillon s'applique dans une racine d'ESSAI séparée : ajoute --racine <dossier d'essai>.\n"
                 "(sinon l'essai se mélangerait à la vraie photothèque)")
    if info.get("racine_definie") != "1" and not trial_root:
        sys.exit("La racine n'est pas définie dans regles.toml : remplis-la puis relance le plan.")

    problems = []
    if int(info.get("orphelins_telephone", "0") or 0):
        problems.append(f"{info['orphelins_telephone']} contenus du téléphone n'arriveraient pas dans la photothèque")
    moved = moved_racine_message(db, plan_root) if info.get("racine_definie") == "1" and not trial_root else None
    if moved:
        problems.append(moved)
    garee = _autre_phototheque_garee(db, plan_root) if not trial_root and not args.echantillon else None
    if garee:
        problems.append(garee)
    parked = sum(1 for r in rows if V.is_parked(r["src"]))
    if parked:
        problems.append(f"{parked} fichiers sont sur un disque débranché (chemins « [disque débranché …] ») : "
                        "rebranche-le, puis relance le plan")
    last_scan = db.execute("SELECT MAX(COALESCE(finished, started)) FROM runs").fetchone()[0] or ""
    if last_scan > info.get("cree", "") or plan_perime(db, info):
        problems.append("un scan a eu lieu (ou s'est terminé) APRÈS le plan : relance « trier.py plan »")
    if problems and trial_root:
        print("⚠ (essai : non bloquant)\n  - " + "\n  - ".join(problems))
    elif problems and not args.forcer:
        sys.exit("Application refusée :\n  - " + "\n  - ".join(problems) + "\n(--forcer pour passer outre)")

    if args.annee:
        rows = [r for r in rows if (r["date"] or "").startswith(str(args.annee))]
    if args.echantillon:
        rows = sample(rows, args.echantillon)
    racine = trial_root or plan_root
    anchor = os.path.splitdrive(os.path.abspath(racine))[0] + os.sep if os.name == "nt" else os.sep
    if not os.path.isdir(anchor):
        sys.exit(f"Lecteur introuvable pour {racine} (disque débranché ?)")
    try:
        todo = [(r, remap(r["dest"], plan_root, trial_root)) for r in rows]
    except ValueError as e:
        sys.exit(f"Plan incohérent avec la racine : {e}. Relance « trier.py plan ».")
    need = sum(r["size"] for r, d in todo if not os.path.isfile(d))
    os.makedirs(racine, exist_ok=True)
    free = shutil.disk_usage(racine).free
    print(f"À traiter : {len(todo)} fichiers, dont {I.human(need)} à copier  ->  {racine}")
    if free < need + 2 * 2**30:
        sys.exit(f"Espace insuffisant : {I.human(free)} libres pour {I.human(need)} (+ 2 Go de marge).")

    V.record(db, [racine])                        # disque de la photothèque : suivi s'il change de lettre
    lock = _lock(racine)
    filtre = json.dumps({"echantillon": args.echantillon, "annee": args.annee}, ensure_ascii=False)
    prev = db.execute("""SELECT id FROM sessions WHERE finished IS NULL AND annulee IS NULL AND racine=? AND filtre=?
                         ORDER BY id DESC LIMIT 1""", (racine, filtre)).fetchone()
    if prev:
        session = prev[0]
        print(f"Reprise de la session {session} interrompue.")
    else:
        session = db.execute("INSERT INTO sessions (started, racine, filtre, racine_origine) VALUES (?,?,?,?)",
                             (_now(), racine, filtre, racine)).lastrowid
    I.S.bump(db, "phototheque")                 # la photothèque change : contrôles antérieurs périmés
    _invalider(db, racine)
    db.commit()
    if not args.echantillon and not trial_root:
        try:                                          # marqueur posé SUR le disque : protège même sans la base
            os.makedirs(racine, exist_ok=True)
            I.S.poser_marqueur_P(racine, db.execute("SELECT valeur FROM meta WHERE cle='base_id'").fetchone()[0])
        except (OSError, TypeError) as e:
            print(f"⚠ Impossible de poser le marqueur de la photothèque ({type(e).__name__}).")
    # fichiers temporaires laissés par un arrêt brutal : connus grâce aux lignes « en_cours »
    for i, d in db.execute("SELECT rowid, dest FROM journal WHERE status='en_cours'").fetchall():
        try:
            if os.path.lexists(d + PART):              # pas encore placé : un fichier à cet endroit n'est pas le nôtre
                db.execute("UPDATE journal SET sha256=NULL WHERE rowid=?", (i,))
                db.commit()
            _oter_temporaire(d + PART)
        except OSError:
            pass
    known = {}                                       # déjà placés et vérifiés par une session active
    for d, sz, mt, sh in db.execute("""SELECT j.dest, j.size, j.mtime, j.sha256 FROM journal j JOIN sessions s
                                       ON s.id=j.session WHERE s.annulee IS NULL AND j.status IN ('copie','deja_present')"""):
        known[_key(d)] = (sz, mt, sh)

    pr = I.Progress("copie", total=len(todo), unit="fichiers", total_bytes=sum(r["size"] for r, _ in todo))
    stats = Counter()
    try:
        for r, dest in todo:
            tmp, status, msg, placed_sha = None, "erreur", None, None
            # ligne laissée par une coupure : elle est soldée, jamais doublée
            coupe = db.execute("SELECT rowid, sha256 FROM journal WHERE session=? AND src=? AND dest=? AND "
                               "status='en_cours'", (session, r["src"], dest)).fetchone()
            jid = coupe[0] if coupe else None
            entame = False
            try:
                if not os.path.isfile(r["src"]):
                    raise RuntimeError("source introuvable (déplacée ou supprimée depuis le plan ?)")
                if os.path.getsize(r["src"]) != r["size"]:
                    raise RuntimeError("source modifiée depuis le plan : relance scan puis plan")
                if os.path.lexists(dest):
                    k = known.get(_key(dest))
                    st = os.stat(dest)
                    if k and k[0] == st.st_size and k[1] == st.st_mtime and (not r["sha256"] or k[2] == r["sha256"]):
                        placed_sha = k[2]                      # déjà vérifié : pas de relecture
                    else:
                        placed_sha = sha_file(dest) if os.path.isfile(dest) else None
                        want = r["sha256"] or sha_file(r["src"])
                        if placed_sha != want:
                            raise RuntimeError("destination déjà occupée par un AUTRE fichier : rien n'est écrasé")
                    status = "deja_present"
                    if coupe and coupe[1] and coupe[1] == placed_sha:
                        status = "copie"                       # placé par nous juste avant la coupure
                else:
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    entame = True
                    if jid:
                        db.execute("UPDATE journal SET sha256=NULL, size=? WHERE rowid=?", (r["size"], jid))
                    else:
                        jid = db.execute("INSERT INTO journal VALUES (?,?,?,?,?,?,?,?,?)",
                                         (session, r["src"], dest, None, r["size"], None, "en_cours", None,
                                          _now())).lastrowid
                    db.commit()                                # trace AVANT de créer quoi que ce soit
                    tmp = dest + PART
                    _oter_temporaire(tmp)                      # reste d'un essai manqué
                    shutil.copy2(r["src"], tmp)                # contenu + date de modification d'origine
                    os.chmod(tmp, os.stat(tmp).st_mode | 0o200)   # source en lecture seule (CD…) : sinon fsync refusé
                    with open(tmp, "rb+") as f:
                        os.fsync(f.fileno())                   # vraiment écrit sur le disque
                    placed_sha = sha_file(tmp)
                    want = r["sha256"] or sha_file(r["src"])
                    if os.path.getsize(tmp) != r["size"] or placed_sha != want:
                        raise RuntimeError("copie différente de l'original (source modifiée pendant la copie, ou disque)")
                    db.execute("UPDATE journal SET sha256=? WHERE rowid=?", (placed_sha, jid))
                    db.commit()                                # dit, après une coupure, que ce fichier est le nôtre
                    _place(tmp, dest)                          # jamais d'écrasement
                    tmp = None
                    _copy_birthtime(r["src"], dest)
                    status = "copie"
            except Exception as e:                             # UN fichier ne doit jamais arrêter le reste
                msg = _err(e)
                if tmp:
                    try:
                        _oter_temporaire(tmp)                  # NOTRE fichier temporaire uniquement
                    except OSError:
                        pass
            if status == "erreur" and coupe and coupe[1] and not entame:
                jid = None                 # le fichier placé avant la coupure reste noté : « annuler » doit le connaître
            mt = None
            if status in ("copie", "deja_present"):
                try:
                    mt = os.stat(dest).st_mtime
                except OSError:
                    pass
            if jid:
                db.execute("UPDATE journal SET sha256=?, mtime=?, status=?, message=?, at=? WHERE rowid=?",
                           (placed_sha, mt, status, msg, _now(), jid))
            else:
                db.execute("INSERT INTO journal VALUES (?,?,?,?,?,?,?,?,?)",
                           (session, r["src"], dest, placed_sha, r["size"], mt, status, msg, _now()))
            db.commit()
            stats[status if status != "erreur" else f"erreur : {msg.split(':')[0][:70]}"] += 1
            pr.update(1, size=r["size"], extra=f"erreurs : {sum(n for k, n in stats.items() if k.startswith('erreur'))}")
    except KeyboardInterrupt:
        print(f"\n\nInterrompu. Relance la MÊME commande : la session {session} reprendra où elle en était.")
        sys.exit(130)
    finally:
        try:
            db.commit()
        except sqlite3.Error:
            pass
        try:
            os.remove(lock)
        except OSError:
            pass
    db.execute("UPDATE sessions SET finished=? WHERE id=?", (_now(), session))
    db.commit()
    pr.done()
    print(f"\n=== Session {session} terminée ===")
    for k, n in sorted(stats.items()):
        print(f"  {n:7d}  {k}")
    folders = Counter(os.path.relpath(j[0], racine).split(os.sep)[0] for j in db.execute(
        "SELECT dest FROM journal WHERE session=? AND status IN ('copie','deja_present')", (session,)))
    print("  par dossier : " + ", ".join(f"{d} {n}" for d, n in folders.most_common()))
    print(f"\nPour défaire cette session : {P.CMD} annuler --session {session}{P.opt_db(args.db)}")


def plan_perime(db, info):
    """Vrai si l'inventaire a changé depuis le plan (compteur, pas horloge ; plan d'une ancienne version : périmé)."""
    try:
        return I.S.epoque(db, "inventaire") > int(info.get("epoque_inventaire", "-1"))
    except (ValueError, sqlite3.Error):
        return True


def _invalider(db, racine):
    """Estampille du dernier contrôle complet, dans la photothèque : périmée AVANT d'y toucher."""
    from .controle import invalider_estampille
    base_id = (db.execute("SELECT valeur FROM meta WHERE cle='base_id'").fetchone() or [""])[0]
    invalider_estampille(racine, base_id, I.S.epoque(db, "phototheque"))


def _disque_absent(db, racine, real):
    """Raison de refuser (texte) si la photothèque d'une session n'est pas là, sinon None. Copie réelle :
    numéro de série du disque ET marqueur de la photothèque ; essai : le dossier doit exister."""
    pourquoi = V.identifier(db, racine)
    if pourquoi:
        return pourquoi
    prot = I.S.protected_ancestor(os.path.join(racine, "x"))
    if prot and prot[1] in ("sauvegarde", "quarantaine"):
        return f"ce dossier est dans une {prot[1]} TriPhotos, pas la photothèque"
    if not real:
        return None
    base_id = (db.execute("SELECT valeur FROM meta WHERE cle='base_id'").fetchone() or [""])[0]
    if not I.S.is_marked_P(racine):
        return "pas de marqueur de photothèque dans ce dossier"
    if I.S.base_id_of_P(racine) != base_id:
        return "la photothèque trouvée appartient à une autre base (marqueur)"
    return None


def is_trial_filter(filtre):
    """Une session d'ESSAI = un échantillon (quelle que soit sa racine)."""
    try:
        return bool(json.loads(filtre or "{}").get("echantillon"))
    except ValueError:
        return False


def cmd_annuler(args):
    """Supprime UNIQUEMENT les fichiers créés par une session, intacts (même empreinte), et dont
    aucune autre session active n'a besoin. Ne touche jamais aux sources."""
    db = I.open_db(args.db, create=False)
    journal_schema(db)
    active = db.execute("SELECT id, racine, filtre FROM sessions WHERE annulee IS NULL ORDER BY id DESC").fetchall()
    essais = [r[0] for r in active if is_trial_filter(r[2])]
    reels = [r[0] for r in active if not is_trial_filter(r[2])]
    if args.toutes:
        ids = essais                                # JAMAIS les copies réelles
        if reels:
            print(f"(--toutes n'annule que les ESSAIS ; copies réelles non touchées : sessions "
                  f"{', '.join(map(str, sorted(reels)))} — une copie réelle ne s'annule qu'avec --session N)")
    elif args.session:
        ids = [args.session]
    else:
        ids = essais[:1]                            # par défaut : le dernier ESSAI
    if not ids:
        sys.exit("Aucun essai à annuler." + (" Une copie réelle ne s'annule qu'avec --session N." if reels else ""))
    for i in ids:
        if not db.execute("SELECT 1 FROM sessions WHERE id=? AND annulee IS NULL", (i,)).fetchone():
            sys.exit(f"Session {i} inconnue ou déjà annulée.")
    n = db.execute(f"SELECT COUNT(*) FROM journal WHERE status IN ('copie','en_cours') AND session IN "
                   f"({','.join('?' * len(ids))})", ids).fetchone()[0]
    real = [i for i in ids if i in reels]
    for i in ids:                                   # règle 9 : le disque d'abord, AVANT toute question
        rac = db.execute("SELECT racine FROM sessions WHERE id=?", (i,)).fetchone()[0]
        pourquoi = _disque_absent(db, rac, real=i in reels)
        if pourquoi:
            sys.exit(f"Annulation REFUSÉE : le disque de la photothèque de la session {i} n'est pas là ou n'est pas "
                     f"reconnu ({pourquoi}). Branche-le puis relance. Rien n'a été modifié."
                     + ("" if i in reels else "\n(Essai dont tu as supprimé le dossier toi-même : recrée un dossier vide "
                        f"« {rac} » puis relance.)"))
    if real:                                        # copie RÉELLE : toujours la confirmation tapée (--oui ignoré)
        if args.oui:
            print("(--oui ne vaut pas pour une copie réelle : confirmation demandée quand même)")
        rac = db.execute("SELECT racine FROM sessions WHERE id=?", (real[0],)).fetchone()[0]
        print(f"⚠ La session {real[0]} est une COPIE RÉELLE vers {rac} : l'annuler SUPPRIME jusqu'à {n} fichiers "
              "de la photothèque.\n  Si tu as déjà fait le ménage des sources, ce serait leur SEUL exemplaire.")
        if input("Tape ANNULER pour confirmer (autre chose = abandon) : ").strip() != "ANNULER":
            sys.exit("Annulation abandonnée : rien n'a été supprimé.")
    elif not args.oui:
        quoi = "les essais " + ", ".join(map(str, ids)) if len(ids) > 1 else "l'essai " + str(ids[0])
        rep = input(f"Annuler {quoi}"
                    f" : jusqu'à {n} fichiers créés supprimés (sources intactes) ? [o/N] ")
        if rep.strip().lower() not in ("o", "oui", "y", "yes"):
            sys.exit("Annulation abandonnée.")
    for i in ids:                                   # de la plus récente à la plus ancienne
        V.suivre(db, I._swap)                       # la confirmation a pu attendre : disque REvérifié juste avant
        rac = db.execute("SELECT racine FROM sessions WHERE id=?", (i,)).fetchone()[0]
        pourquoi = _disque_absent(db, rac, real=i in reels)
        if pourquoi:
            sys.exit(f"Annulation REFUSÉE : le disque de la photothèque de la session {i} a changé pendant la "
                     f"confirmation ({pourquoi}). Rien n'a été modifié pour cette session.")
        annuler_session(db, i)


SEUL_ANNULER = "SEUL EXEMPLAIRE CONNU (source absente ou différente) : CONSERVÉ"


def _ceder_copie(db, j, other):
    """La copie de la ligne j reste, car la session « other » compte dessus : cette session en devient la créatrice
    et AUCUNE source n'est oubliée (« retirer » doit savoir qu'une source gardée s'en sert)."""
    st = db.execute("SELECT rowid, status FROM journal WHERE session=? AND dest=? COLLATE NOCASE "
                    "AND status IN ('copie','deja_present') ORDER BY status, rowid LIMIT 1", (other, j["dest"])).fetchone()
    if st and st["status"] == "deja_present":
        db.execute("UPDATE journal SET status='copie', sha256=COALESCE(sha256, ?), size=COALESCE(size, ?), "
                   "mtime=COALESCE(mtime, ?) WHERE rowid=?", (j["sha256"], j["size"], j["mtime"], st["rowid"]))
    db.execute("UPDATE journal SET status=?, session=? WHERE rowid=?",
               ("deja_present" if st else "copie", other, j["rowid"]))


def _autre_exemplaire(db, j):
    """Reste-t-il un exemplaire RELU de ce contenu ailleurs que dans la copie qu'on va supprimer ?"""
    vus = [j["src"]] + [p for (p,) in db.execute("SELECT path FROM files WHERE sha256=? AND root NOT LIKE 'android://%'",
                                                 (j["sha256"],))]
    return any(_exemplaire_intact(p, j["sha256"], j["size"], (j["dest"],)) for p in dict.fromkeys(vus) if p)


def annuler_session(db, session):
    import stat as st_
    sess = db.execute("SELECT * FROM sessions WHERE id=?", (session,)).fetchone()
    rows = db.execute("SELECT rowid, * FROM journal WHERE session=? AND status IN ('copie','en_cours')",
                      (session,)).fetchall()
    print(f"Session {session} ({sess['started']}) : {len(rows)} fichiers créés")
    stats, dirs = Counter(), set()
    # contenus confiés (sources écartées ou purgées) : base ∪ registre posé sur le disque de la photothèque
    try:
        confied = I.S.confies(db, sess["racine"])
    except I.S.RegistreIllisible as e:
        sys.exit(f"Annulation REFUSÉE : le registre des contenus confiés est illisible ({e}). Sans lui, on ne peut "
                 "pas savoir quels fichiers sont peut-être les seuls exemplaires. Rien n'a été supprimé.")
    I.S.bump(db, "phototheque")
    _invalider(db, sess["racine"])
    for j in rows:
        d = j["dest"]
        try:
            pas_place = j["status"] == "en_cours" and os.path.lexists(d + PART)
            if pas_place:
                _oter_temporaire(d + PART)                # temporaire d'un arrêt brutal
            other = _owned_elsewhere(db, d, session)
            if other:
                stats[f"conservé : utilisé par la session {other}"] += 1
                _ceder_copie(db, j, other)
                continue
            if j["sha256"] in confied:                   # AVANT l'existence : jamais « annulé », présent ou pas
                if os.path.isfile(d):
                    stats["contenu CONFIÉ par le ménage : CONSERVÉ (jamais supprimé)"] += 1
                else:
                    stats["contenu CONFIÉ par le ménage, ABSENT de la photothèque : attendu quand même"] += 1
                continue                                 # la ligne reste « copie » : la session ne se clôt pas
            if not os.path.isfile(d):
                stats["déjà absent"] += 1
            elif pas_place or j["sha256"] is None or os.path.getsize(d) != j["size"] or sha_file(d) != j["sha256"]:
                stats["modifié ou non vérifiable : CONSERVÉ"] += 1
            elif not _autre_exemplaire(db, j):
                stats[SEUL_ANNULER] += 1
                continue                                 # la ligne reste « copie » : la session ne se clôt pas
            else:
                try:
                    os.chmod(d, st_.S_IWRITE | st_.S_IREAD)   # lecture seule héritée de l'original
                except OSError:
                    pass
                os.remove(d)
                stats["supprimé"] += 1
                dirs.add(os.path.dirname(d))
            db.execute("UPDATE journal SET status='annule' WHERE rowid=?", (j["rowid"],))
        except OSError as e:
            stats[f"erreur : {_err(e)}"] += 1
    root = sess["racine"]
    for d in sorted(dirs, key=len, reverse=True):
        while _inside(d, root) and _key(d) != _key(root):
            try:
                os.rmdir(d)                               # échoue si le dossier n'est pas vide : voulu
            except OSError:
                break
            d = os.path.dirname(d)
    errors = sum(n for k, n in stats.items() if k.startswith("erreur"))
    kept = sum(n for k, n in stats.items() if k.startswith("contenu CONFIÉ"))
    seuls = stats[SEUL_ANNULER]
    if not errors and not kept and not seuls:
        db.execute("UPDATE sessions SET annulee=? WHERE id=?", (_now(), session))
    db.commit()
    for k, n in stats.most_common():
        print(f"  {n:7d}  {k}")
    if errors:
        print("  ⚠ des suppressions ont échoué : la session reste annulable, relance la même commande.")
    if seuls:
        print("  ⚠ Leur source a disparu, a changé, ou son disque est débranché : rebranche-le et relance la même commande.\n"
              "  Si la source n'existe plus, garde ces fichiers. La session reste active.")
    if kept:
        print("  Les contenus confiés ont été gardés : leurs sources ont été écartées ou supprimées par le ménage,\n"
              "  cette copie est peut-être la seule. La session reste active.")
    if any(k.startswith("contenu CONFIÉ par le ménage, ABSENT") for k in stats):
        print(f"  ⚠ Des contenus confiés manquent dans la photothèque : « {P.CMD} menage restaurer » les y recopie\n"
              f"  (depuis la quarantaine ou la sauvegarde) ; « {P.CMD} menage renoncer » si tu les as supprimés exprès.")


# ----------------------------------------------------------------------------- retirer (copies venues d'un dossier exclu après coup)

ECART_PREFIXE = "retires_"
MANIFESTE_RETRAIT = "manifeste.csv"
DELAI_RETRAIT_JOURS = 7
RETIRE = {"copie": "retire", "deja_present": "retire_dp"}       # statut d'avant -> statut retiré (et retour)


def _exemplaire_intact(path, sha, size, sauf=()):
    """path est-il un AUTRE fichier physique que ceux de « sauf », RELU avec cette empreinte ? Un fichier en ligne
    seulement n'est pas lu (cela le téléchargerait) : il ne compte pas."""
    try:
        lp = I.S.long_path(path)
        if not sha or not os.path.isfile(lp):
            return False
        st = os.stat(lp)
        if st.st_size != size or I.is_cloud_placeholder(st):
            return False
        if any(os.path.exists(I.S.long_path(x)) and os.path.samefile(lp, I.S.long_path(x)) for x in sauf):
            return False
        return sha_file(lp) == sha
    except OSError:
        return False


def _rowids(lignes):
    """« 12:copie,15:deja_present » -> [(12, 'copie'), (15, 'deja_present')]"""
    return [(int(a), b) for a, _, b in (x.partition(":") for x in filter(None, (lignes or "").split(",")))]


def _sources_des_lignes(db, lignes):
    out = []
    for rid, _ in _rowids(lignes):
        row = db.execute("SELECT src FROM journal WHERE rowid=?", (rid,)).fetchone()
        if row and row[0] not in out:
            out.append(row[0])
    return out


SEUL = "SEUL EXEMPLAIRE CONNU (source absente, abîmée ou en ligne seulement) : CONSERVÉ"


def _retrait_candidats(db, sources, inclus=()):
    """Fichiers de la photothèque CRÉÉS par une copie RÉELLE (session active) depuis l'un de ces dossiers
    sources, dont rien d'autre n'a besoin et dont une source existe ENCORE, relue avec la même empreinte.
    inclus : préfixes « inclure_toujours », dont les sources sont gardées même dans un dossier exclu.
    Retourne (candidats, stats) ; candidat = (dest, sha, taille, racine, lignes du journal)."""
    pref = [_ncase(x) for x in sources]

    def exclue(src):
        return under(src, pref) and not (inclus and under(src, inclus))
    stats, cands = Counter(), []
    reelles = {sid: rac for sid, rac, f in db.execute("SELECT id, racine, filtre FROM sessions WHERE annulee IS NULL")
               if not is_trial_filter(f)}
    try:
        confied = set()
        for rac in set(reelles.values()):
            confied |= I.S.confies(db, rac)
    except I.S.RegistreIllisible as e:
        sys.exit(f"Retrait REFUSÉ : le registre des contenus confiés est illisible ({e}). Rien n'a été modifié.")
    par_dest = defaultdict(list)                       # toutes les lignes actives, groupées par chemin (casse Unicode)
    for rid, sess, src, d, sha, size, status in db.execute(
            """SELECT j.rowid, j.session, j.src, j.dest, j.sha256, j.size, j.status FROM journal j JOIN sessions s
               ON s.id=j.session WHERE s.annulee IS NULL AND j.status IN ('copie','deja_present','en_cours')
               ORDER BY j.rowid"""):
        par_dest[_key(d)].append((sess, src, d, sha, size, status, rid))
    groupes = [g for g in par_dest.values() if any(under(src, pref) for _, src, *_ in g)]
    pr = I.Progress("vérification", total=len(groupes), unit="copies")
    for g in groupes:
        pr.update(1)
        cree = [x for x in g if x[5] == "copie" and x[0] in reelles and exclue(x[1])]
        if not cree:
            stats["en cours de copie, d'essai, ou créé depuis une autre source : CONSERVÉ"
                  if any(x[5] == "en_cours" for x in g) or not any(x[5] == "copie" for x in g)
                  else "créé depuis une source que tes règles gardent : CONSERVÉ"] += 1
            continue
        sess, _, d, sha, size, _, _ = cree[0]
        try:
            if any(not exclue(x[1]) for x in g):
                stats["sert aussi à une source gardée : CONSERVÉ"] += 1
            elif any(x[5] == "en_cours" for x in g):
                stats["en cours de copie (arrêt brutal) : CONSERVÉ"] += 1
            elif sha in confied:
                stats["contenu CONFIÉ par le ménage : CONSERVÉ"] += 1
            elif not os.path.isfile(I.S.long_path(d)):
                stats["déjà absent de la photothèque"] += 1
            elif not sha or os.path.getsize(I.S.long_path(d)) != size or sha_file(I.S.long_path(d)) != sha:
                stats["modifié depuis la copie (ou non vérifiable) : CONSERVÉ"] += 1
            elif not any(_exemplaire_intact(x, sha, size, (d,)) for x in dict.fromkeys(x[1] for x in g)):
                stats[SEUL] += 1
            else:
                lignes = ",".join(f"{x[6]}:{x[5]}" for x in g)      # pour remettre chaque ligne dans son état
                cands.append((d, sha, size, reelles[sess], lignes))
        except OSError as e:
            stats[f"illisible ({_err(e)}) : CONSERVÉ"] += 1
    pr.done()
    return cands, stats


def cmd_retirer(args):
    db = I.open_db(args.db, create=False)
    journal_schema(db)
    if args.remettre:
        return _remettre_retires(db, I.S.chemin_saisi(args.remettre))
    if args.verifier:
        return _verifier_retrait(db, I.S.chemin_saisi(args.verifier))
    if not args.source:
        sys.exit("Indique au moins un --source (dossier dont les copies doivent quitter la photothèque).")
    sources = [I.S.chemin_saisi(x).rstrip("\\/") for x in args.source]
    for rac in {r[0] for r in db.execute("SELECT racine FROM sessions WHERE annulee IS NULL")}:
        if any(_inside(rac, x) for x in sources):
            sys.exit(f"Refusé : la photothèque « {rac} » est dans un dossier --source. Rien n'a été modifié.")
    rules = Rules(args.regles)
    hors = [x for x in sources if not under(x, rules.exclure_dossiers)]
    if hors:
        sys.exit("Refusé : ces dossiers ne sont pas dans « exclure_dossiers » de tes règles ; ajoute-les d'abord "
                 "(sinon le prochain plan les recopierait, et un mauvais --source retirerait de vraies photos) :\n  "
                 + "\n  ".join(hors) + "\nRien n'a été modifié.")
    cands, stats = _retrait_candidats(db, sources, rules.inclure_toujours)
    total = sum(c[2] for c in cands)
    print(f"Copies venues de ces dossiers, intactes, dont rien d'autre n'a besoin : {len(cands)} ({I.human(total)})")
    for k, n in stats.most_common():
        print(f"  {n:7d}  {k}")
    if stats[SEUL]:
        print("  ⚠ Leur original n'est plus là, ou n'est plus identique : la photothèque garde ces copies.")
    if not cands:
        return print("Rien à retirer.")
    if not args.appliquer:
        return print("\nSimulation : rien n'a bougé. Pour les mettre à l'écart (réversible) : ajoute --appliquer.")
    racines = sorted({c[3] for c in cands})
    for rac in racines:
        pourquoi = _disque_absent(db, rac, real=True)
        if pourquoi:
            sys.exit(f"Retrait REFUSÉ : la photothèque « {rac} » n'est pas reconnue ({pourquoi}). Rien n'a été modifié.")
        try:
            if os.stat(rac).st_dev != os.stat(P.TRAVAIL).st_dev:
                sys.exit(f"Retrait REFUSÉ : « {rac} » et le dossier travail\\ ne sont pas sur le même disque ; "
                         "la mise à l'écart ne serait pas un simple déplacement. Rien n'a été modifié.")
        except OSError as e:
            sys.exit(f"Retrait REFUSÉ : {_err(e)}. Rien n'a été modifié.")
    maintenant = datetime.now()
    limite = (maintenant + timedelta(days=DELAI_RETRAIT_JOURS)).strftime("%Y-%m-%d")
    ecart = os.path.join(P.TRAVAIL, f"{ECART_PREFIXE}{maintenant:%Y%m%d_%H%M%S}_a_supprimer_apres_le_{limite}")
    os.makedirs(ecart)
    print(f"Mise à l'écart dans : {ecart}")            # AVANT le premier geste : connu même après un arrêt
    I.S.bump(db, "phototheque", "inventaire")         # plan et contrôles périmés : rescanner puis refaire le plan
    for rac in racines:
        _invalider(db, rac)
    db.commit()
    fichiers = {}                                       # lignes « files » de la photothèque, pour les marquer disparues
    for rid, path in db.execute("SELECT rowid, path FROM files"):
        if any(_inside(path, rac) for rac in racines):
            fichiers.setdefault(_key(path), []).append(rid)
    res, dirs = Counter(), set()
    pr = I.Progress("mise à l'écart", total=len(cands), unit="copies")
    try:
        with open(os.path.join(ecart, MANIFESTE_RETRAIT), "w", newline="", encoding="utf-8-sig",
                  errors="surrogateescape") as man:
            w = csv.writer(man, delimiter=";")
            w.writerow(["phototheque", "ecart", "racine", "sha256", "taille_octets", "lignes_journal"])
            for d, sha, size, rac, lignes in cands:
                pr.update(1)
                try:
                    # un sous-dossier par photothèque (deux photothèques peuvent avoir le même chemin relatif)
                    cible = os.path.join(ecart, f"P{racines.index(rac) + 1}", os.path.relpath(d, rac))
                    if not os.path.isfile(I.S.long_path(d)) or os.path.getsize(I.S.long_path(d)) != size:
                        res["changé depuis la vérification : CONSERVÉ"] += 1
                        continue
                    if not any(os.path.isfile(I.S.long_path(x)) and os.path.getsize(I.S.long_path(x)) == size
                               for x in _sources_des_lignes(db, lignes)):
                        res["source disparue ou changée depuis la vérification : CONSERVÉ"] += 1
                        continue
                    if os.path.lexists(I.S.long_path(cible)):  # jamais d'écrasement, même dans la mise à l'écart
                        raise FileExistsError(17, "cible de mise à l'écart déjà occupée")
                    os.makedirs(I.S.long_path(os.path.dirname(cible)), exist_ok=True)
                    w.writerow([d, cible, rac, sha, size, lignes])
                    man.flush()
                    os.fsync(man.fileno())                  # trace AVANT de déplacer : toujours réversible
                    I.S.deplacer_sans_ecraser(d, cible)     # même disque, jamais d'écrasement ni de copie+effacement
                    for lig in filter(None, lignes.split(",")):
                        rid, ancien = lig.split(":")
                        db.execute("UPDATE journal SET status=? WHERE rowid=? AND status=?",
                                   (RETIRE[ancien], int(rid), ancien))
                    for rid in fichiers.get(_key(d), ()):
                        db.execute("UPDATE files SET seen_run=0 WHERE rowid=?", (rid,))   # n'est plus là : « disparu »
                    db.commit()                             # journal à jour fichier par fichier
                    res["mis à l'écart"] += 1
                    dirs.add((os.path.dirname(d), rac))
                except Exception as e:                      # noqa: BLE001 — un fichier en échec n'arrête pas les autres
                    res[f"erreur : {_err(e) if isinstance(e, OSError) else type(e).__name__} (CONSERVÉ)"] += 1
    except KeyboardInterrupt:
        faits = res["mis à l'écart"]
        print(f"\n\nInterrompu : {faits} copie(s) déjà à l'écart, le reste n'a pas bougé. Rien n'est perdu.\n"
              f"  - pour tout remettre : {P.CMD} retirer --remettre \"{ecart}\"\n"
              "  - pour continuer : relance la même commande.")
        sys.exit(130)
    finally:
        db.commit()
        pr.done()
    for d, rac in sorted(dirs, key=lambda x: len(x[0]), reverse=True):
        while _inside(d, rac) and _key(d) != _key(rac):
            try:
                os.rmdir(d)                                # seulement s'il est vide (remettre le recrée)
            except OSError:
                break
            d = os.path.dirname(d)
    for k, n in res.most_common():
        print(f"  {n:7d}  {k}")
    print(f"\nDossier de mise à l'écart : {ecart}\n"
          f"  - pour tout remettre : {P.CMD} retirer --remettre \"{ecart}\"\n"
          f"Ensuite : rescanne le disque de la photothèque (même racine que d'habitude, ex. E:\\), refais le plan,\n"
          f"reprends la copie, puis contrôle complet.\n"
          f"À partir du {limite}, si le contrôle est COMPLET, et AVANT de supprimer ce dossier toi-même :\n"
          f"  {P.CMD} retirer --verifier \"{ecart}\"\n"
          f"(relit un autre exemplaire de chaque fichier ; ne supprime le dossier que s'il répond « SANS PERTE »).")


def _transposer(p, ancien, nouveau):
    """p, noté quand le dossier de retrait était « ancien », vu depuis sa place actuelle « nouveau » : seul le début
    qui diffère (la lettre du disque, en général) est remplacé."""
    import pathlib
    a, n = list(pathlib.Path(ancien).parts), list(pathlib.Path(nouveau).parts)
    while len(a) > 1 and len(n) > 1 and a[-1].lower() == n[-1].lower():
        a.pop()
        n.pop()
    debut = os.path.join(*a)
    return os.path.join(*n, os.path.relpath(p, debut)) if _inside(p, debut) else p


def _lire_retrait(ecart):
    """Lignes du manifeste, avec le chemin ACTUEL du fichier à l'écart (« cible » ; None si la ligne désigne autre
    chose que ce dossier) et le dossier de retrait d'origine (« base »). Le disque a pu changer de lettre."""
    man = os.path.join(ecart, MANIFESTE_RETRAIT)
    if not os.path.isfile(man):
        sys.exit(f"Pas de {MANIFESTE_RETRAIT} dans « {ecart} » : ce n'est pas un dossier de retrait. Rien n'a bougé.")
    with open(man, encoding="utf-8-sig", errors="surrogateescape", newline="") as f:
        lignes = list(csv.DictReader(f, delimiter=";"))
    for r in lignes:
        r["cible"] = r["base"] = None
        base, d, nom = None, os.path.dirname(r.get("ecart") or ""), os.path.basename(ecart).lower()
        while d and os.path.dirname(d) != d:              # le plus HAUT : un dossier de photos peut aussi s'appeler retires_…
            if os.path.basename(d).lower() == nom or (os.path.basename(d).startswith(ECART_PREFIXE)
                                                      and os.path.basename(base or "").lower() != nom):
                base = d
            d = os.path.dirname(d)
        if base:
            cible = os.path.normpath(os.path.join(ecart, os.path.relpath(r["ecart"], base)))
            if _inside(cible, ecart):
                r["cible"], r["base"] = cible, base
    return lignes


def _verifier_retrait(db, ecart):
    """Lecture seule : chaque fichier mis à l'écart a-t-il ENCORE un autre exemplaire, relu à l'instant ? C'est la
    question à poser juste avant de supprimer le dossier à la main."""
    ecart = os.path.abspath(ecart)
    lignes = _lire_retrait(ecart)
    actives = db.execute("SELECT id, racine, filtre FROM sessions WHERE annulee IS NULL").fetchall()
    essais = [r for (r, f) in db.execute("SELECT racine, filtre FROM sessions") if r and is_trial_filter(f)]
    reelles = {i for i, _, f in actives if not is_trial_filter(f)}
    copies = defaultdict(list)                          # empreinte -> autres exemplaires connus de la base
    for sess, d, sh in db.execute("SELECT session, dest, sha256 FROM journal WHERE status IN ('copie','deja_present') "
                                  "AND sha256 IS NOT NULL"):
        if sess in reelles:
            copies[sh].append(d)
    for p, sh in db.execute("SELECT path, sha256 FROM files WHERE sha256 IS NOT NULL"):
        copies[sh].append(p)
    res, connus = Counter(), {_key(os.path.join(ecart, MANIFESTE_RETRAIT))}
    pr = I.Progress("relecture", total=len(lignes), unit="fichiers")
    for r in lignes:
        pr.update(1)
        if not r["cible"]:
            res["ligne du manifeste incohérente"] += 1
            continue
        connus.add(_key(r["cible"]))
        if not os.path.isfile(I.S.long_path(r["cible"])):
            continue                                     # remis en place, ou jamais déplacé
        try:
            size = int(r["taille_octets"])
        except (TypeError, ValueError):
            size = -1
        autres = [x for x in dict.fromkeys(_sources_des_lignes(db, r.get("lignes_journal")) + copies[r["sha256"]])
                  if not x.startswith("android://") and not _inside(x, P.TRAVAIL) and not _inside(x, ecart)
                  and not any(_inside(x, e) for e in essais)]
        ok = any(_exemplaire_intact(x, r["sha256"], size, (r["cible"],)) for x in autres)
        res["ok" if ok else "SEUL EXEMPLAIRE CONNU (ou l'autre est sur un disque débranché, abîmé, en ligne)"] += 1
    pr.done()
    for dp, _, fs in os.walk(ecart):
        res["fichier absent du manifeste (pas mis là par l'outil)"] += sum(_key(os.path.join(dp, f)) not in connus for f in fs)
    ok = res.pop("ok", 0)
    print(f"  {ok:7d}  ont un autre exemplaire intact, relu à l'instant")
    res = +res
    for k, n in res.most_common():
        print(f"  {n:7d}  {k}")
    if res:
        sys.exit(f"\nNE SUPPRIME PAS ce dossier : des fichiers y sont peut-être en exemplaire unique. Pour les remettre "
                 f"dans la photothèque : {P.CMD} retirer --remettre \"{ecart}\"")
    m = re.search(r"_apres_le_(\d{4}-\d{2}-\d{2})", os.path.basename(ecart))
    tot = f" Garde-le quand même jusqu'au {m.group(1)}." if m and m.group(1) > f"{datetime.now():%Y-%m-%d}" else ""
    print(f"\nSANS PERTE : tu peux supprimer ce dossier toi-même.{tot}")


def _remettre_retires(db, ecart):
    ecart = os.path.abspath(ecart)
    lignes = _lire_retrait(ecart)
    actives = {_key(r): r for (r,) in db.execute("SELECT racine FROM sessions WHERE annulee IS NULL")}
    racines = {}                                        # racine notée au retrait -> racine actuelle
    for r in lignes:
        rac = r.get("racine") or ""
        if rac in racines:
            continue
        # le dossier a changé de place (lettre du disque) : sa photothèque l'a suivi ; l'ancien chemin peut
        # désigner aujourd'hui une AUTRE photothèque
        ici = _transposer(rac, r["base"], ecart) if r["base"] and _key(r["base"]) != _key(ecart) else rac
        ici = ici if _key(ici) in actives else rac
        if _key(ici) not in actives:
            sys.exit(f"Remise REFUSÉE : « {rac} » n'est la photothèque d'aucune session active (session annulée ?). "
                     "Rien n'a bougé.")
        pourquoi = _disque_absent(db, ici, real=True)
        if pourquoi:
            sys.exit(f"Remise REFUSÉE : la photothèque « {ici} » n'est pas reconnue ({pourquoi}). Rien n'a bougé.")
        racines[rac] = actives[_key(ici)]
    I.S.bump(db, "phototheque", "inventaire")         # AVANT le premier geste : plan et contrôles périmés
    for rac in set(racines.values()):
        _invalider(db, rac)
    db.commit()
    res = Counter()

    def journal_d_avant(r):
        """Rend leur statut d'avant aux lignes retirées ; renvoie le nombre de lignes corrigées."""
        n = 0
        for rid, ancien in _rowids(r.get("lignes_journal")):
            if ancien in RETIRE:
                n += db.execute("UPDATE journal SET status=? WHERE rowid=? AND status=?",
                                (ancien, rid, RETIRE[ancien])).rowcount
        db.commit()
        return n
    for r in lignes:
        cible, rac = r["cible"], r.get("racine") or ""
        try:
            if not cible or not _inside(r["phototheque"], rac):
                res["ligne hors du dossier de retrait ou de la photothèque : ignorée"] += 1
                continue
            d = os.path.join(racines[rac], os.path.relpath(r["phototheque"], rac))
            if not os.path.isfile(I.S.long_path(cible)):
                # arrêt brutal entre le déplacement et le journal : le fichier est revenu, le journal pas encore
                if os.path.isfile(I.S.long_path(d)) and sha_file(I.S.long_path(d)) == r["sha256"] and journal_d_avant(r):
                    res["déjà à sa place : journal remis d'accord"] += 1
                else:
                    res["absent de la mise à l'écart (déjà remis, ou jamais déplacé)"] += 1
            elif os.path.lexists(I.S.long_path(d)):
                res["la place est prise dans la photothèque : laissé à l'écart"] += 1
            elif sha_file(I.S.long_path(cible)) != r["sha256"]:
                res["contenu CHANGÉ depuis le retrait : laissé à l'écart, à regarder toi-même"] += 1
            else:
                os.makedirs(I.S.long_path(os.path.dirname(d)), exist_ok=True)
                I.S.deplacer_sans_ecraser(cible, d)
                journal_d_avant(r)
                res["remis à sa place"] += 1
        except Exception as e:                              # noqa: BLE001
            res[f"erreur : {_err(e) if isinstance(e, OSError) else type(e).__name__}"] += 1
    for k, n in res.most_common():
        print(f"  {n:7d}  {k}")
    print("Ensuite : rescanne le disque de la photothèque, puis refais le plan.")


@_S_.ferme_bases
def main_args(argv):
    ap = argparse.ArgumentParser(prog="trier.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan", help="Calcule le plan de classement (ne copie rien)")
    p.add_argument("--db", default=P.DB)
    p.add_argument("--regles", default=P.REGLES)
    p.add_argument("--csv", default=P.CSV)
    p.set_defaults(func=cmd_plan)
    a = sub.add_parser("appliquer", help="Copie les fichiers selon le plan (vérifiés, rien n'est écrasé)")
    a.add_argument("--db", default=P.DB)
    a.add_argument("--echantillon", type=int, metavar="N",
                   help="seulement N fichiers par catégorie et par année (essai)")
    a.add_argument("--annee", type=int, help="seulement cette année")
    a.add_argument("--racine", help="autre dossier de destination que celui du plan (essai)")
    a.add_argument("--forcer", action="store_true", help="passer outre les avertissements bloquants")
    a.set_defaults(func=cmd_appliquer)
    u = sub.add_parser("annuler", help="Supprime les fichiers créés par une session d'application")
    u.add_argument("--db", default=P.DB)
    u.add_argument("--session", type=int, help="numéro de session (par défaut : le dernier ESSAI)")
    u.add_argument("--toutes", action="store_true", help="annuler tous les ESSAIS (jamais les copies réelles)")
    u.add_argument("--oui", action="store_true", help="ne pas demander de confirmation")
    u.set_defaults(func=cmd_annuler)
    t = sub.add_parser("retirer", help="Met à l'écart (réversible) les copies venues de dossiers exclus après coup")
    t.add_argument("--db", default=P.DB)
    t.add_argument("--regles", default=P.REGLES)
    t.add_argument("--source", action="append", default=[], metavar="DOSSIER",
                   help="dossier source dont les copies quittent la photothèque (répétable)")
    t.add_argument("--appliquer", action="store_true", help="déplacer pour de bon (sinon : simulation)")
    t.add_argument("--remettre", metavar="DOSSIER", help="remettre en place un retrait (dossier travail\\retires_…)")
    t.add_argument("--verifier", metavar="DOSSIER",
                   help="avant de supprimer un retrait toi-même : chaque fichier a-t-il un autre exemplaire intact ?")
    t.set_defaults(func=cmd_retirer)
    args = ap.parse_args(argv)
    from . import journal as _J_
    _J_.demarrer(args.cmd, getattr(args, "db", None), argv)
    if getattr(args, "regles", None):
        P.regles_par_defaut(args.regles)
    with I.S.Verrou(args.db):                       # une seule commande écrit dans la base à la fois
        args.func(args)


@_S_.ferme_bases
def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main_args(sys.argv[1:] if argv is None else argv)

