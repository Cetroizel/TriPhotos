"""menage — mettre à l'écart, de façon RÉVERSIBLE, les originaux déjà présents dans la photothèque ET
dans une sauvegarde prouvée.

    python trier.py menage preparer --source <dossier> [--source …] [--max N] [--exemples]
    python trier.py menage ecarter --lot N        taper « ECARTER N » ; déplace dans la quarantaine du même disque
    python trier.py menage remettre --lot N       tout revient à sa place, à tout moment
    python trier.py menage etat                   lots, anomalies, ce qui reste dans les sources
    python trier.py menage purger --lot N         après 7 jours : taper « PURGER N » ; suppression DÉFINITIVE,
                                                  chaque fichier relu (photothèque + sauvegarde) juste avant
  Secours (aucune ne supprime) : menage restaurer | renoncer | abandonner --lot N | adopter <dossier L<N>>

Écarter ne SUPPRIME rien et ne libère pas de place : les fichiers sont renommés (même disque) dans
<racine du disque>\\_TriPhotos_NE_PAS_SUPPRIMER\\<base>\\L<N>\\<chemin d'origine>. Seul « purger », après le
délai de réflexion, supprime. Aucun nom de photo à l'écran sans --exemples.
"""
import os
import re
import sys
import json
import signal
import sqlite3
import argparse
from collections import Counter, defaultdict
from datetime import datetime

from . import socle as _S_
from . import chemins as P
from . import socle as S
from . import volumes as V
from . import sauvegarde as B

PREMIER_LOT = 50
MAX_DEFAUT = 1000

SCHEMA = """
CREATE TABLE IF NOT EXISTS menage_lots (
    id INTEGER PRIMARY KEY, cree TEXT, etat TEXT NOT NULL,   -- PREPARE ECARTEMENT ECARTE REMISE REMIS INVALIDE
    sources TEXT, phototheque TEXT, base_id TEXT, n INTEGER, taille INTEGER,
    ecarte_le TEXT, remis_le TEXT
);
CREATE TABLE IF NOT EXISTS menage_fichiers (
    id INTEGER PRIMARY KEY, lot INTEGER NOT NULL,
    role TEXT NOT NULL,              -- media | compagnon
    parent INTEGER,                  -- compagnon : id du média
    src TEXT NOT NULL,               -- chemin d'origine
    serie TEXT, monture TEXT,        -- disque (numéro de série) et sa lettre lors de la préparation
    qpath TEXT,                      -- chemin dans la quarantaine
    sha TEXT, taille INTEGER, mtime REAL,
    garant TEXT,                     -- fichier de la photothèque au même contenu
    archive TEXT,                    -- compagnon : sa copie dans la photothèque (_TriPhotos\\compagnons)
    etat TEXT NOT NULL,              -- candidat intention_ecart ecarte intention_retour remis retour_bloque refuse anomalie
    raison TEXT, maj TEXT
);
CREATE INDEX IF NOT EXISTS menage_fichiers_lot ON menage_fichiers(lot);
CREATE UNIQUE INDEX IF NOT EXISTS menage_un_seul_lot ON menage_fichiers(src)
    WHERE etat IN ('intention_ecart', 'ecarte', 'intention_retour', 'retour_bloque', 'anomalie', 'intention_purge');
"""
ACTIFS = ("intention_ecart", "ecarte", "intention_retour", "retour_bloque", "anomalie", "intention_purge")
DELAI_JOURS = 7                    # délai de réflexion entre l'écartement et la suppression définitive

COMPANION_EXT = {".xmp", ".aae", ".json", ".pp3", ".dop", ".cos", ".on1", ".thm", ".lrv"}   # réglages, métadonnées
LOGICIELS_FICHIERS = {".picasa.ini", "picasa.ini", "digikam4.db", "thumbnails-digikam.db", "zoner.db"}
LOGICIELS_DOSSIERS = {".picasaoriginals", "avchd", "video_ts", "bdmv", "captureone", "capture one", ".dtrash",
                      "lightroom", ".lrdata"}


OPT = ""                                # « --db … » à recopier dans les conseils (base non standard)


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _k(p):
    return os.path.normcase(os.path.abspath(p)).rstrip("\\/") + os.sep


def inside(path, top):
    return _k(path).startswith(_k(top))


class Critique:
    """Ctrl+C différé pendant un geste (intention -> geste -> résultat) : le geste va jusqu'au bout.
    Imbriquable : seule la section la plus extérieure reçoit le Ctrl+C et le relance à sa fin."""
    _depth = 0
    _hit = False
    _old = None

    def __enter__(self):
        cls = Critique
        if cls._depth == 0:
            cls._hit = False
            try:
                cls._old = signal.signal(signal.SIGINT, cls._h)
            except ValueError:                      # pas dans le fil principal
                cls._old = None
        cls._depth += 1
        return self

    @staticmethod
    def _h(*a):
        Critique._hit = True

    def __exit__(self, *exc):
        cls = Critique
        cls._depth -= 1
        if cls._depth == 0:
            if cls._old is not None:
                signal.signal(signal.SIGINT, cls._old)
            if cls._hit and exc[0] is None:
                raise KeyboardInterrupt
        return False


# ----------------------------------------------------------------------------- base de référence (autre PC)

REF = None                       # base d'un AUTRE ordinateur dont la photothèque et la sauvegarde font foi


class Ref:
    """Base d'un autre ordinateur, ouverte en LECTURE SEULE : sa photothèque, ses sauvegardes prouvées et ses
    contrôles servent de garants pour le ménage de CET ordinateur. Ses chemins (lettres de l'autre PC) sont
    retrouvés ici par le numéro de série des disques."""

    def __init__(self, path):
        import pathlib
        import sqlite3 as sq
        path = os.path.abspath(path)
        if not os.path.isfile(path):
            sys.exit(f"Base de référence introuvable : {path} (disque débranché ?). Rien n'a été fait.")
        try:
            self.db = _S_.connecter(pathlib.Path(path).as_uri() + "?mode=ro", uri=True, timeout=30)
            self.db.row_factory = sq.Row
            meta = dict(self.db.execute("SELECT cle, valeur FROM meta").fetchall())
        except sq.Error as e:
            sys.exit(f"Base de référence illisible ({type(e).__name__}). Rien n'a été fait.")
        self.path, self.base_id = path, meta.get("base_id")
        self.machine = meta.get("ordinateur", "?")
        if not self.base_id:
            sys.exit("La base de référence n'a pas d'identifiant (trop ancienne ?). Rien n'a été fait.")
        here = par_serie()
        self.moves = []                                  # (ancien point de montage, nouveau, numéro de série)
        self.vols = []
        if self.db.execute("SELECT 1 FROM sqlite_master WHERE name='volumes'").fetchone():
            for serial, mount in self.db.execute("SELECT serial, mount FROM volumes"):
                if V.is_parked(mount):
                    continue
                self.vols.append((mount, serial))
                if serial in here:
                    self.moves.append((mount, here[serial], serial))
        self.moves.sort(key=lambda x: -len(x[0]))
        self.vols.sort(key=lambda x: -len(x[0]))
        self.cibles = {}
        self.lib = self._phototheque()

    def remap(self, p):
        """Chemin noté sur l'autre PC -> chemin ici (même disque, autre lettre). Inchangé si disque absent."""
        if not p:
            return p
        for old, new, _serial in self.moves:
            if _k(p).startswith(_k(old)):
                return os.path.join(new, os.path.relpath(p, old))
        return p

    def serie_notee(self, p):
        """Numéro de série du disque sur lequel la base de référence a noté ce chemin, sinon None."""
        for old, serial in self.vols:
            if _k(p).startswith(_k(old)):
                return serial
        return None

    def cible(self, sid, cible):
        """Dossier ACTUEL d'une sauvegarde de la base de référence : par le numéro de série de son disque, sinon
        en cherchant sur les disques branchés le même chemin (sans la lettre) portant SON marqueur."""
        if sid in self.cibles:
            return self.cibles[sid]
        def ok(c):
            mk = B.lire_marqueur(c) or {}
            return mk.get("sauvegarde") == sid and mk.get("base") == self.base_id
        found = None
        mapped = self.remap(cible)
        if mapped != cible and ok(mapped):                # trouvée par le numéro de série de son disque
            found = mapped
        else:                                             # sinon : même chemin sur un autre disque, UNIQUE
            parts = [x for x in re.split(r"[\\/]+", os.path.splitdrive(cible)[1]) if x]
            seen = {}
            for c in [cible] + [os.path.join(m, *parts[i:]) for m in par_serie().values() for i in range(len(parts))]:
                if ok(c):
                    seen[os.path.normcase(os.path.realpath(c))] = c
            if len(seen) == 1:
                found = next(iter(seen.values()))
        self.cibles[sid] = found
        return found

    def _phototheque(self):
        from .classer import is_trial_filter
        roots = []
        if self.db.execute("SELECT 1 FROM sqlite_master WHERE name='sessions'").fetchone():
            for rac, filtre in self.db.execute("SELECT DISTINCT racine, filtre FROM sessions WHERE annulee IS NULL"):
                if rac and not is_trial_filter(filtre) and not V.is_parked(rac):
                    r = self.remap(rac)
                    if _k(r) not in {_k(x) for x in roots}:
                        roots.append(r)
        if len(roots) != 1:
            sys.exit("La base de référence n'a pas exactement UNE photothèque réelle. Rien n'a été fait.")
        lib = roots[0]
        if not os.path.isdir(lib):
            sys.exit(f"Photothèque de la base de référence introuvable ici ({lib}) : branche son disque. "
                     "Rien n'a été fait.")
        if not self.vols:
            sys.exit("La base de référence ne connaît pas les numéros de série de ses disques (base ancienne) : sur "
                     "l'autre ordinateur, relance un scan ou « appliquer », puis réessaie. Rien n'a été fait.")
        if S.base_id_of_P(lib) != self.base_id:
            sys.exit("La photothèque trouvée n'appartient pas à la base de référence (marqueur). Rien n'a été fait.")
        # c'est bien LE disque de la photothèque (pas une copie : la sauvegarde contient aussi une Phototheque)
        attendu = None
        for rac, _f in self.db.execute("SELECT DISTINCT racine, filtre FROM sessions WHERE annulee IS NULL"):
            if rac and _k(self.remap(rac)) == _k(lib):
                attendu = attendu or self.serie_notee(rac)
        _m, v = V.volume_of(lib, V.mounts(V.letters()))
        prot = S.protected_ancestor(lib)
        if not attendu or not v or v["serial"] != attendu or (prot and prot[1] in ("sauvegarde", "quarantaine")):
            sys.exit("Le disque de la photothèque de référence n'est pas reconnu ici (numéro de série), ou c'est une "
                     "copie (sauvegarde) : branche le vrai disque. Rien n'a été fait.")
        return lib


def _photheque_pour(db, args, lot=None):
    """Photothèque qui fait foi : celle de la base de référence (si le lot ou la commande en a une), sinon la
    nôtre. Positionne REF."""
    global REF
    ref_path = getattr(args, "reference", None) or (lot["reference"] if lot is not None and "reference" in lot.keys()
                                                    else None)
    if not ref_path:
        REF = None
        return B.phototheque(db)
    if lot is not None and not lot["reference_base"]:
        sys.exit("Ce lot a été préparé sans base de référence : lance la commande sans --reference. "
                 "Rien n'a été fait.")
    if lot is not None and not getattr(args, "reference", None) and not os.path.isfile(ref_path):
        sys.exit(f"Base de référence du lot introuvable ({ref_path}) : branche son disque, ou indique son nouvel "
                 "emplacement avec --reference \"<chemin>\". Rien n'a été fait.")
    prot = S.protected_ancestor(os.path.abspath(ref_path))
    if prot and prot[1] in ("sauvegarde", "quarantaine"):
        sys.exit("Cette base est une COPIE (dans une sauvegarde) : désigne la base en service. Rien n'a été fait.")
    ref = Ref(ref_path)
    if lot is not None and lot["reference_base"] != ref.base_id:
        sys.exit("Cette base de référence n'est pas celle avec laquelle le lot a été préparé. Rien n'a été fait.")
    local = (db.execute("SELECT valeur FROM meta WHERE cle='base_id'").fetchone() or [""])[0]
    if ref.base_id == local:
        sys.exit("La base de référence est cette base-ci : lance la commande sans --reference. Rien n'a été fait.")
    REF = ref
    if lot is not None and getattr(args, "reference", None) and _k(ref.path) != _k(lot["reference"]):
        db.execute("UPDATE menage_lots SET reference=? WHERE id=?", (ref.path, lot["id"]))
        db.commit()
    return REF.lib


