"""sauvegarde — deuxième copie de la photothèque, sur un AUTRE disque physique.

    python trier.py sauvegarde <dossier>              copie ce qui manque (rien n'est jamais effacé ni écrasé)
    python trier.py sauvegarde --verifier <dossier>   relit tout depuis le disque (après redémarrage ou
                                                      débranchement) : c'est ce qui PROUVE la sauvegarde
    python trier.py sauvegarde                        état des sauvegardes connues

Contenu du dossier de sauvegarde :
    _TriPhotos_SAUVEGARDE.txt     marqueur (identifiant ; ne pas modifier)
    Phototheque\\                  copie de la photothèque (y compris ses registres _TriPhotos)
    _versions\\<date>\\             anciennes versions : une photo modifiée dans la photothèque
                                  (rotation…) ne remplace jamais l'ancienne, qui est rangée ici
    _TriPhotos_base\\              copies de la base (une par passage) et de regles.toml

Une sauvegarde ne COMPTE pour le ménage que si elle est sur un autre disque physique que la
photothèque (une partition D: du même disque que C: ne compte pas), hors dossier synchronisé
(OneDrive…), sans chiffrement EFS, ET si elle a été relue depuis le disque (« --verifier » après un
redémarrage de Windows ou un débranchement observé du disque). Aucun nom de photo à l'écran sans
--exemples.
"""
import os
import sys
import time
import uuid
import shutil
import sqlite3
import hashlib
import argparse
from datetime import datetime

from . import socle as _S_
from . import chemins as P
from . import socle as S
from . import volumes as V

MIROIR = "Phototheque"
VERSIONS = "_versions"
BASES = "_TriPhotos_base"
TMP_SUFFIX = ".part~"
OK_STATES = ("copie", "verifie")       # lignes dont le fichier est censé être intact
import re
TMP_RE = re.compile(r"\.[0-9a-f]{8}\.part~$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS sauvegardes (
    id TEXT PRIMARY KEY,            -- identifiant écrit dans le marqueur du dossier
    cible TEXT NOT NULL,            -- chemin au dernier passage
    phototheque TEXT,
    cree TEXT, derniere_copie TEXT, epoque_copie INTEGER,
    copie_complete INTEGER,         -- dernier passage sans erreur
    compte INTEGER,                 -- compte pour le ménage (au dernier passage ; revérifié en direct)
    raison TEXT,                    -- pourquoi elle ne compte pas
    verifiee_le TEXT, preuve TEXT, verif_complete INTEGER
);
CREATE TABLE IF NOT EXISTS sauvegarde_fichiers (
    sauvegarde TEXT NOT NULL,
    rel TEXT NOT NULL,              -- relatif au dossier de sauvegarde (Phototheque\\…, _versions\\…)
    taille INTEGER, mtime_src REAL, sha TEXT,
    boot_copie INTEGER, copie_le TEXT,
    etat TEXT NOT NULL,             -- copie | verifie | ancienne | a_refaire | alteree | manquant | illisible
    verifie_le TEXT, preuve TEXT,
    PRIMARY KEY (sauvegarde, rel)
);
CREATE INDEX IF NOT EXISTS sauvegarde_fichiers_sha ON sauvegarde_fichiers(sha);
"""


def schema(db):
    db.executescript(SCHEMA)
    cols = {r[1] for r in db.execute("PRAGMA table_info(sauvegardes)")}
    for col in ("serie", "chemin_disque"):               # disque de la sauvegarde, et chemin sur ce disque
        if col not in cols:
            db.execute(f"ALTER TABLE sauvegardes ADD COLUMN {col} TEXT")
            db.commit()


OPT = ""                                # « --db … » à recopier dans les conseils (base non standard)


def _now():
    return datetime.now().isoformat(timespec="seconds")


def _k(p):
    return os.path.normcase(os.path.abspath(p)).rstrip("\\/") + os.sep


def inside(path, top):
    return _k(path).startswith(_k(top))


# ----------------------------------------------------------------------------- marqueur

def lire_marqueur(cible):
    """{'sauvegarde': id, 'base': base_id} si cible est une sauvegarde TriPhotos, sinon None."""
    p = os.path.join(cible, S.MARQUEUR_SAUVEGARDE)
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            d = dict(line.strip().split("=", 1) for line in f if "=" in line and not line.startswith(" "))
    except OSError:
        return None
    return d if d.get("sauvegarde") else None


def poser_marqueur(cible, sid, base_id):
    p = os.path.join(cible, S.MARQUEUR_SAUVEGARDE)
    with open(p, "x", encoding="utf-8") as f:                 # jamais écrasé
        f.write("Sauvegarde TriPhotos. NE RIEN MODIFIER NI SUPPRIMER À LA MAIN dans ce dossier.\n"
                "Elle ne fait qu'AJOUTER : rien n'y est jamais effacé ni écrasé ; les anciennes versions sont\n"
                "dans _versions. Pour la mettre à jour : python trier.py sauvegarde <ce dossier>.\n"
                f"sauvegarde={sid}\nbase={base_id}\ncreee={_now()}\n")
        f.flush()
        os.fsync(f.fileno())


# ----------------------------------------------------------------------------- photothèque

def phototheque(db, forced=None):
    """La photothèque RÉELLE de cette base (sessions non annulées, hors essais), marquée sur le disque."""
    from .classer import is_trial_filter
    base_id = (db.execute("SELECT valeur FROM meta WHERE cle='base_id'").fetchone() or [None])[0]
    roots = []
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='sessions'").fetchone():
        for rac, filtre in db.execute("SELECT DISTINCT racine, filtre FROM sessions WHERE annulee IS NULL"):
            if rac and not is_trial_filter(filtre) and not V.is_parked(rac) \
                    and _k(rac) not in {_k(r) for r in roots}:
                roots.append(rac)
    if forced:
        forced = S.chemin_saisi(forced)
        if _k(forced) not in {_k(r) for r in roots}:
            sys.exit(f"« {forced} » n'est pas une photothèque créée par cette base (appliquer réel). Rien n'a été fait.")
        roots = [forced]
    if not roots:
        sys.exit("Aucune photothèque réelle dans cette base (seulement des essais, ou rien appliqué) : il n'y a "
                 f"rien à sauvegarder encore. Fais d'abord « {P.CMD} appliquer{OPT} » (ou, si la copie réelle a été "
                 "annulée, refais-la). Rien n'a été fait.")
    if len(roots) > 1:
        sys.exit("Plusieurs photothèques réelles dans cette base :\n  " + "\n  ".join(roots) +
                 "\nPrécise laquelle avec --phototheque. Rien n'a été fait.")
    lib = roots[0]
    if not os.path.isdir(lib):
        sys.exit(f"Photothèque introuvable : {lib} (disque débranché ?). Rien n'a été fait.")
    if not S.is_marked_P(lib):
        sys.exit(f"La photothèque {lib} n'a pas son marqueur _TriPhotos\\{S.MARQUEUR_P} : relance « {P.CMD} plan{OPT} » "
                 "(il le pose), puis recommence. Rien n'a été fait.")
    if base_id and S.base_id_of_P(lib) not in (None, base_id):
        sys.exit(f"La photothèque {lib} appartient à une AUTRE base TriPhotos (marqueur). Rien n'a été fait.")
    return lib


# ----------------------------------------------------------------------------- validité de la cible

def evaluer(lib, cible):
    """(compte, raison) : la sauvegarde compte-t-elle pour le ménage ? Revérifié en direct à chaque usage."""
    dp, dc = S.disque_physique(lib), S.disque_physique(cible)
    if dc is None:
        return False, "disque de la sauvegarde non identifiable (lecteur réseau, volume virtuel ou réparti…)"
    if dp is None:
        return False, "disque de la photothèque non identifiable"
    if dp == dc:
        return False, ("sur le MÊME disque physique que la photothèque (une autre partition ou lettre du même "
                       "disque ne protège pas d'une panne du disque)")
    nuage = S.raison_nuage(cible)
    if nuage:
        return False, f"{nuage} : une copie synchronisée peut n'être qu'« en ligne » ou disparaître avec l'original"
    if S.chiffre_efs(cible):
        return False, "dossier chiffré par Windows (EFS) : illisible après une réinstallation"
    return True, ""


def valider_cible(db, lib, cible):
    """Refuse les cibles dangereuses. Renvoie (sid existant ou None)."""
    cible = os.path.abspath(cible)
    if os.path.dirname(cible.rstrip("\\/")) == cible.rstrip("\\/") or os.path.splitdrive(cible)[1] in ("", "\\", "/"):
        sys.exit(f"Choisis un DOSSIER, pas la racine d'un disque (par exemple {os.path.join(cible, 'SauvegardePhotos')}). "
                 "Rien n'a été fait.")
    if inside(cible, lib) or inside(lib, cible):
        sys.exit("La sauvegarde ne peut être ni dans la photothèque, ni la contenir. Rien n'a été fait.")
    if inside(cible, P.BASE) or inside(P.BASE, cible):
        sys.exit(f"La sauvegarde ne peut être ni dans le dossier de l'outil ({P.BASE}), ni le contenir. "
                 "Rien n'a été fait.")
    prot = S.protected_ancestor(cible)                    # ancêtres de cible (pas cible elle-même)
    if prot:
        sys.exit(f"Ce dossier est à l'intérieur d'un dossier protégé par TriPhotos ({prot[1]} : {prot[0]}). "
                 "Rien n'a été fait.")
    if os.path.exists(cible) and not os.path.isdir(cible):
        sys.exit(f"{cible} existe et n'est pas un dossier. Rien n'a été fait.")
    m = lire_marqueur(cible) if os.path.isdir(cible) else None
    base_id = (db.execute("SELECT valeur FROM meta WHERE cle='base_id'").fetchone() or [None])[0]
    if m:
        if base_id and m.get("base") != base_id:
            sys.exit("Ce dossier est la sauvegarde d'une AUTRE base TriPhotos (autre ordinateur ou base recréée) : "
                     "je n'y touche pas. Choisis un autre dossier. Rien n'a été fait.")
        return m["sauvegarde"]
    if os.path.isdir(cible) and os.listdir(cible):
        sys.exit("Ce dossier n'est pas vide et n'est pas une sauvegarde TriPhotos : choisis un dossier vide ou "
                 "nouveau (la sauvegarde ne se mélange jamais à d'autres fichiers). Rien n'a été fait.")
    parent = os.path.dirname(cible)
    if not os.path.isdir(parent):
        sys.exit(f"Le dossier parent {parent} n'existe pas (disque débranché ?). Rien n'a été fait.")
    return None


# ----------------------------------------------------------------------------- copie

class Change(Exception):
    """La source a changé pendant la copie."""


def sha_file(path):
    h = hashlib.sha256()
    with open(S.long_path(path), "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def copier(src, dst):
    """Copie vers un fichier temporaire unique, fsync, puis placement SANS écrasement. Renvoie l'empreinte
    de ce qui a été lu (et écrit). Si quoi que ce soit cloche, le temporaire est retiré (il n'est jamais
    la seule copie : la source existe) et rien n'est placé."""
    st = os.stat(S.long_path(src))
    os.makedirs(S.long_path(os.path.dirname(dst)), exist_ok=True)
    tmp = f"{dst}.{uuid.uuid4().hex[:8]}{TMP_SUFFIX}"
    h, n = hashlib.sha256(), 0
    try:
        with open(S.long_path(src), "rb") as fi, open(S.long_path(tmp), "xb") as fo:
            while chunk := fi.read(1 << 20):
                h.update(chunk)
                fo.write(chunk)
                n += len(chunk)
            fo.flush()
            os.fsync(fo.fileno())
        st2 = os.stat(S.long_path(src))
        if n != st.st_size or (st2.st_size, st2.st_mtime_ns) != (st.st_size, st.st_mtime_ns) \
                or os.path.getsize(S.long_path(tmp)) != n:
            raise Change(src)
        os.utime(S.long_path(tmp), ns=(st.st_atime_ns, st.st_mtime_ns))
        S.deplacer_sans_ecraser(tmp, dst)
    except BaseException:
        try:
            if os.path.lexists(S.long_path(tmp)):
                os.unlink(S.long_path(tmp))
        except OSError:
            pass
        raise
    return h.hexdigest(), st


