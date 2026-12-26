"""Ménage (phase 3) : préparer, écarter (réversible), remettre, état.  N / A / E.
    TZ=Europe/Paris python -m pytest -q tests/test_menage.py"""
import os
import sys
import json
import shutil
import signal
import sqlite3
import subprocess
import argparse
import hashlib
import time
import warnings

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
sys.path.insert(0, BASE)
sys.path.insert(0, HERE)
from tri_photos import socle as S             # noqa: E402
from tri_photos import classer as C           # noqa: E402
from tri_photos import controle as K          # noqa: E402
from tri_photos import sauvegarde as B        # noqa: E402
from tri_photos import menage as M            # noqa: E402
from test_sauvegarde import _lien_dossier   # noqa: E402
from test_classer import _setup_lib, app, jpeg, scan, plan, rules, annuler_reel    # noqa: E402


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def renommer(src, dst, essais=10, pause=0.5):
    """os.rename d'un dossier, retenté si Windows le refuse (WinError 5) : un antivirus ou l'indexation peut
    tenir un fichier neuf ouvert un instant. Un blocage qui dure fait toujours échouer le test."""
    for i in range(essais):
        try:
            return os.rename(src, dst)
        except PermissionError as e:
            if i == essais - 1:
                raise
            warnings.warn(f"renommage refusé ({e}), nouvel essai {i + 2}/{essais}")   # visible s'il revient souvent
            time.sleep(pause)


def snapshot(d):
    return {os.path.relpath(os.path.join(dp, f), d): sha(os.path.join(dp, f))
            for dp, _, fs in os.walk(d) for f in fs}


@pytest.fixture
def env(tmp_path, monkeypatch, capsys):
    """Photothèque réelle contrôlée COMPLET, sauvegarde prouvée sur un autre disque, sources sur le disque AAAA."""
    db, lib = _setup_lib(tmp_path)
    app(db)
    K.main_args(["--db", db, "--complet"])
    (tmp_path / "D2").mkdir()
    monkeypatch.setenv("TRIPHOTOS_DISQUES", json.dumps({str(tmp_path): "d1", str(tmp_path / "D2"): "d2"}))
    monkeypatch.setenv("TRIPHOTOS_BOOT", "1000")
    bk = str(tmp_path / "D2" / "Sauvegarde")
    B.main([bk, "--db", db])
    monkeypatch.setenv("TRIPHOTOS_BOOT", "2000")
    B.main(["--verifier", bk, "--db", db])
    monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps({str(tmp_path): {"serial": "AAAA", "label": "T"}}))
    monkeypatch.setattr("builtins.input", lambda *a: "ECARTER 1")
    capsys.readouterr()
    return argparse.Namespace(db=db, lib=str(lib), bk=bk, tmp=tmp_path, src=str(tmp_path / "src"),
                              q=str(tmp_path / S.QUARANTAINE))


def _ctrl_c():
    """Ctrl+C reçu MAINTENANT : le gestionnaire en place est appelé comme le ferait Python. (os.kill(SIGINT)
    sous Windows tue le processus, pytest compris : le test ne testerait rien sur la plateforme visée.)"""
    h = signal.getsignal(signal.SIGINT)
    assert callable(h), "aucun gestionnaire Python de Ctrl+C en place"
    h(signal.SIGINT, None)


def mg(e, capsys, *a):
    M.main([*a, "--db", e.db])
    return capsys.readouterr().out


def files(e, where="src"):
    d = getattr(e, where) if where in ("src", "q", "lib") else where
    return snapshot(d) if os.path.isdir(d) else {}


def fstates(e, lot=None):
    c = sqlite3.connect(e.db)
    q = "SELECT src, etat, role FROM menage_fichiers" + (f" WHERE lot={lot}" if lot else "")
    return {os.path.relpath(s, e.tmp): (et, r) for s, et, r in c.execute(q)}


def lot_etat(e, lid):
    return sqlite3.connect(e.db).execute("SELECT etat FROM menage_lots WHERE id=?", (lid,)).fetchone()[0]


# ============================================================================= nominal

def test_N1_preparer_ne_bouge_rien(env, capsys):
    before = files(env)
    out = mg(env, capsys, "preparer", "--source", env.src)
    assert "peuvent être écartées         6" in out and "Lot 1 préparé" in out
    assert files(env) == before and not os.path.exists(env.q)
    assert "IMG_" not in out
    assert lot_etat(env, 1) == "PREPARE"


def test_N2_ecarter_deplace_dans_la_quarantaine_a_l_identique(env, capsys):
    before = files(env)
    mg(env, capsys, "preparer", "--source", env.src)
    out = mg(env, capsys, "ecarter", "--lot", "1")
    assert "mis à l'écart                 6" in out
    assert files(env) == {}                                                   # sources parties…
    base_id = S.base_id_of_P(env.lib)
    lot_dir = os.path.join(env.q, base_id, "L1")
    moved = {os.path.relpath(os.path.join(dp, f), lot_dir): sha(os.path.join(dp, f))
             for dp, _, fs in os.walk(lot_dir) for f in fs if f != "index.csv"}
    assert sorted(moved.values()) == sorted(before.values())                  # …intactes, à l'écart
    assert {os.path.join("src", k) for k in before} == set(moved)            # au chemin d'origine
    c = sqlite3.connect(env.db)
    conf = S.confies(c, env.lib)
    assert set(before.values()) <= conf                                      # contenus confiés à vie
    idx = [l.split("\t") for l in open(os.path.join(lot_dir, "index.csv")).read().splitlines()]
    last = {}
    for l in idx:
        last[l[2]] = l[0]
    assert len(last) == 6 and set(last.values()) == {"ecarte"}             # journal : dernier état = à l'écart
    assert os.path.isfile(os.path.join(env.q, "LISEZ-MOI.txt"))
    assert len(open(os.path.join(env.lib, "_TriPhotos", "provenance.tsv")).read().splitlines()) == 6
    assert lot_etat(env, 1) == "ECARTE"


def test_N3_remettre_tout_revient(env, capsys):
    before = files(env)
    mg(env, capsys, "preparer", "--source", env.src)
    mg(env, capsys, "ecarter", "--lot", "1")
    out = mg(env, capsys, "remettre", "--lot", "1")
    assert "Tout est revenu à sa place" in out
    assert files(env) == before
    assert not os.path.exists(os.path.join(env.q, S.base_id_of_P(env.lib), "L1", "src"))
    assert lot_etat(env, 1) == "REMIS"


def test_N4_etat(env, capsys):
    assert "Aucun lot" in mg(env, capsys, "etat")
    mg(env, capsys, "preparer", "--source", env.src)
    mg(env, capsys, "ecarter", "--lot", "1")
    out = mg(env, capsys, "etat")
    assert "Lot 1 : ECARTE" in out and "ecarte 6" in out
    assert "0 fichier(s) encore là" in out and "0 autre(s) fichier(s)" in out


def test_N5_premier_lot_limite_puis_suivants(env, capsys, monkeypatch):
    monkeypatch.setattr(M, "PREMIER_LOT", 2)
    out = mg(env, capsys, "preparer", "--source", env.src)
    assert "2 photos/vidéos" in out and "Premier lot : limité à 2" in out
    mg(env, capsys, "ecarter", "--lot", "1")
    out = mg(env, capsys, "preparer", "--source", env.src)
    assert "Lot 2 préparé : 4 photos/vidéos" in out


def test_N6_compagnons_archives_dans_la_phototheque_puis_ecartes(env, capsys):
    d = os.path.join(env.src, "DCIM")
    open(os.path.join(d, "IMG_A.xmp"), "w").write("<x:xmpmeta>note: anniversaire</x:xmpmeta>")
    open(os.path.join(d, "IMG_A.jpg.supplemental-metad.json"), "w").write('{"title": "souvenir"}')
    out = mg(env, capsys, "preparer", "--source", env.src)
    assert "2 fichier(s) compagnon(s)" in out
    out = mg(env, capsys, "ecarter", "--lot", "1")
    assert "mis à l'écart                 6" in out
    assert not os.path.exists(os.path.join(d, "IMG_A.xmp")) and not os.path.exists(os.path.join(d, "IMG_A.jpg"))
    assert {v[0] for v in fstates(env).values()} == {"ecarte"}
    arch = [os.path.join(dp, f) for dp, _, fs in os.walk(os.path.join(env.lib, "_TriPhotos", "compagnons"))
            for f in fs]
    assert sorted(open(a).read() for a in arch) == sorted(['{"title": "souvenir"}',
                                                           "<x:xmpmeta>note: anniversaire</x:xmpmeta>"])
    mg(env, capsys, "remettre", "--lot", "1")
    assert open(os.path.join(d, "IMG_A.xmp")).read() == "<x:xmpmeta>note: anniversaire</x:xmpmeta>"


