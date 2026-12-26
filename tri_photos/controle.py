"""controle — CONTRÔLE FINAL de la photothèque (lecture seule).

Avant tout ménage (sources, copies des téléphones), vérifie, CONTENU PAR CONTENU, que chaque
photo ou vidéo que le plan garde est dans la photothèque, intacte (même empreinte SHA-256).

Le verdict « COMPLET » exige :
  - le mode --complet (chaque fichier relu) ;
  - aucun contenu manquant, altéré ou invérifiable ;
  - un plan à jour (aucun scan depuis) ;
  - aucun média laissé hors du plan (OneDrive en ligne, illisible, scan interrompu) ni contenu
    de téléphone non copié.
Le mode rapide (par défaut) se fie à la taille et à la date des fichiers placés par l'outil : il
détecte les fichiers manquants ou retouchés, mais ne peut pas donner « COMPLET ».

    python trier.py controle                 # rapide
    python trier.py controle --complet       # relit et vérifie l'empreinte de CHAQUE fichier (long)
    python trier.py controle --racine <dossier d'essai>
"""
import os
import sys
import json
import sqlite3
import argparse
from collections import Counter, defaultdict
from datetime import datetime

from . import socle as _S_
from . import classer as C
from . import chemins as P

SCHEMA = """
CREATE TABLE IF NOT EXISTS controles (
    id INTEGER PRIMARY KEY, at TEXT, racine TEXT, mode TEXT, plan_cree TEXT,
    verifies INTEGER, reste INTEGER, problemes INTEGER, complet INTEGER, epoque INTEGER
);
"""

LABELS = {
    "ok": "présents et intacts",
    "reste": "reste à copier (absents de la photothèque)",
    "autre_fichier": "à leur place : un AUTRE contenu, et absents ailleurs",
    "invérifiable": "sans empreinte connue (invérifiables)",
    "illisible": "illisibles (droits, disque)",
}
BLOCKING = ("reste", "autre_fichier", "invérifiable", "illisible")
# médias laissés hors du plan : bloquants (ce sont peut-être des photos), sauf le contenu illisible
NOT_BLOCKING_MISSING = ("extension média mais contenu illisible", "archives et formats non gérés")


def _ro(path):
    if not os.path.isfile(path):
        sys.exit(f"Base introuvable : {path}")
    import pathlib
    db = _S_.connecter(pathlib.Path(os.path.abspath(path)).as_uri() + "?mode=ro", uri=True, timeout=300)
    db.row_factory = sqlite3.Row
    return db


def _has(db, table):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (table,)).fetchone())


def cmd_controle(args):
    try:
        with C.I.S.Verrou(args.db):                      # personne n'écrit pendant le contrôle (même long)
            _run(args)
    except KeyboardInterrupt:
        print("\n\nInterrompu : contrôle incomplet, rien n'a été enregistré.")
        sys.exit(130)


