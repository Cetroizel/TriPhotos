"""Suivi des disques par numéro de série (disque qui change de lettre, débranché, échangé…).
Des dossiers jouent le rôle de disques ; TRIPHOTOS_VOLUMES dit lesquels sont « branchés » et leur numéro.
    TZ=Europe/Paris python -m pytest -q tests/test_volumes.py"""
import os
import sys
import json
import sqlite3
import subprocess

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
TRIER = os.path.join(BASE, "trier.py")
sys.path.insert(0, BASE)
sys.path.insert(0, HERE)
from tri_photos import volumes as V          # noqa: E402
from tri_photos import inventaire as I       # noqa: E402
from tri_photos import classer as C          # noqa: E402
from test_classer import jpeg, rules, annuler_reel          # noqa: E402


@pytest.fixture
def disques(tmp_path, monkeypatch):
    """branche({"E": "AAAA", ...}) : ces dossiers de tmp_path sont des disques de ces numéros."""
    def branche(m):
        monkeypatch.setenv(V.FAKE_ENV, json.dumps(
            {str(tmp_path / d): {"serial": s, "label": f"Disque {s}"} for d, s in m.items()}))
    return branche


def trier(*args):
    r = subprocess.run([sys.executable, TRIER, *map(str, args)], capture_output=True, encoding="utf-8", errors="replace", timeout=300)
    return r


def paths(db):
    return sorted(r[0] for r in sqlite3.connect(db).execute("SELECT path FROM files"))


def where(db, name):
    return sqlite3.connect(db).execute("SELECT path FROM files WHERE name=?", (name,)).fetchone()[0]


def ouvre(db):
    """Ouvre la base comme le fait chaque commande (déclenche le suivi)."""
    return I.open_db(db, create=False)


# ============================================================================= nominal

def test_N1_disque_change_de_lettre_rescan_incremental(tmp_path, disques):
    jpeg(tmp_path / "E/Photos/a.jpg")
    disques({"E": "AAAA"})
    db = tmp_path / "i.db"
    assert trier("scan", tmp_path / "E", "--db", db).returncode == 0
    os.rename(tmp_path / "E", tmp_path / "F")                  # rebranché : il devient F:
    disques({"F": "AAAA"})
    r = trier("rapport", "--db", db)
    assert "retrouvé sous" in r.stdout and r.returncode == 0
    assert where(db, "a.jpg") == str(tmp_path / "F/Photos/a.jpg")
    r = trier("scan", tmp_path / "F", "--db", db)
    assert "0 nouveaux/modifiés, 1 inchangés" in r.stdout      # pas d'inventaire en double
    assert len(paths(db)) == 1


def test_N2_deux_disques_echangent_leurs_lettres(tmp_path, disques):
    jpeg(tmp_path / "E/a.jpg", color=(1, 1, 1))
    jpeg(tmp_path / "F/b.jpg", color=(2, 2, 2))
    disques({"E": "AAAA", "F": "BBBB"})
    db = tmp_path / "i.db"
    assert trier("scan", tmp_path / "E", tmp_path / "F", "--db", db).returncode == 0
    os.rename(tmp_path / "E", tmp_path / "tmp")
    os.rename(tmp_path / "F", tmp_path / "E")
    os.rename(tmp_path / "tmp", tmp_path / "F")
    disques({"E": "BBBB", "F": "AAAA"})
    ouvre(db)
    assert where(db, "a.jpg") == str(tmp_path / "F/a.jpg")
    assert where(db, "b.jpg") == str(tmp_path / "E/b.jpg")
    roots = json.loads(sqlite3.connect(db).execute("SELECT roots FROM runs").fetchone()[0])
    assert sorted(roots) == sorted([str(tmp_path / "E"), str(tmp_path / "F")])


def test_N3_rien_ne_bouge_rien_ne_change(tmp_path, disques, capsys):
    jpeg(tmp_path / "E/a.jpg")
    disques({"E": "AAAA"})
    db = tmp_path / "i.db"
    trier("scan", tmp_path / "E", "--db", db)
    before = paths(db)
    capsys.readouterr()
    ouvre(db)
    assert paths(db) == before and capsys.readouterr().out == ""


# ============================================================================= alternatifs