# ============================================================================= alternatifs

def test_A1_source_modifiee_entre_preparer_et_ecarter_reste(env, capsys):
    mg(env, capsys, "preparer", "--source", env.src)
    f = os.path.join(env.src, "DCIM", "IMG_C.jpg")
    jpeg(f, color=(250, 0, 0))
    out = mg(env, capsys, "ecarter", "--lot", "1")
    assert "mis à l'écart                 5" in out and os.path.isfile(f)
    assert fstates(env)[os.path.join("src", "DCIM", "IMG_C.jpg")][0] == "refuse"


def test_A2_garant_retire_de_la_phototheque_la_source_reste(env, capsys):
    mg(env, capsys, "preparer", "--source", env.src)
    g = sqlite3.connect(env.db).execute("SELECT garant FROM menage_fichiers WHERE src LIKE '%IMG_A.jpg'").fetchone()[0]
    data = open(g, "rb").read()
    open(g, "wb").write(data[:-1] + b"\x00")
    out = mg(env, capsys, "ecarter", "--lot", "1")
    assert "absent de la photothèque" in out
    assert os.path.isfile(os.path.join(env.src, "DCIM", "IMG_A.jpg"))


def test_A3_copie_de_sauvegarde_abimee_la_source_reste(env, capsys):
    mg(env, capsys, "preparer", "--source", env.src)
    a_sha = sha(os.path.join(env.src, "DCIM", "IMG_A.jpg"))
    for dp, _, fs in os.walk(env.bk):
        for f in fs:
            p = os.path.join(dp, f)
            if f.endswith(".jpg") and sha(p) == a_sha:
                open(p, "ab").write(b"!")
    out = mg(env, capsys, "ecarter", "--lot", "1")
    assert "copie de la sauvegarde absente ou différente" in out
    assert os.path.isfile(os.path.join(env.src, "DCIM", "IMG_A.jpg"))


def test_A4_sauvegarde_non_prouvee_rien_n_est_candidat(env, capsys):
    c = sqlite3.connect(env.db)
    c.execute("UPDATE sauvegarde_fichiers SET preuve=NULL, etat='copie'")
    c.commit()
    out = mg(env, capsys, "preparer", "--source", env.src)
    assert "peuvent être écartées         0" in out and "absent d'une sauvegarde prouvée" in out


def test_A5_sauvegarde_sur_le_meme_disque_ne_compte_pas(env, capsys, monkeypatch):
    monkeypatch.setenv("TRIPHOTOS_DISQUES", json.dumps({str(env.tmp): "d1"}))
    out = mg(env, capsys, "preparer", "--source", env.src)
    assert "peuvent être écartées         0" in out


def test_A6_sans_controle_complet_apercu_seulement(env, capsys):
    c = sqlite3.connect(env.db)
    c.execute("DELETE FROM controles")
    c.commit()
    out = mg(env, capsys, "preparer", "--source", env.src)
    assert "APERÇU seulement" in out and "controle --complet" in out
    assert not sqlite3.connect(env.db).execute("SELECT COUNT(*) FROM menage_lots").fetchone()[0]


def test_A7_photothèque_changee_depuis_le_controle(env, capsys):
    c = sqlite3.connect(env.db)
    S.bump(c, "phototheque")
    c.commit()
    out = mg(env, capsys, "preparer", "--source", env.src)
    assert "a changé depuis le dernier contrôle complet" in out


def test_A8_coupure_apres_le_renommage_rapprochee(env, capsys, monkeypatch):
    mg(env, capsys, "preparer", "--source", env.src)
    real = S.deplacer_sans_ecraser
    n = {"i": 0}

    def crash(a, b):
        n["i"] += 1
        real(a, b)
        if n["i"] == 2:
            raise SystemExit("coupure")                                       # processus tué après le geste
    monkeypatch.setattr(S, "deplacer_sans_ecraser", crash)
    with pytest.raises(SystemExit):
        mg(env, capsys, "ecarter", "--lot", "1")
    assert "intention_ecart" in {v[0] for v in fstates(env).values()}
    monkeypatch.setattr(S, "deplacer_sans_ecraser", real)
    out = mg(env, capsys, "ecarter", "--lot", "1")                            # reprise, sans re-confirmation
    assert files(env) == {}
    assert {v[0] for v in fstates(env).values()} == {"ecarte"}
    assert lot_etat(env, 1) == "ECARTE" and "mis à l'écart" in out


def test_A9_coupure_avant_le_renommage_rapprochee(env, capsys, monkeypatch):
    before = files(env)
    mg(env, capsys, "preparer", "--source", env.src)
    real = S.deplacer_sans_ecraser
    monkeypatch.setattr(S, "deplacer_sans_ecraser", lambda a, b: (_ for _ in ()).throw(SystemExit("coupure")))
    with pytest.raises(SystemExit):
        mg(env, capsys, "ecarter", "--lot", "1")
    monkeypatch.setattr(S, "deplacer_sans_ecraser", real)
    mg(env, capsys, "etat")                                                   # simulation : ne corrige rien
    assert "intention_ecart" in {v[0] for v in fstates(env).values()}
    mg(env, capsys, "remettre", "--lot", "1")                                 # rapprochement : rien n'avait bougé
    assert files(env) == before


def test_A10_retour_place_occupee_rien_n_est_ecrase(env, capsys):
    mg(env, capsys, "preparer", "--source", env.src)
    mg(env, capsys, "ecarter", "--lot", "1")
    f = os.path.join(env.src, "DCIM", "IMG_A.jpg")
    os.makedirs(os.path.dirname(f), exist_ok=True)
    open(f, "w").write("nouveau fichier de l'utilisateur")
    out = mg(env, capsys, "remettre", "--lot", "1")
    assert "place d'origine occupée" in out and "restent à l'écart" in out
    assert open(f).read() == "nouveau fichier de l'utilisateur"
    assert fstates(env)[os.path.join("src", "DCIM", "IMG_A.jpg")][0] == "retour_bloque"
    assert lot_etat(env, 1) == "REMISE"


def test_A11_quarantaine_videe_a_la_main_anomalie(env, capsys):
    mg(env, capsys, "preparer", "--source", env.src)
    mg(env, capsys, "ecarter", "--lot", "1")
    lot_dir = os.path.join(env.q, S.base_id_of_P(env.lib), "L1")
    victim = next(os.path.join(dp, f) for dp, _, fs in os.walk(lot_dir) for f in fs if f.endswith(".jpg"))
    os.remove(victim)
    out = mg(env, capsys, "etat")
    assert "anomalie" in out
    mg(env, capsys, "remettre", "--lot", "1")
    assert "anomalie" in {v[0] for v in fstates(env).values()}


def test_A12_disque_absent_au_retour_en_attente(env, capsys, monkeypatch):
    mg(env, capsys, "preparer", "--source", env.src)
    mg(env, capsys, "ecarter", "--lot", "1")
    monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps({str(env.tmp): {"serial": "BBBB", "label": "autre"}}))
    out = mg(env, capsys, "remettre", "--lot", "1")
    assert "en attente de leur disque" in out
    assert files(env) == {}


def test_A13_dossier_synchronise_ou_logiciel_garde(env, capsys):
    open(os.path.join(env.src, "DCIM", ".picasa.ini"), "w").write("[IMG_A.jpg]\nstar=yes\n")
    out = mg(env, capsys, "preparer", "--source", env.src)
    assert "dossier géré par un logiciel de photos" in out
    assert "peuvent être écartées         3" in out


def test_A14_paire_incomplete_gardee(env, capsys):
    open(os.path.join(env.src, "DCIM", "IMG_A.mov"), "wb").write(b"\x00\x00\x00\x18ftypqt  ")
    out = mg(env, capsys, "preparer", "--source", env.src)
    assert "paire (Live Photo…) incomplète" in out


def test_A15_compagnon_apparu_entre_preparer_et_ecarter(env, capsys):
    mg(env, capsys, "preparer", "--source", env.src)
    open(os.path.join(env.src, "DCIM", "IMG_B.xmp"), "w").write("réglages")
    out = mg(env, capsys, "ecarter", "--lot", "1")
    assert "compagnons changés" in out
    assert os.path.isfile(os.path.join(env.src, "DCIM", "IMG_B.jpg"))


