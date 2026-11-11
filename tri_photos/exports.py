"""exporter — listes détaillées en CSV, pour les regarder dans Excel (la base n'est jamais modifiée).

    python trier.py exporter <liste> [--db <base>] [--regles <regles.toml>] [--tous]

Listes :
  erreurs            erreurs du dernier scan (--tous : de tous les scans), avec leur cause
  scan_restant       médias encore sans métadonnées ou sans empreinte, et ceux qu'exiftool n'a pas pu lire
  illisibles         fichiers que le plan ne peut pas prendre en compte (contenu illisible, en ligne seulement…)
  a_verifier         fichiers que le plan range dans « À vérifier » (date douteuse ou contradictoire)
  exclus             fichiers exclus par le plan, avec la raison
  doublons           copies en trop, avec le fichier gardé à sa place
  telephone_absents  contenus d'un téléphone qui n'arriveraient pas dans la photothèque
  copies_erreurs     fichiers qu'une copie vers la photothèque (essai ou réelle) n'a pas pu copier, et pourquoi

Fichier : <dossier de la base>\\exports\\<liste>_AAAA-MM-JJ_HHMMSS.csv — séparateur « ; », accents lisibles par
Excel, jamais d'écrasement. Il CONTIENT DES NOMS DE FICHIERS : il reste sur cet ordinateur (comme la base).
Les listes tirées du plan sont refusées si le plan est périmé (refais-le d'abord).
"""
import os
import re
import csv
import json
import sys
import argparse
from datetime import datetime

from . import socle as _S_
from . import chemins as P
from . import bilan as BL
from . import inventaire as I

LISTES = ("erreurs", "scan_restant", "illisibles", "a_verifier", "exclus", "doublons", "telephone_absents",
          "copies_erreurs")
DU_PLAN = ("a_verifier", "exclus", "doublons", "telephone_absents")
DOSSIER = "exports"
_FORMULE = re.compile(r"^[=+\-@\t\r]")


def cellule(v):
    """Texte d'une cellule. Une valeur qui commence par = + - @ serait EXÉCUTÉE comme une formule par Excel :
    elle est neutralisée par une apostrophe."""
    s = "" if v is None else str(v)
    return "'" + s if _FORMULE.match(s) else s


def _nom_libre(db_path, liste):
    d = os.path.join(os.path.dirname(os.path.abspath(db_path)), DOSSIER)
    os.makedirs(d, exist_ok=True)
    return d, f"{liste}_{datetime.now():%Y-%m-%d_%H%M%S}"


def _placer(partiel, d, base):
    """Le CSV n'apparaît sous son nom qu'une fois COMPLET, sans jamais écraser un export existant."""
    for i in range(1000):
        p = os.path.join(d, base + (f"_{i}" if i else "") + ".csv")
        try:
            _S_.deplacer_sans_ecraser(partiel, p)
            return p
        except FileExistsError:
            continue
    raise OSError("aucun nom libre pour l'export")


def _presents(db, last, cond, params=()):
    for r in db.execute(f"SELECT * FROM files WHERE {cond}", params):
        if r["seen_run"] >= last.get(r["root"], 0):
            yield r


def lignes(db, liste, regles=None, tous=False):
    """(entêtes, itérable de lignes) pour une liste. Lecture seule."""
    last = BL.derniers_runs(db) if "runs" in BL.tables(db) else {}
    media = BL.MEDIA + (BL.A_IDENTIFIER,)
    q = ",".join("?" * len(media))
    if liste == "erreurs":
        if tous:
            rows = db.execute("SELECT run, stage, path, message FROM errors ORDER BY run, stage, path")
        else:
            rows = db.execute("SELECT run, stage, path, message FROM errors WHERE run=(SELECT MAX(id) FROM runs) "
                              "ORDER BY stage, path")
        return (["scan", "étape", "cause", "chemin", "message"],
                ([r["run"], r["stage"], BL.categorie_erreur(r["message"]), r["path"], r["message"]] for r in rows))
    if liste == "scan_restant":
        def gen():
            for r in _presents(db, last, f"kind IN ({q}) AND (exif_json IS NULL OR sha256 IS NULL)", media):
                if r["exif_json"] is None and r["exif_error"] is None:
                    etat = "métadonnées à lire (relance le scan)"
                elif r["exif_json"] is None:
                    etat = "métadonnées illisibles pour exiftool"
                elif r["kind"] in BL.MEDIA:
                    etat = "empreinte à calculer (relance le scan)"
                else:
                    continue
                yield [etat, r["kind"], r["path"], r["size"], r["exif_error"] or ""]
        return ["état", "nature", "chemin", "taille_octets", "message exiftool"], gen()
    if liste == "illisibles":
        def gen():
            for r in _presents(db, last, "kind IN ('corrompu?', 'cloud', 'a_identifier') OR "
                                         f"(kind IN ({','.join('?' * len(BL.MEDIA))}) AND magic IS NULL)", BL.MEDIA):
                if r["root"].startswith("android://"):
                    continue
                if r["kind"] == "cloud" and os.path.splitext(r["name"])[1].lower() not in I.MEDIA_EXT:
                    continue                     # document en ligne : pas un média
                raison = {"corrompu?": "extension de média mais contenu illisible", "cloud": "en ligne seulement (OneDrive…)",
                          BL.A_IDENTIFIER: "pas encore identifié (scan interrompu ?)"}.get(r["kind"],
                                                                                        "illisible au dernier scan")
                yield [raison, r["path"], r["size"]]
        return ["raison", "chemin", "taille_octets"], gen()
    if liste == "copies_erreurs":
        return (["session", "type", "session annulée", "chemin d'origine", "destination", "message"],
                ([r["session"], "essai" if r["essai"] else "RÉELLE", "oui" if r["annulee"] else "",
                  r["src"], r["dest"], r["message"]] for r in erreurs_de_copie(db)))
    # -------- listes tirées du plan
    per = BL.plan_perime(db)
    if per:
        sys.exit(f"Cette liste vient du plan : {per}. Refais d'abord le plan (« {P.CMD} plan »). Rien n'a été écrit.")
    if liste == "exclus":
        rows = db.execute("SELECT src, raison, categorie, size FROM plan WHERE action='exclu' ORDER BY raison, src")
        return ["raison", "catégorie", "chemin", "taille_octets"], ([r["raison"], r["categorie"], r["src"], r["size"]]
                                                                   for r in rows)
    if liste == "doublons":
        rows = db.execute("SELECT src, garde, groupe, size FROM plan WHERE action='doublon' ORDER BY groupe, src")
        return (["copie en trop (non copiée)", "fichier gardé à sa place", "groupe", "taille_octets"],
                ([r["src"], r["garde"], r["groupe"], r["size"]] for r in rows))
    if liste == "a_verifier":
        dossiers = _dossiers_a_verifier(regles)
        rows = db.execute("SELECT src, dest, date, date_source, alerte, size FROM plan WHERE action='copier' ORDER BY dest")

        def gen():
            for r in rows:
                d = os.path.normcase(r["dest"] or "")
                if any((os.sep + x + os.sep) in d for x in dossiers):
                    yield [r["alerte"] or "", r["date"], r["date_source"], r["src"], r["dest"], r["size"]]
        return ["alerte", "date retenue", "source de la date", "chemin d'origine", "destination prévue", "taille_octets"], gen()
    if liste == "telephone_absents":
        from . import classer as C
        plan = [dict(r) for r in db.execute("SELECT src, action, raison, sha256 FROM plan")]
        details = []
        C.phone_orphans(db, plan, details)
        return ["raison", "chemin sur le téléphone"], ([r, p] for r, p in sorted(details))
    sys.exit(f"Liste inconnue : {liste}. Listes : {', '.join(LISTES)}")


