"""Sauvegarde (phase 2 du ménage) : copie additive sur un autre disque physique, preuve par relecture
après redémarrage ou débranchement.  N (nominal) / A (alternatif) / E (erreur).
    TZ=Europe/Paris python -m pytest -q tests/test_sauvegarde.py"""
import os
import sys
import json
import shutil
import sqlite3
import time
import argparse

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
sys.path.insert(0, BASE)
sys.path.insert(0, HERE)
from tri_photos import socle as S             # noqa: E402
from tri_photos import inventaire as I        # noqa: E402
from tri_photos import classer as C           # noqa: E402
from tri_photos import sauvegarde as B        # noqa: E402
from test_classer import _setup_lib, app, jpeg, scan   # noqa: E402


def all_files(d):
    return sorted(os.path.relpath(os.path.join(dp, f), d) for dp, _, fs in os.walk(d) for f in fs)


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Photothèque réelle sur le « disque d1 », sauvegarde prévue sur le « disque d2 »."""
    db, lib = _setup_lib(tmp_path)
    app(db)
    (tmp_path / "D2").mkdir()
    monkeypatch.setenv("TRIPHOTOS_DISQUES", json.dumps({str(tmp_path): "d1", str(tmp_path / "D2"): "d2"}))
    monkeypatch.setenv("TRIPHOTOS_BOOT", "1000")
    return argparse.Namespace(db=db, lib=str(lib), bk=str(tmp_path / "D2" / "Sauvegarde"), tmp=tmp_path)


def sv(e, capsys, *a):
    B.main([*a, "--db", e.db])
    return capsys.readouterr().out


def rows(e):
    c = sqlite3.connect(e.db)
    return {r[0]: r[1:] for r in c.execute("SELECT rel, sha, etat, preuve FROM sauvegarde_fichiers")}


def reboot(monkeypatch, t="999999"):
    monkeypatch.setenv("TRIPHOTOS_BOOT", t)


def mirror(e, rel=""):
    return os.path.join(e.bk, B.MIROIR, rel)


# ============================================================================= nominal

def test_N1_premiere_sauvegarde_copie_tout_a_l_identique(env, capsys):
    out = sv(env, capsys, env.bk)
    assert all_files(mirror(env)) == all_files(env.lib)                       # registres _TriPhotos compris
    for f in all_files(env.lib):
        assert open(os.path.join(env.lib, f), "rb").read() == open(mirror(env, f), "rb").read()
        assert int(os.path.getmtime(os.path.join(env.lib, f))) == int(os.path.getmtime(mirror(env, f)))
    assert B.lire_marqueur(env.bk)["base"] == S.base_id_of_P(env.lib)
    assert any(f.startswith("inventaire_") for f in os.listdir(os.path.join(env.bk, B.BASES)))
    assert {v[1] for v in rows(env).values()} == {"copie"}
    assert "pourra compter pour le ménage" in out and "--verifier" in out
    assert "IMG_" not in out                                                   # aucun nom de photo


def test_N2_relance_ne_recopie_rien(env, capsys):
    sv(env, capsys, env.bk)
    before = {f: os.path.getmtime(mirror(env, f)) for f in all_files(mirror(env))}
    out = sv(env, capsys, env.bk)
    assert "copiés maintenant             0" in out
    assert {f: os.path.getmtime(mirror(env, f)) for f in all_files(mirror(env))} == before
    assert not os.path.exists(os.path.join(env.bk, B.VERSIONS))


def test_N3_verification_apres_redemarrage_prouve_tout(env, capsys, monkeypatch):
    sv(env, capsys, env.bk)
    reboot(monkeypatch)
    out = sv(env, capsys, "--verifier", env.bk)
    assert "VERDICT : sauvegarde PROUVÉE" in out
    assert {v[1:] for v in rows(env).values()} == {("verifie", "redemarrage")}
    c = sqlite3.connect(env.db)
    sha = next(iter(rows(env).values()))[0]
    assert B.couverture(c, sha)


def test_N4_verification_meme_demarrage_ne_prouve_rien(env, capsys, monkeypatch):
    sv(env, capsys, env.bk)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    out = sv(env, capsys, "--verifier", env.bk)
    assert "pas encore prouvés" in out and "PROUVÉE" not in out
    assert {v[1] for v in rows(env).values()} == {"copie"}
    c = sqlite3.connect(env.db)
    assert not B.couverture(c, next(iter(rows(env).values()))[0])


def test_N5_verification_par_debranchement_observe(env, capsys):
    sv(env, capsys, env.bk)
    db = I.open_db(env.db, create=False)
    B.schema(db)
    args = argparse.Namespace(dossier=env.bk, nouveaux=False, debrancher=True, exemples=False)
    B.cmd_verifier(args, db, debrancher=lambda cible, out: cible)
    assert {v[1:] for v in rows(env).values()} == {("verifie", "debranchement")}
    assert "PROUVÉE" in capsys.readouterr().out


def test_N6_nouvelle_photo_seule_copiee(env, capsys):
    sv(env, capsys, env.bk)
    jpeg(os.path.join(env.lib, "Photos", "nouvelle.jpg"), color=(9, 9, 9))
    out = sv(env, capsys, env.bk)
    assert "copiés maintenant             1" in out
    assert os.path.isfile(mirror(env, os.path.join("Photos", "nouvelle.jpg")))


def test_N7_etat_liste_les_sauvegardes(env, capsys):
    out = sv(env, capsys)
    assert "Aucune sauvegarde" in out
    sv(env, capsys, env.bk)
    out = sv(env, capsys)
    assert env.bk in out and "compte pour le ménage : oui" in out and "jamais" in out


# ============================================================================= alternatifs

def _one_photo(e):
    return next(f for f in all_files(e.lib) if f.endswith(".jpg") and "_TriPhotos" not in f)


def test_A1_photo_modifiee_l_ancienne_version_est_gardee(env, capsys, monkeypatch):
    sv(env, capsys, env.bk)
    reboot(monkeypatch)
    sv(env, capsys, "--verifier", env.bk)
    f = _one_photo(env)
    old = open(mirror(env, f), "rb").read()
    jpeg(os.path.join(env.lib, f), color=(200, 10, 10), mtime=1_700_000_000)   # « rotation » dans la photothèque
    out = sv(env, capsys, env.bk)
    assert "anciennes versions gardées    1" in out
    assert open(mirror(env, f), "rb").read() == open(os.path.join(env.lib, f), "rb").read()
    vers = [p for p in all_files(os.path.join(env.bk, B.VERSIONS))]
    assert len(vers) == 1 and open(os.path.join(env.bk, B.VERSIONS, vers[0]), "rb").read() == old
    r = rows(env)
    anc = [k for k, v in r.items() if v[1] == "ancienne"]
    assert len(anc) == 1 and r[anc[0]][2] == "redemarrage"                     # sa preuve est conservée


def test_A2_date_seule_changee_pas_de_version(env, capsys):
    sv(env, capsys, env.bk)
    f = os.path.join(env.lib, _one_photo(env))
    os.utime(f, (1_650_000_000, 1_650_000_000))
    out = sv(env, capsys, env.bk)
    assert "copiés maintenant             0" in out
    assert not os.path.exists(os.path.join(env.bk, B.VERSIONS))


def test_A3_photo_retiree_de_la_phototheque_reste_dans_la_sauvegarde(env, capsys):
    sv(env, capsys, env.bk)
    f = _one_photo(env)
    os.remove(os.path.join(env.lib, f))
    out = sv(env, capsys, env.bk)
    assert "plus dans la photothèque      1" in out
    assert os.path.isfile(mirror(env, f))


def test_A4_copie_abimee_detectee_mise_de_cote_puis_reparee(env, capsys, monkeypatch):
    sv(env, capsys, env.bk)
    f = _one_photo(env)
    data = bytearray(open(mirror(env, f), "rb").read())
    data[100] ^= 0xFF                                                          # bit pourri, même taille
    open(mirror(env, f), "wb").write(bytes(data))
    reboot(monkeypatch)
    out = sv(env, capsys, "--verifier", env.bk)
    assert "ABÎMÉS (contenu différent)          1" in out and "ABÎMÉE" in out
    out = sv(env, capsys, "--verifier", env.bk, "--exemples")
    assert f in out                                                            # nom seulement avec --exemples
    out = sv(env, capsys, env.bk)
    assert "copies abîmées mises de côté  1" in out
    assert open(mirror(env, f), "rb").read() == open(os.path.join(env.lib, f), "rb").read()
    kept = all_files(os.path.join(env.bk, B.VERSIONS))
    assert len(kept) == 1 and open(os.path.join(env.bk, B.VERSIONS, kept[0]), "rb").read() == bytes(data)
    reboot(monkeypatch, "5000000")
    out = sv(env, capsys, "--verifier", env.bk)
    assert "VERDICT : sauvegarde PROUVÉE" in out


def test_A5_interruption_puis_reprise(env, capsys, monkeypatch):
    real = B.copier
    n = {"i": 0}

    def flaky(src, dst):
        n["i"] += 1
        if n["i"] == 3:
            raise KeyboardInterrupt
        return real(src, dst)
    monkeypatch.setattr(B, "copier", flaky)
    with pytest.raises(SystemExit) as ex:
        sv(env, capsys, env.bk)
    assert ex.value.code == 130
    assert "Interrompue" in capsys.readouterr().out
    monkeypatch.setattr(B, "copier", real)
    out = sv(env, capsys, env.bk)
    assert "copiés maintenant             0" not in out
    assert all_files(mirror(env)) == all_files(env.lib)
    assert not [f for f in all_files(env.bk) if f.endswith(B.TMP_SUFFIX)]


def test_A6_copie_placee_mais_pas_notee_reconnue_sans_version(env, capsys):
    sv(env, capsys, env.bk)
    c = sqlite3.connect(env.db)
    c.execute("DELETE FROM sauvegarde_fichiers")                               # coupure entre placement et note
    c.commit()
    out = sv(env, capsys, env.bk)
    assert "copiés maintenant             0" in out
    assert not os.path.exists(os.path.join(env.bk, B.VERSIONS))
    assert len(rows(env)) == len(all_files(env.lib))


def test_A7_temporaires_retires_mais_vrai_fichier_part_garde(env, capsys):
    sv(env, capsys, env.bk)
    open(mirror(env, "x.jpg.deadbeef.part~"), "wb").write(b"moitie")
    open(os.path.join(env.lib, "mon fichier.part~"), "wb").write(b"vrai fichier de l'utilisateur")
    out = sv(env, capsys, env.bk)
    assert "temporaires retirés           1" in out
    assert not os.path.exists(mirror(env, "x.jpg.deadbeef.part~"))
    assert os.path.isfile(mirror(env, "mon fichier.part~"))


def test_A8_meme_disque_physique_faite_mais_ne_compte_pas(env, capsys, monkeypatch):
    monkeypatch.setenv("TRIPHOTOS_DISQUES", json.dumps({str(env.tmp): "d1"}))
    out = sv(env, capsys, env.bk)
    assert "NE COMPTE PAS" in out and "MÊME disque physique" in out
    assert os.path.isfile(mirror(env, _one_photo(env)))
    assert sqlite3.connect(env.db).execute("SELECT compte FROM sauvegardes").fetchone()[0] == 0


def test_A9_disque_non_identifiable_ne_compte_pas(env, capsys, monkeypatch):
    monkeypatch.setenv("TRIPHOTOS_DISQUES", json.dumps({str(env.lib): "d1"}))
    out = sv(env, capsys, env.bk)
    assert "NE COMPTE PAS" in out and "non identifiable" in out


def test_A10_dossier_synchronise_ne_compte_pas(env, capsys):
    bk = os.path.join(env.tmp, "D2", "OneDrive - Perso", "Sauvegarde")
    os.makedirs(os.path.dirname(bk))
    B.main([bk, "--db", env.db])
    out = capsys.readouterr().out
    assert "NE COMPTE PAS" in out and "onedrive" in out.lower()


def test_A11_base_perdue_la_sauvegarde_existante_est_reprise_sans_recopie(env, capsys):
    sv(env, capsys, env.bk)
    c = sqlite3.connect(env.db)
    c.execute("DELETE FROM sauvegarde_fichiers")
    c.execute("DELETE FROM sauvegardes")
    c.commit()
    out = sv(env, capsys, env.bk)
    assert "Mise à jour de la sauvegarde" in out and "copiés maintenant             0" in out


def test_A12_debranchement_observe_lettre_changee(tmp_path):
    e_drv, f_drv = tmp_path / "E", tmp_path / "F"
    bk = e_drv / "Sauv"
    bk.mkdir(parents=True)
    B.poser_marqueur(str(bk), "sid1", "b1")
    seq = iter(["on", "off", "moved"])
    state = {"s": "on"}

    def ls():
        s = state["s"] = next(seq, state["s"])
        if s == "on":
            return {str(e_drv) + os.sep: {"serial": "AAAA", "label": "Ext"}}
        if s == "off":
            os.rename(e_drv, f_drv)                                            # Windows lui donne une autre lettre
            return {}
        return {str(f_drv) + os.sep: {"serial": "AAAA", "label": "Ext"}}
    out = []
    new = B.attendre_debranchement(str(bk), out=out.append, poll=0, ls_fn=ls)
    assert new == str(f_drv / "Sauv")
    assert any("Débranche" in o for o in out) and any("rebranché" in o for o in out)


def test_A13_scan_du_disque_de_sauvegarde_l_ignore(env, capsys):
    sv(env, capsys, env.bk)
    jpeg(env.tmp / "D2" / "autre" / "z.jpg", color=(5, 6, 7))
    scan(env.tmp, env.tmp / "D2")
    c = sqlite3.connect(env.db)
    paths = [p for (p,) in c.execute("SELECT path FROM files")]
    assert any(p.endswith("z.jpg") for p in paths)
    assert not [p for p in paths if p.startswith(env.bk)]


def test_A14_verifier_nouveaux_ne_relit_que_le_non_prouve(env, capsys, monkeypatch):
    sv(env, capsys, env.bk)
    reboot(monkeypatch)
    sv(env, capsys, "--verifier", env.bk)
    jpeg(os.path.join(env.lib, "Photos", "n2.jpg"), color=(4, 4, 4))
    sv(env, capsys, env.bk)
    reboot(monkeypatch, "7000000")
    out = sv(env, capsys, "--verifier", "--nouveaux", env.bk)
    assert "1 fichiers ===" in out and "nouveaux fichiers sont prouvés" in out


# ============================================================================= erreurs (refus : rien n'est fait)

def _refused(e, capsys, target, *extra):
    def vus():                                   # le journal de la commande va à côté de la base (pas la cible)
        return os.path.exists(target) and [f for f in all_files(target) if not f.startswith("journaux" + os.sep)]
    before = vus()
    with pytest.raises(SystemExit) as ex:
        B.main([target, "--db", e.db, *extra])
    assert vus() == before
    return str(ex.value)


def test_E1_dans_la_phototheque_refuse(env, capsys):
    assert "ni dans la photothèque" in _refused(env, capsys, os.path.join(env.lib, "sauv"))


def test_E2_contenant_la_phototheque_refuse(env, capsys):
    assert "ni la contenir" in _refused(env, capsys, str(env.tmp))


def test_E3_dossier_non_vide_non_marque_refuse(env, capsys):
    d = env.tmp / "D2" / "MesDocs"
    d.mkdir()
    (d / "important.txt").write_text("à moi")
    assert "n'est pas vide" in _refused(env, capsys, str(d))
    assert (d / "important.txt").read_text() == "à moi"


def test_E4_racine_de_disque_refusee(env, capsys):
    with pytest.raises(SystemExit) as ex:
        B.main([os.path.abspath(os.sep), "--db", env.db])
    assert "pas la racine" in str(ex.value)


def test_E5_sauvegarde_d_une_autre_base_refusee(env, capsys):
    os.makedirs(env.bk)
    B.poser_marqueur(env.bk, "autre", "base-etrangere")
    assert "AUTRE base" in _refused(env, capsys, env.bk)


def test_E6_pas_de_phototheque_reelle_refuse(tmp_path, monkeypatch, capsys):
    db, lib = _setup_lib(tmp_path)
    app(db, "--echantillon", "2", "--racine", str(tmp_path / "Essai"))
    with pytest.raises(SystemExit) as ex:
        B.main([str(tmp_path / "D2" / "S"), "--db", db])
    assert "Aucune photothèque réelle" in str(ex.value)
    assert not (tmp_path / "D2").exists()


def test_E7_espace_insuffisant_refuse_avant_tout(env, capsys, monkeypatch):
    monkeypatch.setattr(B.shutil, "disk_usage", lambda p: argparse.Namespace(free=10, total=10, used=0))
    assert "Espace insuffisant" in _refused(env, capsys, env.bk)
    assert not os.path.exists(env.bk)


def test_E8_dans_le_dossier_de_l_outil_refuse(env, capsys, monkeypatch):
    monkeypatch.setattr(B.P, "BASE", str(env.tmp / "D2"))
    assert "dossier de l'outil" in _refused(env, capsys, env.bk)


def test_E9_dans_une_quarantaine_refuse(env, capsys):
    q = env.tmp / "D2" / S.QUARANTAINE
    q.mkdir()
    assert "protégé" in _refused(env, capsys, str(q / "S"))


def test_E10_dans_une_autre_sauvegarde_refuse(env, capsys):
    sv(env, capsys, env.bk)
    assert "protégé" in _refused(env, capsys, os.path.join(env.bk, "imbriquee"))


def test_E11_verifier_dossier_non_marque_ou_inconnu(env, capsys):
    d = env.tmp / "D2" / "vide"
    d.mkdir()
    with pytest.raises(SystemExit) as ex:
        sv(env, capsys, "--verifier", str(d))
    assert "n'est pas une sauvegarde" in str(ex.value)
    B.poser_marqueur(str(d), "inconnue", S.base_id_of_P(env.lib))
    with pytest.raises(SystemExit) as ex:
        sv(env, capsys, "--verifier", str(d))
    assert "inconnue de cette base" in str(ex.value)


def test_E12_disque_disparu_pendant_la_verification(env, capsys, monkeypatch):
    sv(env, capsys, env.bk)
    reboot(monkeypatch)
    real = B.sha_file
    n = {"i": 0}

    def gone(p):
        n["i"] += 1
        if n["i"] == 2:
            shutil.move(env.bk, str(env.tmp / "ailleurs"))                     # disque arraché
        return real(p)
    monkeypatch.setattr(B, "sha_file", gone)
    with pytest.raises(SystemExit) as ex:
        sv(env, capsys, "--verifier", env.bk)
    assert "a disparu" in str(ex.value)
    assert "manquant" not in {v[1] for v in rows(env).values()}


def test_E13_fichier_supprime_a_la_main_puis_recopie(env, capsys, monkeypatch):
    sv(env, capsys, env.bk)
    f = _one_photo(env)
    os.remove(mirror(env, f))
    reboot(monkeypatch)
    out = sv(env, capsys, "--verifier", env.bk)
    assert "MANQUANTS" in out and "ABÎMÉE" in out
    sv(env, capsys, env.bk)
    assert os.path.isfile(mirror(env, f))
    reboot(monkeypatch, "8000000")
    assert "PROUVÉE" in sv(env, capsys, "--verifier", env.bk)


def test_E14_source_modifiee_pendant_la_copie_rien_n_est_place(tmp_path, monkeypatch):
    src, dst = tmp_path / "a.jpg", tmp_path / "out" / "a.jpg"
    src.write_bytes(b"x" * 5000)
    real = os.fsync

    def meddle(fd):
        with open(src, "ab") as f:
            f.write(b"y")
        return real(fd)
    monkeypatch.setattr(B.os, "fsync", meddle)
    with pytest.raises(B.Change):
        B.copier(str(src), str(dst))
    assert not dst.exists() and os.listdir(tmp_path / "out") == []


def test_E15_jamais_d_ecrasement(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.write_text("nouveau")
    b.write_text("précieux")
    with pytest.raises(FileExistsError):
        S.deplacer_sans_ecraser(str(a), str(b))
    assert b.read_text() == "précieux" and a.read_text() == "nouveau"


def test_E16_contenu_confie_absent_de_la_phototheque_alerte(env, capsys):
    c = I.open_db(env.db, create=False)
    S.confier(c, env.lib, [("f" * 64, 10)], "L1")
    c.commit()
    c.close()
    out = sv(env, capsys, env.bk)
    assert "MANQUENT dans la photothèque" in out


def test_E17_copie_impossible_comptee_et_bilan_incomplet(env, capsys, monkeypatch):
    real = B.copier
    n = {"i": 0}

    def fail(src, dst):
        n["i"] += 1
        if n["i"] == 1:
            raise PermissionError("verrouillé")
        return real(src, dst)
    monkeypatch.setattr(B, "copier", fail)
    out = sv(env, capsys, env.bk)
    assert "NON copiés                  1" in out
    assert sqlite3.connect(env.db).execute("SELECT copie_complete FROM sauvegardes").fetchone()[0] == 0
    monkeypatch.setattr(B, "copier", real)
    out = sv(env, capsys, env.bk)
    assert "copiés maintenant             1" in out
    assert sqlite3.connect(env.db).execute("SELECT copie_complete FROM sauvegardes").fetchone()[0] == 1


def test_E18_debranchement_non_observe_rien_n_est_verifie(env, capsys):
    sv(env, capsys, env.bk)
    db = I.open_db(env.db, create=False)
    B.schema(db)
    args = argparse.Namespace(dossier=env.bk, nouveaux=False, debrancher=True, exemples=False)
    with pytest.raises(SystemExit) as ex:
        B.cmd_verifier(args, db, debrancher=lambda cible, out: None)
    assert "non observé" in str(ex.value)
    assert {v[1] for v in rows(env).values()} == {"copie"}


def test_E19_debranchement_autre_sauvegarde_au_retour_refuse(env, capsys):
    sv(env, capsys, env.bk)
    other = env.tmp / "D2" / "Autre"
    other.mkdir()
    B.poser_marqueur(str(other), "pas-la-meme", "x")
    db = I.open_db(env.db, create=False)
    B.schema(db)
    args = argparse.Namespace(dossier=env.bk, nouveaux=False, debrancher=True, exemples=False)
    with pytest.raises(SystemExit) as ex:
        B.cmd_verifier(args, db, debrancher=lambda cible, out: str(other))
    assert "plus la même sauvegarde" in str(ex.value)


def test_E20_meme_demarrage_prudent():
    assert S.meme_demarrage("b:41", "b:41")
    assert not S.meme_demarrage("b:41", "b:42")         # compteur de démarrages de Windows
    assert S.meme_demarrage(None, "b:42")               # inconnu : considéré comme le même (prudent)
    assert S.meme_demarrage(1762000000, "b:42")         # ancien format (horloge) : prudent
    assert S.meme_demarrage("b:41", "u:42")             # démarrage rapide maintenant : pas une preuve
    assert not S.meme_demarrage("u:41", "b:42")         # copie pendant un démarrage rapide, puis vrai redémarrage


# ============================================================================= revue hostile (R)

def _sha(p):
    import hashlib
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def _prove(env, capsys, monkeypatch):
    sv(env, capsys, env.bk)
    reboot(monkeypatch)
    sv(env, capsys, "--verifier", env.bk)


def test_R1_ancienne_version_disparue_perd_sa_preuve(env, capsys, monkeypatch):
    _prove(env, capsys, monkeypatch)
    f = _one_photo(env)
    jpeg(os.path.join(env.lib, f), color=(200, 10, 10), mtime=1_700_000_000)
    sv(env, capsys, env.bk)
    anc = [k for k, v in rows(env).items() if v[1] == "ancienne"][0]
    old_sha = rows(env)[anc][0]
    os.remove(os.path.join(env.bk, anc))
    reboot(monkeypatch, "5000000")
    out = sv(env, capsys, "--verifier", env.bk)
    assert "n'est plus compté" in out
    assert not [h for h in B.couverture(sqlite3.connect(env.db), old_sha) if h[1] == anc]


def test_R2_fichier_illisible_perd_sa_preuve(env, capsys, monkeypatch):
    _prove(env, capsys, monkeypatch)
    rel = os.path.join(B.MIROIR, _one_photo(env))
    real = B.sha_file

    def bad(p):
        if p.endswith(rel):
            raise OSError(5, "I/O error")
        return real(p)
    monkeypatch.setattr(B, "sha_file", bad)
    reboot(monkeypatch, "5000000")
    out = sv(env, capsys, "--verifier", env.bk)
    assert rows(env)[rel][1:] == ("illisible", None) and "ABÎMÉE" in out


def test_R3_coupure_brutale_apres_mise_de_cote_aucune_fausse_preuve(env, capsys, monkeypatch):
    _prove(env, capsys, monkeypatch)
    f = _one_photo(env)
    old_sha = rows(env)[os.path.join(B.MIROIR, f)][0]
    jpeg(os.path.join(env.lib, f), color=(200, 10, 10), mtime=1_700_000_000)
    real = B.copier

    def killed(src, dst):
        real(src, dst)
        raise RuntimeError("fenêtre fermée / coupure de courant")
    monkeypatch.setattr(B, "copier", killed)
    with pytest.raises(RuntimeError):
        sv(env, capsys, env.bk)
    c = sqlite3.connect(env.db)                                               # ce qui a été VALIDÉ
    for _sid, r, cible, _ in B.couverture(c, old_sha):
        assert _sha(os.path.join(cible, r)) == old_sha
    for rel, (sha, etat, preuve) in rows(env).items():
        if preuve:
            assert _sha(os.path.join(env.bk, rel)) == sha
    monkeypatch.setattr(B, "copier", real)
    sv(env, capsys, env.bk)                                                    # la reprise remet tout d'aplomb
    reboot(monkeypatch, "6000000")
    assert "PROUVÉE" in sv(env, capsys, "--verifier", env.bk)


def test_R4_dossier_illisible_compte_comme_erreur(env, capsys, monkeypatch):
    real_walk = os.walk

    def walk(top, onerror=None, **kw):
        if onerror and os.path.normcase(top).endswith(os.path.normcase("Phototheque")):
            onerror(PermissionError("refusé"))
        return real_walk(top, onerror=onerror, **kw)
    monkeypatch.setattr(B.os, "walk", walk)
    out = sv(env, capsys, env.bk)
    assert "NON copiés" in out
    assert sqlite3.connect(env.db).execute("SELECT copie_complete FROM sauvegardes").fetchone()[0] == 0


def test_R5_pas_d_alerte_confies_si_interrompue(env, capsys, monkeypatch):
    c = I.open_db(env.db, create=False)
    S.confier(c, env.lib, [(_sha(os.path.join(env.lib, _one_photo(env))), 1)], "L1")
    c.commit()
    c.close()
    monkeypatch.setattr(B, "copier", lambda s, d: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(SystemExit):
        sv(env, capsys, env.bk)
    assert "MANQUENT" not in capsys.readouterr().out


def test_R6_complet_relit_meme_si_taille_et_date_identiques(env, capsys):
    sv(env, capsys, env.bk)
    f = os.path.join(env.lib, _one_photo(env))
    st = os.stat(f)
    data = bytearray(open(f, "rb").read())
    data[-3] ^= 0x01                                                           # même taille, même date
    open(f, "wb").write(bytes(data))
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert "anciennes versions" not in sv(env, capsys, env.bk)                 # raccourci taille + date
    assert "anciennes versions gardées    1" in sv(env, capsys, env.bk, "--complet")


def test_R7_boot_illisible_message_debranchement(env, capsys, monkeypatch):
    sv(env, capsys, env.bk)
    monkeypatch.delenv("TRIPHOTOS_BOOT")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    out = sv(env, capsys, "--verifier", env.bk)
    assert "pas lisible" in out and "PROUVÉE" not in out


def test_R8_ancienne_version_orpheline_reprise_sans_preuve(env, capsys, monkeypatch):
    _prove(env, capsys, monkeypatch)
    orphan = os.path.join(env.bk, B.VERSIONS, "2026-01-01_000000", "x.jpg")
    os.makedirs(os.path.dirname(orphan))
    open(orphan, "wb").write(b"ancienne")
    reboot(monkeypatch, "5000000")
    out = sv(env, capsys, "--verifier", env.bk)
    assert "anciennes versions reprises           1" in out
    rel = os.path.relpath(orphan, env.bk)
    assert rows(env)[rel][1:] == ("ancienne", None)                            # pas de preuve d'office
    reboot(monkeypatch, "6000000")
    sv(env, capsys, "--verifier", env.bk)
    assert rows(env)[rel][1:] == ("ancienne", "redemarrage")


def test_R9_copie_illisible_mise_de_cote_puis_recopiee(env, capsys, monkeypatch):
    sv(env, capsys, env.bk)
    f = _one_photo(env)
    rel = os.path.join(B.MIROIR, f)
    os.utime(os.path.join(env.lib, f), (1_650_000_000, 1_650_000_000))         # force l'examen
    real = B.sha_file

    def bad(p):
        if p.endswith(rel) and env.bk in p:
            raise OSError(5, "I/O error")
        return real(p)
    monkeypatch.setattr(B, "sha_file", bad)
    out = sv(env, capsys, env.bk)
    assert "copies abîmées mises de côté  1" in out
    monkeypatch.setattr(B, "sha_file", real)
    assert open(mirror(env, f), "rb").read() == open(os.path.join(env.lib, f), "rb").read()
    assert [k for k, v in rows(env).items() if v[1] == "illisible" and k.startswith(B.VERSIONS)]


def test_R10_demarrage_rapide_ne_prouve_pas(env, capsys, monkeypatch):
    sv(env, capsys, env.bk)
    monkeypatch.setenv("TRIPHOTOS_BOOT", "u:2000")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    out = sv(env, capsys, "--verifier", env.bk)
    assert "démarrage rapide" in out and "PROUVÉE" not in out
    monkeypatch.setenv("TRIPHOTOS_BOOT", "b:2001")
    assert "PROUVÉE" in sv(env, capsys, "--verifier", env.bk)


def test_R11_ctrl_c_pendant_l_attente_du_debranchement_sortie_propre(env, capsys):
    sv(env, capsys, env.bk)
    db = I.open_db(env.db, create=False)
    B.schema(db)
    args = argparse.Namespace(dossier=env.bk, nouveaux=False, debrancher=True, exemples=False)

    def interrupted(cible, out):
        raise KeyboardInterrupt
    with pytest.raises(SystemExit) as ex:
        B.cmd_verifier(args, db, debrancher=interrupted)
    assert "rien n'a été vérifié ni modifié" in str(ex.value)
    assert {v[1] for v in rows(env).values()} == {"copie"}


# ============================================================================= mauvais disque sous la bonne lettre (L)

def _known(env, capsys):
    sv(env, capsys, env.bk)
    return str(env.tmp / "D2" / "Autre")


def test_L1_N_premiere_sauvegarde_sans_question(env, capsys):
    out = sv(env, capsys, env.bk)
    assert "Nouvelle sauvegarde" in out and "n'est PAS une sauvegarde existante" not in out


def test_L2_N_mise_a_jour_sans_question(env, capsys):
    sv(env, capsys, env.bk)
    out = sv(env, capsys, env.bk)
    assert "Mise à jour de la sauvegarde" in out and "NOUVELLE" not in out


def test_L3_E_autre_dossier_sans_confirmation_rien_n_est_cree(env, capsys, monkeypatch):
    autre = _known(env, capsys)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    with pytest.raises(SystemExit) as ex:
        sv(env, capsys, autre)
    assert "non confirmée" in str(ex.value) and not os.path.exists(autre)
    assert len(sqlite3.connect(env.db).execute("SELECT id FROM sauvegardes").fetchall()) == 1


def test_L4_E_mauvaise_reponse_rien_n_est_cree(env, capsys, monkeypatch):
    autre = _known(env, capsys)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *a: "oui")
    with pytest.raises(SystemExit) as ex:
        sv(env, capsys, autre)
    assert "Abandon" in str(ex.value) and not os.path.exists(autre)


def test_L5_A_nouvelle_sauvegarde_voulue_confirmee(env, capsys, monkeypatch):
    autre = _known(env, capsys)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *a: "NOUVELLE")
    out = sv(env, capsys, autre)
    assert "Nouvelle sauvegarde" in out and B.lire_marqueur(autre)
    assert len(sqlite3.connect(env.db).execute("SELECT id FROM sauvegardes").fetchall()) == 2


def test_L6_A_option_nouvelle(env, capsys, monkeypatch):
    autre = _known(env, capsys)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    out = sv(env, capsys, autre, "--nouvelle")
    assert "--nouvelle" in out and B.lire_marqueur(autre)


def test_L7_A_la_sauvegarde_connue_est_montree_a_sa_lettre_actuelle(env, capsys, monkeypatch):
    sv(env, capsys, env.bk)
    # le disque de la sauvegarde revient sous une autre lettre (D2 -> D3) ; un autre disque prend D2
    os.rename(env.tmp / "D2", env.tmp / "D3")
    (env.tmp / "D2").mkdir()
    monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps({str(env.tmp / "D3"): {"serial": "B2", "label": "Sauv"},
                                                        str(env.tmp / "D2"): {"serial": "XX", "label": "Autre"}}))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    with pytest.raises(SystemExit):
        sv(env, capsys, env.bk)                                   # même chemin, MAUVAIS disque
    out = capsys.readouterr().out
    assert "branchée en ce moment : " + str(env.tmp / "D3" / "Sauvegarde") in out
    assert not os.path.exists(env.bk)


def test_L8_A_disque_de_la_sauvegarde_absent(env, capsys, monkeypatch):
    sv(env, capsys, env.bk)
    shutil.move(str(env.tmp / "D2" / "Sauvegarde"), str(env.tmp / "rangee"))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    with pytest.raises(SystemExit):
        sv(env, capsys, env.bk)
    assert "son disque n'est pas branché" in capsys.readouterr().out


def test_L9_A_sauvegarde_en_double_signalee(env, capsys, monkeypatch):
    sv(env, capsys, env.bk)
    (env.tmp / "D3").mkdir()
    shutil.copytree(env.bk, str(env.tmp / "D3" / "Sauvegarde"))        # disque cloné
    monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps({str(env.tmp / "D3"): {"serial": "C3", "label": "Clone"}}))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    with pytest.raises(SystemExit):
        sv(env, capsys, str(env.tmp / "D2" / "Neuve"))
    assert "plusieurs endroits" in capsys.readouterr().out


def test_L10_E_appel_sans_l_option_nouvelle_pas_de_plantage(env, capsys, monkeypatch):
    autre = _known(env, capsys)
    db = I.open_db(env.db, create=False)
    B.schema(db)
    args = argparse.Namespace(dossier=autre, phototheque=None, complet=False, exemples=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    with pytest.raises(SystemExit) as ex:
        B.cmd_copier(args, db)
    assert "non confirmée" in str(ex.value)


def test_L11_A_nouvelle_avec_terminal_sans_question(env, capsys, monkeypatch):
    autre = _known(env, capsys)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *a: (_ for _ in ()).throw(AssertionError("question posée")))
    sv(env, capsys, autre, "--nouvelle")
    assert B.lire_marqueur(autre)


# ============================================================================= V : relecture Claude Code (nov. 2026)

def _lien_dossier(lien, cible):
    if os.name == "nt":                                         # une vraie JONCTION (os.walk la suivrait)
        import subprocess
        subprocess.run(["cmd", "/c", "mklink", "/J", str(lien), str(cible)], check=True, capture_output=True)
    else:
        os.symlink(str(cible), str(lien), target_is_directory=True)


def test_V1_walk_ne_suit_ni_liens_ni_jonctions(tmp_path):
    lib = tmp_path / "Phototheque"
    (lib / "Photos").mkdir(parents=True)
    (lib / "Photos" / "a.jpg").write_bytes(b"a")
    prive = tmp_path / "Documents_prives"
    prive.mkdir()
    (prive / "releve.pdf").write_bytes(b"x")
    _lien_dossier(lib / "Papiers", prive)
    try:
        os.symlink(str(prive / "releve.pdf"), str(lib / "Photos" / "lien.pdf"))
        lien_fichier = True
    except OSError:                                             # Windows sans droits de création de lien
        lien_fichier = False
    errors = []
    rels = [rel for rel, _ in B._walk(str(lib), errors)]
    assert rels == [os.path.join("Photos", "a.jpg")]
    assert len([e for e in errors if isinstance(e, B.LienNonSuivi)]) == 1 + lien_fichier


def test_V2_jonction_signalee_et_non_copiee(env, capsys):
    prive = env.tmp / "Documents_prives"
    prive.mkdir()
    (prive / "releve.pdf").write_bytes(b"x")
    _lien_dossier(os.path.join(env.lib, "Papiers"), prive)
    out = sv(env, capsys, env.bk)
    assert "1 lien(s) ou jonction(s) dans la photothèque" in out and "releve" not in out and "Papiers" not in out
    assert not any("releve" in f for f in all_files(env.bk))
    c = sqlite3.connect(env.db)
    assert c.execute("SELECT copie_complete FROM sauvegardes").fetchone()[0] == 0     # jamais « complète »
    c.close()


def test_V3_points_d_analyse_ordinaires_copies(monkeypatch, tmp_path):
    """Un fichier compressé (WOF), dédupliqué ou OneDrive est un point d'analyse mais PAS un lien : copié."""
    import stat
    from types import SimpleNamespace
    (tmp_path / "a.jpg").write_bytes(b"a")
    real = os.lstat

    def lstat(p, *a, **k):
        st = real(p, *a, **k)
        if str(p).endswith("a.jpg"):
            return SimpleNamespace(st_mode=st.st_mode, st_file_attributes=0x400, st_reparse_tag=0x80000017)
        return st
    monkeypatch.setattr(B.os, "lstat", lstat)
    assert B._est_lien(str(tmp_path / "a.jpg")) is False
    assert [r for r, _ in B._walk(str(tmp_path))] == ["a.jpg"]
    monkeypatch.setattr(B.os, "lstat", lambda p, *a, **k: SimpleNamespace(
        st_mode=stat.S_IFDIR, st_file_attributes=0x400, st_reparse_tag=0xA0000003))
    assert B._est_lien(str(tmp_path)) is True                          # jonction


