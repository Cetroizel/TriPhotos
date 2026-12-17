"""Socle du ménage (phase 1) : époques, verrou d'écriture, identité du PC, marqueurs sur disque,
registre des contenus confiés et protections d'annuler / contrôle.  N / A / E.
    TZ=Europe/Paris python -m pytest -q tests/test_socle.py"""
import os
import sys
import json
import sqlite3
import subprocess

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
sys.path.insert(0, BASE)
sys.path.insert(0, HERE)
from tri_photos import socle as S             # noqa: E402
from tri_photos import inventaire as I        # noqa: E402
from tri_photos import classer as C           # noqa: E402
from tri_photos import controle as K          # noqa: E402
from test_classer import _setup_lib, app, files_in, plan, rules, jpeg, scan, annuler_reel    # noqa: E402


def meta(db, cle):
    r = sqlite3.connect(db).execute("SELECT valeur FROM meta WHERE cle=?", (cle,)).fetchone()
    return r[0] if r else None


def confier(db, lib, *paths):
    """Simule un écartement : les contenus de ces fichiers de la photothèque deviennent « confiés »."""
    c = I.open_db(db, create=False)
    S.confier(c, str(lib), [(C.sha_file(p), os.path.getsize(p)) for p in paths], "L-test")
    c.commit()
    c.close()


# ============================================================================= époques

def test_E1_scan_incremente_l_epoque_inventaire(tmp_path):
    jpeg(tmp_path / "src/a.jpg")
    db = scan(tmp_path, tmp_path / "src")
    e1 = int(meta(db, "inventaire"))
    scan(tmp_path, tmp_path / "src")
    assert int(meta(db, "inventaire")) == e1 + 1


def test_E2_plan_perime_meme_dans_la_meme_seconde(tmp_path):
    """Horloge : deux événements dans la même seconde passaient inaperçus. Le compteur, non."""
    db, lib = _setup_lib(tmp_path)
    c = I.open_db(db, create=False)
    info = dict(c.execute("SELECT cle, valeur FROM plan_info").fetchall())
    assert not C.plan_perime(c, info)
    S.bump(c, "inventaire")
    c.commit()
    assert C.plan_perime(c, info)
    with pytest.raises(SystemExit) as e:
        app(db)
    assert "APRÈS le plan" in str(e.value)


def test_E3_plan_d_une_ancienne_version_considere_perime(tmp_path):
    db, lib = _setup_lib(tmp_path)
    c = sqlite3.connect(db)
    c.execute("DELETE FROM plan_info WHERE cle='epoque_inventaire'")
    c.commit()
    c.row_factory = sqlite3.Row
    assert C.plan_perime(c, dict(c.execute("SELECT cle, valeur FROM plan_info").fetchall()))


# ============================================================================= verrou d'écriture

LOCKER = """
import sys, time
sys.path.insert(0, sys.argv[1])
from tri_photos import socle as S
with S.Verrou(sys.argv[2]):
    print("pris", flush=True)
    time.sleep(30)
"""


