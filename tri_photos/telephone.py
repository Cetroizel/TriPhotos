"""
telephone — jumeau de l'inventaire pour un téléphone Android branché en USB (ADB).

Pourquoi ADB et pas l'import Windows : en MTP/PTP, le téléphone n'a pas de lettre de lecteur et
l'énumération de dizaines de milliers de fichiers n'aboutit pas. ADB lit le téléphone directement,
et c'est le TÉLÉPHONE qui calcule les empreintes : on sait ce qui est déjà sur le PC avant
d'avoir copié le moindre octet.

Garanties :
  - le téléphone n'est JAMAIS modifié (aucune écriture, suppression ou déplacement) ;
  - une liste incomplète (câble débranché, téléphone verrouillé…) est REFUSÉE, jamais prise
    pour la vérité ;
  - une copie n'arrive à sa place définitive qu'après vérification (taille + empreinte) ;
    un fichier existant n'est jamais écrasé ;
  - « déjà sur le PC » n'est retenu que si une copie existe ENCORE, hors cache/dossier temporaire ;
  - tout est reprenable (Ctrl+C sans risque).

    python trier.py telephone scan
    python trier.py telephone bilan
    python trier.py telephone copier        (vers copies_telephones)
    python trier.py scan <TriPhotos>\\copies_telephones      (EXIF des copies)
"""

import os
import re
import sys
import json
import shutil
import sqlite3
import hashlib
import argparse
import subprocess
from collections import Counter, defaultdict
from datetime import datetime

from . import socle as _S_
from . import inventaire as I
from . import chemins as P
from . import volumes as V

SDCARD = "/sdcard"
ANDROID_KEEP = ["/sdcard/Android/media"]          # Android/data et Android/obb : privés aux applis
PHONE_SKIP = I.SKIP_DIRS | {".thumbnails", ".trash", ".cache", "cache",
                            ".links", ".shared"}      # WhatsApp : aperçus de liens, fichiers temporaires
# Extensions dont on SAIT qu'elles ne sont pas des médias : inutile d'ouvrir ces fichiers.
NON_MEDIA_EXT = {".cht", ".pdf", ".xml", ".crypt14", ".crypt15", ".crypt12", ".tmp", ".zip", ".csv",
                 ".docx", ".doc", ".xlsx", ".pptx", ".odt", ".md", ".txt", ".cfg", ".ini", ".json",
                 ".jsonl", ".mht", ".html", ".htm", ".ics", ".vcf", ".apk", ".gba", ".gb", ".nes",
                 ".sfc", ".smc", ".sav", ".srm", ".state", ".jga", ".jsa", ".db", ".log", ".edn",
                 ".chck", ".data", ".dat", ".bin", ".js", ".css", ".ttf", ".otf", ".epub", ".kml", ".gpx"}
END = "__FIN_DE_LISTE__"
BATCH_FILES = 50
BATCH_CHARS = 16000               # marge sous la limite de ligne de commande Windows (32 767)
BATCH_BYTES = 2 * 2**30           # 2 Go max par lot : progression lisible, échec peu coûteux
COPY_KINDS = I.MEDIA_KINDS | {"audio"}
WIN_BAD = re.compile(r'[<>:"\\|?*\x00-\x1f]')
WIN_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}

COPY_SCHEMA = """
CREATE TABLE IF NOT EXISTS android_copies2 (
    src     TEXT NOT NULL,        -- chemin 'android://<id>/sdcard/...'
    version TEXT NOT NULL,        -- empreinte, ou 'taille:N' sans empreinte : une modif = nouvelle version
    dest    TEXT NOT NULL,
    status  TEXT NOT NULL,        -- ok | erreur
    message TEXT,
    at      TEXT,
    PRIMARY KEY (src, version)
);
"""


class AdbError(Exception):
    pass


# ----------------------------------------------------------------------------- adb