def mettre_de_cote(cible, rel, stamp, suffix="", taken=lambda r: False):
    """Range l'ancienne version (renommage sur le même disque, jamais d'écrasement) ; renvoie son rel.
    taken(rel) : ce nom est-il déjà pris dans la base (fichier disparu mais ligne gardée) ?"""
    sub = rel.split(os.sep, 1)[1] if rel.startswith(MIROIR + os.sep) else rel
    base = os.path.join(VERSIONS, stamp + suffix, sub)
    new, i = base, 1
    while os.path.lexists(S.long_path(os.path.join(cible, new))) or taken(new):
        i += 1
        root, ext = os.path.splitext(base)
        new = f"{root} ({i}){ext}"
    os.makedirs(S.long_path(os.path.dirname(os.path.join(cible, new))), exist_ok=True)
    S.deplacer_sans_ecraser(os.path.join(cible, rel), os.path.join(cible, new))
    return new


class LienNonSuivi(OSError):
    """Lien symbolique ou jonction rencontré : jamais suivi, toujours signalé."""


_TAGS_LIENS = (0xA0000003, 0xA000000C)                # IO_REPARSE_TAG_MOUNT_POINT (jonction), _SYMLINK


def _est_lien(p):
    """True : lien ou jonction (jamais suivi) ; False : vrai fichier ou dossier (les autres points d'analyse,
    fichiers compressés WOF, dédupliqués, OneDrive, en sont) ; None : illisible."""
    import stat as st_
    try:
        st = os.lstat(p)
    except OSError:
        return None
    if st_.S_ISLNK(st.st_mode):
        return True
    if getattr(st, "st_file_attributes", 0) & 0x400:                 # point d'analyse : lequel ?
        return getattr(st, "st_reparse_tag", 0) in _TAGS_LIENS
    return False


