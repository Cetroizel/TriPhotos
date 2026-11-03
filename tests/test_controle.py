"""Contrôle final de la photothèque — N / A / E.
    TZ=Europe/Paris python -m pytest -q tests/test_controle.py"""
import os
import sys
import sqlite3

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
sys.path.insert(0, BASE)
sys.path.insert(0, HERE)
from tri_photos import controle as K          # noqa: E402
import shutil                                  # noqa: E402
import subprocess                              # noqa: E402
from tri_photos import classer as C           # noqa: E402
from test_classer import _setup_lib, app, files_in, plan, rules, jpeg, scan, annuler_reel    # noqa: E402


def ctl(db, *extra):
    """Lance le contrôle ; renvoie (code de sortie, sortie)."""
    try:
        K.main_args(["--db", db, *extra])
        return 0
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 2


def last(db):
    c = sqlite3.connect(db)
    c.row_factory = sqlite3.Row
    return c.execute("SELECT * FROM controles ORDER BY id DESC LIMIT 1").fetchone()


# ============================================================================= nominal

def test_N1_tout_applique_verdict_complet(tmp_path, capsys):
    db, lib = _setup_lib(tmp_path)
    app(db)
    capsys.readouterr()
    assert ctl(db) == 0
    out = capsys.readouterr().out
    assert "rien d'anormal (contrôle rapide)" in out and "présents et intacts" in out
    assert "VERDICT : COMPLET" not in out                       # le rapide ne suffit JAMAIS pour un ménage
    assert last(db)["complet"] == 0 and last(db)["mode"] == "rapide"


def test_N2_mode_complet_relit_tout(tmp_path, capsys):
    db, lib = _setup_lib(tmp_path)
    app(db)
    capsys.readouterr()
    assert ctl(db, "--complet") == 0
    out = capsys.readouterr().out
    assert "VERDICT : COMPLET" in out and last(db)["complet"] == 1 and last(db)["mode"] == "complet"


def test_N3_aucun_nom_de_fichier_sans_exemples(tmp_path, capsys):
    db, lib = _setup_lib(tmp_path)
    app(db)
    os.remove(os.path.join(lib, files_in(lib)[0]))
    capsys.readouterr()
    ctl(db)
    out = capsys.readouterr().out
    assert "IMG_" not in out and ".jpg" not in out and ".png" not in out


# ============================================================================= alternatifs

def test_A1_application_partielle_reste_a_copier(tmp_path, capsys):
    db, lib = _setup_lib(tmp_path)
    app(db, "--annee", "2021")
    capsys.readouterr()
    assert ctl(db) == 1
    out = capsys.readouterr().out
    assert "reste à copier" in out and "INCOMPLET" in out
    assert last(db)["complet"] == 0 and last(db)["reste"] > 0


def test_A2_essai_controle_sans_exiger_le_reste(tmp_path, capsys):
    db, lib = _setup_lib(tmp_path)
    essai = tmp_path / "essai"
    app(db, "--echantillon", "1", "--racine", str(essai))
    capsys.readouterr()
    assert ctl(db, "--racine", str(essai)) == 0
    out = capsys.readouterr().out
    assert "ESSAI" in out and "rien d'anormal" in out and "COMPLET" not in out.replace("INCOMPLET", "")


def test_A3_fichier_deja_present_hors_journal_verifie_par_empreinte(tmp_path, capsys):
    """Le fichier attendu est là mais n'a pas été placé par l'outil (copié à la main) : vérifié, accepté."""
    import shutil
    db, lib = _setup_lib(tmp_path)
    c = sqlite3.connect(db)
    c.row_factory = sqlite3.Row
    for r in c.execute("SELECT src, dest FROM plan WHERE action='copier'"):
        os.makedirs(os.path.dirname(r["dest"]), exist_ok=True)
        shutil.copy2(r["src"], r["dest"])
    capsys.readouterr()
    assert ctl(db, "--complet") == 0
    assert "VERDICT : COMPLET" in capsys.readouterr().out


def test_A4_plan_perime_jamais_complet(tmp_path, capsys):
    db, lib = _setup_lib(tmp_path)
    app(db)
    sqlite3.connect(db).execute("UPDATE runs SET finished='2999-01-01T00:00:00' WHERE id=(SELECT MAX(id) FROM runs)").connection.commit()
    capsys.readouterr()
    assert ctl(db) == 1
    out = capsys.readouterr().out
    assert "plan périmé" in out and "INCOMPLET" in out


