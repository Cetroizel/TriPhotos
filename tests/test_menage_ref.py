"""Ménage d'un ordinateur à partir de la photothèque et de la sauvegarde d'une base d'un AUTRE ordinateur
(« --reference », lecture seule).  N / A / E.
    TZ=Europe/Paris python -m pytest -q tests/test_menage_ref.py"""
import os
import sys
import json
import shutil
import sqlite3
import argparse
import hashlib

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
from tri_photos import socle as S             # noqa: E402
from tri_photos import controle as K          # noqa: E402
from tri_photos import sauvegarde as B        # noqa: E402
from tri_photos import menage as M            # noqa: E402
from test_classer import _setup_lib, app, scan   # noqa: E402


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def snap(d):
    return {os.path.relpath(os.path.join(dp, f), d): sha(os.path.join(dp, f)) for dp, _, fs in os.walk(d) for f in fs}


@pytest.fixture
def env(tmp_path, monkeypatch, capsys):
    """PC perso : base + photothèque sur le disque familial FAM, contrôle COMPLET, sauvegarde prouvée sur D2.
    Puis le disque familial est branché sur le PC de travail SOUS UNE AUTRE LETTRE (FAM -> FAM2)."""
    fam, work = tmp_path / "FAM", tmp_path / "WORK"
    fam.mkdir()
    (tmp_path / "D2").mkdir()
    monkeypatch.setenv("TRIPHOTOS_MACHINE_ID", "PERSO")
    monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps({str(fam): {"serial": "F1", "label": "Famille"}}))
    monkeypatch.setenv("TRIPHOTOS_DISQUES", json.dumps({str(tmp_path): "d1", str(tmp_path / "D2"): "d2"}))
    monkeypatch.setenv("TRIPHOTOS_BOOT", "1000")
    db_a, lib = _setup_lib(fam)
    app(db_a)
    K.main_args(["--db", db_a, "--complet"])
    bk = str(tmp_path / "D2" / "Sauvegarde")
    B.main([bk, "--db", db_a])
    monkeypatch.setenv("TRIPHOTOS_BOOT", "2000")
    B.main(["--verifier", bk, "--db", db_a])
    # PC de travail : les MÊMES photos (copies) dans ses dossiers, sa propre base
    shutil.copytree(fam / "src", work / "src")
    os.rename(fam, tmp_path / "FAM2")
    fam2 = tmp_path / "FAM2"
    monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps({str(fam2): {"serial": "F1", "label": "Famille"},
                                                        str(work): {"serial": "W1", "label": "Travail"}}))
    monkeypatch.setenv("TRIPHOTOS_MACHINE_ID", "TRAVAIL")
    db_b = scan(work, work / "src")
    monkeypatch.setattr("builtins.input", lambda *a: "ECARTER 1")
    capsys.readouterr()
    return argparse.Namespace(db=db_b, ref=str(fam2 / "i.db"), lib=str(fam2 / "Phototheque"), bk=bk,
                              src=str(work / "src"), work=str(work), tmp=tmp_path)


def mg(e, capsys, *a):
    M.main([*a, "--db", e.db])
    return capsys.readouterr().out


