"""Tests du point d'entrée trier.py et des emplacements par défaut — N / A / E.
    python -m pytest -q tests/test_trier.py"""
import os
import sys
import shutil
import subprocess

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
sys.path.insert(0, BASE)
from tri_photos import chemins as P  # noqa: E402


def trier(*args, cwd=None, base=BASE):
    return subprocess.run([sys.executable, os.path.join(base, "trier.py"), *map(str, args)],
                          capture_output=True, encoding="utf-8", errors="replace", cwd=cwd, timeout=120)


@pytest.fixture
def outil(tmp_path):
    """Copie de l'outil dans un dossier temporaire : les défauts (travail\\…) y sont créés."""
    dst = tmp_path / "TriPhotos"
    dst.mkdir()
    # uniquement l'outil : jamais les données (travail, copies des téléphones : des centaines de Go)
    shutil.copytree(os.path.join(BASE, "tri_photos"), dst / "tri_photos",
                    ignore=shutil.ignore_patterns("__pycache__"))
    for f in ("trier.py", "regles.exemple.toml"):
        shutil.copy(os.path.join(BASE, f), dst / f)
    # jamais TES règles (absentes d'un clone, et propres à ton PC) : l'exemple livré avec l'outil
    shutil.copy(os.path.join(BASE, "regles.exemple.toml"), dst / "regles.toml")
    return dst


# ----------------------------------------------------------------------------- nominal

def test_N1_aide_liste_toutes_les_commandes():
    out = trier("-h").stdout
    for c in ("scan", "rapport", "deplacer", "telephone", "plan", "appliquer", "annuler", "souvenirs", "disques"):
        assert f"trier.py {c}" in out


def test_N2_chaque_commande_a_son_aide():
    for c in (["scan"], ["rapport"], ["deplacer"], ["plan"], ["appliquer"], ["annuler"],
              ["telephone"], ["telephone", "copier"], ["souvenirs"]):
        r = trier(*c, "-h")
        assert r.returncode == 0 and "usage: trier.py" in r.stdout, c