def test_A16_annuler_ne_supprime_pas_les_contenus_confies(env, capsys):
    mg(env, capsys, "preparer", "--source", env.src)
    mg(env, capsys, "ecarter", "--lot", "1")
    lib_before = snapshot(env.lib)
    try:
        annuler_reel(["annuler", "--db", env.db, "--session", "1", "--oui"])
    except SystemExit:
        pass
    after = snapshot(env.lib)
    lost = {k for k in lib_before if k not in after and "_TriPhotos" not in k}
    assert not lost


# ============================================================================= erreurs

def test_E1_source_dans_la_phototheque_refusee(env, capsys):
    with pytest.raises(SystemExit) as ex:
        mg(env, capsys, "preparer", "--source", env.lib)
    assert "ni dans la photothèque" in str(ex.value)


def test_E2_mauvaise_confirmation_rien(env, capsys, monkeypatch):
    before = files(env)
    mg(env, capsys, "preparer", "--source", env.src)
    monkeypatch.setattr("builtins.input", lambda *a: "oui")
    with pytest.raises(SystemExit) as ex:
        mg(env, capsys, "ecarter", "--lot", "1")
    assert "Abandon" in str(ex.value) and files(env) == before
    assert lot_etat(env, 1) == "PREPARE"


def test_E3_lot_inconnu_ou_deja_remis(env, capsys):
    with pytest.raises(SystemExit):
        mg(env, capsys, "ecarter", "--lot", "9")
    mg(env, capsys, "preparer", "--source", env.src)
    mg(env, capsys, "ecarter", "--lot", "1")
    mg(env, capsys, "remettre", "--lot", "1")
    with pytest.raises(SystemExit) as ex:
        mg(env, capsys, "ecarter", "--lot", "1")
    assert "REMIS" in str(ex.value)


def test_E4_nouvelle_preparation_invalide_l_ancienne(env, capsys):
    mg(env, capsys, "preparer", "--source", env.src)
    mg(env, capsys, "preparer", "--source", env.src)
    assert lot_etat(env, 1) == "INVALIDE"
    with pytest.raises(SystemExit):
        mg(env, capsys, "ecarter", "--lot", "1")


def test_E5_deplacement_impossible_la_source_reste(env, capsys, monkeypatch):
    before = files(env)
    mg(env, capsys, "preparer", "--source", env.src)
    monkeypatch.setattr(S, "deplacer_sans_ecraser", lambda a, b: (_ for _ in ()).throw(PermissionError("verrou")))
    out = mg(env, capsys, "ecarter", "--lot", "1")
    assert "déplacement impossible" in out and files(env) == before
    assert {v[0] for v in fstates(env).values()} == {"refuse"}


def test_E6_compagnon_bloque_le_media_revient(env, capsys, monkeypatch):
    d = os.path.join(env.src, "DCIM")
    open(os.path.join(d, "IMG_A.xmp"), "w").write("réglages")
    before = files(env)
    mg(env, capsys, "preparer", "--source", env.src)
    real = S.deplacer_sans_ecraser

    def picky(a, b):
        if a.endswith(".xmp"):
            raise PermissionError("compagnon verrouillé")
        return real(a, b)
    monkeypatch.setattr(S, "deplacer_sans_ecraser", picky)
    out = mg(env, capsys, "ecarter", "--lot", "1")
    assert os.path.isfile(os.path.join(d, "IMG_A.jpg")) and os.path.isfile(os.path.join(d, "IMG_A.xmp"))
    assert sha(os.path.join(d, "IMG_A.jpg")) == before[os.path.join("DCIM", "IMG_A.jpg")]
    assert "mis à l'écart                 5" in out


def test_E7_sans_phototheque_reelle(tmp_path, capsys, monkeypatch):
    db, lib = _setup_lib(tmp_path)
    with pytest.raises(SystemExit) as ex:
        M.main(["preparer", "--source", str(tmp_path / "src"), "--db", db])
    assert "Aucune photothèque réelle" in str(ex.value)


def test_E8_disque_non_identifie_rien_n_est_candidat(env, capsys, monkeypatch):
    monkeypatch.delenv("TRIPHOTOS_VOLUMES")
    out = mg(env, capsys, "preparer", "--source", env.src)
    assert "peuvent être écartées         0" in out and "disque non identifié" in out


def test_E9_compagnons_reconnus():
    ls = ["IMG_1234.JPG", "IMG_1234.xmp", "IMG_1234.JPG.json", "IMG_O1234.AAE", "._IMG_1234.JPG",
          "IMG_12345.JPG", "IMG_1234.MOV", "autre.txt", "IMG_1234.JPG(1).json"]
    got = set(M.compagnons_de("/x/IMG_1234.JPG", ls))
    assert got == {"IMG_1234.xmp", "IMG_1234.JPG.json", "IMG_O1234.AAE", "._IMG_1234.JPG", "IMG_1234.JPG(1).json"}


# ============================================================================= revue hostile (R)

def _env2(tmp_path, monkeypatch, capsys, pre):
    pre(tmp_path)
    db, lib = _setup_lib(tmp_path)
    app(db)
    K.main_args(["--db", db, "--complet"])
    (tmp_path / "D2").mkdir()
    monkeypatch.setenv("TRIPHOTOS_DISQUES", json.dumps({str(tmp_path): "d1", str(tmp_path / "D2"): "d2"}))
    monkeypatch.setenv("TRIPHOTOS_BOOT", "1000")
    bk = str(tmp_path / "D2" / "Sauvegarde")
    B.main([bk, "--db", db])
    monkeypatch.setenv("TRIPHOTOS_BOOT", "2000")
    B.main(["--verifier", bk, "--db", db])
    monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps({str(tmp_path): {"serial": "AAAA", "label": "T"}}))
    monkeypatch.setattr("builtins.input", lambda *a: "ECARTER 1")
    capsys.readouterr()
    return argparse.Namespace(db=db, lib=str(lib), bk=bk, tmp=tmp_path, src=str(tmp_path / "src"),
                              q=str(tmp_path / S.QUARANTAINE))


def test_R1_paire_avec_compagnon_commun(tmp_path, monkeypatch, capsys):
    def pre(t):
        jpeg(t / "src/DCIM/IMG_A.jpg", DateTimeOriginal="2019:06:15 14:00:00", mtime=1_560_000_000)
        shutil.copy(t / "src/DCIM/IMG_A.jpg", t / "src/DCIM/IMG_A.jpeg")
    e = _env2(tmp_path, monkeypatch, capsys, pre)
    open(os.path.join(e.src, "DCIM", "IMG_A.aae"), "w").write("retouches")
    out = mg(e, capsys, "preparer", "--source", e.src)
    assert "1 fichier(s) compagnon(s)" in out
    mg(e, capsys, "ecarter", "--lot", "1")
    assert lot_etat(e, 1) == "ECARTE"
    assert not os.path.exists(os.path.join(e.src, "DCIM", "IMG_A.aae"))
    assert {v[0] for v in fstates(e).values()} == {"ecarte"}


def test_R2_lettre_changee_apres_ecarter_remettre_fonctionne(env, capsys, monkeypatch):
    before = files(env)
    mg(env, capsys, "preparer", "--source", env.src)
    mg(env, capsys, "ecarter", "--lot", "1")
    new = str(env.tmp) + "_F"
    renommer(env.tmp, new)
    monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps({new: {"serial": "AAAA", "label": "T"}}))
    monkeypatch.setenv("TRIPHOTOS_DISQUES", json.dumps({new: "d1", os.path.join(new, "D2"): "d2"}))
    env.db = env.db.replace(str(env.tmp), new)
    out = mg(env, capsys, "remettre", "--lot", "1")
    assert "Tout est revenu à sa place" in out
    assert snapshot(os.path.join(new, "src")) == before


def _sources_sur_leur_disque(env, monkeypatch):
    """Les sources sur leur propre disque BBBB (la photothèque reste sur AAAA)."""
    monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps({str(env.tmp): {"serial": "AAAA", "label": "T"},
                                                        env.src: {"serial": "BBBB", "label": "S"}}))


def _lettre_changee(env, monkeypatch):
    """Le disque des sources (BBBB) revient sous une autre « lettre » ; la photothèque ne bouge pas. L'écartement
    est d'abord refusé (« plan périmé ») : on refait plan et contrôle, comme indiqué."""
    new = env.src + "_F"
    renommer(env.src, new)
    monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps({str(env.tmp): {"serial": "AAAA", "label": "T"},
                                                        new: {"serial": "BBBB", "label": "S"}}))
    env.src = new
    plan(env.tmp, env.db, rules(env.tmp, racine=env.lib))          # ce que l'outil demande alors : plan,
    K.main_args(["--db", env.db, "--complet"])                    # puis contrôle complet
    return new