def test_N1_preparer_ecarter_purger_avec_la_base_du_pc_perso(env, capsys, monkeypatch):
    before = snap(env.src)
    lib_before, bk_before = snap(env.lib), snap(env.bk)
    out = mg(env, capsys, "preparer", "--source", env.src, "--reference", env.ref)
    assert "peuvent être écartées         6" in out and "Lot 1 préparé" in out
    mg(env, capsys, "ecarter", "--lot", "1")
    assert snap(env.src) == {}
    q = os.path.join(env.work, S.QUARANTAINE)
    assert sorted(v for k, v in snap(q).items() if not k.endswith(("index.csv", "LISEZ-MOI.txt"))) == sorted(before.values())
    # les contenus sont confiés DANS LE REGISTRE DE LA PHOTOTHÈQUE du PC perso (sa base les protège)
    reg = S._read_registre(os.path.join(env.lib, S.DOSSIER_OUTIL, S.REGISTRE))
    assert set(before.values()) <= {k for k, v in reg.items() if v == "confie"}
    from datetime import datetime, timedelta
    monkeypatch.setattr(M, "maintenant", lambda: datetime.now() + timedelta(days=8))
    monkeypatch.setattr(M, "_tty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *a: "PURGER 1")
    out = mg(env, capsys, "purger", "--lot", "1")
    assert "supprimés définitivement      6" in out
    from test_menage import sans_marqueur
    assert {k: v for k, v in sans_marqueur(env.lib, snap(env.lib)).items() if k in lib_before} \
        == sans_marqueur(env.lib, lib_before) and snap(env.bk) == bk_before


def test_N2_la_base_de_reference_n_est_jamais_modifiee(env, capsys):
    before = open(env.ref, "rb").read()
    mg(env, capsys, "preparer", "--source", env.src, "--reference", env.ref)
    mg(env, capsys, "ecarter", "--lot", "1")
    assert open(env.ref, "rb").read() == before


def test_A1_remettre_sans_la_reference(env, capsys):
    before = snap(env.src)
    mg(env, capsys, "preparer", "--source", env.src, "--reference", env.ref)
    mg(env, capsys, "ecarter", "--lot", "1")
    os.rename(env.ref, env.ref + ".ailleurs")                 # disque familial débranché : remettre reste possible
    mg(env, capsys, "remettre", "--lot", "1")
    assert snap(env.src) == before


def test_E1_controle_de_la_reference_perime_refuse(env, capsys):
    c = sqlite3.connect(env.ref)
    S.bump(c, "phototheque")
    c.commit()
    out = mg(env, capsys, "preparer", "--source", env.src, "--reference", env.ref)
    assert "APERÇU seulement" in out and "base de référence" in out


def test_E2_sauvegarde_absente_rien_n_est_candidat(env, capsys):
    os.rename(env.bk, env.bk + "_debranchee")
    out = mg(env, capsys, "preparer", "--source", env.src, "--reference", env.ref)
    assert "peuvent être écartées         0" in out


def test_E3_reference_introuvable_ou_soi_meme(env, capsys):
    with pytest.raises(SystemExit) as ex:
        mg(env, capsys, "preparer", "--source", env.src, "--reference", env.ref + "x")
    assert "introuvable" in str(ex.value)
    with pytest.raises(SystemExit) as ex:
        mg(env, capsys, "preparer", "--source", env.src, "--reference", env.db)
    assert "Aucune" in str(ex.value) or "cette base-ci" in str(ex.value) or "UNE photothèque" in str(ex.value)


def test_E4_lot_sans_reference_ne_peut_pas_en_prendre_une(env, capsys, monkeypatch):
    mg(env, capsys, "preparer", "--source", env.src, "--reference", env.ref)
    c = sqlite3.connect(env.db)
    c.execute("UPDATE menage_lots SET reference=NULL, reference_base=NULL")
    c.commit()
    with pytest.raises(SystemExit) as ex:
        mg(env, capsys, "ecarter", "--lot", "1", "--reference", env.ref)
    assert "sans base de référence" in str(ex.value)


def test_E5_phototheque_d_une_autre_base_refusee(env, capsys):
    m = os.path.join(env.lib, S.DOSSIER_OUTIL, S.MARQUEUR_P)
    txt = open(m, encoding="utf-8").read().replace("base=", "base=autre")
    open(m, "w", encoding="utf-8").write(txt)
    with pytest.raises(SystemExit) as ex:
        mg(env, capsys, "preparer", "--source", env.src, "--reference", env.ref)
    assert "n'appartient pas" in str(ex.value)


# ============================================================================= revue hostile (R)

def test_R1_disque_de_sauvegarde_sous_une_autre_lettre(env, capsys, monkeypatch):
    os.rename(env.tmp / "D2", env.tmp / "D3")
    monkeypatch.setenv("TRIPHOTOS_DISQUES", json.dumps({str(env.tmp): "d1", str(env.tmp / "D3"): "d2"}))
    v = json.loads(os.environ["TRIPHOTOS_VOLUMES"])
    v[str(env.tmp / "D3")] = {"serial": "B2", "label": "Sauv"}
    monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps(v))
    out = mg(env, capsys, "preparer", "--source", env.src, "--reference", env.ref)
    assert "peuvent être écartées         6" in out


def test_R2_reference_jamais_gardee_d_une_commande_a_l_autre(env, capsys):
    mg(env, capsys, "preparer", "--source", env.src, "--reference", env.ref)
    assert M.REF is None
    with pytest.raises(SystemExit):
        mg(env, capsys, "ecarter", "--lot", "1", "--reference", env.db)          # mauvaise base : refusée
    assert M.REF is None