def _walk(top, errors=None):
    """Fichiers (chemin relatif, chemin complet) d'un dossier, chemins longs compris. Les liens et les
    JONCTIONS (que os.walk suivrait) ne sont jamais suivis ni copiés : ils sont NOTÉS dans errors, comme un
    dossier illisible (jamais ignorés en silence)."""
    lt = S.long_path(top)

    def onerror(e):
        if errors is not None:
            errors.append(e)
    for dp, dns, fns in os.walk(lt, onerror=onerror):
        garde = []
        for d in sorted(dns):
            lien = _est_lien(os.path.join(dp, d))
            if lien is None:                                         # illisible : noté, jamais traversé
                onerror(PermissionError("dossier illisible"))
            elif lien:
                onerror(LienNonSuivi(os.path.relpath(os.path.join(dp, d), lt)))
            else:
                garde.append(d)
        dns[:] = garde
        for f in sorted(fns):
            if TMP_RE.search(f):
                continue
            full = os.path.join(dp, f)
            lien = _est_lien(full)
            if lien:
                onerror(LienNonSuivi(os.path.relpath(full, lt)))
                continue
            yield os.path.relpath(full, lt), full                    # illisible (None) : la copie le dira


def _upsert(db, sid, rel, taille, mtime, sha, boot, etat="copie"):
    db.execute("""INSERT INTO sauvegarde_fichiers (sauvegarde, rel, taille, mtime_src, sha, boot_copie, copie_le, etat)
                  VALUES (?,?,?,?,?,?,?,?)
                  ON CONFLICT(sauvegarde, rel) DO UPDATE SET taille=excluded.taille, mtime_src=excluded.mtime_src,
                  sha=excluded.sha, boot_copie=excluded.boot_copie, copie_le=excluded.copie_le, etat=excluded.etat,
                  verifie_le=NULL, preuve=NULL""", (sid, rel, taille, mtime, sha, boot, _now(), etat))


def _rename_row(db, sid, old_rel, new_rel, etat):
    db.execute("UPDATE sauvegarde_fichiers SET rel=?, etat=? WHERE sauvegarde=? AND rel=?",
               (new_rel, etat, sid, old_rel))


def retrouver(db, sid, cible, here=None):
    """Emplacement(s) ACTUEL(S) d'une sauvegarde connue (son disque a pu changer de lettre) : liste vide si son
    disque n'est pas branché, plusieurs si elle existe en double (disque cloné). Par le numéro de série de son
    disque, sinon par le même chemin sur un autre disque ; toujours confirmé par SON marqueur."""
    def ok(c):
        return (lire_marqueur(c) or {}).get("sauvegarde") == sid
    if here is None:
        here = {v["serial"]: m for m, v in V.mounts(V.letters()).items()}
    cands = [cible]
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='volumes'").fetchone():
        for serial, mount in db.execute("SELECT serial, mount FROM volumes"):
            if serial in here and inside(cible, mount):
                cands.append(os.path.join(here[serial], os.path.relpath(cible, mount)))
    parts = [x for x in re.split(r"[\\/]+", os.path.splitdrive(cible)[1]) if x]
    cands += [os.path.join(m, *parts[i:]) for m in here.values() for i in range(len(parts))]
    seen = {}
    for c in cands:
        if ok(c):
            seen.setdefault(os.path.normcase(os.path.realpath(c)), c)
    return list(seen.values())


def _disque(cible, ms=None):
    """(numéro de série du disque, chemin sur ce disque) ; (None, None) si le disque n'est pas identifiable."""
    m, v = V.volume_of(cible, V.mounts(V.letters()) if ms is None else ms)
    return (v["serial"], os.path.relpath(os.path.abspath(cible), m)) if m and v.get("serial") else (None, None)


def _noter_disque(db, sid, cible):
    """À n'appeler que sur une sauvegarde reconnue : c'est CE disque qui fera foi, quelle que soit sa lettre."""
    db.execute("UPDATE sauvegardes SET serie=?, chemin_disque=? WHERE id=?", (*_disque(cible), sid))


def _emplacement(db, sid, ancien, cible):
    """« ok » : ce dossier est la sauvegarde connue (même disque, même si sa lettre a changé). « copie » : une autre
    sauvegarde au même marqueur est branchée ailleurs. « deplacee » : rien ne dit que c'est la vraie (déplacée, disque
    recopié, autre disque à la même lettre, disque devenu non identifiable). Renvoie (verdict, autre emplacement)."""
    k = lambda p: os.path.normcase(os.path.realpath(p))                       # noqa: E731
    ms = V.mounts(V.letters())
    here = {v["serial"]: m for m, v in ms.items()}
    ici, chemin = _disque(cible, ms)
    serie, note = db.execute("SELECT serie, chemin_disque FROM sauvegardes WHERE id=?", (sid,)).fetchone()
    if not serie:                                        # base d'avant : le suivi des disques, s'il sait
        connus = (db.execute("SELECT serial, mount FROM volumes").fetchall()
                  if db.execute("SELECT 1 FROM sqlite_master WHERE name='volumes'").fetchone() else [])
        for s, m in connus:
            if inside(ancien, m):
                serie, note = s, os.path.relpath(ancien, m)
        if not serie and k(cible) == k(ancien) and not (connus and ici):
            return "ok", None                            # aucun numéro de série nulle part : le chemin fait foi
    if serie and ici == serie and os.path.normcase(chemin) == os.path.normcase(note):
        return "ok", None
    vraie = os.path.join(here[serie], note) if serie in here else None
    trouves = [c for c in [vraie] if c and (lire_marqueur(c) or {}).get("sauvegarde") == sid]
    autres = [c for c in trouves + retrouver(db, sid, ancien, here) if k(c) != k(cible)]
    return ("copie", autres[0]) if autres else ("deplacee", None)


def confirmer_nouvelle(db, cible, args, out=print, inp=None):
    """Une sauvegarde est déjà connue et ce dossier n'en est pas une : c'est peut-être la bonne lettre… sur le
    mauvais disque. On n'en crée une NOUVELLE qu'après confirmation (ou --nouvelle)."""
    inp = inp or input
    rows = db.execute("SELECT id, cible, derniere_copie FROM sauvegardes ORDER BY cree").fetchall()
    if not rows:
        return
    out(f"⚠ « {cible} » n'est PAS une sauvegarde existante, et cette base en connaît déjà :")
    here = {v["serial"]: m for m, v in V.mounts(V.letters()).items()}
    for sid, c, last in rows:
        found = retrouver(db, sid, c, here)
        etat = (f"branchée en ce moment : {found[0]}" if len(found) == 1 else
                "trouvée à plusieurs endroits (disque cloné ?) : " + " ; ".join(found) if found else
                "son disque n'est pas branché (ou visible sous plusieurs lettres)")
        out(f"   - {c}   (dernière copie : {last or '-'}) — {etat}")
    out("Pour METTRE À JOUR l'une d'elles : relance avec son emplacement actuel ci-dessus (ou branche son disque) ; "
        f"« {P.CMD} disques{OPT} » dit quel disque est sous quelle lettre.")
    if getattr(args, "nouvelle", False):
        out("(--nouvelle : création d'une nouvelle sauvegarde confirmée)")
        return
    if not (sys.stdin and sys.stdin.isatty()):
        sys.exit("Nouvelle sauvegarde non confirmée (ajoute --nouvelle si c'est voulu). Rien n'a été fait.")
    if inp("Pour créer une NOUVELLE sauvegarde dans ce dossier, tape NOUVELLE : ").strip() != "NOUVELLE":
        sys.exit("Abandon : rien n'a été fait.")


