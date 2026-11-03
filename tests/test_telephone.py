"""
Tests de tri_photos/telephone.py avec un FAUX adb (aucun téléphone requis).
    TZ=Europe/Paris python -m pytest -q tests/test_telephone.py
Le faux adb exécute les commandes shell du script sur un dossier local qui joue le rôle de /sdcard,
renvoie les vrais codes de retour, et sait simuler un câble qui lâche ou une copie abîmée.
POSIX uniquement (le faux adb est un script shebang).
"""
import os
import sys
import sqlite3
import hashlib
import subprocess
from collections import namedtuple

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
TRIER = os.path.join(BASE, "trier.py")
sys.path.insert(0, BASE)
from tri_photos import telephone as A  # noqa: E402

pytestmark = pytest.mark.skipif(os.name == "nt", reason="faux adb POSIX")

FAKE_ADB = r'''
import os, sys, shutil, subprocess
ROOT = os.environ["FAKEADB_ROOT"]
args = sys.argv[1:]
if args[:1] == ["-s"]:
    args = args[2:]
state = os.environ.get("FAKEADB_STATE", "device")
if args == ["devices"]:
    print("List of devices attached")
    if state == "two":
        print("AAA\tdevice"); print("BBB\tdevice")
    elif state != "none":
        print(f"{os.environ.get('FAKEADB_ADBSERIAL', 'ADB123')}\t{state}")
    sys.exit(0)
if args[0] == "exec-out":
    cmd = args[1]
    if cmd.startswith("getprop ro.serialno"):
        print(os.environ.get("FAKEADB_SERIALNO", "SERNO")); sys.exit(0)
    if cmd.startswith("getprop"):
        print("Pixel 7"); sys.exit(0)
    r = subprocess.run(["sh", "-c", cmd.replace("/sdcard", ROOT + "/sdcard")], capture_output=True)
    out = r.stdout.decode("utf-8", "replace").replace(ROOT + "/sdcard", "/sdcard")
    nohash = os.environ.get("FAKEADB_NOHASH")
    lines = [l for l in out.splitlines(True)
             if not (nohash and cmd.startswith("sha256sum") and nohash in l)]
    cut = os.environ.get("FAKEADB_CUT")          # câble qui lâche pendant une liste
    if cut and "find " in cmd:
        sys.stdout.write("".join(lines[:int(cut)]))
        sys.stderr.write("error: device offline\n")
        sys.exit(1)
    sys.stdout.write("".join(lines))
    sys.exit(r.returncode)
if args[0] == "pull":
    rest = [a for a in args[1:] if a != "-a"]
    srcs, dest = rest[:-1], rest[-1]
    corrupt = os.environ.get("FAKEADB_CORRUPT")
    fail = os.environ.get("FAKEADB_PULLFAIL")
    rc = 0
    for s in srcs:
        if fail and fail in s:
            sys.stderr.write(f"adb: error: failed to copy '{s}'\n"); rc = 1; continue
        real = s.replace("/sdcard", ROOT + "/sdcard", 1)
        target = os.path.join(dest, os.path.basename(s)) if os.path.isdir(dest) else dest
        shutil.copy2(real, target)
        if corrupt and corrupt in s:
            with open(target, "r+b") as f:
                f.truncate(max(1, os.path.getsize(target) // 2))
    print(f"{len(srcs)} files pulled"); sys.exit(rc)
sys.exit(1)
'''

BASE = "android://SERNO"