def erreurs_de_copie(db):
    """Erreurs de copie vers la photothèque ENCORE d'actualité : « appliquer » ajoute une ligne à chaque
    tentative ; une erreur réglée ensuite (même source copiée ou déjà présente, plus tard, dans une session non
    annulée) n'est pas listée."""
    has = BL.tables(db)
    if "journal" not in has or "sessions" not in has:
        return []
    reglee = {}
    for src, rid in db.execute("""SELECT j.src, MAX(j.rowid) FROM journal j JOIN sessions s ON s.id = j.session
                                  WHERE j.status IN ('copie', 'deja_present') AND s.annulee IS NULL GROUP BY j.src"""):
        reglee[src] = rid
    out = []
    for r in db.execute("""SELECT j.rowid AS rid, j.session, s.filtre, s.annulee, j.src, j.dest, j.message
                           FROM journal j LEFT JOIN sessions s ON s.id = j.session
                           WHERE j.status = 'erreur' ORDER BY j.session, j.src"""):
        if reglee.get(r["src"], -1) > r["rid"]:
            continue
        try:
            essai = bool(json.loads(r["filtre"] or "{}").get("echantillon"))
        except ValueError:
            essai = False
        out.append({"session": r["session"], "essai": essai, "annulee": r["annulee"], "src": r["src"],
                    "dest": r["dest"], "message": r["message"]})
    return out


def _dossiers_a_verifier(regles):
    """Premiers dossiers des destinations « À vérifier » (d'après les règles, sinon les valeurs par défaut)."""
    vals = ["9 À vérifier\\{base}"]
    try:
        from . import classer as C
        r = C.Rules(regles or P.REGLES)
        vals = [r.date_systeme_seule, r.desaccord]
    except BaseException:                        # noqa: BLE001 — règles absentes ou invalides : défaut
        pass
    return {os.path.normcase(re.split(r"[\\/]", v)[0]) for v in vals if v}


def exporter(db_path, liste, regles=None, tous=False, out=print):
    db = BL.ouvrir_lecture(db_path)
    partiel = None
    try:
        entetes, it = lignes(db, liste, regles, tous)
        d, base = _nom_libre(db_path, liste)
        partiel = os.path.join(d, f"{base}.{os.getpid()}.partiel")    # incomplet tant qu'il porte ce nom
        n = 0
        with open(partiel, "x", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f, delimiter=";")
            w.writerow(entetes)
            for ligne in it:
                w.writerow([cellule(v) for v in ligne])
                n += 1
                if n % 50000 == 0:
                    out(f"  … {n:,} lignes".replace(",", " "))
        path = _placer(partiel, d, base)
        partiel = None
    finally:
        db.close()
        if partiel:                              # interrompu : aucun export à moitié écrit ne reste
            try:
                os.remove(partiel)
            except OSError:
                pass
    out(f"Export « {liste} » : {n:,} lignes -> {path}".replace(",", " "))
    out("(Il contient des noms de fichiers : il reste sur cet ordinateur. Ouvre-le avec Excel.)")
    return path, n


@_S_.ferme_bases
def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="trier.py exporter", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("liste", choices=LISTES)
    ap.add_argument("--db", default=P.DB)
    ap.add_argument("--regles", default=P.REGLES)
    ap.add_argument("--tous", action="store_true", help="erreurs : tous les scans (sinon le dernier)")
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    from . import journal as _J_
    _J_.demarrer("exporter " + args.liste, args.db, argv)
    try:
        exporter(args.db, args.liste, args.regles, args.tous)
    except OSError as e:
        sys.exit(f"Export impossible ({e.strerror or type(e).__name__}) : vérifie le disque de la base. "
                 "Aucun export incomplet n'a été laissé ; la base n'a pas été modifiée.")