def test_R2b_lettre_changee_entre_preparer_et_ecarter_refus_net_puis_nouveau_lot(env, capsys, monkeypatch):
    """Constat de relecture : le lot garde l'ancienne lettre. Refus AVANT toute confirmation, avec la vraie
    cause (et non « introuvable dans l'inventaire »), rien n'est marqué ; un nouveau preparer règle tout."""
    _sources_sur_leur_disque(env, monkeypatch)
    before = files(env)
    mg(env, capsys, "preparer", "--source", env.src)
    _lettre_changee(env, monkeypatch)
    monkeypatch.setattr("builtins.input", lambda *a: pytest.fail("confirmation demandée malgré le refus"))
    with pytest.raises(SystemExit) as ex:
        mg(env, capsys, "ecarter", "--lot", "1")
    msg = str(ex.value)
    assert "autre lettre" in msg and "Rien n'a été fait" in msg and "menage preparer" in msg
    assert "introuvable" not in msg
    assert files(env) == before and not os.path.exists(env.q)
    assert lot_etat(env, 1) == "PREPARE"
    assert {et for et, _ in fstates(env).values()} == {"candidat"}           # rien n'est marqué refusé
    monkeypatch.setattr("builtins.input", lambda *a: "ECARTER 2")
    out = mg(env, capsys, "preparer", "--source", env.src)
    assert "Lot 2 préparé" in out and lot_etat(env, 1) == "INVALIDE"
    hors_q = lambda: {k: v for k, v in files(env).items() if not k.startswith(S.QUARANTAINE)}  # noqa: E731
    out = mg(env, capsys, "ecarter", "--lot", "2")
    assert "mis à l'écart                 6" in out and hors_q() == {}
    mg(env, capsys, "remettre", "--lot", "2")
    assert hors_q() == before


def test_R2c_lettre_changee_pendant_un_ecartement_interrompu_raison_juste(env, capsys, monkeypatch):
    """Lot déjà commencé (ECARTEMENT) : les fichiers restants sont laissés en place, avec la vraie raison."""
    _sources_sur_leur_disque(env, monkeypatch)
    before = files(env)
    mg(env, capsys, "preparer", "--source", env.src)
    c = sqlite3.connect(env.db)
    c.execute("UPDATE menage_lots SET etat='ECARTEMENT' WHERE id=1")
    c.commit()
    c.close()
    _lettre_changee(env, monkeypatch)
    out = mg(env, capsys, "ecarter", "--lot", "1")
    assert "disque passé sous une autre lettre depuis la préparation" in out
    assert "introuvable dans l'inventaire" not in out
    assert files(env) == before
    assert {et for et, _ in fstates(env).values()} == {"refuse"}
    assert lot_etat(env, 1) == "ECARTE"
    out = mg(env, capsys, "preparer", "--source", env.src)             # et on peut repartir
    assert "Lot 2 préparé" in out


def test_R3_ctrl_c_pendant_un_groupe_le_groupe_va_au_bout(env, capsys, monkeypatch):
    import signal
    d = os.path.join(env.src, "DCIM")
    open(os.path.join(d, "IMG_A.xmp"), "w").write("x")
    mg(env, capsys, "preparer", "--source", env.src)
    real = S.deplacer_sans_ecraser
    n = {"i": 0}

    def ctrlc(a, b):
        real(a, b)
        n["i"] += 1
        if n["i"] == 2:                    # 1 = archivage du .xmp ; 2 = la photo ; Ctrl+C avant le .xmp
            _ctrl_c()
    monkeypatch.setattr(S, "deplacer_sans_ecraser", ctrlc)
    with pytest.raises(SystemExit) as ex:
        mg(env, capsys, "ecarter", "--lot", "1")
    assert "Interrompu" in str(ex.value)
    st = fstates(env)
    assert st[os.path.join("src", "DCIM", "IMG_A.jpg")][0] == st[os.path.join("src", "DCIM", "IMG_A.xmp")][0] == "ecarte"
    idx = os.path.join(env.q, S.base_id_of_P(env.lib), "L1", "index.csv")
    assert [l.split("\t")[0] for l in open(idx).read().splitlines()] == ["intention", "ecarte"] * 2


def test_R5_fichier_du_meme_nom_inconnu_la_photo_reste(env, capsys):
    d = os.path.join(env.src, "DCIM")
    open(os.path.join(d, "IMG_A.wav"), "wb").write(b"RIFF memo vocal")
    out = mg(env, capsys, "preparer", "--source", env.src)
    assert "fichier lié inconnu" in out
    mg(env, capsys, "ecarter", "--lot", "1")
    assert os.path.isfile(os.path.join(d, "IMG_A.wav")) and os.path.isfile(os.path.join(d, "IMG_A.jpg"))


def test_R6_remettre_un_lot_jamais_ecarte_refuse(env, capsys, monkeypatch):
    monkeypatch.setattr(M, "PREMIER_LOT", 2)
    mg(env, capsys, "preparer", "--source", env.src)
    with pytest.raises(SystemExit) as ex:
        mg(env, capsys, "remettre", "--lot", "1")
    assert "jamais été écarté" in str(ex.value)
    out = mg(env, capsys, "preparer", "--source", env.src)
    assert "Lot 2 préparé : 2" in out                                       # la limite du premier lot tient


def test_R7_interrompu_au_dernier_fichier_le_lot_se_termine(env, capsys, monkeypatch):
    import signal
    mg(env, capsys, "preparer", "--source", env.src)
    real = S.deplacer_sans_ecraser
    n = {"i": 0}

    def ctrlc(a, b):
        real(a, b)
        n["i"] += 1
        if n["i"] == 6:
            _ctrl_c()
    monkeypatch.setattr(S, "deplacer_sans_ecraser", ctrlc)
    with pytest.raises(SystemExit):
        mg(env, capsys, "ecarter", "--lot", "1")
    monkeypatch.setattr(S, "deplacer_sans_ecraser", real)
    out = mg(env, capsys, "ecarter", "--lot", "1")
    assert "terminé" in out and lot_etat(env, 1) == "ECARTE"


def test_R8_retour_impossible_pendant_l_annulation_annonce_anomalie(env, capsys, monkeypatch):
    d = os.path.join(env.src, "DCIM")
    open(os.path.join(d, "IMG_A.xmp"), "w").write("x")
    mg(env, capsys, "preparer", "--source", env.src)
    real = S.deplacer_sans_ecraser

    def picky(a, b):
        if a.endswith(".xmp") or S.QUARANTAINE in a:
            raise PermissionError("verrou")
        return real(a, b)
    monkeypatch.setattr(S, "deplacer_sans_ecraser", picky)
    out = mg(env, capsys, "ecarter", "--lot", "1")
    assert "ANOMALIE" in out and "laissés en place : déplacement impossible" not in out


def test_R9_paire_jamais_coupee_par_la_limite(tmp_path, monkeypatch, capsys):
    def pre(t):
        jpeg(t / "src/DCIM/IMG_A.jpg", DateTimeOriginal="2019:06:15 14:00:00", mtime=1_560_000_000)
        shutil.copy(t / "src/DCIM/IMG_A.jpg", t / "src/DCIM/IMG_A.jpeg")
    e = _env2(tmp_path, monkeypatch, capsys, pre)
    monkeypatch.setattr(M, "PREMIER_LOT", 1)
    out = mg(e, capsys, "preparer", "--source", e.src)
    rows = sqlite3.connect(e.db).execute("SELECT src FROM menage_fichiers WHERE lot=1").fetchall()
    assert not any(r[0].endswith(("IMG_A.jpg", "IMG_A.jpeg")) for r in rows) or \
        sum(r[0].endswith(("IMG_A.jpg", "IMG_A.jpeg")) for r in rows) == 2


def test_R10_erreur_imprevue_au_milieu_d_une_paire_la_paire_revient(tmp_path, monkeypatch, capsys):
    def pre(t):
        jpeg(t / "src/DCIM/IMG_A.jpg", DateTimeOriginal="2019:06:15 14:00:00", mtime=1_560_000_000)
        shutil.copy(t / "src/DCIM/IMG_A.jpg", t / "src/DCIM/IMG_A.jpeg")
    e = _env2(tmp_path, monkeypatch, capsys, pre)
    before = files(e)
    mg(e, capsys, "preparer", "--source", e.src)
    real = S.deplacer_sans_ecraser
    n = {"i": 0}

    def boom(a, b):
        n["i"] += 1
        if n["i"] == 2:
            raise RuntimeError("disque plein ailleurs")
        return real(a, b)
    monkeypatch.setattr(S, "deplacer_sans_ecraser", boom)
    with pytest.raises(SystemExit) as ex:
        mg(e, capsys, "ecarter", "--lot", "1")
    assert "erreur inattendue" in str(ex.value)
    monkeypatch.setattr(S, "deplacer_sans_ecraser", real)
    d = os.path.join(e.src, "DCIM")
    assert os.path.isfile(os.path.join(d, "IMG_A.jpg")) and os.path.isfile(os.path.join(d, "IMG_A.jpeg"))