@pytest.fixture
def phone(tmp_path, monkeypatch):
    root = tmp_path / "phone"
    (root / "sdcard").mkdir(parents=True)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    adb = bindir / "adb"
    adb.write_text("#!" + sys.executable + "\n" + FAKE_ADB)
    adb.chmod(0o755)
    monkeypatch.setenv("PATH", str(bindir) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("FAKEADB_ROOT", str(root))
    return root


def put(root, rel, data, mtime=1_600_000_000):
    p = root / "sdcard" / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    os.utime(p, (mtime, mtime))
    return p


def run(*argv):
    A.main_args(list(argv))


def rows(db, table="files"):
    c = sqlite3.connect(db)
    c.row_factory = sqlite3.Row
    try:
        return list(c.execute(f"SELECT * FROM {table}"))
    except sqlite3.OperationalError:
        return []


def copies(db):
    return {os.path.basename(r["src"]): r for r in rows(db, "android_copies2")}


def sha(b):
    return hashlib.sha256(b).hexdigest()


def pc_scan(tmp_path, folder, db):
    r = subprocess.run([sys.executable, TRIER, "scan", str(folder), "--db", db],
                       capture_output=True, encoding="utf-8", errors="replace")
    assert r.returncode == 0, r.stderr


def dest(tmp_path):
    return tmp_path / "Pixel" / "Pixel 7_SERNO"


# ============================================================================= NOMINAL

def test_N1_scan_tout_sdcard(phone, tmp_path):
    put(phone, "DCIM/Camera/PXL_20230714_153210123.jpg", b"\xff\xd8\xff photo1")
    put(phone, "DCIM/Camera/PXL_20230715_101010000.mp4", b"\0\0\0\x18ftypisom video")
    put(phone, "Android/media/com.whatsapp/WhatsApp/Media/WhatsApp Images/IMG-20200101-WA0001.jpg", b"\xff\xd8\xff wa")
    put(phone, "Android/data/com.secret/files/x.jpg", b"\xff\xd8\xff prive")
    put(phone, "Recordings/memo.m4a", b"\0\0\0\x18ftypM4A ")
    put(phone, "Bluetooth/recu.jpg", b"\xff\xd8\xff bt")
    put(phone, "racine.jpg", b"\xff\xd8\xff racine")
    put(phone, "Download/doc.pdf", b"%PDF")
    run("scan", "--db", str(tmp_path / "i.db"))
    rs = {r["name"]: r for r in rows(tmp_path / "i.db")}
    assert rs["PXL_20230714_153210123.jpg"]["kind"] == "photo"
    assert rs["PXL_20230714_153210123.jpg"]["sha256"] == sha(b"\xff\xd8\xff photo1")
    assert rs["PXL_20230714_153210123.jpg"]["path"] == BASE + "/sdcard/DCIM/Camera/PXL_20230714_153210123.jpg"
    assert rs["PXL_20230715_101010000.mp4"]["kind"] == "video"
    assert rs["memo.m4a"]["kind"] == "audio" and rs["memo.m4a"]["sha256"]
    assert "recu.jpg" in rs and "racine.jpg" in rs and "IMG-20200101-WA0001.jpg" in rs
    assert "x.jpg" not in rs                                  # Android/data : privé, non parcouru
    assert rs["doc.pdf"]["kind"] == "autre" and rs["doc.pdf"]["sha256"] is None


def test_N2_copie_verifiee_dates_conservees_relance_sans_effet(phone, tmp_path, capsys):
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff A", mtime=1_500_000_000)
    put(phone, "DCIM/Camera/b.mp4", b"\0\0\0\x18ftypisom B")
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    d = dest(tmp_path) / "sdcard" / "DCIM" / "Camera"
    assert (d / "a.jpg").read_bytes() == b"\xff\xd8\xff A"
    assert int(os.path.getmtime(d / "a.jpg")) == 1_500_000_000
    assert {r["status"] for r in copies(db).values()} == {"ok"}
    assert not (dest(tmp_path) / ".en_cours").exists()
    capsys.readouterr()
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    assert "Rien à copier" in capsys.readouterr().out


def test_N3_cycle_complet_avec_inventaire_pc(phone, tmp_path, capsys):
    from PIL import Image
    src = tmp_path / "tmp.jpg"
    Image.new("RGB", (8, 8), (1, 2, 3)).save(src)
    put(phone, "DCIM/Camera/PXL_20230714_153210123.jpg", src.read_bytes())
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    pc_scan(tmp_path, tmp_path / "Pixel", db)
    capsys.readouterr()
    run("bilan", "--db", db)
    out = capsys.readouterr().out
    assert "déjà sur le PC (copie fiable, encore là)    :       1" in out
    assert "À COPIER (un exemplaire par contenu)        :       0" in out


# ============================================================================= ALTERNATIFS

def test_A1_deja_sur_le_pc_pas_copie(phone, tmp_path):
    data = b"\xff\xd8\xff deja"
    (tmp_path / "PC" / "Photos").mkdir(parents=True)
    (tmp_path / "PC" / "Photos" / "ancienne.jpg").write_bytes(data)
    db = str(tmp_path / "i.db")
    pc_scan(tmp_path, tmp_path / "PC", db)
    put(phone, "DCIM/Camera/x.jpg", data)
    put(phone, "DCIM/Camera/y.jpg", b"\xff\xd8\xff nouveau")
    run("scan", "--db", db)
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    assert set(copies(db)) == {"y.jpg"}


def test_A2_doublons_internes_copies_une_fois(phone, tmp_path):
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff same")
    put(phone, "Pictures/a (1).jpg", b"\xff\xd8\xff same")
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    assert len(copies(db)) == 1


def test_A3_noms_difficiles(phone, tmp_path):
    names = ["l'été 2022.jpg", "Noël 🎄.jpg", "a b  c.jpg", 'deux:points?.jpg', "$(touch PWNED).jpg",
             "NUL.jpg", "fin.jpg."]
    for i, n in enumerate(names):
        put(phone, f"DCIM/Camera/{n}", b"\xff\xd8\xff" + bytes([i]))
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    assert sum(1 for r in rows(db) if r["sha256"]) == len(names)
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    st = copies(db)
    assert len(st) == len(names) and {r["status"] for r in st.values()} == {"ok"}
    finals = {os.path.basename(r["dest"]) for r in st.values()}
    assert {"deux_points_.jpg", "_NUL.jpg", "fin.jpg"} <= finals
    assert not list(tmp_path.rglob("PWNED")) and not list(phone.rglob("PWNED"))   # pas d'injection


def test_A4_corbeille_statuts_vignettes(phone, tmp_path, capsys):
    put(phone, "DCIM/Camera/.trashed-1700000000-IMG_1.jpg", b"\xff\xd8\xff t")
    put(phone, "DCIM/.thumbnails/123.jpg", b"\xff\xd8\xff th")
    put(phone, "DCIM/Camera/.pending-1700000000-IMG_2.jpg", b"\xff\xd8\xff p")
    put(phone, "Android/media/com.whatsapp/WhatsApp/Media/.Statuses/s.jpg", b"\xff\xd8\xff s")
    put(phone, "DCIM/Camera/ok.jpg", b"\xff\xd8\xff ok")
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    rs = {r["name"]: r["kind"] for r in rows(db)}
    assert rs[".trashed-1700000000-IMG_1.jpg"] == "corbeille"
    assert rs[".pending-1700000000-IMG_2.jpg"] == "junk" and rs["s.jpg"] == "statut"
    assert "123.jpg" not in rs
    capsys.readouterr()
    run("bilan", "--db", db)
    assert "NON copiés : corbeille 1" in capsys.readouterr().out
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    assert set(copies(db)) == {"ok.jpg"}
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"), "--inclure-corbeille")
    assert ".trashed-1700000000-IMG_1.jpg" in copies(db)


def test_A5_rescan_incremental(phone, tmp_path, capsys):
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff A")
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    capsys.readouterr()
    put(phone, "DCIM/Camera/b.jpg", b"\xff\xd8\xff B")
    run("scan", "--db", db)
    assert "1 nouveaux/modifiés, 1 inchangés" in capsys.readouterr().out


def test_A6_beaucoup_de_fichiers_par_lots(phone, tmp_path):
    for i in range(237):
        put(phone, f"DCIM/Camera/PXL_{i:05d}_un_nom_assez_long_pour_remplir_la_ligne_de_commande.jpg",
            b"\xff\xd8\xff" + i.to_bytes(2, "big"))
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    assert sum(1 for r in rows(db) if r["sha256"]) == 237
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    assert sum(1 for r in copies(db).values() if r["status"] == "ok") == 237


def test_A7_lots_bornes_en_nombre_longueur_et_octets():
    items = [("x" * 1000, 3 * 2**30) for _ in range(5)] + [("y" * 10, 10) for _ in range(120)]
    for b in A.batches(items, key=lambda x: x[0], size=lambda x: x[1]):
        assert len(b) <= A.BATCH_FILES
        assert len(b) == 1 or sum(x[1] for x in b) <= A.BATCH_BYTES     # une grosse vidéo = un lot à elle seule


def test_A8_identite_stable_entre_usb_et_wifi(phone, tmp_path, monkeypatch, capsys):
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff A")
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    monkeypatch.setenv("FAKEADB_ADBSERIAL", "192.168.1.20:41234")          # débogage Wi-Fi
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    assert copies(db)["a.jpg"]["status"] == "ok"


def test_A9_reserves_et_casse():
    assert A.safe_name("CON") == "_CON" and A.safe_name("aux.txt") == "_aux.txt"
    assert A.safe_name("Console.jpg") == "Console.jpg"


# ============================================================================= ERREURS

def test_E1_adb_absent(tmp_path, monkeypatch):
    monkeypatch.setattr(A.shutil, "which", lambda x: None)
    with pytest.raises(SystemExit) as e:
        run("scan", "--db", str(tmp_path / "i.db"))
    assert "winget install Google.PlatformTools" in str(e.value)


@pytest.mark.parametrize("state,msg", [("unauthorized", "Autoriser le débogage USB"),
                                       ("none", "aucun téléphone"), ("two", "--serial"),
                                       ("offline", "offline")])
def test_E2_etats_du_telephone(phone, tmp_path, monkeypatch, state, msg):
    monkeypatch.setenv("FAKEADB_STATE", state)
    with pytest.raises(SystemExit) as e:
        run("scan", "--db", str(tmp_path / "i.db"))
    assert msg in str(e.value)


def test_E3_copie_corrompue_detectee_puis_reprise(phone, tmp_path, monkeypatch):
    put(phone, "DCIM/Camera/bon.jpg", b"\xff\xd8\xff" + b"b" * 1000)
    put(phone, "DCIM/Camera/abime.jpg", b"\xff\xd8\xff" + b"a" * 1000)
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    monkeypatch.setenv("FAKEADB_CORRUPT", "abime")
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    st = copies(db)
    assert st["bon.jpg"]["status"] == "ok" and st["abime.jpg"]["status"] == "erreur"
    d = dest(tmp_path) / "sdcard" / "DCIM" / "Camera"
    assert not (d / "abime.jpg").exists()                     # jamais placé : copie non vérifiée
    monkeypatch.delenv("FAKEADB_CORRUPT")
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    assert copies(db)["abime.jpg"]["status"] == "ok"
    assert (d / "abime.jpg").read_bytes() == b"\xff\xd8\xff" + b"a" * 1000


def test_E4_espace_insuffisant(phone, tmp_path, monkeypatch):
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff A")
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    Usage = namedtuple("Usage", "total used free")
    monkeypatch.setattr(A.shutil, "disk_usage", lambda p: Usage(10, 10, 1000))
    with pytest.raises(SystemExit) as e:
        run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    assert "Copie annulée" in str(e.value)
    assert not copies(db)


def test_E5_empreinte_manquante(phone, tmp_path, monkeypatch, capsys):
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff A")
    put(phone, "DCIM/Camera/sans_hash.jpg", b"\xff\xd8\xff S")
    monkeypatch.setenv("FAKEADB_NOHASH", "sans_hash")
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    assert ("android-hash",) in sqlite3.connect(db).execute("SELECT stage FROM errors").fetchall()
    capsys.readouterr()
    run("bilan", "--db", db)
    assert "1 médias sans empreinte" in capsys.readouterr().out
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    assert len(copies(db)) == 2


def test_E6_interruption_puis_reprise(phone, tmp_path, monkeypatch):
    for i in range(120):
        put(phone, f"DCIM/Camera/{i}.jpg", b"\xff\xd8\xff" + i.to_bytes(2, "big"))
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    real, calls = A.Adb.pull, []

    def flaky(self, srcs, dest_, timeout):
        calls.append(1)
        if len(calls) == 2:
            raise KeyboardInterrupt
        return real(self, srcs, dest_, timeout)
    monkeypatch.setattr(A.Adb, "pull", flaky)
    with pytest.raises(SystemExit) as e:
        run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    assert e.value.code == 130
    n_first = len(copies(db))
    assert 0 < n_first < 120
    monkeypatch.setattr(A.Adb, "pull", real)
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    assert sum(1 for r in copies(db).values() if r["status"] == "ok") == 120


def test_E7_bilan_sans_telephone_dans_la_base(tmp_path):
    db = str(tmp_path / "i.db")
    A.I.open_db(db).close()
    with pytest.raises(SystemExit) as e:
        run("bilan", "--db", db)
    assert "Aucun téléphone" in str(e.value)


def test_E8_le_telephone_n_est_jamais_modifie(phone, tmp_path):
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff A")
    snap = lambda: {q: (q.stat().st_size, q.stat().st_mtime) for q in (phone / "sdcard").rglob("*") if q.is_file()}
    before = snap()
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    assert snap() == before


# ============================================================================= relecture hostile (R1-R7, M5-M7)

def test_R1_liste_coupee_refusee_rien_ne_disparait(phone, tmp_path, monkeypatch):
    for i in range(10):
        put(phone, f"DCIM/Camera/{i}.jpg", b"\xff\xd8\xff" + bytes([i]))
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    monkeypatch.setenv("FAKEADB_CUT", "3")
    with pytest.raises(SystemExit) as e:
        run("scan", "--db", db)
    assert "communication" in str(e.value)
    monkeypatch.delenv("FAKEADB_CUT")
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    assert len(copies(db)) == 10


def test_R1b_liste_sans_marqueur_de_fin_refusee(phone, tmp_path, monkeypatch):
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff A")
    real_sh = A.Adb.sh
    monkeypatch.setattr(A.Adb, "sh", lambda self, cmd, timeout=600:
                        real_sh(self, cmd, timeout).replace(A.END, "") if "find " in cmd else real_sh(self, cmd, timeout))
    with pytest.raises(SystemExit):
        run("scan", "--db", str(tmp_path / "i.db"))
    assert not [r for r in rows(tmp_path / "i.db") if r["name"] == "a.jpg"]


def test_R2_scan_partiel_ne_cache_pas_le_reste(phone, tmp_path):
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff A")
    put(phone, "Android/media/com.whatsapp/WhatsApp/Media/WhatsApp Images/w.jpg", b"\xff\xd8\xff W")
    put(phone, "Download/d.jpg", b"\xff\xd8\xff D")
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    run("scan", "--db", db, "--dossier", "/sdcard/DCIM")
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    assert set(copies(db)) == {"a.jpg", "w.jpg", "d.jpg"}


def test_R3_collision_de_noms_aucun_ecrasement(phone, tmp_path):
    put(phone, "DCIM/Camera/a_b.jpg", b"\xff\xd8\xff premier")
    put(phone, "DCIM/Camera/a:b.jpg", b"\xff\xd8\xff second")
    put(phone, "Pictures/Album:1/x.jpg", b"\xff\xd8\xff X1")
    put(phone, "Pictures/Album_1/x.jpg", b"\xff\xd8\xff X2")
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    st = rows(db, "android_copies2")
    assert len(st) == 4 and all(r["status"] == "ok" for r in st)
    assert len({r["dest"] for r in st}) == 4
    contents = {open(r["dest"], "rb").read() for r in st}
    assert contents == {b"\xff\xd8\xff premier", b"\xff\xd8\xff second", b"\xff\xd8\xff X1", b"\xff\xd8\xff X2"}


def test_R4_echec_ne_supprime_jamais_une_bonne_copie(phone, tmp_path, monkeypatch):
    put(phone, "DCIM/Camera/a_b.jpg", b"\xff\xd8\xff premier")
    put(phone, "DCIM/Camera/a:b.jpg", b"\xff\xd8\xff second")
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    monkeypatch.setenv("FAKEADB_PULLFAIL", "a:b")
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    st = copies(db)
    assert st["a_b.jpg"]["status"] == "ok" and st["a:b.jpg"]["status"] == "erreur"
    assert open(st["a_b.jpg"]["dest"], "rb").read() == b"\xff\xd8\xff premier"


def test_R5_photo_modifiee_sur_le_telephone_recopiee_sans_ecraser(phone, tmp_path):
    p = put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff v1")
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    p.write_bytes(b"\xff\xd8\xff v2 retouchee")
    os.utime(p, (1_700_000_000, 1_700_000_000))
    run("scan", "--db", db)
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    d = dest(tmp_path) / "sdcard" / "DCIM" / "Camera"
    assert (d / "a.jpg").read_bytes() == b"\xff\xd8\xff v1"
    assert (d / "a (2).jpg").read_bytes() == b"\xff\xd8\xff v2 retouchee"


def test_R6_dossier_sdcard_explicite(phone, tmp_path):
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff A")
    db = str(tmp_path / "i.db")
    run("scan", "--db", db, "--dossier", "/sdcard/")
    assert [r["name"] for r in rows(db)] == ["a.jpg"]


def test_R7_copie_pc_disparue_ou_en_cache_ne_compte_pas(phone, tmp_path):
    a, b = b"\xff\xd8\xff efface du PC", b"\xff\xd8\xff seulement en cache"
    (tmp_path / "PC" / "Photos").mkdir(parents=True)
    (tmp_path / "PC" / "AppData" / "Local" / "Temp").mkdir(parents=True)
    (tmp_path / "PC" / "Photos" / "a.jpg").write_bytes(a)
    (tmp_path / "PC" / "AppData" / "Local" / "Temp" / "b.jpg").write_bytes(b)
    db = str(tmp_path / "i.db")
    pc_scan(tmp_path, tmp_path / "PC", db)
    os.remove(tmp_path / "PC" / "Photos" / "a.jpg")                 # nettoyé depuis le scan PC
    put(phone, "DCIM/Camera/a.jpg", a)
    put(phone, "DCIM/Camera/b.jpg", b)
    run("scan", "--db", db)
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    assert set(copies(db)) == {"a.jpg", "b.jpg"}


def test_M5_erreurs_du_telephone_journalisees(phone, tmp_path, monkeypatch):
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff A")
    real_sh = A.Adb.sh

    def sh(self, cmd, timeout=600):
        out = real_sh(self, cmd, timeout)
        if "xargs" in cmd and "DCIM" in cmd:
            first, rest = out.split("\n", 1)          # après la ligne de comptage, comme en vrai
            out = first + "\nfind: '/sdcard/DCIM/Prive': Permission denied\n" + rest
        return out
    monkeypatch.setattr(A.Adb, "sh", sh)
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    msgs = [r[0] for r in sqlite3.connect(db).execute("SELECT message FROM errors WHERE stage='android-liste'")]
    assert any("Permission denied" in m for m in msgs)


def test_M7_doublon_essaye_si_le_premier_chemin_echoue(phone, tmp_path, monkeypatch):
    put(phone, "DCIM/Camera/aaa.jpg", b"\xff\xd8\xff meme")
    put(phone, "Pictures/zzz.jpg", b"\xff\xd8\xff meme")
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    monkeypatch.setenv("FAKEADB_PULLFAIL", "aaa")
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    st = copies(db)
    assert st["aaa.jpg"]["status"] == "erreur" and st["zzz.jpg"]["status"] == "ok"


def test_m1_timeout_empreintes_garde_le_partiel(phone, tmp_path, monkeypatch):
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff A")
    put(phone, "DCIM/Camera/b.jpg", b"\xff\xd8\xff B")
    real_sh = A.Adb.sh

    def sh(self, cmd, timeout=600):
        if cmd.startswith("sha256sum"):
            partial = f"{sha(b'\xff\xd8\xff A')}  /sdcard/DCIM/Camera/a.jpg\n".encode()
            raise subprocess.TimeoutExpired(cmd, timeout, output=partial)
        return real_sh(self, cmd, timeout)
    monkeypatch.setattr(A.Adb, "sh", sh)
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    rs = {r["name"]: r["sha256"] for r in rows(db)}
    assert rs["a.jpg"] == sha(b"\xff\xd8\xff A") and rs["b.jpg"] is None


def test_cible_unique_insensible_a_la_casse(tmp_path):
    db = A.I.open_db(str(tmp_path / "i.db"))
    db.executescript(A.COPY_SCHEMA)
    t = A.Targets(db)
    first = t.get(str(tmp_path / "IMG.jpg"))
    second = t.get(str(tmp_path / "img.jpg"))
    assert first != second and second.endswith("img (2).jpg")


# ============================================================================= retours terrain (vrai Pixel 7)

def test_T1_photos_whatsapp_sans_extension_identifiees_et_copiees(phone, tmp_path):
    from PIL import Image
    src = tmp_path / "x.jpg"
    Image.new("RGB", (8, 8), (9, 8, 7)).save(src)
    wa = "Android/media/com.whatsapp/WhatsApp/Media/WhatsApp Images/"
    put(phone, wa + "IMG-20231229-WA0014", src.read_bytes())
    put(phone, wa + "Sent/notes", b"juste du texte")
    put(phone, "RetroArch/cheats/jeu.cht", b"cheat")
    put(phone, "Android/media/com.whatsapp/WhatsApp/Media/.Links/abc", src.read_bytes())
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    rs = {r["name"]: r for r in rows(db)}
    assert rs["IMG-20231229-WA0014"]["kind"] == "photo" and rs["IMG-20231229-WA0014"]["sha256"]
    assert rs["notes"]["kind"] == "autre"
    assert rs["jeu.cht"]["magic"] == "telephone"           # extension connue non-média : pas ouvert
    assert "abc" not in rs                                  # aperçus de liens WhatsApp ignorés
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    assert copies(db)["IMG-20231229-WA0014"]["status"] == "ok"


def test_T2_beaucoup_de_fichiers_aux_noms_longs(phone, tmp_path):
    """Sur le vrai Pixel, « find -exec {} + » échouait (Argument list too long) dans RetroArch."""
    for i in range(1500):
        put(phone, f"RetroArch/cheats/Sinclair - ZX Spectrum +3/{'Un titre de jeu tres long ' * 4}{i:05d}.cht", b"c")
    run("scan", "--db", str(tmp_path / "i.db"))
    assert sum(1 for r in rows(tmp_path / "i.db") if r["name"].endswith(".cht")) == 1500


def test_T3_liste_incomplete_meme_avec_marqueur_refusee(phone, tmp_path, monkeypatch):
    for i in range(5):
        put(phone, f"DCIM/Camera/{i}.jpg", b"\xff\xd8\xff" + bytes([i]))
    real_sh = A.Adb.sh

    def sh(self, cmd, timeout=600):
        out = real_sh(self, cmd, timeout)
        if "xargs" in cmd and "DCIM" in cmd:
            lines = out.splitlines(True)
            out = lines[0] + "".join(lines[3:])           # 2 fichiers « perdus », marqueur de fin conservé
        return out
    monkeypatch.setattr(A.Adb, "sh", sh)
    with pytest.raises(SystemExit) as e:
        run("scan", "--db", str(tmp_path / "i.db"))
    assert "incomplète : 3 fichiers lus sur 5" in str(e.value)


def test_T4_argument_list_too_long_refuse(phone, tmp_path, monkeypatch):
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff A")
    real_sh = A.Adb.sh

    def sh(self, cmd, timeout=600):
        out = real_sh(self, cmd, timeout)
        if "xargs" in cmd and "DCIM" in cmd:
            out = out.replace(A.END, "find: exec stat: Argument list too long\n" + A.END)
        return out
    monkeypatch.setattr(A.Adb, "sh", sh)
    with pytest.raises(SystemExit) as e:
        run("scan", "--db", str(tmp_path / "i.db"))
    assert "Argument list too long" in str(e.value)


def test_T5_erreur_de_find_pas_prise_pour_un_nom(phone, tmp_path):
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff A")
    locked = phone / "sdcard" / "DCIM" / "Prive"
    locked.mkdir()
    (locked / "b.jpg").write_bytes(b"x")
    locked.chmod(0)
    try:
        if os.geteuid() == 0:
            pytest.skip("root ignore les droits")
        run("scan", "--db", str(tmp_path / "i.db"))
    finally:
        locked.chmod(0o755)


def test_T6_dossier_vide_pas_une_erreur(phone, tmp_path, capsys):
    (phone / "sdcard" / "Alarms").mkdir()
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff A")
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    assert "erreurs de ce scan : 0" in capsys.readouterr().out
    run("scan", "--db", db)                                  # le compteur n'est pas cumulatif
    assert "erreurs de ce scan : 0" in capsys.readouterr().out


def test_V1_verifier_tout_va_bien_puis_copie_supprimee(phone, tmp_path, capsys):
    from PIL import Image
    src = tmp_path / "x.jpg"
    Image.new("RGB", (8, 8), (4, 5, 6)).save(src)
    put(phone, "DCIM/Camera/a.jpg", src.read_bytes())
    put(phone, "Recordings/memo.m4a", b"ID3" + b"\0" * 200)
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    pc_scan(tmp_path, tmp_path / "Pixel", db)
    capsys.readouterr()
    run("verifier", "--db", db)
    out = capsys.readouterr().out
    assert "restant à copier selon le plan : 0" in out and ": OK" in out
    assert "photo      -> photo" in out and "audio      -> audio" in out
    assert "a.jpg" not in out                                 # aucun nom de fichier par défaut
    os.remove(copies(db)["a.jpg"]["dest"])
    run("verifier", "--db", db, "--exemples", "3")
    out = capsys.readouterr().out
    assert "1  copie introuvable sur le disque" in out and "a.jpg" in out


def test_V2_verifier_signale_un_media_ecarte(phone, tmp_path, capsys):
    put(phone, "DCIM/Camera/faux.mp4", b"pas du tout une video, juste du texte" * 20)
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    pc_scan(tmp_path, tmp_path / "Pixel", db)
    capsys.readouterr()
    run("verifier", "--db", db)
    out = capsys.readouterr().out
    assert "video      -> corrompu?" in out and "ÉCARTÉ DES MÉDIAS" in out


def test_X1_deux_telephones_bilan_global_et_par_telephone(phone, tmp_path, monkeypatch, capsys):
    import shutil as sh
    commun = b"\xff\xd8\xff photo envoyee sur les deux"
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff A seulement")
    put(phone, "DCIM/Camera/commun.jpg", commun)
    db = str(tmp_path / "i.db")
    dest = str(tmp_path / "Pixel")
    run("scan", "--db", db)
    run("copier", "--db", db, "--dest", dest)
    pc_scan(tmp_path, tmp_path / "Pixel", db)
    # le 2e téléphone : autre contenu, un fichier en commun
    sh.rmtree(phone / "sdcard")
    put(phone, "DCIM/Camera/b.jpg", b"\xff\xd8\xff B seulement")
    put(phone, "Android/media/com.whatsapp/WhatsApp/Media/WhatsApp Images/IMG-1.jpg", commun)
    monkeypatch.setenv("FAKEADB_SERIALNO", "DEUXIEME")
    run("scan", "--db", db)
    capsys.readouterr()
    run("bilan", "--db", db)                                   # sans --serial : les deux
    out = capsys.readouterr().out
    assert "2 téléphones" in out
    assert "À COPIER (un exemplaire par contenu)        :       1" in out     # seulement b.jpg
    run("bilan", "--db", db, "--serial", "DEUXIEME")
    out = capsys.readouterr().out
    assert "1 téléphone" in out and "déjà sur le PC (copie fiable, encore là)    :       1" in out
    run("copier", "--db", db, "--dest", dest)
    pc_scan(tmp_path, tmp_path / "Pixel", db)
    assert (tmp_path / "Pixel" / "Pixel 7_DEUXIEME" / "sdcard" / "DCIM" / "Camera" / "b.jpg").exists()
    assert not list((tmp_path / "Pixel" / "Pixel 7_DEUXIEME").rglob("IMG-1.jpg"))   # déjà copié depuis le 1er
    assert (tmp_path / "Pixel" / "Pixel 7_SERNO" / "sdcard" / "DCIM" / "Camera" / "a.jpg").exists()
    capsys.readouterr()
    run("verifier", "--db", db)
    out = capsys.readouterr().out
    assert "restant à copier selon le plan : 0" in out and ": OK" in out


def test_X2_copie_placee_mais_non_enregistree_reconnue(phone, tmp_path):
    """Retour terrain : arrêt (database is locked) juste après le placement d'un lot -> à la
    relance, les fichiers déjà en place et identiques sont notés, PAS recopiés en « (2) »."""
    for i in range(3):
        put(phone, f"DCIM/Camera/{i}.jpg", b"\xff\xd8\xff" + bytes([i]) * 50)
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    sqlite3.connect(db).execute("DELETE FROM android_copies2").connection.commit()   # journal perdu
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    d = tmp_path / "Pixel" / "Pixel 7_SERNO" / "sdcard" / "DCIM" / "Camera"
    assert sorted(os.listdir(d)) == ["0.jpg", "1.jpg", "2.jpg"]           # aucun « (2) »
    assert {r["status"] for r in copies(db).values()} == {"ok"} and len(copies(db)) == 3


def test_X3_dossier_temporaire_jamais_inventorie(phone, tmp_path):
    os.makedirs(tmp_path / "Pixel" / "P" / ".en_cours" / "7")
    (tmp_path / "Pixel" / "P" / ".en_cours" / "7" / "IMG.jpg").write_bytes(b"\xff\xd8\xff moitie")
    (tmp_path / "Pixel" / "P" / "ok.jpg").write_bytes(b"\xff\xd8\xff ok")
    db = str(tmp_path / "i.db")
    pc_scan(tmp_path, tmp_path / "Pixel", db)
    names = {r["name"] for r in rows(db)}
    assert "ok.jpg" in names and "IMG.jpg" not in names


# ============================================================================= RAPPORT (inventaire.py) avec téléphones

def _rapport(db):
    r = subprocess.run([sys.executable, TRIER, "rapport", "--db", db],
                       capture_output=True, encoding="utf-8", errors="replace")
    assert r.returncode == 0, r.stderr
    return r.stdout


def test_RP1_copies_du_telephone_pas_comptees_en_doublons(phone, tmp_path):
    """N : 2 photos copiées du téléphone vers le PC -> 0 doublon, 2 « déjà sur le PC »."""
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff aaaa")
    put(phone, "DCIM/Camera/b.jpg", b"\xff\xd8\xff bbbb")
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    pc_scan(tmp_path, tmp_path / "Pixel", db)
    out = _rapport(db)
    assert "Doublons exacts : 0 groupes" in out
    assert "Téléphones : 2 fichiers" in out and "(sur 1 téléphone)" in out
    assert "SERNO : 2 médias — 2 déjà sur le PC (contenu identique), 0 seulement sur le téléphone" in out
    assert "=== Inventaire : 2 fichiers" in out                 # seulement les fichiers du PC
    assert "android://" not in out.split("Téléphones")[1]      # aucun chemin téléphone dans les stats


def test_RP2_vrai_doublon_sur_le_pc_toujours_signale(phone, tmp_path):
    """A : un vrai doublon entre deux dossiers du PC reste compté ; une photo non copiée = « seulement sur le téléphone »."""
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff aaaa")
    put(phone, "DCIM/Camera/pas_copiee.jpg", b"\xff\xd8\xff cccc")
    data = b"\xff\xd8\xff aaaa"
    for d in ("PC/x", "PC/y"):
        (tmp_path / d).mkdir(parents=True)
        (tmp_path / d / "a.jpg").write_bytes(data)
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    pc_scan(tmp_path, tmp_path / "PC", db)
    out = _rapport(db)
    assert "Doublons exacts : 1 groupes, 1 copies en trop" in out
    assert "1 déjà sur le PC (contenu identique), 1 seulement sur le téléphone" in out


def test_RP3_sans_telephone_rapport_inchange(tmp_path):
    """E/limite : base sans aucun téléphone -> pas de section Téléphones, pas de mention PC uniquement."""
    (tmp_path / "PC").mkdir()
    (tmp_path / "PC" / "a.jpg").write_bytes(b"\xff\xd8\xff aaaa")
    db = str(tmp_path / "i.db")
    pc_scan(tmp_path, tmp_path / "PC", db)
    out = _rapport(db)
    assert "Téléphones" not in out and "PC uniquement" not in out


def test_RP4_telephone_sans_empreinte_signale(phone, tmp_path, monkeypatch):
    """E : empreintes absentes côté téléphone -> comptées « sans empreinte », jamais « seulement sur le téléphone »."""
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff aaaa")
    monkeypatch.setenv("FAKEADB_NOHASH", "a.jpg")
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    out = _rapport(db)
    assert "0 seulement sur le téléphone, 1 sans empreinte" in out



# ============================================================================= copies dispersées (migration)

def test_M4_copier_refuse_si_les_copies_sont_ailleurs(phone, tmp_path):
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff aaaa")
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    put(phone, "DCIM/Camera/b.jpg", b"\xff\xd8\xff bbbb")
    run("scan", "--db", db)
    with pytest.raises(SystemExit) as e:
        run("copier", "--db", db, "--dest", str(tmp_path / "copies_telephones"))
    assert "autre dossier" in str(e.value) and "Pixel" in str(e.value)
    assert not (tmp_path / "copies_telephones").exists()
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))          # au même endroit : OK
    assert set(copies(db)) == {"a.jpg", "b.jpg"}