def cmd_copier(args, db, out=print, inp=None):
    lib = phototheque(db, args.phototheque)
    cible = S.chemin_saisi(args.dossier)
    sid = valider_cible(db, lib, cible)
    if not sid:
        confirmer_nouvelle(db, cible, args, out, inp)
    compte, raison = evaluer(lib, cible)
    boot = S.boot_id()
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    ancien = db.execute("SELECT cible FROM sauvegardes WHERE id=?", (sid,)).fetchone() if sid else None
    if ancien:
        lieu, autre = _emplacement(db, sid, ancien[0], cible)
        if lieu == "copie":
            sys.exit(f"{cible} est une COPIE de la sauvegarde {autre} (même marqueur). Mets à jour la vraie. Pour garder "
                     "plutôt celle-ci, débranche d'abord le disque de l'autre. Rien n'a été fait.")
        if lieu == "deplacee":
            # rien ne dit que CE dossier contient ce qui a été relu ailleurs : ses preuves sont à refaire
            db.execute("UPDATE sauvegarde_fichiers SET preuve=NULL, verifie_le=NULL, boot_copie=?, "
                       "etat=CASE etat WHEN 'verifie' THEN 'copie' ELSE etat END WHERE sauvegarde=?", (boot, sid))
            db.execute("UPDATE sauvegardes SET verif_complete=0, preuve=NULL WHERE id=?", (sid,))
            db.commit()
            out("Cette sauvegarde a changé de place (ou de disque) : ses vérifications passées ne comptent plus, elle est "
                "à prouver de nouveau.")
    known = {}
    if sid:
        known = {os.path.normcase(r[0]): r for r in db.execute(
            "SELECT rel, taille, mtime_src, sha, etat, preuve, verifie_le FROM sauvegarde_fichiers WHERE sauvegarde=?",
            (sid,))}

    # 1. que faut-il copier ? (estimation pour l'espace libre, sans rien écrire)
    walk_errors = []
    entries = list(_walk(lib, walk_errors))
    need, todo_n = 0, 0
    for relp, full in entries:
        try:
            st = os.stat(full)
        except OSError:
            continue
        r = known.get(os.path.normcase(os.path.join(MIROIR, relp)))
        if args.complet or not r or r[4] not in OK_STATES or r[1] != st.st_size or r[2] != st.st_mtime:
            need += st.st_size
            todo_n += 1
    free = shutil.disk_usage(S._existing(cible)).free
    if free < need + 2**30:
        sys.exit(f"Espace insuffisant sur le disque de la sauvegarde : {free / 2**30:.1f} Go libres pour "
                 f"{need / 2**30:.1f} Go à copier (+ 1 Go de marge). Rien n'a été fait.")

    # 2. dossier et marqueur
    created = False
    if not sid:
        sid = uuid.uuid4().hex[:12]
        base_id = (db.execute("SELECT valeur FROM meta WHERE cle='base_id'").fetchone() or [""])[0]
        os.makedirs(cible, exist_ok=True)
        poser_marqueur(cible, sid, base_id)
        created = True
    row = db.execute("SELECT id FROM sauvegardes WHERE id=?", (sid,)).fetchone()
    if not row:
        db.execute("INSERT INTO sauvegardes (id, cible, phototheque, cree) VALUES (?,?,?,?)", (sid, cible, lib, _now()))
    db.execute("UPDATE sauvegardes SET cible=?, phototheque=?, compte=?, raison=? WHERE id=?",
               (cible, lib, int(compte), raison or None, sid))
    _noter_disque(db, sid, cible)
    try:
        V.record(db, [cible])                            # disque de la sauvegarde : retrouvé s'il change de lettre
    except Exception:                                    # noqa: BLE001 — suivi = confort
        pass
    S.bump(db, "sauvegarde")
    db.commit()

    # temporaires d'une copie interrompue (les nôtres, jamais placés : jamais la seule copie)
    stale = 0
    for dp, dns, fns in os.walk(S.long_path(cible)):
        dns[:] = [d for d in dns if _est_lien(os.path.join(dp, d)) is False]   # jamais à travers une jonction
        for f in fns:
            if TMP_RE.search(f):
                try:
                    os.unlink(os.path.join(dp, f))
                    stale += 1
                except OSError:
                    pass

    out(("Nouvelle sauvegarde" if created else "Mise à jour de la sauvegarde") +
        f" : {len(entries)} fichiers dans la photothèque, {todo_n} à examiner ou copier ({need / 2**30:.1f} Go).")
    from .inventaire import Progress
    prog = Progress("sauvegarde", total=todo_n, total_bytes=need or None)
    c = {"copies": 0, "deja": 0, "versions": 0, "alterees": 0, "erreurs": len(walk_errors), "changees": 0}
    errs = ["lien ou jonction dans la photothèque : non suivi, non sauvegardé (remplace-le par un vrai dossier)"
            if isinstance(e, LienNonSuivi) else f"dossier illisible ({type(e).__name__})" for e in walk_errors]
    shas_P = set()
    seen = set()
    interrupted = False

    def taken(rel):
        return db.execute("SELECT 1 FROM sauvegarde_fichiers WHERE sauvegarde=? AND rel=?", (sid, rel)).fetchone() \
            is not None

    def invalider(r):
        """Écriture anticipée : AVANT de toucher au fichier d'une ligne, sa preuve est retirée et validée.
        Une coupure brutale ne peut donc jamais laisser une preuve sur un fichier qui a changé."""
        if r and (r[5] is not None or r[4] in ("verifie", "copie")):
            db.execute("UPDATE sauvegarde_fichiers SET etat='a_refaire', preuve=NULL, verifie_le=NULL "
                       "WHERE sauvegarde=? AND rel=?", (sid, r[0]))
            db.commit()

    try:
        for i, (relp, full) in enumerate(entries):
            rel = os.path.join(MIROIR, relp)
            seen.add(os.path.normcase(rel))
            dst = os.path.join(cible, rel)
            try:
                st = os.stat(full)
                r = known.get(os.path.normcase(rel))
                key = r[0] if r else rel                                # casse déjà enregistrée (NTFS)
                fresh = (not args.complet and r and r[4] in OK_STATES
                         and r[1] == st.st_size and r[2] == st.st_mtime)
                if fresh and os.path.isfile(S.long_path(dst)) and os.path.getsize(S.long_path(dst)) == st.st_size:
                    c["deja"] += 1
                    shas_P.add(r[3])
                    continue
                prog.update(1, st.st_size)
                if os.path.lexists(S.long_path(dst)):
                    if not os.path.isfile(S.long_path(dst)):
                        raise OSError("un dossier porte déjà ce nom dans la sauvegarde")
                    sha_src = sha_file(full)
                    try:
                        sha_dst = sha_file(dst)
                    except OSError:                                    # copie illisible : mise de côté, sans lire
                        invalider(r)
                        new = mettre_de_cote(cible, key, stamp, "_illisible", taken)
                        if r:
                            _rename_row(db, sid, key, new, "illisible")
                        db.commit()
                        c["alterees"] += 1
                        sha_dst = None
                    if sha_dst is not None and sha_dst == sha_src:     # même contenu (date seule changée, reprise…)
                        if r and r[3] == sha_src and r[4] in OK_STATES:
                            db.execute("UPDATE sauvegarde_fichiers SET taille=?, mtime_src=? WHERE sauvegarde=? AND rel=?",
                                       (st.st_size, st.st_mtime, sid, key))
                        else:
                            _upsert(db, sid, key, st.st_size, st.st_mtime, sha_src, boot)
                        db.commit()
                        c["deja"] += 1
                        shas_P.add(sha_src)
                        continue
                    if sha_dst is not None:
                        invalider(r)
                        if r and (r[4] == "alteree" or sha_dst != r[3]):    # la copie a été abîmée
                            new = mettre_de_cote(cible, key, stamp, "_alteree", taken)
                            _rename_row(db, sid, key, new, "alteree")
                            c["alterees"] += 1
                        else:                                          # photo modifiée : l'ancienne est gardée
                            new = mettre_de_cote(cible, key, stamp, "", taken)
                            if r:                   # contenu relu à l'instant = r.sha ; un renommage ne réécrit
                                _rename_row(db, sid, key, new, "ancienne")    # pas les données : la preuve suit
                                if r[5] is not None:
                                    db.execute("UPDATE sauvegarde_fichiers SET preuve=?, verifie_le=? WHERE "
                                               "sauvegarde=? AND rel=?", (r[5], r[6], sid, new))
                            else:
                                _upsert(db, sid, new, os.path.getsize(S.long_path(os.path.join(cible, new))), None,
                                        sha_dst, boot, "ancienne")
                            c["versions"] += 1
                        db.commit()
                else:
                    invalider(r)
                sha, st = copier(full, dst)
                _upsert(db, sid, key, st.st_size, st.st_mtime, sha, boot)
                shas_P.add(sha)
                c["copies"] += 1
            except Change:
                c["changees"] += 1
                errs.append(relp)
            except (OSError, sqlite3.Error) as e:
                c["erreurs"] += 1
                errs.append(f"{relp} ({type(e).__name__})")
            if i % 200 == 0:
                db.commit()
    except KeyboardInterrupt:
        interrupted = True
    db.commit()
    prog.done()

    missing_P = 0
    if not interrupted:
        gone = [k for k, r in known.items() if r[0].startswith(MIROIR + os.sep) and k not in seen]
        missing_P = len(gone)
    complete = not interrupted and not c["erreurs"] and not c["changees"]
    db.execute("""UPDATE sauvegardes SET derniere_copie=?, epoque_copie=?, copie_complete=? WHERE id=?""",
               (_now(), S.epoque(db), int(complete), sid))
    db.commit()

    # 3. base et règles (copie cohérente, jamais écrasée)
    if not interrupted:
        try:
            d = os.path.join(cible, BASES)
            os.makedirs(d, exist_ok=True)
            final = os.path.join(d, f"inventaire_{stamp}.db")
            tmp = f"{final}.{uuid.uuid4().hex[:8]}{TMP_SUFFIX}"
            dst_db = _S_.connecter(tmp)
            db.backup(dst_db)
            dst_db.close()
            S.deplacer_sans_ecraser(tmp, final)
            if os.path.isfile(P.REGLES):
                shutil.copy2(P.REGLES, os.path.join(d, f"regles_{stamp}.toml"))
        except (OSError, sqlite3.Error) as e:
            out(f"⚠ Copie de la base dans la sauvegarde impossible ({type(e).__name__}) : les photos, elles, sont copiées.")

    # 4. bilan
    out(f"=== Sauvegarde {cible} ===")
    out(f"  copiés maintenant             {c['copies']}")
    out(f"  déjà présents, identiques     {c['deja']}")
    if c["versions"]:
        out(f"  anciennes versions gardées    {c['versions']}   (photos modifiées depuis : l'ancienne est dans {VERSIONS})\n"
            f"      Si tu ne les as pas modifiées toi-même, elles sont peut-être ABÎMÉES : « {P.CMD} controle --complet{OPT} »")
    if c["alterees"]:
        out(f"  copies abîmées mises de côté  {c['alterees']}   (recopiées depuis la photothèque)")
    if missing_P:
        out(f"  plus dans la photothèque      {missing_P}   (gardés dans la sauvegarde : elle n'efface jamais rien)")
    if stale:
        out(f"  temporaires retirés           {stale}   (d'une copie interrompue ; jamais des photos complètes)")
    if c["erreurs"] or c["changees"]:
        out(f"  ⚠ NON copiés                  {c['erreurs'] + c['changees']}"
            + (f"   ({c['changees']} modifiés pendant la copie)" if c["changees"] else ""))
        if args.exemples:
            for e in errs[:10]:
                out(f"      {e}")
        else:
            out("      (--exemples pour voir les 10 premiers)")
    liens = sum(isinstance(e, LienNonSuivi) for e in walk_errors)
    if liens:
        out(f"  ⚠ {liens} lien(s) ou jonction(s) dans la photothèque : jamais suivis, leur contenu n'est PAS sauvegardé.\n"
            "    Remplace-les par de vrais dossiers (ou retire-les) ; la sauvegarde restera incomplète d'ici là.")
    if interrupted:
        out("⚠ Interrompue : relance la même commande, elle reprend où elle en était (rien n'est recopié en double).")
    if complete:
        _alerte_confies(db, lib, shas_P, out)
    if compte:
        out("Cette sauvegarde est sur un autre disque physique : elle pourra compter pour le ménage, une fois PROUVÉE.")
    else:
        out(f"⚠ Cette sauvegarde est faite, mais NE COMPTE PAS pour le ménage : {raison}.")
    if interrupted:
        sys.exit(130)
    out("Pour la prouver : redémarre Windows (« Redémarrer », pas « Arrêter »), OU débranche puis rebranche ce disque\n"
        f"quand la commande te le demandera, puis : {P.CMD} sauvegarde --verifier \"{cible}\"{OPT}")