def test_A1_debranche_lettre_reprise_par_un_autre_disque_puis_rebranche(tmp_path, disques):
    jpeg(tmp_path / "E/a.jpg", color=(1, 1, 1))
    disques({"E": "AAAA"})
    db = tmp_path / "i.db"
    trier("scan", tmp_path / "E", "--db", db)
    os.rename(tmp_path / "E", tmp_path / "rangé")              # disque A débranché…
    jpeg(tmp_path / "E/b.jpg", color=(2, 2, 2))                 # …un autre disque prend la lettre E:
    disques({"E": "BBBB"})
    r = trier("scan", tmp_path / "E", "--db", db)
    assert "mis de côté" in r.stdout
    assert where(db, "a.jpg").startswith("[disque débranché AAAA]")    # jamais confondu avec B
    assert where(db, "b.jpg") == str(tmp_path / "E/b.jpg")
    os.rename(tmp_path / "rangé", tmp_path / "G")             # A rebranché en G:
    disques({"E": "BBBB", "G": "AAAA"})
    ouvre(db)
    assert where(db, "a.jpg") == str(tmp_path / "G/a.jpg")
    assert where(db, "b.jpg") == str(tmp_path / "E/b.jpg")


def test_A2_disque_debranche_lettre_libre_rien_ne_bouge(tmp_path, disques):
    jpeg(tmp_path / "E/a.jpg")
    disques({"E": "AAAA"})
    db = tmp_path / "i.db"
    trier("scan", tmp_path / "E", "--db", db)
    os.rename(tmp_path / "E", tmp_path / "rangé")
    disques({"E": "AAAA"})                                     # E absent : simplement débranché
    ouvre(db)
    assert where(db, "a.jpg") == str(tmp_path / "E/a.jpg")


def test_A3_copies_du_telephone_sur_un_disque_qui_change_de_lettre(tmp_path, disques):
    from tri_photos import telephone as A
    jpeg(tmp_path / "E/copies/P_X/sdcard/DCIM/a.jpg")
    disques({"E": "AAAA"})
    db = tmp_path / "i.db"
    trier("scan", tmp_path / "E/copies", "--db", db)
    c = sqlite3.connect(db)
    c.executescript(A.COPY_SCHEMA)
    c.execute("INSERT INTO android_copies2 VALUES ('android://X/sdcard/DCIM/a.jpg','v',?,'ok',NULL,NULL)",
              (str(tmp_path / "E/copies/P_X/sdcard/DCIM/a.jpg"),))
    c.commit()
    os.rename(tmp_path / "E", tmp_path / "F")
    disques({"F": "AAAA"})
    ouvre(db)
    assert sqlite3.connect(db).execute("SELECT dest FROM android_copies2").fetchone()[0] == \
        str(tmp_path / "F/copies/P_X/sdcard/DCIM/a.jpg")


def _bibliotheque(tmp_path, disques):
    """Sources sur le disque S, photothèque sur le disque L (E:), une application faite."""
    jpeg(tmp_path / "S/src/DCIM/IMG_A.jpg", DateTimeOriginal="2019:06:15 14:00:00")
    disques({"S": "5555", "E": "LLLL"})
    (tmp_path / "E").mkdir()
    db = str(tmp_path / "i.db")
    assert trier("scan", tmp_path / "S/src", "--db", db).returncode == 0
    reg = rules(tmp_path, racine=str(tmp_path / "E" / "Phototheque"))
    C.main_args(["plan", "--db", db, "--regles", reg, "--csv", str(tmp_path / "plan.csv")])
    C.main_args(["appliquer", "--db", db])
    return db, reg


def test_A4_phototheque_sur_un_disque_qui_change_de_lettre(tmp_path, disques, capsys):
    db, reg = _bibliotheque(tmp_path, disques)
    os.rename(tmp_path / "E", tmp_path / "F")
    disques({"S": "5555", "F": "LLLL", "E": "ZZZZ"})                # E: connu de Windows, mais vide
    capsys.readouterr()
    C.main_args(["plan", "--db", db, "--regles", reg, "--csv", str(tmp_path / "plan.csv")])
    out = capsys.readouterr().out
    assert "maintenant sous" in out and "regles.toml" in out          # avertit dès le plan
    with pytest.raises(SystemExit) as e:
        C.main_args(["appliquer", "--db", db])                       # et refuse d'écrire sur E:
    assert "maintenant sous" in str(e.value)
    assert not (tmp_path / "E").exists()
    r = sqlite3.connect(db).execute("SELECT racine FROM sessions").fetchone()[0]
    assert r == str(tmp_path / "F" / "Phototheque")
    annuler_reel(["annuler", "--db", db, "--session", "1", "--oui"])                    # annuler retrouve la photothèque
    left = [f for dp, _, fs in os.walk(tmp_path / "F") for f in fs if "_TriPhotos" not in dp]
    assert left == []


