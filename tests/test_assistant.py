"""Assistant (python trier.py sans argument) — N / A / E, piloté par des réponses simulées.
    TZ=Europe/Paris python -m pytest -q tests/test_assistant.py"""
import os
import sys
import json
import sqlite3
import builtins

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
sys.path.insert(0, BASE)
sys.path.insert(0, HERE)
from tri_photos import assistant as A        # noqa: E402
from tri_photos import volumes as V          # noqa: E402
from test_classer import jpeg, rules, scan   # noqa: E402


@pytest.fixture(autouse=True)
def pas_de_disques(monkeypatch, tmp_path):
    monkeypatch.delenv(V.FAKE_ENV, raising=False)
    from tri_photos import chemins as P
    monkeypatch.setattr(P, "CSV", str(tmp_path / "plan_par_defaut.csv"))   # jamais le vrai travail\plan.csv


def feed(monkeypatch, answers):
    """Réponses tapées au clavier ; ensuite : fin de l'entrée (l'assistant se ferme)."""
    it = iter(answers)
    asked = []

    def fake(prompt=""):
        asked.append(prompt)
        try:
            a = next(it)
        except StopIteration:
            raise EOFError
        if isinstance(a, BaseException):
            raise a
        return a
    monkeypatch.setattr(builtins, "input", fake)
    return asked


def go(tmp_path, monkeypatch, answers, db=None, regles=None):
    db = str(db or tmp_path / "travail" / "i.db")
    regles = regles or rules(tmp_path)
    asked = feed(monkeypatch, answers)
    A.main(["--db", db, "--regles", regles])
    return db, regles, asked


def photos(tmp_path):
    jpeg(tmp_path / "src/DCIM/IMG_A.jpg", DateTimeOriginal="2019:06:15 14:00:00")
    jpeg(tmp_path / "src/DCIM/IMG_B.jpg", color=(1, 1, 1), DateTimeOriginal="2021:03:03 10:00:00")


def count_files(d):
    return sum(len(fs) for dp, _, fs in os.walk(d) if "_TriPhotos" not in dp) if os.path.isdir(d) else 0


# ============================================================================= nominal

def test_N1_base_vide_conseil_inventaire_puis_scan_d_un_dossier(tmp_path, monkeypatch, capsys):
    photos(tmp_path)
    db, _, _ = go(tmp_path, monkeypatch, ["", "4", str(tmp_path / "src"), "", ""])
    out = capsys.readouterr().out
    assert "aucune base" in out and "Conseil : commence par inventorier" in out
    assert sqlite3.connect(db).execute("SELECT COUNT(*) FROM files").fetchone()[0] == 2
    assert "À bientôt" in out


def test_N2_destination_choisie_et_ecrite_dans_les_regles_puis_plan(tmp_path, monkeypatch, capsys):
    photos(tmp_path)
    db = scan(tmp_path, tmp_path / "src")
    (tmp_path / "disque").mkdir()
    db, reg, _ = go(tmp_path, monkeypatch, ["", "1", str(tmp_path / "disque"), "", ""], db=db)
    out = capsys.readouterr().out
    assert "Conseil : le plan est à faire" in out
    assert f"racine = '{tmp_path / 'disque' / 'Phototheque'}'" in open(reg, encoding="utf-8").read()
    assert any(f.startswith("regles.toml.") and f.endswith(".bak") for f in os.listdir(tmp_path))
    assert sqlite3.connect(db).execute("SELECT COUNT(*) FROM plan").fetchone()[0] == 2