def _alerte_confies(db, lib, shas_P, out):
    try:
        conf = S.confies(db, lib)
    except S.RegistreIllisible as e:
        out(f"⚠ Registre des contenus confiés illisible ({e}) : vérifie le disque de la photothèque.")
        return
    manque = conf - shas_P
    if manque:
        out(f"⚠ {len(manque)} photo(s) dont l'original a été mis à l'écart MANQUENT dans la photothèque. Ne supprime "
            "rien ; elles sont encore dans la quarantaine et/ou une sauvegarde précédente (LISEZMOI, « Ménage »).")


# ----------------------------------------------------------------------------- vérification

def attendre_debranchement(cible, out=print, inp=input, poll=1.0, timeout=600, ls_fn=None):
    """Observe le débranchement PUIS le rebranchement du disque de la sauvegarde. Renvoie le nouveau
    chemin de la sauvegarde (la lettre peut changer), ou None si non observé."""
    ls_fn = ls_fn or V.letters
    m, v = V.volume_of(cible, V.mounts(ls_fn()))
    if not v:
        out("Le disque de la sauvegarde n'est pas identifiable (numéro de série) : débranchement impossible à "
            "observer. Redémarre Windows à la place.")
        return None
    serial, rel = v["serial"], os.path.relpath(cible, m)
    out(f"Débranche maintenant le disque « {v.get('label') or serial} » ({m}) — retire-le proprement "
        "(icône « Retirer le périphérique ») — puis attends le message suivant.\n"
        "Si Windows refuse (« périphérique en cours d'utilisation ») : ferme les fenêtres ouvertes sur ce disque et "
        "réessaie ; sinon, Ctrl+C ici (rien n'est modifié) et redémarre Windows à la place.")
    t0 = time.time()
    while any(x and x["serial"] == serial for x in ls_fn().values()):
        if time.time() - t0 > timeout:
            out("Disque toujours branché après 10 minutes : abandon (rien n'a été modifié).")
            return None
        time.sleep(poll)
    out("Disque débranché. Rebranche-le maintenant.")
    t0 = time.time()
    while True:
        here = [mm for mm, x in ls_fn().items() if x and x["serial"] == serial]
        if here:
            new = os.path.join(here[0], rel)
            for _ in range(30):                                    # le temps que Windows le monte
                if os.path.isfile(os.path.join(new, S.MARQUEUR_SAUVEGARDE)):
                    out(f"Disque rebranché ({here[0]}).")
                    return new
                time.sleep(poll)
            out("Disque revenu, mais la sauvegarde n'y est pas retrouvée : abandon.")
            return None
        if time.time() - t0 > timeout:
            out("Disque non rebranché après 10 minutes : abandon (rien n'a été modifié).")
            return None
        time.sleep(poll)


