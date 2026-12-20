"""bilan — état de la base, en LECTURE SEULE, uniquement en NOMBRES (noms de fichiers : --exemples N).

    python trier.py bilan [--db <base>] [--exemples N]

Disque par disque (racines scannées) : fichiers, médias, métadonnées lues / en erreur / à faire, empreintes
faites / à faire, disparus ; les derniers scans (terminés ou interrompus) ; les erreurs par cause ; le plan
(à jour ou périmé) ; les copies vers la photothèque ; le dernier contrôle ; les sauvegardes ; le ménage.
La base n'est jamais modifiée (connexion en lecture seule ; les lettres de disque sont montrées telles que
notées, sans la mise à jour que font les autres commandes).
"""
import os
import re
import sys
import json
import pathlib
import sqlite3
import argparse
from collections import Counter, defaultdict

from . import socle as _S_
from . import chemins as P

MEDIA = ("photo", "raw", "image", "video")
A_IDENTIFIER = "a_identifier"


def ouvrir_lecture(db_path):
    if not os.path.isfile(db_path):
        sys.exit(f"Base introuvable : {db_path}  (aucun scan encore fait ?)")
    db = _S_.connecter(pathlib.Path(os.path.abspath(db_path)).as_uri() + "?mode=ro", uri=True, timeout=30)
    db.row_factory = sqlite3.Row
    return db


def tables(db):
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def derniers_runs(db):
    """{racine : id du dernier scan TERMINÉ qui la couvre} (même règle que inventaire.present_rows)."""
    last = {}
    for r in db.execute("SELECT id, roots, finished FROM runs ORDER BY id"):
        try:
            roots = json.loads(r["roots"] or "[]")
        except ValueError:
            roots = []
        for root in roots:
            if r["finished"] or root not in last:
                last[root] = r["id"] if r["finished"] else last.get(root, 0)
    return last


# Chemins dans un message d'erreur, retirés avant la recherche des mots-clés :
#  - entre guillemets ET commençant comme un chemin (repr Python : « [WinError 5] Accès refusé: 'C:\\x' ») ;
#    une apostrophe française (« n'est pas prêt ») n'est donc pas prise pour un guillemet ;
#  - sans guillemets, d'un lecteur « X:\ » / « X:/ », d'un « \\serveur », d'un « android:// » ou d'un
#    « /chemin » POSIX (après une espace : « lien/jonction », « E/S » restent) jusqu'à la fin du message
#    (alias « même fichier physique que … », exiftool « File not found - … ») ; le chemin POSIX s'arrête au
#    premier « : » suivi d'une espace (« ls: /sdcard/x: Permission denied » garde sa cause).
_CHEMINS = re.compile(r"'(?:/|[A-Za-z]:|\\\\)(?:[^'\\]|\\.)*'"
                      r'|"(?:/|[A-Za-z]:|\\\\)(?:[^"\\]|\\.)*"'
                      r"|(?:\b[A-Za-z]:[\\/]|\\\\|android://).*$"
                      r"|(?<!\S)/\S.*?(?=:\s|$)")


_ALIAS_GROUPE = re.compile(r"même fichier physique : (\d+) fichiers ")


def poids_erreur(m):
    """Nombre de fichiers que représente une ligne d'erreur : les alias d'un dossier tiennent sur une ligne
    (inventaire.noter_alias), mais les comptes par cause sont en FICHIERS."""
    g = _ALIAS_GROUPE.match(str(m or ""))
    return int(g.group(1)) if g else 1


def categorie_erreur(m):
    """Cause d'une erreur, en quelques mots, SANS le message (qui contient des chemins).
    Les chemins sont retirés AVANT la recherche des mots-clés : un fichier « timeout.py » n'est pas un délai."""
    m = _CHEMINS.sub(" ", str(m or "")).lower()
    for k, lab in (("timeout", "délai dépassé"), ("sans réponse", "délai dépassé"),
                   ("s'est arrêté", "exiftool arrêté"),
                   ("format error", "format illisible"), ("not a valid", "format illisible"),
                   ("unknown file type", "type inconnu d'exiftool"),
                   ("même fichier physique", "même fichier par un autre chemin"),
                   ("lien/jonction", "lien ou jonction non suivi"), ("pas un fichier ordinaire", "pas un fichier ordinaire"),
                   ("verrouillé", "illisible (verrouillé, droits)"),
                   ("permission", "accès refusé"), ("accès refusé", "accès refusé"), ("winerror 5]", "accès refusé"),
                   ("nom invalide", "nom invalide"), ("non représentable", "nom invalide"),
                   ("unicodeencodeerror", "nom invalide"),
                   ("non lu par exiftool", "non lu par exiftool"),
                   ("no such file", "fichier disparu"), ("winerror 2]", "fichier disparu"),
                   ("winerror 3]", "fichier disparu"), ("filenotfound", "fichier disparu"),
                   ("file not found", "fichier disparu"),
                   ("i/o", "erreur disque (E/S)"), ("winerror 1117", "erreur disque (E/S)"),
                   ("winerror 23]", "erreur disque (E/S)"), ("winerror 21]", "disque non prêt")):
        if k in m:
            return lab
    return "autre"


