"""Suivi des disques par NUMÉRO DE SÉRIE de volume.

Un disque externe peut être E: aujourd'hui et F: demain. Sans suivi, la base le croirait
« disparu » et le rescanner sous F: le compterait deux fois. Ici :

  - à chaque scan (et à chaque copie / application), on note le numéro de série du volume de
    chaque dossier utilisé, avec sa lettre du moment (table `volumes`) ;
  - à chaque ouverture de la base, on compare avec les lettres de lecteur du moment :
      * disque connu, branché sous une AUTRE lettre      -> chemins mis à jour (E:\\… -> F:\\…),
        mais SEULEMENT si un échantillon de fichiers connus est bien retrouvé au nouvel endroit
        (même taille, même date) ;
      * disque connu débranché, et sa lettre occupée par autre chose (autre disque, lecteur
        réseau, disque verrouillé…) -> ses chemins sont « mis de côté » (préfixe
        « [disque débranché …] ») pour ne jamais être confondus ; ils reviennent quand il est rebranché ;
      * même numéro sous deux lettres (disques clonés, lecteur virtuel) -> rien n'est touché.
  - aucune ligne n'est jamais écrasée : en cas de conflit, tout est annulé et un message l'explique.

Les lecteurs réseau et les lecteurs virtuels (subst) ne sont jamais suivis. Hors Windows, le suivi
est inactif, sauf pour les tests (variable d'environnement TRIPHOTOS_VOLUMES).
"""
import os
import json
import sqlite3
from datetime import datetime
from . import socle as _S_

FAKE_ENV = "TRIPHOTOS_VOLUMES"     # tests : {"<dossier>": {"serial": "..." | null, "label": "..."}}
PARK = "[disque débranché {serial}]"
SAMPLE = 30                        # fichiers vérifiés avant de déplacer les chemins d'un disque

SCHEMA = """
CREATE TABLE IF NOT EXISTS volumes (
    serial TEXT PRIMARY KEY,   -- numéro de série du volume (8 chiffres hexadécimaux sous Windows)
    mount  TEXT NOT NULL,      -- lettre (E:\\) au dernier passage, ou « [disque débranché …] »
    label  TEXT,               -- nom du disque, pour les messages
    seen   TEXT
);
"""


class Conflict(Exception):
    pass


def _sep_end(p):
    return p.rstrip("\\/") + os.sep


def _key(p):
    return os.path.normcase(_sep_end(p))


def park_name(serial):
    return PARK.format(serial=serial) + os.sep


def is_parked(path):
    return bool(path) and path.startswith("[disque débranché ")


# ----------------------------------------------------------------------------- lettres de lecteur

def _win_letters():
    """{« E:\\ » : {serial, label} ou None (lettre OCCUPÉE par un volume non identifiable)}.
    Les lettres libres et les lecteurs de cartes vides n'y figurent pas."""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetVolumeInformationW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD,
                                          ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(wintypes.DWORD),
                                          ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR, wintypes.DWORD]
    k32.QueryDosDeviceW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    old = k32.SetErrorMode(1)                     # pas de fenêtre « insérez un disque dans le lecteur »
    out = {}
    try:
        mask = k32.GetLogicalDrives()
        for i in range(26):
            if not (mask >> i) & 1:
                continue
            letter = f"{chr(65 + i)}:"
            root = letter + "\\"
            target = ctypes.create_unicode_buffer(1024)
            if k32.QueryDosDeviceW(letter, target, 1024) and target.value.startswith("\\??\\"):
                out[root] = None                          # lecteur virtuel (subst) : jamais suivi
                continue
            if k32.GetDriveTypeW(root) in (0, 1, 4):     # inconnu, sans racine, RÉSEAU : occupée, non suivie
                out[root] = None
                continue
            label = ctypes.create_unicode_buffer(261)
            fs = ctypes.create_unicode_buffer(261)
            serial = wintypes.DWORD()
            if not k32.GetVolumeInformationW(root, label, 261, ctypes.byref(serial), None, None, fs, 261):
                if ctypes.get_last_error() == 21:          # ERROR_NOT_READY : lecteur de cartes vide = libre
                    continue
                out[root] = None                          # BitLocker verrouillé, illisible… : occupée
                continue
            out[root] = {"serial": f"{serial.value:08X}", "label": label.value} if serial.value else None
    finally:
        k32.SetErrorMode(old)
    return out


