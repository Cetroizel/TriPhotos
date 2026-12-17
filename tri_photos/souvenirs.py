"""
souvenirs — tire une sélection tournante de souvenirs depuis la photothèque, à garder sur le
téléphone : quelques Go au lieu de toute la photothèque, renouvelés à chaque tirage.

    python trier.py souvenirs --phototheque "C:\\...\\Phototheque" --sortie "C:\\...\\Souvenirs" --budget 3

À chaque tirage :
  - environ 20 % du budget : « ce jour-là » (photos prises à ± 3 jours de la date du jour, les
    années précédentes ; seulement les photos à date précise) ;
  - le reste : au hasard, ÉQUILIBRÉ PAR ANNÉE, en privilégiant ce qui n'a jamais été tiré, et sans
    reprendre ce qui était dans le tirage précédent ;
  - photos ALLÉGÉES (taille écran ; date, appareil, profil couleur et orientation conservés) ;
    vidéos copiées telles quelles (au plus 30 % du budget, et pas les trop grosses) ;
  - AUCUNE POSITION GPS dans le tirage (photos et vidéos, relues), sauf --garder-gps : ces fichiers
    repartent souvent du téléphone. Un fichier dont on ne peut pas retirer la position n'est pas tiré ;
  - captures d'écran et images diverses exclues.

Le dossier de sortie ne contient QUE des médias : copie tout son contenu sur le téléphone.
L'historique et la liste du tirage sont gardés à part (dossier « <sortie>_etat »).
Seuls les fichiers créés par le tirage précédent (même nom, même taille, même date) sont remplacés :
tout autre fichier du dossier de sortie est laissé intact. La photothèque n'est jamais modifiée.
1 Go = 1 000 000 000 octets (comme sur le téléphone).

Prérequis : Python 3.10+, `pip install pillow` (et `pip install pillow-heif` pour les photos HEIC).
"""

import os
import re
import sys
import json
import time
import random
import shutil
import argparse
from collections import Counter, defaultdict, deque
from datetime import datetime, date
from . import socle as _S_

PHOTO_EXT = {".jpg", ".jpeg", ".jpe", ".jfif", ".heic", ".heif", ".png", ".webp", ".tif", ".tiff"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".3gp", ".mkv", ".avi", ".mts", ".m2ts", ".webm"}
DEFAULT_EXCLUDE = ["Captures d'écran", "Images diverses"]
IMPRECISE_TOP = {"à vérifier"}                    # dates douteuses : jamais dans « ce jour-là »
_NUM_PREFIX = re.compile(r"^\d+[\s._-]*")


def top_key(name):
    """Nom de dossier du haut comparable : « 2 Captures d'écran » ~ « Captures d'écran » (numéro d'ordre ignoré)."""
    rest = _NUM_PREFIX.sub("", name).strip()
    return (rest or name).lower()                  # « 2019 » reste « 2019 » (pas de nom vide)
MANIFEST = "tirage.json"
HISTORY = "historique.json"
NAME_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})_(\d{2})(\d{2})(\d{2})_")
FOLDER_YEAR = re.compile(r"^(19|20)\d{2}$")
FOLDER_MONTH = re.compile(r"^((?:19|20)\d{2})-(\d{2})$")
GB = 1_000_000_000


class Stop(Exception):
    """Arrêt propre avec un message (sans chemin de photo)."""


# ----------------------------------------------------------------------------- inventaire de la photothèque

def when(rel):
    """(date, précise ?) d'un fichier de la photothèque : préfixe du nom (2023-07-14_153210_…),
    sinon dossier mois/année (imprécis). None si aucune date lisible."""
    name = os.path.basename(rel)
    m = NAME_DATE.match(name)
    if m:
        try:
            return datetime(*map(int, m.groups())), True
        except ValueError:
            pass
    parts = re.split(r"[\\/]", rel)[:-1]
    for p in reversed(parts):
        m = FOLDER_MONTH.match(p)
        if m:
            try:
                return datetime(int(m.group(1)), int(m.group(2)), 1), False
            except ValueError:
                pass
    for p in reversed(parts):
        if FOLDER_YEAR.match(p):
            return datetime(int(p), 1, 1), False
    return None