def _orphelin(env, capsys):
    """État après un arrêt brutal entre la photo et son .xmp : photo à l'écart, .xmp encore à sa place."""
    d = os.path.join(env.src, "DCIM")
    open(os.path.join(d, "IMG_A.xmp"), "w").write("x")
    mg(env, capsys, "preparer", "--source", env.src)
    mg(env, capsys, "ecarter", "--lot", "1")
    c = sqlite3.connect(env.db)
    fid, q = c.execute("SELECT id, qpath FROM menage_fichiers WHERE src LIKE '%IMG_A.xmp'").fetchone()
    os.rename(q, os.path.join(d, "IMG_A.xmp"))
    c.execute("UPDATE menage_fichiers SET etat='candidat', qpath=NULL WHERE id=?", (fid,))
    c.execute("UPDATE menage_lots SET etat='ECARTEMENT'")
    c.commit()
    return d


def test_R11_compagnon_orphelin_repris(env, capsys):
    d = _orphelin(env, capsys)
    mg(env, capsys, "ecarter", "--lot", "1")
    assert not os.path.exists(os.path.join(d, "IMG_A.xmp"))
    assert fstates(env)[os.path.join("src", "DCIM", "IMG_A.xmp")][0] == "ecarte"


def test_R12_compagnon_orphelin_revérifié_avant_de_bouger(env, capsys):
    d = _orphelin(env, capsys)
    open(os.path.join(d, ".picasa.ini"), "w").write("x")                    # le dossier a changé de statut
    out = mg(env, capsys, "ecarter", "--lot", "1")
    assert "compagnon resté en place" in out
    assert os.path.isfile(os.path.join(d, "IMG_A.xmp"))


def test_R13_conseils_avec_la_base_utilisee(env, capsys):
    out = mg(env, capsys, "preparer", "--source", env.src)
    assert f'menage ecarter --lot 1 --db "{env.db}"' in out


def test_R14_etat_compte_les_autres_fichiers(env, capsys):
    mg(env, capsys, "preparer", "--source", env.src)
    open(os.path.join(env.src, "DCIM", "IMG_A.txt"), "w").write("note")
    scan(env.tmp, env.src)
    out = mg(env, capsys, "etat")
    assert "1 autre(s) fichier(s)" in out


# ============================================================================= phase 4 : purger et secours (P)

def _ecarte(env, capsys, monkeypatch, tty=True, jours=8):
    mg(env, capsys, "preparer", "--source", env.src)
    mg(env, capsys, "ecarter", "--lot", "1")
    from datetime import datetime, timedelta
    monkeypatch.setattr(M, "maintenant", lambda: datetime.now() + timedelta(days=jours))
    monkeypatch.setattr(M, "_tty", lambda: tty)
    monkeypatch.setattr("builtins.input", lambda *a: "PURGER 1")


def _qfiles(env):
    lot_dir = os.path.join(env.q, S.base_id_of_P(env.lib), "L1")
    return [os.path.join(dp, f) for dp, _, fs in os.walk(lot_dir) for f in fs if f != "index.csv"]


def sans_marqueur(d, snap):
    """La photothèque sans son marqueur, qui gagne une ligne quand un registre de contenus confiés est créé."""
    m = os.path.join(S.DOSSIER_OUTIL, S.MARQUEUR_P)
    txt = open(os.path.join(d, m), encoding="utf-8").read()
    assert txt.startswith("Photothèque TriPhotos.") and "\nbase=" in txt and txt.count(S._ANNONCE) <= 1
    return {k: v for k, v in snap.items() if k != m}


def test_P1_purge_apres_le_delai_tout_relu_puis_supprime(env, capsys, monkeypatch):
    before = files(env)
    lib_before, bk_before = snapshot(env.lib), snapshot(env.bk)
    _ecarte(env, capsys, monkeypatch)
    out = mg(env, capsys, "purger", "--lot", "1")
    assert "supprimés définitivement      6" in out
    assert _qfiles(env) == [] and files(env) == {}
    assert snapshot(env.lib) == {k: v for k, v in snapshot(env.lib).items()}       # photothèque intacte…
    assert {k: v for k, v in sans_marqueur(env.lib, snapshot(env.lib)).items() if k in lib_before} \
        == sans_marqueur(env.lib, lib_before)
    assert snapshot(env.bk) == bk_before                                           # …sauvegarde intacte
    assert set(before.values()) <= S.confies(sqlite3.connect(env.db), env.lib)
    assert lot_etat(env, 1) == "PURGE"
    idx = os.path.join(env.q, S.base_id_of_P(env.lib), "L1", "index.csv")
    assert open(idx).read().splitlines()[-1].startswith("purge\t")


def test_P2_avant_le_delai_refuse(env, capsys, monkeypatch):
    _ecarte(env, capsys, monkeypatch, jours=3)
    with pytest.raises(SystemExit) as ex:
        mg(env, capsys, "purger", "--lot", "1")
    assert "Délai de réflexion" in str(ex.value) and len(_qfiles(env)) == 6


def test_P3_sans_terminal_interactif_refuse(env, capsys, monkeypatch):
    _ecarte(env, capsys, monkeypatch, tty=False)
    with pytest.raises(SystemExit) as ex:
        mg(env, capsys, "purger", "--lot", "1")
    assert "fenêtre" in str(ex.value) and len(_qfiles(env)) == 6


def test_P4_mauvaise_confirmation_rien(env, capsys, monkeypatch):
    _ecarte(env, capsys, monkeypatch)
    monkeypatch.setattr("builtins.input", lambda *a: "oui")
    with pytest.raises(SystemExit) as ex:
        mg(env, capsys, "purger", "--lot", "1")
    assert "Abandon" in str(ex.value) and len(_qfiles(env)) == 6


def test_P5_copie_de_la_phototheque_abimee_le_fichier_reste_a_l_ecart(env, capsys, monkeypatch):
    _ecarte(env, capsys, monkeypatch)
    g = sqlite3.connect(env.db).execute("SELECT garant FROM menage_fichiers WHERE src LIKE '%IMG_C.jpg'").fetchone()[0]
    open(g, "ab").write(b"!")
    out = mg(env, capsys, "purger", "--lot", "1")
    assert "supprimés définitivement      5" in out and "absent de la photothèque" in out
    assert len(_qfiles(env)) == 1 and lot_etat(env, 1) == "PURGE_PARTIEL"


def test_P6_copie_de_sauvegarde_abimee_le_fichier_reste(env, capsys, monkeypatch):
    _ecarte(env, capsys, monkeypatch)
    q = _qfiles(env)[0]
    target = sha(q)
    for dp, _, fs in os.walk(env.bk):
        for f in fs:
            p = os.path.join(dp, f)
            if sha(p) == target:
                open(p, "ab").write(b"!")
    out = mg(env, capsys, "purger", "--lot", "1")
    assert "copie de la sauvegarde absente ou différente" in out and os.path.isfile(q)


def test_P7_compagnon_pas_encore_sauvegarde_reste_a_l_ecart(env, capsys, monkeypatch):
    open(os.path.join(env.src, "DCIM", "IMG_A.xmp"), "w").write("réglages")
    _ecarte(env, capsys, monkeypatch)
    out = mg(env, capsys, "purger", "--lot", "1")
    assert "supprimés définitivement      5" in out and "pas encore dans une sauvegarde prouvée" in out
    # la photo attend ses réglages : supprimés ensemble ou gardés ensemble
    assert sorted(os.path.splitext(os.path.basename(p))[0] for p in _qfiles(env)) == ["IMG_A", "IMG_A"]
    # après une nouvelle sauvegarde prouvée, les deux partent
    monkeypatch.setenv("TRIPHOTOS_BOOT", "3000")
    B.main([env.bk, "--db", env.db])
    monkeypatch.setenv("TRIPHOTOS_BOOT", "4000")
    B.main(["--verifier", env.bk, "--db", env.db])
    out = mg(env, capsys, "purger", "--lot", "1")
    assert "supprimés définitivement      2" in out and _qfiles(env) == []