def letters():
    """Toutes les lettres occupées : {racine : {serial, label} ou None si non identifiable}."""
    from . import socle
    fake = socle.simulation(FAKE_ENV)
    if fake:
        return {_sep_end(m): (v if v and v.get("serial") else None)
                for m, v in json.loads(fake).items() if os.path.isdir(m)}
    if not socle.windows_reel():
        return {}
    try:
        return _win_letters()
    except Exception:                                  # suivi = confort : jamais bloquant
        return {}


def mounts(ls=None):
    """{racine : {serial, label}} des volumes identifiés ET vus sous une seule lettre."""
    ls = letters() if ls is None else ls
    count = {}
    for v in ls.values():
        if v:
            count[v["serial"]] = count.get(v["serial"], 0) + 1
    return {m: v for m, v in ls.items() if v and count[v["serial"]] == 1}


def volume_of(path, ms):
    """(racine, info) du volume qui contient path, ou (None, None)."""
    if not path or is_parked(path) or path.startswith("android://"):
        return None, None
    k = _key(os.path.abspath(path))
    best = None
    for m in ms:
        if k.startswith(_key(m)) and (best is None or len(m) > len(best)):
            best = m
    return (best, ms[best]) if best else (None, None)


# ----------------------------------------------------------------------------- base

def _now():
    return datetime.now().isoformat(timespec="seconds")


def record(db, paths, ls=None):
    """Note le volume de chaque chemin (à appeler APRÈS suivre(), donc base déjà à jour).
    Un numéro visible sous plusieurs lettres (clone, lecteur virtuel) n'est jamais noté."""
    ms = mounts(ls)
    if not ms:
        return
    db.executescript(SCHEMA)
    for p in paths:
        m, v = volume_of(p, ms)
        if m:
            db.execute("INSERT OR REPLACE INTO volumes (serial, mount, label, seen) VALUES (?,?,?,?)",
                       (v["serial"], m, v.get("label") or "", _now()))
    db.commit()


def identifier(db, path, ls=None):
    """Le disque attendu porte-t-il bien ce chemin (règle 9) ? None si oui, sinon la raison (texte).
    Le numéro de série noté pour ce chemin doit être celui du volume vu à cette lettre. Sans numéro noté
    (ancienne base, système sans lettres), on se contente de l'existence du dossier."""
    if not path or is_parked(path):
        return "disque débranché"
    if not os.path.isdir(path):
        return "dossier introuvable (disque débranché ?)"
    try:
        db.executescript(SCHEMA)
        rows = db.execute("SELECT serial, mount FROM volumes").fetchall()
    except Exception:
        rows = []
    k = _key(os.path.abspath(path))
    attendu, best = None, None
    for serial, mount in rows:
        if mount and not is_parked(mount) and k.startswith(_key(mount)) and (best is None or len(mount) > len(best)):
            attendu, best = serial, mount
    if attendu is None:
        return None
    _m, v = volume_of(path, mounts(ls))
    if not v or v["serial"] != attendu:
        return f"un autre disque occupe cette lettre (attendu : n° {attendu})"
    return None