def test_M5_ancien_dossier_disparu_copie_autorisee(phone, tmp_path):
    """A : l'ancien dossier n'existe plus (supprimé volontairement) -> pas de blocage."""
    import shutil as sh
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff aaaa")
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    sh.rmtree(tmp_path / "Pixel")
    put(phone, "DCIM/Camera/b.jpg", b"\xff\xd8\xff bbbb")
    run("scan", "--db", db)
    run("copier", "--db", db, "--dest", str(tmp_path / "copies_telephones"))
    assert (tmp_path / "copies_telephones").is_dir()


def test_M6_deplacer_puis_copier_au_nouvel_endroit(phone, tmp_path):
    """N : le chemin de migration prévu (renommer puis deplacer) laisse copier au nouvel endroit."""
    from tri_photos import inventaire as I
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff aaaa")
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    pc_scan(tmp_path, tmp_path / "Pixel", db)
    os.rename(tmp_path / "Pixel", tmp_path / "copies_telephones")
    I.main_args(["deplacer", "--ancien", str(tmp_path / "Pixel"), "--nouveau", str(tmp_path / "copies_telephones"),
                 "--db", db])
    put(phone, "DCIM/Camera/b.jpg", b"\xff\xd8\xff bbbb")
    run("scan", "--db", db)
    run("copier", "--db", db, "--dest", str(tmp_path / "copies_telephones"))
    run("verifier", "--db", db)
    assert set(copies(db)) == {"a.jpg", "b.jpg"}