class Adb:
    def __init__(self, serial=None):
        self.exe = shutil.which("adb")
        if not self.exe:
            sys.exit("ERREUR : adb introuvable. Installez-le : winget install Google.PlatformTools "
                     "(puis rouvrez PowerShell).")
        self.serial = None
        out = self._run(["devices"], timeout=60).stdout.decode("utf-8", "replace")
        devs = [ln.split("\t") for ln in out.splitlines()[1:] if "\t" in ln]
        if serial:
            devs = [d for d in devs if d[0] == serial]
        if not devs:
            sys.exit("ERREUR : aucun téléphone détecté. Câble ? Débogage USB activé ?")
        if len(devs) > 1:
            sys.exit("ERREUR : plusieurs appareils branchés, précisez --serial parmi : "
                     + ", ".join(d[0] for d in devs))
        self.serial, state = devs[0][0], devs[0][1].strip()
        if state == "unauthorized":
            sys.exit("ERREUR : téléphone non autorisé. Déverrouillez-le et acceptez « Autoriser le "
                     "débogage USB » (cochez « Toujours autoriser »), puis relancez.")
        if state != "device":
            sys.exit(f"ERREUR : téléphone dans l'état « {state} ». Débranchez/rebranchez-le.")
        self.model = self.sh("getprop ro.product.model").strip() or "android"
        # identité stable (le numéro adb change en débogage Wi-Fi : ip:port)
        self.ident = safe_name(self.sh("getprop ro.serialno").strip() or self.serial)

    def _run(self, args, timeout):
        base = [self.exe] + (["-s", self.serial] if self.serial else [])
        return subprocess.run(base + args, capture_output=True, timeout=timeout)

    def sh(self, cmd, timeout=600):
        """Commande shell sur le téléphone. Lève AdbError si adb échoue (câble, verrouillage…)."""
        r = self._run(["exec-out", cmd], timeout=timeout)
        if r.returncode != 0:
            raise AdbError(f"adb a échoué (code {r.returncode}) : "
                           + r.stderr.decode("utf-8", "replace").strip()[-300:])
        return r.stdout.decode("utf-8", "replace")

    def pull(self, srcs, dest, timeout):
        r = self._run(["pull", "-a", *srcs, dest], timeout=timeout)
        return r.returncode, (r.stdout + r.stderr).decode("utf-8", "replace")


def q(s):
    """Protège un chemin pour le shell du téléphone (aucune injection possible)."""
    return "'" + s.replace("'", "'\\''") + "'"


def batches(items, key=lambda x: x, size=lambda x: 0):
    cur, length, nbytes = [], 0, 0
    for it in items:
        n, b = len(key(it)) + 3, size(it)
        if cur and (len(cur) >= BATCH_FILES or length + n > BATCH_CHARS or nbytes + b > BATCH_BYTES):
            yield cur
            cur, length, nbytes = [], 0, 0
        cur.append(it)
        length += n
        nbytes += b
    if cur:
        yield cur


def kind_from_path(path):
    low = path.lower()
    name = low.rsplit("/", 1)[-1]
    ext = os.path.splitext(name.rstrip(" ."))[1]        # « photo.jpg. » reste une photo
    if "/.statuses/" in low:
        return "statut"             # statuts WhatsApp : les photos des AUTRES, éphémères
    if name.startswith(".trashed-"):
        return "corbeille"          # supprimé dans Google Photos, encore conservé 30 jours
    if name.startswith(".pending-") or name in I.JUNK_NAMES or name == ".nomedia":
        return "junk"
    if ext in I.SIDECAR_EXT:
        return "sidecar"
    for exts, k in ((I.RAW_EXT, "raw"), (I.PHOTO_EXT, "photo"), (I.IMAGE_EXT, "image"),
                    (I.VIDEO_EXT, "video"), (I.AUDIO_EXT | {".3gpp", ".opus"}, "audio")):
        if ext in exts:
            return k
    return "autre"


def safe_name(name):
    n = WIN_BAD.sub("_", name).rstrip(" .") or "_"
    if os.path.splitext(n)[0].upper() in WIN_RESERVED:
        n = "_" + n
    return n


# ----------------------------------------------------------------------------- scan

def phone_folders(adb, wanted):
    """Dossiers à parcourir. Chaque dossier devient une « racine » de la base : un scan partiel
    (--dossier) ne fait donc jamais passer les autres dossiers pour disparus."""
    if wanted:
        out = []
        for w in wanted:
            w = "/" + w.strip("/")
            out += phone_folders(adb, None) if w == SDCARD else [w]
        return out
    entries = adb.sh(f"ls -1A {SDCARD}/ ; echo {END}").splitlines()
    if not entries or entries[-1] != END:
        raise AdbError("liste de /sdcard incomplète")
    out = [f"{SDCARD}/{e}" for e in entries[:-1] if e and e != "Android" and e.lower() not in PHONE_SKIP]
    try:                                          # une carte SD ou une clé n'est PAS sous /sdcard : le dire
        cartes = [e for e in adb.sh(f"ls -1A /storage/ ; echo {END}").splitlines()
                  if re.fullmatch(r"[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}", e.strip())]
    except Exception:                             # noqa: BLE001  (information seulement)
        cartes = []
    if cartes:
        print(f"  ⚠ Ce téléphone a {len(cartes)} carte(s) SD ou clé(s) : elle n'est PAS parcourue, et le contrôle n'en "
              "sait rien. Copie ses photos à part (lecteur de carte) avant de l'effacer.")
    return out + ANDROID_KEEP