# ----------------------------------------------------------------------------- contexte

class Ctx:
    """Tout ce qu'il faut pour juger un fichier, relu à chaque commande."""

    def __init__(self, db, lib):
        self.db, self.lib = db, lib
        self.ms = V.mounts(V.letters())
        self.base_id = (db.execute("SELECT valeur FROM meta WHERE cle='base_id'").fetchone() or [""])[0]
        self.ref = REF
        self.ref_base_id = REF.base_id if REF else self.base_id
        self.plan = {}
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='plan'").fetchone():
            self.plan = {os.path.normcase(r[0]): (r[1], r[2]) for r in db.execute("SELECT src, action, sha256 FROM plan")}
        self.garants = self._garants()
        self.actifs = {os.path.normcase(s) for (s,) in db.execute(
            f"SELECT src FROM menage_fichiers WHERE etat IN ({','.join('?' * len(ACTIFS))})", ACTIFS)}
        self.cache_soft, self.cache_cloud, self.cache_prot = {}, {}, {}
        self.backup_ok = {}

    def _garants(self):
        """{sha: [chemins dans la photothèque]} : fichiers placés par une session réelle, ou trouvés au scan."""
        from .classer import is_trial_filter
        g = defaultdict(list)
        db = self.ref.db if self.ref else self.db
        remap = self.ref.remap if self.ref else (lambda p: p)
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='journal'").fetchone():
            for dest, sha, filtre in db.execute(
                    """SELECT j.dest, j.sha256, s.filtre FROM journal j JOIN sessions s ON s.id=j.session
                       WHERE s.annulee IS NULL AND j.status IN ('copie','deja_present') AND j.sha256 IS NOT NULL"""):
                dest = remap(dest)
                if not is_trial_filter(filtre) and dest and inside(dest, self.lib):
                    g[sha].append(dest)
        for path, sha in db.execute("SELECT path, sha256 FROM files WHERE sha256 IS NOT NULL"):
            path = remap(path)
            if inside(path, self.lib) and path not in g[sha]:
                g[sha].append(path)
        return g

    def sauvegarde_valide(self, sid, cible):
        if sid not in self.backup_ok:
            m = B.lire_marqueur(cible)
            ok = bool(m and m.get("sauvegarde") == sid) and B.evaluer(self.lib, cible)[0]
            self.backup_ok[sid] = ok
        return self.backup_ok[sid]

    def _couverture(self, sha):
        if self.ref:
            out = []
            for sid, rel, cible, lib in B.couverture(self.ref.db, sha):
                c = self.ref.cible(sid, cible)
                if c:
                    out.append((sid, rel, c, lib))
            return out
        return B.couverture(self.db, sha)

    def couverture(self, sha):
        """(cible, rel) d'une copie PROUVÉE de ce contenu dans une sauvegarde valide en ce moment, sinon None."""
        for sid, rel, cible, _lib in self._couverture(sha):
            if self.sauvegarde_valide(sid, cible):
                return cible, rel
        return None

    def garant_relu(self, sha, autres=()):
        """Fichier de la photothèque, VRAI fichier (aucun lien ni jonction jusqu'à la photothèque), distinct
        des fichiers « autres », relu à l'instant avec la bonne empreinte ; sinon None."""
        for g in self.garants.get(sha, []):
            if S.attributs_refuses(g, self.lib) or not _sha_ok(g, sha) or _meme_fichier(g, *autres):
                continue
            return g
        return None

    def sauvegarde_relue(self, sha, autres=(), loin_de=()):
        """Copie dans une sauvegarde prouvée et valide, VRAI fichier, distincte des fichiers « autres », sur un autre
        disque physique que les fichiers « loin_de » (la copie de la photothèque : après suppression de
        l'original, il reste deux copies sur deux disques), relue à l'instant ; sinon None."""
        disques = {S.disque_physique(os.path.realpath(a)) for a in loin_de}
        if None in disques:
            return None                                  # disque de la photothèque inconnu : on ne conclut rien
        for sid, rel, cible, _lib in self._couverture(sha):
            if not self.sauvegarde_valide(sid, cible):
                continue
            m = B.lire_marqueur(cible) or {}
            if self.ref_base_id and m.get("base") not in (None, self.ref_base_id):
                continue
            bk = os.path.join(cible, rel)
            dk = S.disque_physique(os.path.realpath(bk))
            if dk is None or dk in disques or S.attributs_refuses(bk, cible) or _meme_fichier(bk, *autres):
                continue
            if _sha_ok(bk, sha):
                return bk
        return None

    def logiciel(self, d, stop):
        """Dossier géré par un logiciel de photos (Picasa, Lightroom, digiKam, AVCHD…) ?"""
        cur = d
        while True:
            if cur not in self.cache_soft:
                hit = None
                name = os.path.basename(cur.rstrip("\\/")).casefold()
                if name in LOGICIELS_DOSSIERS or name.endswith((".photoslibrary", ".lrdata", ".cocatalog")):
                    hit = name
                else:
                    try:
                        for f in os.listdir(cur):
                            fl = f.casefold()
                            if fl in LOGICIELS_FICHIERS or fl.endswith((".lrcat", ".cocatalogdb")) \
                                    or fl in LOGICIELS_DOSSIERS:
                                hit = fl
                                break
                    except OSError:
                        hit = "dossier illisible"
                self.cache_soft[cur] = hit
            if self.cache_soft[cur]:
                return self.cache_soft[cur]
            if stop and _k(cur) == _k(stop):
                return None
            parent = os.path.dirname(cur)
            if parent == cur:
                return None
            cur = parent

    def nuage(self, d):
        if d not in self.cache_cloud:
            self.cache_cloud[d] = S.raison_nuage(d)
        return self.cache_cloud[d]


def phototheque_de_la_base(db):
    return B.phototheque(db)


# ----------------------------------------------------------------------------- compagnons et paires

def _is_media_name(name):
    from .inventaire import MEDIA_EXT
    return os.path.splitext(name)[1].lower() in MEDIA_EXT


def lies(path, listing):
    """(compagnons, inconnus) : fichiers du même dossier rattachés à ce média.
    Compagnons (réglages, métadonnées, vignettes : archivés dans la photothèque puis écartés AVEC le média) :
    même nom de base suivi d'un point et d'une extension connue (IMG_1.xmp, IMG_1.jpg.json,
    IMG_1.jpg.supplemental-metad.json…), le « ._nom » des Mac, le IMG_O1234.AAE d'Apple.
    Inconnus : même nom de base, autre extension (IMG_1.wav, IMG_1.psd…) -> le média est GARDÉ."""
    name = os.path.basename(path)
    stem = os.path.splitext(name)[0].casefold()
    nl = name.casefold()
    comp, unknown = [], []
    apple = None
    m = re.match(r"^(img_)(e?)(\d{4,})$", stem)
    if m:
        apple = f"img_o{m.group(3)}"
    for f in listing:
        fl = f.casefold()
        if fl == "._" + nl:                               # double AppleDouble d'un Mac
            comp.append(f)
            continue
        if fl == nl or _is_media_name(f):
            continue
        if fl.startswith(stem + ".") or fl.startswith(nl + "(") or (apple and fl.startswith(apple + ".")):
            (comp if os.path.splitext(fl)[1] in COMPANION_EXT else unknown).append(f)
    return comp, unknown


def compagnons_de(path, listing):
    return lies(path, listing)[0]


# ----------------------------------------------------------------------------- évaluation

def evaluer_media(ctx, row, sources, listing_cache):
    """Raison du refus, ou None si ce média peut être écarté (hors compagnons/paires, jugés par lot)."""
    src = row["path"]
    if not any(inside(src, s) for s in sources):
        return "hors des sources choisies"
    if row["kind"] not in ("photo", "video", "image", "raw"):
        return "pas une photo ni une vidéo"
    sha = row["sha256"]
    if not sha:
        return "empreinte inconnue"
    if os.path.normcase(src) in ctx.actifs:
        return "déjà dans un lot en cours"
    if inside(src, ctx.lib) or inside(ctx.lib, src):
        return "dans la photothèque"
    if inside(src, P.BASE) and not (inside(src, P.COPIES_TEL) or inside(src, os.path.join(P.BASE, "autres_sources"))):
        return "dossier de l'outil"
    if src not in ctx.cache_prot:
        ctx.cache_prot[src] = S.protected_ancestor(src)
    if ctx.cache_prot[src]:
        return "dans un dossier protégé (photothèque, sauvegarde, quarantaine)"
    m, v = V.volume_of(src, ctx.ms)
    if not v:
        return "disque non identifié (réseau, virtuel, débranché…)"
    if not ctx.ref:                       # avec une base de référence : seul le contenu exact fait foi
        plan = ctx.plan.get(os.path.normcase(src))
        if not plan or plan[0] not in ("copier", "doublon"):
            return "pas dans le plan (exclu, ou plan à refaire)"
        if plan[1] != sha:
            return "pas dans le plan (exclu, ou plan à refaire)"
    try:
        st = os.stat(src)
    except OSError:
        return "introuvable (déplacé depuis le scan ?)"
    if st.st_size != row["size"] or abs(st.st_mtime - row["mtime"]) > 2:
        return "modifié depuis le scan"
    att = S.attributs_refuses(src, m)
    if att:
        return att
    d = os.path.dirname(src)
    soft = ctx.logiciel(d, m)
    if soft:
        return "dossier géré par un logiciel de photos"
    if ctx.nuage(d):
        return "dossier synchronisé (OneDrive…)"
    if not any(os.path.isfile(g) for g in ctx.garants.get(sha, [])):
        return "contenu exact absent de la photothèque"
    if not ctx.couverture(sha):
        return "contenu absent d'une sauvegarde prouvée"
    return None


def analyser(ctx, sources):
    """Médias des sources : (candidats [(row, compagnons)], Counter des raisons de refus)."""
    from .inventaire import present_rows
    present, _ = present_rows(ctx.db)
    rows = [r for r in present if any(inside(r["path"], s) for s in sources)]
    reasons = Counter()
    ok = {}
    listing_cache = {}
    by_dir = defaultdict(list)
    for r in rows:
        if r["kind"] not in ("photo", "video", "image", "raw"):
            continue                             # compagnons, documents… : jugés avec leur média
        why = evaluer_media(ctx, r, sources, listing_cache)
        if why:
            reasons[why] += 1
        else:
            ok[r["path"]] = r
        by_dir[os.path.dirname(r["path"])].append(r)
    # compagnons et paires, dossier par dossier
    cands = []
    for d, media in by_dir.items():
        try:
            listing = os.listdir(d)
        except OSError:
            for r in media:
                if r["path"] in ok:
                    reasons["dossier illisible"] += 1
                    ok.pop(r["path"])
            continue
        owners = defaultdict(list)                 # compagnon -> médias auxquels il se rattache
        comp = {}
        unknown = {}
        for r in media:
            comp[r["path"]], unknown[r["path"]] = lies(r["path"], listing)
            for c in comp[r["path"]]:
                owners[c].append(r["path"])
        # médias du dossier (y compris non inventoriés) qui partagent le même nom de base : paire
        stems = defaultdict(list)
        for f in listing:
            if _is_media_name(f):
                stems[os.path.splitext(f)[0].casefold()].append(os.path.join(d, f))
        for r in media:
            p = r["path"]
            if p not in ok:
                continue
            if unknown[p]:
                reasons["fichier lié inconnu (même nom, autre type)"] += 1
                ok.pop(p)
                continue
            if any(os.path.normcase(os.path.join(d, c)) in ctx.actifs for c in comp[p]):
                reasons["compagnon déjà dans un lot en cours"] += 1
                ok.pop(p)
                continue
            shared = [c for c in comp[p] if len(owners[c]) > 1 and any(o not in ok for o in owners[c])]
            if shared:
                reasons["compagnon partagé avec un fichier gardé"] += 1
                ok.pop(p)
                continue
            for c in comp[p]:
                if S.attributs_refuses(os.path.join(d, c), None):
                    reasons["compagnon illisible ou protégé"] += 1
                    ok.pop(p)
                    break
        for r in media:
            p = r["path"]
            if p not in ok:
                continue
            mates = stems[os.path.splitext(os.path.basename(p))[0].casefold()]
            if any(os.path.normcase(x) != os.path.normcase(p) and x not in ok for x in mates):
                reasons["paire (Live Photo…) incomplète"] += 1
                ok.pop(p)
        for r in media:
            if r["path"] in ok:
                cands.append((r, [os.path.join(d, c) for c in comp[r["path"]]]))
    cands.sort(key=lambda x: x[0]["path"])
    return cands, reasons