def test_N3_base_par_defaut_dans_travail_quel_que_soit_le_dossier_courant(outil, tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.txt").write_text("x")
    ailleurs = tmp_path / "ailleurs"
    ailleurs.mkdir()
    r = trier("scan", tmp_path / "src", "--no-hash", cwd=ailleurs, base=outil)
    assert r.returncode == 0, r.stderr
    assert (outil / "travail" / "inventaire.db").is_file()          # créé, avec son dossier
    assert not (ailleurs / "inventaire.db").exists()                 # plus de base « perdue » dans le dossier courant
    assert f'Suite : python "{outil / "trier.py"}" rapport\n' in r.stdout   # lancé d'ailleurs : chemin complet, sans --db
    assert "Nouvelle base créée" in r.stdout
    r = trier("rapport", cwd=ailleurs, base=outil)
    assert r.returncode == 0 and "=== Inventaire : 1 fichiers" in r.stdout


def test_N4_chemins_par_defaut():
    assert P.DB == os.path.join(BASE, "travail", "inventaire.db")
    assert P.REGLES == os.path.join(BASE, "regles.toml")
    assert P.CSV == os.path.join(BASE, "travail", "plan.csv")
    assert P.COPIES_TEL == os.path.join(BASE, "copies_telephones")


# ----------------------------------------------------------------------------- alternatifs

def test_A1_base_explicite_toujours_possible_et_rappelee_dans_les_conseils(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.txt").write_text("x")
    db = tmp_path / "autre" / "ma base.db"
    r = trier("scan", tmp_path / "src", "--no-hash", "--db", db)
    assert r.returncode == 0, r.stderr
    assert db.is_file()                                             # dossier parent créé
    assert f'rapport --db "{db}"' in r.stdout                        # guillemets : chemin avec espace


def test_A2_opt_db():
    assert P.opt_db(P.DB) == "" and P.opt_db(None) == ""
    assert P.opt_db("x.db") == ' --db "x.db"'


# ----------------------------------------------------------------------------- erreurs

def test_E1_commande_inconnue():
    r = trier("classer")
    assert r.returncode != 0 and "Commande inconnue : classer" in r.stderr and "telephone" in r.stderr


def test_E2_base_absente_message_clair(tmp_path):
    r = trier("rapport", "--db", tmp_path / "nulle_part.db")
    assert r.returncode != 0 and "Base introuvable" in r.stderr
    assert not (tmp_path / "nulle_part.db").exists()                # la lecture ne crée rien


def test_E3_plan_sans_base_ne_cree_rien(outil, tmp_path):
    regles = (outil / "regles.toml").read_text(encoding="utf-8")
    regles = "\n".join(f"racine = '{tmp_path / 'Phototheque'}'" if l.startswith("racine") else l
                       for l in regles.splitlines())
    (outil / "regles.toml").write_text(regles, encoding="utf-8")      # racine valable sur ce système
    r = trier("plan", base=outil)
    assert r.returncode != 0 and "Base introuvable" in r.stderr
    assert not (outil / "travail" / "inventaire.db").exists()


def test_E4_anciens_scripts_absents():
    """Un seul point d'entrée : les anciens scripts ne doivent pas traîner à la racine."""
    for old in ("inventaire.py", "inventaire_android.py", "classer.py", "souvenirs.py"):
        assert not os.path.exists(os.path.join(BASE, old)), old


def test_N5_conseil_court_depuis_le_dossier_de_l_outil(outil, tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.txt").write_text("x")
    r = trier("scan", tmp_path / "src", "--no-hash", cwd=outil, base=outil)
    assert "Suite : python trier.py rapport\n" in r.stdout
    r = trier("scan", tmp_path / "src", "--no-hash", cwd=outil, base=outil)
    assert "Nouvelle base créée" not in r.stdout                    # annoncé une seule fois


# ----------------------------------------------------------------------------- migration (ancienne base à la racine)

@pytest.mark.parametrize("cmd", [["scan", "SRC"], ["rapport"], ["telephone", "bilan"]])
def test_M1_ancienne_base_non_deplacee_refus_sans_rien_creer(outil, tmp_path, cmd):
    (tmp_path / "src").mkdir()
    (outil / "inventaire.db").write_bytes(b"ancienne")
    r = trier(*[str(tmp_path / "src") if c == "SRC" else c for c in cmd], cwd=outil, base=outil)
    assert r.returncode != 0 and "ancien emplacement" in r.stderr, r.stderr
    assert not (outil / "travail").exists()
    assert (outil / "inventaire.db").read_bytes() == b"ancienne"


def test_M2_ancienne_base_ignoree_si_db_explicite(outil, tmp_path):
    (tmp_path / "src").mkdir()
    (outil / "inventaire.db").write_bytes(b"ancienne")
    r = trier("scan", tmp_path / "src", "--no-hash", "--db", tmp_path / "x.db", base=outil)
    assert r.returncode == 0, r.stderr


def test_M3_plan_avec_autre_base_cree_le_dossier_du_csv(outil, tmp_path):
    """E : avant correction, travail\\ absent -> FileNotFoundError sur plan.csv.tmp."""
    regles = (outil / "regles.toml").read_text(encoding="utf-8")
    regles = "\n".join(f"racine = '{tmp_path / 'Phototheque'}'" if l.startswith("racine") else l
                       for l in regles.splitlines())
    (outil / "regles.toml").write_text(regles, encoding="utf-8")
    from PIL import Image
    (tmp_path / "src").mkdir()
    Image.new("RGB", (8, 8), (1, 2, 3)).save(tmp_path / "src" / "a.jpg")
    db = tmp_path / "b2.db"
    assert trier("scan", tmp_path / "src", "--db", db, base=outil).returncode == 0
    r = trier("plan", "--db", db, base=outil)
    assert r.returncode == 0, r.stderr
    assert (outil / "travail" / "plan.csv").is_file()



def test_M11_csv_impossible_a_ecrire_message_propre(outil, tmp_path):
    """E (revue 2) : dossier du CSV non créable -> message clair, pas de trace Python."""
    regles = (outil / "regles.toml").read_text(encoding="utf-8")
    regles = "\n".join(f"racine = '{tmp_path / 'Phototheque'}'" if l.startswith("racine") else l
                       for l in regles.splitlines())
    (outil / "regles.toml").write_text(regles, encoding="utf-8")
    from PIL import Image
    (tmp_path / "src").mkdir()
    Image.new("RGB", (8, 8), (1, 2, 3)).save(tmp_path / "src" / "a.jpg")
    db = tmp_path / "b.db"
    assert trier("scan", tmp_path / "src", "--db", db, base=outil).returncode == 0
    (tmp_path / "fichier").write_text("x")                        # un FICHIER là où il faudrait un dossier
    r = trier("plan", "--db", db, "--csv", tmp_path / "fichier" / "plan.csv", base=outil)
    assert r.returncode != 0 and "Impossible d'écrire" in r.stderr and "Traceback" not in r.stderr


# ----------------------------------------------------------------------------- une base par ordinateur

def _base_sur(tmp_path, monkeypatch, machine):
    from tri_photos import inventaire as I
    monkeypatch.setenv("COMPUTERNAME", machine)
    db = str(tmp_path / "travail" / "inventaire.db")
    I.open_db(db).close()
    return db


def test_O1_base_notee_puis_refusee_sur_un_autre_ordinateur(tmp_path, monkeypatch):
    from tri_photos import inventaire as I
    db = _base_sur(tmp_path, monkeypatch, "PC-BOULOT")
    I.open_db(db, create=False).close()                         # même ordinateur : OK
    monkeypatch.setenv("COMPUTERNAME", "pc-boulot")
    I.open_db(db, create=False).close()                         # casse ignorée
    monkeypatch.setenv("COMPUTERNAME", "PC-PERSO")
    with pytest.raises(SystemExit) as e:
        I.open_db(db, create=False)
    assert "« PC-BOULOT »" in str(e.value) and "base NEUVE" in str(e.value) and "travail_PC-BOULOT" in str(e.value)


def test_O2_assistant_et_controle_refusent_aussi(tmp_path, monkeypatch):
    from tri_photos import assistant as A, controle as K
    db = _base_sur(tmp_path, monkeypatch, "PC-BOULOT")
    monkeypatch.setenv("COMPUTERNAME", "PC-PERSO")
    reg = tmp_path / "r.toml"
    reg.write_text("[destination]\nracine = 'A_DEFINIR'\n", encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        A.main(["--db", db, "--regles", str(reg)])
    assert "PC-BOULOT" in str(e.value)
    with pytest.raises(SystemExit) as e:
        K.main_args(["--db", db])
    assert "PC-BOULOT" in str(e.value)


def test_O3_base_renommee_nouvelle_base_ici(tmp_path, monkeypatch):
    from tri_photos import inventaire as I
    db = _base_sur(tmp_path, monkeypatch, "PC-BOULOT")
    os.rename(tmp_path / "travail", tmp_path / "travail_PC-BOULOT")
    monkeypatch.setenv("COMPUTERNAME", "PC-PERSO")
    I.open_db(db).close()                                        # base neuve, notée PC-PERSO
    assert I.other_machine(db) is None


def test_regles_creees_depuis_l_exemple_a_la_premiere_utilisation(tmp_path, monkeypatch, capsys):
    from tri_photos import chemins as P
    ex = tmp_path / "regles.exemple.toml"
    ex.write_text("[destination]\nracine = 'A_DEFINIR'\n", encoding="utf-8")
    monkeypatch.setattr(P, "REGLES", str(tmp_path / "regles.toml"))
    monkeypatch.setattr(P, "REGLES_EXEMPLE", str(ex))
    P.regles_par_defaut(str(tmp_path / "autre.toml"))                  # pas les règles par défaut : rien
    assert not (tmp_path / "regles.toml").exists()
    P.regles_par_defaut(P.REGLES)
    assert (tmp_path / "regles.toml").read_text(encoding="utf-8") == ex.read_text(encoding="utf-8")
    (tmp_path / "regles.toml").write_text("mes choix", encoding="utf-8")
    P.regles_par_defaut(P.REGLES)                                        # jamais écrasées ensuite
    assert (tmp_path / "regles.toml").read_text(encoding="utf-8") == "mes choix"


def test_exemple_de_regles_neutre_et_valide():
    from tri_photos import classer as C
    p = os.path.join(BASE, "regles.exemple.toml")
    txt = open(p, encoding="utf-8").read()
    assert "\\Users\\" not in txt and "\\\\Users" not in txt
    r = C.Rules(p)
    assert not r.racine_ok                                               # racine à définir