def test_V1_deux_commandes_en_parallele_la_seconde_refuse(tmp_path):
    jpeg(tmp_path / "src/a.jpg")
    db = scan(tmp_path, tmp_path / "src")
    p = subprocess.Popen([sys.executable, "-c", LOCKER, BASE, db], stdout=subprocess.PIPE, encoding="utf-8", errors="replace")
    try:
        assert p.stdout.readline().strip() == "pris"
        r = subprocess.run([sys.executable, os.path.join(BASE, "trier.py"), "scan", str(tmp_path / "src"),
                            "--db", db], capture_output=True, encoding="utf-8", errors="replace", timeout=60)
        assert r.returncode != 0 and "Une autre commande TriPhotos" in r.stderr
    finally:
        p.kill()
        p.wait()
    r = subprocess.run([sys.executable, os.path.join(BASE, "trier.py"), "scan", str(tmp_path / "src"), "--db", db],
                       capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    assert r.returncode == 0, r.stderr                              # processus tué : verrou libéré


def test_V2_reentrant_dans_un_meme_processus(tmp_path):
    db = str(tmp_path / "i.db")
    open(db, "w").close()
    with S.Verrou(db):
        with S.Verrou(db):
            pass
        assert S._held                                              # toujours tenu par l'extérieur
    assert not S._held


def test_V3_pas_de_base_rien_n_est_cree(tmp_path):
    with S.Verrou(str(tmp_path / "rien" / "i.db")):
        pass
    assert not (tmp_path / "rien").exists()


# ============================================================================= identité de l'ordinateur

def test_M1_pc_renomme_meme_identifiant_accepte(tmp_path, monkeypatch):
    monkeypatch.setenv("TRIPHOTOS_MACHINE_ID", "guid-1")
    monkeypatch.setenv("COMPUTERNAME", "PC-A")
    db = str(tmp_path / "i.db")
    I.open_db(db).close()
    monkeypatch.setenv("COMPUTERNAME", "PC-A-RENOMME")
    I.open_db(db, create=False).close()                            # même installation de Windows : OK


def test_M2_autre_identifiant_refuse_meme_nom(tmp_path, monkeypatch):
    monkeypatch.setenv("TRIPHOTOS_MACHINE_ID", "guid-1")
    monkeypatch.setenv("COMPUTERNAME", "PC")
    db = str(tmp_path / "i.db")
    I.open_db(db).close()
    monkeypatch.setenv("TRIPHOTOS_MACHINE_ID", "guid-2")            # autre PC qui porte le même nom
    with pytest.raises(SystemExit) as e:
        I.open_db(db, create=False)
    assert "base neuve" in str(e.value) and "rattacher" in str(e.value)


def test_M3_base_ancienne_sans_identifiant_puis_complete(tmp_path, monkeypatch):
    monkeypatch.delenv("TRIPHOTOS_MACHINE_ID", raising=False)
    monkeypatch.setenv("COMPUTERNAME", "PC")
    db = str(tmp_path / "i.db")
    I.open_db(db).close()
    assert meta(db, "ordinateur_id") is None
    monkeypatch.setenv("TRIPHOTOS_MACHINE_ID", "guid-1")
    I.open_db(db, create=False).close()                            # nom identique : accepté, identifiant noté
    assert meta(db, "ordinateur_id") == "guid-1" and meta(db, "base_id")


# ============================================================================= marqueurs sur disque

def test_K1_marqueur_pose_par_la_copie_reelle_pas_par_l_essai(tmp_path):
    db, lib = _setup_lib(tmp_path)
    app(db, "--echantillon", "1", "--racine", str(tmp_path / "essai"))
    assert not S.is_marked_P(str(tmp_path / "essai"))
    app(db)
    assert S.is_marked_P(str(lib)) and S.base_id_of_P(str(lib)) == meta(db, "base_id")


def test_K2_scan_ignore_quarantaine_et_sauvegarde(tmp_path):
    jpeg(tmp_path / "disque/Photos/a.jpg", color=(1, 1, 1))
    jpeg(tmp_path / "disque" / S.QUARANTAINE / "L1/b.jpg", color=(2, 2, 2))
    jpeg(tmp_path / "disque/Sauv/c.jpg", color=(3, 3, 3))
    (tmp_path / "disque/Sauv" / S.MARQUEUR_SAUVEGARDE).write_text("x")
    db = scan(tmp_path, tmp_path / "disque")
    names = {r[0] for r in sqlite3.connect(db).execute("SELECT name FROM files")}
    assert names == {"a.jpg"}


@pytest.mark.parametrize("where", ["quarantaine", "sauvegarde"])
def test_K3_scan_dans_une_quarantaine_ou_sauvegarde_refuse(tmp_path, where):
    d = tmp_path / (S.QUARANTAINE if where == "quarantaine" else "Sauv") / "x"
    jpeg(d / "a.jpg")
    if where == "sauvegarde":
        (tmp_path / "Sauv" / S.MARQUEUR_SAUVEGARDE).write_text("x")
    r = subprocess.run([sys.executable, os.path.join(BASE, "trier.py"), "scan", str(d), "--db",
                        str(tmp_path / "i.db")], capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    assert r.returncode != 0 and where in r.stderr and not (tmp_path / "i.db").exists()


# ============================================================================= contenus confiés

def test_C1_annuler_ne_supprime_jamais_un_contenu_confie(tmp_path, capsys):
    db, lib = _setup_lib(tmp_path)
    app(db)
    victim = os.path.join(lib, [f for f in files_in(lib) if f.endswith("IMG_A.jpg")][0])
    confier(db, lib, victim)
    capsys.readouterr()
    annuler_reel(["annuler", "--db", db, "--session", "1", "--oui"])        # même avec --oui
    out = capsys.readouterr().out
    assert os.path.isfile(victim) and "CONFIÉ" in out
    assert files_in(lib) == [os.path.relpath(victim, lib)]                  # les autres sont partis
    sess = sqlite3.connect(db).execute("SELECT annulee FROM sessions WHERE id=1").fetchone()[0]
    assert sess is None                                                     # la session reste active


def test_C2_base_restauree_le_registre_sur_le_disque_protege(tmp_path):
    """La base ne connaît pas le contenu confié (restaurée d'avant), mais le fichier dans P, si."""
    db, lib = _setup_lib(tmp_path)
    app(db)
    victim = os.path.join(lib, [f for f in files_in(lib) if f.endswith("IMG_A.jpg")][0])
    confier(db, lib, victim)
    c = sqlite3.connect(db)
    c.execute("DELETE FROM contenus_confies")                               # « base restaurée »
    c.commit()
    annuler_reel(["annuler", "--db", db, "--session", "1", "--oui"])
    assert os.path.isfile(victim)


def test_C3_essai_contenant_un_contenu_confie_garde(tmp_path):
    db, lib = _setup_lib(tmp_path)
    essai = tmp_path / "essai"
    app(db, "--echantillon", "5", "--racine", str(essai))
    victim = os.path.join(essai, files_in(essai)[0])
    c = I.open_db(db, create=False)
    S.confier(c, str(lib), [(C.sha_file(victim), 1)], "L")                  # registre de la vraie P
    c.commit()
    C.main_args(["annuler", "--db", db, "--toutes", "--oui"])
    assert os.path.isfile(victim)                                           # la base le connaît : gardé


def test_C4_registre_ecrit_sur_disque_avant_la_base(tmp_path):
    db, lib = _setup_lib(tmp_path)
    app(db)
    f = os.path.join(lib, files_in(lib)[0])
    confier(db, lib, f)
    lines = open(S.registre_path(str(lib)), encoding="utf-8").read().splitlines()
    assert lines and lines[0].split("\t")[0] == C.sha_file(f)


def test_C5_controle_attend_les_contenus_confies_a_vie(tmp_path, capsys):
    db, lib = _setup_lib(tmp_path)
    app(db)
    victim = os.path.join(lib, [f for f in files_in(lib) if f.endswith("IMG_A.jpg")][0])
    confier(db, lib, victim)
    os.remove(tmp_path / "src/DCIM/IMG_A.jpg")                              # source « purgée »
    scan(tmp_path, tmp_path / "src")
    plan(tmp_path, db, rules(tmp_path, racine=str(lib)))                    # le plan ne l'attend plus
    os.remove(victim)                                                       # et la photothèque la perd
    capsys.readouterr()
    with pytest.raises(SystemExit):
        K.main_args(["--db", db, "--complet"])
    out = capsys.readouterr().out
    assert "contenus confiés" in out and "INCOMPLET" in out


def test_C6_contenu_confie_range_ailleurs_dans_P_retrouve(tmp_path, capsys):
    db, lib = _setup_lib(tmp_path)
    app(db)
    victim = os.path.join(lib, [f for f in files_in(lib) if f.endswith("IMG_A.jpg")][0])
    confier(db, lib, victim)
    os.remove(tmp_path / "src/DCIM/IMG_A.jpg")
    os.makedirs(lib / "Rangé")
    os.rename(victim, lib / "Rangé" / "a.jpg")                              # rangé à la main dans P
    scan(tmp_path, tmp_path / "src", lib)                                   # P scannée : il y est vu
    plan(tmp_path, db, rules(tmp_path, racine=str(lib)))
    capsys.readouterr()
    K.main_args(["--db", db, "--complet"])
    assert "VERDICT : COMPLET" in capsys.readouterr().out


def test_C7_renonce_n_est_plus_attendu(tmp_path):
    db, lib = _setup_lib(tmp_path)
    app(db)
    f = os.path.join(lib, files_in(lib)[0])
    confier(db, lib, f)
    c = sqlite3.connect(db)
    sha = C.sha_file(f)
    assert sha in S.confies(c, str(lib))
    S.renoncer(c, str(lib), [sha])
    c.commit()
    assert sha not in S.confies(c, str(lib))



# ============================================================================= revue hostile phase 1

def _reg(lib):
    return S.registre_path(str(lib))


def test_R1_ligne_coupee_puis_nouvelle_entree_toujours_lue(tmp_path):
    lib = tmp_path / "P"
    os.makedirs(lib / S.DOSSIER_OUTIL)
    open(_reg(lib), "w").write("deadbeef")                          # écriture coupée (pas de \n)
    c = sqlite3.connect(tmp_path / "i.db")
    S.schema(c)
    S.confier(c, str(lib), [("a" * 64, 1)], "L")
    c.execute("DELETE FROM contenus_confies")                        # seule la trace sur disque compte
    assert S.confies(c, str(lib)) == {"a" * 64}


@pytest.mark.parametrize("enc", ["utf-8-sig", "utf-8"])
def test_R2_bom_et_casse(tmp_path, enc):
    lib = tmp_path / "P"
    os.makedirs(lib / S.DOSSIER_OUTIL)
    open(_reg(lib), "w", encoding=enc).write(("B" * 64) + "\t1\tL\tdate\n")
    c = sqlite3.connect(tmp_path / "i.db")
    assert S.confies(c, str(lib)) == {"b" * 64}


def test_R3_registre_illisible_annuler_refuse_rien_supprime(tmp_path, monkeypatch):
    db, lib = _setup_lib(tmp_path)
    app(db)
    before = files_in(lib)
    real = S._read_registre
    monkeypatch.setattr(S, "_read_registre", lambda p: (_ for _ in ()).throw(S.RegistreIllisible("droits")))
    with pytest.raises(SystemExit) as e:
        annuler_reel(["annuler", "--db", db, "--session", "1", "--oui"])
    assert "REFUSÉE" in str(e.value) and files_in(lib) == before
    monkeypatch.setattr(S, "_read_registre", real)


def test_R3b_registre_utf16_ou_octets_invalides_pas_de_plantage(tmp_path):
    lib = tmp_path / "P"
    os.makedirs(lib / S.DOSSIER_OUTIL)
    open(_reg(lib), "wb").write(("c" * 64 + "\t1\n").encode("utf-16"))
    c = sqlite3.connect(tmp_path / "i.db")
    S.confies(c, str(lib))                                           # ne plante pas (contenu illisible ignoré)
    open(_reg(lib), "ab").write(b"\xff\xfe" + ("d" * 64).encode() + b"\n")
    assert "d" * 64 in S.confies(c, str(lib))


def test_R4_renonce_puis_confie_de_nouveau_protege(tmp_path):
    lib = tmp_path / "P"
    c = sqlite3.connect(tmp_path / "i.db")
    S.schema(c)
    S.confier(c, str(lib), [("e" * 64, 1)], "L1")
    S.renoncer(c, str(lib), ["e" * 64])
    assert "e" * 64 not in S.confies(c, str(lib))
    S.confier(c, str(lib), [("e" * 64, 1)], "L2")
    assert "e" * 64 in S.confies(c, str(lib))


def test_R5_confier_ne_valide_pas_la_transaction_de_l_appelant(tmp_path):
    lib = tmp_path / "P"
    c = sqlite3.connect(tmp_path / "i.db")
    S.schema(c)
    c.execute("CREATE TABLE t (x)")
    c.commit()
    c.execute("INSERT INTO t VALUES (1)")
    S.confier(c, str(lib), [("f" * 64, 1)], "L")
    c.rollback()
    assert c.execute("SELECT COUNT(*) FROM t").fetchone()[0] == 0


@pytest.mark.parametrize("where", ["quarantaine", "sauvegarde"])
def test_R6_deplacer_vers_quarantaine_ou_sauvegarde_refuse(tmp_path, where):
    jpeg(tmp_path / "src/a.jpg")
    db = scan(tmp_path, tmp_path / "src")
    dst = tmp_path / (S.QUARANTAINE if where == "quarantaine" else "Sauv") / "src"
    os.makedirs(dst.parent, exist_ok=True)
    if where == "sauvegarde":
        (dst.parent / S.MARQUEUR_SAUVEGARDE).write_text("x")
    os.rename(tmp_path / "src", dst)
    with pytest.raises(SystemExit) as e:
        I.main_args(["deplacer", "--ancien", str(tmp_path / "src"), "--nouveau", str(dst), "--db", db])
    assert "jamais" in str(e.value)


def test_R7_phototheque_dans_une_sauvegarde_scan_refuse(tmp_path):
    d = tmp_path / "Sauv" / "Phototheque" / "2019"
    jpeg(d / "a.jpg")
    (tmp_path / "Sauv" / S.MARQUEUR_SAUVEGARDE).write_text("x")
    os.makedirs(tmp_path / "Sauv/Phototheque" / S.DOSSIER_OUTIL)
    (tmp_path / "Sauv/Phototheque" / S.DOSSIER_OUTIL / S.MARQUEUR_P).write_text("x")
    assert S.protected_ancestor(str(d / "a.jpg"))[1] == "sauvegarde"


def test_R8_controle_plusieurs_confies_introuvables_bien_comptes(tmp_path, capsys):
    db, lib = _setup_lib(tmp_path)
    app(db)
    c = I.open_db(db, create=False)
    S.confier(c, str(lib), [("1" * 64, 1), ("2" * 64, 1)], "L")
    c.commit()
    c.close()
    capsys.readouterr()
    with pytest.raises(SystemExit):
        K.main_args(["--db", db, "--complet"])
    out = capsys.readouterr().out
    assert "(dont 2 contenus confiés" in out and "Ne supprime rien" in out
    import re
    assert int(re.search(r"reste à copier.*?(\d+)\s*$", out, re.M).group(1)) == 2


def test_R9_meme_nom_nouvel_identifiant_rattacher(tmp_path, monkeypatch):
    import builtins
    monkeypatch.setenv("TRIPHOTOS_MACHINE_ID", "guid-1")
    monkeypatch.setenv("COMPUTERNAME", "PC-TEST")
    db = str(tmp_path / "i.db")
    I.open_db(db).close()
    monkeypatch.setenv("TRIPHOTOS_MACHINE_ID", "guid-2")            # Windows réinstallé
    with pytest.raises(SystemExit) as e:
        I.open_db(db, create=False)
    assert "rattacher" in str(e.value)
    monkeypatch.setattr(builtins, "input", lambda p="": "non")
    with pytest.raises(SystemExit):
        I.main_args(["rattacher", "--db", db])
    monkeypatch.setattr(builtins, "input", lambda p="": "RATTACHER")
    I.main_args(["rattacher", "--db", db])
    I.open_db(db, create=False).close()


def test_R10_phototheque_existante_marquee_au_plan(tmp_path):
    db, lib = _setup_lib(tmp_path)
    app(db)
    os.remove(os.path.join(lib, S.DOSSIER_OUTIL, S.MARQUEUR_P))     # « créée avant les marqueurs »
    plan(tmp_path, db, rules(tmp_path, racine=str(lib)))
    assert S.is_marked_P(str(lib))


def test_R11_controle_enregistre_l_epoque(tmp_path):
    db, lib = _setup_lib(tmp_path)
    app(db)
    K.main_args(["--db", db, "--complet"])
    c = sqlite3.connect(db)
    assert c.execute("SELECT epoque FROM controles").fetchone()[0] == int(meta(db, "epoque"))


# ============================================================================= V : relecture Claude Code (nov. 2026)

def test_V1_simulations_ignorees_hors_mode_test(monkeypatch, capsys):
    """Constat 4 : une variable de test oubliée ne peut ni prouver une sauvegarde ni fausser un disque."""
    monkeypatch.delenv("TRIPHOTOS_MODE_TEST")
    monkeypatch.setattr(S, "_SIGNALEES", set())
    monkeypatch.setenv("TRIPHOTOS_BOOT", "999999")
    monkeypatch.setenv("TRIPHOTOS_DISQUES", json.dumps({os.path.abspath(os.sep): "d1"}))
    monkeypatch.setenv("TRIPHOTOS_MACHINE_ID", "FAUX")
    assert S.boot_id() != "b:999999"
    assert S.disque_physique(os.path.abspath(os.sep)) != "d1"
    assert S.machine_guid() != "FAUX"
    err = capsys.readouterr().err
    assert err.count("IGNORÉE") == 3


def test_V2_simulations_annoncees_en_mode_test(monkeypatch, capsys):
    monkeypatch.setattr(S, "_SIGNALEES", set())
    monkeypatch.setenv("TRIPHOTOS_BOOT", "42")
    assert S.boot_id() == "b:42" and S.boot_id() == "b:42"
    assert capsys.readouterr().err.count("MODE TEST") == 1          # annoncée une fois


def test_V3_volumes_simules_ignores_hors_mode_test(monkeypatch, tmp_path):
    from tri_photos import volumes as V
    monkeypatch.delenv("TRIPHOTOS_MODE_TEST")
    monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps({str(tmp_path): {"serial": "AAAA", "label": "X"}}))
    assert V.volume_of(str(tmp_path / "x"), V.mounts())[1] != {"serial": "AAAA", "label": "X"}


def test_V4_mode_test_oublie_annonce(monkeypatch, capsys):
    """MODE_TEST=1 oublié dans une vraie fenêtre Windows (hors pytest) : annoncé, pas silencieux."""
    monkeypatch.setattr(S, "_SIGNALEES", set())
    monkeypatch.setattr(S.os, "name", "nt")
    monkeypatch.delitem(sys.modules, "pytest")
    assert S.windows_reel() is False
    monkeypatch.undo()
    assert "MODE TEST, tes vrais disques" in capsys.readouterr().err


@pytest.mark.skipif(os.name == "nt", reason="chemin POSIX")
def test_V5_sans_liens_durs_jamais_d_ecrasement(monkeypatch, tmp_path):
    """FAT/exFAT (pas de liens durs) : placement par réservation exclusive, toujours sans écrasement."""
    import errno

    def pas_de_lien(*a):
        raise OSError(errno.EPERM, "pas de liens durs")
    monkeypatch.setattr(S.os, "link", pas_de_lien)
    (tmp_path / "a").write_bytes(b"A")
    S.deplacer_sans_ecraser(str(tmp_path / "a"), str(tmp_path / "b"))
    assert (tmp_path / "b").read_bytes() == b"A" and not (tmp_path / "a").exists()
    (tmp_path / "c").write_bytes(b"C")
    with pytest.raises(FileExistsError):
        S.deplacer_sans_ecraser(str(tmp_path / "c"), str(tmp_path / "b"))
    assert (tmp_path / "b").read_bytes() == b"A" and (tmp_path / "c").read_bytes() == b"C"


# ============================================================================= relecture (Mistral, 26/11)

@pytest.mark.parametrize("saisi, attendu", [
    ("D:", "D:\\"), ("d:", "d:\\"), (" E: ", "E:\\"), ("D:\\", "D:\\"),
    ("D:\\Photos", "D:\\Photos"), ("D:\\Photos\\", "D:\\Photos"),
])
def test_chemin_saisi_lettre_seule_vaut_la_racine(saisi, attendu):
    """« D: » seul est le dossier COURANT de D: pour Windows : l'outil le lit comme la racine « D:\\ »."""
    assert S.chemin_saisi(saisi, nt=True) == attendu


def test_chemin_saisi_hors_windows_inchange(tmp_path):
    assert S.chemin_saisi(str(tmp_path), nt=False) == os.path.abspath(str(tmp_path))
    assert S.chemin_saisi("D:", nt=False) == os.path.abspath("D:")       # un nom de dossier comme un autre


def test_dossiers_saisis_passent_tous_par_chemin_saisi():
    """Garde-fou : aucune commande ne rend absolu un dossier tapé sans passer par chemin_saisi."""
    import re
    motif = re.compile(r"abspath\(args\.(racine|dossier|source|phototheque|sortie|etat|ancien)\b"
                       r"|abspath\(s\) for s in args\.source")
    fautifs = []
    for nom in sorted(os.listdir(os.path.join(BASE, "tri_photos"))):
        if nom.endswith(".py"):
            with open(os.path.join(BASE, "tri_photos", nom), encoding="utf-8") as f:
                fautifs += [f"{nom}:{i}" for i, l in enumerate(f, 1) if motif.search(l)]
    assert fautifs == []


def test_raison_nuage_ignore_le_vrai_onedrive_en_mode_test(tmp_path, monkeypatch):
    """En mode test, les variables OneDrive du PC qui lance les tests ne comptent pas."""
    d = tmp_path / "Perso"
    d.mkdir()
    for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        monkeypatch.setenv(var, str(d))
    assert not S.windows_reel()
    assert S.raison_nuage(str(d / "Sauvegarde")) is None
    assert S.raison_nuage(str(tmp_path / "OneDrive" / "x")) is not None      # le nom, lui, compte toujours