def test_N3_essai_puis_annulation_puis_copie_reelle_puis_controle(tmp_path, monkeypatch, capsys):
    photos(tmp_path)
    db = scan(tmp_path, tmp_path / "src")
    lib = tmp_path / "Ph"
    reg = rules(tmp_path, racine=str(lib))
    go(tmp_path, monkeypatch, [
        "",                      # conseil : plan
        "",                      # destination OK
        "",                      # pause
        "",                      # conseil : appliquer
        "1", "",                 # essai, lancer
        "",                      # pause
    ], db=db, regles=reg)
    assert count_files(str(lib) + "_essai") == 2
    capsys.readouterr()
    go(tmp_path, monkeypatch, [
        "4", "3",                # appliquer > annuler les essais
        "o",                     # classer demande confirmation (o/N)
        "",                      # pause
        "4", "2",                # appliquer > copie réelle
        "1",                     # tout
        "COPIER",
        "",                      # pause
    ], db=db, regles=reg)
    assert count_files(lib) == 2 and count_files(str(lib) + "_essai") == 0
    out = capsys.readouterr().out
    go(tmp_path, monkeypatch, ["", "2", ""], db=db, regles=reg)        # conseil : contrôle -> complet
    out = capsys.readouterr().out
    assert "VERDICT : COMPLET" in out
    _, _, asked = go(tmp_path, monkeypatch, [], db=db, regles=reg)
    assert "Conseil : tout est classé et vérifié" in capsys.readouterr().out


# ============================================================================= alternatifs

def test_A1_copie_reelle_sans_COPIER_rien_n_est_copie(tmp_path, monkeypatch, capsys):
    photos(tmp_path)
    db = scan(tmp_path, tmp_path / "src")
    lib = tmp_path / "Ph"
    reg = rules(tmp_path, racine=str(lib))
    go(tmp_path, monkeypatch, ["3", "", ""], db=db, regles=reg)                      # plan
    go(tmp_path, monkeypatch, ["4", "2", "1", "copier", ""], db=db, regles=reg)    # minuscule : refusé
    assert count_files(lib) == 0 and "rien n'a été copié" in capsys.readouterr().out


def test_A2_chemin_colle_avec_guillemets_et_barre_finale(tmp_path):
    p = str(tmp_path / "src")
    assert A.clean_path(f'  "{p}{os.sep}"  ') == p
    assert A.clean_path("'~'") == os.path.expanduser("~")
    assert A.clean_path("E:") == "E:\\"


def test_A3_scan_interrompu_reprise_proposee(tmp_path, monkeypatch, capsys):
    photos(tmp_path)
    db = scan(tmp_path, tmp_path / "src")
    c = sqlite3.connect(db)
    c.execute("INSERT INTO runs (started, roots) VALUES ('2999-01-01', ?)", (json.dumps([str(tmp_path / "src")]),))
    c.commit()
    go(tmp_path, monkeypatch, ["", "", ""], db=db)
    out = capsys.readouterr().out
    assert "dernier scan interrompu" in out and "Conseil : le dernier scan a été interrompu" in out
    assert "inchangés" in out                                       # relancé : rien n'est relu


def test_A4_plan_perime_conseil_plan_et_application_refusee(tmp_path, monkeypatch, capsys):
    photos(tmp_path)
    db = scan(tmp_path, tmp_path / "src")
    reg = rules(tmp_path, racine=str(tmp_path / "Ph"))
    go(tmp_path, monkeypatch, ["3", "", ""], db=db, regles=reg)
    import time
    time.sleep(1.1)                                                # horodatage à la seconde
    scan(tmp_path, tmp_path / "src")
    capsys.readouterr()
    go(tmp_path, monkeypatch, ["4", ""], db=db, regles=reg)
    out = capsys.readouterr().out
    assert "plan PÉRIMÉ" in out and "Conseil : le plan est à faire" in out and "refais-le d'abord" in out


def test_A5_disques_externes_proposes(tmp_path, monkeypatch, capsys):
    photos(tmp_path)
    (tmp_path / "E").mkdir()
    jpeg(tmp_path / "E/x.jpg", color=(9, 9, 9))
    monkeypatch.setenv(V.FAKE_ENV, json.dumps({str(tmp_path / "E"): {"serial": "AAAA", "label": "Sauvegarde"}}))
    db, _, _ = go(tmp_path, monkeypatch, ["1", "2", "1", "", ""])
    out = capsys.readouterr().out
    assert "« Sauvegarde »" in out
    assert sqlite3.connect(db).execute("SELECT COUNT(*) FROM files").fetchone()[0] == 1


# ============================================================================= erreurs

