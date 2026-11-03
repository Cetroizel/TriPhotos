"""Manifeste de transfert (créer avant, vérifier après) — N / A / E."""
import os
import sys
import shutil

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from tri_photos import manifeste as M      # noqa: E402


def outil(tmp_path):
    b = tmp_path / "TriPhotos"
    for rel, data in [("copies_telephones/P_X/sdcard/DCIM/a.jpg", b"aaaa"),
                      ("copies_telephones/P_X/sdcard/DCIM/b.mp4", b"bbbbbb"),
                      ("autres_sources/C/Users/x/Images/c.png", b"cc"),
                      ("copies_telephones/P_X/.en_cours/tmp.part~", b"zz"),
                      ("travail/inventaire.db", b"db")]:
        p = b / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    return b


def test_N1_creer_puis_verifier_apres_copie(tmp_path, capsys):
    b = outil(tmp_path)
    M.creer(str(b), str(tmp_path / "absente.db"))
    lines = [l for l in open(b / M.NAME, encoding="utf-8") if not l.startswith("#")]
    assert len(lines) == 3 and not any(".en_cours" in l or "travail" in l for l in lines)
    dest = tmp_path / "ailleurs" / "TriPhotos"
    shutil.copytree(b, dest)
    capsys.readouterr()
    M.verifier(str(dest))
    out = capsys.readouterr().out
    assert "transfert COMPLET" in out and "a.jpg" not in out


def test_A1_empreintes_reprises_de_la_base(tmp_path, capsys):
    import sqlite3
    b = outil(tmp_path)
    db = tmp_path / "i.db"
    c = sqlite3.connect(db)
    c.execute("CREATE TABLE files (path TEXT, size INTEGER, mtime REAL, sha256 TEXT)")
    f = b / "copies_telephones/P_X/sdcard/DCIM/a.jpg"
    c.execute("INSERT INTO files VALUES (?,?,?,?)", (str(f), 4, os.stat(f).st_mtime, M.sha_file(f)))
    c.commit()
    M.creer(str(b), str(db))
    assert "2 empreintes calculées" in capsys.readouterr().out


def test_E1_manquant_et_abime_detectes(tmp_path, capsys):
    b = outil(tmp_path)
    M.creer(str(b), "x")
    os.remove(b / "autres_sources/C/Users/x/Images/c.png")
    (b / "copies_telephones/P_X/sdcard/DCIM/a.jpg").write_bytes(b"aaab")      # même taille, contenu abîmé
    capsys.readouterr()
    with pytest.raises(SystemExit):
        M.verifier(str(b), exemples=1)
    out = capsys.readouterr().out
    assert "MANQUANTS" in out and "DIFFÉRENTS" in out and "INCOMPLET" in out and "c.png" in out


def test_E2_sans_manifeste_ou_sans_dossiers(tmp_path):
    with pytest.raises(SystemExit) as e:
        M.verifier(str(tmp_path))
    assert "Pas de manifeste" in str(e.value)
    with pytest.raises(SystemExit) as e:
        M.creer(str(tmp_path), "x")
    assert "Rien à décrire" in str(e.value)


def test_E3_fichier_en_plus_signale_non_bloquant(tmp_path, capsys):
    b = outil(tmp_path)
    M.creer(str(b), "x")
    (b / "autres_sources/nouveau.jpg").write_bytes(b"n")
    capsys.readouterr()
    M.verifier(str(b))
    out = capsys.readouterr().out
    assert "fichiers en plus" in out and "COMPLET" in out


# ============================================================================= V : relecture Claude Code (nov. 2026)

def test_V1_verdict_dit_ce_qu_il_couvre(tmp_path, capsys):
    """Constat 10 : la base (travail\\) n'est volontairement PAS transférée (une base par ordinateur) ; le
    manifeste le dit en le créant, et le verdict dit exactement ce qu'il couvre."""
    b = outil(tmp_path)
    M.creer(str(b), str(tmp_path / "absente.db"))
    out = capsys.readouterr().out
    assert "ne couvre PAS travail" in out and "Ne supprime jamais le dossier TriPhotos" in out
    os.remove(b / "travail" / "inventaire.db")                    # absente : normal, elle reste sur l'ancien PC
    M.verifier(str(b))
    out = capsys.readouterr().out
    assert "transfert COMPLET" in out and "la base et les règles" in out
