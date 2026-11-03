"""Installation des outils manquants (python trier.py installer, et menu de l'assistant) — N / A / E.
Aucune installation réelle : les commandes sont interceptées."""
import os
import sys
import builtins
from types import SimpleNamespace

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
from tri_photos import outils as O          # noqa: E402


class Runner:
    def __init__(self, code=0, exc=None):
        self.calls, self.code, self.exc = [], code, exc

    def __call__(self, cmd):
        self.calls.append(cmd)
        if self.exc:
            raise self.exc
        return SimpleNamespace(returncode=self.code)


def answers(*a):
    it = iter(a)
    return lambda prompt="": next(it)


@pytest.fixture
def windows_avec_winget(monkeypatch):
    monkeypatch.setattr(O.os, "name", "nt")
    real = O.shutil.which
    monkeypatch.setattr(O.shutil, "which", lambda n: "C:\\winget.exe" if n == "winget" else real(n))


# ----------------------------------------------------------------------------- nominal

def test_N1_installe_apres_confirmation_bonnes_commandes(windows_avec_winget, capsys):
    run = Runner()
    res = O.install(["exiftool", "adb", "Pillow"], confirm=answers("o", "o", "o"), run=run)
    assert res == {"exiftool": "ok", "adb": "ok", "Pillow": "ok"}
    assert run.calls[0][:5] == ["winget", "install", "-e", "--id", "OliverBetz.ExifTool"]
    assert run.calls[1][4] == "Google.PlatformTools"
    assert run.calls[2] == [sys.executable, "-m", "pip", "install", "--upgrade", "pillow"]   # CE Python
    assert "rouvre PowerShell" in capsys.readouterr().out


def test_N2_rien_ne_manque():
    run = Runner()
    assert O.install([], run=run) == {} and run.calls == []


# ----------------------------------------------------------------------------- alternatifs

def test_A1_refus_par_defaut(windows_avec_winget):
    run = Runner()
    res = O.install(["exiftool", "Pillow"], confirm=answers("", "n"), run=run)
    assert res == {"exiftool": "refusé", "Pillow": "refusé"} and run.calls == []


def test_A2_pillow_seul_pas_besoin_de_rouvrir(windows_avec_winget, capsys):
    O.install(["Pillow"], confirm=answers("o"), run=Runner())
    assert "rouvre PowerShell" not in capsys.readouterr().out


def test_A3_ligne_de_commande_noms_insensibles_a_la_casse(monkeypatch):
    got = {}
    monkeypatch.setattr(O, "install", lambda names, **k: got.setdefault("n", names) and {})
    O.main(["pillow", "EXIFTOOL"])
    assert got["n"] == ["Pillow", "exiftool"]


# ----------------------------------------------------------------------------- erreurs

def test_E1_winget_absent_instructions_manuelles(monkeypatch, capsys):
    monkeypatch.setattr(O.shutil, "which", lambda n: None)
    run = Runner()
    res = O.install(["exiftool"], confirm=answers("o"), run=run)
    assert res == {"exiftool": "manuel"} and run.calls == [] and "exiftool.org" in capsys.readouterr().out


def test_E2_echec_de_l_installation(windows_avec_winget, capsys):
    res = O.install(["adb"], confirm=answers("o"), run=Runner(code=1))
    assert res == {"adb": "échec"} and "platform-tools" in capsys.readouterr().out


def test_E3_commande_introuvable_ou_ctrl_c(windows_avec_winget):
    assert O.install(["Pillow"], confirm=answers("o"), run=Runner(exc=FileNotFoundError())) == {"Pillow": "échec"}
    assert O.install(["Pillow"], confirm=answers("o"), run=Runner(exc=KeyboardInterrupt())) == {"Pillow": "échec"}


def test_E4_fin_d_entree_vaut_refus(windows_avec_winget):
    def eof(prompt=""):
        raise EOFError
    run = Runner()
    assert O.install(["Pillow"], confirm=eof, run=run) == {"Pillow": "refusé"} and run.calls == []


def test_E5_outil_inconnu():
    with pytest.raises(SystemExit) as e:
        O.main(["photoshop"])
    assert "Outil inconnu" in str(e.value)


def test_E6_menu_de_l_assistant(tmp_path, monkeypatch, capsys):
    """L'entrée « Installer » n'apparaît que s'il manque un outil, et passe par la confirmation."""
    from tri_photos import assistant as A
    from test_classer import rules
    monkeypatch.setattr(O, "present", lambda: {"exiftool": True, "adb": True, "Pillow": False})
    called = {}
    monkeypatch.setattr(O, "install", lambda names, confirm: called.setdefault("n", names) or {})
    it = iter(["9", "", "0"])
    monkeypatch.setattr(builtins, "input", lambda p="": next(it))
    A.main(["--db", str(tmp_path / "i.db"), "--regles", rules(tmp_path)])
    assert "9  Installer les outils manquants (Pillow)" in capsys.readouterr().out and called["n"] == ["Pillow"]
    monkeypatch.setattr(O, "present", lambda: {"exiftool": True, "adb": True, "Pillow": True})
    it2 = iter(["0"])
    monkeypatch.setattr(builtins, "input", lambda p="": next(it2))
    A.main(["--db", str(tmp_path / "i.db"), "--regles", rules(tmp_path)])
    assert "Installer les outils" not in capsys.readouterr().out


def test_E7_exiftool_absent_base_vide_conseil_installer(tmp_path, monkeypatch, capsys):
    from tri_photos import assistant as A
    from test_classer import rules
    monkeypatch.setattr(O, "present", lambda: {"exiftool": False, "adb": True, "Pillow": True})
    it = iter(["0"])
    monkeypatch.setattr(builtins, "input", lambda p="": next(it))
    A.main(["--db", str(tmp_path / "i.db"), "--regles", rules(tmp_path)])
    assert "Conseil : exiftool est nécessaire" in capsys.readouterr().out