def test_A5_phototheque_corrigee_dans_les_regles_tout_repart(tmp_path, disques, capsys):
    db, reg = _bibliotheque(tmp_path, disques)
    os.rename(tmp_path / "E", tmp_path / "F")
    disques({"S": "5555", "F": "LLLL", "E": "ZZZZ"})
    reg = rules(tmp_path, racine=str(tmp_path / "F" / "Phototheque"))
    capsys.readouterr()
    C.main_args(["plan", "--db", db, "--regles", reg, "--csv", str(tmp_path / "plan.csv")])
    assert "maintenant sous" not in capsys.readouterr().out
    C.main_args(["appliquer", "--db", db])                           # rien à recopier : déjà en place
    out = capsys.readouterr().out
    assert "0 Mo à copier" in out or "dont 0" in out, out
    assert len([f for dp, _, fs in os.walk(tmp_path / "F") for f in fs if "_TriPhotos" not in dp]) == 1     # pas de doublon


def test_A6_deplacer_a_la_main_suit_aussi_la_phototheque(tmp_path, disques):
    """deplacer met aussi à jour les sessions : annuler retrouve une photothèque déplacée."""
    db, reg = _bibliotheque(tmp_path, disques)
    os.rename(tmp_path / "E" / "Phototheque", tmp_path / "E" / "Photos_rangees")
    I.main_args(["deplacer", "--ancien", str(tmp_path / "E" / "Phototheque"),
                 "--nouveau", str(tmp_path / "E" / "Photos_rangees"), "--db", db])
    assert sqlite3.connect(db).execute("SELECT racine FROM sessions").fetchone()[0] == \
        str(tmp_path / "E" / "Photos_rangees")
    annuler_reel(["annuler", "--db", db, "--session", "1", "--oui"])
    assert [f for dp, _, fs in os.walk(tmp_path / "E") for f in fs if "_TriPhotos" not in dp] == []


# ============================================================================= erreurs

def test_E1_meme_numero_sur_deux_lettres_rien_n_est_touche(tmp_path, disques, capsys):
    jpeg(tmp_path / "E/a.jpg")
    disques({"E": "AAAA"})
    db = tmp_path / "i.db"
    trier("scan", tmp_path / "E", "--db", db)
    before = paths(db)
    (tmp_path / "F").mkdir()
    (tmp_path / "G").mkdir()
    os.rename(tmp_path / "E", tmp_path / "rangé")
    disques({"F": "AAAA", "G": "AAAA"})                          # deux clones branchés
    capsys.readouterr()
    ouvre(db)
    assert "plusieurs lettres" in capsys.readouterr().out
    assert paths(db) == before


def test_E2_source_sur_disque_debranche_application_refusee(tmp_path, disques):
    jpeg(tmp_path / "E/DCIM/IMG_A.jpg", DateTimeOriginal="2019:06:15 14:00:00")
    disques({"E": "AAAA", "L": "LLLL"})
    (tmp_path / "L").mkdir()
    db = str(tmp_path / "i.db")
    trier("scan", tmp_path / "E", "--db", db)
    reg = rules(tmp_path, racine=str(tmp_path / "L" / "Phototheque"))
    C.main_args(["plan", "--db", db, "--regles", reg, "--csv", str(tmp_path / "plan.csv")])
    os.rename(tmp_path / "E", tmp_path / "rangé")
    (tmp_path / "E").mkdir()                                      # un autre disque prend E:
    disques({"E": "BBBB", "L": "LLLL"})
    C.main_args(["plan", "--db", db, "--regles", reg, "--csv", str(tmp_path / "plan.csv")])
    with pytest.raises(SystemExit) as e:
        C.main_args(["appliquer", "--db", db])
    assert "disque débranché" in str(e.value)
    assert not (tmp_path / "L" / "Phototheque").exists() or \
        not any(fs for dp, _, fs in os.walk(tmp_path / "L" / "Phototheque") if "_TriPhotos" not in dp)