def test_M7_deplacer_copies_jamais_scannees(phone, tmp_path):
    """A (revue 2) : copies faites mais dossier jamais scanné -> deplacer met quand même à jour les copies."""
    from tri_photos import inventaire as I
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff aaaa")
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    os.rename(tmp_path / "Pixel", tmp_path / "copies_telephones")
    I.main_args(["deplacer", "--ancien", str(tmp_path / "Pixel"), "--nouveau", str(tmp_path / "copies_telephones"),
                 "--db", db])
    assert all(str(tmp_path / "copies_telephones") in r["dest"] for r in rows(db, "android_copies2"))
    run("verifier", "--db", db)                    # ne lève pas : toutes les copies retrouvées


def test_M8_deplacer_rien_sous_l_ancien_dossier(phone, tmp_path):
    """E : ni fichiers ni copies sous l'ancien dossier -> refus, base inchangée."""
    from tri_photos import inventaire as I
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff aaaa")
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    (tmp_path / "nouveau").mkdir()
    before = [tuple(r) for r in rows(db, "runs")]
    with pytest.raises(SystemExit) as e:
        I.main_args(["deplacer", "--ancien", str(tmp_path / "rien"), "--nouveau", str(tmp_path / "nouveau"), "--db", db])
    assert "rien à faire" in str(e.value)
    assert [tuple(r) for r in rows(db, "runs")] == before