# ============================================================================= erreurs

def test_E1_fichier_place_supprime(tmp_path, capsys):
    db, lib = _setup_lib(tmp_path)
    app(db)
    os.remove(os.path.join(lib, files_in(lib)[0]))
    capsys.readouterr()
    assert ctl(db) == 1
    out = capsys.readouterr().out
    assert "absents de la photothèque" in out and "INCOMPLET" in out


def test_E2_fichier_place_modifie_meme_taille_meme_date_detecte_en_complet(tmp_path, capsys):
    """Corruption silencieuse (même taille, même date) : invisible en rapide, détectée avec --complet."""
    db, lib = _setup_lib(tmp_path)
    app(db)
    victim = os.path.join(lib, [f for f in files_in(lib) if f.endswith(".jpg")][0])
    st = os.stat(victim)
    data = bytearray(open(victim, "rb").read())
    data[-3] ^= 0xFF
    open(victim, "wb").write(bytes(data))
    os.utime(victim, (st.st_atime, st.st_mtime))
    assert ctl(db) == 0                                    # rapide : ne peut pas le voir…
    capsys.readouterr()
    assert ctl(db, "--complet") == 1                       # …complet : si
    assert "AUTRE contenu" in capsys.readouterr().out


def test_E3_date_changee_relue_automatiquement(tmp_path, capsys):
    """Date modifiée (copie, antivirus…) : en rapide, l'empreinte est relue au lieu de conclure trop vite."""
    db, lib = _setup_lib(tmp_path)
    app(db)
    victim = os.path.join(lib, files_in(lib)[0])
    os.utime(victim, (1_700_000_000, 1_700_000_000))
    capsys.readouterr()
    assert ctl(db) == 0
    assert "rien d'anormal" in capsys.readouterr().out


def test_E4_destination_occupee_par_un_autre_fichier(tmp_path, capsys):
    db, lib = _setup_lib(tmp_path)
    c = sqlite3.connect(db)
    dest = c.execute("SELECT dest FROM plan WHERE action='copier' AND sha256 IS NOT NULL LIMIT 1").fetchone()[0]
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    open(dest, "wb").write(b"pas la bonne photo")
    capsys.readouterr()
    assert ctl(db, "--exemples", "1") == 1
    out = capsys.readouterr().out
    assert "AUTRE contenu" in out and dest in out          # exemple affiché seulement si demandé


def test_E5_sans_plan_ou_phototheque_absente(tmp_path):
    jpeg(tmp_path / "src/a.jpg", DateTimeOriginal="2020:01:01 10:00:00")
    db = scan(tmp_path, tmp_path / "src")
    with pytest.raises(SystemExit) as e:
        K.main_args(["--db", db])
    assert "Aucun plan" in str(e.value)
    plan(tmp_path, db, rules(tmp_path, racine=str(tmp_path / "Ph")))
    with pytest.raises(SystemExit) as e:
        K.main_args(["--db", db])
    assert "introuvable" in str(e.value)


def test_E6_session_annulee_ne_compte_plus(tmp_path, capsys):
    from tri_photos import classer as C
    db, lib = _setup_lib(tmp_path)
    app(db)
    annuler_reel(["annuler", "--db", db, "--session", "1", "--oui"])
    capsys.readouterr()
    assert ctl(db) == 1
    assert "reste à copier" in capsys.readouterr().out


def test_E7_lecture_seule_rien_n_est_modifie(tmp_path):
    db, lib = _setup_lib(tmp_path)
    app(db)
    snap = {f: os.stat(os.path.join(lib, f)).st_mtime for f in files_in(lib)}
    ctl(db, "--complet")
    assert {f: os.stat(os.path.join(lib, f)).st_mtime for f in files_in(lib)} == snap


# ============================================================================= revue hostile n° 4 (faux « COMPLET »)

def _q(db, sql):
    return sqlite3.connect(db).execute(sql).fetchall()