def test_P8_coupure_pendant_la_purge_rapprochee(env, capsys, monkeypatch):
    _ecarte(env, capsys, monkeypatch)
    real = M.supprimer_verrouille                       # la VRAIE voie de suppression (Windows compris)
    n = {"i": 0}

    def crash(p, sha):
        n["i"] += 1
        if n["i"] == 2:
            real(p, sha)
            raise SystemExit("coupure après la suppression")
        if n["i"] == 4:
            raise SystemExit("coupure avant la suppression")
        return real(p, sha)
    monkeypatch.setattr(M, "supprimer_verrouille", crash)
    with pytest.raises(SystemExit):
        mg(env, capsys, "purger", "--lot", "1")
    with pytest.raises(SystemExit):
        mg(env, capsys, "purger", "--lot", "1")
    monkeypatch.setattr(M, "supprimer_verrouille", real)
    mg(env, capsys, "etat")
    out = mg(env, capsys, "purger", "--lot", "1")
    assert _qfiles(env) == [] and lot_etat(env, 1) == "PURGE"
    assert set(v[0] for v in fstates(env).values()) == {"purge"}


def test_P9_controle_perime_refuse(env, capsys, monkeypatch):
    _ecarte(env, capsys, monkeypatch)
    c = sqlite3.connect(env.db)
    S.bump(c, "phototheque")
    c.commit()
    with pytest.raises(SystemExit) as ex:
        mg(env, capsys, "purger", "--lot", "1")
    assert "controle --complet" in str(ex.value) and len(_qfiles(env)) == 6


def test_P10_remettre_apres_purge_partielle(env, capsys, monkeypatch):
    _ecarte(env, capsys, monkeypatch)
    g = sqlite3.connect(env.db).execute("SELECT garant FROM menage_fichiers WHERE src LIKE '%IMG_C.jpg'").fetchone()[0]
    data = open(g, "rb").read()
    open(g, "ab").write(b"!")
    mg(env, capsys, "purger", "--lot", "1")
    open(g, "wb").write(data)
    out = mg(env, capsys, "remettre", "--lot", "1")
    assert "remis à leur place                       1" in out
    assert os.path.isfile(os.path.join(env.src, "DCIM", "IMG_C.jpg"))


def test_P11_restaurer_depuis_la_quarantaine_puis_depuis_la_sauvegarde(env, capsys, monkeypatch):
    _ecarte(env, capsys, monkeypatch)
    c = sqlite3.connect(env.db)
    g = c.execute("SELECT garant, sha FROM menage_fichiers WHERE src LIKE '%IMG_A.jpg'").fetchone()
    os.remove(g[0])                                                          # perdu dans la photothèque
    out = mg(env, capsys, "restaurer")
    assert "restaurés" in out
    rest = os.path.join(env.lib, "9 Restaurés")
    assert [sha(os.path.join(rest, f)) for f in os.listdir(rest)] == [g[1]]
    # après la purge, la sauvegarde sert de source
    shutil.rmtree(rest)
    out = mg(env, capsys, "restaurer")
    assert "restaurés" in out and len(os.listdir(rest)) == 1


def test_P12_renoncer(env, capsys, monkeypatch):
    _ecarte(env, capsys, monkeypatch)
    c = sqlite3.connect(env.db)
    g, s_ = c.execute("SELECT garant, sha FROM menage_fichiers WHERE src LIKE '%IMG_A.jpg'").fetchone()
    os.remove(g)
    monkeypatch.setattr("builtins.input", lambda *a: "RENONCER 1")
    out = mg(env, capsys, "renoncer")
    assert "ne sont plus attendus" in out
    assert s_ not in S.confies(sqlite3.connect(env.db), env.lib)


def test_P13_abandonner_un_disque_perdu(env, capsys, monkeypatch):
    mg(env, capsys, "preparer", "--source", env.src)
    mg(env, capsys, "ecarter", "--lot", "1")
    monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps({str(env.tmp): {"serial": "ZZZZ", "label": "autre"}}))
    monkeypatch.setattr("builtins.input", lambda *a: "ABANDONNER 1")
    out = mg(env, capsys, "abandonner", "--lot", "1")
    assert "6 fichier(s) abandonnés" in out and lot_etat(env, 1) == "ABANDONNE"
    assert len(_qfiles(env)) == 6                                              # rien n'est supprimé


def test_P14_adopter_la_quarantaine_d_une_base_perdue(env, capsys, monkeypatch):
    before = files(env)
    mg(env, capsys, "preparer", "--source", env.src)
    mg(env, capsys, "ecarter", "--lot", "1")
    c = sqlite3.connect(env.db)
    c.execute("DELETE FROM menage_fichiers")                                  # « base perdue »
    c.execute("DELETE FROM menage_lots")
    c.commit()
    lot_dir = os.path.join(env.q, S.base_id_of_P(env.lib), "L1")
    out = mg(env, capsys, "adopter", lot_dir)
    assert "6 fichier(s) repris" in out
    from datetime import datetime, timedelta
    monkeypatch.setattr(M, "maintenant", lambda: datetime.now() + timedelta(days=30))
    monkeypatch.setattr(M, "_tty", lambda: True)
    with pytest.raises(SystemExit) as ex:
        mg(env, capsys, "purger", "--lot", "1")
    assert "repris d'une autre base" in str(ex.value)
    mg(env, capsys, "remettre", "--lot", "1")
    assert files(env) == before


def test_P15_etat_annonce_la_date_de_purge(env, capsys, monkeypatch):
    _ecarte(env, capsys, monkeypatch)
    out = mg(env, capsys, "etat")
    assert "suppression définitive possible à partir du" in out and "(c'est le cas)" in out


def test_P16_orphelins_de_telephone_contenus_confies_presents():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    S.schema(db)
    db.execute("INSERT INTO contenus_confies (sha, taille, lot, date) VALUES (?, 1, 'L1', 'x')", ("a" * 64,))
    db.execute("CREATE TABLE journal (session, src, dest, sha256, size, mtime, status, message, at)")
    db.execute("INSERT INTO journal (dest, sha256, status) VALUES (?, ?, 'copie')", (__file__, "a" * 64))
    real = C.I.present_rows
    try:
        C.I.present_rows = lambda d: ([{"root": "android://x", "sha256": "a" * 64, "kind": "photo", "path": "p"}], [])
        assert sum(C.phone_orphans(db, []).values()) == 0
    finally:
        C.I.present_rows = real


# ============================================================================= revue hostile phase 4 (X)

@pytest.mark.parametrize("lien", ["symbolique", "dur"])
def test_X1_garant_qui_est_un_lien_vers_la_quarantaine_ne_compte_pas(env, capsys, monkeypatch, lien):
    _ecarte(env, capsys, monkeypatch)
    c = sqlite3.connect(env.db)
    g = c.execute("SELECT garant FROM menage_fichiers WHERE src LIKE '%IMG_A.jpg'").fetchone()[0]
    c.close()
    q = [p for p in _qfiles(env) if p.endswith("IMG_A.jpg")][0]
    os.remove(g)
    try:                                               # la photothèque « contient » la photo par un lien
        (os.symlink if lien == "symbolique" else os.link)(q, g)
    except OSError as e:                               # Windows sans « mode développeur » : pas de lien symbolique
        pytest.skip(f"lien {lien} impossible ici ({e})")
    mg(env, capsys, "purger", "--lot", "1")
    assert os.path.isfile(q) and os.path.isfile(g)


def test_X3_copie_a_l_ecart_modifiee_pendant_les_relectures_gardee(env, capsys, monkeypatch):
    _ecarte(env, capsys, monkeypatch)
    real = M.Ctx.sauvegarde_relue

    def slow(self, sha_, autres=(), loin_de=()):
        for p in _qfiles(env):
            if p.endswith("IMG_A.jpg") and sha(p) == sha_:
                open(p, "ab").write(b"EDIT")            # retouche enregistrée pendant la relecture
        return real(self, sha_, autres, loin_de)
    monkeypatch.setattr(M.Ctx, "sauvegarde_relue", slow)
    mg(env, capsys, "purger", "--lot", "1")
    assert any(p.endswith("IMG_A.jpg") for p in _qfiles(env))