def test_E1_ctrl_c_dans_un_menu_retour_sans_trace(tmp_path, monkeypatch, capsys):
    go(tmp_path, monkeypatch, ["1", KeyboardInterrupt()])
    out = capsys.readouterr().out
    assert "retour au menu" in out and "Traceback" not in out and "À bientôt" in out


def test_E2_fin_de_l_entree_sortie_propre(tmp_path, monkeypatch, capsys):
    go(tmp_path, monkeypatch, [])
    assert "À bientôt" in capsys.readouterr().out


def test_E3_deux_assistants_refuse(tmp_path, monkeypatch):
    db = tmp_path / "travail" / "i.db"
    lk = A.lock(str(db) + ".assistant.lock")
    assert lk is not None
    with pytest.raises(SystemExit) as e:
        go(tmp_path, monkeypatch, [], db=db)
    assert "déjà ouvert" in str(e.value)
    lk.close()
    go(tmp_path, monkeypatch, [], db=db)                            # libéré : ça repart


def test_E4_erreur_d_une_commande_retour_au_menu(tmp_path, monkeypatch, capsys):
    """Plan sans aucune base : message, pas de sortie de l'assistant."""
    _, _, asked = go(tmp_path, monkeypatch, ["3", "", "0"])
    out = capsys.readouterr().out
    assert "commence par « Inventorier »" in out and sum(a.startswith("Ton choix [") for a in asked) == 2


def test_E5_exiftool_absent_inventaire_refuse(tmp_path, monkeypatch, capsys):
    import shutil
    real = shutil.which
    monkeypatch.setattr(A.shutil, "which", lambda n: None if n == "exiftool" else real(n))
    go(tmp_path, monkeypatch, ["1", "4"])
    out = capsys.readouterr().out
    assert "exiftool ABSENT" in out and "Installer les outils manquants" in out


def test_E6_choix_invalides(tmp_path, monkeypatch, capsys):
    go(tmp_path, monkeypatch, ["10", "abc", "1", "7", "x", "0"])
    out = capsys.readouterr().out
    assert out.count("Choix inconnu") == 2 and "Tape un nombre entre 0 et 4" in out


def test_E7_regles_en_erreur(tmp_path, monkeypatch, capsys):
    reg = tmp_path / "r.toml"
    reg.write_text("[destination\nracine = 'x'", encoding="utf-8")
    go(tmp_path, monkeypatch, ["", ""], regles=str(reg))
    out = capsys.readouterr().out
    assert "⚠ regles.toml" in out and "Corrige-la" in out


def test_E8_dossier_inexistant_redemande(tmp_path, monkeypatch, capsys):
    go(tmp_path, monkeypatch, ["1", "4", str(tmp_path / "nulle_part"), ""])
    out = capsys.readouterr().out
    assert "Dossier introuvable" in out and not os.path.exists(tmp_path / "travail" / "i.db")