def collect(root, exclude):
    excl = {top_key(e) for e in exclude}
    items, stack = [], [root]
    while stack:
        d = stack.pop()
        try:
            entries = list(os.scandir(d))
        except OSError:
            continue
        for e in entries:
            if e.name.startswith("."):
                continue
            rel = os.path.relpath(e.path, root)
            if e.is_dir(follow_symlinks=False):
                if os.sep not in rel and top_key(rel) in excl:
                    continue
                stack.append(e.path)
                continue
            ext = os.path.splitext(e.name)[1].lower()
            kind = "photo" if ext in PHOTO_EXT else "video" if ext in VIDEO_EXT else None
            if not kind or e.name.endswith(".part~"):
                continue
            w = when(rel)
            if not w:
                continue
            try:
                size = e.stat().st_size
            except OSError:
                continue
            precise = w[1] and top_key(rel.split(os.sep)[0]) not in IMPRECISE_TOP
            items.append({"rel": rel, "kind": kind, "size": size, "dt": w[0], "precise": precise})
    return items


# ----------------------------------------------------------------------------- tirage

def ce_jour(dt, today, fenetre=3):
    """Pris à ± fenetre jours de la date du jour (y compris à cheval sur le Nouvel An), une année
    PRÉCÉDENTE."""
    d = dt.date()
    if d.year >= today.year:
        return False
    gaps = []
    for y in (today.year - 1, today.year, today.year + 1):
        try:
            gaps.append(abs((d.replace(year=y) - today).days))
        except ValueError:                                         # 29 février
            gaps.append(abs((date(y, 2, 28) - today).days))
    return min(gaps) <= fenetre


def order(items, history, last, today, video_max, rng):
    """Ordre de priorité (le budget s'applique ensuite sur les tailles RÉELLES) :
    « ce jour-là » d'abord, puis tourniquet sur les années ; dans chaque groupe, hasard parmi les
    moins récemment tirés. Ce qui était dans le tirage précédent (n° last) passe EN DERNIER : il ne
    revient que si tout le reste est déjà pris (petite photothèque, gros budget)."""
    pool = [it for it in items if not (it["kind"] == "video" and it["size"] > video_max)]
    fresh = [it for it in pool if last == 0 or history.get(it["rel"], -1) != last]
    again = [it for it in pool if last and history.get(it["rel"], -1) == last]

    def ordered(group):
        g = group[:]
        rng.shuffle(g)
        g.sort(key=lambda it: history.get(it["rel"], -1))          # tri stable : hasard préservé
        return g

    jour = ordered([it for it in fresh if it["precise"] and ce_jour(it["dt"], today)])
    by_year = defaultdict(list)
    for it in fresh:                                               # « ce jour-là » non retenus restent candidats
        by_year[it["dt"].year].append(it)
    queues = [deque(ordered(g)) for _, g in sorted(by_year.items())]
    rng.shuffle(queues)
    rest = []
    while any(queues):
        for q in queues:
            if q:
                rest.append(q.popleft())
    return jour, rest + ordered(again)


# ----------------------------------------------------------------------------- écriture

class GPSNonRetirable(Exception):
    """La copie ne peut pas être relue sans position : elle n'est pas tirée."""


_GPS_LUS = ["-GPSLatitude", "-GPSLongitude", "-GPSCoordinates", "-GPSPosition", "-LocationInformation"]


def retirer_gps(path):
    """Retire la position GPS de NOTRE copie (dossier du tirage, jamais la photothèque), puis la relit : True
    seulement si exiftool la lit sans erreur et n'y trouve plus aucune position. Arguments passés par -@
    (fichier d'arguments en UTF-8) : un nom accentué ne passe pas en ligne de commande sous Windows."""
    import subprocess
    exe = shutil.which("exiftool")
    if not exe:
        return False

    def ex(args):
        return subprocess.run([exe, "-@", "-"], input="\n".join(["-charset", "filename=utf8", *args, path]) + "\n",
                              capture_output=True, encoding="utf-8", errors="replace", timeout=600)
    try:
        ex(["-q", "-q", "-overwrite_original", "-gps:all=", "-xmp:gps*=", "-GPSCoordinates=",
            "-LocationInformation="])
        lu = ex(["-n", "-s3", *_GPS_LUS])
    except (OSError, subprocess.SubprocessError):
        return False
    return lu.returncode == 0 and not lu.stdout.strip()


