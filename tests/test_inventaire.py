"""
Matrice de tests de inventaire.py — N = nominal, A = alternatif, E = erreur.
    TZ=Europe/Paris python -m pytest -q tests/test_inventaire.py
Prérequis : exiftool, ffmpeg, Pillow (les tests qui en dépendent sont sautés sinon).
"""
import os
import sys
import json
import stat
import shutil
import sqlite3
import subprocess
import textwrap
from datetime import datetime
from types import SimpleNamespace

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
TRIER = os.path.join(BASE, "trier.py")
sys.path.insert(0, BASE)
from tri_photos import inventaire as I  # noqa: E402

HAS_EXIF = shutil.which("exiftool") is not None
HAS_FFMPEG = shutil.which("ffmpeg") is not None
needs_exif = pytest.mark.skipif(not HAS_EXIF, reason="exiftool absent")
needs_ffmpeg = pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg absent")
POSIX = pytest.mark.skipif(os.name == "nt", reason="spécifique POSIX")


# ----------------------------------------------------------------------------- fabriques

def jpeg(path, color=(120, 80, 40), size=(64, 48), **exif):
    from PIL import Image
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if exif:                                  # écrit sous un nom ASCII puis déplacé : exiftool sous Windows lit
        import tempfile                       # mal un nom accentué en argument (le produit, lui, passe par -@)
        tmp = os.path.join(tempfile.mkdtemp(), "x.jpg")
        Image.new("RGB", size, color).save(tmp, "JPEG")
        args = [f"-{k}={v}" for k, v in exif.items()]
        subprocess.run(["exiftool", "-q", "-overwrite_original", *args, tmp], check=True)
        shutil.move(tmp, str(path))
    else:
        Image.new("RGB", size, color).save(path, "JPEG")
    return path


def png(path, size=(16, 16)):
    from PIL import Image
    os.makedirs(os.path.dirname(path), exist_ok=True)
    Image.new("RGBA", size).save(path, "PNG")
    return path


def mp4(path, creation_utc=None, brand=None, audio_only=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    src = ["-f", "lavfi", "-i", "sine=d=0.5"] if audio_only else \
          ["-f", "lavfi", "-i", "color=c=blue:s=64x48:d=0.5"]
    meta = ["-metadata", f"creation_time={creation_utc}"] if creation_utc else []
    fmt = ["-f", "mp4"]
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *src, *meta, *fmt, path], check=True)
    if brand:   # force le major brand (ex. b"mp42" pour un m4a d'enregistreur vocal)
        with open(path, "r+b") as f:
            f.seek(8)
            f.write(brand)
    return path