def list_folder(adb, folder):
    """[(taille, mtime, chemin)], [erreurs]. Lève AdbError si la liste n'est pas complète :
    marqueur de fin absent, OU nombre de lignes différent d'un comptage indépendant."""
    f = q(folder)
    out = adb.sh(f"echo __NB__$(find {f} -type f 2>/dev/null | wc -l) ; "
                 f"( find {f} -type f -print0 | xargs -0 -n 200 stat -c '%s/%Y/%n' ) 2>&1 ; echo {END}",
                 timeout=1800)
    lines = out.splitlines()
    if not lines or lines[-1] != END or not lines[0].startswith("__NB__"):
        raise AdbError(f"liste de {folder} interrompue")
    expected = int(lines[0][6:].strip() or 0)
    files, errs = [], []
    for line in lines[1:-1]:
        m = re.match(r"^(\d+)/(\d+)/(/.*)$", line)
        if m:
            files.append((int(m.group(1)), float(m.group(2)), m.group(3)))
        elif line.strip():
            errs.append(line.strip())          # « Permission denied », etc. : journalisé, pas avalé
    if expected == 0:
        # dossier vide : xargs lance quand même « stat » sans argument -> ce message n'est pas une erreur
        # (toybox : « Needs 1 argument » ; GNU : « missing operand » + « Try 'stat --help' »),
        # et un dossier par défaut absent sur ce modèle n'est pas une erreur non plus
        errs = [e for e in errs if not re.search(r"^(stat:|try 'stat)|no such file or directory", e, re.I)]
    fatal = [e for e in errs if "argument list too long" in e.lower()]
    # chaque fichier attendu doit être soit listé, soit expliqué par une erreur (ex. supprimé entre-temps)
    if fatal or len(files) + len(errs) < expected:
        raise AdbError(f"liste de {folder} incomplète : {len(files)} fichiers lus sur {expected}"
                       + (f" ({fatal[0]})" if fatal else ""))
    return files, errs


def cmd_scan(args):
    adb = Adb(args.serial)
    base = f"android://{adb.ident}"
    db = I.open_db(args.db)
    print(f"Téléphone : {adb.model} ({adb.ident})")
    try:
        folders = phone_folders(adb, args.dossier)
        print(f"1/3 Liste des fichiers ({len(folders)} dossiers, sur le téléphone)")
        pr = I.Progress("liste", total=len(folders), unit="dossiers")
        n_new = n_same = 0
        first_run = None
        for folder in folders:
            files, errs = list_folder(adb, folder)       # AVANT toute écriture : tout ou rien
            root = base + folder
            I.S.bump(db, "inventaire")
            run = db.execute("INSERT INTO runs (started, roots) VALUES (?,?)",
                             (datetime.now().isoformat(timespec="seconds"), json.dumps([root]))).lastrowid
            first_run = first_run or run
            for e in errs:
                I.log_error(db, run, root, "android-liste", e)
            for size, mtime, path in files:
                if any(p in PHONE_SKIP for p in path.lower().split("/")[:-1]):
                    continue
                full = base + path
                old = db.execute("SELECT size, mtime FROM files WHERE path=?", (full,)).fetchone()
                if old and old["size"] == size and abs(old["mtime"] - mtime) < 1e-3:
                    db.execute("UPDATE files SET seen_run=?, root=? WHERE path=?", (run, root, full))
                    n_same += 1
                    continue
                name = path.rsplit("/", 1)[1]
                db.execute("""INSERT OR REPLACE INTO files
                    (path, root, dir, name, ext, size, mtime, birthtime, dev, ino, magic, kind,
                     sha256, exif_json, exif_error, seen_run)
                    VALUES (?,?,?,?,?,?,?,NULL,NULL,NULL,'telephone',?,NULL,NULL,NULL,?)""",
                           (full, root, base + path.rsplit("/", 1)[0], name,
                            os.path.splitext(name)[1].lower(), size, mtime, kind_from_path(path), run))
                n_new += 1
            db.execute("UPDATE runs SET finished=? WHERE id=?",
                       (datetime.now().isoformat(timespec="seconds"), run))
            db.commit()
            pr.update(1, extra=folder)
        pr.done()
        print(f"Liste terminée : {n_new} nouveaux/modifiés, {n_same} inchangés.")
        print("2/3 Identification des fichiers sans extension connue (d'après leur contenu)")
        phone_identify(db, adb, base)
        if not args.sans_empreinte:
            print("3/3 Empreintes SHA-256 (calculées par le téléphone : rien n'est copié)")
            phone_hash(db, adb, base)
    except (AdbError, subprocess.TimeoutExpired) as e:
        db.commit()
        sys.exit(f"\nERREUR de communication avec le téléphone : {e}\n"
                 "Rien de faux n'a été enregistré. Vérifiez le câble, déverrouillez le téléphone, relancez.")
    except KeyboardInterrupt:
        db.commit()
        print("\n\nInterrompu. Relancez la même commande pour reprendre.")
        sys.exit(130)
    n_err = db.execute("SELECT COUNT(*) FROM errors WHERE stage LIKE 'android%' AND run>=?",
                       (first_run or 0,)).fetchone()[0]
    print(f"\nTerminé — erreurs de ce scan : {n_err}"
          + (" (détail : SELECT * FROM errors WHERE stage LIKE 'android%' ORDER BY run DESC)" if n_err else "")
          + (f".  {P.suite(P.CMD + ' telephone bilan' + P.opt_db(args.db))}" if P.HINTS else "."))