def make_light(src, dst, cote, qualite, garder_gps=False):
    """Photo allégée : plus grand côté <= cote ; EXIF (date, appareil…) et profil couleur conservés, position
    GPS retirée (sauf garder_gps) ; orientation appliquée. False si l'image ne peut pas être lue (on copiera
    l'original)."""
    try:
        from PIL import Image, ImageOps
        Image.MAX_IMAGE_PIXELS = None                              # photothèque de confiance (panoramas)
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except ImportError:
            pass
        with Image.open(src) as im:
            exif = im.getexif()
            icc = im.info.get("icc_profile")
            im.draft("RGB", (cote, cote))                          # JPEG : décodage directement réduit
            im.load()
            if im.mode in ("I;16", "I;16B", "I;16L", "I"):
                im = im.point(lambda v: v * (1 / 256)).convert("L")
            if im.mode in ("RGBA", "LA", "P", "PA"):
                im = im.convert("RGBA")
                bg = Image.new("RGB", im.size, (255, 255, 255))   # transparence -> fond blanc
                bg.paste(im, mask=im.getchannel("A"))
                im = bg
            im.thumbnail((cote, cote))
            im = ImageOps.exif_transpose(im) or im
            if exif:
                exif[0x0112] = 1                                   # orientation déjà appliquée
                if not garder_gps and 0x8825 in exif:
                    del exif[0x8825]                               # bloc GPS : la position de la maison, de l'école…
            im = im.convert("RGB")
            kw = {"quality": qualite, "exif": exif.tobytes() if exif else b""}
            if icc:
                kw["icc_profile"] = icc
            im.save(dst, "JPEG", **kw)
        return True
    except Exception:
        try:
            os.remove(dst)                                         # jamais de fichier à moitié écrit
        except OSError:
            pass
        return False


def load_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        raise Stop(f"Fichier d'état illisible : {path}\nRenomme-le (ex. en .bak) pour repartir de zéro, "
                   "ou restaure une sauvegarde.")


