"""Copies inachevées (« .part~ ») de la photothèque : jamais prises pour des photos par le scan.
    TZ=Europe/Paris python -m pytest -q tests/test_partiels.py"""
import os
import sys
import shutil
import sqlite3

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_classer import C, app, jpeg, plan, rules       # noqa: E402
from test_controle import ctl                            # noqa: E402
from test_hostile import rescan, sha                     # noqa: E402
I = C.I


def _lignes(db, sql):
    c = sqlite3.connect(db)
    try:
        return c.execute(sql).fetchall()
    finally:
        c.close()


def _prete(tmp_path):
    """Photothèque marquée où la copie d'IMG_A a échoué en laissant son temporaire complet (cas réel)."""
    src, lib, db = tmp_path / "src", tmp_path / "Phototheque", str(tmp_path / "i.db")
    jpeg(src / "IMG_A.jpg", DateTimeOriginal="2026:05:31 12:40:45")
    jpeg(src / "IMG_B.jpg", color=(1, 1, 1), DateTimeOriginal="2020:06:18 16:58:33")
    rescan(db, src)
    p = plan(tmp_path, db, rules(tmp_path, racine=str(lib)))
    dest = p["IMG_A.jpg"]["dest"]
    app(db, "--annee", "2020")                                       # pose le marqueur de la photothèque
    os.makedirs(os.path.dirname(dest))
    shutil.copy2(src / "IMG_A.jpg", dest + C.PART)
    return src, lib, db, dest


def _plan(tmp_path, db):
    return plan(tmp_path, db, str(tmp_path / "regles.toml"))


def test_P1_reste_complet_l_original_est_recopie_sous_son_vrai_nom(tmp_path, capsys):
    src, lib, db, dest = _prete(tmp_path)
    out = rescan(db, src, lib)
    assert "ⓘ 1 copie(s) inachevée(s)" in out and "IMG_A" not in out  # annoncé, sans aucun nom
    p = _plan(tmp_path, db)
    assert p["IMG_A.jpg"]["action"] == "copier" and p["IMG_A.jpg"]["dest"] == dest
    assert not [n for n in p if n.endswith(C.PART)]
    app(db)
    assert sha(dest) == sha(src / "IMG_A.jpg") and not os.path.exists(dest + C.PART)
    capsys.readouterr()
    assert ctl(db, "--complet") == 0 and "VERDICT : COMPLET" in capsys.readouterr().out


def test_P2_reste_tronque_pas_inventorie(tmp_path):
    src, lib, db, dest = _prete(tmp_path)
    with open(dest + C.PART, "r+b") as f:
        f.truncate(200)
    rescan(db, src, lib)
    assert not _lignes(db, "SELECT 1 FROM files WHERE path LIKE '%.part~'")
    assert _plan(tmp_path, db)["IMG_A.jpg"]["action"] == "copier"


def test_P3_deja_inventorie_par_une_ancienne_version_sort_du_plan(tmp_path, monkeypatch, capsys):
    src, lib, db, dest = _prete(tmp_path)
    with monkeypatch.context() as m:                                 # ancien scan : le reste pris pour une photo
        m.setattr(I, "TEMPORAIRE", "<jamais>")
        I.main_args(["scan", str(src), str(lib), "--db", db])
    assert _plan(tmp_path, db)["IMG_A.jpg"]["action"] == "doublon"   # le défaut d'origine
    rescan(db, src, lib)
    p = _plan(tmp_path, db)
    assert p["IMG_A.jpg"]["action"] == "copier" and not [n for n in p if n.endswith(C.PART)]


def test_P4_hors_phototheque_examine_comme_les_autres(tmp_path):
    src = tmp_path / "src"
    jpeg(src / "IMG_C.jpg", DateTimeOriginal="2021:01:01 10:00:00")
    os.rename(src / "IMG_C.jpg", src / "IMG_C.jpg.part~")
    db = str(tmp_path / "i.db")
    assert "inachevée" not in rescan(db, src)
    assert _lignes(db, "SELECT kind FROM files WHERE name='IMG_C.jpg.part~'") == [("photo",)]


def test_P5_sous_dossier_de_la_phototheque_et_casse(tmp_path):
    src, lib, db, dest = _prete(tmp_path)
    os.rename(dest + C.PART, dest + ".PART~")
    out = rescan(db, os.path.dirname(dest))                          # racine donnée SOUS la photothèque
    assert "ⓘ 1 copie(s) inachevée(s)" in out
    assert not _lignes(db, "SELECT 1 FROM files WHERE LOWER(path) LIKE '%.part~'")


def test_P6_comptage_egal_au_parcours_et_voisins_gardes(tmp_path):
    src, lib, db, dest = _prete(tmp_path)
    jpeg(os.path.join(os.path.dirname(dest), "part~.jpg"))           # nom voisin : une vraie photo
    n = I.count_files([str(lib)], frozenset())
    rescan(db, lib)
    vus = [x for x, in _lignes(db, "SELECT name FROM files WHERE seen_run=(SELECT MAX(id) FROM runs)")]
    assert len(vus) == n and "part~.jpg" in vus


def test_P7_meme_suffixe_que_la_copie_et_reste_jamais_touche(tmp_path):
    assert I.TEMPORAIRE == C.PART
    src, lib, db, dest = _prete(tmp_path)
    avant = sha(dest + C.PART)
    rescan(db, src, lib)
    assert sha(dest + C.PART) == avant                               # le scan n'efface rien