def phone_identify(db, adb, base):
    """Fichiers « autre » sans extension connue : le téléphone lit leurs premiers octets et le CONTENU
    décide (ex. photos WhatsApp sans « .jpg »). Chaque fichier n'est lu qu'une fois."""
    present, _ = I.present_rows(db)
    todo = [r for r in present if r["root"].startswith(base + "/") and r["kind"] == "autre"
            and r["magic"] == "telephone" and r["ext"].rstrip(".") not in NON_MEDIA_EXT]
    if not todo:
        return
    pr = I.Progress("identification", total=len(todo), unit="fichiers")
    for chunk in batches(todo, key=lambda r: r["path"]):
        local = {r["path"][len(base):]: r for r in chunk}
        cmd = ("for f in " + " ".join(q(p) for p in local) +
               "; do printf '%s\t' \"$f\"; head -c 32 \"$f\" | od -An -tx1 | tr -d ' \\n'; echo; done")
        try:
            out = adb.sh(cmd, timeout=600)
        except (AdbError, subprocess.TimeoutExpired):
            out = ""
        got = {}
        for line in out.splitlines():
            path, _, hexa = line.partition("\t")
            try:
                got[path] = bytes.fromhex(hexa.strip())
            except ValueError:
                pass
        for p, r in local.items():
            if p not in got:
                I.log_error(db, r["seen_run"], r["path"], "android-identification", "non lu (retenté au prochain scan)")
                continue
            magic = I.sniff_bytes(got[p])
            kind = I.VISUAL.get(magic) or ("audio" if magic in I.AUDIO_MAGIC else "autre")
            db.execute("UPDATE files SET magic=?, kind=? WHERE path=?", (magic, kind, r["path"]))
        db.commit()
        pr.update(len(chunk))
    pr.done()


def phone_hash(db, adb, base):
    kinds = tuple(COPY_KINDS)
    present, _ = I.present_rows(db)
    todo = [r for r in present if r["root"].startswith(base + "/") and not r["sha256"] and r["kind"] in kinds]
    pr = I.Progress("empreintes", total=len(todo), unit="fichiers", total_bytes=sum(r["size"] for r in todo))
    for chunk in batches(todo, key=lambda r: r["path"], size=lambda r: r["size"]):
        local = {r["path"][len(base):]: r for r in chunk}
        size = sum(r["size"] for r in chunk)
        try:
            out = adb.sh("sha256sum " + " ".join(q(p) for p in local) + " 2>&1",
                         timeout=300 + size / (20 * 2**20))       # >= 20 Mo/s
        except subprocess.TimeoutExpired as e:
            out = (e.stdout or b"").decode("utf-8", "replace")   # garder ce qui a été calculé
        except AdbError:
            out = ""
        got = {}
        for line in out.splitlines():
            m = re.match(r"^\\?([0-9a-f]{64})\s+\*?(/.*)$", line)
            if m:
                got[m.group(2)] = m.group(1)
        run = next(iter(local.values()))["seen_run"]
        for p, r in local.items():
            if p in got:
                db.execute("UPDATE files SET sha256=? WHERE path=?", (got[p], r["path"]))
            else:
                I.log_error(db, run, r["path"], "android-hash", "empreinte non obtenue (retentée au prochain scan)")
        db.commit()
        pr.update(len(chunk), size=size, extra=I._short(chunk[-1]["path"][len(base):]))
    pr.done()


# ----------------------------------------------------------------------------- plan

def _is_reliable_pc_copy(r):
    """Une copie PC compte seulement si elle est hors cache/temp/config et existe ENCORE."""
    if r["root"].startswith("android://") or r["kind"] not in COPY_KINDS or not r["sha256"]:
        return False
    if I.location_hint(os.sep + I.rel_racine(r["path"], r["root"])):
        return False
    try:
        return os.path.getsize(r["path"]) == r["size"]
    except OSError:
        return False


def load(db, ident=None):
    present, _ = I.present_rows(db)
    prefix = f"android://{ident}/" if ident else "android://"
    phone = [r for r in present if r["root"].startswith(prefix)]
    pc_candidates = defaultdict(list)
    phone_sha = {r["sha256"] for r in phone if r["sha256"]}
    for r in present:
        if r["sha256"] in phone_sha and not r["root"].startswith("android://"):
            pc_candidates[r["sha256"]].append(r)
    pc_sha = {s for s, rs in pc_candidates.items() if any(_is_reliable_pc_copy(r) for r in rs)}
    return phone, pc_sha


def version(r):
    return r["sha256"] or f"taille:{r['size']}"