def _sample_ok(db, prefix_old, prefix_new, swap):
    """Des fichiers connus sous prefix_old sont-ils bien sous prefix_new (même taille, même date) ?
    True / False, ou None s'il n'y a rien à vérifier."""
    like = prefix_old.rstrip("\\/") + os.sep + "%"
    rows = db.execute("SELECT path, size, mtime FROM files WHERE path LIKE ? ORDER BY rowid LIMIT 5000",
                      (like,)).fetchall()
    rows = [r for r in rows if os.path.normcase(r[0]).startswith(_key(prefix_old))]
    if not rows:
        return None
    step = max(1, len(rows) // SAMPLE)
    picked = rows[::step][:SAMPLE]
    ok = 0
    for path, size, mtime in picked:
        try:
            st = os.stat(swap(path, prefix_old, prefix_new))
            ok += st.st_size == size and abs(st.st_mtime - mtime) <= 2      # 2 s : précision FAT/exFAT
        except OSError:
            pass
    return ok * 2 >= len(picked)                       # au moins la moitié (des fichiers ont pu être supprimés)


def _known_paths(db, tables):
    out = set()
    for (roots,) in db.execute("SELECT roots FROM runs"):
        out.update(r for r in json.loads(roots or "[]") if not r.startswith("android://"))
    return out


def remap_prefix(db, old, new, swap, tables, strict=False):
    """Remplace le préfixe old par new dans toutes les tables qui stockent des chemins.
    Ne valide PAS la transaction. strict : un chemin déjà pris lève Conflict (rien n'est écrasé) ;
    sinon (commande deplacer) l'ancienne ligne remplace celle du nouveau chemin.
    Renvoie (fichiers, copies du téléphone, sessions et journal de la photothèque)."""
    like = old.rstrip("\\/") + os.sep + "%"
    n = 0
    verb = "UPDATE" if strict else "UPDATE OR REPLACE"
    for r in db.execute("SELECT path, root, dir FROM files WHERE path LIKE ? OR root=?", (like, old)).fetchall():
        np_, nr, nd = swap(r[0], old, new), swap(r[1], old, new), swap(r[2], old, new)
        if np_ == r[0] and nr == r[1]:
            continue
        try:
            db.execute(f"{verb} files SET path=?, root=?, dir=? WHERE path=?", (np_, nr, nd, r[0]))
        except sqlite3.IntegrityError:
            raise Conflict(np_)
        n += 1
    for rid, roots in db.execute("SELECT id, roots FROM runs").fetchall():
        nr = [swap(x, old, new) for x in json.loads(roots or "[]")]
        if json.dumps(nr) != roots:
            db.execute("UPDATE runs SET roots=? WHERE id=?", (json.dumps(nr), rid))
    n_copies = 0
    if "android_copies2" in tables:
        for src, ver, dest in db.execute("SELECT src, version, dest FROM android_copies2 WHERE dest LIKE ?",
                                         (like,)).fetchall():
            nd = swap(dest, old, new)
            if nd != dest:
                db.execute("UPDATE android_copies2 SET dest=? WHERE src=? AND version=?", (nd, src, ver))
                n_copies += 1
    n_lib = 0
    if "sessions" in tables:                           # photothèque (classer appliquer / annuler)
        for sid, rac in db.execute("SELECT id, racine FROM sessions").fetchall():
            nr = swap(rac, old, new)
            if nr != rac:
                db.execute("UPDATE sessions SET racine=? WHERE id=?", (nr, sid))
                n_lib += 1
    if "controles" in tables:                         # le dernier contrôle reste attaché à sa photothèque
        for rowid, rac in db.execute("SELECT rowid, racine FROM controles").fetchall():
            nr = swap(rac, old, new) if rac else rac
            if nr != rac:
                db.execute("UPDATE controles SET racine=? WHERE rowid=?", (nr, rowid))
    if "alias" in tables:                             # autres chemins d'un même fichier (liens durs)
        for p, r, c in db.execute("SELECT path, root, cible FROM alias").fetchall():
            neuf = (swap(p, old, new), swap(r, old, new), swap(c, old, new))
            if neuf != (p, r, c):
                db.execute("UPDATE OR REPLACE alias SET path=?, root=?, cible=? WHERE path=?", (*neuf, p))
    if "journal" in tables:
        for rowid, s, d in db.execute("SELECT rowid, src, dest FROM journal WHERE src LIKE ? OR dest LIKE ?",
                                      (like, like)).fetchall():
            ns, nd = swap(s, old, new), swap(d, old, new)
            if (ns, nd) != (s, d):
                db.execute("UPDATE journal SET src=?, dest=? WHERE rowid=?", (ns, nd, rowid))
                n_lib += 1
    return n, n_copies, n_lib


def suivre(db, swap, ls=None, out=print):
    """Met la base en accord avec les disques branchés. Renvoie le nombre de disques remis à jour."""
    ls = letters() if ls is None else ls
    if not ls:
        return 0
    ms = mounts(ls)
    db.executescript(SCHEMA)
    tables = {t for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    # Rattrapage (bases d'avant ce suivi) : une racine de scan connue est rattachée au disque
    # présent à sa lettre SEULEMENT si ses fichiers y sont bien (échantillon taille + date).
    for p in sorted(_known_paths(db, tables)):
        m, v = volume_of(p, ms)
        if not m or db.execute("SELECT 1 FROM volumes WHERE serial=? OR mount=?", (v["serial"], m)).fetchone():
            continue
        if _sample_ok(db, p, p, swap):
            db.execute("INSERT INTO volumes (serial, mount, label, seen) VALUES (?,?,?,?)",
                       (v["serial"], m, v.get("label") or "", _now()))
    db.commit()

    by_serial = {}
    for m, v in ls.items():
        if v:
            by_serial.setdefault(v["serial"], []).append(m)
    occupied = {_key(m): (v["serial"] if v else None) for m, v in ls.items()}
    moves, parks, notes = [], [], []
    for serial, mount, label in db.execute("SELECT serial, mount, label FROM volumes").fetchall():
        here = by_serial.get(serial, [])
        name = f"« {label} »" if label else "sans nom"
        if len(here) > 1:
            notes.append(f"⚠ Le disque {name} (n° {serial}) apparaît sous plusieurs lettres ({', '.join(here)}) : "
                         "disque cloné ou lecteur virtuel ? Ses chemins ne sont pas mis à jour ; n'en branche qu'un.")
            continue
        if here and _key(here[0]) != _key(mount):
            check = _sample_ok(db, mount, here[0], swap)
            if check is False:
                notes.append(f"⚠ Le disque {name} (n° {serial}) est sous {here[0]}, mais les fichiers connus n'y "
                             "sont pas retrouvés : chemins NON modifiés. Si c'est bien lui : "
                             f"« trier.py deplacer --ancien {mount} --nouveau {here[0]} ».")
                continue
            moves.append((serial, mount, here[0], name))
        elif not here and not is_parked(mount) and _key(mount) in occupied:
            parks.append((serial, mount, name))         # sa lettre est prise par autre chose
    for n in notes:
        out(n)
    if not moves and not parks:
        return 0

    out("Mise à jour de la base (disques changés de lettre)…")
    counts = {}
    try:
        # Deux phases (tout se met de côté, puis prend sa place) : un échange E: <-> F: ne mélange rien.
        for serial, mount, *_ in moves + parks:
            if not is_parked(mount):
                remap_prefix(db, mount, park_name(serial), swap, tables, strict=True)
        for serial, mount, new, name in moves:
            counts[serial] = remap_prefix(db, park_name(serial), new, swap, tables, strict=True)
            db.execute("UPDATE volumes SET mount=?, seen=? WHERE serial=?", (new, _now(), serial))
        for serial, mount, name in parks:
            db.execute("UPDATE volumes SET mount=? WHERE serial=?", (park_name(serial), serial))
        if "plan" in tables:
            db.execute("DELETE FROM plan")                  # chemins changés : le plan est à refaire
        from . import socle
        socle.schema(db)
        socle.bump(db, "inventaire")
        db.commit()
    except Conflict as e:
        db.rollback()
        out(f"⚠ Mise à jour des disques ANNULÉE (rien n'a changé) : le chemin {e} existe déjà dans la base. "
            "Utilise « trier.py deplacer » pour trancher.")
        return 0
    except BaseException:
        db.rollback()
        raise
    for serial, mount, new, name in moves:
        n, nc, _ = counts[serial]
        old = mount if not is_parked(mount) else "(débranché)"
        out(f"Disque {name} (n° {serial}) retrouvé sous {new} (avant : {old}) : base mise à jour "
            f"({n} fichiers" + (f", {nc} copies du téléphone" if nc else "") + "). Le plan est à refaire.")
    for serial, mount, name in parks:
        out(f"Disque {name} (n° {serial}) débranché, et {mount} est maintenant occupé par autre chose : ses "
            "fichiers sont mis de côté dans la base (rien n'est perdu) et reviendront quand il sera rebranché.")
    return len(moves) + len(parks)


def moved_library(db, racine):
    """Photothèque déjà commencée dont le disque a changé de lettre alors que regles.toml garde
    l'ancienne : son chemin actuel ; sinon None. Ne compare qu'avec les sessions CRÉÉES à cette racine."""
    if not racine or not db.execute("SELECT 1 FROM sqlite_master WHERE name='sessions'").fetchone():
        return None
    if "racine_origine" not in {r[1] for r in db.execute("PRAGMA table_info(sessions)")}:
        return None
    for (r,) in db.execute("""SELECT racine FROM sessions WHERE annulee IS NULL AND racine_origine IS NOT NULL
                              AND racine_origine=? COLLATE NOCASE AND racine<>racine_origine""", (racine,)):
        if not is_parked(r):
            return r
    return None


@_S_.ferme_bases
def main(argv=None):
    """trier.py disques : lettres de lecteur, numéros de série, et ce que la base en sait."""
    import argparse
    import sqlite3 as sq
    from . import chemins as P
    ap = argparse.ArgumentParser(prog="trier.py disques", description=main.__doc__)
    ap.add_argument("--db", default=P.DB)
    args = ap.parse_args(argv)
    from . import journal as _J_
    _J_.demarrer("disques", getattr(args, "db", None), argv)
    ls = letters()
    if not ls:
        print("Aucun disque identifiable (le suivi des disques ne fonctionne que sous Windows).")
        return
    ms = mounts(ls)
    print("--- Disques branchés ---")
    for m, v in sorted(ls.items()):
        if v is None:
            print(f"  {m:4s} (non suivi : lecteur réseau, virtuel ou illisible)")
        else:
            dup = "" if m in ms else "   ⚠ même numéro sous plusieurs lettres : non suivi"
            from . import socle
            dp = socle.disque_physique(m)
            phys = f"disque physique {dp}" if dp else "disque physique non identifiable"
            print(f"  {m:4s} n° {v['serial']}  « {v.get('label') or ''} »  ({phys}){dup}")
    from . import socle
    b = socle.boot_id()
    print(f"Numéro de démarrage de Windows : {b}" if b is not None else
          "Numéro de démarrage de Windows : illisible (une sauvegarde ne pourra être prouvée que par débranchement)")
    if os.path.isfile(args.db):
        import pathlib
        db = _S_.connecter(pathlib.Path(os.path.abspath(args.db)).as_uri() + "?mode=ro", uri=True)
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='volumes'").fetchone():
            print("--- Disques connus de la base ---")
            here = {v["serial"]: m for m, v in ms.items()}
            for serial, mount, label, seen in db.execute("SELECT serial, mount, label, seen FROM volumes ORDER BY mount"):
                state = f"branché en {here[serial]}" if serial in here else "débranché"
                print(f"  n° {serial}  « {label or ''} »  noté en {mount}  (vu le {seen})  -> {state}")