def _run(args):
    from .inventaire import other_machine, machine_message
    if other_machine(args.db):
        sys.exit(machine_message(other_machine(args.db), args.db))
    db = _ro(args.db)                                    # LECTURE SEULE : rien n'est modifié dans la base
    info = dict(db.execute("SELECT cle, valeur FROM plan_info").fetchall()) if _has(db, "plan_info") else {}
    rows = db.execute("SELECT * FROM plan WHERE action IN ('copier', 'en_place')").fetchall() \
        if info and _has(db, "plan") else []
    if not rows:
        sys.exit(f"Aucun plan : lance d'abord « {P.CMD} plan », puis applique-le.")
    plan_root = info.get("racine", "")
    target = _S_.chemin_saisi(args.racine) if args.racine else plan_root
    trial = C._key(target) != C._key(plan_root)
    if info.get("racine_definie") != "1" and not args.racine:
        sys.exit("La racine n'est pas définie dans regles.toml : rien à contrôler.")
    if not os.path.isdir(target):
        sys.exit(f"Photothèque introuvable : {os.path.basename(target.rstrip(os.sep)) or target} (disque débranché ?)")

    blocking_warn, info_warn = [], []
    last_scan = db.execute("SELECT MAX(COALESCE(finished, started)) FROM runs").fetchone()[0] or ""
    if last_scan > info.get("cree", "") or C.plan_perime(db, info):
        blocking_warn.append(f"un scan a eu lieu APRÈS le plan : plan périmé (relance « {P.CMD} plan »)")
    orphans = int(info.get("orphelins_telephone", "0") or 0)
    if orphans:
        blocking_warn.append(f"{orphans} contenus de téléphone n'arriveraient pas dans la photothèque")
    for label, n in json.loads(info.get("non_pris_en_compte") or "{}").items():
        if any(label.startswith(x) for x in NOT_BLOCKING_MISSING):
            info_warn.append(f"{n} {label} : laissés hors du plan, à garder")
        else:
            blocking_warn.append(f"{n} médias hors du plan : {label}")
    # relu ici, et pas seulement dans le plan : un plan fait avant la mise à jour de l'outil n'en sait rien
    vieux = C.I.alias_non_notes(db)
    if vieux and not any(C.LIENS_ANCIENS in w for w in blocking_warn):
        blocking_warn.append(f"{vieux} médias hors du plan : {C.LIENS_ANCIENS}")
    if "non_pris_en_compte" not in info:
        blocking_warn.append(f"plan fait avec une ancienne version : relance « {P.CMD} plan »")

    # Ce que l'outil a placé dans CETTE photothèque (sessions non annulées) : dernier état connu par fichier.
    placed = {}
    by_sha = defaultdict(list)
    if _has(db, "journal") and _has(db, "sessions"):
        for d, sh, sz, mt in db.execute("""SELECT j.dest, j.sha256, j.size, j.mtime FROM journal j JOIN sessions s
                                           ON s.id=j.session WHERE s.annulee IS NULL
                                           AND j.status IN ('copie','deja_present') ORDER BY j.rowid"""):
            if C._inside(d, target):
                placed[C._key(d)] = (d, sh, sz, mt)
    for k, (d, sh, sz, mt) in placed.items():
        if sh:
            by_sha[sh].append(k)

    # Contenus attendus : un par ligne « copier » / « en_place » du plan.
    expected, skipped = [], 0
    for r in rows:
        if r["action"] == "en_place":
            if trial:
                continue                                 # appartient à la vraie photothèque
            dest = r["src"]
        else:
            try:
                dest = C.remap(r["dest"], plan_root, target if trial else None)
            except ValueError:
                skipped += 1
                continue
        want = r["sha256"]
        if not want:                                     # pas d'empreinte au scan : celle notée à la copie
            j = placed.get(C._key(dest))
            want = j[1] if j else None
        expected.append((dest, want, r["categorie"] or "?"))
    if skipped:
        blocking_warn.append(f"{skipped} lignes du plan hors de la racine : relance « {P.CMD} plan »")

    # Contenus CONFIÉS (sources écartées/purgées par le ménage) : attendus À VIE, même absents du plan.
    lib_by_sha = defaultdict(list)                       # fichiers de la photothèque connus de la base
    for path, sh in db.execute("SELECT path, sha256 FROM files WHERE sha256 IS NOT NULL"):
        if C._inside(path, target):                      # (pas de LIKE : casse non-ASCII)
            lib_by_sha[sh].append(path)
    n_confies = 0
    if not trial:
        wanted = {w for _, w, _ in expected if w}
        try:
            confied = C.I.S.confies(db, target)
        except C.I.S.RegistreIllisible as e:
            confied = set()
            blocking_warn.append(f"registre des contenus confiés illisible ({e}) : impossible de vérifier ces contenus")
        for sh in sorted(confied - wanted):
            where = [placed[k][0] for k in by_sha.get(sh, [])] + lib_by_sha.get(sh, [])
            expected.append((where[0] if where else os.path.join(target, f"(contenu confié introuvable {sh[:12]})"),
                             sh, "confiés"))
            n_confies += 1

    hashed = {}                                          # clé -> empreinte lue (ou None si illisible)

    def read_sha(path):
        k = C._key(path)
        if k not in hashed:
            try:
                hashed[k] = C.sha_file(path)
            except OSError:
                hashed[k] = None
        return hashed[k]

    def quick_ok(path, want):
        """Rapide : fichier placé par l'outil, avec CETTE empreinte, même taille et même date."""
        j = placed.get(C._key(path))
        if not j or j[1] != want:
            return False
        try:
            st = os.stat(path)
        except OSError:
            return False
        return st.st_size == j[2] and (j[3] is None or abs(st.st_mtime - j[3]) <= 2)

    # (pas de total en octets : seuls les fichiers présents sont relus, le pourcentage serait trompeur)
    pr = C.I.Progress("contrôle", total=len(expected), unit="contenus")
    result, cat_of = {}, {}
    for dest, want, cat in expected:
        k = (C._key(dest), want)
        cat_of[k] = cat
        size = 0
        if not want:
            st = "invérifiable"
        elif not args.complet and quick_ok(dest, want):
            st = "ok"
        elif os.path.isfile(dest):
            size = os.path.getsize(dest)
            got = read_sha(dest)
            st = "illisible" if got is None else "ok" if got == want else None
        else:
            st = None
        if st is None:                                   # pas à sa place : ce contenu est-il ailleurs, intact ?
            st = "reste" if not os.path.exists(dest) else "autre_fichier"
            for p in [placed[o][0] for o in by_sha.get(want, [])] + lib_by_sha.get(want, []):
                if (not args.complet and quick_ok(p, want)) or (os.path.isfile(p) and read_sha(p) == want):
                    st = "ok"
                    break
        result[k] = (st, dest)
        pr.update(1, size=size)
    pr.done()

    # Fichiers placés par l'outil puis modifiés (retouchés) : signalés, non bloquants si leur contenu
    # d'origine n'est plus attendu ou se trouve ailleurs.
    retouched = 0
    ok_paths = {k[0] for k, (st, _) in result.items() if st == "ok"}
    for k, (d, sh, sz, mt) in placed.items():
        if k in ok_paths:
            continue
        try:
            st = os.stat(d)
        except OSError:
            continue
        if st.st_size != sz or (mt is not None and abs(st.st_mtime - mt) > 2):
            retouched += 1

    if not os.path.isdir(target):
        sys.exit("\nLa photothèque a disparu pendant le contrôle (disque débranché ?) : rien n'est enregistré.")

    counts = Counter(st for st, _ in result.values())
    n_block = sum(counts[s] for s in BLOCKING)
    by_cat = defaultdict(Counter)
    for k, (st, _) in result.items():
        by_cat[cat_of[k]][st] += 1
    complet = args.complet and not trial and not n_block and not blocking_warn

    name = os.path.basename(target.rstrip("\\/")) or target
    print(f"=== Contrôle de « {name} » — {'complet (empreintes relues)' if args.complet else 'rapide (taille + date)'} ===")
    if trial:
        print("  (photothèque d'ESSAI : « reste à copier » est normal)")
    print(f"  contenus attendus                            {len(expected):8d}"
          + (f"   (dont {n_confies} contenus confiés par le ménage)" if n_confies else ""))
    for st in ("ok", *BLOCKING):
        if counts[st]:
            print(f"  {LABELS[st]:45s} {counts[st]:8d}")
    if retouched:
        print(f"  (fichiers placés puis retouchés dans la photothèque : {retouched} — non bloquant si leur "
              "contenu d'origine est compté présent ci-dessus)")
    print("\n--- Par catégorie ---")
    for cat in sorted(by_cat):
        print(f"  {cat:12s} " + ", ".join(f"{LABELS[s].split(' (')[0]} {n}" for s, n in sorted(by_cat[cat].items())))
    for w in blocking_warn:
        print(f"⚠ {w}")
    for w in info_warn:
        print(f"  ({w})")
    if args.exemples:
        shown = defaultdict(list)
        for st, d in result.values():
            if st != "ok" and len(shown[st]) < args.exemples:
                shown[st].append(d)
        if shown:
            print("\n--- Exemples (sur ton écran uniquement) ---")
            for st, ps in shown.items():
                print(f"  {LABELS[st]} :")
                for p in ps:
                    print(f"     {p}")

    db.close()
    _record(args, info, target, result, counts, n_block, blocking_warn, complet)   # (verrou déjà tenu)
    _verdict(args, trial, complet, counts, n_block, blocking_warn, result, cat_of)