# ----------------------------------------------------------------------------- relecture de décembre 2026

def _premiere_photo(env):
    return next(os.path.join(dp, f) for dp, _, fs in sorted(os.walk(env.lib)) for f in sorted(fs)
                if f.lower().endswith(".jpg"))


def _abimer(p):
    b = bytearray(open(p, "rb").read())
    b[len(b) // 2] ^= 0xFF
    open(p, "wb").write(bytes(b))


def _verdict(out):
    return next(x for x in out.splitlines() if x.startswith("VERDICT"))


def test_R1_copie_interrompue_jamais_prouvee(env, capsys, monkeypatch):
    vrai, n = B.copier, []

    def coupe(src, dst):
        n.append(1)
        if len(n) >= 2:
            raise KeyboardInterrupt
        return vrai(src, dst)
    with monkeypatch.context() as m:
        m.setattr(B, "copier", coupe)
        with pytest.raises(SystemExit):
            B.main([env.bk, "--db", env.db])
    assert "Pour la prouver" not in capsys.readouterr().out
    monkeypatch.setenv("TRIPHOTOS_BOOT", "2001")
    assert "INCOMPLÈTE" in _verdict(sv(env, capsys, "--verifier", env.bk))
    sv(env, capsys, env.bk)
    monkeypatch.setenv("TRIPHOTOS_BOOT", "2002")
    assert "PROUVÉE" in _verdict(sv(env, capsys, "--verifier", env.bk))


def test_R2_phototheque_qui_a_grandi_depuis(env, capsys, monkeypatch):
    sv(env, capsys, env.bk)
    p = _premiere_photo(env)
    with open(os.path.join(os.path.dirname(p), "neuve.jpg"), "wb") as f:
        f.write(open(p, "rb").read() + b"x")
    monkeypatch.setenv("TRIPHOTOS_BOOT", "2001")
    assert "INCOMPLÈTE" in _verdict(sv(env, capsys, "--verifier", env.bk))


def test_R3_ancienne_version_abimee_signalee_a_chaque_fois(env, capsys, monkeypatch):
    sv(env, capsys, env.bk)
    p = _premiere_photo(env)
    bon = open(p, "rb").read()
    open(p, "wb").write(bon[: len(bon) // 2])
    assert "peut-être ABÎMÉES" in sv(env, capsys, env.bk)
    v = next(os.path.join(dp, f) for dp, _, fs in os.walk(os.path.join(env.bk, "_versions")) for f in fs)
    assert open(v, "rb").read() == bon
    _abimer(v)
    for boot in ("2001", "2002", "2003"):
        monkeypatch.setenv("TRIPHOTOS_BOOT", boot)
        out = sv(env, capsys, "--verifier", env.bk)
        assert "anciens fichiers ABÎMÉS" in out and "AVEC RÉSERVE" in _verdict(out)
        sv(env, capsys, env.bk)


def test_R4_reste_abime_hors_phototheque_a_une_issue(env, capsys, monkeypatch):
    sv(env, capsys, env.bk)
    p = _premiere_photo(env)
    os.remove(p)
    _abimer(os.path.join(env.bk, "Phototheque", os.path.relpath(p, env.lib)))
    monkeypatch.setenv("TRIPHOTOS_BOOT", "2001")
    out = sv(env, capsys, "--verifier", env.bk)
    assert "anciens fichiers ABÎMÉS" in out and "AVEC RÉSERVE" in _verdict(out)
    autre = os.path.join(env.bk, "Phototheque", os.path.relpath(_premiere_photo(env), env.lib))
    _abimer(autre)                                                # encore dans la photothèque : vraie alerte
    assert "ABÎMÉE." in _verdict(sv(env, capsys, "--verifier", env.bk))


def test_R5_verifier_une_copie_du_dossier_de_sauvegarde(env, capsys, monkeypatch):
    import shutil
    sv(env, capsys, env.bk)
    double = os.path.join(os.path.dirname(env.bk), "Double")
    shutil.copytree(env.bk, double)
    monkeypatch.setenv("TRIPHOTOS_BOOT", "2001")
    with pytest.raises(SystemExit) as e:
        B.main(["--verifier", double, "--db", env.db])
    assert "COPIE de la sauvegarde" in str(e.value)


def _renommer(a, b):
    """os.rename, en laissant quelques secondes à l'antivirus qui tient encore un fichier tout juste copié."""
    for i in range(20):
        try:
            return os.rename(a, b)
        except PermissionError:
            if i == 19:
                raise
            time.sleep(0.25)


def _disques(env, monkeypatch, **autres):
    """D2 = disque S2 (la sauvegarde) ; autres : nom de dossier -> numéro de série."""
    vols = {str(env.tmp / "D2"): {"serial": "S2", "label": "sauv"}}
    phys = {str(env.tmp): "d1", str(env.tmp / "D2"): "d2"}
    for nom, serie in autres.items():
        (env.tmp / nom).mkdir(exist_ok=True)
        vols[str(env.tmp / nom)] = {"serial": serie, "label": nom}
        phys[str(env.tmp / nom)] = nom
    monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps(vols))
    monkeypatch.setenv("TRIPHOTOS_DISQUES", json.dumps(phys))


def _verif_complete(env):
    c = sqlite3.connect(env.db)
    r = c.execute("SELECT verif_complete FROM sauvegardes").fetchone()[0]
    c.close()
    return r


def test_R6_photo_disparue_des_deux_cotes(env, capsys, monkeypatch):
    sv(env, capsys, env.bk)
    p = _premiere_photo(env)
    os.remove(p)
    os.remove(os.path.join(env.bk, "Phototheque", os.path.relpath(p, env.lib)))
    reboot(monkeypatch, "2001")
    out = sv(env, capsys, "--verifier", env.bk)
    assert "MANQUANTS DES DEUX CÔTÉS" in out and "AVEC RÉSERVE" in _verdict(out) and "PROUVÉE" not in out
    assert not _verif_complete(env)


def test_R7_phototheque_videe_et_recreee(env, capsys, monkeypatch):
    sv(env, capsys, env.bk)
    p = _premiere_photo(env)
    _abimer(os.path.join(env.bk, "Phototheque", os.path.relpath(p, env.lib)))
    shutil.rmtree(env.lib)
    os.makedirs(env.lib)
    reboot(monkeypatch, "2001")
    assert "ABÎMÉE" in _verdict(sv(env, capsys, "--verifier", env.bk))
    assert not _verif_complete(env)


def test_R8_photo_sortie_de_la_phototheque_annoncee(env, capsys, monkeypatch):
    sv(env, capsys, env.bk)
    os.remove(_premiere_photo(env))
    reboot(monkeypatch, "2001")
    out = sv(env, capsys, "--verifier", env.bk)
    assert "plus dans la photothèque             1" in out and "PROUVÉE" in _verdict(out) and _verif_complete(env)


@pytest.mark.parametrize("vraie_branchee", [True, False])
def test_R9_clone_au_meme_chemin_sur_un_autre_disque(env, capsys, monkeypatch, vraie_branchee):
    _disques(env, monkeypatch, D3="S3")
    sv(env, capsys, env.bk)
    clone = str(env.tmp / "D3" / "Sauvegarde")
    shutil.copytree(env.bk, clone)
    reboot(monkeypatch, "2001")
    if not vraie_branchee:
        _renommer(env.tmp / "D2", env.tmp / "D2_debranche")
        monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps({str(env.tmp / "D3"): {"serial": "S3", "label": "x"}}))
    with pytest.raises(SystemExit) as e:
        B.main(["--verifier", clone, "--db", env.db])
    assert ("COPIE de la sauvegarde" if vraie_branchee else "n'est pas là où") in str(e.value)
    assert not any(r[2] for r in rows(env).values())             # aucune preuve donnée à la vraie
    if vraie_branchee:
        with pytest.raises(SystemExit) as e:
            B.main([clone, "--db", env.db])
        assert "COPIE de la sauvegarde" in str(e.value)
        assert "PROUVÉE" in _verdict(sv(env, capsys, "--verifier", env.bk))   # la vraie, clone branché


def test_R10_sauvegarde_deplacee_perd_ses_preuves(env, capsys, monkeypatch):
    _disques(env, monkeypatch, D3="S3")
    sv(env, capsys, env.bk)
    reboot(monkeypatch, "2001")
    assert "PROUVÉE" in _verdict(sv(env, capsys, "--verifier", env.bk))
    neuf = str(env.tmp / "D3" / "Ailleurs")
    shutil.move(env.bk, neuf)
    assert "à prouver de nouveau" in sv(env, capsys, neuf)
    assert not any(r[2] for r in rows(env).values()) and not _verif_complete(env)
    reboot(monkeypatch, "2002")
    assert "PROUVÉE" in _verdict(sv(env, capsys, "--verifier", neuf)) and _verif_complete(env)


def test_R11_lettre_qui_change_reste_la_meme_sauvegarde(env, capsys, monkeypatch):
    _disques(env, monkeypatch)
    sv(env, capsys, env.bk)
    _renommer(env.tmp / "D2", env.tmp / "D7")
    monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps({str(env.tmp / "D7"): {"serial": "S2", "label": "sauv"}}))
    monkeypatch.setenv("TRIPHOTOS_DISQUES", json.dumps({str(env.tmp): "d1", str(env.tmp / "D7"): "d2"}))
    reboot(monkeypatch, "2001")
    bk = str(env.tmp / "D7" / "Sauvegarde")
    assert "PROUVÉE" in _verdict(sv(env, capsys, "--verifier", bk))
    assert "à prouver de nouveau" not in sv(env, capsys, bk)