def test_X4_adopter_journal_forge_refuse(env, capsys):
    mg(env, capsys, "preparer", "--source", env.src)
    mg(env, capsys, "ecarter", "--lot", "1")
    c = sqlite3.connect(env.db)
    g, s_ = c.execute("SELECT garant, sha FROM menage_fichiers WHERE src LIKE '%IMG_A.jpg'").fetchone()
    c.execute("DELETE FROM menage_fichiers")
    c.execute("DELETE FROM menage_lots")
    c.commit()
    lot_dir = os.path.join(env.q, S.base_id_of_P(env.lib), "L1")
    with open(os.path.join(lot_dir, "index.csv"), "a") as fh:
        fh.write("\t".join(["ecarte", g, os.path.join(str(env.tmp), "ailleurs", "x.jpg"), s_, "1", str(env.tmp)]) + "\n")
        fh.write("\t".join(["ecarte", os.path.join("..", "..", "..", "Phototheque", "x.jpg"),
                            os.path.join(str(env.tmp), "y.jpg"), s_, "1", str(env.tmp)]) + "\n")
    out = mg(env, capsys, "adopter", lot_dir)
    assert "ligne du journal invalide 2" in out
    mg(env, capsys, "remettre", "--lot", "1")
    assert os.path.isfile(g)


def test_X5_intention_purge_sur_un_autre_disque_du_meme_numero(env, capsys, monkeypatch):
    _ecarte(env, capsys, monkeypatch)
    c = sqlite3.connect(env.db)
    c.execute("UPDATE menage_fichiers SET etat='intention_purge' WHERE src LIKE '%IMG_A.jpg'")
    c.commit()
    other = env.tmp / "clone"
    other.mkdir()
    monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps({str(other): {"serial": "AAAA", "label": "T"}}))
    mg(env, capsys, "remettre", "--lot", "1")                  # rapprochement appliqué
    st = [v[0] for k, v in fstates(env).items() if k.endswith("IMG_A.jpg")][0]
    assert st == "anomalie"


def test_X6_adopter_sans_nom_de_photo_dans_les_erreurs(env, capsys):
    mg(env, capsys, "preparer", "--source", env.src)
    mg(env, capsys, "ecarter", "--lot", "1")
    c = sqlite3.connect(env.db)
    c.execute("DELETE FROM menage_fichiers")
    c.execute("DELETE FROM menage_lots")
    c.commit()
    lot_dir = os.path.join(env.q, S.base_id_of_P(env.lib), "L1")
    os.makedirs(os.path.join(lot_dir, "Vacances_Secretes_2019.jpg"))
    with open(os.path.join(lot_dir, "index.csv"), "a") as fh:
        fh.write("\t".join(["ecarte", os.path.relpath(os.path.join(lot_dir, "Vacances_Secretes_2019.jpg"), str(env.tmp)),
                            os.path.join(str(env.tmp), "x.jpg"), "", "1", str(env.tmp)]) + "\n")
    try:
        out = mg(env, capsys, "adopter", lot_dir)
    except SystemExit as e:
        out = str(e)
    assert "Vacances" not in out


def test_X7_delai_d_essai_jamais_sur_la_base_normale(env, capsys, monkeypatch):
    _ecarte(env, capsys, monkeypatch, jours=0)
    monkeypatch.setenv("TRIPHOTOS_ESSAI_DELAI_JOURS", "0")
    monkeypatch.setattr(M.P, "DB", "/ailleurs/inventaire.db")
    with pytest.raises(SystemExit) as ex:                       # base NON marquée « essai » : variable sans effet
        mg(env, capsys, "purger", "--lot", "1")
    assert "Délai de réflexion" in str(ex.value)
    c = sqlite3.connect(env.db)
    c.execute("INSERT INTO meta VALUES ('essai', '1')")
    c.commit()
    c.close()
    monkeypatch.setattr(M.P, "DB", env.db)                       # marquée, mais c'est la base normale
    with pytest.raises(SystemExit) as ex:
        mg(env, capsys, "purger", "--lot", "1")
    assert "Délai de réflexion" in str(ex.value)
    monkeypatch.setattr(M.P, "DB", "/ailleurs/inventaire.db")     # base d'essai marquée : permis
    out = mg(env, capsys, "purger", "--lot", "1")
    assert "base d'essai" in out and "supprimés définitivement      6" in out


def test_V6_delai_d_essai_base_normale_par_un_autre_chemin(env, capsys, monkeypatch):
    """Constat 3 : la base normale atteinte par un lien (jonction, nom court…) reste protégée."""
    import argparse as ap
    c = sqlite3.connect(env.db)
    c.execute("INSERT INTO meta VALUES ('essai', '1')")          # même marquée par erreur
    c.commit()
    monkeypatch.setenv("TRIPHOTOS_ESSAI_DELAI_JOURS", "0")
    monkeypatch.setattr(M.P, "DB", env.db)
    alias = env.tmp / "alias"
    try:
        _lien_dossier(alias, os.path.dirname(env.db))
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("lien impossible ici")
    autre = str(alias / os.path.basename(env.db))
    assert os.path.samefile(autre, env.db)
    assert M._delai(ap.Namespace(db=autre), c) == M.DELAI_JOURS
    c.close()


def test_X8_journal_intention_purge_puis_purge(env, capsys, monkeypatch):
    _ecarte(env, capsys, monkeypatch)
    mg(env, capsys, "purger", "--lot", "1")
    idx = os.path.join(env.q, S.base_id_of_P(env.lib), "L1", "index.csv")
    etats = [l.split("\t")[0] for l in open(idx).read().splitlines()]
    assert etats.count("intention_purge") == 6 and etats.count("purge") == 6


def test_X9_retour_refuse_si_jonction_au_dessus(env, capsys):
    mg(env, capsys, "preparer", "--source", env.src)
    mg(env, capsys, "ecarter", "--lot", "1")
    shutil.rmtree(os.path.join(env.src, "DCIM"))
    os.makedirs(env.tmp / "ailleurs")
    _lien_dossier(os.path.join(env.src, "DCIM"), env.tmp / "ailleurs")    # jonction sous Windows (sans droits)
    out = mg(env, capsys, "remettre", "--lot", "1")
    assert os.listdir(env.tmp / "ailleurs") == []
    assert "restent à l'écart" in out


# ============================================================================= V : relecture Claude Code (nov. 2026)

def _sessions(db):
    c = sqlite3.connect(db)
    try:
        return c.execute("SELECT id, annulee FROM sessions ORDER BY id").fetchall()
    finally:
        c.close()


def _journal(db):
    c = sqlite3.connect(db)
    try:
        return c.execute("SELECT status, COUNT(*) FROM journal GROUP BY status ORDER BY status").fetchall()
    finally:
        c.close()


def test_V1_annuler_photheque_debranchee_refuse(env, capsys):
    """Constat 1 : disque de la photothèque absent (dossier introuvable) -> refus, base intacte."""
    mg(env, capsys, "preparer", "--source", env.src)
    mg(env, capsys, "ecarter", "--lot", "1")
    j0, lib0 = _journal(env.db), files(env, "lib")
    off = env.lib + "_debranche"
    os.rename(env.lib, off)
    try:
        with pytest.raises(SystemExit) as ex:
            annuler_reel(["annuler", "--db", env.db, "--session", "1", "--oui"])
    finally:
        os.rename(off, env.lib)
    assert "REFUSÉE" in str(ex.value) and "Rien n'a été modifié" in str(ex.value)
    assert _sessions(env.db)[0][1] is None and _journal(env.db) == j0 and files(env, "lib") == lib0
    B.phototheque(sqlite3.connect(env.db))                    # la base connaît toujours sa photothèque


def test_V2_annuler_autre_disque_a_la_meme_lettre_refuse(env, capsys, monkeypatch):
    """Constat 1, variante : un autre disque (autre numéro) occupe la lettre -> refus avant toute question."""
    mg(env, capsys, "preparer", "--source", env.src)
    mg(env, capsys, "ecarter", "--lot", "1")
    lib0 = files(env, "lib")
    monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps({str(env.tmp): {"serial": "BBBB", "label": "X"}}))

    def interdit(*a):
        raise AssertionError("question posée avant d'identifier le disque")
    monkeypatch.setattr("builtins.input", interdit)
    with pytest.raises(SystemExit) as ex:
        C.main_args(["annuler", "--db", env.db, "--session", "1"])
    assert "REFUSÉE" in str(ex.value)
    assert _sessions(env.db)[0][1] is None and files(env, "lib") == lib0