def _pas_a_jour(db, sid, lib):
    """(fichiers de la photothèque ABSENTS de cette sauvegarde ou changés depuis la dernière copie, dossiers illisibles
    ou liens) : ce qu'une relecture du seul contenu de la sauvegarde ne peut pas voir."""
    lignes = {os.path.normcase(r[0]): r for r in db.execute(
        "SELECT rel, taille, mtime_src, etat FROM sauvegarde_fichiers WHERE sauvegarde=?", (sid,))}
    n, errs = 0, []
    for relp, full in _walk(lib, errs):
        r = lignes.get(os.path.normcase(os.path.join(MIROIR, relp)))
        try:
            st = os.stat(full)
        except OSError:
            n += 1
            continue
        if not r or r[3] == "a_refaire" or r[1] != st.st_size or r[2] != st.st_mtime:
            n += 1
    return n, len(errs)


def cmd_verifier(args, db, out=print, inp=input, debrancher=attendre_debranchement):
    cible = S.chemin_saisi(args.dossier)
    m = lire_marqueur(cible)
    if not m:
        sys.exit(f"{cible} n'est pas une sauvegarde TriPhotos (marqueur {S.MARQUEUR_SAUVEGARDE} absent). "
                 "Rien n'a été fait.")
    sid = m["sauvegarde"]
    row = db.execute("SELECT phototheque, cible, copie_complete FROM sauvegardes WHERE id=?", (sid,)).fetchone()
    if not row:
        sys.exit("Cette sauvegarde est inconnue de cette base (autre base, ou base restaurée plus ancienne) : relance "
                 f"d'abord « {P.CMD} sauvegarde \"{cible}\"{OPT} », qui la reprend. Rien n'a été fait.")
    lieu, autre = _emplacement(db, sid, row[1], cible)
    if lieu == "copie":
        sys.exit(f"{cible} est une COPIE de la sauvegarde {autre} (même marqueur) : la relire ne prouverait rien "
                 "sur l'autre. Rien n'a été vérifié. Vérifie l'autre ; ou, pour garder plutôt celle-ci, débranche le "
                 f"disque de l'autre puis lance « {P.CMD} sauvegarde \"{cible}\"{OPT} ».")
    if lieu == "deplacee":
        sys.exit(f"{cible} n'est pas là où cette base connaît la sauvegarde ({row[1]}), et celle-ci n'est pas branchée. "
                 "Rien n'a été vérifié. Si tu l'as déplacée ou recopiée sur un autre disque, lance d'abord "
                 f"« {P.CMD} sauvegarde \"{cible}\"{OPT} » ; sinon, branche la vraie.")
    if _disque(cible)[0]:
        _noter_disque(db, sid, cible)
    lib = row[0]
    # un dossier vide recréé au même endroit n'est pas la photothèque : son absence de photos ne prouve rien
    lib_la = bool(lib) and os.path.isdir(lib) and S.is_marked_P(lib)

    def reste(rel):
        """Gardé en plus de la photothèque (ancienne version, ou fichier qui n'y est plus) : aucune copie à refaire."""
        return rel.startswith(VERSIONS + os.sep) or (
            lib_la and rel.startswith(MIROIR + os.sep)
            and not os.path.lexists(S.long_path(os.path.join(lib, rel.split(os.sep, 1)[1]))))
    rows = db.execute("""SELECT rel, taille, sha, boot_copie, etat, preuve FROM sauvegarde_fichiers WHERE sauvegarde=?
                         ORDER BY rel""", (sid,)).fetchall()
    # copies abîmées déjà mises de côté (remplacées par une bonne copie) : plus rien à prouver
    # (reconnues à leur dossier : une ancienne version qui s'abîme SUR PLACE reste signalée à chaque vérification)
    rows = [r for r in rows if not (r[4] in ("alteree", "illisible") and r[0].startswith(VERSIONS + os.sep)
                                    and r[0].split(os.sep)[1].endswith(("_alteree", "_illisible")))]
    if args.nouveaux:
        rows = [r for r in rows if r[5] is None]
    boot = S.boot_id()
    meme = [r for r in rows if S.meme_demarrage(r[3], boot)]
    preuve = "redemarrage"
    if meme:
        if boot is None:
            out("Le numéro de démarrage de Windows n'est pas lisible ici : un redémarrage ne peut pas être constaté. "
                "Seul un débranchement observé du disque prouve la sauvegarde.")
        elif boot.startswith("u:"):
            out("Windows n'a pas fait un démarrage complet (« démarrage rapide » après « Arrêter », ou sortie de veille "
                "prolongée) : la mémoire a pu survivre. Utilise « Redémarrer » (pas « Arrêter »), ou le débranchement.")
        else:
            out(f"{len(meme)} fichier(s) ont été copiés depuis le dernier démarrage de Windows : les relire maintenant "
                "pourrait lire la mémoire au lieu du disque.")
        if not args.debrancher and not (sys.stdin.isatty() and inp(
                "Débrancher puis rebrancher le disque maintenant ? [o/N] ").strip().lower() in ("o", "oui")):
            out("Ils seront relus, mais pas comptés comme prouvés. Pour les prouver : redémarre Windows, ou relance "
                "avec --debrancher.")
            preuve_meme = None
        else:
            try:
                new = debrancher(cible, out=out)
            except KeyboardInterrupt:
                sys.exit("\nArrêté : rien n'a été vérifié ni modifié. Redémarre Windows (« Redémarrer »), puis relance "
                         "la vérification.")
            if not new:
                sys.exit("Débranchement non observé : rien n'a été vérifié. Relance quand tu veux.")
            if (lire_marqueur(new) or {}).get("sauvegarde") != sid:
                sys.exit("Après rebranchement, ce n'est plus la même sauvegarde à cet endroit : arrêt. Rien n'a été vérifié.")
            cible = new
            preuve, preuve_meme = "debranchement", "debranchement"
            db.execute("UPDATE sauvegardes SET cible=? WHERE id=?", (cible, sid))
            db.commit()
    else:
        preuve_meme = None

    from .inventaire import Progress
    total = sum(r[1] or 0 for r in rows)
    prog = Progress("vérification", total=len(rows), total_bytes=total or None)
    c = {"ok": 0, "non_prouves": 0, "alteres": 0, "manquants": 0, "versions_manquantes": 0, "restes_abimes": 0,
         "restes_manquants": 0}
    sortis = sum(1 for r in rows if r[0].startswith(MIROIR + os.sep) and reste(r[0]))
    marker = os.path.join(cible, S.MARQUEUR_SAUVEGARDE)
    bad = []
    now = _now()
    try:
        for i, (rel, taille, sha, bc, etat, _pv) in enumerate(rows):
            prog.update(1, taille or 0)
            p = os.path.join(cible, rel)
            try:
                got = sha_file(p)
            except OSError as e:
                if not os.path.isfile(marker):
                    db.commit()
                    sys.exit("Le disque de la sauvegarde a disparu pendant la vérification : arrêt (rien n'est noté "
                             "« manquant »). Rebranche-le et relance.")
                etat_err = "manquant" if isinstance(e, FileNotFoundError) else "illisible"
                db.execute("UPDATE sauvegarde_fichiers SET etat=?, verifie_le=NULL, preuve=NULL "
                           "WHERE sauvegarde=? AND rel=?", (etat_err, sid, rel))
                if rel.startswith(VERSIONS + os.sep):
                    # effacée à la main : permis ; illisible : le disque faiblit peut-être
                    c["versions_manquantes" if etat_err == "manquant" else "restes_abimes"] += 1
                elif reste(rel):
                    c["restes_manquants"] += 1
                else:
                    c["manquants"] += 1
                bad.append(f"{rel} ({etat_err})")
                continue
            if got != sha:
                c["restes_abimes" if reste(rel) else "alteres"] += 1
                bad.append(f"{rel} (contenu différent)")
                db.execute("UPDATE sauvegarde_fichiers SET etat='alteree', verifie_le=NULL, preuve=NULL "
                           "WHERE sauvegarde=? AND rel=?", (sid, rel))
                continue
            pr = preuve_meme if S.meme_demarrage(bc, boot) else preuve
            if pr is None:
                c["non_prouves"] += 1
                continue
            c["ok"] += 1
            new_etat = "ancienne" if rel.startswith(VERSIONS + os.sep) else "verifie"
            db.execute("UPDATE sauvegarde_fichiers SET etat=?, verifie_le=?, preuve=? WHERE sauvegarde=? AND rel=?",
                       (new_etat, now, pr, sid, rel))
            if i % 500 == 0:
                db.commit()
    except KeyboardInterrupt:
        db.commit()
        prog.done()
        sys.exit("Interrompue : ce qui a été relu est noté ; relance (avec --nouveaux pour ne relire que le reste).")
    db.commit()
    prog.done()

    inconnus = 0
    known = {os.path.normcase(r[0]) for r in db.execute("SELECT rel FROM sauvegarde_fichiers WHERE sauvegarde=?", (sid,))}
    adoptees = 0
    for top in (MIROIR, VERSIONS):
        if os.path.isdir(os.path.join(cible, top)):
            for relp, full in _walk(os.path.join(cible, top)):
                rel = os.path.join(top, relp)
                if os.path.normcase(rel) in known:
                    continue
                if top == VERSIONS:
                    # ancienne version rangée juste avant une coupure, sans sa ligne : reprise SANS preuve
                    # (empreinte lue maintenant ; prouvée à la prochaine vérification après redémarrage)
                    try:
                        _upsert(db, sid, rel, os.path.getsize(full), None, sha_file(full), boot, "ancienne")
                        adoptees += 1
                    except OSError:
                        inconnus += 1
                else:
                    inconnus += 1
    db.commit()

    compte, raison = evaluer(lib, cible) if lib_la else (False, "photothèque introuvable")
    pas_a_jour, non_lus = _pas_a_jour(db, sid, lib) if lib_la else (0, 0)
    incomplete = bool(pas_a_jour or non_lus) or not row[2]
    reserve = c["restes_abimes"] + c["restes_manquants"]
    complete = lib_la and not incomplete and not args.nouveaux and not (
        c["alteres"] or c["manquants"] or c["non_prouves"] or reserve)
    db.execute("UPDATE sauvegardes SET verifiee_le=?, preuve=?, verif_complete=?, compte=?, raison=? WHERE id=?",
               (now, preuve, int(complete), int(compte), raison or None, sid))
    S.bump(db, "sauvegarde")
    db.commit()

    out(f"=== Vérification de la sauvegarde {cible} : {len(rows)} fichiers ===")
    out(f"  relus depuis le disque, identiques   {c['ok']}")
    if c["non_prouves"]:
        out(f"  identiques mais pas encore prouvés    {c['non_prouves']}   (copiés depuis le dernier démarrage)")
    if c["alteres"]:
        out(f"  ⚠ ABÎMÉS (contenu différent)          {c['alteres']}")
    if c["manquants"]:
        out(f"  ⚠ MANQUANTS ou illisibles             {c['manquants']}")
    if c["versions_manquantes"]:
        out(f"  ⚠ anciennes versions disparues         {c['versions_manquantes']}   (supprimées à la main ? leur "
            "contenu n'est plus compté comme sauvegardé)")
    if c["restes_abimes"]:
        out(f"  ⚠ anciens fichiers ABÎMÉS ou illisibles {c['restes_abimes']}   (gardés en plus : anciennes versions, ou "
            "photos sorties de la photothèque ;\n      leur contenu n'est plus compté comme sauvegardé, et rien ne peut le "
            "refaire d'ici)")
    if c["restes_manquants"]:
        out(f"  ⚠ MANQUANTS DES DEUX CÔTÉS            {c['restes_manquants']}   (ni dans la photothèque, ni lisibles dans "
            "la sauvegarde)")
    if sortis:
        out(f"  plus dans la photothèque             {sortis}   (la sauvegarde n'efface jamais rien ; si tu n'as pas "
            "retiré\n      ces photos toi-même, elles manquent dans ta photothèque)")
    if adoptees:
        out(f"  anciennes versions reprises           {adoptees}   (rangées juste avant une coupure ; à prouver "
            "à la prochaine vérification)")
    if inconnus:
        out(f"  fichiers ajoutés à la main            {inconnus}   (ignorés ; ne mets rien dans ce dossier)")
    if bad and args.exemples:
        for b in bad[:10]:
            out(f"      {b}")
    elif bad:
        out("      (--exemples pour voir les 10 premiers)")
    if c["alteres"] or c["manquants"]:
        out(f"VERDICT : sauvegarde ABÎMÉE. Relance « {P.CMD} sauvegarde \"{cible}\"{OPT} » : elle recopie ce qui manque et "
            "range les copies abîmées dans _versions (rien n'est effacé). Puis vérifie le disque (il faiblit ?).")
    elif incomplete and non_lus and not pas_a_jour:
        out(f"VERDICT : sauvegarde INCOMPLÈTE. {non_lus} dossier(s) ou lien(s) de la photothèque n'ont pas pu être "
            "sauvegardés : remplace\n  les liens et jonctions par de vrais dossiers (ou retire-les), puis relance "
            f"« {P.CMD} sauvegarde \"{cible}\"{OPT} ».")
    elif incomplete:
        out("VERDICT : sauvegarde INCOMPLÈTE. Ce qu'elle contient est intact, mais "
            + (f"{pas_a_jour} fichier(s) de la photothèque n'y sont pas, ou ont changé depuis" if pas_a_jour
               else "sa dernière copie n'est pas allée au bout")
            + f" :\n  relance « {P.CMD} sauvegarde \"{cible}\"{OPT} », puis la vérification.")
    elif c["non_prouves"]:
        out("VERDICT : contenu identique, mais pas encore PROUVÉ pour tout (voir ci-dessus).")
    elif reserve:
        out("VERDICT : AVEC RÉSERVE. " + ("Tout ce que contient ta photothèque aujourd'hui est dans la sauvegarde et a été "
                                         "relu" if lib_la and not args.nouveaux else "Le reste a été relu")
            + f", mais {reserve} ancien(s) fichier(s)\n  sont abîmés ou ont disparu (voir ci-dessus). Si tu n'as pas retiré "
            "ces photos toi-même, ne vide aucune source et lance\n  "
            f"« {P.CMD} controle --complet{OPT} ». Vérifie aussi le disque de la sauvegarde (il faiblit ?).")
    elif args.nouveaux:
        out("VERDICT : les nouveaux fichiers sont prouvés.")
    elif not lib_la:
        out("VERDICT : ce que contient la sauvegarde est PROUVÉ, mais la photothèque n'est pas branchée (ou n'a plus son "
            "marqueur) : impossible de dire si tout y est.")
    else:
        out("VERDICT : sauvegarde PROUVÉE (tout a été relu depuis le disque).")
    if not compte:
        out(f"⚠ Elle NE COMPTE PAS pour le ménage : {raison}.")


