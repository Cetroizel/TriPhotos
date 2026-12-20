"""Journal par commande, bilan, exports, reprise de scan.  N (nominal) / A (alternatif) / E (erreur).
    python -m pytest -q tests/test_journal.py"""
import os
import sys
import csv
import glob
import json
import sqlite3
import hashlib
import shutil
import subprocess

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
TRIER = os.path.join(BASE, "trier.py")
sys.path.insert(0, BASE)
sys.path.insert(0, HERE)
from tri_photos import journal as J          # noqa: E402
from tri_photos import socle as S            # noqa: E402
from tri_photos import inventaire as I       # noqa: E402
from tri_photos import classer as C          # noqa: E402
from tri_photos import bilan as BL           # noqa: E402
from tri_photos import exports as X          # noqa: E402
from test_classer import _setup_lib, app, jpeg, rules   # noqa: E402


def journaux(d):
    return sorted(glob.glob(os.path.join(str(d), "journaux", "*.log")), key=lambda p: (os.path.getmtime(p), p))


def lire(p):
    return open(p, encoding="utf-8").read()


def trier(*a, cwd=None):
    return subprocess.run([sys.executable, TRIER, *map(str, a)], capture_output=True, encoding="utf-8",
                          errors="replace", cwd=cwd, timeout=300)


def md5(p):
    return hashlib.md5(open(p, "rb").read()).hexdigest()


@pytest.fixture
def base(tmp_path):
    """Base scannée et planifiée (photothèque à créer dans tmp_path/Phototheque)."""
    db, lib = _setup_lib(tmp_path)
    return db, lib


# ============================================================================= journal

def test_J_N1_scan_ecrit_son_journal(tmp_path):
    jpeg(tmp_path / "src" / "a.jpg", DateTimeOriginal="2020:01:01 10:00:00")
    db = tmp_path / "i.db"
    r = trier("scan", tmp_path / "src", "--db", db)
    assert r.returncode == 0, r.stderr
    (j,) = journaux(tmp_path)
    t = lire(j)
    assert "commande : scan" in t and "1/3 Parcours" in t and "FIN : terminé" in t
    assert "Récapitulatif" in r.stdout and "parcours" in r.stdout
    assert os.path.basename(j).endswith("_scan.log")


def test_J_N2_une_commande_un_journal_et_les_details_y_sont(tmp_path, capsys):
    db, lib = _setup_lib(tmp_path)                    # scan + plan (en sous-processus ou dans ce processus)
    n0 = len(journaux(tmp_path))
    app(db)
    assert len(journaux(tmp_path)) == n0 + 1
    t = lire(journaux(tmp_path)[-1])
    assert "commande : appliquer" in t and "Session 1 terminée" in t and "FIN : terminé" in t