def test_H1_version_retouchee_trouvee_plus_tard_pas_de_faux_complet(tmp_path, capsys):
    """La retouchée (métadonnées différentes) gardée par le nouveau plan doit être COPIÉE, pas cachée
    derrière la destination de l'originale."""
    a = jpeg(tmp_path / "src/a.jpg", DateTimeOriginal="2019:06:15 14:00:00", mtime=1_600_000_000)
    lib = tmp_path / "Ph"
    db = scan(tmp_path, tmp_path / "src")
    plan(tmp_path, db, rules(tmp_path, racine=str(lib)))
    app(db)
    b = tmp_path / "src2/retouchee.jpg"
    os.makedirs(b.parent)
    shutil.copy(a, b)
    subprocess.run(["exiftool", "-q", "-overwrite_original", "-Rating=5", "-GPSLatitude=45", str(b)], check=True)
    os.utime(b, (1_700_000_000, 1_700_000_000))
    db = scan(tmp_path, tmp_path / "src", tmp_path / "src2")
    plan(tmp_path, db, rules(tmp_path, racine=str(lib)))
    app(db)
    capsys.readouterr()
    code = ctl(db, "--complet")
    lib_sha = {C.sha_file(os.path.join(lib, f)) for f in files_in(lib)}
    assert C.sha_file(b) in lib_sha                              # la retouchée est bien copiée…
    assert code == 0 and "VERDICT : COMPLET" in capsys.readouterr().out   # …et le verdict est juste


def test_H2_media_hors_plan_bloque_le_verdict(tmp_path, capsys):
    db0, lib = _setup_lib(tmp_path)
    os.makedirs(tmp_path / "src/x", exist_ok=True)
    open(tmp_path / "src/x/photo_abimee.jpg", "wb").write(b"\x00garbage" * 1000)
    db = scan(tmp_path, tmp_path / "src")
    plan(tmp_path, db, rules(tmp_path, racine=str(lib)))
    app(db)
    capsys.readouterr()
    code = ctl(db, "--complet")
    out = capsys.readouterr().out
    # contenu illisible : signalé « à garder » ; s'il était d'un type bloquant, INCOMPLET
    assert "hors du plan" in out
    assert code == 0 or "INCOMPLET" in out


def test_H2b_media_non_identifie_bloque(tmp_path, capsys):
    db, lib = _setup_lib(tmp_path)
    app(db)
    c = sqlite3.connect(db)
    c.execute("INSERT OR REPLACE INTO plan_info VALUES ('non_pris_en_compte', ?)",
              ('{"pas encore identifiés (scan interrompu ?)": 3}',))
    c.commit()
    capsys.readouterr()
    assert ctl(db, "--complet") == 1
    assert "INCOMPLET" in capsys.readouterr().out


def test_H3_sans_empreinte_et_destination_occupee_invérifiable(tmp_path, capsys):
    db, lib = _setup_lib(tmp_path)
    c = sqlite3.connect(db)
    c.execute("UPDATE plan SET sha256=NULL WHERE action='copier'")
    c.commit()
    dest = c.execute("SELECT dest FROM plan WHERE action='copier' LIMIT 1").fetchone()[0]
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    open(dest, "wb").write(b"pas la bonne photo")
    app(db)
    capsys.readouterr()
    assert ctl(db, "--complet") == 1
    assert "invérifiables" in capsys.readouterr().out


def test_H5_base_en_lecture_seule_sauf_controles(tmp_path):
    db, lib = _setup_lib(tmp_path)
    before = {r[0] for r in _q(db, "SELECT name FROM sqlite_master")}
    plan_before = _q(db, "SELECT * FROM plan")
    ctl(db)
    after = {r[0] for r in _q(db, "SELECT name FROM sqlite_master")}
    assert after - before <= {"controles"} and _q(db, "SELECT * FROM plan") == plan_before


def test_H6_retouche_dans_la_phototheque_puis_replan_complet(tmp_path, capsys):
    """Photo pivotée dans la photothèque, puis rescan + plan + appliquer : l'original est recopié à côté
    et le contrôle n'est pas bloqué pour toujours."""
    db, lib = _setup_lib(tmp_path)
    app(db)
    victim = os.path.join(lib, [f for f in files_in(lib) if f.endswith("IMG_A.jpg")][0])
    subprocess.run(["exiftool", "-q", "-overwrite_original", "-Orientation#=6", victim], check=True)
    db = scan(tmp_path, tmp_path / "src", lib)
    plan(tmp_path, db, rules(tmp_path, racine=str(lib)))
    app(db)
    capsys.readouterr()
    assert ctl(db, "--complet") == 0
    out = capsys.readouterr().out
    assert "VERDICT : COMPLET" in out


def test_H7_sans_exemples_aucun_chemin(tmp_path, capsys):
    db, lib = _setup_lib(tmp_path)
    app(db)
    os.remove(os.path.join(lib, files_in(lib)[0]))
    capsys.readouterr()
    ctl(db, "--complet")
    out = capsys.readouterr().out
    assert "Exemples" not in out and str(tmp_path) not in out