def test_E3_sans_information_de_disque_aucun_effet(tmp_path, monkeypatch):
    monkeypatch.delenv(V.FAKE_ENV, raising=False)
    jpeg(tmp_path / "E/a.jpg")
    db = tmp_path / "i.db"
    trier("scan", tmp_path / "E", "--db", db)
    os.rename(tmp_path / "E", tmp_path / "F")
    ouvre(db)
    assert where(db, "a.jpg") == str(tmp_path / "E/a.jpg")        # inchangé, comme avant ce suivi



def test_E4_base_d_avant_le_suivi_rattrapee(tmp_path, disques):
    """Base créée sans suivi : au premier passage, les disques présents sont notés ; un changement
    de lettre ULTÉRIEUR est alors suivi."""
    jpeg(tmp_path / "E/a.jpg")
    db = tmp_path / "i.db"
    os.environ.pop(V.FAKE_ENV, None)
    trier("scan", tmp_path / "E", "--db", db)                    # sans suivi
    disques({"E": "AAAA"})
    ouvre(db)                                                     # rattrapage : E = AAAA
    os.rename(tmp_path / "E", tmp_path / "F")
    disques({"F": "AAAA"})
    ouvre(db)
    assert where(db, "a.jpg") == str(tmp_path / "F/a.jpg")


def test_E5_volume_of_prefixe_exact():
    x = os.path.abspath(os.sep + "x")                               # Windows : « C:\\x », ailleurs « /x »
    ms = {os.path.join(x, "E") + os.sep: {"serial": "A"}, os.path.join(x, "EE") + os.sep: {"serial": "B"}}
    assert V.volume_of(os.path.join(x, "EE", "a.jpg"), ms)[1]["serial"] == "B"
    assert V.volume_of(os.path.join(x, "E", "a.jpg"), ms)[1]["serial"] == "A"
    assert V.volume_of("android://X/sdcard/a.jpg", ms) == (None, None)
    assert V.volume_of("[disque débranché A]" + os.sep + "a.jpg", ms) == (None, None)


# ============================================================================= revue hostile n° 3

def _dump(db):
    c = sqlite3.connect(db)
    return sorted((r[0], r[1]) for r in c.execute("SELECT path, sha256 FROM files"))


def test_H1_rattrapage_jamais_sur_le_mauvais_disque(tmp_path, disques, monkeypatch):
    """Base d'avant le suivi : A en E:, B en F:. Sur l'autre PC, A seul, en F: -> ne doit PAS être pris pour B."""
    jpeg(tmp_path / "E/DCIM/IMG_0001.jpg", color=(200, 0, 0))
    jpeg(tmp_path / "F/DCIM/IMG_0001.jpg", color=(0, 200, 0))
    jpeg(tmp_path / "F/DCIM/IMG_0002.jpg", color=(0, 0, 200))
    db = tmp_path / "i.db"
    monkeypatch.delenv(V.FAKE_ENV, raising=False)
    assert trier("scan", tmp_path / "E", tmp_path / "F", "--db", db).returncode == 0
    before = _dump(db)
    os.rename(tmp_path / "F", tmp_path / "B_range")
    os.rename(tmp_path / "E", tmp_path / "F")
    disques({"F": "AAAA"})
    ouvre(db)
    os.rename(tmp_path / "F", tmp_path / "E")
    os.rename(tmp_path / "B_range", tmp_path / "F")
    disques({"E": "AAAA", "F": "BBBB"})
    ouvre(db)
    assert _dump(db) == before                                  # aucune ligne perdue ni mélangée


def test_H2_lettre_reprise_par_un_volume_non_identifiable(tmp_path, disques):
    """E: devient un lecteur réseau / disque verrouillé : A est mis de côté, jamais mélangé."""
    import hashlib
    jpeg(tmp_path / "E/a.jpg", color=(1, 1, 1))
    disques({"E": "AAAA"})
    db = tmp_path / "i.db"
    trier("scan", tmp_path / "E", "--db", db)
    os.rename(tmp_path / "E", tmp_path / "A_range")
    jpeg(tmp_path / "E/a.jpg", color=(5, 5, 5))
    disques({"E": None})                                       # lettre occupée, numéro inconnu
    trier("scan", tmp_path / "E", "--db", db)
    os.rename(tmp_path / "E", tmp_path / "net")
    os.rename(tmp_path / "A_range", tmp_path / "G")
    disques({"G": "AAAA"})
    ouvre(db)
    real = hashlib.sha256(open(tmp_path / "G/a.jpg", "rb").read()).hexdigest()
    assert sqlite3.connect(db).execute("SELECT sha256 FROM files WHERE path=?",
                                       (str(tmp_path / "G/a.jpg"),)).fetchone()[0] == real