def test_E9_trier_sans_argument_lance_l_assistant(tmp_path):
    import subprocess
    r = subprocess.run([sys.executable, os.path.join(BASE, "trier.py"), "assistant", "--db",
                        str(tmp_path / "t" / "i.db"), "--regles", rules(tmp_path)],
                       input="0\n", capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    assert r.returncode == 0 and "TriPhotos —" in r.stdout and "À bientôt" in r.stdout


# ============================================================================= revue hostile n° 5

def _sessions(db):
    return sqlite3.connect(db).execute("SELECT id, racine, filtre, annulee FROM sessions ORDER BY id").fetchall()


def test_H1_vraie_phototheque_jamais_prise_pour_un_essai(tmp_path, monkeypatch, capsys):
    """Racine du plan changée (ou disque changé de lettre) : la vraie copie reste « réelle », jamais proposée
    à l'annulation comme un essai, et rien n'est supprimé avant COPIER."""
    photos(tmp_path)
    db = scan(tmp_path, tmp_path / "src")
    lib = tmp_path / "Ph"
    reg = rules(tmp_path, racine=str(lib))
    go(tmp_path, monkeypatch, ["3", "", "", "4", "2", "1", "COPIER", ""], db=db, regles=reg)
    assert count_files(lib) == 2
    reg2 = rules(tmp_path, racine=str(tmp_path / "Autre"))         # nouvelle destination
    capsys.readouterr()
    go(tmp_path, monkeypatch, ["3", "", "", "4"], db=db, regles=reg2)
    out = capsys.readouterr().out
    assert "essai(s)" not in out and "Annuler les essais" not in out
    go(tmp_path, monkeypatch, ["4", "2", "1", "non", ""], db=db, regles=reg2)
    assert count_files(lib) == 2                                    # rien supprimé


def test_H2_reprise_d_une_copie_par_annee_garde_l_annee(tmp_path, monkeypatch, capsys):
    photos(tmp_path)
    db = scan(tmp_path, tmp_path / "src")
    lib = tmp_path / "Ph"
    reg = rules(tmp_path, racine=str(lib))
    go(tmp_path, monkeypatch, ["3", "", ""], db=db, regles=reg)
    c = sqlite3.connect(db)                                          # session 2021 interrompue
    c.execute("""CREATE TABLE IF NOT EXISTS sessions (id INTEGER PRIMARY KEY, started TEXT, finished TEXT, racine TEXT,
                 filtre TEXT, annulee TEXT, racine_origine TEXT)""")
    c.execute("INSERT INTO sessions (started, racine, filtre) VALUES ('x', ?, ?)",
              (str(lib), json.dumps({"echantillon": None, "annee": 2021})))
    c.commit()
    capsys.readouterr()
    go(tmp_path, monkeypatch, ["", "2", "COPIER", ""], db=db, regles=reg)
    out = capsys.readouterr().out
    assert "année 2021 seulement" in out and "Reprise de la session 1" in out
    assert count_files(lib) == 1                                    # seulement 2021, pas tout


def test_H3_controle_avec_reste_conseille_la_copie(tmp_path, monkeypatch, capsys):
    photos(tmp_path)
    db = scan(tmp_path, tmp_path / "src")
    lib = tmp_path / "Ph"
    reg = rules(tmp_path, racine=str(lib))
    go(tmp_path, monkeypatch, ["3", "", "", "4", "2", "2", "2021", "COPIER", "", "5", "1", ""], db=db, regles=reg)
    capsys.readouterr()
    go(tmp_path, monkeypatch, [], db=db, regles=reg)
    assert "contenus à copier : copie réelle" in capsys.readouterr().out


def test_H4_fin_d_entree_dans_une_commande_retour_au_menu(tmp_path, monkeypatch, capsys):
    photos(tmp_path)
    db = scan(tmp_path, tmp_path / "src")
    reg = rules(tmp_path, racine=str(tmp_path / "Ph"))
    feed(monkeypatch, ["3", "", "", "4", "1", "", "", "4", "3", EOFError(), "0"])
    A.main(["--db", db, "--regles", reg])
    out = capsys.readouterr().out
    assert "Traceback" not in out and "retour au menu" in out and "À bientôt" in out


def test_H5_diese_dans_le_chemin_de_la_base(tmp_path, monkeypatch, capsys):
    photos(tmp_path)
    d = tmp_path / "Mes #photos 100%"
    d.mkdir()
    db = scan(tmp_path, tmp_path / "src")
    import shutil
    shutil.move(db, d / "i.db")
    reg = rules(tmp_path)
    before = set(os.listdir(tmp_path))
    go(tmp_path, monkeypatch, [], db=d / "i.db", regles=reg)
    out = capsys.readouterr().out
    assert "1 source(s) scannée(s)" in out and set(os.listdir(tmp_path)) == before


def test_H6_ctrl_c_au_menu_principal_reste_dans_l_assistant(tmp_path, monkeypatch, capsys):
    _, _, asked = go(tmp_path, monkeypatch, [KeyboardInterrupt(), "0"])
    out = capsys.readouterr().out
    assert "(0 pour quitter)" in out and sum(a.startswith("Ton choix [") for a in asked) == 2


def test_H7_verrou_par_base(tmp_path, monkeypatch):
    lk = A.lock(str(tmp_path / "travail" / "autre.db") + ".assistant.lock")
    go(tmp_path, monkeypatch, [])                                   # autre base, même dossier : pas bloqué
    lk.close()



def test_U1_numero_conseille_affiche_et_controle_d_essai_explicite(tmp_path, monkeypatch, capsys):
    """Retour utilisateur : la flèche n'est pas un curseur ; « contrôle : complet, pas complet » était obscur."""
    photos(tmp_path)
    db = scan(tmp_path, tmp_path / "src")
    reg = rules(tmp_path, racine=str(tmp_path / "Ph"))
    _, _, asked = go(tmp_path, monkeypatch, ["3", "", "", "4", "1", "", "", "5", "3", ""], db=db, regles=reg)
    out = capsys.readouterr().out
    assert "tape le NUMÉRO" in out and "← conseillé" in out
    assert "dernier contrôle : sur l'essai" in out and "complet, pas complet" not in out
    assert any(a.startswith("Ton choix [") for a in asked)


# ============================================================================= retours d'utilisation n° 2

def test_U2_telephone_reessayer_sans_repasser_par_les_menus(tmp_path, monkeypatch, capsys):
    calls = []

    def fake_run(module, argv):
        calls.append((module, argv[0]))
        if (module, argv[0]) == ("telephone", "scan"):
            return 1 if sum(c == ("telephone", "scan") for c in calls) < 3 else 0
        return 0
    monkeypatch.setattr(A, "run", fake_run)
    monkeypatch.setattr(A, "tools", lambda: {"exiftool": True, "adb": True, "Pillow": True})
    go(tmp_path, monkeypatch, ["1", "3", "", "", "", "n", ""])     # lancer, réessayer ×2, ne pas copier
    assert [c for c in calls if c == ("telephone", "scan")] == [("telephone", "scan")] * 3
    assert ("telephone", "bilan") in calls and ("telephone", "copier") not in calls


def test_U3_pas_de_conseil_suite_dans_l_assistant(tmp_path, monkeypatch, capsys):
    photos(tmp_path)
    go(tmp_path, monkeypatch, ["1", "4", str(tmp_path / "src"), "", ""])
    out = capsys.readouterr().out
    assert "Suite :" not in out
    from tri_photos import chemins as P
    P.HINTS = True                                                  # hors assistant : conseils rétablis


def test_U4_place_insuffisante_signalee_avant_la_copie_reelle(tmp_path, monkeypatch, capsys):
    photos(tmp_path)
    db = scan(tmp_path, tmp_path / "src")
    reg = rules(tmp_path, racine=str(tmp_path / "Ph"))
    go(tmp_path, monkeypatch, ["3", "", "", "4", "1", "", ""], db=db, regles=reg)    # plan + essai
    monkeypatch.setattr(A, "free_space", lambda p: 10 ** 6)       # 1 Mo libre
    capsys.readouterr()
    go(tmp_path, monkeypatch, ["4", "0"], db=db, regles=reg)
    out = capsys.readouterr().out
    assert "Go libres pour" in out and "Conseil : la destination n'a que" in out
    assert "⚠ Copie réelle : la destination n'a que" in out
    from tri_photos import chemins as P
    P.HINTS = True


def test_U5_ctrl_c_windows_eof_puis_interruption(tmp_path, monkeypatch, capsys):
    """Windows : Ctrl+C dans input() = EOFError PUIS KeyboardInterrupt un instant après -> retour au menu, sans trace."""
    def fake_sleep(s):
        raise KeyboardInterrupt
    monkeypatch.setattr(A.time, "sleep", fake_sleep)
    _, _, asked = go(tmp_path, monkeypatch, [EOFError(), "0"])
    out = capsys.readouterr().out
    assert "(0 pour quitter)" in out and sum(a.startswith("Ton choix [") for a in asked) == 2


def test_U6_menu_sauvegarde_et_menage(tmp_path, monkeypatch, capsys):
    """Le menu « Sauvegarde et ménage » existe et ses états se lisent sans base (aucune erreur)."""
    go(tmp_path, monkeypatch, ["7", "1", "", "7", "4", "", "0"])
    out = capsys.readouterr().out
    assert "Sauvegarde et ménage" in out and "supprimer DÉFINITIVEMENT" in out