def test_R3_ancienne_copie_de_la_base_refusee(env, capsys):
    old = str(env.tmp / "ancienne_copie.db")
    src = sqlite3.connect(env.ref)
    dst = sqlite3.connect(old)
    src.backup(dst)
    dst.close()
    mg(env, capsys, "preparer", "--source", env.src, "--reference", env.ref)
    # au PC perso : un contrôle complet plus récent a ÉCHOUÉ (il est noté dans la base ET dans la photothèque)
    cols = [r[1] for r in src.execute("PRAGMA table_info(controles)")]
    row = dict(zip(cols, src.execute("SELECT * FROM controles WHERE mode='complet' ORDER BY rowid DESC LIMIT 1")
                   .fetchone()))
    row["complet"] = 0
    row.pop("id", None)
    cur = src.execute(f"INSERT INTO controles ({','.join(row)}) VALUES ({','.join('?' * len(row))})", list(row.values()))
    src.commit()
    K.estampiller(env.lib, S.base_id_of_P(env.lib), cur.lastrowid, False, S.epoque(src, "phototheque"))
    with pytest.raises(SystemExit):
        mg(env, capsys, "ecarter", "--lot", "1")
    with pytest.raises(SystemExit) as ex:
        mg(env, capsys, "ecarter", "--lot", "1", "--reference", old)
    assert "pas à jour" in str(ex.value)
    assert snap(env.src) != {}


def test_R4_base_dans_une_sauvegarde_refusee(env, capsys):
    copie = [os.path.join(dp, f) for dp, _, fs in os.walk(env.bk) for f in fs if f.startswith("inventaire_")][0]
    with pytest.raises(SystemExit) as ex:
        mg(env, capsys, "preparer", "--source", env.src, "--reference", copie)
    assert "COPIE" in str(ex.value)


def test_R5_compagnon_retrouve_si_la_photothèque_change_de_lettre(env, capsys, monkeypatch):
    open(os.path.join(env.src, "DCIM", "IMG_A.xmp"), "w").write("réglages")
    mg(env, capsys, "preparer", "--source", env.src, "--reference", env.ref)
    mg(env, capsys, "ecarter", "--lot", "1")
    # sauvegarde refaite et prouvée au PC perso (pour l'archive du compagnon)
    monkeypatch.setenv("TRIPHOTOS_MACHINE_ID", "PERSO")
    monkeypatch.setenv("TRIPHOTOS_BOOT", "3000")
    B.main([env.bk, "--db", env.ref])
    monkeypatch.setenv("TRIPHOTOS_BOOT", "4000")
    B.main(["--verifier", env.bk, "--db", env.ref])
    monkeypatch.setenv("TRIPHOTOS_MACHINE_ID", "TRAVAIL")
    # puis le disque familial revient sous une autre lettre (FAM2 -> FAM3)
    fam3 = env.tmp / "FAM3"
    os.rename(env.tmp / "FAM2", fam3)
    monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps({str(fam3): {"serial": "F1", "label": "Famille"},
                                                        env.work: {"serial": "W1", "label": "Travail"}}))
    from datetime import datetime, timedelta
    monkeypatch.setattr(M, "maintenant", lambda: datetime.now() + timedelta(days=8))
    monkeypatch.setattr(M, "_tty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *a: "PURGER 1")
    out = mg(env, capsys, "purger", "--lot", "1", "--reference", str(fam3 / "i.db"))
    assert "supprimés définitivement      7" in out
    assert sqlite3.connect(env.db).execute("SELECT reference FROM menage_lots").fetchone()[0] == str(fam3 / "i.db")


def test_R6_copie_de_la_base_puis_appliquer_au_pc_perso_refusee(env, capsys, monkeypatch):
    old = str(env.tmp / "copie.db")
    src = sqlite3.connect(env.ref)
    dst = sqlite3.connect(old)
    src.backup(dst)
    dst.close()
    # au PC perso : la photothèque change (appliquer/annuler) -> l'estampille est invalidée AVANT
    from tri_photos import classer as C
    S.bump(src, "phototheque")
    src.commit()
    C._invalider(src, env.lib)
    out = mg(env, capsys, "preparer", "--source", env.src, "--reference", old)
    assert "APERÇU seulement" in out and "pas à jour" in out


def test_R7_appliquer_invalide_l_estampille(env, capsys):
    from tri_photos.controle import lire_estampille
    assert lire_estampille(env.lib).get("complet") == "1"
    from tri_photos import classer as C
    c = sqlite3.connect(env.ref)
    C._invalider(c, env.lib)
    assert lire_estampille(env.lib).get("complet") == "0"