def test_J_A1_ctrl_c_note_interrompu(tmp_path, monkeypatch, capsys):
    jpeg(tmp_path / "src" / "a.jpg")
    db = str(tmp_path / "i.db")

    def coupe(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(I, "exif_pass", coupe)
    with pytest.raises(SystemExit):
        I.main_args(["scan", str(tmp_path / "src"), "--db", db])
    t = lire(journaux(tmp_path)[-1])
    assert "Interrompu pendant l'étape « métadonnées »" in t and "FIN : arrêt (code 130)" in t


def test_J_A2_base_ailleurs_journal_a_cote(tmp_path):
    jpeg(tmp_path / "src" / "a.jpg")
    (tmp_path / "essai").mkdir()
    assert trier("scan", tmp_path / "src", "--db", tmp_path / "essai" / "e.db").returncode == 0
    assert journaux(tmp_path / "essai") and not journaux(tmp_path)


def test_J_A3_rotation_ne_touche_que_les_journaux(tmp_path, monkeypatch):
    d = tmp_path / "journaux"
    d.mkdir()
    for i in range(5):
        (d / f"2020-01-0{i + 1}_120000_scan.log").write_text("x")
    (d / "mes_notes.log").write_text("à garder")                  # pas un nom de journal de l'outil
    (d / "2020-01-01_120000_scan.log.bak").write_text("à garder")
    monkeypatch.setattr(J, "GARDER", 3)
    open(tmp_path / "i.db", "w").close()
    J.demarrer("scan", str(tmp_path / "i.db"), [])
    J.entree()
    J.sortie(None)
    restants = sorted(os.listdir(d))
    assert "mes_notes.log" in restants and "2020-01-01_120000_scan.log.bak" in restants
    assert len([n for n in restants if J.NOM_RE.match(n)]) == 3
    assert "2020-01-01_120000_scan.log" not in restants              # les plus anciens partent


def test_J_E1_erreur_inattendue_trace_au_journal_pas_a_l_ecran(tmp_path, monkeypatch, capsys):
    jpeg(tmp_path / "src" / "Nom_Prive.jpg")
    db = str(tmp_path / "i.db")

    def boum(db_, run, batch, exe):
        raise sqlite3.OperationalError("database is locked")
    monkeypatch.setattr(I, "exif_pass", boum)
    with pytest.raises(sqlite3.OperationalError) as ex:
        I.main_args(["scan", str(tmp_path / "src"), "--db", db])
    t = lire(journaux(tmp_path)[-1])
    assert "ERREUR INATTENDUE" in t and "Traceback" in t and "database is locked" in t
    assert "DB Browser" in J.expliquer(ex.value)
    # par trier.py : message clair, chemin du journal, aucune trace ni nom de photo à l'écran
    r = subprocess.run([sys.executable, "-c", f"""
import sys, sqlite3
sys.path.insert(0, {BASE!r})
sys.argv = ["trier.py", "scan", {str(tmp_path / 'src')!r}, "--db", {db!r}]
from tri_photos import inventaire as I
def boum(*a): raise sqlite3.OperationalError("disk I/O error")
I.exif_pass = boum
import runpy
runpy.run_path({TRIER!r}, run_name="__main__")
"""], capture_output=True, encoding="utf-8", errors="replace")
    assert r.returncode == 1
    assert "disque de la base inaccessible" in r.stderr and "journal" in r.stderr
    assert "Traceback" not in r.stderr + r.stdout and "Nom_Prive" not in r.stderr + r.stdout


def test_J_E2_dossier_du_journal_impossible_la_commande_continue(tmp_path, capsys):
    jpeg(tmp_path / "src" / "a.jpg")
    (tmp_path / "journaux").write_text("un FICHIER à la place du dossier")
    db = str(tmp_path / "i.db")
    I.main_args(["scan", str(tmp_path / "src"), "--db", db])     # ne lève rien
    err = capsys.readouterr().err
    assert "journal désactivé" in err
    c = sqlite3.connect(db)
    assert c.execute("SELECT COUNT(*) FROM files").fetchone()[0] == 1
    c.close()


def test_J_E3_chaque_ligne_est_ecrite_tout_de_suite(tmp_path):
    open(tmp_path / "i.db", "w").close()                         # le journal suit une base qui existe
    J.demarrer("essai", str(tmp_path / "i.db"), [])
    J.entree()
    try:
        print("ligne témoin")
        t = lire(journaux(tmp_path)[-1])                          # pendant la commande, sans attendre la fin
        assert "ligne témoin" in t
    finally:
        J.sortie(None)


def test_J_A4_progression_dernier_etat_seulement(tmp_path):
    open(tmp_path / "i.db", "w").close()                         # le journal suit une base qui existe
    J.demarrer("essai", str(tmp_path / "i.db"), [])
    J.entree()
    try:
        sys.stdout.write("\r  exif : 1 / 3")
        sys.stdout.write("\r  exif : 3 / 3\n")
    finally:
        J.sortie(None)
    t = lire(journaux(tmp_path)[-1])
    assert "exif : 3 / 3" in t and "exif : 1 / 3" not in t
    assert sys.stdout is sys.__stdout__ or not isinstance(sys.stdout, J._Copie)   # écran rendu tel quel


def test_J_A5_commande_appelee_par_une_autre_un_seul_journal(tmp_path, capsys):
    open(tmp_path / "i.db", "w").close()                         # le journal suit une base qui existe
    @S.ferme_bases
    def interne(argv=None):
        J.demarrer("interne", str(tmp_path / "i.db"), [])
        print("dans l'interne")

    @S.ferme_bases
    def externe(argv=None):
        J.demarrer("externe", str(tmp_path / "i.db"), [])
        interne()
        print("après l'interne")
    externe()
    (j,) = journaux(tmp_path)
    t = lire(j)
    assert "commande : externe" in t and "dans l'interne" in t and "après l'interne" in t and t.count("FIN :") == 1


def test_J_7_messages_sqlite_clairs():
    assert "DB Browser" in J.expliquer(sqlite3.OperationalError("database is locked"))
    assert "disque de la base" in J.expliquer(sqlite3.OperationalError("disk I/O error"))
    assert "abîmée" in J.expliquer(sqlite3.DatabaseError("database disk image is malformed"))
    assert J.expliquer(ValueError("x")) == "ValueError"


# ============================================================================= bilan

def test_B_N1_bilan_nombres_seulement_et_base_intacte(base, capsys):
    db, lib = base
    app(db)
    c = sqlite3.connect(db)
    c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    avant = "\n".join(c.iterdump())
    c.close()
    BL.main(["--db", db])
    out = capsys.readouterr().out
    assert "Par disque ou dossier scanné" in out and "TOTAL" in out and "Plan" in out and "session" in out
    assert "IMG_A" not in out                                     # aucun nom de fichier
    c = sqlite3.connect(db)
    assert "\n".join(c.iterdump()) == avant                       # lecture seule (fichier ET journal -wal)
    c.close()


def test_B_A2_scan_interrompu_signale_ce_qui_reste(tmp_path, monkeypatch, capsys):
    jpeg(tmp_path / "src" / "a.jpg")
    db = str(tmp_path / "i.db")
    monkeypatch.setattr(I, "exif_pass", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(SystemExit):
        I.main_args(["scan", str(tmp_path / "src"), "--db", db])
    capsys.readouterr()
    BL.main(["--db", db])
    out = capsys.readouterr().out
    assert "INTERROMPU" in out and "sans métadonnées" in out


def test_B_A3_exemples_sur_demande(tmp_path, monkeypatch, capsys):
    jpeg(tmp_path / "src" / "Nom_Visible.jpg")
    db = str(tmp_path / "i.db")
    monkeypatch.setattr(I, "exif_pass", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(SystemExit):
        I.main_args(["scan", str(tmp_path / "src"), "--db", db])
    capsys.readouterr()
    BL.main(["--db", db])
    assert "Nom_Visible" not in capsys.readouterr().out
    BL.main(["--db", db, "--exemples", "3"])
    assert "Nom_Visible" in capsys.readouterr().out


def test_B_E1_base_absente(tmp_path):
    with pytest.raises(SystemExit) as ex:
        BL.main(["--db", str(tmp_path / "rien.db")])
    assert "Base introuvable" in str(ex.value)


def test_B_E2_lit_pendant_qu_une_commande_ecrit(base, capsys):
    db, lib = base
    w = sqlite3.connect(db)
    w.execute("BEGIN IMMEDIATE")                                   # une commande tient l'écriture
    try:
        BL.main(["--db", db])
    finally:
        w.rollback()
        w.close()
    assert "TOTAL" in capsys.readouterr().out


# ============================================================================= exports

def _csv(p):
    with open(p, encoding="utf-8-sig", newline="") as f:
        return list(csv.reader(f, delimiter=";"))


def test_X_N1_exports_excel_et_jamais_d_ecrasement(base, capsys):
    db, lib = base
    p1, n = X.exporter(db, "doublons")
    p2, _ = X.exporter(db, "doublons")
    assert p1 != p2 and os.path.isfile(p1) and os.path.isfile(p2)
    assert open(p1, "rb").read(3) == b"\xef\xbb\xbf"               # BOM : accents lisibles par Excel
    rows = _csv(p1)
    assert rows[0][0].startswith("copie en trop") and n == len(rows) - 1 == 1
    assert os.path.dirname(p1) == os.path.join(os.path.dirname(os.path.abspath(db)), "exports")


@pytest.mark.parametrize("liste", X.LISTES)
def test_X_N2_chaque_liste_s_exporte(base, capsys, liste):
    db, lib = base
    p, n = X.exporter(db, liste)
    assert _csv(p)[0]                                              # au moins l'entête


def test_X_A3_plan_perime_refuse(base, capsys):
    db, lib = base
    c = sqlite3.connect(db)
    S.bump(c, "inventaire")
    c.commit()
    c.close()
    with pytest.raises(SystemExit) as ex:
        X.exporter(db, "exclus")
    assert "PÉRIMÉ" in str(ex.value)
    assert X.exporter(db, "erreurs")[1] >= 0                       # les listes hors plan restent possibles


def test_X_5_formules_neutralisees():
    assert X.cellule("=HYPERLINK(\"x\")") == "'=HYPERLINK(\"x\")"
    assert X.cellule("+33 6") == "'+33 6" and X.cellule("-a") == "'-a" and X.cellule("@b") == "'@b"
    assert X.cellule("C:\\Photos\\a.jpg") == "C:\\Photos\\a.jpg" and X.cellule(None) == ""


def test_X_E1_noms_pieges(tmp_path, capsys):
    noms = ["a;b.jpg", "gui'llemet.jpg", "=formule.jpg"] + ([] if os.name == "nt" else ['gui"llemet.jpg'])
    for nom in noms:                                               # « " » est interdit dans un nom sous Windows
        jpeg(tmp_path / "src" / nom, color=(len(nom), 1, 1), DateTimeOriginal="2020:01:01 10:00:00")
    db = str(tmp_path / "i.db")
    I.main_args(["scan", str(tmp_path / "src"), "--db", db])
    C.main_args(["plan", "--db", db, "--regles", rules(tmp_path, racine=str(tmp_path / "P")),
                 "--csv", str(tmp_path / "plan.csv")])
    c = sqlite3.connect(db)
    c.execute("INSERT INTO errors VALUES (1, ?, 'exif', '=1+1')", (str(tmp_path / "src" / "a;b.jpg"),))
    c.commit()
    c.close()
    p, n = X.exporter(db, "erreurs", tous=True)
    rows = _csv(p)
    assert any(r[3].endswith("a;b.jpg") for r in rows[1:]) and any(r[4] == "'=1+1" for r in rows[1:])
    # chaque nom piégé ressort tel quel (le « = » en tête d'un NOM n'est pas en tête de cellule : chemin complet)
    c = sqlite3.connect(db)
    chemins = {os.path.basename(r[0]) for r in c.execute("SELECT src FROM plan")}
    c.close()
    assert set(noms) <= chemins
    import tempfile
    cible = os.path.join(tempfile.mkdtemp(), "noms.csv")
    with open(cible, "w", newline="", encoding="utf-8-sig") as f:
        import csv as _c
        _c.writer(f, delimiter=";").writerows([[X.cellule(os.path.join("C:", n))] for n in noms]
                                               + [[X.cellule(n)] for n in noms])
    lus = {r[0] for r in _csv(cible)}
    assert {os.path.join("C:", n) for n in noms} <= lus                     # guillemets, ; et apostrophes intacts
    assert "'=formule.jpg" in lus                                         # un nom NU qui commence par = : neutralisé


def test_X_E2_dossier_d_export_impossible(base, capsys):
    db, lib = base
    open(os.path.join(os.path.dirname(db), "exports"), "w").write("un fichier, pas un dossier")
    with pytest.raises(SystemExit) as ex:
        X.main(["erreurs", "--db", db])
    assert "Export impossible" in str(ex.value)


def test_X_A4_telephone_absents_detaille(base, capsys, monkeypatch):
    db, lib = base
    monkeypatch.setattr(C, "phone_orphans",
                        lambda db_, plan, details=None: details.append(("absent du PC", "android://S/sdcard/x.jpg")))
    p, n = X.exporter(db, "telephone_absents")
    assert n == 1 and _csv(p)[1] == ["absent du PC", "android://S/sdcard/x.jpg"]


# ============================================================================= reprise de scan

def test_R_N1_reprise_sans_recompter_avec_le_total_connu(tmp_path, capsys):
    for i in range(3):
        jpeg(tmp_path / "src" / f"{i}.jpg", color=(i, 2, 2))
    db = str(tmp_path / "i.db")
    I.main_args(["scan", str(tmp_path / "src"), "--db", db])
    capsys.readouterr()
    I.main_args(["scan", str(tmp_path / "src"), "--db", db, "--sans-comptage"])
    out = capsys.readouterr().out
    assert "Comptage sauté : environ 3 fichiers" in out
    assert "rien à lire" in out and "rien à calculer" in out          # tout était déjà fait, et c'est dit


def test_R_A1_exclusions_retenues_pour_rescanner(tmp_path):
    jpeg(tmp_path / "src" / "a.jpg")
    jpeg(tmp_path / "src" / "Windows" / "b.jpg")
    db = str(tmp_path / "i.db")
    I.main_args(["scan", str(tmp_path / "src"), "--db", db, "--exclure", str(tmp_path / "src" / "Windows")])
    c = sqlite3.connect(db)
    assert I.exclusions_connues(c, [I.normalize_root(str(tmp_path / "src"))]) == [str(tmp_path / "src" / "Windows")]
    assert I.exclusions_connues(c, [str(tmp_path / "ailleurs")]) == []
    c.close()


def test_R_A2_assistant_reprend_avec_les_memes_exclusions(tmp_path, monkeypatch):
    from tri_photos import assistant as A
    jpeg(tmp_path / "src" / "a.jpg")
    jpeg(tmp_path / "src" / "Windows" / "b.jpg")
    db = str(tmp_path / "i.db")
    I.main_args(["scan", str(tmp_path / "src"), "--db", db, "--exclure", str(tmp_path / "src" / "Windows")])
    a = A.Assistant.__new__(A.Assistant)
    a.db, a.dbarg = db, ["--db", db]
    monkeypatch.setattr(A, "yes", lambda *a, **k: True)
    argv = a._scan_argv([I.normalize_root(str(tmp_path / "src"))], reprise=True)
    assert argv[argv.index("--exclure") + 1] == str(tmp_path / "src" / "Windows") and "--sans-comptage" in argv
    monkeypatch.setattr(A, "yes", lambda *a, **k: False)              # l'utilisateur ne veut plus les exclure
    assert "--exclure" not in a._scan_argv([I.normalize_root(str(tmp_path / "src"))])


def test_R_E1_reprise_disque_absent_propose_sans_lui(tmp_path, monkeypatch, capsys):
    from tri_photos import assistant as A
    a = A.Assistant.__new__(A.Assistant)
    a.db, a.dbarg = str(tmp_path / "i.db"), []
    lances = []
    monkeypatch.setattr(A, "run", lambda mod, argv: lances.append(argv) or 0)
    monkeypatch.setattr(A, "pause", lambda: None)
    monkeypatch.setattr(A, "yes", lambda *a, **k: True)
    (tmp_path / "D").mkdir()
    a.reprendre({"interrupted": [str(tmp_path / "D"), str(tmp_path / "Absent")], "sources": []})
    out = capsys.readouterr().out
    assert "Pas accessible" in out and str(tmp_path / "Absent") in out
    assert lances and str(tmp_path / "Absent") not in lances[0] and str(tmp_path / "D") in lances[0]


def test_R_A3_vieille_base_sans_colonnes(tmp_path, capsys):
    """Base créée avant cette version : les colonnes sont ajoutées au premier scan, rien ne casse."""
    db = str(tmp_path / "i.db")
    c = sqlite3.connect(db)
    c.executescript(I.SCHEMA)                                     # schéma d'avant : runs sans exclure/total
    assert not {"exclure", "total"} & {r[1] for r in c.execute("PRAGMA table_info(runs)")}
    c.close()
    jpeg(tmp_path / "src" / "a.jpg")
    I.main_args(["scan", str(tmp_path / "src"), "--db", db])
    c = sqlite3.connect(db)
    assert {"exclure", "total"} <= {r[1] for r in c.execute("PRAGMA table_info(runs)")}
    c.close()


def test_J_A6_premier_scan_dossier_cree_en_cours_de_route(tmp_path):
    """Première utilisation : travail\\ n'existe pas ; le scan le crée, et le journal arrive avec son en-tête."""
    jpeg(tmp_path / "src" / "a.jpg")
    db = tmp_path / "travail" / "inventaire.db"
    assert trier("scan", tmp_path / "src", "--db", db).returncode == 0
    (j,) = journaux(tmp_path / "travail")
    t = lire(j)
    assert t.index("commande : scan") < t.index("1/3 Parcours") and "FIN : terminé" in t


def test_J_E4_commande_refusee_avant_tout_ne_cree_rien(tmp_path):
    r = trier("plan", "--db", tmp_path / "nulle_part" / "i.db")
    assert r.returncode != 0
    assert not (tmp_path / "nulle_part").exists()


def test_X_A5_telephone_absents_vrai_calcul(base, capsys):
    """Sans simulation : un contenu présent seulement sur le téléphone sort dans la liste, avec son chemin."""
    db, lib = base
    c = sqlite3.connect(db)
    c.execute("""INSERT INTO files (path, root, dir, name, ext, size, mtime, kind, sha256, magic, seen_run)
                 VALUES ('android://S1/sdcard/DCIM/x.jpg', 'android://S1', 'android://S1/sdcard/DCIM', 'x.jpg', '.jpg',
                         10, 0, 'photo', 'abc123', 'jpeg', 1)""")
    c.commit()
    c.close()
    p, n = X.exporter(db, "telephone_absents")
    assert n == 1 and _csv(p)[1][1] == "android://S1/sdcard/DCIM/x.jpg" and "absent du PC" in _csv(p)[1][0]


# ============================================================================= relecture hostile n° 2

def test_V1_db_mal_tapee_dans_un_dossier_existant_ne_cree_rien(tmp_path):
    (tmp_path / "Phototheque").mkdir()
    for argv in (["bilan", "--db", tmp_path / "Phototheque" / "x.db"],
                 ["menage", "etat", "--db", tmp_path / "Phototheque" / "x.db"]):
        r = trier(*argv)
        assert r.returncode != 0
    assert os.listdir(tmp_path / "Phototheque") == []


def test_V2_ctrl_c_au_pire_moment_ne_deteint_pas_sur_la_suite(tmp_path, monkeypatch):
    @S.ferme_bases
    def un(argv=None):
        J.demarrer("un", str(tmp_path / "i.db"), [])

    open(tmp_path / "i.db", "w").close()
    real = S.fermer_bases

    def coupe(*a):
        raise KeyboardInterrupt
    monkeypatch.setattr(S, "fermer_bases", coupe)
    with pytest.raises(KeyboardInterrupt):
        un()
    monkeypatch.setattr(S, "fermer_bases", real)
    assert not isinstance(sys.stdout, J._Copie) and J._etat["profondeur"] == 0

    @S.ferme_bases
    def deux(argv=None):
        J.demarrer("deux", str(tmp_path / "i.db"), [])
        print("ligne de deux")
    deux()
    t = lire([p for p in journaux(tmp_path) if p.endswith("_deux.log")][0])
    assert "ligne de deux" in t and "FIN : terminé" in t


def test_V3_le_journal_montre_est_celui_de_la_commande(tmp_path, capsys):
    from tri_photos import assistant as A
    open(tmp_path / "i.db", "w").close()

    @S.ferme_bases
    def un(argv=None):
        J.demarrer("un", str(tmp_path / "i.db"), [])
    un()
    assert J.dernier()
    A.run("bilan", ["--option-inconnue"])                           # refusée par argparse, avant tout journal
    assert J.dernier() is None
    assert "détail dans le journal" not in capsys.readouterr().out


def test_V4_base_d_un_autre_pc_jamais_modifiee(tmp_path, monkeypatch):
    jpeg(tmp_path / "src" / "a.jpg")
    db = str(tmp_path / "i.db")
    monkeypatch.setenv("TRIPHOTOS_MACHINE_ID", "AUTRE-PC")
    I.main_args(["scan", str(tmp_path / "src"), "--db", db])
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE runs2 AS SELECT id, started, roots, finished FROM runs")
    c.executescript("DROP TABLE runs; ALTER TABLE runs2 RENAME TO runs;")        # base d'avant cette version
    c.commit()
    avant = "\n".join(c.iterdump())
    c.close()
    monkeypatch.setenv("TRIPHOTOS_MACHINE_ID", "CE-PC")
    with pytest.raises(SystemExit):
        I.main_args(["rapport", "--db", db])
    c = sqlite3.connect(db)
    assert "\n".join(c.iterdump()) == avant
    c.close()


def test_V5_export_interrompu_ne_laisse_rien(base, capsys, monkeypatch):
    db, lib = base

    def lignes_coupees(*a, **k):
        def gen():
            yield ["une ligne"]
            raise KeyboardInterrupt
        return ["entête"], gen()
    monkeypatch.setattr(X, "lignes", lignes_coupees)
    with pytest.raises(KeyboardInterrupt):
        X.exporter(db, "erreurs")
    d = os.path.join(os.path.dirname(db), "exports")
    assert os.listdir(d) == []


def test_V6_bilan_montre_les_exclusions(tmp_path, capsys):
    jpeg(tmp_path / "src" / "a.jpg")
    (tmp_path / "src" / "Ancien").mkdir()
    db = str(tmp_path / "i.db")
    I.main_args(["scan", str(tmp_path / "src"), "--db", db, "--exclure", str(tmp_path / "src" / "Ancien")])
    capsys.readouterr()
    BL.main(["--db", db])
    assert str(tmp_path / "src" / "Ancien") in capsys.readouterr().out


def test_B_A4_telephone_sans_metadonnees_attendues(base, capsys):
    """Données réelles : un téléphone n'a jamais de métadonnées sur place ; le bilan ne doit pas réclamer un rescan."""
    db, lib = base
    c = sqlite3.connect(db)
    for i, d in enumerate(("DCIM", "Pictures")):
        c.execute("""INSERT INTO files (path, root, dir, name, ext, size, mtime, kind, sha256, magic, seen_run)
                     VALUES (?, ?, ?, 'x.jpg', '.jpg', 10, 0, 'photo', ?, 'jpeg', 1)""",
                  (f"android://SER1/sdcard/{d}/x.jpg", f"android://SER1/sdcard/{d}", f"android://SER1/sdcard/{d}",
                   f"sha{i}"))
    c.commit()
    c.close()
    BL.main(["--db", db])
    out = capsys.readouterr().out
    lignes = [l for l in out.splitlines() if "téléphone SER1" in l]
    assert len(lignes) == 1 and "—" in lignes[0]                    # un téléphone = une ligne, sans métadonnées
    assert "sans métadonnées" not in out


def test_X_A6_erreurs_de_copie(base, capsys):
    db, lib = base
    app(db)
    c = sqlite3.connect(db)
    c.execute("INSERT INTO journal (session, src, dest, status, message) VALUES (1, 'C:/a.jpg', 'P/a.jpg', 'erreur', "
              "'copie différente de l''original')")
    c.commit()
    c.close()
    p, n = X.exporter(db, "copies_erreurs")
    assert n == 1 and _csv(p)[1][:4] == ["1", "RÉELLE", "", "C:/a.jpg"]


# ============================================================================= relecture hostile n° 3

AUTRE_FENETRE = """
import sys; sys.path.insert(0, %r)
from tri_photos import socle as S
try:
    with S.Verrou(sys.argv[1]):
        print("VERROU_PRIS")
except SystemExit:
    print("REFUSE")
""" % BASE


def test_V7_base_neuve_verrouillee_des_sa_creation(tmp_path):
    """Premier scan (base créée en cours de commande) : une autre fenêtre ne peut pas écrire en même temps."""
    db = str(tmp_path / "i.db")
    with S.Verrou(db):                                             # comme scan : base absente à l'entrée
        assert not os.path.exists(db + ".lock")                   # rien de créé tant que la base n'existe pas
        c = I.open_db(db)                                         # la base est créée -> verrou pris
        try:
            r = subprocess.run([sys.executable, "-c", AUTRE_FENETRE, db], capture_output=True, encoding="utf-8")
            assert "REFUSE" in r.stdout, r.stdout + r.stderr
        finally:
            c.close()
    r = subprocess.run([sys.executable, "-c", AUTRE_FENETRE, db], capture_output=True, encoding="utf-8")
    assert "VERROU_PRIS" in r.stdout                               # et relâché à la fin


def test_V8_erreur_de_copie_reglee_depuis_pas_listee(base, capsys):
    db, lib = base
    app(db)
    c = sqlite3.connect(db)
    c.execute("INSERT INTO journal (session, src, dest, status, message) VALUES (1,'C:/a.jpg','P/a.jpg','erreur','disque')")
    c.execute("INSERT INTO journal (session, src, dest, status, message) VALUES (1,'C:/a.jpg','P/a.jpg','copie',NULL)")
    c.execute("INSERT INTO journal (session, src, dest, status, message) VALUES (1,'C:/b.jpg','P/b.jpg','erreur','disque')")
    c.commit()
    c.close()
    p, n = X.exporter(db, "copies_erreurs")
    assert n == 1 and _csv(p)[1][3] == "C:/b.jpg"
    BL.main(["--db", db])
    assert "erreurs encore à régler : 1" in capsys.readouterr().out


def test_V9_bilan_n_affiche_que_les_exclusions_en_vigueur(base, capsys):
    db, lib = base
    c = sqlite3.connect(db)
    I._migrer_runs(c)
    c.execute("INSERT INTO runs (started, roots, exclure, finished) VALUES ('2020', ?, ?, '2020')",
              (json.dumps(["C:\\R"]), json.dumps(["C:\\R\\Ancien"])))
    c.execute("INSERT INTO runs (started, roots, exclure, finished) VALUES ('2021', ?, '[]', '2021')",
              (json.dumps(["C:\\R"]),))
    c.commit()
    c.close()
    BL.main(["--db", db])
    assert "Ancien" not in capsys.readouterr().out


# ============================================================================= causes d'erreur (scan 94, données réelles)

@pytest.mark.parametrize("message, cause", [
    # N : le chemin contient un mot-clé, il ne doit pas décider de la cause
    ("même fichier physique que C:\\Users\\c\\uv\\cache\\anthropic\\types\\gateway_timeout_error.py",
     "même fichier par un autre chemin"),
    ("même fichier physique que \\\\nas\\photos\\verrouillé.jpg", "même fichier par un autre chemin"),
    ("même fichier physique que android://ABC123/DCIM/timeout.jpg", "même fichier par un autre chemin"),
    ("FileNotFoundError: [Errno 2] No such file or directory: 'C:\\\\IE\\\\timeout[1].png'", "fichier disparu"),
    ("[WinError 5] Accès refusé: 'C:\\\\ProgramData\\\\timeout'", "accès refusé"),
    ("PermissionError: [WinError 5] Accès refusé: \"C:\\\\l'été\\\\timeout\"", "accès refusé"),
    ("PermissionError: [Errno 13] Permission denied: '/tmp/l\\'x/timeout'", "accès refusé"),
    # N : exiftool « File not found » = fichier disparu entre le parcours et la lecture
    ("Error: File not found - C:/Users/c/Packages/TempState/TileCache.bin", "fichier disparu"),
    # A : apostrophe française avant le chemin, mot-clé gardé
    ("[WinError 21] Le périphérique n'est pas prêt: 'E:\\\\timeout'", "disque non prêt"),
    ("[WinError 1117] La demande n'a pas pu être exécutée en raison d'une erreur d'E/S: 'D:\\\\timeout'",
     "erreur disque (E/S)"),
    ("RuntimeError: exiftool s'est arrêté", "exiftool arrêté"),
    # N : les vrais délais restent des délais
    ("TimeoutError: exiftool sans réponse après 60s", "délai dépassé"),
    ("TimeoutExpired: Command 'adb' timed out after 600 seconds", "délai dépassé"),
    ("illisible (verrouillé ? droits ?) : retenté au prochain scan", "illisible (verrouillé, droits)"),
    # N : chemin POSIX sans guillemets (tests sous Linux/macOS) ; « lien/jonction », « E/S » restent
    ("même fichier physique que /tmp/pytest/src/timeout.py", "même fichier par un autre chemin"),
    ("même fichier physique : 3 fichiers de ce dossier déjà vus par un autre chemin, ex. "
     "C:\\uv\\timeout.py = C:\\uv\\b\\timeout.py", "même fichier par un autre chemin"),
    ("ls: /sdcard/Android/data: Permission denied", "accès refusé"),                    # Fable n° 4
    ("ls: /sdcard/x: No such file or directory", "fichier disparu"),
    # E : vide, absent, inconnu (même avec un mot-clé dans le chemin)
    ("", "autre"), (None, "autre"), ("quelque chose d'inconnu - C:/a/timeout", "autre"),
])
def test_C_cause_ne_depend_pas_du_chemin(message, cause):
    assert BL.categorie_erreur(message) == cause


@pytest.mark.skipif(shutil.which("exiftool") is None, reason="exiftool absent")
def test_C_export_erreurs_cause_d_un_alias_timeout(tmp_path):
    """Bout en bout : un vrai lien dur nommé « timeout.py » sort en « même fichier par un autre chemin »."""
    src = tmp_path / "src"
    (src / "a").mkdir(parents=True)
    (src / "a" / "timeout.py").write_text("x")
    try:
        os.link(src / "a" / "timeout.py", src / "timeout.py")
    except OSError:
        pytest.skip("liens durs indisponibles")
    db = tmp_path / "i.db"
    r = trier("scan", str(src), "--db", str(db))
    assert r.returncode == 0, r.stdout + r.stderr
    c = sqlite3.connect(db)
    msgs = [m for (m,) in c.execute("SELECT message FROM errors WHERE stage='alias'")]
    c.close()
    assert msgs and all(BL.categorie_erreur(m) == "même fichier par un autre chemin" for m in msgs)


def test_C_poids_des_alias_regroupes():
    """Les comptes par cause sont en FICHIERS : une ligne d'alias regroupés vaut son nombre (Fable n° 7)."""
    m = "même fichier physique : 37 fichiers de ce dossier déjà vus par un autre chemin, ex. C:\\a\\x = C:\\b\\x"
    assert BL.poids_erreur(m) == 37
    assert BL.poids_erreur("même fichier physique que C:\\a\\37 fichiers x") == 1
    assert BL.poids_erreur("accès refusé") == 1 and BL.poids_erreur(None) == 1