def _record(args, info, target, result, counts, n_block, blocking_warn, complet):
    w = _S_.connecter(args.db, timeout=300)            # seule écriture : le résultat du contrôle
    w.executescript(SCHEMA)
    cols = {r[1] for r in w.execute("PRAGMA table_info(controles)")}
    if "epoque" not in cols:
        w.execute("ALTER TABLE controles ADD COLUMN epoque INTEGER")
    if "epoque_p" not in cols:                           # compteur « la photothèque a changé » (appliquer, annuler)
        w.execute("ALTER TABLE controles ADD COLUMN epoque_p INTEGER")
    w.execute("""INSERT INTO controles (at, racine, mode, plan_cree, verifies, reste, problemes, complet, epoque,
                 epoque_p) VALUES (?,?,?,?,?,?,?,?,?,?)""",
              (datetime.now().isoformat(timespec="seconds"), target, "complet" if args.complet else "rapide",
               info.get("cree"), len(result), counts["reste"], n_block + len(blocking_warn), int(complet),
               C.I.S.epoque(w), C.I.S.epoque(w, "phototheque")))
    cid = w.execute("SELECT last_insert_rowid()").fetchone()[0]
    epoque_p = C.I.S.epoque(w, "phototheque")
    w.commit()
    base_id = (w.execute("SELECT valeur FROM meta WHERE cle='base_id'").fetchone() or [""])[0]
    w.close()
    if args.complet and (complet or not args.racine):     # jamais d'estampille par un contrôle d'essai
        estampiller(target, base_id, cid, complet, epoque_p)