def test_V3_annuler_contenu_confie_efface_a_la_main(env, capsys):
    """Constat 1, partie 2 : un contenu confié ABSENT de la photothèque n'est jamais « annulé »."""
    mg(env, capsys, "preparer", "--source", env.src)
    mg(env, capsys, "ecarter", "--lot", "1")
    conf = S.confies(sqlite3.connect(env.db), env.lib)
    victime = next(os.path.join(dp, f) for dp, _, fs in os.walk(env.lib) for f in fs
                   if "_TriPhotos" not in dp and C.sha_file(os.path.join(dp, f)) in conf)
    os.remove(victime)
    annuler_reel(["annuler", "--db", env.db, "--session", "1", "--oui"])
    out = capsys.readouterr().out
    assert "ABSENT de la photothèque : attendu quand même" in out and "menage restaurer" in out
    assert _sessions(env.db)[0][1] is None                    # la session reste active
    c = sqlite3.connect(env.db)
    assert not c.execute("SELECT 1 FROM journal WHERE status='annule' AND sha256 IN (%s)" %
                         ",".join("?" * len(conf)), list(conf)).fetchone()
    c.close()


def test_V4_annuler_photheque_d_une_autre_base_refuse(env, capsys):
    """Constat 1 : le bon dossier, mais le marqueur d'une autre base -> refus."""
    mk = os.path.join(env.lib, S.DOSSIER_OUTIL, S.MARQUEUR_P)
    txt = open(mk, encoding="utf-8").read()
    open(mk, "w", encoding="utf-8").write("\n".join("base=AUTRE" if l.startswith("base=") else l
                                                    for l in txt.splitlines()))
    with pytest.raises(SystemExit) as ex:
        annuler_reel(["annuler", "--db", env.db, "--session", "1", "--oui"])
    assert "autre base" in str(ex.value)


def test_V5_oui_ne_suffit_pas_pour_une_copie_reelle(env, capsys, monkeypatch):
    """Constat 5 : --oui n'évite plus la confirmation tapée d'une copie réelle."""
    lib0 = files(env, "lib")
    monkeypatch.setattr("builtins.input", lambda *a: "oui")
    with pytest.raises(SystemExit) as ex:
        C.main_args(["annuler", "--db", env.db, "--session", "1", "--oui"])
    out = capsys.readouterr().out
    assert "--oui ne vaut pas pour une copie réelle" in out and "abandonnée" in str(ex.value)
    assert files(env, "lib") == lib0 and _sessions(env.db)[0][1] is None


@pytest.mark.skipif(os.name != "nt", reason="attributs Windows")
def test_V7_purge_refusee_rend_la_lecture_seule(tmp_path):
    """Constat 8 : suppression refusée -> la copie à l'écart garde son attribut « lecture seule »."""
    import stat
    import hashlib
    q = tmp_path / "q.jpg"
    q.write_bytes(b"contenu")
    os.chmod(q, stat.S_IREAD)
    with pytest.raises(OSError):
        M.supprimer_verrouille(str(q), "0" * 64)                 # mauvaise empreinte : refus
    assert q.exists() and os.stat(q).st_file_attributes & 0x1
    M.supprimer_verrouille(str(q), hashlib.sha256(b"contenu").hexdigest())   # bonne empreinte : supprimé
    assert not q.exists()


def _ouvertes(sous):
    """Connexions SQLite encore OUVERTES sur une base rangée sous le dossier sous (les autres tests n'y comptent pas)."""
    import gc
    n = 0
    for o in gc.get_objects():
        if isinstance(o, sqlite3.Connection):
            try:
                f = o.execute("PRAGMA database_list").fetchone()[2]
            except sqlite3.ProgrammingError:                      # fermée
                continue
            if f and os.path.normcase(f).startswith(os.path.normcase(str(sous))):
                n += 1
    return n


def test_V8_commandes_referment_leurs_bases(tmp_path, monkeypatch, capsys):
    """Base jamais laissée ouverte par une commande (l'assistant enchaîne tout dans un seul processus :
    sous Windows, une base ouverte empêche d'éjecter le disque ou de déplacer le dossier)."""
    fam = tmp_path / "FAM"
    fam.mkdir()
    (tmp_path / "D2").mkdir()
    monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps({str(fam): {"serial": "F1", "label": "Famille"}}))
    monkeypatch.setenv("TRIPHOTOS_DISQUES", json.dumps({str(tmp_path): "d1", str(tmp_path / "D2"): "d2"}))
    monkeypatch.setenv("TRIPHOTOS_BOOT", "1000")
    db, lib = _setup_lib(fam)
    bk = str(tmp_path / "D2" / "Sauvegarde")
    app(db)
    K.main_args(["--db", db, "--complet"])
    B.main([bk, "--db", db])
    monkeypatch.setenv("TRIPHOTOS_BOOT", "2000")
    B.main(["--verifier", bk, "--db", db])
    M.main(["preparer", "--source", str(fam / "src"), "--db", db])
    M.main(["etat", "--db", db])
    with pytest.raises(SystemExit):
        M.main(["purger", "--lot", "9", "--db", db])               # sortie en erreur : fermée quand même
    assert _ouvertes(tmp_path) == 0
    os.rename(fam, tmp_path / "FAM2")                              # refusé sous Windows si la base était ouverte


def test_V9_disque_change_pendant_la_confirmation(env, capsys, monkeypatch):
    """Revue des corrections : le disque est REvérifié après la confirmation (elle a pu attendre des heures)."""
    lib0 = files(env, "lib")

    def debranche_pendant_la_question(*a):
        monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps({str(env.tmp): {"serial": "BBBB", "label": "X"}}))
        return "ANNULER"
    monkeypatch.setattr("builtins.input", debranche_pendant_la_question)
    with pytest.raises(SystemExit) as ex:
        C.main_args(["annuler", "--db", env.db, "--session", "1"])
    assert "a changé pendant la confirmation" in str(ex.value)
    assert files(env, "lib") == lib0 and _sessions(env.db)[0][1] is None


def test_V10_copie_reelle_sans_marqueur_refusee(env, capsys, monkeypatch):
    """Un dossier du même nom sans marqueur (autre disque, base sans numéro noté) : refus."""
    monkeypatch.delenv("TRIPHOTOS_VOLUMES")
    os.rename(env.lib, env.lib + "_vrai")
    os.makedirs(env.lib)
    with pytest.raises(SystemExit) as ex:
        annuler_reel(["annuler", "--db", env.db, "--session", "1"])
    assert "pas de marqueur" in str(ex.value) and _sessions(env.db)[0][1] is None


def test_V11_identifier_compare_les_numeros_de_serie(env):
    """volumes.identifier seul (sans suivre()) : un autre numéro à la lettre notée -> refus motivé."""
    from tri_photos import volumes as V
    c = sqlite3.connect(env.db)
    c.executescript(V.SCHEMA)
    c.execute("INSERT OR REPLACE INTO volumes (serial, mount, label, seen) VALUES ('AAAA', ?, 'T', '')",
              (str(env.tmp) + os.sep,))
    ls_a = {str(env.tmp) + os.sep: {"serial": "AAAA", "label": "T"}}
    ls_b = {str(env.tmp) + os.sep: {"serial": "BBBB", "label": "X"}}
    assert V.identifier(c, env.lib, ls=ls_a) is None
    assert "autre disque" in V.identifier(c, env.lib, ls=ls_b)
    assert "autre disque" in V.identifier(c, env.lib, ls={})             # lettre non identifiable
    c.close()


def test_V12_annuler_dans_une_sauvegarde_refuse(env, capsys):
    """La racine d'une session pointée DANS une sauvegarde (copie de la photothèque) : refus."""
    c = sqlite3.connect(env.db)
    c.execute("UPDATE sessions SET racine=? WHERE id=1", (os.path.join(env.bk, "Phototheque"),))
    c.commit()
    c.close()
    with pytest.raises(SystemExit) as ex:
        annuler_reel(["annuler", "--db", env.db, "--session", "1"])
    assert "sauvegarde" in str(ex.value)


def test_renommer_retente_un_refus_passager_puis_abandonne(tmp_path, monkeypatch):
    """L'aide des tests : un refus passager est retenté ; un refus qui dure remonte (pas de faux succès)."""
    (tmp_path / "a").mkdir()
    vrai, refus = os.rename, [2]

    def rename_capricieux(s, d):
        if refus[0]:
            refus[0] -= 1
            raise PermissionError(5, "Accès refusé")
        return vrai(s, d)
    monkeypatch.setattr(os, "rename", rename_capricieux)
    renommer(tmp_path / "a", tmp_path / "b", pause=0)
    assert (tmp_path / "b").is_dir() and refus[0] == 0
    refus[0] = 99
    with pytest.raises(PermissionError):
        renommer(tmp_path / "b", tmp_path / "c", essais=3, pause=0)
    assert refus[0] == 96 and (tmp_path / "b").is_dir()