def write_json(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def human(n):
    for u in ("o", "Ko", "Mo"):
        if n < 1000:
            return f"{n:.1f} {u}"
        n /= 1000
    return f"{n:.2f} Go"


def ours(path, rec):
    """Le fichier est-il bien celui que nous avons créé (même taille, même date) ?"""
    try:
        st = os.stat(path)
    except OSError:
        return False
    return st.st_size == rec["size"] and abs(st.st_mtime - rec["mtime"]) < 2


def set_time(path, dt):
    try:
        ts = dt.timestamp()
        os.utime(path, (ts, ts))
    except (OSError, OverflowError, ValueError):                   # ex. avant 1970 sous Windows
        pass


def run(args):
    root = _S_.chemin_saisi(args.phototheque)
    out = _S_.chemin_saisi(args.sortie)
    etat = _S_.chemin_saisi(args.etat) if args.etat else out.rstrip("\\/") + "_etat"
    if not os.path.isdir(root):
        raise Stop("Photothèque introuvable.")
    for other in (out, etat):
        try:
            common = os.path.normcase(os.path.commonpath([root, other]))
        except ValueError:
            common = None
        if common in (os.path.normcase(root), os.path.normcase(other)):
            raise Stop("Les dossiers de sortie et d'état doivent être À CÔTÉ de la photothèque.")
    if os.path.normcase(etat) == os.path.normcase(out):
        raise Stop("Le dossier d'état doit être distinct du dossier de sortie.")
    budget = int(args.budget * GB)
    os.makedirs(out, exist_ok=True)
    os.makedirs(etat, exist_ok=True)
    hist = load_json(os.path.join(etat, HISTORY), {"tirage": 0, "vus": {}})
    manifest = load_json(os.path.join(etat, MANIFEST), {"fichiers": []})

    items = collect(root, args.exclure if args.exclure else DEFAULT_EXCLUDE)
    if not items:
        raise Stop("Aucune photo ni vidéo datée trouvée dans la photothèque.")
    today = date.fromisoformat(args.date) if args.date else date.today()
    rng = random.Random(args.graine)
    n = hist["tirage"] + 1
    jour, rest = order(items, hist["vus"], hist["tirage"], today, args.video_max * 1_000_000, rng)

    # 1) préparation À CÔTÉ, dans un dossier unique (le tirage précédent reste intact)
    for e in os.scandir(out):
        if e.is_dir() and e.name.startswith(".nouveau_tirage"):
            shutil.rmtree(e.path, ignore_errors=True)
    staging = os.path.join(out, f".nouveau_tirage_{os.getpid()}_{int(time.time())}")
    os.makedirs(staging)
    names, written, chosen, stats = set(), [], [], Counter()
    used = used_video = 0
    cap_jour, cap_video = budget * args.ce_jour / 100, budget * args.videos / 100

    def unique(name):
        stem, ext = os.path.splitext(name)
        k = 1
        while name.lower() in names:
            k += 1
            name = f"{stem} ({k}){ext}"
        return name

    def produce(it):
        src = os.path.join(root, it["rel"])
        base = os.path.basename(it["rel"])
        if it["kind"] == "photo" and not args.originaux:
            name = unique(os.path.splitext(base)[0] + ".jpg")
            dst = os.path.join(staging, name)
            if make_light(src, dst, args.cote, args.qualite, args.garder_gps):
                set_time(dst, it["dt"])
                return name, os.path.getsize(dst), "photos allégées"
            kind = "photos copiées telles quelles (format non lisible)"
        else:
            kind = "vidéos" if it["kind"] == "video" else "photos (originaux)"
        name = unique(base)
        dst = os.path.join(staging, name)
        try:
            shutil.copy2(src, dst)
            if not args.garder_gps and not retirer_gps(dst):      # copie telle quelle : position retirée, relue
                raise GPSNonRetirable()
        except BaseException:
            try:
                os.remove(dst)
            except OSError:
                pass
            raise
        set_time(dst, it["dt"])
        return name, os.path.getsize(dst), kind

    taken = set()
    for phase, queue in (("jour", jour), ("reste", rest)):
        misses, limit = 0, (cap_jour if phase == "jour" else budget)
        for it in queue:
            if it["rel"] in taken:
                continue
            if used >= limit * 0.995 or misses > (30 if phase == "jour" else 300):
                break
            if it["kind"] == "video" and (used_video + it["size"] > cap_video or used + it["size"] > limit):
                continue
            try:
                name, size, kind = produce(it)
            except GPSNonRetirable:
                stats["non tirés : position GPS impossible à retirer (fichier illisible, ou exiftool absent ; --garder-gps pour les prendre)"] += 1
                taken.add(it["rel"])
                continue
            except OSError as e:
                stats[f"erreur : {type(e).__name__}"] += 1
                continue
            if used + size > limit:                                # trop gros : on retire, on continue
                os.remove(os.path.join(staging, name))
                misses += 1
                continue
            misses = 0
            names.add(name.lower())
            written.append(name)
            chosen.append(it)
            taken.add(it["rel"])
            stats[kind] += 1
            used += size
            if it["kind"] == "video":
                used_video += size
            if len(written) % 100 == 0:
                print(f"\r  préparation : {len(written)} fichiers, {human(used)} / {human(budget)}",
                      end="", flush=True)
    print()
    if not written:
        shutil.rmtree(staging, ignore_errors=True)
        raise Stop("Budget trop petit pour la moindre photo.")

    # 2) bascule sûre : on note D'ABORD ancien + nouveau (rien ne peut devenir orphelin), puis on
    #    retire l'ancien tirage (seulement nos fichiers intacts), puis on met le nouveau en place
    new_recs = [{"nom": nm, "size": os.path.getsize(os.path.join(staging, nm)),
                 "mtime": os.path.getmtime(os.path.join(staging, nm))} for nm in written]
    old_recs = [r for r in manifest.get("fichiers", []) if isinstance(r, dict)
                and os.path.basename(r.get("nom", "")) == r.get("nom")]
    write_json(os.path.join(etat, MANIFEST), {"tirage": n, "en_cours": True, "fichiers": old_recs + new_recs})
    kept_old, removed = [], 0
    for r in old_recs:
        p = os.path.join(out, r["nom"])
        if not os.path.exists(p):
            continue
        if not ours(p, r):
            stats["ancien fichier modifié depuis : conservé"] += 1
            continue
        try:
            os.remove(p)
            removed += 1
        except OSError:
            kept_old.append(r)                                     # verrouillé : retenté au prochain tirage
            stats["ancien fichier non supprimé (verrouillé ?) : retenté au prochain tirage"] += 1
    placed = []
    for r in new_recs:
        stem, ext = os.path.splitext(r["nom"])
        target, k = os.path.join(out, r["nom"]), 1
        while True:
            if not os.path.lexists(target):                        # sinon : un fichier qui n'est pas (plus) à nous
                try:
                    _S_.deplacer_sans_ecraser(os.path.join(staging, r["nom"]), target)
                    break
                except FileExistsError:                            # apparu entre-temps : nom suivant
                    pass
            k += 1
            target = os.path.join(out, f"{stem} ({k}){ext}")
        placed.append({**r, "nom": os.path.basename(target)})
    shutil.rmtree(staging, ignore_errors=True)
    write_json(os.path.join(etat, MANIFEST), {"tirage": n, "date": datetime.now().isoformat(timespec="seconds"),
                                              "fichiers": placed + kept_old})
    for it in chosen:
        hist["vus"][it["rel"]] = n
    hist["tirage"] = n
    write_json(os.path.join(etat, HISTORY), hist)

    # 3) résumé (que des nombres)
    total = sum(r["size"] for r in placed)
    seen = sum(1 for it in items if it["rel"] in hist["vus"])
    print(f"=== Tirage n° {n} : {len(placed)} souvenirs, {human(total)} (budget {args.budget} Go) ===")
    for k, v in sorted(stats.items()):
        print(f"  {v:6d}  {k}")
    print(f"  « ce jour-là » : {sum(1 for it in chosen if it['precise'] and ce_jour(it['dt'], today))}")
    years = Counter(it["dt"].year for it in chosen)
    print("  par année : " + "   ".join(f"{y}: {c}" for y, c in sorted(years.items())))
    print(f"  ancien tirage retiré : {removed} fichiers")
    print(f"  photothèque déjà parcourue : {seen}/{len(items)} ({100 * seen / len(items):.0f} %)")
    print("  position GPS : " + ("GARDÉE (--garder-gps)" if args.garder_gps else
                                 "retirée de tout le tirage (photos et vidéos), relue pour en être sûr"))
    print(f"\nDossier prêt : {out}\nCopie son contenu dans le dossier « Souvenirs » du téléphone, "
          "en remplaçant l'ancien.")


@_S_.ferme_bases
def main_args(argv):
    ap = argparse.ArgumentParser(prog="trier.py souvenirs", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--phototheque", required=True, help="racine de la photothèque classée")
    ap.add_argument("--sortie", required=True, help="dossier du tirage, à copier sur le téléphone")
    ap.add_argument("--etat", help="dossier de l'historique (par défaut : <sortie>_etat)")
    ap.add_argument("--budget", type=float, default=3.0, help="taille visée en Go (3 par défaut)")
    ap.add_argument("--ce-jour", type=float, default=20, help="%% du budget pour « ce jour-là » (20)")
    ap.add_argument("--videos", type=float, default=30, help="%% maximum du budget pour les vidéos (30)")
    ap.add_argument("--video-max", type=float, default=150, help="taille max d'une vidéo, en Mo (150)")
    ap.add_argument("--cote", type=int, default=2048, help="plus grand côté des photos allégées, en px (2048)")
    ap.add_argument("--qualite", type=int, default=85, help="qualité JPEG des photos allégées (85)")
    ap.add_argument("--originaux", action="store_true", help="copier les photos sans les alléger")
    ap.add_argument("--garder-gps", action="store_true", help="garder la position GPS (retirée par défaut)")
    ap.add_argument("--exclure", action="append", help="dossier de 1er niveau à exclure (répétable) ; "
                    f"par défaut : {', '.join(DEFAULT_EXCLUDE)}")
    ap.add_argument("--graine", type=int, help="pour refaire exactement le même tirage")
    ap.add_argument("--date", help="date du jour à utiliser (AAAA-MM-JJ), pour « ce jour-là »")
    args = ap.parse_args(argv)
    from . import journal as _J_
    _J_.demarrer("souvenirs", getattr(args, "db", None), argv)
    try:
        run(args)
    except Stop as e:
        sys.exit(str(e))
    except KeyboardInterrupt:
        raise
    except Exception as e:                                         # jamais de chemin de photo à l'écran
        sys.exit(f"Erreur inattendue ({type(e).__name__}). Le tirage précédent est conservé "
                 "ou sera nettoyé au prochain lancement.")


@_S_.ferme_bases
def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    try:
        main_args(sys.argv[1:] if argv is None else argv)
    except KeyboardInterrupt:
        sys.exit("\nInterrompu. Le tirage précédent est intact (ou sera nettoyé au prochain lancement).")