def estampiller(racine, base_id, cid, complet, epoque_p):
    """Note DANS la photothèque le dernier contrôle complet (numéro, verdict) : un autre ordinateur qui s'appuie
    sur cette base peut ainsi vérifier qu'il lit bien la base À JOUR, pas une ancienne copie. Seul fichier écrit."""
    from . import socle as S
    if not racine or not S.is_marked_P(racine) or S.base_id_of_P(racine) != base_id:
        return
    p = os.path.join(racine, S.DOSSIER_OUTIL, "dernier_controle.txt")
    tmp = p + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(f"base={base_id}\ncontrole={cid}\ncomplet={int(bool(complet))}\nepoque_p={epoque_p}\n"
                    f"date={datetime.now().isoformat(timespec='seconds')}\n")
        os.replace(tmp, p)
    except OSError:
        pass


def invalider_estampille(racine, base_id, epoque_p):
    """La photothèque VA changer (appliquer, annuler, restaurer) : le dernier contrôle complet ne vaut plus.
    À appeler AVANT de la modifier."""
    estampiller(racine, base_id, -1, False, epoque_p)


def lire_estampille(racine):
    from . import socle as S
    try:
        with open(os.path.join(racine, S.DOSSIER_OUTIL, "dernier_controle.txt"), encoding="utf-8") as f:
            return dict(line.strip().split("=", 1) for line in f if "=" in line)
    except OSError:
        return {}


def _verdict(args, trial, complet, counts, n_block, blocking_warn, result, cat_of):
    if complet:
        print("\nVERDICT : COMPLET — chaque contenu gardé par le plan est dans la photothèque, empreinte vérifiée.")
        return
    if trial:
        bad = n_block - counts["reste"]
        print("\nVERDICT : essai contrôlé — " + ("PROBLÈMES ci-dessus." if bad else "rien d'anormal."))
        sys.exit(1 if bad else 0)
    if not n_block and not blocking_warn:
        print("\nVERDICT : rien d'anormal (contrôle rapide). Avant tout ménage : "
              f"« {P.CMD} controle --complet ».")
        return
    print("\nVERDICT : INCOMPLET — ne fais AUCUN ménage tant que « controle --complet » ne dit pas COMPLET.")
    if counts["reste"]:
        print(f"  -> contenus absents : « {P.CMD} appliquer » (rebranche les disques des sources), puis contrôle.")
    if counts["autre_fichier"]:
        print("  -> un autre fichier occupe la place prévue (retouche, remplacement) : « --exemples 5 » pour les voir ;"
              " remets l'original, ou refais le plan pour qu'il soit copié à côté.")
    if counts["invérifiable"]:
        print("  -> contenus sans empreinte : rescanne les sources sans --no-hash, puis plan et contrôle.")
    if any(c == "confiés" and st != "ok" for k, (st, _) in result.items() for c in [cat_of[k]]):
        print("  -> des contenus CONFIÉS au ménage manquent dans la photothèque : leurs sources ont été écartées ou "
              "supprimées. Ne supprime rien : elles sont dans la quarantaine et/ou la sauvegarde (LISEZMOI, « Ménage »).")
    sys.exit(1)


@_S_.ferme_bases
def main_args(argv):
    ap = argparse.ArgumentParser(prog="trier.py controle", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=P.DB)
    ap.add_argument("--racine", help="photothèque à contrôler, si ce n'est pas celle du plan (ex. un essai)")
    ap.add_argument("--complet", action="store_true", help="relire l'empreinte de chaque fichier (long)")
    ap.add_argument("--exemples", type=int, default=0, metavar="N",
                    help="afficher N chemins par type de problème (sur ton écran uniquement)")
    args = ap.parse_args(argv)
    from . import journal as _J_
    _J_.demarrer("controle", getattr(args, "db", None), argv)
    cmd_controle(args)


@_S_.ferme_bases
def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main_args(sys.argv[1:] if argv is None else argv)