def test_H3_lecteur_virtuel_meme_numero_jamais_suivi(tmp_path):
    (tmp_path / "C/Users/Pics").mkdir(parents=True)
    db = tmp_path / "i.db"
    c = I.open_db(str(db))
    C.journal_schema(c)
    S = str(tmp_path / "S")
    c.execute("INSERT INTO sessions (started, racine, filtre) VALUES ('x', ?, '{}')", (S + os.sep + "Phototheque",))
    c.execute("INSERT INTO journal VALUES (1, 'src', ?, 'h', 1, 1, 'copie', NULL, 'x')",
              (S + os.sep + "Phototheque" + os.sep + "a.jpg",))
    c.commit()
    os.makedirs(S)
    ls = {str(tmp_path / "C") + os.sep: {"serial": "CCCC"}, S + os.sep: {"serial": "CCCC"}}   # subst S: = C:\…
    V.record(c, [S + os.sep + "Phototheque"], ls)
    out = []
    V.suivre(c, I._swap, ls, out.append)
    V.suivre(c, I._swap, {str(tmp_path / "C") + os.sep: {"serial": "CCCC"}}, out.append)   # subst disparu
    assert c.execute("SELECT racine FROM sessions").fetchone()[0].startswith(S)


def test_H4_nouvelle_phototheque_pas_un_faux_deplacement(tmp_path, disques):
    (tmp_path / "E/Phototheque").mkdir(parents=True)
    (tmp_path / "F/Phototheque").mkdir(parents=True)
    db = tmp_path / "i.db"
    disques({"E": "AAAA", "F": "BBBB"})
    c = I.open_db(str(db))
    C.journal_schema(c)
    F = str(tmp_path / "F/Phototheque")
    c.execute("INSERT INTO sessions (started, racine, filtre, racine_origine) VALUES ('x', ?, '{}', ?)", (F, F))
    c.commit()
    assert C.moved_racine_message(c, str(tmp_path / "E/Phototheque")) is None


def test_H5_disque_a_la_bonne_lettre_mais_fichiers_absents_rien_ne_bouge(tmp_path, disques, capsys):
    """Numéro retrouvé ailleurs mais les fichiers connus n'y sont pas (clone vidé, autre contenu) : pas de déplacement."""
    jpeg(tmp_path / "E/a.jpg")
    disques({"E": "AAAA"})
    db = tmp_path / "i.db"
    trier("scan", tmp_path / "E", "--db", db)
    os.rename(tmp_path / "E", tmp_path / "rangé")
    (tmp_path / "F").mkdir()
    disques({"F": "AAAA"})
    capsys.readouterr()
    ouvre(db)
    assert "NON modifiés" in capsys.readouterr().out
    assert where(db, "a.jpg") == str(tmp_path / "E/a.jpg")


def test_H6_conflit_de_chemin_tout_est_annule(tmp_path, disques, capsys):
    """Le chemin d'arrivée existe déjà dans la base : rien n'est écrasé, tout est annulé."""
    jpeg(tmp_path / "E/a.jpg", color=(1, 1, 1))
    jpeg(tmp_path / "F/a.jpg", color=(1, 1, 1))
    disques({"E": "AAAA"})
    db = tmp_path / "i.db"
    os.environ.pop(V.FAKE_ENV)
    trier("scan", tmp_path / "F", "--db", db)                   # F scanné sans suivi
    disques({"E": "AAAA"})
    trier("scan", tmp_path / "E", "--db", db)
    before = _dump(db)
    os.rename(tmp_path / "E", tmp_path / "rangé")
    disques({"F": "AAAA"})                                       # A « arrive » en F où une ligne existe déjà
    capsys.readouterr()
    ouvre(db)
    assert "ANNULÉE" in capsys.readouterr().out and _dump(db) == before


def test_D1_commande_disques(tmp_path, disques):
    jpeg(tmp_path / "E/a.jpg")
    (tmp_path / "N").mkdir()
    disques({"E": "AAAA", "N": None})
    db = tmp_path / "i.db"
    trier("scan", tmp_path / "E", "--db", db)
    r = trier("disques", "--db", db)
    assert r.returncode == 0
    assert "n° AAAA" in r.stdout and "non suivi" in r.stdout and "branché en" in r.stdout
    assert "a.jpg" not in r.stdout                                 # aucun nom de fichier