def raw_bytes(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    return path


def scan(roots, db, *extra):
    r = subprocess.run([sys.executable, TRIER, "scan", *map(str, roots),
                        "--db", str(db), *extra], capture_output=True, encoding="utf-8", errors="replace", timeout=300)
    return r


def rapport(db, *extra):
    return subprocess.run([sys.executable, TRIER, "rapport", "--db", str(db),
                           *extra], capture_output=True, encoding="utf-8", errors="replace", timeout=120)


def rows(db):
    c = sqlite3.connect(db)
    c.row_factory = sqlite3.Row
    return {r["name"]: r for r in c.execute("SELECT * FROM files")}


def errors(db):
    return sqlite3.connect(db).execute("SELECT path, stage, message FROM errors").fetchall()


def best(db, *names):
    rs = rows(db)
    return I.best_date([rs[n] for n in names])


# ============================================================================= NOMINAL

@needs_exif
def test_N1_photo_exif(tmp_path):
    jpeg(tmp_path / "src/IMG_0001.JPG", DateTimeOriginal="2019:06:15 14:00:00", Model="Pixel 3")
    r = scan([tmp_path / "src"], tmp_path / "i.db")
    assert r.returncode == 0, r.stderr
    row = rows(tmp_path / "i.db")["IMG_0001.JPG"]
    assert row["kind"] == "photo" and row["sha256"] and row["exif_json"]
    src, dt, _, _ = best(tmp_path / "i.db", "IMG_0001.JPG")
    assert src.startswith("exif:") and dt == datetime(2019, 6, 15, 14, 0)


@needs_exif
@needs_ffmpeg
def test_N2_video_utc_vers_heure_locale(tmp_path):
    # 23:30 UTC le 31/12 = 00:30 le 01/01 à Paris : la vidéo doit tomber en 2024
    mp4(str(tmp_path / "src/VID_reveillon.mp4"), creation_utc="2023-12-31T23:30:00Z")
    scan([tmp_path / "src"], tmp_path / "i.db")
    _, dt, _, _ = best(tmp_path / "i.db", "VID_reveillon.mp4")
    if os.environ.get("TZ") == "Europe/Paris":
        assert dt == datetime(2024, 1, 1, 0, 30)
    else:
        assert dt.year in (2023, 2024)


@needs_exif
def test_N3_doublon_exact_deux_dossiers(tmp_path):
    a = jpeg(tmp_path / "src/A/x.jpg", DateTimeOriginal="2020:01:01 10:00:00")
    os.makedirs(tmp_path / "src/B/C")
    shutil.copy2(a, tmp_path / "src/B/C/Copie de x (2).jpg")
    scan([tmp_path / "src"], tmp_path / "i.db")
    rs = rows(tmp_path / "i.db")
    assert rs["x.jpg"]["sha256"] == rs["Copie de x (2).jpg"]["sha256"]
    out = rapport(tmp_path / "i.db").stdout
    assert "Doublons exacts : 1 groupes, 1 copies en trop" in out


@needs_exif
def test_N4_rescan_incremental(tmp_path):
    jpeg(tmp_path / "src/a.jpg", DateTimeOriginal="2020:01:01 10:00:00")
    scan([tmp_path / "src"], tmp_path / "i.db")
    r = scan([tmp_path / "src"], tmp_path / "i.db")
    assert "0 nouveaux/modifiés, 1 inchangés" in r.stdout
    assert rows(tmp_path / "i.db")["a.jpg"]["exif_json"]


@needs_exif
def test_N5_rapport_complet(tmp_path):
    jpeg(tmp_path / "src/a.jpg")
    scan([tmp_path / "src"], tmp_path / "i.db")
    out = rapport(tmp_path / "i.db")
    assert out.returncode == 0, out.stderr
    for section in ("Par nature", "Médias déguisés", "Doublons exacts", "Meilleure source", "Dossiers suspects"):
        assert section in out.stdout


def test_N6_dates_nom_de_fichier():
    f = I.date_from_filename
    assert f("IMG-20200101-WA0001.jpg") == datetime(2020, 1, 1)
    assert f("PXL_20230714_153210123.jpg") is None or f("PXL_20230714_153210123.jpg").date() == datetime(2023, 7, 14).date()
    assert f("IMG_20230714_153210.jpg") == datetime(2023, 7, 14, 15, 32, 10)
    assert f("Screenshot_2023-07-14-15-32-10.png") == datetime(2023, 7, 14, 15, 32, 10)
    assert f("2023-07-14 15.32.10.jpg") == datetime(2023, 7, 14, 15, 32, 10)
    assert f("20190615_140000.jpg") == datetime(2019, 6, 15, 14, 0, 0)
    assert f("20201231235959999.jpg") == datetime(2020, 12, 31, 23, 59, 59)   # avec millisecondes


def test_N7_signatures_binaires(tmp_path):
    cases = {
        "a.heic": b"\0\0\0\x18ftypheic" + b"\0" * 100,
        "b.avif": b"\0\0\0\x1cftypavif" + b"\0" * 100,
        "c.cr3": b"\0\0\0\x18ftypcrx " + b"\0" * 100,
        "d.mov": b"\0\0\0\x14ftypqt  " + b"\0" * 100,
        "e.gif": b"GIF89a" + b"\0" * 100,
        "f.webp": b"RIFF\0\0\0\0WEBPVP8 " + b"\0" * 100,
        "g.avi": b"RIFF\0\0\0\0AVI LIST" + b"\0" * 100,
        "h.nef": b"MM\0*" + b"\0" * 100,
        "i.mts": (b"\x47" + b"\0" * 187) * 6,
        "j.m2ts": (b"\0\0\0\0\x47" + b"\0" * 187) * 6,
    }
    expect = {"a.heic": "heic", "b.avif": "avif", "c.cr3": "cr3", "d.mov": "mov", "e.gif": "gif",
              "f.webp": "webp", "g.avi": "avi", "h.nef": "tiff", "i.mts": "mpegts", "j.m2ts": "mpegts"}
    for n, data in cases.items():
        assert I.sniff(raw_bytes(str(tmp_path / n), data)) == expect[n], n
    assert I.classify_kind("h.nef", ".nef", "tiff") == "raw"
    assert I.classify_kind("a.heic", ".heic", "heic") == "photo"


# ============================================================================= ALTERNATIFS

@needs_exif
def test_A1_chemins_unicode_espaces_emoji(tmp_path):
    jpeg(tmp_path / "src/Vacances été 2022/Noël 🎄 chez Mémé/photo n°1.jpg",
         DateTimeOriginal="2022:12:25 10:00:00")
    scan([tmp_path / "src"], tmp_path / "i.db")
    row = rows(tmp_path / "i.db")["photo n°1.jpg"]
    assert row["exif_json"] and not row["exif_error"]


@needs_exif
@needs_ffmpeg
def test_A2_medias_deguises(tmp_path):
    jpeg(tmp_path / "src/cfg/img9.png")                       # JPEG nommé .png
    mp4(str(tmp_path / "src/cfg/mov.mp3"))                    # vidéo nommée .mp3
    jpeg(tmp_path / "src/cache/f_00012a")                     # sans extension
    scan([tmp_path / "src"], tmp_path / "i.db")
    rs = rows(tmp_path / "i.db")
    assert rs["img9.png"]["kind"] == "photo"
    assert rs["mov.mp3"]["kind"] == "video"
    assert rs["f_00012a"]["kind"] == "photo"
    out = rapport(tmp_path / "i.db").stdout
    assert "Médias déguisés (extension absente ou trompeuse) : 3" in out


@needs_exif
def test_A3_meme_image_metadonnees_modifiees(tmp_path):
    a = jpeg(tmp_path / "src/a.jpg", DateTimeOriginal="2019:06:15 14:00:00")
    b = tmp_path / "src/sauvegarde/a - Copie.jpg"
    os.makedirs(b.parent)
    shutil.copy(a, b)
    subprocess.run(["exiftool", "-q", "-overwrite_original", "-Rating=5", "-Orientation#=6", str(b)], check=True)
    scan([tmp_path / "src"], tmp_path / "i.db")
    rs = rows(tmp_path / "i.db")
    assert rs["a.jpg"]["sha256"] != rs["a - Copie.jpg"]["sha256"]
    ih = [json.loads(rs[n]["exif_json"]).get("ImageDataHash") for n in ("a.jpg", "a - Copie.jpg")]
    assert ih[0] and ih[0] == ih[1]
    assert "métadonnées modifiées : 1 groupes" in rapport(tmp_path / "i.db").stdout


@needs_exif
def test_A4_fusion_dates_entre_copies(tmp_path):
    # l'original a l'EXIF ; la copie WhatsApp n'a que la date dans le nom ; une 3e copie rien
    a = jpeg(tmp_path / "src/a.jpg")
    for n in ("IMG-20200101-WA0001.jpg", "zzz.jpg"):
        shutil.copy(a, tmp_path / "src" / n)
    scan([tmp_path / "src"], tmp_path / "i.db")
    src, dt, _, _ = best(tmp_path / "i.db", "a.jpg", "IMG-20200101-WA0001.jpg", "zzz.jpg")
    assert src == "nom_fichier" and dt == datetime(2020, 1, 1)


@needs_exif
def test_A5_fichier_modifie_retraite(tmp_path):
    p = jpeg(tmp_path / "src/a.jpg", DateTimeOriginal="2019:01:01 00:00:00")
    scan([tmp_path / "src"], tmp_path / "i.db")
    h1 = rows(tmp_path / "i.db")["a.jpg"]["sha256"]
    subprocess.run(["exiftool", "-q", "-overwrite_original", "-DateTimeOriginal=2021:02:02 00:00:00", p],
                   check=True)
    os.utime(p, (1_700_000_000, 1_700_000_000))
    scan([tmp_path / "src"], tmp_path / "i.db")
    r = rows(tmp_path / "i.db")["a.jpg"]
    assert r["sha256"] != h1
    assert "2021:02:02" in r["exif_json"]


@needs_exif
def test_A6_fichier_supprime_hors_rapport(tmp_path):
    jpeg(tmp_path / "src/a.jpg")
    p = jpeg(tmp_path / "src/b.jpg", color=(1, 2, 3))
    scan([tmp_path / "src"], tmp_path / "i.db")
    os.remove(p)
    scan([tmp_path / "src"], tmp_path / "i.db")
    out = rapport(tmp_path / "i.db").stdout
    assert "1 fichiers vus avant mais disparus" in out


@needs_exif
def test_A7_plusieurs_racines_en_plusieurs_runs(tmp_path):
    """Scanner D:\\ puis E:\\ séparément : le rapport doit couvrir LES DEUX disques."""
    jpeg(tmp_path / "D/a.jpg")
    jpeg(tmp_path / "E/b.jpg", color=(9, 9, 9))
    scan([tmp_path / "D"], tmp_path / "i.db")
    scan([tmp_path / "E"], tmp_path / "i.db")
    out = rapport(tmp_path / "i.db").stdout
    assert "2 fichiers" in out.splitlines()[0], out.splitlines()[0]
    assert "disparus" not in out.splitlines()[0]


def test_A8_thm_est_un_fichier_annexe():
    assert I.classify_kind("MVI_0001.THM", ".thm", "jpeg") == "sidecar"


@needs_exif
@needs_ffmpeg
def test_A9_audio_mp4_sans_piste_video(tmp_path):
    mp4(str(tmp_path / "src/memo vocal.m4a"), audio_only=True, brand=b"mp42")
    mp4(str(tmp_path / "src/enregistrement.mp4"), audio_only=True)
    scan([tmp_path / "src"], tmp_path / "i.db")
    rs = rows(tmp_path / "i.db")
    assert rs["memo vocal.m4a"]["kind"] == "audio"
    assert rs["enregistrement.mp4"]["kind"] == "audio"


def test_A10_timestamp_ms():
    assert I.date_from_filename("1594732800000.jpg").date() == datetime.fromtimestamp(1594732800).date()
    assert I.date_from_filename("received_1594732800000_x.jpeg") is not None


@needs_exif
def test_A11_dechets_et_dossiers_ignores(tmp_path):
    jpeg(tmp_path / "src/ok.jpg")
    raw_bytes(str(tmp_path / "src/._ok.jpg"), b"\0\x05\x16\x07" + b"\0" * 100)
    raw_bytes(str(tmp_path / "src/Thumbs.db"), b"\0" * 10)
    jpeg(tmp_path / "src/$RECYCLE.BIN/S-1-5/$R123.jpg")
    jpeg(tmp_path / "src/projet/.git/objects/x.jpg")
    jpeg(tmp_path / "src/@eaDir/ok.jpg/SYNOPHOTO_THUMB_XL.jpg")
    scan([tmp_path / "src"], tmp_path / "i.db")
    rs = rows(tmp_path / "i.db")
    assert rs["._ok.jpg"]["kind"] == "junk" and rs["Thumbs.db"]["kind"] == "junk"
    assert "$R123.jpg" not in rs and "x.jpg" not in rs and "SYNOPHOTO_THUMB_XL.jpg" not in rs


def test_A12_emplacement_relatif_a_la_racine():
    sep = os.sep
    assert I.location_hint(sep + os.path.join("AppData", "Local", "x", "a.jpg")) == "AppData / config"
    assert I.location_hint(sep + os.path.join("Photos", "2020", "a.jpg")) == ""
    assert I.location_hint(sep + os.path.join("Steam", "steamapps", "common", "a.png")) == "programme / jeu"
    assert I.location_hint(sep + os.path.join(".obscur", "a.png")) == "dossier caché"


@needs_exif
def test_A13_arborescence_tres_profonde(tmp_path):
    deep = tmp_path / "src" / os.path.join(*["d%02d" % i for i in range(40)])
    jpeg(deep / "fond.jpg")
    scan([tmp_path / "src"], tmp_path / "i.db")
    assert "fond.jpg" in rows(tmp_path / "i.db")


@POSIX
@needs_exif
def test_A14_boucle_de_liens_et_racines_imbriquees(tmp_path):
    jpeg(tmp_path / "src/sub/a.jpg")
    os.symlink(tmp_path / "src", tmp_path / "src/sub/boucle")
    r = scan([tmp_path / "src", tmp_path / "src/sub"], tmp_path / "i.db")
    assert r.returncode == 0
    c = sqlite3.connect(tmp_path / "i.db")
    assert c.execute("SELECT COUNT(*) FROM files WHERE name='a.jpg'").fetchone()[0] == 1


def test_A15_priorite_des_balises_exif_entre_copies():
    """DateTimeOriginal d'une copie doit primer sur CreateDate d'une autre, quel que soit l'ordre."""
    mk = lambda name, exif: {"name": name, "mtime": 1.6e9, "birthtime": None, "exif_json": json.dumps(exif)}
    c1 = mk("a.jpg", {"CreateDate": "2021:05:05 10:00:00"})                 # date de numérisation/édition
    c2 = mk("b.jpg", {"DateTimeOriginal": "2015:05:05 10:00:00"})
    src, dt, _, _ = I.best_date([c1, c2])
    assert src == "exif:DateTimeOriginal" and dt.year == 2015


def test_A16_sidecar_takeout():
    assert I.classify_kind("IMG_1234.jpg.json", ".json", "inconnu") == "sidecar"
    assert I.classify_kind("IMG_1234.jpg.supplemental-metadata.json", ".json", "inconnu") == "sidecar"
    assert I.classify_kind("config.json", ".json", "inconnu") == "autre"


@pytest.mark.parametrize("name", [
    "IMG_12345678.jpg", "1920x1080.png", "v20231301.jpg", "0612345678.jpg",
    "DSC_0042.JPG", "texture_256512.png", "1200x2010_0102.jpg", "202012312359599999.jpg", "19700101.jpg", "20991231.jpg",
])
def test_A17_pas_de_fausse_date_dans_le_nom(name):
    assert I.date_from_filename(name) is None, name


@needs_exif
def test_A18_base_dans_la_racine(tmp_path):
    jpeg(tmp_path / "src/a.jpg")
    raw_bytes(str(tmp_path / "src/inventaire.db.bak.jpg"), b"\xff\xd8\xff" + b"\0" * 50)
    scan([tmp_path / "src"], tmp_path / "src/inventaire.db")
    rs = rows(tmp_path / "src/inventaire.db")
    assert "inventaire.db" not in rs and "inventaire.db-wal" not in rs
    assert "inventaire.db.bak.jpg" in rs                     # un fichier au nom proche n'est PAS exclu


# ============================================================================= ERREURS

@POSIX
@needs_exif
def test_E1_fifo_ne_bloque_pas(tmp_path):
    jpeg(tmp_path / "src/a.jpg")
    os.mkfifo(tmp_path / "src/tube.jpg")
    r = scan([tmp_path / "src"], tmp_path / "i.db")       # timeout=300 dans scan() : un blocage = échec
    assert r.returncode == 0
    assert "a.jpg" in rows(tmp_path / "i.db")


@needs_exif
def test_E1b_fichier_illisible_journalise(tmp_path, monkeypatch):
    jpeg(tmp_path / "src/a.jpg")
    jpeg(tmp_path / "src/b.jpg", color=(5, 5, 5))
    real = I.hash_file

    def boom(p, *a, **k):
        if p.endswith("b.jpg"):
            raise PermissionError(13, "Accès refusé", p)
        return real(p, *a, **k)
    monkeypatch.setattr(I, "hash_file", boom)
    I.main_args(["scan", str(tmp_path / "src"), "--db", str(tmp_path / "i.db")])
    assert any(e[1] == "hash" and e[0].endswith("b.jpg") for e in errors(tmp_path / "i.db"))
    assert rows(tmp_path / "i.db")["a.jpg"]["sha256"]


@needs_exif
def test_E2_fichier_disparu_entre_deux_passes(tmp_path, monkeypatch):
    jpeg(tmp_path / "src/a.jpg")
    victim = jpeg(tmp_path / "src/b.jpg", color=(5, 5, 5))
    real_walk = I.walk

    def walk_then_delete(*a, **k):
        real_walk(*a, **k)
        os.remove(victim)
    monkeypatch.setattr(I, "walk", walk_then_delete)
    I.main_args(["scan", str(tmp_path / "src"), "--db", str(tmp_path / "i.db")])
    assert any(e[0].endswith("b.jpg") for e in errors(tmp_path / "i.db"))


@needs_exif
def test_E3_jpeg_tronque(tmp_path):
    p = jpeg(tmp_path / "src/ok.jpg", size=(800, 600), DateTimeOriginal="2019:06:15 14:00:00")
    data = open(p, "rb").read()
    raw_bytes(str(tmp_path / "src/tronque.jpg"), data[: len(data) // 3])
    r = scan([tmp_path / "src"], tmp_path / "i.db")
    assert r.returncode == 0
    assert rows(tmp_path / "i.db")["ok.jpg"]["exif_json"]


@needs_exif
def test_E4_fichier_vide(tmp_path):
    raw_bytes(str(tmp_path / "src/vide.jpg"), b"")
    scan([tmp_path / "src"], tmp_path / "i.db")
    assert rows(tmp_path / "i.db")["vide.jpg"]["kind"] == "corrompu?"


@pytest.mark.parametrize("v", ["0000:00:00 00:00:00", "1970:01:01 00:00:00", "2099:01:01 00:00:00",
                               "    :  :     :  :  ", "", None, 1234, "2023:02:30 10:00:00"])
def test_E5_dates_exif_absurdes(v):
    assert I.parse_exif_date(v) is None


@pytest.mark.parametrize("t", [-1e10, -1.0, 0, 1e13, float("nan")])
def test_E6_mtime_absurde_sans_plantage(t):
    row = {"name": "x.jpg", "mtime": t, "birthtime": None, "exif_json": None}
    I.date_candidates(row, {})          # ne doit pas lever


@POSIX
@needs_exif
def test_E7_nom_de_fichier_non_utf8(tmp_path):
    os.makedirs(tmp_path / "src")
    jpeg(tmp_path / "src/ok.jpg")
    bad = os.path.join(os.fsencode(tmp_path / "src"), b"caf\xe9.jpg")     # Latin-1 brut
    shutil.copy(tmp_path / "src/ok.jpg", bad)
    r = scan([tmp_path / "src"], tmp_path / "i.db")
    assert r.returncode == 0, r.stderr[-2000:]
    assert "ok.jpg" in rows(tmp_path / "i.db")
    assert errors(tmp_path / "i.db")                       # journalisé, pas avalé


def test_E8_exiftool_absent_echoue_avant_le_parcours(tmp_path):
    jpeg(tmp_path / "src/a.jpg")
    env = dict(os.environ, PATH=os.path.dirname(sys.executable))
    r = subprocess.run([sys.executable, TRIER, "scan", str(tmp_path / "src"),
                        "--db", str(tmp_path / "i.db")], capture_output=True, encoding="utf-8", errors="replace", env=env)
    assert r.returncode != 0 and "exiftool" in (r.stdout + r.stderr)
    assert "1/3" not in r.stdout                           # n'a pas commencé à travailler pour rien


def _fake_exiftool(tmp_path, body):
    d = tmp_path / "fakebin"
    d.mkdir()
    p = d / "exiftool"
    p.write_text("#!" + sys.executable + "\n" + textwrap.dedent(body))
    p.chmod(0o755)
    return str(d)


@POSIX
def test_E9_exiftool_plante(tmp_path, monkeypatch):
    jpeg(tmp_path / "src/a.jpg")
    fake = _fake_exiftool(tmp_path, """
        import sys
        if "-ver" in sys.argv: print("12.76"); sys.exit(0)
        for line in sys.stdin:
            if line.strip() == "-execute":
                sys.exit(3)
    """)
    monkeypatch.setenv("PATH", fake + os.pathsep + os.environ["PATH"])
    I.main_args(["scan", str(tmp_path / "src"), "--db", str(tmp_path / "i.db")])
    r = rows(tmp_path / "i.db")["a.jpg"]
    assert r["exif_error"] and not r["exif_json"]


@POSIX
def test_E10_exiftool_bloque(tmp_path, monkeypatch):
    jpeg(tmp_path / "src/a.jpg")
    fake = _fake_exiftool(tmp_path, """
        import sys, time
        if "-ver" in sys.argv: print("12.76"); sys.exit(0)
        for line in sys.stdin:
            if line.strip() == "-execute":
                time.sleep(3600)
    """)
    monkeypatch.setenv("PATH", fake + os.pathsep + os.environ["PATH"])
    monkeypatch.setattr(I, "EXIF_TIMEOUT", 3)
    t0 = datetime.now()
    I.main_args(["scan", str(tmp_path / "src"), "--db", str(tmp_path / "i.db")])
    assert (datetime.now() - t0).total_seconds() < 60
    assert rows(tmp_path / "i.db")["a.jpg"]["exif_error"]


def test_E11_rapport_sans_base(tmp_path):
    r = rapport(tmp_path / "nexiste_pas.db")
    assert r.returncode != 0 and "introuvable" in (r.stdout + r.stderr).lower()
    assert not (tmp_path / "nexiste_pas.db").exists()


def test_E12_racine_inexistante(tmp_path):
    r = scan([tmp_path / "nope"], tmp_path / "i.db")
    assert r.returncode != 0 and "introuvable" in (r.stdout + r.stderr).lower()


@needs_exif
def test_E13_nom_commencant_par_tiret(tmp_path):
    jpeg(tmp_path / "src/-n.jpg", DateTimeOriginal="2019:06:15 14:00:00")
    jpeg(tmp_path / "src/-execute", DateTimeOriginal="2019:06:15 14:00:00")
    scan([tmp_path / "src"], tmp_path / "i.db")
    rs = rows(tmp_path / "i.db")
    assert rs["-n.jpg"]["exif_json"] and rs["-execute"]["exif_json"]


def test_E14_racine_lecteur_windows():
    assert I.normalize_root("D:", nt=True) == "D:\\"
    assert I.normalize_root("d:", nt=True).lower() == "d:\\"          # Windows rend « D:\\ » si D: existe
    assert I.normalize_root("D:\\Photos\\", nt=True).rstrip("\\") .endswith("Photos")


def test_E15_fichier_onedrive_non_telecharge():
    st = SimpleNamespace(st_file_attributes=0x00400000, st_mode=stat.S_IFREG | 0o644)
    assert I.is_cloud_placeholder(st)
    st = SimpleNamespace(st_file_attributes=0x00001000, st_mode=stat.S_IFREG | 0o644)
    assert I.is_cloud_placeholder(st)
    st = SimpleNamespace(st_file_attributes=0x20, st_mode=stat.S_IFREG | 0o644)
    assert not I.is_cloud_placeholder(st)
    assert not I.is_cloud_placeholder(SimpleNamespace(st_mode=stat.S_IFREG))   # POSIX : pas d'attribut
    # retour terrain : 0x40000 seul = attributs étendus (EA) sur un fichier LOCAL, pas du cloud
    assert not I.is_cloud_placeholder(SimpleNamespace(st_file_attributes=0x00040000 | 0x20))
    assert I.is_cloud_placeholder(SimpleNamespace(st_file_attributes=0x00040000 | 0x400))


@needs_exif
def test_E16_interruption_puis_reprise(tmp_path, monkeypatch):
    for i in range(5):
        jpeg(tmp_path / f"src/{i}.jpg", color=(i, i, i), DateTimeOriginal="2019:06:15 14:00:00")
    monkeypatch.setattr(I, "exif_pass", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt))
    with pytest.raises(SystemExit) as ex:
        I.main_args(["scan", str(tmp_path / "src"), "--db", str(tmp_path / "i.db")])
    assert ex.value.code == 130
    monkeypatch.undo()
    r = scan([tmp_path / "src"], tmp_path / "i.db")
    assert r.returncode == 0
    assert all(x["exif_json"] for x in rows(tmp_path / "i.db").values())


@POSIX
@needs_exif
def test_E17_retour_ligne_dans_le_nom(tmp_path):
    jpeg(tmp_path / "src/ok.jpg", DateTimeOriginal="2019:06:15 14:00:00")
    shutil.copy(tmp_path / "src/ok.jpg", tmp_path / "src/a\nb.jpg")
    r = scan([tmp_path / "src"], tmp_path / "i.db")
    assert r.returncode == 0
    assert rows(tmp_path / "i.db")["ok.jpg"]["exif_json"]


# ============================================================================= issus de la relecture indépendante

def test_R1_mov_sans_atome_ftyp(tmp_path):
    p = raw_bytes(str(tmp_path / "vieux.mov"), b"\0\0\0\x08wide" + b"\0\0\x10\0mdat" + b"\0" * 200)
    assert I.sniff(p) == "mov"
    assert I.classify_kind("vieux.mov", ".mov", "mov") == "video"


@needs_exif
def test_R2_texte_commencant_par_G_pas_une_video(tmp_path):
    txt = b"G" + b"a" * 187 + b"G" + b"b" * 400
    raw_bytes(str(tmp_path / "src/notes.txt"), txt)
    raw_bytes(str(tmp_path / "src/notes.mts"), txt)          # même avec une extension vidéo
    scan([tmp_path / "src"], tmp_path / "i.db")
    rs = rows(tmp_path / "i.db")
    assert rs["notes.txt"]["kind"] == "autre"
    assert rs["notes.mts"]["kind"] == "corrompu?"


def test_R3_horloge_non_reglee_ne_bat_pas_le_nom():
    row = {"name": "IMG_20230714_153210.jpg", "mtime": 1.7e9, "birthtime": None,
           "exif_json": json.dumps({"DateTimeOriginal": "2004:01:01 00:00:00"})}
    src, dt, _, alerts = I.best_date([row])
    assert src == "nom_fichier" and dt == datetime(2023, 7, 14, 15, 32, 10)


def test_R3b_conflit_signale():
    row = {"name": "IMG_20230714_153210.jpg", "mtime": 1.7e9, "birthtime": None,
           "exif_json": json.dumps({"DateTimeOriginal": "2019:05:05 12:00:00"})}
    src, dt, _, alerts = I.best_date([row])
    assert src.startswith("exif") and any("≠" in a for a in alerts)


@pytest.mark.skipif(os.environ.get("TZ") != "Europe/Paris", reason="dépend du fuseau")
def test_R4_pixel_nom_en_utc():
    assert I.date_from_filename("PXL_20230731_233000123.jpg") == datetime(2023, 8, 1, 1, 30, 0)


def test_R5_millisecondes_dans_le_nom():
    assert I.date_from_filename("VID_20230714_153210123.mp4") == datetime(2023, 7, 14, 15, 32, 10)


def test_R6_creationdate_iphone_prioritaire():
    row = {"name": "IMG_0001.MOV", "mtime": 1.7e9, "birthtime": None,
           "exif_json": json.dumps({"CreateDate": "2023:08:01 01:30:00+02:00",
                                    "CreationDate": "2023:07:31 19:30:00-04:00"})}
    src, dt, _, _ = I.best_date([row])
    assert src == "exif:CreationDate" and dt == datetime(2023, 7, 31, 19, 30)


@POSIX
@needs_exif
def test_R7_lien_dur_pas_un_doublon(tmp_path):
    a = jpeg(tmp_path / "src/a.jpg")
    os.link(a, tmp_path / "src/lien_dur.jpg")
    scan([tmp_path / "src"], tmp_path / "i.db")
    out = rapport(tmp_path / "i.db").stdout
    assert "Doublons exacts : 0 groupes" in out
    assert any(e[1] == "alias" for e in errors(tmp_path / "i.db"))


@POSIX
@needs_exif
def test_R7b_racine_par_lien_symbolique(tmp_path):
    jpeg(tmp_path / "src/a.jpg")
    os.symlink(tmp_path / "src", tmp_path / "lien")
    scan([tmp_path / "src", tmp_path / "lien"], tmp_path / "i.db")
    assert "Doublons exacts : 0 groupes" in rapport(tmp_path / "i.db").stdout


@needs_exif
def test_R8_raw_inconnu_pas_une_photo(tmp_path):
    raw_bytes(str(tmp_path / "src/terrain.raw"), os.urandom(4096))
    scan([tmp_path / "src"], tmp_path / "i.db")
    assert rows(tmp_path / "i.db")["terrain.raw"]["kind"] == "corrompu?"


@needs_exif
def test_R9_lecture_impossible_retentee(tmp_path, monkeypatch):
    jpeg(tmp_path / "src/a.jpg")
    monkeypatch.setattr(I, "sniff", lambda p: None)
    I.main_args(["scan", str(tmp_path / "src"), "--db", str(tmp_path / "i.db")])
    assert any(e[1] == "lecture" for e in errors(tmp_path / "i.db"))
    monkeypatch.undo()
    I.main_args(["scan", str(tmp_path / "src"), "--db", str(tmp_path / "i.db")])
    assert rows(tmp_path / "i.db")["a.jpg"]["kind"] == "photo"


@needs_exif
def test_R10_echec_exif_retente(tmp_path, monkeypatch):
    jpeg(tmp_path / "src/a.jpg", DateTimeOriginal="2019:06:15 14:00:00")
    real = I.ExifTool.run
    monkeypatch.setattr(I.ExifTool, "run", lambda self, a, t: (_ for _ in ()).throw(TimeoutError("x")))
    I.main_args(["scan", str(tmp_path / "src"), "--db", str(tmp_path / "i.db")])
    assert rows(tmp_path / "i.db")["a.jpg"]["exif_error"]
    monkeypatch.setattr(I.ExifTool, "run", real)
    I.main_args(["scan", str(tmp_path / "src"), "--db", str(tmp_path / "i.db")])
    r = rows(tmp_path / "i.db")["a.jpg"]
    assert r["exif_json"] and not r["exif_error"]


def test_R11_racines_imbriquees_dedoublonnees():
    sep = os.sep
    a, b = sep + "x" + sep + "Photos", sep + "x" + sep + "Photos" + sep + "2020"
    assert I.dedupe_roots([b, a]) == [a]
    assert len(I.dedupe_roots([a, sep + "x" + sep + "Photos2"])) == 2


# ============================================================================= retours terrain (Windows)

class _BigInoStat:
    """Imite un os.stat_result Windows dont l'ID de fichier dépasse 2**63."""
    def __init__(self, st, ino):
        self._st, self.st_ino, self.st_dev = st, ino, 2**64 - 7
    def __getattr__(self, k):
        return getattr(self._st, k)


@needs_exif
def test_W1_id_de_fichier_windows_geant(tmp_path, monkeypatch):
    jpeg(tmp_path / "src/a.jpg")
    jpeg(tmp_path / "src/b.jpg", color=(1, 1, 1))
    real_stat = os.stat
    big = {"a.jpg": 2**64 - 1, "b.jpg": 2**64 - 2, "src": 2**127 + 5}

    def fake_stat(p, *a, **k):
        st = real_stat(p, *a, **k)
        name = os.path.basename(os.fspath(p))
        return _BigInoStat(st, big[name]) if name in big else st
    monkeypatch.setattr(I.os, "stat", fake_stat)
    I.main_args(["scan", str(tmp_path / "src"), "--db", str(tmp_path / "i.db")])
    monkeypatch.undo()
    rs = rows(tmp_path / "i.db")
    assert rs["a.jpg"]["ino"] != rs["b.jpg"]["ino"]         # pas de collision par perte de précision
    assert rs["a.jpg"]["sha256"] and rs["b.jpg"]["sha256"]
    assert not [e for e in errors(tmp_path / "i.db") if e[1] == "alias"]


@needs_exif
def test_W2_exception_imprevue_sur_un_fichier_non_fatale(tmp_path, monkeypatch):
    jpeg(tmp_path / "src/a.jpg")
    jpeg(tmp_path / "src/b.jpg", color=(1, 1, 1))
    real = I.sniff

    def sniff(p):
        if p.endswith("b.jpg"):
            raise ValueError("cas jamais vu")
        return real(p)
    monkeypatch.setattr(I, "sniff", sniff)
    I.main_args(["scan", str(tmp_path / "src"), "--db", str(tmp_path / "i.db")])
    assert rows(tmp_path / "i.db")["a.jpg"]["exif_json"]
    assert any("cas jamais vu" in e[2] for e in errors(tmp_path / "i.db"))


@needs_exif
def test_W3_rapport_detaille_les_fichiers_cloud(tmp_path, monkeypatch):
    jpeg(tmp_path / "src/OneDrive/vacances.jpg")
    jpeg(tmp_path / "src/local.jpg", color=(3, 3, 3))
    monkeypatch.setattr(I, "is_cloud_placeholder", lambda st: True)
    I.main_args(["scan", str(tmp_path / "src"), "--db", str(tmp_path / "i.db")])
    monkeypatch.undo()
    out = rapport(tmp_path / "i.db").stdout
    assert "2 fichiers en ligne uniquement" in out and ".jpg 2" in out and "OneDrive" in out


# ============================================================================= progression / exclusions

@needs_exif
def test_P1_progression_et_comptage(tmp_path):
    for i in range(30):
        jpeg(tmp_path / f"src/d{i % 3}/{i}.jpg", color=(i, i, i))
    raw_bytes(str(tmp_path / "src/notes.txt"), b"x")
    r = scan([tmp_path / "src"], tmp_path / "i.db")
    assert r.returncode == 0, r.stderr
    assert "comptage : 31 fichiers" in r.stdout
    assert "parcours : 31 / 31 fichiers 100.0 %" in r.stdout
    assert "exif : 30 / 30 médias 100.0 %" in r.stdout
    (ligne,) = [l for l in r.stdout.splitlines() if "empreintes : 30 / 30 médias" in l]
    assert "100.0 %" in ligne


@needs_exif
def test_P2_exclusion(tmp_path):
    jpeg(tmp_path / "src/Photos/a.jpg")
    jpeg(tmp_path / "src/Windows/System32/icone.jpg", color=(1, 1, 1))
    r = scan([tmp_path / "src"], tmp_path / "i.db", "--exclure", str(tmp_path / "src/Windows"))
    assert r.returncode == 0, r.stderr
    rs = rows(tmp_path / "i.db")
    assert "a.jpg" in rs and "icone.jpg" not in rs
    assert scan([tmp_path / "src"], tmp_path / "j.db", "--exclure", str(tmp_path / "nope")).returncode != 0


def test_P3_duree():
    assert I._duree(42) == "42 s" and I._duree(125) == "2 min 05" and I._duree(3725) == "1 h 02"


# ============================================================================= V : relecture Claude Code (nov. 2026)

def test_V1_rapport_sans_nom_de_photo_sauf_exemples(tmp_path):
    """Constat 7 : « rapport » n'affiche les noms de fichiers qu'avec --exemples (dossiers sinon)."""
    import shutil
    jpeg(tmp_path / "src" / "Vacances" / "Nom_Prive.jpg", DateTimeOriginal="2020:01:01 10:00:00")
    shutil.copy(tmp_path / "src" / "Vacances" / "Nom_Prive.jpg", tmp_path / "src" / "copie.jpg")
    assert scan([tmp_path / "src"], tmp_path / "i.db").returncode == 0
    r = rapport(tmp_path / "i.db")
    assert r.returncode == 0, r.stderr
    assert "Nom_Prive" not in r.stdout and "copie.jpg" not in r.stdout
    assert "Vacances" in r.stdout and "--exemples" in r.stdout              # le dossier, lui, est montré
    assert "Nom_Prive.jpg" in rapport(tmp_path / "i.db", "--exemples").stdout


def test_V2_chemin_relatif_jamais_d_erreur(monkeypatch):
    """Outil lancé depuis un autre lecteur (G:) que la racine scannée (C:), disque d'une source débranché :
    « plan » plantait (ValueError de os.path.relpath sous Windows)."""
    assert I.rel_racine("[disque débranché AAAA]" + os.sep + os.path.join("DCIM", "a.jpg"), "/x/E") == \
        os.path.join("DCIM", "a.jpg")

    def autre_lecteur(*a):
        raise ValueError("path is on mount 'G:', start on mount 'C:'")
    monkeypatch.setattr(I.os.path, "relpath", autre_lecteur)
    assert I.rel_racine(os.sep + os.path.join("AppData", "x.jpg"), "/ailleurs").endswith(os.path.join("AppData", "x.jpg"))
    assert I.location_hint(os.sep + I.rel_racine(os.sep + os.path.join("AppData", "Local", "x.jpg"), "/r")) == \
        "AppData / config"