def plan(db, phone, pc_sha, include_present=False, include_trash=False):
    """Un exemplaire par contenu absent du PC. Un contenu n'est « traité » que lorsqu'une copie a
    réussi ; sinon on essaie d'abord les chemins qui n'ont pas encore échoué."""
    db.executescript(COPY_SCHEMA)
    faites = {(r["src"], r["version"]): r["dest"]
              for r in db.execute("SELECT src, version, dest FROM android_copies2 WHERE status='ok'")}

    a_menage = db.execute("SELECT 1 FROM sqlite_master WHERE name='menage_fichiers'").fetchone()

    def copie_la(r):
        """La copie réussie existe-t-elle ENCORE ? (sur un disque débranché : supposée là, jamais refaite)"""
        d = faites.get((r["path"], version(r)))
        if d and a_menage and not r["sha256"] and db.execute(
                "SELECT 1 FROM menage_fichiers WHERE src=? COLLATE NOCASE AND taille=? AND etat IN ('ecarte','purge')",
                (d, r["size"])).fetchone():
            return True                                  # écartée par le ménage : contenu confié, déjà au PC
        try:
            return bool(d) and (V.is_parked(d) or os.path.getsize(_S_.long_path(d)) == r["size"])
        except OSError:
            return False
    fails = Counter(r["src"] for r in db.execute("SELECT src FROM android_copies2 WHERE status<>'ok'"))
    kinds = COPY_KINDS | ({"corbeille"} if include_trash else set())
    groups = defaultdict(list)
    for r in phone:
        if r["kind"] in kinds:
            groups[r["sha256"] or ("sans:" + r["path"])].append(r)
    todo, done = [], 0
    for rs in groups.values():
        if any(copie_la(r) for r in rs):
            done += 1
            continue
        if not include_present and rs[0]["sha256"] and rs[0]["sha256"] in pc_sha:
            continue
        rs.sort(key=lambda r: (r["kind"] == "corbeille", fails[r["path"]], r["path"]))
        todo.append(rs[0])
    return todo, done


# ----------------------------------------------------------------------------- bilan

def cmd_bilan(args):
    db = I.open_db(args.db, create=False)
    phone, pc_sha = load(db, args.serial)
    if not phone:
        sys.exit(f"Aucun téléphone dans cette base : lancez d'abord « {P.CMD} telephone scan ».")
    H = I.human
    phones = Counter(r["root"].split("/")[2] for r in phone)
    label = f"{len(phones)} téléphone" + ("s" if len(phones) > 1 else "")
    print(f"=== {label} : {len(phone)} fichiers, {H(sum(r['size'] for r in phone))}")
    if len(phones) > 1:
        for ident, n in phones.items():
            print(f"    {ident} : {n} fichiers   (bilan d'un seul : --serial {ident})")

    print("\n--- Par nature (d'après l'extension ; le contenu sera vérifié après copie) ---")
    by = defaultdict(lambda: [0, 0])
    for r in phone:
        by[r["kind"]][0] += 1
        by[r["kind"]][1] += r["size"]
    for k, (n, s) in sorted(by.items(), key=lambda x: -x[1][1]):
        print(f"  {k:12s} {n:8d}  {H(s):>10s}")

    print("\n--- Par dossier (les 25 plus gros) ---")
    byd = defaultdict(lambda: [0, 0])
    for r in phone:
        parts = r["dir"].split("/sdcard/", 1)[-1].split("/")
        key = "/".join(parts[:4] if parts[0] == "Android" else parts[:2])
        byd[key][0] += 1
        byd[key][1] += r["size"]
    for d, (n, s) in sorted(byd.items(), key=lambda x: -x[1][1])[:25]:
        print(f"  {n:8d}  {H(s):>10s}  {d}")

    media = [r for r in phone if r["kind"] in COPY_KINDS]
    on_pc = [r for r in media if r["sha256"] in pc_sha]
    no_hash = [r for r in media if not r["sha256"]]
    todo, done = plan(db, phone, pc_sha)
    need = sum(r["size"] for r in todo)
    print("\n--- Copie vers le PC ---")
    print(f"  médias sur le téléphone                     : {len(media):7d}  {H(sum(r['size'] for r in media)):>10s}")
    print(f"  déjà sur le PC (copie fiable, encore là)    : {len(on_pc):7d}  {H(sum(r['size'] for r in on_pc)):>10s}")
    if done:
        print(f"  déjà copiés par ce script                   : {done:7d}")
    print(f"  À COPIER (un exemplaire par contenu)        : {len(todo):7d}  {H(need):>10s}")
    if no_hash:
        print(f"  ⚠ {len(no_hash)} médias sans empreinte : copiés par prudence (relancez scan pour les calculer)")
    skipped = {k: by[k] for k in ("corbeille", "statut", "autre", "sidecar", "junk") if k in by}
    if skipped:
        print("  NON copiés : " + ", ".join(f"{k} {n} ({H(s)})" for k, (n, s) in skipped.items()))
        if "corbeille" in skipped:
            print("    (corbeille = supprimées dans Google Photos il y a < 30 j ; --inclure-corbeille pour les copier)")
    if args.dest:
        _space_ok(args.dest, need)