def test_M9_dest_contenant_sdcard_reprise_au_meme_endroit(phone, tmp_path):
    """E (revue 2) : --dest passe par un dossier « sdcard » -> la reprise au même endroit n'est pas bloquée."""
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff aaaa")
    db = str(tmp_path / "i.db")
    dest = str(tmp_path / "sdcard" / "copies")
    run("scan", "--db", db)
    run("copier", "--db", db, "--dest", dest)
    put(phone, "DCIM/Camera/b.jpg", b"\xff\xd8\xff bbbb")
    run("scan", "--db", db)
    run("copier", "--db", db, "--dest", dest + os.sep)          # \ final : même dossier
    assert set(copies(db)) == {"a.jpg", "b.jpg"}
    c = sqlite3.connect(db)
    assert A.other_copy_folders(c, dest) == ([], [])


def test_M10_ancien_dossier_introuvable_avertit(phone, tmp_path, capsys):
    import shutil as sh
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff aaaa")
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    run("copier", "--db", db, "--dest", str(tmp_path / "E" / "Telephones"))
    sh.rmtree(tmp_path / "E")                                    # « disque débranché »
    put(phone, "DCIM/Camera/b.jpg", b"\xff\xd8\xff bbbb")
    run("scan", "--db", db)
    capsys.readouterr()
    run("copier", "--db", db, "--dest", str(tmp_path / "copies_telephones"))
    assert "introuvable (disque débranché ?)" in capsys.readouterr().out


# ============================================================================= V : relecture Claude Code (nov. 2026)

def test_V1_fichier_apparu_avant_placement_jamais_ecrase(phone, tmp_path, monkeypatch):
    """Constat 9 : un fichier qui apparaît au nom choisi juste avant le placement n'est jamais écrasé."""
    put(phone, "DCIM/Camera/a.jpg", b"\xff\xd8\xff A")
    db = str(tmp_path / "i.db")
    run("scan", "--db", db)
    real = A._S_.deplacer_sans_ecraser
    vu = []

    def course(src, dst):
        if not vu:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            open(dst, "wb").write(b"fichier d'un synchroniseur")
            vu.append(dst)
        return real(src, dst)
    monkeypatch.setattr(A._S_, "deplacer_sans_ecraser", course)
    run("copier", "--db", db, "--dest", str(tmp_path / "Pixel"))
    d = dest(tmp_path) / "sdcard" / "DCIM" / "Camera"
    assert (d / "a.jpg").read_bytes() == b"fichier d'un synchroniseur"
    assert (d / "a (2).jpg").read_bytes() == b"\xff\xd8\xff A"
    assert copies(db)["a.jpg"]["status"] == "ok"