def plan_perime(db, has=None):
    """None si le plan est à jour ; sinon la raison (texte)."""
    has = has if has is not None else tables(db)
    if "plan" not in has or "plan_info" not in has:
        return "pas de plan"
    info = dict(db.execute("SELECT cle, valeur FROM plan_info"))
    if not info.get("cree"):
        return "pas de plan"
    try:
        if _S_.epoque(db, "inventaire") > int(info.get("epoque_inventaire", "-1")):
            return "plan PÉRIMÉ (un scan a eu lieu depuis)"
    except (ValueError, sqlite3.Error):
        return "plan PÉRIMÉ"
    return None


def _go(n):
    return f"{(n or 0) / 1e9:,.1f} Go".replace(",", " ")


def _n(n):
    return f"{n or 0:,}".replace(",", " ")


def bilan(db, exemples=0, out=print):
    has = tables(db)
    meta = dict(db.execute("SELECT cle, valeur FROM meta")) if "meta" in has else {}
    out(f"=== Bilan de la base (lecture seule) — ordinateur « {meta.get('ordinateur', '?')} », "
        f"base {meta.get('base_id', '?')} ===")
    if "files" not in has or "runs" not in has:
        out("Aucun scan dans cette base.")
        return

    # ------------------------------------------------------------------ scans
    runs = db.execute("SELECT id, started, roots, finished FROM runs ORDER BY id DESC LIMIT 8").fetchall()
    out("\n--- Derniers scans ---")
    for r in reversed(runs):
        try:
            nr = len(json.loads(r["roots"] or "[]"))
        except ValueError:
            nr = 0
        out(f"  scan {r['id']:4d}  début {r['started']}  "
            + (f"fin {r['finished']}" if r["finished"] else "INTERROMPU (relancer la même commande reprend)")
            + f"  ({nr} racine(s))")

    # ------------------------------------------------------------------ par racine
    last = derniers_runs(db)
    agg = defaultdict(Counter)
    for row in db.execute("""SELECT root, seen_run, kind, exif_json IS NOT NULL AS ej, exif_error IS NOT NULL AS ee,
                                    sha256 IS NOT NULL AS sh, COUNT(*) AS n, COALESCE(SUM(size), 0) AS octets
                             FROM files GROUP BY root, seen_run, kind, ej, ee, sh"""):
        tel = row["root"].startswith("android://")
        cle = ("téléphone " + row["root"][len("android://"):].split("/", 1)[0]) if tel else row["root"]
        c = agg[cle]
        c["telephone"] = 1 if tel else 0
        if row["seen_run"] < last.get(row["root"], 0):
            if row["kind"] in MEDIA:
                c["disparus"] += row["n"]
            continue
        n = row["n"]
        c["fichiers"] += n
        if row["kind"] in MEDIA or row["kind"] == A_IDENTIFIER:
            c["medias"] += n
            c["octets"] += row["octets"]
            if tel:
                pass                             # téléphone : métadonnées jamais lues sur place (sur la COPIE au PC)
            elif row["ej"]:
                c["exif_ok"] += n
            elif row["ee"]:
                c["exif_err"] += n
            else:
                c["exif_afaire"] += n
            if row["kind"] in MEDIA:
                c["empr_ok" if row["sh"] else "empr_afaire"] += n
            else:
                c["a_identifier"] += n
        elif row["kind"] == "corrompu?":
            c["illisibles"] += n
        elif row["kind"] == "cloud":
            c["en_ligne"] += n
    out("\n--- Par disque ou dossier scanné (fichiers présents au dernier scan) ---")
    out(f"  {'racine':28s} {'fichiers':>10s} {'médias':>9s} {'volume':>10s} {'méta OK':>9s} {'méta err':>8s} "
        f"{'méta à faire':>12s} {'empr. OK':>9s} {'empr. à faire':>13s}")
    tot = Counter()
    for root in sorted(agg, key=lambda r: (r.startswith("téléphone "), r)):
        c = agg[root]
        tel = bool(c["telephone"])
        etat = "" if tel else (" (débranché)" if root.startswith("[disque débranché") or not os.path.isdir(root) else "")
        nom = (root if len(root) <= 28 else "…" + root[-27:])
        meta = (f"{'—':>9s} {'—':>8s} {'—':>12s}" if tel else
                f"{_n(c['exif_ok']):>9s} {_n(c['exif_err']):>8s} {_n(c['exif_afaire']):>12s}")
        out(f"  {nom:28s} {_n(c['fichiers']):>10s} {_n(c['medias']):>9s} {_go(c['octets']):>10s} "
            f"{meta} {_n(c['empr_ok']):>9s} {_n(c['empr_afaire']):>13s}{etat}")
        c = Counter({k: v for k, v in c.items() if k != "telephone"})
        tot.update(c)
    out(f"  {'TOTAL':28s} {_n(tot['fichiers']):>10s} {_n(tot['medias']):>9s} {_go(tot['octets']):>10s} "
        f"{_n(tot['exif_ok']):>9s} {_n(tot['exif_err']):>8s} {_n(tot['exif_afaire']):>12s} "
        f"{_n(tot['empr_ok']):>9s} {_n(tot['empr_afaire']):>13s}")
    notes = []
    if tot["exif_afaire"] or tot["empr_afaire"] or tot["a_identifier"]:
        notes.append(f"{_n(tot['exif_afaire'])} médias sans métadonnées et {_n(tot['empr_afaire'])} sans empreinte : "
                     f"relance le scan (« {P.CMD} scan … » ou l'assistant, « Reprendre »)")
    if tot["exif_err"]:
        notes.append(f"{_n(tot['exif_err'])} médias dont exiftool n'a pas pu lire les métadonnées (retentés à chaque scan ; "
                     "classés d'après leur nom ou leur date système)")
    if tot["illisibles"]:
        notes.append(f"{_n(tot['illisibles'])} fichiers à extension de média mais au contenu illisible")
    if tot["en_ligne"]:
        notes.append(f"{_n(tot['en_ligne'])} fichiers « en ligne seulement » (OneDrive…) non analysés")
    if tot["disparus"]:
        notes.append(f"{_n(tot['disparus'])} médias vus lors d'un scan précédent mais plus au dernier (déplacés, supprimés)")
    if any(agg[k]["telephone"] for k in agg):
        notes.append("téléphones : métadonnées « — » : elles sont lues sur la COPIE faite au PC (copies_telephones), "
                     "pas sur le téléphone")
    for n in notes:
        out("  · " + n)
    try:                                         # exclusions retenues (celles que « Reprendre » proposera)
        from .inventaire import exclusions_connues
        racines = set()
        for (rs,) in db.execute("SELECT roots FROM runs"):
            racines.update(json.loads(rs or "[]"))
        ex = exclusions_connues(db, sorted(racines))
        if ex:
            out("  · dossiers exclus lors d'un scan (non parcourus ; « Reprendre » propose de les exclure encore) :")
            for e in sorted(ex):
                out(f"      {e}")
    except (sqlite3.Error, ValueError):          # base d'avant cette version
        pass

    # ------------------------------------------------------------------ erreurs
    if "errors" in has and runs:
        ids = [r["id"] for r in runs[:3]]
        by = defaultdict(Counter)
        for e in db.execute(f"SELECT run, stage, message FROM errors WHERE run IN ({','.join('?' * len(ids))})", ids):
            by[(e["run"], e["stage"])][categorie_erreur(e["message"])] += poids_erreur(e["message"])
        out("\n--- Erreurs des 3 derniers scans, par étape et par cause ---")
        if not by:
            out("  aucune")
        for (run, stage), c in sorted(by.items()):
            out(f"  scan {run:4d}  {stage:8s} " + ", ".join(f"{k} {_n(n)}" for k, n in c.most_common()))
        out(f"  (liste détaillée, avec les chemins : « {P.CMD} exporter erreurs »)")

    # ------------------------------------------------------------------ plan
    out("\n--- Plan ---")
    per = plan_perime(db, has)
    if per == "pas de plan":
        out("  pas encore de plan")
    else:
        info = dict(db.execute("SELECT cle, valeur FROM plan_info"))
        out(f"  fait le {info.get('cree')} vers {info.get('racine')} : {per or 'à jour'}")
        for a, n, o in db.execute("SELECT action, COUNT(*), COALESCE(SUM(size), 0) FROM plan GROUP BY action ORDER BY action"):
            out(f"  {a:10s} {_n(n):>10s}  {_go(o):>10s}")
        try:
            npc = json.loads(info.get("non_pris_en_compte") or "{}")
        except ValueError:
            npc = {}
        for k, n in npc.items():
            out(f"  non pris en compte : {k} : {_n(n)}")
        if int(info.get("orphelins_telephone") or 0):
            out(f"  contenus du téléphone qui n'arriveraient pas : {info['orphelins_telephone']} "
                f"(« {P.CMD} exporter telephone_absents »)")

    # ------------------------------------------------------------------ copies vers la photothèque
    if "sessions" in has:
        from .exports import erreurs_de_copie
        a_regler = Counter(e["session"] for e in erreurs_de_copie(db))
        out("\n--- Copies vers la photothèque (sessions) ---")
        for s in db.execute("SELECT id, started, finished, racine, filtre, annulee FROM sessions ORDER BY id"):
            try:
                essai = bool(json.loads(s["filtre"] or "{}").get("echantillon"))
            except ValueError:
                essai = False
            st = Counter(dict(db.execute("SELECT status, COUNT(*) FROM journal WHERE session=? GROUP BY status",
                                         (s["id"],)))) if "journal" in has else Counter()
            etat = "annulée" if s["annulee"] else ("terminée" if s["finished"] else "INTERROMPUE (relancer appliquer)")
            out(f"  session {s['id']:3d}  {'essai ' if essai else 'RÉELLE'} {(s['started'] or '')[:16]}  {etat}  -> "
                f"{s['racine']}  : " + ", ".join(f"{k} {_n(n)}" for k, n in sorted(st.items()))
                + (f"  (erreurs encore à régler : {_n(a_regler[s['id']])} — « {P.CMD} exporter copies_erreurs »)"
                   if a_regler[s["id"]] else ("  (erreurs toutes réglées depuis)" if st.get("erreur") else "")))
    if "controles" in has:
        c = db.execute("SELECT at, mode, verifies, reste, problemes, complet FROM controles ORDER BY id DESC LIMIT 1").fetchone()
        if c:
            out(f"\n--- Dernier contrôle --- {c['at']} ({c['mode']}) : vérifiés {_n(c['verifies'])}, reste {_n(c['reste'])}, "
                f"problèmes {_n(c['problemes'])} -> {'COMPLET' if c['complet'] else 'pas complet'}")
    if "sauvegardes" in has:
        out("\n--- Sauvegardes ---")
        for b in db.execute("SELECT id, cible, compte, raison, copie_complete, verifiee_le FROM sauvegardes ORDER BY cree"):
            st = dict(db.execute("SELECT etat, COUNT(*) FROM sauvegarde_fichiers WHERE sauvegarde=? GROUP BY etat",
                                 (b["id"],))) if "sauvegarde_fichiers" in has else {}
            out(f"  {b['cible']}  {'compte pour le ménage' if b['compte'] else 'ne compte pas : ' + (b['raison'] or '?')}"
                f", copie {'complète' if b['copie_complete'] else 'incomplète'}, vérifiée le {b['verifiee_le'] or 'jamais'} : "
                + ", ".join(f"{k} {_n(n)}" for k, n in sorted(st.items())))
    if "menage_lots" in has:
        lots = db.execute("SELECT id, etat, cree, n FROM menage_lots ORDER BY id").fetchall()
        if lots:
            out("\n--- Ménage ---")
            for l in lots:
                out(f"  lot {l['id']:3d}  {l['etat']:14s} préparé le {(l['cree'] or '')[:16]}  ({_n(l['n'])} photos/vidéos)")

    # ------------------------------------------------------------------ exemples (noms : sur demande seulement)
    if exemples:
        out(f"\n--- Exemples (au plus {exemples} par cas ; noms de fichiers : sur ton écran uniquement) ---")
        cas = [("métadonnées à faire", "exif_json IS NULL AND exif_error IS NULL", True),
               ("métadonnées en erreur", "exif_json IS NULL AND exif_error IS NOT NULL", True),
               ("empreinte à faire", "sha256 IS NULL", False)]
        kinds_m = MEDIA + (A_IDENTIFIER,)
        for titre, cond, avec_id in cas:
            ks = kinds_m if avec_id else MEDIA
            rows = []
            for r in db.execute(f"SELECT path, root, seen_run FROM files WHERE {cond} AND kind IN "
                                f"({','.join('?' * len(ks))})", ks):
                if r["seen_run"] >= last.get(r["root"], 0):
                    rows.append(r["path"])
                    if len(rows) >= exemples:
                        break
            out(f"  {titre} :" + ("" if rows else " aucun"))
            for p in rows:
                out(f"     {p}")


@_S_.ferme_bases
def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="trier.py bilan", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=P.DB)
    ap.add_argument("--exemples", type=int, default=0, metavar="N", help="N noms de fichiers par cas (écran seulement)")
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    from . import journal as _J_
    _J_.demarrer("bilan", args.db, argv)
    db = ouvrir_lecture(args.db)
    try:
        bilan(db, args.exemples)
    finally:
        db.close()