# ----------------------------------------------------------------------------- préconditions

def preconditions(db, lib):
    """Liste des raisons qui empêchent de préparer ou d'écarter (vide = OK)."""
    from .classer import plan_perime
    out = []
    try:
        S.confies(db, lib)
    except S.RegistreIllisible as e:
        out.append(f"registre des contenus confiés illisible ou disparu : {e}")
    if REF:
        out += _preconditions_ref(lib)
        return out + _lots_interrompus(db)
    info = {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='plan_info'").fetchone():
        info = dict(db.execute("SELECT cle, valeur FROM plan_info").fetchall())
    if not info:
        out.append(f"aucun plan : « {P.CMD} plan{OPT} »")
    elif plan_perime(db, info):
        out.append(f"plan périmé (un scan a eu lieu depuis) : « {P.CMD} plan{OPT} », puis « {P.CMD} controle --complet{OPT} »")
    elif _k(info.get("racine", "")) != _k(lib):
        out.append("le plan vise une autre photothèque que celle de la base")
    row = None
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='controles'").fetchone():
        cols = {r[1] for r in db.execute("PRAGMA table_info(controles)")}
        if "epoque_p" in cols:
            row = db.execute("""SELECT complet, epoque_p, racine FROM controles WHERE mode='complet'
                                ORDER BY rowid DESC LIMIT 1""").fetchone()
    if not row or not row[0] or _k(row[2] or "") != _k(lib):
        out.append(f"pas de contrôle complet réussi de la photothèque : « {P.CMD} controle --complet{OPT} » (verdict COMPLET)")
    elif int(row[1] or -1) != S.epoque(db, "phototheque"):
        out.append(f"la photothèque a changé depuis le dernier contrôle complet : « {P.CMD} controle --complet{OPT} »")
    return out + _lots_interrompus(db)


def _lots_interrompus(db):
    out = []
    busy = db.execute("SELECT id, etat FROM menage_lots WHERE etat IN ('ECARTEMENT','REMISE')").fetchall()
    for lid, et in busy:
        out.append(f"le lot {lid} a été interrompu ({et}) : « {P.CMD} menage ecarter --lot {lid}{OPT} » pour finir, "
                   f"ou « menage remettre --lot {lid}{OPT} »")
    return out


def _preconditions_ref(lib):
    """Base de référence : son DERNIER contrôle complet doit être COMPLET et postérieur à toute modification
    de sa photothèque (fait sur l'autre ordinateur)."""
    rdb = REF.db
    row = None
    if rdb.execute("SELECT 1 FROM sqlite_master WHERE name='controles'").fetchone():
        if "epoque_p" in {r[1] for r in rdb.execute("PRAGMA table_info(controles)")}:
            row = rdb.execute("""SELECT complet, epoque_p, racine FROM controles WHERE mode='complet'
                                 ORDER BY rowid DESC LIMIT 1""").fetchone()
    if not row or not row[0]:                  # la photothèque visée est prouvée par l'estampille, ci-dessous
        return [f"la base de référence ({REF.machine}) n'a pas de contrôle complet réussi : sur cet ordinateur-là, "
                "« controle --complet » (verdict COMPLET)"]
    if int(row[1] or -1) != S.epoque(rdb, "phototheque"):
        return [f"la photothèque a changé depuis le dernier contrôle complet de la base de référence ({REF.machine}) : "
                "refais-le là-bas"]
    from .controle import lire_estampille
    last = rdb.execute("SELECT rowid FROM controles WHERE mode='complet' ORDER BY rowid DESC LIMIT 1").fetchone()[0]
    st = lire_estampille(lib)
    if st.get("base") != REF.base_id or st.get("controle") != str(last) or st.get("complet") != "1" \
            or st.get("epoque_p") != str(S.epoque(rdb, "phototheque")):
        return ["la base de référence n'est pas à jour avec sa photothèque (ancienne copie de la base ? contrôle "
                "complet plus récent raté ?) : désigne la base EN SERVICE, refais « controle --complet » là-bas"]
    return []


# ----------------------------------------------------------------------------- rapprochement

def par_serie(ms=None):
    """{numéro de série: lettre actuelle} des disques identifiés et branchés."""
    ms = V.mounts(V.letters()) if ms is None else ms
    return {v["serial"]: m for m, v in ms.items()}


def ici(f, series):
    """(src, qpath) au point de montage ACTUEL du disque de ce fichier (la lettre a pu changer), ou None si le
    disque n'est pas branché."""
    m = series.get(f["serie"])
    if not m:
        return None
    def remap(p):
        return os.path.join(m, os.path.relpath(p, f["monture"])) if p else p
    return remap(f["src"]), remap(f["qpath"])


def rapprocher(db, apply=True, out=print):
    """Compare la base et les disques pour chaque fichier en transition. Ne supprime JAMAIS rien ; tout cas
    imprévu devient une anomalie (affichée, réversible par remettre). Renvoie le nombre d'anomalies."""
    series = par_serie()
    n_anom = 0
    rows = db.execute("""SELECT * FROM menage_fichiers
                         WHERE etat IN ('intention_ecart','intention_retour','ecarte','anomalie',
                                        'intention_purge')""").fetchall()
    attente = 0
    for f in rows:
        loc = ici(f, series)
        if not loc:
            attente += 1
            continue
        src, q = loc
        etat, sha = f["etat"], f["sha"]
        o, qq = _lex(src), bool(q) and _lex(q)
        new = None
        if etat == "intention_ecart":
            if o and not qq:
                new = "candidat"                             # le geste n'a pas eu lieu
            elif qq and not o:
                new = "ecarte" if _sha_ok(q, sha) else "anomalie"
            else:
                new = "anomalie"
        elif etat == "intention_retour":
            if o and not qq:
                new = "remis" if _sha_ok(src, sha) else "anomalie"
            elif qq and not o:
                new = "ecarte"
            else:
                new = "anomalie"
        elif etat == "intention_purge":
            if qq:
                new = "ecarte"                               # la suppression n'a pas eu lieu
            else:                       # faite… si le journal de CE disque dit qu'on allait la supprimer
                new = "purge" if _dernier_etat(f, series) in ("intention_purge", "purge") else "anomalie"
        elif etat == "ecarte":
            if not qq:
                new = "anomalie"
        elif etat == "anomalie":
            n_anom += 1
        if new and new != etat:
            if new == "anomalie":
                n_anom += 1
            if apply:
                db.execute("UPDATE menage_fichiers SET etat=?, raison=?, maj=? WHERE id=?",
                           (new, f"rapprochement ({etat}, origine {'présente' if o else 'absente'}, "
                                 f"quarantaine {'présente' if qq else 'absente'})", _now(), f["id"]))
    if apply:
        db.commit()
    if attente:
        out(f"({attente} fichier(s) en attente de leur disque : rien n'est touché tant qu'il n'est pas branché)")
    return n_anom


def _lien_au_dessus(path, stop):
    """Un dossier EXISTANT au-dessus de path (jusqu'à stop) est-il un lien ou une jonction ?"""
    import stat as st_
    d = os.path.dirname(os.path.abspath(path))
    while True:
        if os.path.lexists(S.long_path(d)):
            try:
                ds = os.lstat(S.long_path(d))
            except OSError:
                return True
            if st_.S_ISLNK(ds.st_mode) or getattr(ds, "st_file_attributes", 0) & 0x400:
                return True
        if stop and _k(d) == _k(stop):
            return False
        parent = os.path.dirname(d)
        if parent == d:
            return False
        d = parent


def _dernier_etat(f, series):
    """Dernier état noté pour ce fichier dans le journal index.csv du lot, sur le disque branché."""
    try:
        m = series[f["serie"]]
        q = os.path.join(m, os.path.relpath(f["qpath"], f["monture"]))
        lotdir = os.path.join(m, S.QUARANTAINE, _base_of(q, f), f"L{f['lot']}")
        qrel = os.path.normcase(os.path.relpath(q, m))
        last = None
        with open(os.path.join(lotdir, "index.csv"), encoding="utf-8", errors="replace") as fh:
            for line in fh:
                parts = line.rstrip("\r\n").split("\t")
                if len(parts) >= 2 and os.path.normcase(parts[1]) == qrel:
                    last = parts[0]
        return last
    except (KeyError, ValueError, OSError, TypeError):
        return None


def supprimer_verrouille(q, sha):
    """Supprime q. Sous Windows : ouvert SANS partage en écriture ni suppression (personne ne peut le modifier ni
    le remplacer), RELU par ce même accès, puis supprimé par ce même accès. Ailleurs : relu puis supprimé."""
    lp = S.long_path(q)
    if os.name != "nt":
        if not _sha_ok(q, sha):
            raise OSError("contenu différent à la dernière relecture")
        os.unlink(lp)
        return
    import ctypes
    import hashlib
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                             ctypes.c_void_p]
    k32.SetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k32.SetFileAttributesW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    attrs, fait = 0, False
    try:
        attrs = os.stat(lp).st_file_attributes
        if attrs & 0x1:                                  # lecture seule : sinon la suppression est refusée
            k32.SetFileAttributesW(lp, attrs & ~0x1 or 0x80)
    except OSError:
        pass
    try:
        DELETE, GENERIC_READ, FILE_SHARE_READ, OPEN_EXISTING = 0x00010000, 0x80000000, 0x1, 3
        FLAGS = 0x00200000 | 0x08000000                 # FILE_FLAG_OPEN_REPARSE_POINT | SEQUENTIAL_SCAN
        h = k32.CreateFileW(lp, DELETE | GENERIC_READ, FILE_SHARE_READ, None, OPEN_EXISTING, FLAGS, None)
        if h is None or h == wintypes.HANDLE(-1).value:
            raise OSError(ctypes.get_last_error(), "fichier ouvert ailleurs ou inaccessible")
        try:
            hsh = hashlib.sha256()
            buf = ctypes.create_string_buffer(1 << 20)
            got = wintypes.DWORD()
            while True:
                if not k32.ReadFile(h, buf, len(buf), ctypes.byref(got), None):
                    raise OSError(ctypes.get_last_error(), "lecture impossible")
                if not got.value:
                    break
                hsh.update(buf.raw[:got.value])
            if hsh.hexdigest() != sha:
                raise OSError("contenu différent à la dernière relecture")
            flag = ctypes.c_ubyte(1)                     # FILE_DISPOSITION_INFO { BOOLEAN DeleteFile }
            if not k32.SetFileInformationByHandle(h, 4, ctypes.byref(flag), 1):
                raise OSError(ctypes.get_last_error(), "suppression refusée")
            fait = True
        finally:
            k32.CloseHandle(h)
    finally:
        if attrs & 0x1 and not fait:                     # refusée : la copie à l'écart retrouve sa lecture seule
            k32.SetFileAttributesW(lp, attrs)


def _lex(p):
    return os.path.lexists(S.long_path(p))


def _meme_fichier(p, *autres):
    """p est-il (par un lien, une jonction, un lien dur) le même fichier que l'un des autres ?"""
    for a in autres:
        try:
            if a and os.path.samefile(S.long_path(p), S.long_path(a)):
                return True
        except OSError:
            pass
    return False