def _autre_disque_meme_lettre(env, monkeypatch, serie):
    """D2 débranché ; un disque portant une copie du dossier prend sa lettre."""
    shutil.copytree(env.bk, str(env.tmp / "clone"))
    _renommer(env.tmp / "D2", env.tmp / "D2_debranche")
    (env.tmp / "D2").mkdir()
    shutil.move(str(env.tmp / "clone"), env.bk)
    monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps({str(env.tmp / "D2"): {"serial": serie, "label": "x"} if serie else {}}))


@pytest.mark.parametrize("base_ancienne", [False, True])
@pytest.mark.parametrize("serie", ["S3", None])
def test_R12_autre_disque_a_la_meme_lettre(env, capsys, monkeypatch, serie, base_ancienne):
    _disques(env, monkeypatch)
    sv(env, capsys, env.bk)
    reboot(monkeypatch, "2001")
    assert "PROUVÉE" in _verdict(sv(env, capsys, "--verifier", env.bk))
    if base_ancienne:
        c = sqlite3.connect(env.db)
        c.execute("UPDATE sauvegardes SET serie=NULL, chemin_disque=NULL")
        c.commit()
        c.close()
        if serie is None:
            pytest.skip("aucun numéro de série nulle part : le chemin fait foi")
    _autre_disque_meme_lettre(env, monkeypatch, serie)
    with pytest.raises(SystemExit) as e:
        B.main(["--verifier", env.bk, "--db", env.db])
    assert "n'est pas là où" in str(e.value)
    assert "à prouver de nouveau" in sv(env, capsys, env.bk)
    assert not any(r[2] for r in rows(env).values()) and not _verif_complete(env)
    reboot(monkeypatch, "2002")
    assert "PROUVÉE" in _verdict(sv(env, capsys, "--verifier", env.bk))          # il y a une issue