def _space_ok(dest, need):
    probe = os.path.abspath(dest)
    while not os.path.isdir(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            print(f"  ⚠ impossible de vérifier l'espace libre pour {dest}")
            return True
        probe = parent
    free = shutil.disk_usage(probe).free
    ok = free > need + 2 * 2**30
    print(f"  espace libre sur la destination : {I.human(free)} -> "
          + ("suffisant" if ok else f"INSUFFISANT (il faut {I.human(need)} + 2 Go de marge)"))
    return ok


# ----------------------------------------------------------------------------- copie

def sha_local(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


class Targets:
    """Attribue à chaque fichier un chemin final UNIQUE, comparé sans tenir compte de la casse
    (NTFS) : jamais deux fichiers vers le même nom, jamais d'écrasement d'un fichier existant."""

    def __init__(self, db):
        self.taken = {os.path.normcase(r[0]).lower() for r in db.execute("SELECT dest FROM android_copies2")}

    def get(self, wanted):
        stem, ext = os.path.splitext(wanted)
        cand, i = wanted, 1
        while os.path.normcase(cand).lower() in self.taken or os.path.lexists(cand):
            i += 1
            cand = f"{stem} ({i}){ext}"
        self.taken.add(os.path.normcase(cand).lower())
        return cand


def other_copy_folders(db, dest):
    """Dossiers --dest de copies réussies, encore présents, différents de celui demandé : copier ailleurs
    disperserait les copies (et empêcherait de renommer l'ancien dossier vers le nouveau)."""
    want = os.path.normcase(os.path.abspath(dest))
    found = set()
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='android_copies2'").fetchone():
        return [], []                                      # aucune copie encore faite
    for src, d in db.execute("SELECT src, dest FROM android_copies2 WHERE status='ok'"):
        if not d or not src or not src.startswith("android://"):
            continue
        # dest = <dest>\<modèle>_<série>\<chemin sur le téléphone> : on remonte d'autant de niveaux que le
        # chemin du téléphone en compte, +1 (on ne cherche PAS « sdcard », qui peut figurer dans <dest>)
        levels = len([x for x in src[len("android://"):].split("/")[1:] if x]) + 1
        p = d
        for _ in range(levels):
            p = os.path.dirname(p)
        found.add(p)
    others = [p for p in found if os.path.normcase(os.path.abspath(p)) != want]
    return sorted(p for p in others if os.path.isdir(p)), sorted(p for p in others if not os.path.isdir(p))


def cmd_copier(args):
    adb = Adb(args.serial)
    base = f"android://{adb.ident}"
    db = I.open_db(args.db, create=False)
    phone, pc_sha = load(db, adb.ident)
    if not phone:
        sys.exit(f"Ce téléphone n'est pas dans la base : lancez d'abord « {P.CMD} telephone scan ».")
    elsewhere, missing = other_copy_folders(db, args.dest)
    for p in missing:
        print(f"⚠ Des copies précédentes étaient dans {p}, introuvable (disque débranché ?). "
              "Si elles existent encore, arrêtez (Ctrl+C), rebranchez et relancez avec --dest.")
    if elsewhere:
        sys.exit("Des copies déjà faites sont dans un autre dossier : " + ", ".join(elsewhere) + "\n"
                 f"Reprenez-y la copie (--dest \"{elsewhere[0]}\"), ou déplacez d'abord ce dossier vers "
                 f"{os.path.abspath(args.dest)} puis « {P.CMD} deplacer --ancien … --nouveau … ».")
    todo, _ = plan(db, phone, pc_sha, args.inclure_presents, args.inclure_corbeille)
    dest_root = os.path.join(os.path.abspath(args.dest), safe_name(f"{adb.model}_{adb.ident}"))
    need = sum(r["size"] for r in todo)
    print(f"À copier : {len(todo)} fichiers, {I.human(need)}  ->  {dest_root}")
    if not todo:
        print("Rien à copier.")
        return
    if len(dest_root) > 120:
        print("⚠ Dossier de destination très long : des chemins risquent de dépasser 260 caractères.")
    os.makedirs(dest_root, exist_ok=True)
    V.record(db, [dest_root])                     # disque des copies : suivi s'il change de lettre
    if not _space_ok(dest_root, need):
        sys.exit("Copie annulée : libérez de la place ou choisissez une autre --dest.")
    staging = os.path.join(dest_root, ".en_cours")
    shutil.rmtree(staging, ignore_errors=True)               # restes d'une session interrompue (à nous)
    targets = Targets(db)

    by_dir = defaultdict(list)
    for r in todo:
        by_dir[r["dir"]].append(r)
    pr = I.Progress("copie", total=len(todo), unit="fichiers", total_bytes=need)
    n_ok = n_err = k = 0
    try:
        for phone_dir, items in by_dir.items():
            rel = phone_dir[len(base):].lstrip("/").split("/")
            local_dir = os.path.join(dest_root, *[safe_name(p) for p in rel])
            # déjà en place mais pas enregistré (copie interrompue juste après le placement) :
            # vérifié par empreinte puis simplement noté, au lieu d'être recopié en « (2) »
            pending = []
            for r in items:
                there = os.path.join(local_dir, safe_name(r["name"]))
                try:
                    if os.path.isfile(there) and os.path.getsize(there) == r["size"] and \
                            r["sha256"] and sha_local(there) == r["sha256"] and \
                            os.path.normcase(there).lower() not in targets.taken:
                        targets.taken.add(os.path.normcase(there).lower())
                        db.execute("INSERT OR REPLACE INTO android_copies2 VALUES (?,?,?,?,?,?)",
                                   (r["path"], version(r), there, "ok", None,
                                    datetime.now().isoformat(timespec="seconds")))
                        n_ok += 1
                        pr.update(1, size=r["size"])
                        continue
                except OSError:
                    pass
                pending.append(r)
            db.commit()
            items = pending
            # lots : noms simples et sans doublon de casse ; les autres un par un
            seen_ci, plain, single = set(), [], []
            for r in items:
                ci = r["name"].lower()
                (plain if safe_name(r["name"]) == r["name"] and ci not in seen_ci else single).append(r)
                seen_ci.add(ci)
            jobs = [(b, False) for b in batches(plain, key=lambda r: r["path"], size=lambda r: r["size"])]
            jobs += [([r], True) for r in single]
            for batch, one in jobs:
                k += 1
                tmp = os.path.join(staging, str(k))
                size = sum(r["size"] for r in batch)
                try:
                    os.makedirs(tmp, exist_ok=True)
                    target = os.path.join(tmp, "f.part") if one else tmp
                    rc, msg = adb.pull([r["path"][len(base):] for r in batch], target,
                                       timeout=300 + size / (5 * 2**20))      # >= 5 Mo/s
                except subprocess.TimeoutExpired:
                    rc, msg = -1, "délai dépassé"
                except OSError as e:
                    rc, msg = -1, str(e)
                for r in batch:
                    got = os.path.join(tmp, "f.part" if one else r["name"])
                    status, why, final = "erreur", None, ""
                    try:
                        why = _verify(got, r)
                        if why is None:
                            os.makedirs(local_dir, exist_ok=True)
                            while True:                     # place définitive seulement si vérifié, sans écraser
                                final = targets.get(os.path.join(local_dir, safe_name(r["name"])))
                                try:
                                    _S_.deplacer_sans_ecraser(got, final)
                                    break
                                except FileExistsError:     # apparu entre-temps (synchroniseur…) : autre nom
                                    continue
                            status = "ok"
                    except OSError as e:
                        why = f"{type(e).__name__}: {e}"
                    db.execute("INSERT OR REPLACE INTO android_copies2 VALUES (?,?,?,?,?,?)",
                               (r["path"], version(r), final, status,
                                None if status == "ok" else (why or msg[-300:]),
                                datetime.now().isoformat(timespec="seconds")))
                    n_ok += status == "ok"
                    n_err += status != "ok"
                shutil.rmtree(tmp, ignore_errors=True)   # ne contient que NOS copies non vérifiées
                db.commit()
                pr.update(len(batch), size=size, extra=f"erreurs : {n_err}  {I._short(phone_dir[len(base):], 50)}")
    except KeyboardInterrupt:
        db.commit()
        shutil.rmtree(staging, ignore_errors=True)
        print(f"\n\nInterrompu après {n_ok} fichiers copiés. Relancez la même commande pour reprendre.")
        sys.exit(130)
    shutil.rmtree(staging, ignore_errors=True)
    pr.done()
    I.S.bump(db, "inventaire")                      # les copies changent ce que le plan doit attendre
    db.commit()
    print(f"\nCopiés et vérifiés : {n_ok}   en erreur : {n_err}"
          + ("  -> relancez la même commande ; détail : SELECT * FROM android_copies2 WHERE status<>'ok'"
             if n_err else ""))
    if P.HINTS:
        print(P.suite(f"{P.CMD} scan \"{os.path.abspath(args.dest)}\"{P.opt_db(args.db)}"))


def _verify(local, r):
    """None si la copie est conforme, sinon la raison."""
    if not os.path.isfile(local):
        return "fichier absent après copie"
    if os.path.getsize(local) != r["size"]:
        return (f"taille {os.path.getsize(local)} au lieu de {r['size']} "
                "(fichier modifié sur le téléphone ? relancez scan)")
    if r["sha256"] and sha_local(local) != r["sha256"]:
        return "empreinte différente du téléphone"
    return None


# ----------------------------------------------------------------------------- vérification

def cmd_verifier(args):
    """Contrôle de bout en bout, sans téléphone : n'affiche que des NOMBRES
    (les noms de fichiers seulement avec --exemples, à l'écran de l'utilisateur)."""
    db = I.open_db(args.db, create=False)
    db.executescript(COPY_SCHEMA)
    phone, pc_sha = load(db, args.serial)
    if not phone:
        sys.exit("Aucun téléphone dans cette base.")
    present, _ = I.present_rows(db)
    pc_by_path = {os.path.normcase(r["path"]): r for r in present if not r["root"].startswith("android://")}
    phone_by_path = {r["path"]: r for r in phone}
    ok = [c for c in db.execute("SELECT * FROM android_copies2 WHERE status='ok'")
          if c["src"] in phone_by_path]
    ex = defaultdict(list)
    problems = Counter()
    transitions = Counter()
    for c in ok:
        src = phone_by_path[c["src"]]
        try:
            size = os.path.getsize(c["dest"])
        except OSError:
            problems["copie introuvable sur le disque"] += 1
            ex["copie introuvable sur le disque"].append(c["dest"])
            continue
        if size != src["size"]:
            problems["taille différente du téléphone"] += 1
            ex["taille différente du téléphone"].append(c["dest"])
        pc = pc_by_path.get(os.path.normcase(c["dest"]))
        if pc is None:
            problems["copie pas encore inventoriée (lancer « trier.py scan » sur la destination)"] += 1
            continue
        if pc["sha256"] and src["sha256"] and pc["sha256"] != src["sha256"]:
            problems["empreinte différente du téléphone"] += 1
            ex["empreinte différente du téléphone"].append(c["dest"])
        transitions[(src["kind"], pc["kind"])] += 1
        if src["kind"] in I.MEDIA_KINDS and pc["kind"] not in I.MEDIA_KINDS:
            k = f"média du téléphone vu comme « {pc['kind']} » sur le PC"
            ex[k].append(c["dest"])
    todo, _ = plan(db, phone, pc_sha)
    print(f"=== Vérification : {len(ok)} copies réussies enregistrées ===")
    print(f"  restant à copier selon le plan : {len(todo)}")
    if problems:
        print("\n⚠ Problèmes :")
        for k, n in problems.most_common():
            print(f"  {n:7d}  {k}")
    else:
        print("  toutes les copies existent, ont la bonne taille et la bonne empreinte : OK")
    print("\n--- Nature : téléphone (extension) -> PC (contenu, exiftool) ---")
    for (a, b), n in sorted(transitions.items(), key=lambda x: -x[1]):
        flag = "" if a == b else ("   <- reclassé" + ("  ⚠ ÉCARTÉ DES MÉDIAS" if a in I.MEDIA_KINDS
                                                       and b not in I.MEDIA_KINDS else ""))
        print(f"  {a:10s} -> {b:10s} {n:7d}{flag}")
    if args.exemples:
        print(f"\n--- Exemples (affichés sur TON écran uniquement) ---")
        for k, paths in ex.items():
            print(f"  {k} :")
            for p in paths[:args.exemples]:
                print(f"     {p}")


# ----------------------------------------------------------------------------- main

@_S_.ferme_bases
def main_args(argv):
    ap = argparse.ArgumentParser(prog="trier.py telephone", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan", help="Inventorie le téléphone (lecture seule, rien n'est copié)")
    s.add_argument("--db", default=P.DB)
    s.add_argument("--serial", help="si plusieurs appareils sont branchés")
    s.add_argument("--dossier", action="append",
                   help="dossier du téléphone à (re)scanner, répétable ; par défaut tout /sdcard "
                        "(sauf Android/data et Android/obb, privés aux applis)")
    s.add_argument("--sans-empreinte", action="store_true", help="ne pas calculer les empreintes")
    s.set_defaults(func=cmd_scan)
    b = sub.add_parser("bilan", help="Ce qui est sur le téléphone, déjà sur le PC, à copier")
    b.add_argument("--db", default=P.DB)
    b.add_argument("--serial", help="identifiant du téléphone (si plusieurs dans la base)")
    b.add_argument("--dest", default=P.COPIES_TEL, help="destination prévue, pour vérifier l'espace libre")
    b.set_defaults(func=cmd_bilan)
    c = sub.add_parser("copier", help="Copie vers le PC ce qui n'y est pas encore (vérifié, reprenable)")
    c.add_argument("--db", default=P.DB)
    c.add_argument("--serial")
    c.add_argument("--dest", default=P.COPIES_TEL, help="dossier des copies (défaut : copies_telephones)")
    c.add_argument("--inclure-presents", action="store_true", help="copier aussi ce qui est déjà sur le PC")
    c.add_argument("--inclure-corbeille", action="store_true", help="copier aussi la corbeille Google Photos")
    c.set_defaults(func=cmd_copier)
    v = sub.add_parser("verifier", help="Contrôle les copies (nombres seulement, sans téléphone)")
    v.add_argument("--db", default=P.DB)
    v.add_argument("--serial", help="identifiant du téléphone (si plusieurs dans la base)")
    v.add_argument("--exemples", type=int, default=0, metavar="N",
                   help="afficher N noms de fichiers par problème (à l'écran seulement)")
    v.set_defaults(func=cmd_verifier)
    args = ap.parse_args(argv)
    if getattr(args, "dest", None):
        args.dest = _S_.chemin_saisi(args.dest)          # « E: » = racine de E:, pas son dossier courant
    from . import journal as _J_
    _J_.demarrer("telephone " + args.cmd, getattr(args, "db", None), argv)
    with I.S.Verrou(args.db):                       # une seule commande écrit dans la base à la fois
        args.func(args)


@_S_.ferme_bases
def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main_args(sys.argv[1:] if argv is None else argv)