def _sha_ok(path, sha):
    try:
        return sha is not None and B.sha_file(path) == sha
    except OSError:
        return False


# ----------------------------------------------------------------------------- commandes

def _schema(db):
    old = db.execute("SELECT sql FROM sqlite_master WHERE name='menage_un_seul_lot'").fetchone()
    if old and "intention_purge" not in (old[0] or ""):
        db.execute("DROP INDEX menage_un_seul_lot")      # version précédente : liste d'états plus courte
    db.executescript(SCHEMA)
    if "adopte" not in {r[1] for r in db.execute("PRAGMA table_info(menage_lots)")}:
        db.execute("ALTER TABLE menage_lots ADD COLUMN adopte INTEGER")
    cols = {r[1] for r in db.execute("PRAGMA table_info(menage_lots)")}
    if "purge_le" not in cols:
        db.execute("ALTER TABLE menage_lots ADD COLUMN purge_le TEXT")
    if "reference" not in cols:                          # base d'un autre PC qui fait foi (lecture seule)
        db.execute("ALTER TABLE menage_lots ADD COLUMN reference TEXT")
        db.execute("ALTER TABLE menage_lots ADD COLUMN reference_base TEXT")
    S.schema(db)
    db.commit()


def cmd_preparer(args, db, out=print):
    lib = _photheque_pour(db, args)
    sources = [S.chemin_saisi(s) for s in args.source]
    for s in sources:
        if not os.path.isdir(s):
            sys.exit(f"Dossier introuvable : {s}. Rien n'a été fait.")
        if inside(s, lib) or inside(lib, s):
            sys.exit("Une source ne peut être ni dans la photothèque, ni la contenir. Rien n'a été fait.")
    rapprocher(db, out=out)
    pre = preconditions(db, lib)
    ctx = Ctx(db, lib)
    cands, reasons = analyser(ctx, sources)
    first = not db.execute("SELECT 1 FROM menage_fichiers WHERE qpath IS NOT NULL").fetchone()
    cap = min(args.max or MAX_DEFAUT, PREMIER_LOT) if first else (args.max or MAX_DEFAUT)
    lot_c = []
    groups = defaultdict(list)                     # une paire n'est jamais coupée par la limite
    for r, comps in cands:
        groups[(os.path.normcase(os.path.dirname(r["path"])),
                os.path.splitext(os.path.basename(r["path"]))[0].casefold())].append((r, comps))
    for g in groups.values():
        if len(lot_c) + len(g) > cap:
            if lot_c:
                break
            continue
        lot_c.extend(g)
    lot_c.sort(key=lambda x: x[0]["path"])
    total = sum(r["size"] for r, _ in lot_c)
    out(f"=== Ménage : {sum(reasons.values()) + len(cands)} photos/vidéos dans les sources ===")
    out(f"  peuvent être écartées         {len(cands)}")
    for why, n in reasons.most_common():
        out(f"  gardées : {why:<40s} {n}")
    if pre:
        out("\nAPERÇU seulement (aucun lot créé) :")
        for p in pre:
            out(f"  - {p}")
        return None
    if not lot_c:
        out("\nRien à écarter. Rien n'a été fait.")
        return None
    db.execute("UPDATE menage_lots SET etat='INVALIDE' WHERE etat='PREPARE'")
    lid = db.execute("""INSERT INTO menage_lots (cree, etat, sources, phototheque, base_id, n, taille, reference,
                        reference_base) VALUES (?,?,?,?,?,?,?,?,?)""",
                     (_now(), "PREPARE", json.dumps(sources, ensure_ascii=False), lib, ctx.base_id, len(lot_c), total,
                      REF.path if REF else None, REF.base_id if REF else None)).lastrowid
    n_comp = 0
    seen_comp = set()
    for r, comps in lot_c:
        m, v = V.volume_of(r["path"], ctx.ms)
        g = next((x for x in ctx.garants[r["sha256"]] if os.path.isfile(x)), None)
        if not g:
            continue
        mid = db.execute("""INSERT INTO menage_fichiers (lot, role, src, serie, monture, sha, taille, mtime, garant, etat, maj)
                            VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                         (lid, "media", r["path"], v["serial"], m, r["sha256"], r["size"], r["mtime"], g,
                          "candidat", _now())).lastrowid
        for c in comps:
            if os.path.normcase(c) in seen_comp:           # compagnon commun à une paire : une seule ligne
                continue
            seen_comp.add(os.path.normcase(c))
            st = os.stat(c)
            db.execute("""INSERT INTO menage_fichiers (lot, role, parent, src, serie, monture, taille, mtime, etat, maj)
                          VALUES (?,?,?,?,?,?,?,?,?,?)""",
                       (lid, "compagnon", mid, c, v["serial"], m, st.st_size, st.st_mtime, "candidat", _now()))
            n_comp += 1
    db.commit()
    out(f"\nLot {lid} préparé : {len(lot_c)} photos/vidéos ({total / 2**30:.2f} Go)"
        + (f" + {n_comp} fichier(s) compagnon(s) (réglages, métadonnées : archivés dans la photothèque)" if n_comp else "")
        + (f". Premier lot : limité à {PREMIER_LOT}." if first and len(cands) > cap else "."))
    if args.exemples:
        for r, _ in lot_c[:10]:
            out(f"      {r['path']}")
    out("Rien n'a bougé. Pour les mettre à l'écart (réversible, sur le même disque) : "
        f"{P.CMD} menage ecarter --lot {lid}{OPT}")
    return lid


def _quarantaine(monture, base_id, lot, src):
    rel = os.path.relpath(src, monture)
    return os.path.join(monture, S.QUARANTAINE, base_id or "base", f"L{lot}", rel)


def _lisez_moi(monture):
    d = os.path.join(monture, S.QUARANTAINE)
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, "LISEZ-MOI.txt")
    if not os.path.exists(p):
        with open(p, "x", encoding="utf-8") as f:
            f.write("Photos MISES À L'ÉCART par TriPhotos (ménage). NE PAS SUPPRIMER À LA MAIN.\n"
                    "Chaque lot (L1, L2…) contient les fichiers à leur chemin d'origine (sous L<N>\\), et un index.csv :\n"
                    "un journal (état, chemin ici, chemin d'origine, empreinte, taille) où la DERNIÈRE ligne d'un\n"
                    "fichier donne son état (ecarte = il est ici ; annule ou remis = il est à sa place). Pour tout remettre :\n"
                    "    python trier.py menage remettre --lot N\n"
                    "Sans l'outil, on peut aussi les remettre à la main d'après index.csv.\n")


def _journal(f, base_id, lid, q, quoi):
    """index.csv du lot : journal (dernière ligne d'un fichier = son état) ; quoi ∈ intention, ecarte, annule,
    remis, purge. Colonnes : état, chemin ici (relatif au disque), chemin d'origine, empreinte, taille, racine
    du disque lors de l'écartement (pour « adopter » ce lot depuis une autre base si celle-ci est perdue)."""
    _ajout(os.path.join(_lot_dir(f["monture"], base_id, lid), "index.csv"),
           "\t".join([quoi, os.path.relpath(q, f["monture"]), f["src"], f["sha"] or "", str(f["taille"]),
                      f["monture"]]))


def _ajout(path, line):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    S._append(path, [line])


LONG = 250                                         # au-delà, Windows refuse souvent les chemins


def _trop_long(*paths):
    return os.name == "nt" and any(p and len(os.path.abspath(p)) >= LONG for p in paths)


def cmd_ecarter(args, db, out=print, inp=None):
    inp = inp or input
    lid = args.lot
    lot = db.execute("SELECT * FROM menage_lots WHERE id=?", (lid,)).fetchone()
    if not lot:
        sys.exit(f"Lot {lid} inconnu. Rien n'a été fait.")
    if lot["etat"] not in ("PREPARE", "ECARTEMENT"):
        sys.exit(f"Le lot {lid} est « {lot['etat']} » : il ne peut pas être écarté. Rien n'a été fait.")
    lib = _photheque_pour(db, args, lot)
    if not REF and _k(lot["phototheque"]) != _k(lib):
        sys.exit("Ce lot a été préparé pour une autre photothèque. Rien n'a été fait.")
    rapprocher(db, out=out)
    pre = [p for p in preconditions(db, lib) if f"le lot {lid} " not in p]
    if pre:
        sys.exit("Écartement refusé :\n  - " + "\n  - ".join(pre) + "\nRien n'a été fait.")
    sources = json.loads(lot["sources"])
    media = db.execute("SELECT * FROM menage_fichiers WHERE lot=? AND role='media' AND etat='candidat' ORDER BY src",
                       (lid,)).fetchall()
    orphans = db.execute("""SELECT c.* FROM menage_fichiers c JOIN menage_fichiers m ON m.id=c.parent
                            WHERE c.lot=? AND c.role='compagnon' AND c.etat='candidat' AND m.etat='ecarte'""",
                         (lid,)).fetchall()
    if not media and not orphans:
        if lot["etat"] == "ECARTEMENT":                   # interrompu juste à la fin : on termine
            db.execute("UPDATE menage_lots SET etat='ECARTE', ecarte_le=? WHERE id=?", (_now(), lid))
            db.commit()
            out(f"Lot {lid} terminé (il avait été interrompu après le dernier fichier).")
            return
        sys.exit(f"Le lot {lid} n'a plus rien à écarter. Rien n'a été fait.")
    out(f"Lot {lid} : {len(media)} photos/vidéos à mettre à l'écart dans « {S.QUARANTAINE} » à la racine de leur "
        "disque. Rien n'est supprimé, et cela ne libère pas encore de place.")
    if lot["etat"] == "PREPARE":
        series = par_serie()
        bouges = sorted({(m["monture"], series[m["serie"]]) for m in media
                         if series.get(m["serie"]) and _k(series[m["serie"]]) != _k(m["monture"])})
        if bouges:
            sys.exit("Disque passé sous une autre lettre depuis la préparation ("
                     + ", ".join(f"{a} → {b}" for a, b in bouges) + f"). Rien n'a été fait. Relance "
                     f"« {P.CMD} menage preparer{OPT} » avec la nouvelle lettre : le nouveau lot remplacera le lot {lid}.")
        if inp(f"Tape ECARTER {lid} pour confirmer : ").strip() != f"ECARTER {lid}":
            sys.exit("Abandon : rien n'a été fait.")
    db.execute("UPDATE menage_lots SET etat='ECARTEMENT' WHERE id=?", (lid,))
    S.bump(db, "menage")
    db.commit()

    ctx = Ctx(db, lib)
    lot_srcs = {os.path.normcase(r["src"]) for r in db.execute("SELECT src FROM menage_fichiers WHERE lot=?", (lid,))}
    ctx.actifs -= lot_srcs
    from .inventaire import present_rows
    present = {os.path.normcase(r["path"]): r for r in present_rows(db)[0]}
    c = Counter()
    errs = []
    try:
        for f in orphans:                                  # compagnons restés derrière après une coupure
            why = _orphelin_ok(ctx, f)
            res = _deplacer_un(db, ctx, lid, f, None) if not why else why
            if res != "ok":
                db.execute("UPDATE menage_fichiers SET etat='refuse', raison=?, maj=? WHERE id=? AND etat='candidat'",
                           (res, _now(), f["id"]))
                db.commit()
                c[f"⚠ compagnon resté en place ({res}) ; sa copie est dans la photothèque"] += 1
        for group in _groupes(media):
            for m, why in _ecarter_groupe(db, ctx, lot, group, present, sources, out):
                if why:
                    c[why] += 1
                    errs.append(m["src"])
                else:
                    c["écartés"] += 1
    except KeyboardInterrupt:
        db.commit()
        sys.exit(f"Interrompu : chaque fichier est soit à sa place, soit à l'écart (rien entre les deux). "
                 f"Relance « {P.CMD} menage ecarter --lot {lid}{OPT} » pour finir, ou « menage remettre --lot {lid}{OPT} ».")
    except Exception as e:                                  # noqa: BLE001 — jamais de chemin de photo à l'écran
        db.commit()
        sys.exit(f"Arrêt sur une erreur inattendue ({type(e).__name__}). Rien n'est perdu : chaque fichier est à sa "
                 f"place ou à l'écart. Relance « {P.CMD} menage ecarter --lot {lid}{OPT} », ou « menage remettre --lot {lid}{OPT} ».")
    db.execute("UPDATE menage_lots SET etat='ECARTE', ecarte_le=? WHERE id=?", (_now(), lid))
    db.commit()
    out(f"=== Lot {lid} ===")
    out(f"  mis à l'écart                 {c.pop('écartés', 0)}")
    for why, n in c.most_common():
        out(f"  laissés en place : {why:<40s} {n}" if not why.startswith("⚠") else f"  {why:<58s} {n}")
    if errs and args.exemples:
        for e in errs[:10]:
            out(f"      {e}")
    out("Regarde ta photothèque ces prochains jours. Tout peut revenir à sa place : "
        f"« {P.CMD} menage remettre --lot {lid}{OPT} ».")


def _orphelin_ok(ctx, f):
    """Compagnon resté derrière (coupure entre la photo et lui) : mêmes vérifications qu'au départ."""
    why = _disque_change(ctx, f)
    if why:
        return why
    mnt, _v = V.volume_of(f["src"], ctx.ms)
    if S.protected_ancestor(f["src"]) or ctx.nuage(os.path.dirname(f["src"])) \
            or ctx.logiciel(os.path.dirname(f["src"]), mnt):
        return "dossier protégé, synchronisé ou géré par un logiciel"
    if S.attributs_refuses(f["src"], mnt):
        return "lien, fichier système ou en ligne"
    if _trop_long(_quarantaine(f["monture"], ctx.base_id, f["lot"], f["src"])):
        return "chemin trop long pour la quarantaine"
    arch = _archive_ici(ctx, f)
    if not (arch and _sha_ok(arch, f["sha"]) and _sha_ok(f["src"], f["sha"])):
        return "contenu changé depuis son archivage"
    return None


def _archive_ici(ctx, f):
    """Archive d'un compagnon dans la photothèque, au point de montage ACTUEL de la photothèque."""
    a = f["archive"]
    if not a:
        return None
    marker = os.sep + S.DOSSIER_OUTIL + os.sep + "compagnons" + os.sep
    i = os.path.normcase(a).find(os.path.normcase(marker))
    return os.path.join(ctx.lib, a[i + 1:]) if i >= 0 else a


def _refuser(db, fid, why):
    db.execute("UPDATE menage_fichiers SET etat='refuse', raison=?, maj=? WHERE id=? AND etat='candidat'",
               (why, _now(), fid))
    db.execute("UPDATE menage_fichiers SET etat='refuse', raison=?, maj=? WHERE parent=? AND etat='candidat'",
               ("média laissé en place", _now(), fid))
    db.commit()
    return why


def _lot_dir(monture, base_id, lot):
    return os.path.join(monture, S.QUARANTAINE, base_id or "base", f"L{lot}")


def _groupes(media):
    """Médias regroupés par (dossier, nom de base) : une Live Photo (IMG_1.HEIC + IMG_1.MOV) part entière ou pas."""
    g = defaultdict(list)
    for m in media:
        g[(os.path.normcase(os.path.dirname(m["src"])),
           os.path.splitext(os.path.basename(m["src"]))[0].casefold())].append(m)
    return list(g.values())


def _ecarter_groupe(db, ctx, lot, group, present, sources, out):
    """Tout le groupe, ou rien. Renvoie [(média, raison ou None)]."""
    lid = lot["id"]
    d = os.path.dirname(group[0]["src"])

    def refuse_all(why, first=None):
        return [(x, _refuser(db, x["id"], why if (first is None or x is first) else
                             "paire : l'autre moitié est gardée")) for x in group]
    why = _disque_change(ctx, group[0])                # tout le groupe est dans le même dossier, donc le même disque
    if why:
        return refuse_all(why)
    try:
        listing = os.listdir(d)
    except OSError:
        return refuse_all("dossier illisible")
    stem = os.path.splitext(os.path.basename(group[0]["src"]))[0].casefold()
    mates = {os.path.normcase(os.path.join(d, f)) for f in listing
             if _is_media_name(f) and os.path.splitext(f)[0].casefold() == stem}
    if mates != {os.path.normcase(m["src"]) for m in group}:
        return refuse_all("paire (Live Photo…) incomplète")
    ids = [m["id"] for m in group]
    comps = db.execute(f"SELECT * FROM menage_fichiers WHERE parent IN ({','.join('?' * len(ids))}) "
                       "AND etat='candidat'", ids).fetchall()
    now_comp, unknown = set(), []
    for m in group:
        cc, uu = lies(m["src"], listing)
        now_comp |= {os.path.normcase(os.path.join(d, x)) for x in cc}
        unknown += uu
    if unknown:
        return refuse_all("fichier lié inconnu (même nom, autre type)")
    if now_comp != {os.path.normcase(c["src"]) for c in comps}:
        return refuse_all("compagnons changés depuis la préparation")
    if any(os.path.normcase(c["src"]) in ctx.actifs for c in comps):
        return refuse_all("compagnon déjà dans un lot en cours")
    garants = {}
    for m in group:
        why = _verifier_un(db, ctx, lot, m, present, sources)
        if not isinstance(why, tuple):
            return refuse_all(why, m)
        garants[m["id"]] = why[0]
    for cmp_ in comps:
        why = _archiver(db, ctx, lid, cmp_)
        if why:
            return refuse_all(why)
    comps = [db.execute("SELECT * FROM menage_fichiers WHERE id=?", (c["id"],)).fetchone() for c in comps]  # + empreinte
    qs = [_quarantaine(f["monture"], ctx.base_id, lid, f["src"]) for f in list(group) + list(comps)]
    if _trop_long(*qs):
        return refuse_all("chemin trop long pour la quarantaine")
    # contenus confiés AVANT tout geste : dès cet instant, rien ne peut plus les retirer de la photothèque
    S.confier(db, ctx.lib, [(m["sha"], m["taille"]) for m in group], f"L{lid}")
    db.commit()
    _lisez_moi(group[0]["monture"])
    moved = []

    def rollback():
        return [_remettre_un(db, db.execute("SELECT * FROM menage_fichiers WHERE id=?", (fid,)).fetchone(), out)
                for fid in reversed(moved)]
    with Critique():                                       # le groupe entier, Ctrl+C différé à la fin
        for f in list(group) + list(comps):
            try:
                res = _deplacer_un(db, ctx, lid, f, garants.get(f["id"]))
            except sqlite3.IntegrityError:
                res = "fichier déjà dans un autre lot"
            except BaseException:
                rollback()                                 # erreur imprévue : le groupe revient entier, puis on s'arrête
                raise
            if res == "ok":
                moved.append(f["id"])
                continue
            # échec : tout ce qui a bougé pour ce groupe revient à sa place
            rollback()
            if res == "anomalie" or any(
                    db.execute("SELECT etat FROM menage_fichiers WHERE id=?", (x["id"],)).fetchone()[0] in ACTIFS
                    for x in group):
                out_ = []
                for x in group:
                    et = db.execute("SELECT etat FROM menage_fichiers WHERE id=?", (x["id"],)).fetchone()[0]
                    out_.append((x, "⚠ ANOMALIE : resté à l'écart, retour impossible (voir « menage etat »)"
                                 if et in ACTIFS else f"paire remise en place après un incident ({res})"))
                    if et not in ACTIFS:
                        db.execute("UPDATE menage_fichiers SET etat='refuse', raison=?, maj=? WHERE id=? AND "
                                   "etat IN ('candidat','remis')", (res, _now(), x["id"]))
                db.commit()
                return out_
            for x in group:
                db.execute("UPDATE menage_fichiers SET etat='refuse', raison=?, maj=? WHERE (id=? OR parent=?) "
                           "AND etat IN ('candidat','remis')", (res, _now(), x["id"], x["id"]))
            db.commit()
            return [(x, res) for x in group]
        for m in group:
            _ajout(os.path.join(ctx.lib, S.DOSSIER_OUTIL, "provenance.tsv"),
                   "\t".join([m["sha"], m["src"], f"L{lid}", _now()]))
    return [(m, None) for m in group]


def _disque_change(ctx, f):
    """Raison du refus si le disque de f n'est plus, sous la même lettre, celui de la préparation ; sinon None.
    Un lot n'est jamais « suivi » d'une lettre à l'autre : il se prépare de nouveau."""
    mnt, v = V.volume_of(f["src"], ctx.ms)
    if v and v["serial"] == f["serie"] and _k(mnt) == _k(f["monture"]):
        return None
    if par_serie(ctx.ms).get(f["serie"]):
        return "disque passé sous une autre lettre depuis la préparation"
    return "disque différent de celui de la préparation"


def _verifier_un(db, ctx, lot, m, present, sources):
    """Tout est revérifié juste avant de toucher au fichier. Renvoie (garant,) ou la raison du refus."""
    why = _disque_change(ctx, m)                       # d'abord : sinon « introuvable » masquerait la vraie cause
    if why:
        return why
    row = present.get(os.path.normcase(m["src"]))
    if not row:
        return "introuvable dans l'inventaire"
    why = evaluer_media(ctx, row, sources, {})
    if why:
        return why
    sha = m["sha"]
    try:
        if B.sha_file(m["src"]) != sha:
            return "contenu de la source changé"
    except OSError:
        return "source illisible"
    garant = ctx.garant_relu(sha, (m["src"],))
    if not garant:
        return "contenu exact absent de la photothèque (relu)"
    if not ctx.sauvegarde_relue(sha, (m["src"], garant), (garant,)):
        return "copie de la sauvegarde absente ou différente (relue)"
    return (garant,)


def _archiver(db, ctx, lid, c):
    """Copie vérifiée du compagnon dans la photothèque (_TriPhotos\\compagnons), qui sera sauvegardée."""
    arch = os.path.join(ctx.lib, S.DOSSIER_OUTIL, "compagnons", f"L{lid}", c["serie"],
                        os.path.relpath(c["src"], c["monture"]))
    if _trop_long(arch):
        return "chemin trop long pour archiver un compagnon"
    try:
        csha = B.sha_file(c["src"])
        if _lex(arch):
            if B.sha_file(arch) != csha:
                return "compagnon déjà archivé avec un autre contenu"
        else:
            got, _st = B.copier(c["src"], arch)
            if got != csha or B.sha_file(arch) != csha:
                return "archive du compagnon différente"
        size = os.path.getsize(S.long_path(arch))
    except (OSError, B.Change):
        return "compagnon impossible à archiver"
    db.execute("UPDATE menage_fichiers SET sha=?, archive=?, taille=? WHERE id=?", (csha, arch, size, c["id"]))
    db.commit()
    return None


def _deplacer_un(db, ctx, lid, f, garant):
    """intention (base + index.csv) -> renommage (même disque, sans écraser) -> relecture -> résultat.
    Renvoie 'ok', 'anomalie' ou la raison."""
    q = _quarantaine(f["monture"], ctx.base_id, lid, f["src"])
    with Critique():
        db.execute("UPDATE menage_fichiers SET etat='intention_ecart', qpath=?, garant=COALESCE(?, garant), maj=? "
                   "WHERE id=?", (q, garant, _now(), f["id"]))
        db.commit()
        try:
            _journal(f, ctx.base_id, lid, q, "intention")
            os.makedirs(S.long_path(os.path.dirname(q)), exist_ok=True)
            S.deplacer_sans_ecraser(f["src"], q)
        except OSError as e:
            db.execute("UPDATE menage_fichiers SET etat='candidat', qpath=NULL, maj=? WHERE id=?", (_now(), f["id"]))
            db.commit()
            try:
                _journal(f, ctx.base_id, lid, q, "annule")
            except OSError:
                pass
            return f"déplacement impossible ({type(e).__name__})"
        ok = _sha_ok(q, f["sha"])
        try:
            _journal(f, ctx.base_id, lid, q, "ecarte" if ok else "anomalie")
        except OSError:
            pass                                          # la base fait foi ; le journal n'est qu'un secours
        db.execute("UPDATE menage_fichiers SET etat=?, raison=?, maj=? WHERE id=?",
                   ("ecarte" if ok else "anomalie", None if ok else "contenu différent après déplacement",
                    _now(), f["id"]))
        db.commit()
    return "ok" if ok else "anomalie"


def _remettre_un(db, f, out, series=None):
    """Remet un fichier écarté à sa place (au point de montage ACTUEL de son disque), sans jamais écraser.
    Renvoie l'état final."""
    loc = ici(f, par_serie() if series is None else series)
    if not loc:
        return "attente"
    src, q = loc
    if not q or not _lex(q):
        return f["etat"]
    mnt = (par_serie() if series is None else series).get(f["serie"])
    if S.attributs_refuses(q, mnt) or _lien_au_dessus(src, mnt):
        db.execute("UPDATE menage_fichiers SET raison=?, maj=? WHERE id=?",
                   ("lien ou jonction sur le chemin : retour refusé (rien n'a bougé)", _now(), f["id"]))
        db.commit()
        return "ecarte"
    with Critique():
        db.execute("UPDATE menage_fichiers SET etat='intention_retour', maj=? WHERE id=?", (_now(), f["id"]))
        db.commit()
        if _lex(src):
            db.execute("UPDATE menage_fichiers SET etat='retour_bloque', raison=?, maj=? WHERE id=?",
                       ("un autre fichier occupe déjà sa place d'origine (rien écrasé)", _now(), f["id"]))
            db.commit()
            return "retour_bloque"
        try:
            os.makedirs(S.long_path(os.path.dirname(src)), exist_ok=True)
            S.deplacer_sans_ecraser(q, src)
        except OSError as e:
            db.execute("UPDATE menage_fichiers SET etat='ecarte', raison=?, maj=? WHERE id=?",
                       (f"retour impossible ({type(e).__name__})", _now(), f["id"]))
            db.commit()
            return "ecarte"
        ok = (f["sha"] is None) or _sha_ok(src, f["sha"])
        db.execute("UPDATE menage_fichiers SET etat=?, raison=?, maj=? WHERE id=?",
                   ("remis" if ok else "anomalie", None if ok else "contenu différent après retour", _now(), f["id"]))
        db.commit()
    try:                                                  # journal, au point de montage actuel du disque
        ff = dict(f)
        ff["monture"] = (par_serie() if series is None else series)[f["serie"]]
        _journal(ff, _base_of(q, f), f["lot"], q, "remis" if ok else "anomalie")
    except (OSError, ValueError, KeyError):
        pass
    m = (par_serie() if series is None else series).get(f["serie"])
    _rmdirs(os.path.dirname(q), os.path.join(m, S.QUARANTAINE))
    return "remis" if ok else "anomalie"


def _base_of(q, f):
    """Identifiant de base lu dans le chemin de quarantaine (…\\_TriPhotos_NE_PAS_SUPPRIMER\\<base>\\L<N>\\…)."""
    rel = os.path.relpath(f["qpath"], os.path.join(f["monture"], S.QUARANTAINE))
    return rel.split(os.sep)[0]


def _rmdirs(d, stop):
    """Retire les dossiers VIDES de la quarantaine (os.rmdir échoue sur un dossier non vide)."""
    while _k(d).startswith(_k(stop)) and _k(d) != _k(stop):
        try:
            os.rmdir(S.long_path(d))
        except OSError:
            return
        d = os.path.dirname(d)


def cmd_remettre(args, db, out=print):
    lid = args.lot
    lot = db.execute("SELECT * FROM menage_lots WHERE id=?", (lid,)).fetchone()
    if not lot:
        sys.exit(f"Lot {lid} inconnu. Rien n'a été fait.")
    if lot["etat"] in ("PREPARE", "INVALIDE"):
        sys.exit(f"Le lot {lid} n'a jamais été écarté ({lot['etat']}) : rien à remettre.")
    series = par_serie()
    for f in db.execute("SELECT * FROM menage_fichiers WHERE lot=? AND etat='abandonne'", (lid,)).fetchall():
        loc = ici(f, series)                             # le disque abandonné est revenu : ses fichiers aussi
        if loc and loc[1] and _lex(loc[1]):
            db.execute("UPDATE menage_fichiers SET etat='ecarte', raison='disque revenu', maj=? WHERE id=?", (_now(), f["id"]))
    db.commit()
    rapprocher(db, out=out)
    rows = db.execute("""SELECT * FROM menage_fichiers WHERE lot=? AND etat IN ('ecarte','intention_retour',
                         'retour_bloque','anomalie') ORDER BY role DESC, src""", (lid,)).fetchall()
    db.execute("UPDATE menage_lots SET etat='REMISE' WHERE id=?", (lid,))
    S.bump(db, "menage")
    db.commit()
    series = par_serie()
    c = Counter()
    try:
        for f in rows:
            c[_remettre_un(db, f, out, series)] += 1
    except KeyboardInterrupt:
        db.commit()
        sys.exit(f"Interrompu : relance « {P.CMD} menage remettre --lot {lid}{OPT} ».")
    left = db.execute(f"SELECT COUNT(*) FROM menage_fichiers WHERE lot=? AND etat IN ({','.join('?' * len(ACTIFS))})",
                      (lid, *ACTIFS)).fetchone()[0]
    perdus = db.execute("SELECT COUNT(*) FROM menage_fichiers WHERE lot=? AND etat='abandonne'", (lid,)).fetchone()[0]
    db.execute("UPDATE menage_lots SET etat=?, remis_le=? WHERE id=?",
               ("REMISE" if left else "ABANDONNE" if perdus else "REMIS", _now(), lid))
    db.commit()
    out(f"=== Lot {lid} : retour ===")
    labels = {"remis": "remis à leur place", "retour_bloque": "place d'origine occupée (rien écrasé)",
              "anomalie": "ANOMALIE (contenu différent ou disparu)", "ecarte": "toujours à l'écart (erreur)",
              "attente": "en attente de leur disque"}
    for k, n in c.most_common():
        out(f"  {labels.get(k, k):<40s} {n}")
    if left:
        out(f"⚠ {left} fichier(s) restent à l'écart : « {P.CMD} menage etat{OPT} » ; ils sont dans {S.QUARANTAINE}.")
    if perdus:
        out(f"⚠ {perdus} fichier(s) abandonnés ne sont PAS revenus : leur disque n'est pas branché, ou leur copie à "
            f"l'écart a disparu. Ne supprime pas {S.QUARANTAINE} ; si le disque revient, relance cette commande.")
    if not left and not perdus:
        out("Tout est revenu à sa place.")


def cmd_etat(args, db, out=print):
    n_anom = rapprocher(db, apply=False, out=out)
    lots = db.execute("SELECT * FROM menage_lots ORDER BY id").fetchall()
    if not lots:
        out(f"Aucun lot. Pour commencer : {P.CMD} menage preparer --source <dossier>{OPT}")
        return
    for lot in lots:
        n = dict(db.execute("SELECT etat, COUNT(*) FROM menage_fichiers WHERE lot=? AND role='media' GROUP BY etat",
                            (lot["id"],)).fetchall())
        out(f"--- Lot {lot['id']} : {lot['etat']}  (préparé le {lot['cree']}"
            + (f", écarté le {lot['ecarte_le']}" if lot["ecarte_le"] else "")
            + (f", purgé le {lot['purge_le']}" if lot["purge_le"] else "") + ")")
        if lot["etat"] in ("ECARTE", "PURGE_PARTIEL") and lot["ecarte_le"] and not lot["adopte"]:
            from datetime import timedelta
            quand = datetime.fromisoformat(lot["ecarte_le"]) + timedelta(days=_delai(args, db))
            out(f"  suppression définitive possible à partir du {quand:%d/%m/%Y %H:%M}"
                + (" (c'est le cas)" if maintenant() >= quand else "") + f" : « menage purger --lot {lot['id']}{OPT} »")
        out("  photos/vidéos : " + ", ".join(f"{k} {v}" for k, v in sorted(n.items())))
    anomalies = db.execute("SELECT COUNT(*) FROM menage_fichiers WHERE etat IN ('anomalie','retour_bloque')").fetchone()[0]
    if anomalies or n_anom:
        out(f"⚠ {max(anomalies, n_anom)} anomalie(s) : rien n'est supprimé ; « menage remettre --lot N » les "
            "traite, ou demande de l'aide (--exemples pour les voir).")
        if args.exemples:
            for src, raison in db.execute("SELECT src, raison FROM menage_fichiers WHERE etat IN "
                                          "('anomalie','retour_bloque') LIMIT 10"):
                out(f"      {src} : {raison}")
    # ce qui reste dans les sources : ne pas les supprimer à la main
    try:
        lib = B.phototheque(db)
    except SystemExit:
        return
    from .inventaire import present_rows
    present, _ = present_rows(db)
    ctx_g = Ctx(db, lib).garants
    srcs = set()
    for lot in lots:
        srcs |= set(json.loads(lot["sources"] or "[]"))
    for s in sorted(srcs):
        rows = [r for r in present if inside(r["path"], s) and os.path.exists(r["path"])]
        absent = sum(1 for r in rows if r["kind"] in ("photo", "video", "image", "raw")
                     and not (r["sha256"] and r["sha256"] in ctx_g))
        archives = {os.path.normcase(a) for (a,) in db.execute(
            "SELECT src FROM menage_fichiers WHERE role='compagnon' AND archive IS NOT NULL")}
        autres = [r for r in rows if r["kind"] not in ("photo", "video", "image", "raw")]
        n_arch = sum(1 for r in autres if os.path.normcase(r["path"]) in archives)
        out(f"  {s} : {len(rows)} fichier(s) encore là, dont {absent} photo(s)/vidéo(s) NON présentes dans la "
            f"photothèque, {len(autres) - n_arch} autre(s) fichier(s) (documents, notes…) copiés nulle part"
            + (f" et {n_arch} compagnon(s) déjà archivé(s) dans la photothèque" if n_arch else "")
            + (" : NE SUPPRIME PAS CE DOSSIER À LA MAIN." if rows else "."))


# ----------------------------------------------------------------------------- phase 4 : suppression définitive

def _delai(args, db):
    """Délai de réflexion en jours. La variable d'essai n'agit QUE sur une base marquée « essai » par le script
    d'essai (meta essai=1), et jamais sur la base normale, même atteinte par un autre chemin."""
    essai = os.environ.get("TRIPHOTOS_ESSAI_DELAI_JOURS")
    if essai is None:
        return DELAI_JOURS
    marquee = (db.execute("SELECT valeur FROM meta WHERE cle='essai'").fetchone() or [""])[0] == "1"
    try:
        normale = os.path.exists(P.DB) and os.path.samefile(args.db, P.DB)
    except OSError:
        normale = True                                   # dans le doute : la base normale
    normale = normale or os.path.normcase(os.path.abspath(args.db)) == os.path.normcase(os.path.abspath(P.DB))
    if marquee and not normale:
        try:
            return max(0.0, float(essai))
        except ValueError:
            pass
    return DELAI_JOURS


def maintenant():
    return datetime.now()


def _tty():
    return sys.stdin.isatty()


def cmd_purger(args, db, out=print, inp=None):
    """Suppression DÉFINITIVE de ce qui est à l'écart depuis au moins DELAI_JOURS jours, fichier par fichier,
    après avoir RELU : la copie à l'écart, sa copie dans la photothèque, sa copie dans la sauvegarde prouvée."""
    inp = inp or input
    lid = args.lot
    lot = db.execute("SELECT * FROM menage_lots WHERE id=?", (lid,)).fetchone()
    if not lot:
        sys.exit(f"Lot {lid} inconnu. Rien n'a été supprimé.")
    if lot["etat"] not in ("ECARTE", "PURGE_PARTIEL"):
        sys.exit(f"Le lot {lid} est « {lot['etat']} » : seule un lot ÉCARTÉ peut être purgé. Rien n'a été supprimé.")
    if lot["adopte"]:
        sys.exit(f"Le lot {lid} a été repris d'une autre base (adopter) : on ne peut que le remettre en place. "
                 "Rien n'a été supprimé.")
    if not _tty():
        sys.exit("La suppression définitive ne se lance que dans une fenêtre où tu tapes toi-même la confirmation. "
                 "Rien n'a été supprimé.")
    try:
        quand = datetime.fromisoformat(lot["ecarte_le"])
    except (TypeError, ValueError):
        sys.exit("Date d'écartement inconnue : rien n'a été supprimé.")
    from datetime import timedelta
    delai = _delai(args, db)
    if delai != DELAI_JOURS:
        out(f"(base d'essai : délai de réflexion ramené à {delai:g} jour(s))")
    if maintenant() < quand + timedelta(days=delai):
        sys.exit(f"Délai de réflexion : le lot {lid} a été écarté le {quand:%d/%m/%Y à %H:%M}. Il pourra être purgé "
                 f"à partir du {quand + timedelta(days=delai):%d/%m/%Y à %H:%M}. Rien n'a été supprimé.")
    lib = _photheque_pour(db, args, lot)
    rapprocher(db, out=out)
    pre = [p for p in preconditions(db, lib) if f"le lot {lid} " not in p]
    if pre:
        sys.exit("Suppression refusée :\n  - " + "\n  - ".join(pre) + "\nRien n'a été supprimé.")
    rows = db.execute("SELECT * FROM menage_fichiers WHERE lot=? AND etat='ecarte' ORDER BY role DESC, src",
                      (lid,)).fetchall()
    if not rows:
        sys.exit(f"Le lot {lid} n'a plus rien à l'écart. Rien n'a été supprimé.")
    n_media = sum(1 for f in rows if f["role"] == "media")
    taille = sum(f["taille"] or 0 for f in rows)
    out(f"Lot {lid} : {n_media} photos/vidéos (+ {len(rows) - n_media} compagnon(s)), {taille / 2**30:.2f} Go, à "
        "SUPPRIMER DÉFINITIVEMENT de la quarantaine. Chacune n'est supprimée qu'après relecture de sa copie dans la "
        "photothèque ET dans la sauvegarde. Il n'y aura PAS de retour possible.")
    if inp(f"Tape PURGER {lid} pour confirmer : ").strip() != f"PURGER {lid}":
        sys.exit("Abandon : rien n'a été supprimé.")
    S.bump(db, "menage")
    db.commit()
    ctx = Ctx(db, lib)
    series = par_serie(ctx.ms)
    c = Counter()
    gagne = 0
    try:
        for groupe in _groupes_purge(rows):
            # tout le groupe est contrôlé AVANT d'en supprimer un membre ; chacun est relu encore juste avant sa
            # suppression, et le premier refus arrête le groupe
            refus = [_controler_purge(ctx, series, f)[0] for f in groupe] if len(groupe) > 1 else [None]
            bloque = any(refus)
            for i, f in enumerate(groupe):
                why = (refus[i] or LIE) if bloque else _purger_un(db, ctx, series, f)
                if why:
                    c[why] += 1
                    if not bloque:
                        bloque, refus = True, [None] * len(groupe)
                else:
                    c["supprimés"] += 1
                    gagne += f["taille"] or 0
    except KeyboardInterrupt:
        db.commit()
        sys.exit(f"Interrompu : ce qui est supprimé l'est, le reste est intact à l'écart. Relance « {P.CMD} menage "
                 f"purger --lot {lid}{OPT} ».")
    except Exception as e:                              # noqa: BLE001 — jamais de chemin de photo à l'écran
        db.commit()
        sys.exit(f"Arrêt sur une erreur inattendue ({type(e).__name__}) : ce qui est supprimé l'est (après relecture), "
                 f"le reste est intact à l'écart. Relance « {P.CMD} menage purger --lot {lid}{OPT} ».")
    left = db.execute(f"SELECT COUNT(*) FROM menage_fichiers WHERE lot=? AND etat IN ({','.join('?' * len(ACTIFS))})",
                      (lid, *ACTIFS)).fetchone()[0]
    db.execute("UPDATE menage_lots SET etat=?, purge_le=? WHERE id=?", ("PURGE" if not left else "PURGE_PARTIEL",
                                                                      _now(), lid))
    db.commit()
    out(f"=== Lot {lid} : suppression ===")
    out(f"  supprimés définitivement      {c.pop('supprimés', 0)}   ({gagne / 2**30:.2f} Go libérés)")
    for why, n in c.most_common():
        out(f"  GARDÉS à l'écart : {why:<40s} {n}")
    if left:
        out(f"Ce qui est gardé reste à l'écart (rien n'est perdu) : « {P.CMD} menage etat{OPT} » ; tu peux le remettre "
            f"en place (« menage remettre --lot {lid}{OPT} ») ou corriger puis relancer la purge.")


LIE = "va avec un fichier gardé (réglages, Live Photo)"


def _groupes_purge(rows):
    """Une photo, l'autre moitié de sa Live Photo et leurs compagnons : supprimés ensemble ou gardés ensemble."""
    groupes = _groupes([f for f in rows if f["role"] == "media"])
    chez = {f["id"]: g for g in groupes for f in g}
    for f in rows:
        if f["role"] != "media":
            chez[f["parent"]].append(f) if f["parent"] in chez else groupes.append([f])
    return groupes


def _controler_purge(ctx, series, f):
    """Toutes les relectures avant une suppression : (raison de GARDER, None) ou (None, (chemin, disque, état))."""
    loc = ici(f, series)
    if not loc:
        return "disque absent", None
    _src, q = loc
    sha = f["sha"]
    if not sha:
        return "empreinte inconnue", None
    mq = series.get(f["serie"])
    att = S.attributs_refuses(q, mq)
    if att:
        return f"copie à l'écart : {att}", None
    if f["role"] == "media":
        g = ctx.garant_relu(sha, (q,))
        if not g:
            return "contenu absent de la photothèque (relu)", None
    else:                                              # compagnon : son archive dans la photothèque (lettre actuelle)
        g = _archive_ici(ctx, f)
        if not (g and not S.attributs_refuses(g, ctx.lib) and _sha_ok(g, sha) and not _meme_fichier(g, q)):
            return "archive du compagnon absente ou différente", None
    if not ctx.sauvegarde_relue(sha, (q, g), (g,)):
        return ("pas encore dans une sauvegarde prouvée (refais « sauvegarde » puis « --verifier »)"
                if f["role"] != "media" else "copie de la sauvegarde absente ou différente (relue)"), None
    # la copie à l'écart est relue EN DERNIER, et ne doit plus bouger jusqu'à sa suppression
    try:
        st1 = os.lstat(S.long_path(q))
        ok = _sha_ok(q, sha)
        st2 = os.lstat(S.long_path(q))
    except OSError:
        return "copie à l'écart illisible", None
    if not ok or _sig(st1) != _sig(st2):
        return "copie à l'écart différente ou modifiée pendant la relecture", None
    return None, (q, mq, _sig(st2))


def _sig(st):
    return st.st_size, st.st_mtime_ns, st.st_ino


def _purger_un(db, ctx, series, f):
    """Une suppression : relectures, intention, suppression, résultat. Renvoie la raison si le fichier est GARDÉ."""
    why, vu = _controler_purge(ctx, series, f)
    if why:
        return why
    q, mq, sig2 = vu
    sha = f["sha"]
    ff = dict(f)
    ff["monture"] = mq
    with Critique():
        db.execute("UPDATE menage_fichiers SET etat='intention_purge', maj=? WHERE id=?", (_now(), f["id"]))
        db.commit()
        try:
            _journal(ff, _base_of(q, f), f["lot"], q, "intention_purge")
            st3 = os.lstat(S.long_path(q))
            if _sig(st3) != sig2 or S.attributs_refuses(q, mq):
                raise OSError("modifié juste avant la suppression")
            supprimer_verrouille(q, sha)
        except OSError as e:
            db.execute("UPDATE menage_fichiers SET etat='ecarte', raison=?, maj=? WHERE id=?",
                       (f"suppression impossible ({type(e).__name__})", _now(), f["id"]))
            db.commit()
            return f"suppression impossible ({type(e).__name__})"
        db.execute("UPDATE menage_fichiers SET etat='purge', raison=NULL, maj=? WHERE id=?", (_now(), f["id"]))
        db.commit()
    m = series.get(f["serie"])
    if m:
        try:
            _journal(ff, _base_of(q, f), f["lot"], q, "purge")
        except (OSError, ValueError, KeyError):
            pass
        _rmdirs(os.path.dirname(q), os.path.join(m, S.QUARANTAINE))
    return None


# ----------------------------------------------------------------------------- commandes de secours (aucune ne supprime)

def _absents(db, lib, complet=False):
    """Contenus confiés qui ne sont plus dans la photothèque : {sha: taille}."""
    ctx = Ctx(db, lib)
    conf = S.confies(db, lib)
    tailles = {**S.taille_confiee(lib), **dict(db.execute("SELECT sha, taille FROM contenus_confies").fetchall())}
    out = {}
    for sha in conf:
        ok = False
        for g in ctx.garants.get(sha, []):
            try:
                if complet or tailles.get(sha) is None:        # taille inconnue : seule l'empreinte prouve
                    ok = _sha_ok(g, sha)
                else:
                    ok = os.path.getsize(S.long_path(g)) == tailles[sha]
            except OSError:
                ok = False
            if ok:
                break
        if not ok:
            out[sha] = tailles.get(sha)
    return out, ctx


def cmd_restaurer(args, db, out=print):
    """Recopie dans la photothèque les contenus confiés qui y manquent, depuis la quarantaine ou la sauvegarde.
    N'efface et n'écrase rien."""
    lib = B.phototheque(db)
    absents, ctx = _absents(db, lib, args.complet)
    if not absents:
        out("Tous les contenus confiés sont dans la photothèque" + (" (empreintes relues)." if args.complet else
                                                                    " (taille vérifiée ; --complet pour relire)."))
        return
    out(f"{len(absents)} contenu(s) confié(s) manquent dans la photothèque : recherche d'une copie…")
    from .classer import _invalider
    S.bump(db, "phototheque")                           # la photothèque va changer : AVANT d'y toucher
    _invalider(db, lib)
    db.commit()
    series = par_serie(ctx.ms)
    c = Counter()
    dest_dir = os.path.join(lib, "9 Restaurés")
    for sha in sorted(absents):
        source = None
        for f in db.execute("SELECT * FROM menage_fichiers WHERE sha=? AND etat='ecarte'", (sha,)):
            loc = ici(f, series)
            if loc and _sha_ok(loc[1], sha):
                source, name = loc[1], os.path.basename(f["src"])
                break
        if not source:
            cov = ctx.couverture(sha)
            if cov and _sha_ok(os.path.join(cov[0], cov[1]), sha):
                source, name = os.path.join(cov[0], cov[1]), os.path.basename(cov[1])
        if not source:
            c["AUCUNE copie trouvée (branche les disques de la quarantaine et de la sauvegarde)"] += 1
            continue
        dst = os.path.join(dest_dir, name)
        root, ext = os.path.splitext(dst)
        i = 1
        while _lex(dst):
            i += 1
            dst = f"{root} ({i}){ext}"
        try:
            got, _st = B.copier(source, dst)
            if got != sha or not _sha_ok(dst, sha):
                c["copie différente (disque instable ?)"] += 1
                continue
        except (OSError, B.Change) as e:
            c[f"copie impossible ({type(e).__name__})"] += 1
            continue
        c["restaurés"] += 1
    out(f"=== Restauration ===")
    for k, n in c.most_common():
        out(f"  {k:<50s} {n}")
    if c.get("restaurés"):
        out(f"Ils sont dans « 9 Restaurés » de la photothèque. Ensuite : rescanne la photothèque, « {P.CMD} plan{OPT} », "
            f"puis « {P.CMD} controle --complet{OPT} ».")


def cmd_renoncer(args, db, out=print, inp=None):
    """Tu as VOLONTAIREMENT supprimé de la photothèque des photos dont l'original a été écarté : elles ne sont
    plus attendues. Ne supprime rien."""
    inp = inp or input
    lib = B.phototheque(db)
    if not _tty():
        sys.exit("Commande à lancer dans une fenêtre où tu tapes toi-même la confirmation. Rien n'a été modifié.")
    absents, _ctx = _absents(db, lib, complet=True)
    if not absents:
        out("Aucun contenu confié ne manque dans la photothèque : rien à faire.")
        return
    out(f"{len(absents)} contenu(s) confié(s) manquent dans la photothèque. Si tu les as supprimés VOLONTAIREMENT, "
        "ils ne seront plus attendus (contrôle, sauvegarde). Sinon, réponds non et lance « menage restaurer ».")
    if args.exemples:
        prov = defaultdict(list)
        try:
            for line in open(os.path.join(lib, S.DOSSIER_OUTIL, "provenance.tsv"), encoding="utf-8", errors="replace"):
                parts = line.rstrip("\n").split("\t")
                if len(parts) >= 2:
                    prov[parts[0]].append(parts[1])
        except OSError:
            pass
        for sha in list(absents)[:10]:
            out(f"      {', '.join(prov.get(sha, ['(origine inconnue)']))}")
    n = len(absents)
    if inp(f"Tape RENONCER {n} pour confirmer : ").strip() != f"RENONCER {n}":
        sys.exit("Abandon : rien n'a été modifié.")
    S.renoncer(db, lib, list(absents))
    S.bump(db, "phototheque")
    from .classer import _invalider
    _invalider(db, lib)
    db.commit()
    out(f"{n} contenu(s) ne sont plus attendus.")


def cmd_abandonner(args, db, out=print, inp=None):
    """Le disque d'un lot est perdu : ses fichiers sont notés « abandonnés » pour débloquer le ménage.
    Rien n'est supprimé (s'il revient, « menage remettre » ramène ses fichiers)."""
    inp = inp or input
    lid = args.lot
    lot = db.execute("SELECT * FROM menage_lots WHERE id=?", (lid,)).fetchone()
    if not lot:
        sys.exit(f"Lot {lid} inconnu. Rien n'a été modifié.")
    series = par_serie()
    rows = [f for f in db.execute(f"SELECT * FROM menage_fichiers WHERE lot=? AND etat IN ({','.join('?' * len(ACTIFS))})",
                                  (lid, *ACTIFS)) if f["serie"] not in series]
    if not rows:
        sys.exit("Tous les disques de ce lot sont branchés : rien à abandonner (utilise remettre). Rien n'a été modifié.")
    out(f"{len(rows)} fichier(s) du lot {lid} sont sur un disque absent. Ils seront notés « abandonnés » : rien n'est "
        f"supprimé ; si ce disque revient, « {P.CMD} menage remettre --lot {lid}{OPT} » les remettra en place.")
    if inp(f"Tape ABANDONNER {lid} pour confirmer : ").strip() != f"ABANDONNER {lid}":
        sys.exit("Abandon : rien n'a été modifié.")
    for f in rows:
        db.execute("UPDATE menage_fichiers SET etat='abandonne', raison=?, maj=? WHERE id=?",
                   (f"disque {f['serie']} absent (était {f['etat']})", _now(), f["id"]))
    left = db.execute(f"SELECT COUNT(*) FROM menage_fichiers WHERE lot=? AND etat IN ({','.join('?' * len(ACTIFS))})",
                      (lid, *ACTIFS)).fetchone()[0]
    if not left:
        db.execute("UPDATE menage_lots SET etat='ABANDONNE' WHERE id=?", (lid,))
    S.bump(db, "menage")
    db.commit()
    out(f"{len(rows)} fichier(s) abandonnés.")


def _rel_sur(p):
    """Chemin relatif sans « .. », sans lecteur ni racine (journal d'une autre base : on s'en méfie)."""
    if not p or os.path.isabs(p) or os.path.splitdrive(p)[0] or p.startswith(("\\", "/")):
        return False
    return ".." not in re.split(r"[\\/]+", p)


def cmd_adopter(args, db, out=print):
    """Reprend la quarantaine d'un lot (dossier L<N>) laissée par une base perdue, d'après son journal index.csv,
    pour pouvoir REMETTRE ses fichiers en place. Ne déplace et ne supprime rien. Le journal n'est pas cru sur
    parole : chaque fichier doit être DANS ce dossier, et sa place d'origine hors de toute zone protégée."""
    try:
        return _adopter(args, db, out)
    except (OSError, ValueError) as e:
        sys.exit(f"Arrêt ({type(e).__name__}) : rien n'a été repris.")


def _adopter(args, db, out):
    d = S.chemin_saisi(args.dossier)
    idx = os.path.join(d, "index.csv")
    parts_d = [x.casefold() for x in d.split(os.sep)]
    if not os.path.isfile(idx) or not re.match(r"^l\d+$", os.path.basename(d).casefold()) \
            or S.QUARANTAINE.casefold() not in parts_d:
        sys.exit("Donne le dossier d'un lot de quarantaine (…\\_TriPhotos_NE_PAS_SUPPRIMER\\<base>\\L<N>). Rien n'a été fait.")
    ms = V.mounts(V.letters())
    m, v = V.volume_of(d, ms)
    if not v:
        sys.exit("Disque non identifié : rien n'a été fait.")
    last = {}
    with open(idx, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            parts = line.rstrip("\r\n").split("\t")
            if len(parts) >= 6 and parts[0] in ("intention", "ecarte", "annule", "remis", "purge", "anomalie",
                                                "intention_purge"):
                last[os.path.normcase(parts[1])] = parts
    lib = B.phototheque(db)
    protected = [lib, P.BASE] + [r[0] for r in db.execute("SELECT cible FROM sauvegardes")] \
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='sauvegardes'").fetchone() else [lib, P.BASE]
    actifs = {os.path.normcase(s_) for (s_,) in db.execute(
        f"SELECT src FROM menage_fichiers WHERE etat IN ({','.join('?' * len(ACTIFS))})", ACTIFS)}
    rows = []
    c = Counter()
    real_d = os.path.normcase(os.path.realpath(d)).rstrip("\\/") + os.sep
    for parts in last.values():
        etat, qrel, src, sha, taille, old_m = parts[:6]
        if etat not in ("ecarte", "intention", "anomalie", "intention_purge"):
            continue
        if not _rel_sur(qrel) or not os.path.isabs(src) or not os.path.isabs(old_m):
            c["ligne du journal invalide"] += 1
            continue
        try:
            src_rel = os.path.relpath(src, old_m)
        except ValueError:
            c["ligne du journal invalide"] += 1
            continue
        if not _rel_sur(src_rel):
            c["ligne du journal invalide"] += 1
            continue
        q = os.path.join(m, qrel)
        src_now = os.path.join(m, src_rel)
        if not (os.path.normcase(os.path.realpath(q)) + "").startswith(real_d):
            c["fichier hors de ce dossier de lot"] += 1
            continue
        if any(inside(src_now, x) for x in protected) or S.protected_ancestor(src_now) \
                or S.QUARANTAINE.casefold() in [x.casefold() for x in src_now.split(os.sep)]:
            c["place d'origine dans une zone protégée"] += 1
            continue
        if not _lex(q):
            c["absent de la quarantaine"] += 1
            continue
        if S.attributs_refuses(q, m):
            c["lien, fichier système ou en ligne"] += 1
            continue
        if not sha or not _sha_ok(q, sha):
            c["contenu différent du journal"] += 1
            continue
        if os.path.normcase(src_now) in actifs:
            c["déjà suivi par un lot"] += 1
            continue
        rows.append((src_now, q, sha, int(taille or 0) if str(taille).isdigit() else 0))
    if not rows:
        sys.exit("Rien à reprendre dans ce dossier. Rien n'a été fait." +
                 ("" if not c else " (" + ", ".join(f"{k} : {n}" for k, n in c.items()) + ")"))
    base_id = (db.execute("SELECT valeur FROM meta WHERE cle='base_id'").fetchone() or [""])[0]
    lid = db.execute("""INSERT INTO menage_lots (cree, etat, sources, phototheque, base_id, n, taille, ecarte_le, adopte)
                        VALUES (?,?,?,?,?,?,?,?,1)""", (_now(), "ECARTE", json.dumps([]), lib, base_id, len(rows),
                                                        sum(r[3] for r in rows), _now())).lastrowid
    for src_now, q, sha, taille in rows:
        db.execute("""INSERT INTO menage_fichiers (lot, role, src, serie, monture, qpath, sha, taille, etat, raison, maj)
                      VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                   (lid, "media", src_now, v["serial"], m, q, sha, taille, "ecarte", "repris (adopter)", _now()))
    S.bump(db, "menage")
    db.commit()
    out(f"Lot {lid} : {len(rows)} fichier(s) repris d'une quarantaine orpheline"
        + ("" if not c else " ; ignorés : " + ", ".join(f"{k} {n}" for k, n in c.items())) + ".")
    out(f"Pour les remettre en place : « {P.CMD} menage remettre --lot {lid}{OPT} » (la purge n'est pas possible "
        "pour un lot repris).")


@_S_.ferme_bases
def main(argv=None):
    from . import inventaire as I
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="trier.py menage", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("preparer", help="liste ce qui peut être écarté (rien ne bouge)")
    p.add_argument("--source", action="append", required=True, help="dossier source (répétable)")
    p.add_argument("--max", type=int, help=f"nombre maximal de photos/vidéos dans le lot (premier lot : {PREMIER_LOT})")
    p.add_argument("--reference", metavar="BASE",
                   help="base d'un AUTRE ordinateur dont la photothèque et la sauvegarde font foi (lecture seule), "
                        "ex. D:\\TriPhotos\\travail\\inventaire.db")
    e = sub.add_parser("ecarter", help="met le lot à l'écart (réversible)")
    e.add_argument("--lot", type=int, required=True)
    e.add_argument("--reference", metavar="BASE", help="nouvel emplacement de la base de référence du lot")
    r = sub.add_parser("remettre", help="remet le lot à sa place")
    r.add_argument("--lot", type=int, required=True)
    sub.add_parser("etat", help="lots, anomalies, ce qui reste dans les sources")
    g = sub.add_parser("purger", help=f"supprime DÉFINITIVEMENT un lot écarté depuis {DELAI_JOURS} jours (relu avant)")
    g.add_argument("--lot", type=int, required=True)
    g.add_argument("--reference", metavar="BASE", help="nouvel emplacement de la base de référence du lot")
    rs = sub.add_parser("restaurer", help="recopie dans la photothèque les contenus confiés qui y manquent")
    rs.add_argument("--complet", action="store_true", help="relire les empreintes (sinon : taille)")
    sub.add_parser("renoncer", help="photos VOLONTAIREMENT supprimées de la photothèque : ne plus les attendre")
    ab = sub.add_parser("abandonner", help="disque d'un lot perdu : débloquer (rien n'est supprimé)")
    ab.add_argument("--lot", type=int, required=True)
    ad = sub.add_parser("adopter", help="reprendre la quarantaine d'une base perdue (pour remettre en place)")
    ad.add_argument("dossier", help="dossier …\\_TriPhotos_NE_PAS_SUPPRIMER\\<base>\\L<N>")
    for x in sub.choices.values():
        x.add_argument("--db", default=P.DB)
        x.add_argument("--exemples", action="store_true", help="montrer jusqu'à 10 noms de fichiers")
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    from . import journal as _J_
    _J_.demarrer("menage " + args.cmd, getattr(args, "db", None), argv)
    global OPT, REF
    OPT = P.opt_db(args.db)
    REF = None
    try:
        return _main(args)
    except S.RegistreIllisible as e:
        sys.exit(f"Arrêt : le registre des contenus confiés est illisible ou a disparu ({e}).")
    finally:
        if REF is not None:
            try:
                REF.db.close()                       # le disque de référence doit pouvoir être éjecté
            except Exception:                        # noqa: BLE001
                pass
        REF = None


def _main(args):
    from . import inventaire as I
    with S.Verrou(args.db):
        db = I.open_db(args.db, create=False)
        B.schema(db)
        _schema(db)
        return {"preparer": cmd_preparer, "ecarter": cmd_ecarter, "remettre": cmd_remettre, "etat": cmd_etat,
                "purger": cmd_purger, "restaurer": cmd_restaurer, "renoncer": cmd_renoncer,
                "abandonner": cmd_abandonner, "adopter": cmd_adopter}[args.cmd](args, db)