def test_R13_la_vraie_revient_apres_un_clone(env, capsys, monkeypatch):
    _disques(env, monkeypatch)
    sv(env, capsys, env.bk)
    _autre_disque_meme_lettre(env, monkeypatch, "S3")
    sv(env, capsys, env.bk)
    reboot(monkeypatch, "2001")
    assert "PROUVÉE" in _verdict(sv(env, capsys, "--verifier", env.bk))
    _renommer(env.tmp / "D2", env.tmp / "D3_debranche")
    _renommer(env.tmp / "D2_debranche", env.tmp / "D2")
    _disques(env, monkeypatch)
    assert "à prouver de nouveau" in sv(env, capsys, env.bk)
    assert not any(r[2] for r in rows(env).values()) and not _verif_complete(env)


@pytest.mark.parametrize("cas", ["manquant", "illisible"])
def test_R14_ancienne_version_illisible(env, capsys, monkeypatch, cas):
    sv(env, capsys, env.bk)
    p = _premiere_photo(env)
    with open(p, "ab") as f:
        f.write(b"x" * 10)
    sv(env, capsys, env.bk)
    v = next(os.path.join(dp, f) for dp, _, fs in os.walk(os.path.join(env.bk, B.VERSIONS)) for f in fs)
    if cas == "manquant":
        os.remove(v)
    else:
        vrai = B.sha_file

        def faux(q, *a, **k):
            if os.path.normcase(q) == os.path.normcase(v):
                raise PermissionError(13, "erreur de lecture")
            return vrai(q, *a, **k)
        monkeypatch.setattr(B, "sha_file", faux)
    reboot(monkeypatch, "2001")
    out = _verdict(sv(env, capsys, "--verifier", env.bk))
    assert ("PROUVÉE" if cas == "manquant" else "AVEC RÉSERVE") in out
    assert bool(_verif_complete(env)) == (cas == "manquant")
