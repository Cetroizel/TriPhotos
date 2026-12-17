"""manifeste — prouve qu'un transfert du dossier TriPhotos n'a rien perdu ni abîmé.

Avant le transfert, sur l'ancien ordinateur :
    python trier.py manifeste creer       # empreinte de chaque fichier de copies_telephones et autres_sources
Après le transfert, sur le nouvel ordinateur (aucune base nécessaire) :
    python trier.py manifeste verifier    # relit chaque fichier et compare

Le manifeste (manifeste_transfert.tsv, à la racine de TriPhotos) contient les chemins relatifs,
tailles et empreintes SHA-256. Il reste chez toi ; ses lignes contiennent des noms de fichiers.
Les sorties à l'écran ne contiennent que des nombres (sauf --exemples).
Le manifeste NE COUVRE PAS travail\\ (la base) ni regles.toml : ils sont propres à chaque ordinateur et ne
sont pas transférés (une base par ordinateur). La base de l'ancien ordinateur y reste : elle seule connaît
ses lots du ménage, ses contenus confiés et ses preuves de sauvegarde.
"""
import os
import sys
import sqlite3
import hashlib
import pathlib
import argparse
from collections import Counter
from datetime import datetime

from . import socle as _S_
from . import chemins as P

NAME = "manifeste_transfert.tsv"
DOSSIERS = ("copies_telephones", "autres_sources")


def sha_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def _known(db_path):
    """{chemin normalisé: (taille, mtime, empreinte)} depuis la base, pour ne pas tout relire."""
    if not os.path.isfile(db_path):
        return {}
    try:
        db = _S_.connecter(pathlib.Path(os.path.abspath(db_path)).as_uri() + "?mode=ro", uri=True, timeout=30)
        rows = db.execute("SELECT path, size, mtime, sha256 FROM files WHERE sha256 IS NOT NULL").fetchall()
        db.close()
    except sqlite3.Error:
        return {}
    return {os.path.normcase(p): (s, m, h) for p, s, m, h in rows}


def _files(base):
    for d in DOSSIERS:
        top = os.path.join(base, d)
        for dp, dns, fns in os.walk(top):
            dns[:] = [x for x in dns if x != ".en_cours"]       # copies inachevées du téléphone
            for f in fns:
                yield os.path.join(dp, f)


def creer(base, db_path, out=print):
    from .inventaire import Progress
    known = _known(db_path)
    files = list(_files(base))
    if not files:
        sys.exit(f"Rien à décrire : ni {' ni '.join(DOSSIERS)} dans {base}.")
    total = sum(os.path.getsize(f) for f in files)
    pr = Progress("manifeste", total=len(files), unit="fichiers", total_bytes=total)
    lines, relus = [], 0
    for f in files:
        st = os.stat(f)
        k = known.get(os.path.normcase(f))
        if k and k[0] == st.st_size and abs(k[1] - st.st_mtime) <= 2:
            h = k[2]                                             # déjà calculée par le scan
        else:
            h = sha_file(f)
            relus += 1
        rel = os.path.relpath(f, base).replace(os.sep, "/")
        lines.append(f"{rel}\t{st.st_size}\t{h}")
        pr.update(1, size=st.st_size)
    pr.done()
    tmp = os.path.join(base, NAME + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(f"# TriPhotos — manifeste de transfert — {datetime.now().isoformat(timespec='seconds')}\n")
        fh.write("\n".join(lines) + "\n")
    os.replace(tmp, os.path.join(base, NAME))
    out(f"Manifeste écrit : {NAME} — {len(lines)} fichiers, {total / 2**30:.1f} Go "
        f"({relus} empreintes calculées, les autres reprises de la base).")
    out("Copie-le AVEC le dossier (il est à la racine de TriPhotos), puis sur l'autre ordinateur : "
        f"« {P.CMD} manifeste verifier ».")
    out("⚠ Il ne couvre PAS travail\\ (la base de CET ordinateur : lots du ménage, contenus confiés, preuves) :\n"
        "  elle reste ici et n'est pas transférée. Ne supprime jamais le dossier TriPhotos de cet ordinateur\n"
        "  avant d'en avoir fini avec son ménage (LISEZMOI, sections 13 et 15).")


def verifier(base, exemples=0, out=print):
    from .inventaire import Progress
    path = os.path.join(base, NAME)
    if not os.path.isfile(path):
        sys.exit(f"Pas de manifeste ({NAME}) dans {base} : crée-le sur l'ANCIEN ordinateur, avant le transfert.")
    entries = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("#") or not line.strip():
                continue
            rel, size, h = line.rstrip("\n").split("\t")
            entries.append((rel, int(size), h))
    pr = Progress("vérification", total=len(entries), unit="fichiers", total_bytes=sum(e[1] for e in entries))
    res, ex = Counter(), {}
    for rel, size, h in entries:
        f = os.path.join(base, *rel.split("/"))
        try:
            st = "ok" if os.path.getsize(f) == size and sha_file(f) == h else "different"
        except FileNotFoundError:
            st = "manquant"
        except OSError:
            st = "illisible"
        res[st] += 1
        if st != "ok" and len(ex.setdefault(st, [])) < exemples:
            ex[st].append(rel)
        pr.update(1, size=size)
    pr.done()
    listed = {os.path.normcase(os.path.join(base, *e[0].split("/"))) for e in entries}
    extra = sum(1 for f in _files(base) if os.path.normcase(f) not in listed)
    out(f"=== Transfert : {len(entries)} fichiers attendus ===")
    labels = {"ok": "présents et identiques", "manquant": "MANQUANTS", "different": "DIFFÉRENTS (abîmés)",
              "illisible": "illisibles"}
    for k in ("ok", "manquant", "different", "illisible"):
        if res[k]:
            out(f"  {labels[k]:25s} {res[k]:8d}")
    if extra:
        out(f"  (fichiers en plus, absents du manifeste : {extra} — ajoutés après coup ?)")
    for k, rels in ex.items():
        out(f"  {labels[k]} (exemples, sur ton écran uniquement) :")
        for r in rels:
            out(f"     {r}")
    if res["ok"] == len(entries):
        out(f"VERDICT : transfert COMPLET et intact ({' et '.join(DOSSIERS)} ; la base et les règles, propres à "
            "chaque ordinateur, ne font pas partie du transfert).")
        return
    out("VERDICT : transfert INCOMPLET — recopie les fichiers manquants ou abîmés depuis l'ancien ordinateur "
        "(robocopy reprend sans tout refaire), puis relance la vérification. N'efface RIEN là-bas avant.")
    sys.exit(1)


@_S_.ferme_bases
def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="trier.py manifeste", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=["creer", "verifier"])
    ap.add_argument("--dossier", default=P.BASE, help="dossier TriPhotos (par défaut : celui de l'outil)")
    ap.add_argument("--db", default=P.DB)
    ap.add_argument("--exemples", type=int, default=0, metavar="N", help="N chemins par problème (écran seulement)")
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    from . import journal as _J_
    _J_.demarrer("manifeste " + args.action, getattr(args, "db", None), argv)
    try:
        if args.action == "creer":
            creer(_S_.chemin_saisi(args.dossier), args.db)
        else:
            verifier(_S_.chemin_saisi(args.dossier), args.exemples)
    except KeyboardInterrupt:
        sys.exit("\nInterrompu : rien n'est faux, relance la même commande.")