# ----------------------------------------------------------------------------- état

def couverture(db, sha, sid=None):
    """Lignes de sauvegarde PROUVÉES qui contiennent ce contenu (pour le ménage)."""
    q = """SELECT f.sauvegarde, f.rel, s.cible, s.phototheque FROM sauvegarde_fichiers f
           JOIN sauvegardes s ON s.id=f.sauvegarde
           WHERE f.sha=? AND f.etat IN ('verifie','ancienne') AND f.preuve IS NOT NULL"""
    return db.execute(q + (" AND f.sauvegarde=?" if sid else ""), (sha, sid) if sid else (sha,)).fetchall()


def cmd_etat(args, db, out=print):
    rows = db.execute("SELECT * FROM sauvegardes ORDER BY cree").fetchall()
    if not rows:
        out(f"Aucune sauvegarde. Pour en créer une : {P.CMD} sauvegarde <dossier sur un AUTRE disque>")
        return
    for r in rows:
        n = dict(db.execute("SELECT etat, COUNT(*) FROM sauvegarde_fichiers WHERE sauvegarde=? GROUP BY etat",
                            (r["id"],)).fetchall())
        here = os.path.isfile(os.path.join(r["cible"], S.MARQUEUR_SAUVEGARDE))
        out(f"--- {r['cible']}" + ("" if here else "   (introuvable : disque débranché ou changé de lettre)"))
        out(f"  dernière copie : {r['derniere_copie'] or '-'}" + ("" if r["copie_complete"] else "  (incomplète)"))
        out(f"  dernière vérification : {r['verifiee_le'] or 'jamais'}"
            + (f" ({r['preuve']})" if r["preuve"] else "") + ("" if r["verif_complete"] else "  (tout n'est pas prouvé)"))
        out("  fichiers : " + ", ".join(f"{k} {v}" for k, v in sorted(n.items())))
        if here and r["phototheque"] and os.path.isdir(r["phototheque"]):
            compte, raison = evaluer(r["phototheque"], r["cible"])
        else:
            compte, raison = bool(r["compte"]), r["raison"] or "à revérifier (disque absent)"
        out("  compte pour le ménage : " + ("oui (si prouvée)" if compte else f"NON — {raison}"))


# ----------------------------------------------------------------------------- main

@_S_.ferme_bases
def main(argv=None):
    from . import inventaire as I
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="trier.py sauvegarde", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dossier", nargs="?", help="dossier de la sauvegarde, sur un AUTRE disque que la photothèque")
    ap.add_argument("--verifier", action="store_true", help="relire toute la sauvegarde depuis le disque")
    ap.add_argument("--nouveaux", action="store_true", help="avec --verifier : seulement ce qui n'est pas encore prouvé")
    ap.add_argument("--nouvelle", action="store_true",
                    help="créer une NOUVELLE sauvegarde même si la base en connaît déjà une (sans question)")
    ap.add_argument("--complet", action="store_true",
                    help="relire toute la photothèque (ne pas se fier à taille + date pour sauter les fichiers)")
    ap.add_argument("--debrancher", action="store_true", help="avec --verifier : observer un débranchement du disque")
    ap.add_argument("--phototheque", help="si la base a plusieurs photothèques réelles")
    ap.add_argument("--exemples", action="store_true", help="montrer jusqu'à 10 noms de fichiers en cas de problème")
    ap.add_argument("--db", default=P.DB)
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    from . import journal as _J_
    _J_.demarrer("sauvegarde", getattr(args, "db", None), argv)
    global OPT
    OPT = P.opt_db(args.db)
    with S.Verrou(args.db):
        db = I.open_db(args.db, create=False)
        schema(db)
        if not args.dossier:
            if args.verifier:
                sys.exit("Précise le dossier de la sauvegarde à vérifier.")
            return cmd_etat(args, db)
        if args.verifier:
            return cmd_verifier(args, db)
        return cmd_copier(args, db)
