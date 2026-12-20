"""
Tests de classer.py (plan uniquement). TZ=Europe/Paris python -m pytest -q tests/test_classer.py
Les fichiers de test sont fabriqués puis inventoriés avec le vrai inventaire.py.
"""
import os
import sys
import csv
import json
import shutil
import sqlite3
import subprocess
from datetime import datetime

from collections import Counter
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
TRIER = os.path.join(BASE, "trier.py")
sys.path.insert(0, BASE)
from tri_photos import classer as C  # noqa: E402


def annuler_reel(argv, rep="ANNULER"):
    """annuler d'une copie RÉELLE : --oui ne suffit plus, la confirmation est tapée (simulée ici)."""
    from unittest import mock
    with mock.patch("builtins.input", lambda *a: rep):
        return C.main_args(argv)

pytestmark = pytest.mark.skipif(shutil.which("exiftool") is None, reason="exiftool absent")


def jpeg(path, color=(120, 80, 40), mtime=None, **exif):
    from PIL import Image
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if exif:                                  # nom ASCII pour exiftool (Windows), puis déplacé
        import tempfile
        with tempfile.TemporaryDirectory() as d:  # effacé même si exiftool échoue : pas de photo laissée dans Temp
            tmp = os.path.join(d, "x.jpg")
            Image.new("RGB", (32, 24), color).save(tmp, "JPEG")
            subprocess.run(["exiftool", "-q", "-overwrite_original", *[f"-{k}={v}" for k, v in exif.items()],
                            tmp], check=True)
            shutil.move(tmp, str(path))
    else:
        Image.new("RGB", (32, 24), color).save(path, "JPEG")
    if mtime:
        os.utime(path, (mtime, mtime))
    return str(path)


def png(path, color=(1, 2, 3, 255), mtime=None):
    from PIL import Image
    os.makedirs(os.path.dirname(path), exist_ok=True)
    Image.new("RGBA", (16, 16), color).save(path, "PNG")
    if mtime:
        os.utime(path, (mtime, mtime))
    return str(path)


def rules(tmp_path, racine="A_DEFINIR", extra=""):
    p = tmp_path / "regles.toml"
    p.write_text(f"""
[destination]
racine = '{racine}'
dossier = '{{annee}}\\{{annee}}-{{mois}}'
nom = '{{date}}_{{heure}}_{{nom}}'
[sources]
exclure_emplacements = ['cache navigateur/appli', 'dossier temporaire', 'AppData / config', 'programme / jeu', 'dossier caché']
exclure_dossiers = ['{tmp_path / "src" / "travail"}']
inclure_toujours = []
[categories]
captures = "Captures d'écran\\\\{{annee}}"
whatsapp = 'Photos\\{{base}}'
photos = 'Photos\\{{base}}'
videos = 'Photos\\{{base}}'
images = 'Images diverses\\{{annee}}'
stickers = 'ignorer'
audio = 'ignorer'
corbeille = 'ignorer'
[dates]
date_systeme_seule = 'À vérifier\\{{base}}'
desaccord_jours = 2
desaccord = 'À vérifier\\{{base}}'
heure_locale_videos_marques = ['GoPro', 'DJI']
[doublons]
meme_image_metadonnees_differentes = 'plus_recente'
{extra}
""", encoding="utf-8")
    return str(p)


def scan(tmp_path, *roots):
    db = str(tmp_path / "i.db")
    r = subprocess.run([sys.executable, TRIER, "scan", *map(str, roots), "--db", db],
                       capture_output=True, encoding="utf-8", errors="replace")
    assert r.returncode == 0, r.stderr
    return db


def plan(tmp_path, db, regles, capsys=None):
    C.main_args(["plan", "--db", db, "--regles", regles, "--csv", str(tmp_path / "plan.csv")])
    c = sqlite3.connect(db)
    try:                                      # refermée : sous Windows, une base ouverte bloque son dossier
        c.row_factory = sqlite3.Row
        return {os.path.basename(r["src"]): r for r in c.execute("SELECT * FROM plan")}
    finally:
        c.close()


def rel(row):
    return row["dest"].split("<racine>" + os.sep, 1)[-1] if row["dest"] else None


SEP = os.sep


# ============================================================================= nominal

def test_N1_photo_appareil(tmp_path):
    jpeg(tmp_path / "src/DCIM/IMG_0001.JPG", DateTimeOriginal="2019:06:15 14:00:00", Model="Pixel 7")
    db = scan(tmp_path, tmp_path / "src")
    p = plan(tmp_path, db, rules(tmp_path))["IMG_0001.JPG"]
    assert p["action"] == "copier" and p["categorie"] == "photos"
    assert rel(p) == SEP.join(["Photos", "2019", "2019-06", "2019-06-15_140000_IMG_0001.jpg"])


def test_N2_doublons_exacts_une_copie_gardee(tmp_path):
    a = jpeg(tmp_path / "src/A/x.jpg", DateTimeOriginal="2020:01:01 10:00:00")
    os.makedirs(tmp_path / "src/B")
    shutil.copy2(a, tmp_path / "src/B/Copie de x.jpg")
    db = scan(tmp_path, tmp_path / "src")
    ps = plan(tmp_path, db, rules(tmp_path))
    acts = sorted(p["action"] for p in ps.values())
    assert acts == ["copier", "doublon"]
    dup = next(p for p in ps.values() if p["action"] == "doublon")
    assert dup["garde"] and dup["raison"] == "doublon exact"


def test_N3_meme_image_metadonnees_modifiees(tmp_path):
    a = jpeg(tmp_path / "src/a.jpg", DateTimeOriginal="2019:06:15 14:00:00", mtime=1_600_000_000)
    b = tmp_path / "src/retouchee.jpg"
    shutil.copy(a, b)
    subprocess.run(["exiftool", "-q", "-overwrite_original", "-Rating=5", str(b)], check=True)
    os.utime(b, (1_700_000_000, 1_700_000_000))
    db = scan(tmp_path, tmp_path / "src")
    ps = plan(tmp_path, db, rules(tmp_path))
    assert ps["retouchee.jpg"]["action"] == "copier"                 # la plus récente
    assert ps["a.jpg"]["action"] == "doublon" and "métadonnées" in ps["a.jpg"]["raison"]


def test_N4_whatsapp_sans_extension(tmp_path):
    p = jpeg(tmp_path / "src/WhatsApp/Media/WhatsApp Images/x.jpg", color=(9, 9, 9))
    os.rename(p, tmp_path / "src/WhatsApp/Media/WhatsApp Images/IMG-20231229-WA0014")
    db = scan(tmp_path, tmp_path / "src")
    r = plan(tmp_path, db, rules(tmp_path))["IMG-20231229-WA0014"]
    assert r["categorie"] == "whatsapp" and r["date_source"] == "nom_fichier"
    assert rel(r) == SEP.join(["Photos", "2023", "2023-12", "2023-12-29_000000_IMG-20231229-WA0014.jpg"])


def test_N5_capture_ecran(tmp_path):
    png(tmp_path / "src/Pictures/Screenshots/Screenshot_20230714-153210.png")
    db = scan(tmp_path, tmp_path / "src")
    r = plan(tmp_path, db, rules(tmp_path))["Screenshot_20230714-153210.png"]
    assert r["categorie"] == "captures" and rel(r).startswith(SEP.join(["Captures d'écran", "2023"]) + SEP)


def test_N6_stickers_et_audio_ignores(tmp_path):
    from PIL import Image
    os.makedirs(tmp_path / "src/WhatsApp/Media/WhatsApp Stickers")
    Image.new("RGBA", (8, 8)).save(tmp_path / "src/WhatsApp/Media/WhatsApp Stickers/s.webp", "WEBP")
    (tmp_path / "src/memo.mp3").write_bytes(b"ID3" + b"\0" * 300)
    db = scan(tmp_path, tmp_path / "src")
    ps = plan(tmp_path, db, rules(tmp_path))
    assert ps["s.webp"]["action"] == "exclu" and "stickers" in ps["s.webp"]["raison"]
    assert ps["memo.mp3"]["action"] == "exclu" and "audio" in ps["memo.mp3"]["raison"]


def test_N7_date_systeme_seule_a_verifier(tmp_path):
    jpeg(tmp_path / "src/sans_date.jpg", mtime=1_600_000_000)
    db = scan(tmp_path, tmp_path / "src")
    r = plan(tmp_path, db, rules(tmp_path))["sans_date.jpg"]
    assert r["date_source"] == "systeme" and rel(r).startswith("À vérifier" + SEP)


def test_N8_desaccord_exif_nom(tmp_path):
    jpeg(tmp_path / "src/IMG_20230714_153210.jpg", DateTimeOriginal="2019:05:05 12:00:00")
    db = scan(tmp_path, tmp_path / "src")
    r = plan(tmp_path, db, rules(tmp_path))["IMG_20230714_153210.jpg"]
    assert rel(r).startswith("À vérifier" + SEP) and "EXIF ≠ nom" in r["alerte"]


def test_N9_exclusions_emplacement_et_dossier(tmp_path):
    jpeg(tmp_path / "src/AppData/Local/x/cache.jpg", color=(1, 1, 1))
    jpeg(tmp_path / "src/travail/projet.jpg", color=(2, 2, 2))
    db = scan(tmp_path, tmp_path / "src")
    ps = plan(tmp_path, db, rules(tmp_path))
    assert ps["cache.jpg"]["raison"] == "emplacement exclu : AppData / config"
    assert ps["projet.jpg"]["raison"] == "dossier exclu"


def test_N10_collisions_de_noms(tmp_path):
    jpeg(tmp_path / "src/A/IMG_1.jpg", color=(1, 0, 0), DateTimeOriginal="2020:02:02 10:00:00")
    jpeg(tmp_path / "src/B/img_1.JPG", color=(0, 1, 0), DateTimeOriginal="2020:02:02 10:00:00")
    db = scan(tmp_path, tmp_path / "src")
    ps = plan(tmp_path, db, rules(tmp_path))
    d = {rel(p) for p in ps.values()}
    assert len(d) == 2 and any(x.endswith(" (2).jpg") for x in d)


def test_N11_racine_definie_et_phototheque_exclue(tmp_path, capsys):
    jpeg(tmp_path / "src/a.jpg", DateTimeOriginal="2020:01:01 10:00:00")
    jpeg(tmp_path / "Phototheque/Photos/2020/2020-01/deja.jpg", color=(5, 5, 5), DateTimeOriginal="2020:01:01 10:00:00")
    db = scan(tmp_path, tmp_path / "src", tmp_path / "Phototheque")
    ps = plan(tmp_path, db, rules(tmp_path, racine=str(tmp_path / "Phototheque")))
    assert ps["a.jpg"]["dest"].startswith(str(tmp_path / "Phototheque"))
    assert ps["deja.jpg"]["action"] == "en_place"
    assert "Espace libre sur la destination" in capsys.readouterr().out


def test_N12_resume_sans_nom_de_fichier(tmp_path, capsys):
    jpeg(tmp_path / "src/Vacances secretes/IMG_PRIVE_42.jpg", DateTimeOriginal="2021:08:08 08:08:08")
    db = scan(tmp_path, tmp_path / "src")
    capsys.readouterr()
    plan(tmp_path, db, rules(tmp_path))
    out = capsys.readouterr().out
    assert "IMG_PRIVE_42" not in out and "Vacances secretes" not in out
    assert "racine non définie" in out


def test_N13_heure_locale_gopro():
    rl = C.Rules.__new__(C.Rules)
    rl.heure_locale_marques = ["gopro"]
    keeper = {"kind": "video", "exif_json": json.dumps({"Make": "GoPro"})}
    dt = datetime(2024, 1, 1, 0, 30)                          # converti à tort depuis 23:30 « UTC »
    fixed, note = C.fix_local_video_time(dt, "exif:CreateDate", keeper, rl)
    assert note and fixed == dt.astimezone(__import__("datetime").timezone.utc).replace(tzinfo=None)
    same, none = C.fix_local_video_time(dt, "exif:DateTimeOriginal", keeper, rl)
    assert same == dt and none is None


def test_N14_regles_invalides(tmp_path):
    bad = tmp_path / "r.toml"
    bad.write_text("[destination]\nracine = 'C:\\x\nnom = ", encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        C.Rules(str(bad))
    assert "Erreur dans" in str(e.value)


def test_N15_csv_excel(tmp_path):
    jpeg(tmp_path / "src/été/a.jpg", DateTimeOriginal="2020:01:01 10:00:00")
    db = scan(tmp_path, tmp_path / "src")
    plan(tmp_path, db, rules(tmp_path))
    raw = open(tmp_path / "plan.csv", "rb").read()
    assert raw.startswith(b"\xef\xbb\xbf")                    # BOM : Excel lit les accents
    rowsc = list(csv.reader(open(tmp_path / "plan.csv", encoding="utf-8-sig"), delimiter=";"))
    assert rowsc[0] == C.CSV_COLUMNS and len(rowsc) == 2 and "été" in rowsc[1][5]


def test_N16_relance_idempotente(tmp_path):
    jpeg(tmp_path / "src/a.jpg", DateTimeOriginal="2020:01:01 10:00:00")
    db = scan(tmp_path, tmp_path / "src")
    a = plan(tmp_path, db, rules(tmp_path))
    b = plan(tmp_path, db, rules(tmp_path))
    assert {k: tuple(v) for k, v in a.items()} == {k: tuple(v) for k, v in b.items()}


def test_N17_extension_trompeuse_corrigee(tmp_path):
    p = jpeg(tmp_path / "src/img9.jpg", DateTimeOriginal="2020:01:01 10:00:00")
    os.rename(p, tmp_path / "src/img9.png")
    db = scan(tmp_path, tmp_path / "src")
    r = plan(tmp_path, db, rules(tmp_path))["img9.png"]
    assert rel(r).endswith("_img9.jpg")


def test_N18_whatsapp_exif_ancienne_pas_un_desaccord(tmp_path):
    p = jpeg(tmp_path / "src/WhatsApp Images/x.jpg", DateTimeOriginal="2019:05:05 12:00:00")
    os.rename(p, tmp_path / "src/WhatsApp Images/IMG-20240101-WA0001.jpg")
    jpeg(tmp_path / "src/WhatsApp Images/IMG-20180101-WA0002.jpg", color=(7, 7, 7),
         DateTimeOriginal="2019:05:05 12:00:00")           # EXIF APRÈS la réception : incohérent
    db = scan(tmp_path, tmp_path / "src")
    ps = plan(tmp_path, db, rules(tmp_path))
    assert ps["IMG-20240101-WA0001.jpg"]["alerte"] == "" and rel(ps["IMG-20240101-WA0001.jpg"]).startswith("Photos")
    assert "EXIF ≠ nom" in ps["IMG-20180101-WA0002.jpg"]["alerte"]


def test_N19_non_classables_comptes(tmp_path, capsys, monkeypatch):
    jpeg(tmp_path / "src/a.jpg", DateTimeOriginal="2020:01:01 10:00:00")
    (tmp_path / "src/casse.jpg").write_bytes(b"pas une image")
    db = scan(tmp_path, tmp_path / "src")
    capsys.readouterr()
    plan(tmp_path, db, rules(tmp_path))
    out = capsys.readouterr().out
    assert "NON pris en compte par le plan" in out and "contenu illisible" in out


# ============================================================================= relecture hostile du plan

def _mp(tmp_path, name, base_jpg, video=b"\0\0\0\x18ftypmp42" + b"V" * 400_000):
    """Motion Photo : la même image JPEG + une vidéo ajoutée à la fin."""
    data = open(base_jpg, "rb").read() + video
    p = tmp_path / "src" / name
    os.makedirs(p.parent, exist_ok=True)
    p.write_bytes(data)
    return p


def test_H1_copie_en_corbeille_ne_vole_pas_la_place(tmp_path):
    a = jpeg(tmp_path / "src/Pictures/Ete/plage.jpg", DateTimeOriginal="2022:07:01 10:00:00", mtime=1_700_000_000)
    os.makedirs(tmp_path / "src/DCIM/Camera")
    shutil.copy2(a, tmp_path / "src/DCIM/Camera/.trashed-1700000000-PXL_1.jpg")
    os.utime(tmp_path / "src/DCIM/Camera/.trashed-1700000000-PXL_1.jpg", (1_600_000_000, 1_600_000_000))
    db = scan(tmp_path, tmp_path / "src")
    ps = plan(tmp_path, db, rules(tmp_path))
    assert ps["plage.jpg"]["action"] == "copier"
    assert ps[".trashed-1700000000-PXL_1.jpg"]["action"] == "doublon"


def test_H1b_sticker_identique_a_une_image_gardee(tmp_path):
    from PIL import Image
    os.makedirs(tmp_path / "src/Images/memes")
    Image.new("RGBA", (8, 8), (3, 3, 3, 255)).save(tmp_path / "src/Images/memes/chat.webp", "WEBP")
    os.makedirs(tmp_path / "src/WhatsApp/Media/WhatsApp Stickers")
    shutil.copy(tmp_path / "src/Images/memes/chat.webp", tmp_path / "src/WhatsApp/Media/WhatsApp Stickers/s.webp")
    db = scan(tmp_path, tmp_path / "src")
    ps = plan(tmp_path, db, rules(tmp_path))
    assert ps["chat.webp"]["action"] == "copier" and ps["s.webp"]["action"] == "doublon"


def test_H2_contenu_du_telephone_exclu_signale(tmp_path, capsys):
    from tri_photos import inventaire as I
    a = jpeg(tmp_path / "src/travail/unique.jpg", DateTimeOriginal="2022:07:01 10:00:00")
    db = scan(tmp_path, tmp_path / "src")
    c = I.open_db(db)
    sha = c.execute("SELECT sha256 FROM files WHERE name='unique.jpg'").fetchone()[0]
    c.execute("INSERT INTO runs (started, roots, finished) VALUES ('x', ?, 'y')", (json.dumps(["android://P/sdcard/DCIM"]),))
    run = c.execute("SELECT MAX(id) FROM runs").fetchone()[0]
    c.execute("""INSERT INTO files (path, root, dir, name, ext, size, mtime, magic, kind, sha256, seen_run)
                 VALUES ('android://P/sdcard/DCIM/u.jpg','android://P/sdcard/DCIM','d','u.jpg','.jpg',1,1,'telephone','photo',?,?)""",
              (sha, run))
    c.commit()
    capsys.readouterr()
    plan(tmp_path, db, rules(tmp_path))
    out = capsys.readouterr().out
    assert "contenu du téléphone exclu par un dossier/emplacement exclu" in out


def test_H3_motion_photo_pas_fusionnee_avec_la_photo_fixe(tmp_path):
    still = jpeg(tmp_path / "base/PXL_20230714_133210123.jpg", DateTimeOriginal="2023:07:14 15:32:10")
    os.makedirs(tmp_path / "src")
    shutil.copy2(still, tmp_path / "src/PXL_20230714_133210123.jpg")
    _mp(tmp_path, "PXL_20230714_133210123.MP.jpg", still)
    db = scan(tmp_path, tmp_path / "src")
    ps = plan(tmp_path, db, rules(tmp_path))
    assert ps["PXL_20230714_133210123.MP.jpg"]["action"] == "copier"
    assert ps["PXL_20230714_133210123.jpg"]["action"] == "copier"


def test_H3b_copie_sans_exif_ne_perd_pas_la_date(tmp_path):
    a = jpeg(tmp_path / "src/DCIM/IMG_0042.JPG", DateTimeOriginal="2019:06:15 14:00:00", mtime=1_560_000_000)
    b = tmp_path / "src/Desktop/partage.jpg"
    os.makedirs(b.parent)
    shutil.copy(a, b)
    subprocess.run(["exiftool", "-q", "-overwrite_original", "-all=", str(b)], check=True)
    os.utime(b, (1_700_000_000, 1_700_000_000))
    db = scan(tmp_path, tmp_path / "src")
    ps = plan(tmp_path, db, rules(tmp_path))
    kept = [p for p in ps.values() if p["action"] == "copier"]
    assert len(kept) == 1 and kept[0]["date"].startswith("2019-06-15") and kept[0]["src"].endswith("IMG_0042.JPG")


def test_H4_racine_contenant_les_sources_refusee(tmp_path):
    jpeg(tmp_path / "TriPhotos/Pixel/a.jpg", DateTimeOriginal="2020:01:01 10:00:00")
    db = scan(tmp_path, tmp_path / "TriPhotos/Pixel")
    with pytest.raises(SystemExit) as e:
        plan(tmp_path, db, rules(tmp_path, racine=str(tmp_path / "TriPhotos")))
    assert "contient un dossier scanné" in str(e.value)


def test_H5_relance_apres_application_pas_de_doublon_ni_collision(tmp_path):
    jpeg(tmp_path / "src/A/IMG_1.jpg", color=(1, 0, 0), DateTimeOriginal="2020:02:02 10:00:00")
    jpeg(tmp_path / "src/B/img_1.JPG", color=(0, 1, 0), DateTimeOriginal="2020:02:02 10:00:00")
    lib = tmp_path / "Phototheque"
    db = scan(tmp_path, tmp_path / "src")
    ps = plan(tmp_path, db, rules(tmp_path, racine=str(lib)))
    for p in ps.values():                                     # simule « appliquer »
        os.makedirs(os.path.dirname(p["dest"]), exist_ok=True)
        shutil.copy2(p["src"], p["dest"])
    os.remove(tmp_path / "src/A/IMG_1.jpg")                   # la source d'un fichier classé disparaît
    db = scan(tmp_path, tmp_path / "src", lib)
    ps2 = plan(tmp_path, db, rules(tmp_path, racine=str(lib)))
    assert not [p for p in ps2.values() if p["action"] == "copier"]
    assert ps2["img_1.JPG"]["action"] == "doublon" and ps2["img_1.JPG"]["raison"] == "déjà dans la photothèque"


def test_H6_horloge_remise_a_zero(tmp_path):
    jpeg(tmp_path / "src/DSCN0001.JPG", DateTimeOriginal="2000:01:01 00:05:12")
    jpeg(tmp_path / "src/DSCN0002.JPG", color=(4, 4, 4), DateTimeOriginal="2012:01:01 00:00:47")
    db = scan(tmp_path, tmp_path / "src")
    ps = plan(tmp_path, db, rules(tmp_path))
    for n in ("DSCN0001.JPG", "DSCN0002.JPG"):
        assert rel(ps[n]).startswith("À vérifier" + SEP), n


def test_H7_photo_unique_dans_un_emplacement_exclu_sauvee(tmp_path):
    jpeg(tmp_path / "src/AppData/Local/Packages/WhatsAppDesktop/transfers/IMG.jpg",
         DateTimeOriginal="2021:05:05 10:00:00", Model="Pixel 7")
    jpeg(tmp_path / "src/AppData/Local/Cache/icone.jpg", color=(8, 8, 8))
    db = scan(tmp_path, tmp_path / "src")
    ps = plan(tmp_path, db, rules(tmp_path))
    assert ps["IMG.jpg"]["action"] == "copier" and rel(ps["IMG.jpg"]).startswith("À vérifier" + SEP)
    assert ps["icone.jpg"]["action"] == "exclu"


@pytest.mark.parametrize("bad,msg", [
    ("[destination]\nracine = 'D:'\n", "chemin complet"),
    ("[sources]\nexclure_dossiers = [\"C:\\temp\"]\n", "caractère invisible"),
    ("[doublons]\nmeme_image_metadonnees_differentes = 'plus_recentes'\n", "inconnu"),
])
def test_H8_regles_validees(tmp_path, bad, msg):
    p = tmp_path / "r.toml"
    p.write_text(bad, encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        C.Rules(str(p))
    assert msg in str(e.value)


def test_H9_groupe_pas_converti_par_excel(tmp_path):
    jpeg(tmp_path / "src/a.jpg", DateTimeOriginal="2020:01:01 10:00:00")
    db = scan(tmp_path, tmp_path / "src")
    plan(tmp_path, db, rules(tmp_path))
    rowsc = list(csv.reader(open(tmp_path / "plan.csv", encoding="utf-8-sig"), delimiter=";"))
    assert rowsc[1][8].startswith("g-")


def test_H10_csv_ouvert_dans_excel(tmp_path, monkeypatch):
    jpeg(tmp_path / "src/a.jpg", DateTimeOriginal="2020:01:01 10:00:00")
    db = scan(tmp_path, tmp_path / "src")
    plan(tmp_path, db, rules(tmp_path))
    before = sqlite3.connect(db).execute("SELECT COUNT(*) FROM plan").fetchone()[0]
    real = os.replace
    monkeypatch.setattr(C.os, "replace", lambda a, b: (_ for _ in ()).throw(PermissionError("verrou")))
    jpeg(tmp_path / "src/b.jpg", color=(9, 9, 9), DateTimeOriginal="2020:01:01 10:00:00")
    db = scan(tmp_path, tmp_path / "src")
    with pytest.raises(SystemExit) as e:
        plan(tmp_path, db, rules(tmp_path))
    assert "ouvert dans Excel" in str(e.value)
    assert sqlite3.connect(db).execute("SELECT COUNT(*) FROM plan").fetchone()[0] == before


def test_H12_gopro_par_nom_de_fichier():
    rl = C.Rules.__new__(C.Rules)
    rl.heure_locale_marques, rl.heure_locale_noms = [], [__import__("re").compile(x, 2) for x in C.LOCAL_TIME_NAMES]
    keeper = {"kind": "video", "name": "GX010042.MP4", "exif_json": "{}"}
    _, note = C.fix_local_video_time(datetime(2024, 1, 1, 0, 30), "exif:CreateDate", keeper, rl)
    assert note


def test_D1_deplacer_puis_tout_reste_coherent(tmp_path, capsys):
    """Dossier de travail déplacé à la main : la base suit, rien n'est refait, le plan reste juste."""
    from tri_photos import inventaire as I
    jpeg(tmp_path / "old/TriPhotos/Pixel/DCIM/a.jpg", DateTimeOriginal="2020:01:01 10:00:00")
    jpeg(tmp_path / "old/TriPhotos/Pixel/DCIM/b.jpg", color=(5, 5, 5), DateTimeOriginal="2021:01:01 10:00:00")
    db = scan(tmp_path, tmp_path / "old/TriPhotos/Pixel")
    c = I.open_db(db)
    c.executescript(__import__("tri_photos.telephone", fromlist=["x"]).COPY_SCHEMA)
    c.execute("INSERT INTO android_copies2 VALUES ('android://X/sdcard/DCIM/a.jpg','v',?,'ok',NULL,NULL)",
              (str(tmp_path / "old/TriPhotos/Pixel/DCIM/a.jpg"),))
    c.commit()
    os.makedirs(tmp_path / "new/Perso")
    shutil.move(str(tmp_path / "old/TriPhotos"), str(tmp_path / "new/Perso/TriPhotos"))
    capsys.readouterr()
    I.main_args(["deplacer", "--ancien", str(tmp_path / "old/TriPhotos"),
                 "--nouveau", str(tmp_path / "new/Perso/TriPhotos"), "--db", db])
    assert "2 fichiers, 1 copies" in capsys.readouterr().out
    r = subprocess.run([sys.executable, TRIER, "scan",
                        str(tmp_path / "new/Perso/TriPhotos/Pixel"), "--db", db], capture_output=True, encoding="utf-8", errors="replace")
    assert "0 nouveaux/modifiés, 2 inchangés" in r.stdout, r.stdout
    ps = plan(tmp_path, db, rules(tmp_path, racine=str(tmp_path / "new/Perso/Phototheque")))
    assert len(ps) == 2 and all(p["action"] == "copier" for p in ps.values())
    assert all(p["src"].startswith(str(tmp_path / "new")) for p in ps.values())
    dest = sqlite3.connect(db).execute("SELECT dest FROM android_copies2").fetchone()[0]
    assert dest.startswith(str(tmp_path / "new/Perso/TriPhotos"))


def test_D2_deplacer_refuse_si_ancien_existe_encore(tmp_path):
    from tri_photos import inventaire as I
    jpeg(tmp_path / "old/a.jpg")
    db = scan(tmp_path, tmp_path / "old")
    os.makedirs(tmp_path / "new")
    with pytest.raises(SystemExit) as e:
        I.main_args(["deplacer", "--ancien", str(tmp_path / "old"), "--nouveau", str(tmp_path / "new"), "--db", db])
    assert "existe encore" in str(e.value)


# ============================================================================= appliquer / annuler

def _setup_lib(tmp_path):
    jpeg(tmp_path / "src/DCIM/IMG_A.jpg", DateTimeOriginal="2019:06:15 14:00:00", mtime=1_560_000_000)
    jpeg(tmp_path / "src/DCIM/IMG_B.jpg", color=(1, 1, 1), DateTimeOriginal="2021:03:03 10:00:00")
    jpeg(tmp_path / "src/DCIM/IMG_C.jpg", color=(2, 2, 2), DateTimeOriginal="2021:04:04 10:00:00")
    png(tmp_path / "src/Pictures/Screenshots/Screenshot_20220101-101010.png")
    shutil.copy(tmp_path / "src/DCIM/IMG_B.jpg", tmp_path / "src/copie_B.jpg")
    jpeg(tmp_path / "src/sans_date.jpg", color=(3, 3, 3), mtime=1_600_000_000)
    lib = tmp_path / "Phototheque"
    db = scan(tmp_path, tmp_path / "src")
    plan(tmp_path, db, rules(tmp_path, racine=str(lib)))
    return db, lib


def app(db, *extra):
    C.main_args(["appliquer", "--db", db, *extra])


def files_in(d):
    """Fichiers d'une photothèque, sans le dossier _TriPhotos (marqueur et registres de l'outil)."""
    return sorted(os.path.relpath(os.path.join(dp, f), d) for dp, _, fs in os.walk(d) for f in fs
                  if "_TriPhotos" not in os.path.relpath(dp, d).split(os.sep))


def test_P1_application_complete_verifiee(tmp_path, capsys):
    db, lib = _setup_lib(tmp_path)
    app(db)
    got = files_in(lib)
    assert len(got) == 5                                       # 6 fichiers - 1 doublon
    a = lib / "Photos" / "2019" / "2019-06" / "2019-06-15_140000_IMG_A.jpg"
    assert a.read_bytes() == open(tmp_path / "src/DCIM/IMG_A.jpg", "rb").read()
    assert int(os.path.getmtime(a)) == 1_560_000_000           # date d'origine conservée
    assert any(g.startswith("À vérifier") for g in got) and any(g.startswith("Captures") for g in got)
    assert not [g for g in got if g.endswith(".part~")]
    assert os.path.exists(tmp_path / "src/DCIM/IMG_A.jpg")     # source intacte
    out = capsys.readouterr().out
    assert "IMG_A" not in out                                  # résumé sans nom de fichier


def test_P2_relance_rien_a_refaire(tmp_path, capsys):
    db, lib = _setup_lib(tmp_path)
    app(db)
    capsys.readouterr()
    app(db)
    out = capsys.readouterr().out
    assert "5  deja_present" in out and "copie" not in out.split("terminée")[1].split("par dossier")[0].replace("copie :", "")


def test_P3_echantillon_et_racine_d_essai(tmp_path):
    db, lib = _setup_lib(tmp_path)
    essai = tmp_path / "Phototheque_essai"
    app(db, "--echantillon", "1", "--racine", str(essai))
    got = files_in(essai)
    assert not lib.exists()                                    # la vraie photothèque n'est pas touchée
    # 1 par (catégorie, année, à vérifier) : photos 2019, photos 2021, captures 2022, à vérifier
    assert len(got) == 4


def test_P4_annuler_ne_supprime_que_nos_fichiers(tmp_path):
    db, lib = _setup_lib(tmp_path)
    app(db)
    perso = lib / "Photos" / "mon_fichier.txt"
    perso.write_text("à moi")
    modif = lib / "Photos" / "2019" / "2019-06" / "2019-06-15_140000_IMG_A.jpg"
    modif.write_bytes(modif.read_bytes() + b"retouche")        # modifié par l'utilisateur après coup
    annuler_reel(["annuler", "--db", db, "--session", "1", "--oui"])
    left = files_in(lib)
    assert left == sorted([os.path.relpath(perso, lib), os.path.relpath(modif, lib)])
    assert os.path.exists(tmp_path / "src/DCIM/IMG_B.jpg")      # sources intactes


def test_P5_annuler_toutes_les_sessions_d_essai(tmp_path):
    db, lib = _setup_lib(tmp_path)
    essai = tmp_path / "essai"
    app(db, "--echantillon", "1", "--racine", str(essai))
    app(db, "--echantillon", "2", "--racine", str(essai))
    C.main_args(["annuler", "--db", db, "--toutes", "--oui"])
    assert not essai.exists() or files_in(essai) == []


def test_P5b_toutes_et_defaut_ne_touchent_jamais_une_copie_reelle(tmp_path, capsys):
    """Revue doc : « annuler --toutes » après un essai effaçait aussi la vraie photothèque."""
    db, lib = _setup_lib(tmp_path)
    app(db)                                                         # copie réelle (session 1)
    app(db, "--echantillon", "1", "--racine", str(tmp_path / "essai"))
    before = files_in(lib)
    C.main_args(["annuler", "--db", db, "--toutes", "--oui"])
    assert files_in(lib) == before and "copies réelles non touchées" in capsys.readouterr().out
    with pytest.raises(SystemExit) as e:
        C.main_args(["annuler", "--db", db, "--oui"])               # défaut = dernier ESSAI : il n'y en a plus
    assert "Aucun essai" in str(e.value) and files_in(lib) == before


def test_P5c_copie_reelle_exige_de_taper_ANNULER(tmp_path, monkeypatch):
    import builtins
    db, lib = _setup_lib(tmp_path)
    app(db)
    before = files_in(lib)
    monkeypatch.setattr(builtins, "input", lambda p="": "o")
    with pytest.raises(SystemExit):
        C.main_args(["annuler", "--db", db, "--session", "1"])
    assert files_in(lib) == before
    monkeypatch.setattr(builtins, "input", lambda p="": "ANNULER")
    C.main_args(["annuler", "--db", db, "--session", "1"])
    assert files_in(lib) == []


def test_P6_destination_occupee_jamais_ecrasee(tmp_path, capsys):
    db, lib = _setup_lib(tmp_path)
    dest = lib / "Photos" / "2019" / "2019-06" / "2019-06-15_140000_IMG_A.jpg"
    dest.parent.mkdir(parents=True)
    dest.write_bytes(b"un autre fichier")
    app(db)
    assert dest.read_bytes() == b"un autre fichier"
    assert "destination déjà occupée par un AUTRE fichier" in capsys.readouterr().out


def test_P7_source_modifiee_ou_disparue(tmp_path, capsys):
    db, lib = _setup_lib(tmp_path)
    with open(tmp_path / "src/DCIM/IMG_C.jpg", "ab") as f:
        f.write(b"x")
    os.remove(tmp_path / "src/sans_date.jpg")
    app(db)
    out = capsys.readouterr().out
    assert "source modifiée depuis le plan" in out and "source introuvable" in out


def test_P8_copie_corrompue_jamais_placee(tmp_path, capsys, monkeypatch):
    db, lib = _setup_lib(tmp_path)
    real = shutil.copy2

    def bad(src, dst, **k):
        real(src, dst, **k)
        if "IMG_A" in src:
            with open(dst, "r+b") as f:
                f.seek(10)
                f.write(b"\x00\x00\x00")
    monkeypatch.setattr(C.shutil, "copy2", bad)
    app(db)
    assert not (lib / "Photos" / "2019").exists() or not files_in(lib / "Photos" / "2019")
    assert not [f for f in files_in(lib) if f.endswith(".part~")]
    assert "copie différente de l'original" in capsys.readouterr().out


def test_P9_interruption_puis_reprise(tmp_path, monkeypatch):
    db, lib = _setup_lib(tmp_path)
    real, n = shutil.copy2, []

    def flaky(src, dst, **k):
        n.append(1)
        if len(n) == 3:
            raise KeyboardInterrupt
        return real(src, dst, **k)
    monkeypatch.setattr(C.shutil, "copy2", flaky)
    with pytest.raises(SystemExit) as e:
        app(db)
    assert e.value.code == 130 and not [f for f in files_in(lib) if f.endswith(".part~")]
    monkeypatch.setattr(C.shutil, "copy2", real)
    app(db)
    assert len(files_in(lib)) == 5


def test_P10_refus_racine_non_definie_et_plan_perime(tmp_path):
    jpeg(tmp_path / "src/a.jpg", DateTimeOriginal="2020:01:01 10:00:00")
    db = scan(tmp_path, tmp_path / "src")
    plan(tmp_path, db, rules(tmp_path))                        # racine A_DEFINIR
    with pytest.raises(SystemExit) as e:
        app(db)
    assert "racine n'est pas définie" in str(e.value)
    plan(tmp_path, db, rules(tmp_path, racine=str(tmp_path / "lib")))
    import time
    time.sleep(1.1)
    scan(tmp_path, tmp_path / "src")                           # scan APRÈS le plan
    with pytest.raises(SystemExit) as e:
        app(db)
    assert "APRÈS le plan" in str(e.value)
    app(db, "--forcer")
    assert files_in(tmp_path / "lib")


def test_P11_par_annee(tmp_path):
    db, lib = _setup_lib(tmp_path)
    app(db, "--annee", "2021")
    got = files_in(lib)
    assert got and all("2021" in g for g in got)


# ============================================================================= appliquer : matrice N / A / E + relecture

def test_AN1_essai_puis_reel_puis_annuler_essai(tmp_path):
    """Nominal : essai dans un dossier à part, annulé ; puis application réelle intacte."""
    db, lib = _setup_lib(tmp_path)
    essai = tmp_path / "essai"
    app(db, "--echantillon", "1", "--racine", str(essai))
    app(db)
    annuler_reel(["annuler", "--db", db, "--session", "1", "--oui"])
    assert not essai.exists() or files_in(essai) == []
    assert len(files_in(lib)) == 5


def test_AA1_echantillon_sans_racine_refuse(tmp_path):
    db, lib = _setup_lib(tmp_path)
    with pytest.raises(SystemExit) as e:
        app(db, "--echantillon", "1")
    assert "racine d'ESSAI" in str(e.value) and not lib.exists()


def test_AA2_racine_essai_dans_la_vraie_refusee(tmp_path):
    db, lib = _setup_lib(tmp_path)
    with pytest.raises(SystemExit) as e:
        app(db, "--echantillon", "1", "--racine", str(lib / "essai"))
    assert "À CÔTÉ" in str(e.value)


def test_AA3_annuler_ne_casse_pas_une_session_qui_en_depend(tmp_path):
    db, lib = _setup_lib(tmp_path)
    app(db)                                 # session 1 : copie tout
    app(db)                                 # session 2 : tout « déjà présent »
    annuler_reel(["annuler", "--db", db, "--session", "1", "--oui"])
    assert len(files_in(lib)) == 5          # la session 2 compte dessus : rien supprimé
    annuler_reel(["annuler", "--db", db, "--session", "2", "--oui"])
    assert files_in(lib) == []              # propriété transmise : la 2 peut tout défaire


def test_AA4_reprise_meme_session_et_annulation_complete(tmp_path, monkeypatch, capsys):
    db, lib = _setup_lib(tmp_path)
    real, n = shutil.copy2, []

    def flaky(src, dst, **k):
        n.append(1)
        if len(n) == 3:
            raise KeyboardInterrupt
        return real(src, dst, **k)
    monkeypatch.setattr(C.shutil, "copy2", flaky)
    with pytest.raises(SystemExit):
        app(db)
    monkeypatch.setattr(C.shutil, "copy2", real)
    capsys.readouterr()
    app(db)
    assert "Reprise de la session 1" in capsys.readouterr().out
    annuler_reel(["annuler", "--db", db, "--session", "1", "--oui"])
    assert files_in(lib) == []


@pytest.mark.parametrize("old", ["{t}/lib//", "{t}/lib/./", "{t}/./lib", "{t}/lib"])
def test_AA5_remap_ne_sort_jamais_de_la_racine(tmp_path, old):
    old = old.format(t=tmp_path)
    dest = os.path.join(old, "Photos", "2020", "a.jpg")
    out = C.remap(dest, old, str(tmp_path / "essai"))
    assert out == os.path.join(str(tmp_path / "essai"), "Photos", "2020", "a.jpg")
    with pytest.raises(ValueError):
        C.remap(str(tmp_path / "ailleurs" / "a.jpg"), str(tmp_path / "lib"), str(tmp_path / "essai"))


def test_AA6_espace_ne_compte_que_le_reste_a_copier(tmp_path, monkeypatch, capsys):
    db, lib = _setup_lib(tmp_path)
    app(db)
    from collections import namedtuple
    U = namedtuple("U", "total used free")
    monkeypatch.setattr(C.shutil, "disk_usage", lambda p: U(1, 1, 2 * 2**30 + 10))
    capsys.readouterr()
    app(db)                                 # tout est déjà là : 0 à copier, pas de refus
    assert "dont 0.0 o à copier" in capsys.readouterr().out


def test_AA7_reprise_sans_relire_ce_qui_est_deja_verifie(tmp_path, monkeypatch):
    db, lib = _setup_lib(tmp_path)
    app(db)
    calls = []
    real = C.sha_file
    monkeypatch.setattr(C, "sha_file", lambda p: calls.append(p) or real(p))
    app(db)
    assert calls == []


def test_AA8_sans_empreinte_verification_par_contenu(tmp_path, capsys):
    jpeg(tmp_path / "src/a.jpg", DateTimeOriginal="2020:01:01 10:00:00")
    lib = tmp_path / "lib"
    db = str(tmp_path / "i.db")
    r = subprocess.run([sys.executable, TRIER, "scan", str(tmp_path / "src"),
                        "--db", db, "--no-hash"], capture_output=True, encoding="utf-8", errors="replace")
    assert r.returncode == 0
    ps = plan(tmp_path, db, rules(tmp_path, racine=str(lib)))
    dest = ps["a.jpg"]["dest"]
    os.makedirs(os.path.dirname(dest))
    size = os.path.getsize(tmp_path / "src/a.jpg")
    open(dest, "wb").write(b"z" * size)                   # même taille, autre contenu
    capsys.readouterr()
    app(db)
    assert "occupée par un AUTRE fichier" in capsys.readouterr().out
    assert open(dest, "rb").read() == b"z" * size


def test_AE1_erreur_imprevue_sur_un_fichier_non_fatale_et_sans_chemin(tmp_path, monkeypatch, capsys):
    db, lib = _setup_lib(tmp_path)
    real = shutil.copy2

    def boom(src, dst, **k):
        if "_B" in os.path.basename(src):                   # IMG_B ou sa copie (celle qui est gardée)
            raise PermissionError(13, "Accès refusé", src)
        return real(src, dst, **k)
    monkeypatch.setattr(C.shutil, "copy2", boom)
    capsys.readouterr()
    app(db)
    out = capsys.readouterr().out
    body = out.split("=== Session")[1].split("Pour défaire")[0]
    assert "PermissionError" in body and "_B" not in body and str(tmp_path) not in body
    assert len(files_in(lib)) == 4


def test_AE2_nettoyage_temporaire_qui_echoue_non_fatal(tmp_path, monkeypatch):
    db, lib = _setup_lib(tmp_path)
    real_copy, real_remove = shutil.copy2, os.remove

    def bad_copy(src, dst, **k):
        real_copy(src, dst, **k)
        if "IMG_A" in src:
            open(dst, "ab").write(b"corrompu")
    monkeypatch.setattr(C.shutil, "copy2", bad_copy)
    monkeypatch.setattr(C.os, "remove", lambda p: (_ for _ in ()).throw(PermissionError(13, "verrou")) if p.endswith(C.PART) else real_remove(p))
    app(db)                                 # ne plante pas
    assert len([f for f in files_in(lib) if not f.endswith(C.PART)]) == 4


def test_AE3_arret_brutal_temporaire_nettoye_a_la_reprise(tmp_path):
    db, lib = _setup_lib(tmp_path)
    app(db, "--annee", "2019")
    c = sqlite3.connect(db)
    dest = c.execute("SELECT dest FROM plan WHERE date LIKE '2021%' LIMIT 1").fetchone()[0]
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    open(dest + C.PART, "wb").write(b"moitie")             # simule une coupure pendant la copie
    c.execute("INSERT INTO journal VALUES (1, 'x', ?, NULL, 1, NULL, 'en_cours', NULL, 'x')", (dest,))
    c.commit()
    app(db)
    assert not os.path.exists(dest + C.PART) and os.path.exists(dest)


def test_AE4_fichier_lecture_seule_annulable(tmp_path):
    db, lib = _setup_lib(tmp_path)
    app(db)
    for f in files_in(lib):
        os.chmod(lib / f, 0o444)
    annuler_reel(["annuler", "--db", db, "--session", "1", "--oui"])
    assert files_in(lib) == []


def test_AE5_suppression_qui_echoue_session_reste_annulable(tmp_path, monkeypatch):
    db, lib = _setup_lib(tmp_path)
    app(db)
    real = os.remove
    monkeypatch.setattr(C.os, "remove", lambda p: (_ for _ in ()).throw(PermissionError(13, "verrou")))
    annuler_reel(["annuler", "--db", db, "--session", "1", "--oui"])
    assert len(files_in(lib)) == 5
    monkeypatch.setattr(C.os, "remove", real)
    annuler_reel(["annuler", "--db", db, "--session", "1", "--oui"])            # retentable
    assert files_in(lib) == []


def test_AE6_deux_applications_simultanees_refusees(tmp_path):
    db, lib = _setup_lib(tmp_path)
    os.makedirs(lib)
    (lib / C.LOCK).write_text("123")
    with pytest.raises(SystemExit) as e:
        app(db)
    assert "Une autre application" in str(e.value)


def test_AE7_jamais_d_ecrasement_au_dernier_moment(tmp_path, monkeypatch):
    db, lib = _setup_lib(tmp_path)
    real = C._place

    def race(tmp, dest):
        if "IMG_A" in dest:
            open(dest, "wb").write(b"apparu entre-temps")
        return real(tmp, dest)
    monkeypatch.setattr(C, "_place", race)
    app(db)
    d = [f for f in files_in(lib) if "IMG_A" in f][0]
    assert open(lib / d, "rb").read() == b"apparu entre-temps"


def test_AE8_plan_fait_pendant_un_scan_detecte(tmp_path):
    db, lib = _setup_lib(tmp_path)
    c = sqlite3.connect(db)
    c.execute("UPDATE runs SET finished='2999-01-01T00:00:00' WHERE id=(SELECT MAX(id) FROM runs)")
    c.commit()
    with pytest.raises(SystemExit) as e:
        app(db)
    assert "APRÈS le plan" in str(e.value)


def test_H2b_copie_du_telephone_exclue_par_les_regles_pas_un_orphelin(tmp_path, capsys):
    """Ex. vignettes RetroArch copiées du téléphone puis exclues (cache) : choix, pas perte."""
    from tri_photos import inventaire as I
    from tri_photos import telephone as A
    jpeg(tmp_path / "Pixel/P_X/sdcard/RetroArch/thumbnails/jeu.jpg", DateTimeOriginal="2022:07:01 10:00:00")
    db = scan(tmp_path, tmp_path / "Pixel")
    c = I.open_db(db)
    sha = c.execute("SELECT sha256 FROM files WHERE name='jeu.jpg'").fetchone()[0]
    c.execute("INSERT INTO runs (started, roots, finished) VALUES ('x', ?, 'y')", (json.dumps(["android://P/sdcard/RetroArch"]),))
    run = c.execute("SELECT MAX(id) FROM runs").fetchone()[0]
    c.execute("""INSERT INTO files (path, root, dir, name, ext, size, mtime, magic, kind, sha256, seen_run)
                 VALUES ('android://P/sdcard/RetroArch/thumbnails/jeu.jpg','android://P/sdcard/RetroArch','d','jeu.jpg','.jpg',1,1,'telephone','photo',?,?)""",
              (sha, run))
    c.executescript(A.COPY_SCHEMA)
    c.execute("INSERT INTO android_copies2 VALUES ('android://P/sdcard/RetroArch/thumbnails/jeu.jpg', ?, ?, 'ok', NULL, NULL)",
              (sha, str(tmp_path / "Pixel/P_X/sdcard/RetroArch/thumbnails/jeu.jpg")))
    c.commit()
    capsys.readouterr()
    ps = plan(tmp_path, db, rules(tmp_path))
    assert ps["jeu.jpg"]["action"] == "exclu"
    assert "exclu par un dossier/emplacement exclu" not in capsys.readouterr().out


# ============================================================================= retours de l'essai réel

def test_T1_stickers_dans_un_dossier_au_nom_different(tmp_path):
    from PIL import Image
    d = tmp_path / "src/Pixel/P/sdcard/Android/media/com.whatsapp/WhatsApp/Media/WhatsApp Backup Excluded Stickers"
    os.makedirs(d)
    Image.new("RGBA", (8, 8), (5, 5, 5, 255)).save(d / "a1b2c3.webp", "WEBP")
    db = scan(tmp_path, tmp_path / "src")
    r = plan(tmp_path, db, rules(tmp_path))["a1b2c3.webp"]
    assert r["categorie"] == "stickers"


def _rules_stickers_images(tmp_path, extra=""):
    p = rules(tmp_path, extra=extra)
    txt = open(p, encoding="utf-8").read().replace("stickers = 'ignorer'", "stickers = 'Images diverses\\\\{annee}'")
    open(p, "w", encoding="utf-8").write(txt)
    return p


def test_T1b_stickers_vont_dans_images_diverses_meme_sans_date(tmp_path):
    from PIL import Image
    d = tmp_path / "src/Pixel/P/sdcard/Android/media/com.whatsapp/WhatsApp/Media/WhatsApp Backup Excluded Stickers"
    os.makedirs(d)
    Image.new("RGBA", (8, 8), (6, 6, 6, 255)).save(d / "x.webp", "WEBP")
    db = scan(tmp_path, tmp_path / "src")
    r = plan(tmp_path, db, _rules_stickers_images(tmp_path))["x.webp"]
    assert rel(r).startswith("Images diverses" + SEP)


def test_T2_date_du_telephone_pour_les_recus_sans_date(tmp_path):
    jpeg(tmp_path / "src/Pixel/P/sdcard/Pictures/Messenger/recu.jpg", color=(7, 7, 7), mtime=1_650_000_000)
    jpeg(tmp_path / "src/PC/Bureau/copie.jpg", color=(8, 8, 8), mtime=1_650_000_000)
    db = scan(tmp_path, tmp_path / "src")
    ps = plan(tmp_path, db, rules(tmp_path))
    assert ps["recu.jpg"]["date_source"] == "telephone" and rel(ps["recu.jpg"]).startswith("Photos" + SEP)
    assert ps["copie.jpg"]["date_source"] == "systeme" and rel(ps["copie.jpg"]).startswith("À vérifier" + SEP)


def test_T2b_date_du_telephone_desactivable(tmp_path):
    jpeg(tmp_path / "src/Pixel/P/sdcard/Pictures/Messenger/recu.jpg", color=(7, 7, 7), mtime=1_650_000_000)
    db = scan(tmp_path, tmp_path / "src")
    p = rules(tmp_path)
    txt = open(p, encoding="utf-8").read().replace("desaccord_jours = 2", "desaccord_jours = 2\ndate_telephone_fiable = false")
    open(p, "w", encoding="utf-8").write(txt)
    r = plan(tmp_path, db, p)["recu.jpg"]
    assert rel(r).startswith("À vérifier" + SEP)


def test_T3_categorie_forcee_par_dossier(tmp_path):
    jpeg(tmp_path / "src/Pixel/P/sdcard/Pictures/100PINT/Pins/pin.jpg", color=(9, 9, 9),
         DateTimeOriginal="2021:01:01 10:00:00")
    jpeg(tmp_path / "src/Pixel/P/sdcard/DCIM/Camera/PXL_20210101_100000000.jpg", color=(1, 9, 9),
         DateTimeOriginal="2021:01:01 10:00:00")
    db = scan(tmp_path, tmp_path / "src")
    ps = plan(tmp_path, db, rules(tmp_path, extra="[categories_par_dossier]\n'100PINT' = 'images'\n"))
    assert ps["pin.jpg"]["categorie"] == "images" and rel(ps["pin.jpg"]).startswith("Images diverses" + SEP)
    assert ps["PXL_20210101_100000000.jpg"]["categorie"] == "photos"


def test_T3b_categorie_forcee_inconnue_refusee(tmp_path):
    p = rules(tmp_path, extra="[categories_par_dossier]\n'100PINT' = 'imagess'\n")
    with pytest.raises(SystemExit) as e:
        C.Rules(p)
    assert "catégorie inconnue" in str(e.value)


# ============================================================================= faux « absent du PC » (retour du plan réel)

def _phone_with_copy(tmp_path, pc_file, kind, copied=True, dest_exists=True, sha=None):
    """Téléphone dont le contenu a été copié vers pc_file (scanné) ; renvoie la base."""
    from tri_photos import inventaire as I
    from tri_photos import telephone as A
    import hashlib
    sha = sha or hashlib.sha256(open(pc_file, "rb").read()).hexdigest()     # même contenu que le téléphone
    db = scan(tmp_path, tmp_path / "Pixel")
    c = I.open_db(db)
    c.execute("INSERT INTO runs (started, roots, finished) VALUES ('x', ?, 'y')", (json.dumps(["android://P/sdcard/X"]),))
    run = c.execute("SELECT MAX(id) FROM runs").fetchone()[0]
    src = "android://P/sdcard/X/" + os.path.basename(pc_file)
    c.execute("""INSERT INTO files (path, root, dir, name, ext, size, mtime, magic, kind, sha256, seen_run)
                 VALUES (?, 'android://P/sdcard/X','d',?,'.x',1,1,'telephone',?,?,?)""",
              (src, os.path.basename(pc_file), kind, sha, run))
    c.executescript(A.COPY_SCHEMA)
    if copied:
        c.execute("INSERT INTO android_copies2 VALUES (?, ?, ?, 'ok', NULL, NULL)", (src, sha, str(pc_file)))
    c.commit()
    if not dest_exists:
        os.remove(pc_file)
        db = scan(tmp_path, tmp_path / "Pixel")
    return db


def test_O1_sticker_anime_copie_illisible_pas_absent(tmp_path, capsys):
    """N : image du téléphone copiée, reconnue illisible sur le PC -> signalée « illisible », pas « absente »."""
    f = tmp_path / "Pixel/P_X/anime.webp"
    os.makedirs(f.parent); f.write_bytes(b"RIFF\0\0\0\0WEBPVP8X tronque")
    db = _phone_with_copy(tmp_path, f, "image")
    capsys.readouterr(); plan(tmp_path, db, rules(tmp_path))
    assert "absent du PC" not in capsys.readouterr().out


def test_O2_audio_copie_pas_absent(tmp_path, capsys):
    """A : note vocale copiée (pas d'empreinte côté PC pour l'audio) -> pas « absente »."""
    f = tmp_path / "Pixel/P_X/note.opus"
    os.makedirs(f.parent); f.write_bytes(b"OggS\0" + b"\0" * 60 + b"OpusHead")
    db = _phone_with_copy(tmp_path, f, "audio")
    capsys.readouterr(); plan(tmp_path, db, rules(tmp_path))
    assert "absent du PC" not in capsys.readouterr().out


def test_O3_copie_supprimee_du_pc_reste_absente(tmp_path, capsys):
    """E : la copie a été supprimée du PC depuis -> toujours signalée absente."""
    f = tmp_path / "Pixel/P_X/anime.webp"
    os.makedirs(f.parent); f.write_bytes(b"RIFF\0\0\0\0WEBPVP8X tronque")
    jpeg(tmp_path / "Pixel/autre.jpg", DateTimeOriginal="2022:07:01 10:00:00")
    db = _phone_with_copy(tmp_path, f, "image", dest_exists=False)
    capsys.readouterr(); plan(tmp_path, db, rules(tmp_path))
    assert "absent du PC" in capsys.readouterr().out


def test_O4_jamais_copie_reste_absent(tmp_path, capsys):
    """E : contenu jamais copié -> signalé absent."""
    f = tmp_path / "Pixel/P_X/anime.webp"
    os.makedirs(f.parent); f.write_bytes(b"RIFF\0\0\0\0WEBPVP8X tronque")
    db = _phone_with_copy(tmp_path, f, "image", copied=False, sha="e" * 64)   # contenu nulle part sur le PC
    capsys.readouterr(); plan(tmp_path, db, rules(tmp_path))
    assert "absent du PC" in capsys.readouterr().out


def test_O5_copie_modifiee_sur_le_pc_reste_absente(tmp_path, capsys):
    """E (hostile) : la copie existe encore mais son contenu a changé -> l'original n'est plus nulle part."""
    from tri_photos import inventaire as I
    f = tmp_path / "Pixel/P_X/photo.jpg"
    jpeg(f, DateTimeOriginal="2022:07:01 10:00:00")
    db = _phone_with_copy(tmp_path, f, "photo", sha="f" * 64)     # contenu du téléphone ≠ copie actuelle
    capsys.readouterr(); plan(tmp_path, db, rules(tmp_path))
    assert "absent du PC" in capsys.readouterr().out


def test_C1_categories_par_defaut_dossiers_numerotes(tmp_path):
    """N : sans [categories] dans les règles, les grands dossiers sont numérotés (ordre dans l'Explorateur)."""
    p = tmp_path / "r.toml"
    p.write_text(f"[destination]\nracine = '{tmp_path / 'Ph'}'\n", encoding="utf-8")
    r = C.Rules(str(p))
    assert r.categories["photos"].startswith("1 Photos et vidéos") and r.categories["videos"] == r.categories["photos"]
    assert r.categories["captures"].startswith("2 Captures d'écran")
    assert r.categories["images"].startswith("3 Images diverses")
    assert r.date_systeme_seule.startswith("9 À vérifier") and r.desaccord.startswith("9 À vérifier")


def test_P11_replan_apres_application_pas_de_doublons(tmp_path, capsys):
    """E (bug trouvé à l'étape 3) : refaire le plan après une application, sans rescanner la photothèque,
    redonnait des noms « (2) » et recopiait tout. Maintenant : mêmes destinations, rien à recopier."""
    db, lib = _setup_lib(tmp_path)
    app(db)
    before = files_in(lib)
    plan(tmp_path, db, rules(tmp_path, racine=str(lib)))
    capsys.readouterr()
    app(db)
    out = capsys.readouterr().out
    assert files_in(lib) == before and "5  deja_present" in out


def test_P12_fichier_place_supprime_puis_replan_recopie_au_meme_nom(tmp_path):
    """A : un fichier placé puis supprimé à la main est recopié (pas oublié), sous son nom normal."""
    db, lib = _setup_lib(tmp_path)
    app(db)
    before = files_in(lib)
    victim = os.path.join(lib, before[0])
    os.remove(victim)
    plan(tmp_path, db, rules(tmp_path, racine=str(lib)))
    app(db)
    assert files_in(lib) == before


def test_P13_essai_ne_compte_pas_comme_deja_place(tmp_path):
    """E : une application d'ESSAI (autre racine) ne doit pas faire croire que la vraie photothèque est remplie."""
    db, lib = _setup_lib(tmp_path)
    app(db, "--echantillon", "5", "--racine", str(tmp_path / "essai"))
    plan(tmp_path, db, rules(tmp_path, racine=str(lib)))
    app(db)
    assert len(files_in(lib)) == 5


def test_P14_fichier_place_remplace_a_la_main_pas_repris(tmp_path):
    """E (revue 3) : destination remplacée par un AUTRE fichier de même taille -> pas « déjà en place » :
    le contenu est recopié à côté, le fichier de l'utilisateur n'est pas touché."""
    db, lib = _setup_lib(tmp_path)
    app(db)
    before = files_in(lib)
    victim = os.path.join(lib, [f for f in before if f.endswith("IMG_A.jpg")][0])
    data = bytearray(open(victim, "rb").read())
    data[-3] ^= 0xFF                                            # même taille, autre contenu
    open(victim, "wb").write(bytes(data))
    os.utime(victim, (1_700_000_000, 1_700_000_000))
    plan(tmp_path, db, rules(tmp_path, racine=str(lib)))
    app(db)
    after = files_in(lib)
    assert len(after) == len(before) + 1 and open(victim, "rb").read() == bytes(data)


def test_P15_tirage_de_souvenirs_et_essai_jamais_repris_comme_sources(tmp_path):
    """Revue doc : inventorier tout le disque faisait entrer les photos allégées et l'essai dans le plan."""
    db, lib = _setup_lib(tmp_path)
    essai = tmp_path / "Phototheque_essai"
    app(db, "--echantillon", "1", "--racine", str(essai))
    sou = tmp_path / "Souvenirs"
    jpeg(sou / "2019-06-15_140000_allegee.jpg", color=(7, 7, 7), DateTimeOriginal="2019:06:15 14:00:00")
    os.makedirs(tmp_path / "Souvenirs_etat")
    (tmp_path / "Souvenirs_etat" / "tirage.json").write_text("[]", encoding="utf-8")
    db = scan(tmp_path, tmp_path / "src", essai, sou)
    ps = plan(tmp_path, db, rules(tmp_path, racine=str(lib)))
    assert ps["2019-06-15_140000_allegee.jpg"]["action"] == "exclu"
    assert "souvenirs" in ps["2019-06-15_140000_allegee.jpg"]["raison"]
    from_essai = [p for p in sqlite3.connect(db).execute("SELECT action, raison FROM plan WHERE src LIKE ?",
                                                          (str(essai) + "%",))]
    assert from_essai and all(a in ("exclu", "doublon") for a, _ in from_essai)


def test_echantillon_fonctionne_en_mode_fips(monkeypatch):
    """Windows en mode FIPS refuse md5 « pour la sécurité » : l'échantillon ne s'en sert que pour trier."""
    import hashlib
    vrai = hashlib.md5

    def md5_fips(data=b"", **kw):
        if kw.get("usedforsecurity", True):
            raise ValueError("[digital envelope routines] unsupported")
        return vrai(data, **kw)
    monkeypatch.setattr(C.hashlib, "md5", md5_fips)
    rows = [{"categorie": "photos", "date": "2021-01-01", "raison": None, "src": f"/x/{i}.jpg"} for i in range(5)]
    assert len(C.sample(rows, 2)) == 2


# ============================================================================= retirer (dossier exclu après coup)

def _setup_retrait(tmp_path, monkeypatch):
    """Une photothèque remplie AVANT qu'on exclue « Projets vidéo » ; travail\\ de l'outil sur le même disque."""
    jpeg(tmp_path / "src/DCIM/IMG_A.jpg", DateTimeOriginal="2019:06:15 14:00:00", Model="Pixel 7")
    jpeg(tmp_path / "src/Projets vidéo/G001.JPG", color=(9, 9, 9), DateTimeOriginal="2013:01:01 00:00:00", Model="HERO")
    jpeg(tmp_path / "src/Projets vidéo/G002.JPG", color=(8, 8, 8), DateTimeOriginal="2013:01:01 00:00:01", Model="HERO")
    lib = tmp_path / "Phototheque"
    db = scan(tmp_path, tmp_path / "src")
    plan(tmp_path, db, rules(tmp_path, racine=str(lib)))
    app(db)
    travail = tmp_path / "TriPhotos" / "travail"
    travail.mkdir(parents=True)
    monkeypatch.setattr(C.P, "TRAVAIL", str(travail))
    pv = str(tmp_path / "src" / "Projets vidéo")
    regles = rules(tmp_path, racine=str(lib))                      # le dossier est exclu APRÈS la copie
    txt = open(regles, encoding="utf-8").read().replace("exclure_dossiers = [", f"exclure_dossiers = ['{pv}', ", 1)
    open(regles, "w", encoding="utf-8").write(txt)
    monkeypatch.setattr(C.P, "REGLES", regles)
    return db, lib, travail, pv


def retirer(db, *a):
    C.main_args(["retirer", "--db", db, "--regles", C.P.REGLES, *a])


def _ecart(travail):
    (d,) = [x for x in os.listdir(travail) if x.startswith(C.ECART_PREFIXE)]
    return os.path.join(travail, d)


def test_RT1_simulation_ne_bouge_rien(tmp_path, monkeypatch, capsys):
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    avant = files_in(lib)
    retirer(db, "--source", pv)
    out = capsys.readouterr().out
    assert "Copies venues de ces dossiers" in out and ": 2 (" in out and "Simulation" in out
    assert files_in(lib) == avant and os.listdir(travail) == []
    assert "G001" not in out                                     # aucun nom de fichier affiché
    assert "sert aussi" not in out                               # IMG_A (source gardée) n'est même pas examinée


def test_RT2_mise_a_l_ecart_puis_remettre(tmp_path, monkeypatch, capsys):
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    avant = files_in(lib)
    retirer(db, "--source", pv, "--appliquer")
    apres = files_in(lib)
    assert len(apres) == len(avant) - 2 and all("2013" not in f for f in apres)
    assert any("IMG_A" in f for f in apres)                      # le reste de la photothèque ne bouge pas
    ecart = _ecart(travail)
    assert "_a_supprimer_apres_le_" in ecart
    man = list(csv.DictReader(open(os.path.join(ecart, C.MANIFESTE_RETRAIT), encoding="utf-8-sig"), delimiter=";"))
    assert len(man) == 2 and all(os.path.isfile(r["ecart"]) for r in man)
    assert not os.path.exists(os.path.join(str(lib), "Photos", "2013"))   # dossiers vidés retirés
    assert os.path.isfile(tmp_path / "src/Projets vidéo/G001.JPG")          # les sources ne bougent jamais
    c = sqlite3.connect(db)
    assert sorted(s for (s,) in c.execute("SELECT status FROM journal")) == ["copie", "retire", "retire"]
    c.close()
    capsys.readouterr()
    retirer(db, "--source", pv)                                   # relance : plus rien à retirer
    assert "Rien à retirer" in capsys.readouterr().out
    retirer(db, "--remettre", ecart)
    assert files_in(lib) == avant
    c = sqlite3.connect(db)
    assert sorted(s for (s,) in c.execute("SELECT status FROM journal")) == ["copie"] * 3
    c.close()


def test_RT3_copie_modifiee_ou_absente_conservee(tmp_path, monkeypatch, capsys):
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    g = [os.path.join(dp, f) for dp, _, fs in os.walk(lib) for f in fs if "2013" in dp]
    assert len(g) == 2
    with open(g[0], "ab") as f:
        f.write(b"retouche")                                      # retouchée après la copie : à toi, on n'y touche pas
    os.remove(g[1])                                              # supprimée à la main
    retirer(db, "--source", pv, "--appliquer")
    out = capsys.readouterr().out
    assert "modifié depuis la copie" in out and "déjà absent" in out and "Rien à retirer" in out
    assert os.path.isfile(g[0]) and os.listdir(travail) == []


def test_RT4_copie_qui_sert_aussi_a_une_source_gardee(tmp_path, monkeypatch, capsys):
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    c = sqlite3.connect(db)
    d = c.execute("SELECT dest FROM journal WHERE src LIKE '%G001%'").fetchone()[0]
    c.execute("INSERT INTO journal (session, src, dest, status) VALUES (1, ?, ?, 'deja_present')",
              (str(tmp_path / "src" / "Telephone" / "G001.JPG"), d))
    c.commit()
    c.close()
    retirer(db, "--source", pv, "--appliquer")
    out = capsys.readouterr().out
    assert "sert aussi à une source gardée" in out and "1  mis à l'écart" in out
    assert os.path.isfile(d)


def test_RT5_contenu_confie_jamais_retire(tmp_path, monkeypatch, capsys):
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    c = sqlite3.connect(db)
    shas = {s for (s,) in c.execute("SELECT sha256 FROM journal WHERE src LIKE '%Projets%'")}
    c.close()
    monkeypatch.setattr(C.I.S, "confies", lambda db, racine=None, extra_dirs=(): set(shas))
    retirer(db, "--source", pv, "--appliquer")
    assert "CONFIÉ" in capsys.readouterr().out and os.listdir(travail) == []


def test_RT6_refus_si_la_phototheque_est_dans_une_source(tmp_path, monkeypatch):
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    with pytest.raises(SystemExit) as e:
        retirer(db, "--source", str(tmp_path), "--appliquer")
    assert "est dans un dossier --source" in str(e.value)
    assert os.listdir(travail) == []


def test_RT7_controle_et_plan_apres_retrait(tmp_path, monkeypatch, capsys):
    """Après retrait, rescan et plan avec l'exclusion : rien de « Projets vidéo » n'est attendu ni recopié."""
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    retirer(db, "--source", pv, "--appliquer")
    regles = C.P.REGLES
    subprocess.run([sys.executable, TRIER, "scan", str(tmp_path / "src"), str(lib), "--db", db],
                   capture_output=True, encoding="utf-8", errors="replace", check=True)
    ps = plan(tmp_path, db, regles)
    assert {p["action"] for n, p in ps.items() if n.startswith("G00")} == {"exclu"}
    assert not [p for p in ps.values() if p["action"] == "copier"]


def test_RT8_remettre_n_ecrase_jamais(tmp_path, monkeypatch, capsys):
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    retirer(db, "--source", pv, "--appliquer")
    ecart = _ecart(travail)
    man = list(csv.DictReader(open(os.path.join(ecart, C.MANIFESTE_RETRAIT), encoding="utf-8-sig"), delimiter=";"))
    os.makedirs(os.path.dirname(man[0]["phototheque"]), exist_ok=True)
    open(man[0]["phototheque"], "wb").write(b"autre contenu")     # la place a été reprise entre-temps
    capsys.readouterr()
    retirer(db, "--remettre", ecart)
    out = capsys.readouterr().out
    assert "la place est prise" in out and "1  remis à sa place" in out
    assert open(man[0]["phototheque"], "rb").read() == b"autre contenu" and os.path.isfile(man[0]["ecart"])


def test_RT9_disque_de_la_phototheque_non_reconnu(tmp_path, monkeypatch):
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    avant = files_in(lib)
    monkeypatch.setattr(C, "_disque_absent", lambda db, racine, real: "numéro de série différent")
    with pytest.raises(SystemExit) as e:
        retirer(db, "--source", pv, "--appliquer")
    assert "n'est pas reconnue" in str(e.value) and files_in(lib) == avant and os.listdir(travail) == []


def test_RT10_autre_disque_que_travail_refuse(tmp_path, monkeypatch):
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    avant = files_in(lib)
    vrai = os.stat

    class St:
        def __init__(self, s, dev): self.s, self.st_dev = s, dev
        def __getattr__(self, k): return getattr(self.s, k)
    monkeypatch.setattr(C.os, "stat", lambda p, *a, **k: St(vrai(p, *a, **k), 1 if str(p) == str(travail) else 2))
    with pytest.raises(SystemExit) as e:
        retirer(db, "--source", pv, "--appliquer")
    monkeypatch.undo()
    assert "pas sur le même disque" in str(e.value) and files_in(lib) == avant


def test_RT11_modifiee_a_taille_egale_conservee(tmp_path, monkeypatch, capsys):
    """Retouche qui garde la taille : seule l'empreinte la voit."""
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    g = sorted(os.path.join(dp, f) for dp, _, fs in os.walk(lib) for f in fs if "2013" in dp)[0]
    b = bytearray(open(g, "rb").read())
    b[-3] ^= 0xFF
    open(g, "wb").write(bytes(b))
    retirer(db, "--source", pv, "--appliquer")
    assert "modifié depuis la copie" in capsys.readouterr().out and os.path.isfile(g)


def test_RT12_fichier_change_entre_verification_et_deplacement(tmp_path, monkeypatch, capsys):
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    vrai = C._retrait_candidats

    def puis_supprime(db_, sources):
        cands, stats = vrai(db_, sources)
        os.remove(cands[0][0])                                   # disparu juste après la vérification
        return cands, stats
    monkeypatch.setattr(C, "_retrait_candidats", puis_supprime)
    retirer(db, "--source", pv, "--appliquer")
    out = capsys.readouterr().out
    assert "changé depuis la vérification" in out and "1  mis à l'écart" in out


def test_RT13_deux_phototheques_meme_chemin_relatif(tmp_path, monkeypatch, capsys):
    """Deux photothèques, même chemin relatif : chacune son sous-dossier dans la mise à l'écart, rien d'écrasé."""
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    vrai = C._retrait_candidats
    lib2 = tmp_path / "Phototheque2"

    def deux(db_, sources):
        cands, stats = vrai(db_, sources)
        d, sha, size, rac, _ = cands[0]
        d2 = os.path.join(str(lib2), os.path.relpath(d, rac))
        os.makedirs(os.path.dirname(d2))
        shutil.copy2(d, d2)
        return [cands[0], (d2, sha, size, str(lib2), "")], stats
    monkeypatch.setattr(C, "_retrait_candidats", deux)
    monkeypatch.setattr(C, "_disque_absent", lambda db, racine, real: None)
    retirer(db, "--source", pv, "--appliquer")
    out = capsys.readouterr().out
    assert "2  mis à l'écart" in out
    man = list(csv.DictReader(open(os.path.join(_ecart(travail), C.MANIFESTE_RETRAIT), encoding="utf-8-sig"),
                              delimiter=";"))
    assert len({r["ecart"] for r in man}) == 2 and all(os.path.isfile(r["ecart"]) for r in man)


def test_RT14_cible_deja_occupee_jamais_ecrasee(tmp_path, monkeypatch, capsys):
    """Un fichier occupe déjà la place dans la mise à l'écart : erreur, rien d'écrasé, la copie reste en place."""
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    cands, _ = C._retrait_candidats(sqlite3.connect(db), [pv])
    d, _, _, rac, _ = cands[0]
    vrai_makedirs = os.makedirs

    def makedirs(p, *a, **k):
        vrai_makedirs(p, *a, **k)
        if os.path.basename(p).startswith(C.ECART_PREFIXE):     # le dossier de retrait vient d'être créé
            occupe = os.path.join(p, "P1", os.path.relpath(d, rac))
            vrai_makedirs(os.path.dirname(occupe))
            open(occupe, "wb").write(b"occupe")
    monkeypatch.setattr(C.os, "makedirs", makedirs)
    retirer(db, "--source", pv, "--appliquer")
    monkeypatch.setattr(C.os, "makedirs", vrai_makedirs)
    out = capsys.readouterr().out
    assert "FileExistsError" in out and "1  mis à l'écart" in out and os.path.isfile(d)
    occupe = os.path.join(_ecart(travail), "P1", os.path.relpath(d, rac))
    assert open(occupe, "rb").read() == b"occupe"
    man = list(csv.DictReader(open(os.path.join(_ecart(travail), C.MANIFESTE_RETRAIT), encoding="utf-8-sig"),
                              delimiter=";"))
    assert [r["phototheque"] for r in man] != [d] and d not in [r["phototheque"] for r in man]   # pas de ligne fausse


def test_RT15_source_hors_des_regles_refusee(tmp_path, monkeypatch):
    """Un --source qui n'est pas dans exclure_dossiers : refus (un mauvais --source retirerait de vraies photos)."""
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    with pytest.raises(SystemExit) as e:
        retirer(db, "--source", str(tmp_path / "src" / "DCIM"), "--appliquer")
    assert "exclure_dossiers" in str(e.value) and os.listdir(travail) == []


def test_RT16_statuts_restaures_et_base_perimee(tmp_path, monkeypatch, capsys):
    """deja_present revient deja_present ; après retrait la photothèque compte le fichier « disparu » et le plan
    est périmé ; remettre depuis un chemin RELATIF fonctionne."""
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    app(db)                                                      # 2e session : tout « déjà présent »
    subprocess.run([sys.executable, TRIER, "scan", str(lib), "--db", db], capture_output=True, check=True)
    c = sqlite3.connect(db)
    avant = sorted(c.execute("SELECT rowid, status FROM journal"))
    ep = C.I.S.epoque(c, "inventaire")
    c.close()
    retirer(db, "--source", pv, "--appliquer")
    c = sqlite3.connect(db)
    st = Counter(s for (s,) in c.execute("SELECT status FROM journal"))
    assert st["retire"] == 2 and st["retire_dp"] == 2
    assert C.I.S.epoque(c, "inventaire") > ep                            # plan périmé : rescan et plan exigés
    vus = {os.path.basename(p): r for p, r in c.execute("SELECT path, seen_run FROM files WHERE path LIKE ?",
                                                        (str(lib) + "%",))}
    assert [r for n, r in vus.items() if n.startswith("2013")] == [0, 0]
    assert all(r > 0 for n, r in vus.items() if not n.startswith("2013"))
    c.close()
    monkeypatch.chdir(travail)
    retirer(db, "--remettre", os.path.basename(_ecart(travail)))        # chemin relatif
    assert "2  remis à sa place" in capsys.readouterr().out
    c = sqlite3.connect(db)
    assert sorted(c.execute("SELECT rowid, status FROM journal")) == avant
    c.close()


def test_RT17_remettre_refuse_si_session_annulee(tmp_path, monkeypatch, capsys):
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    retirer(db, "--source", pv, "--appliquer")
    c = sqlite3.connect(db)
    c.execute("UPDATE sessions SET annulee='x'")
    c.commit()
    c.close()
    with pytest.raises(SystemExit) as e:
        retirer(db, "--remettre", _ecart(travail))
    assert "aucune session active" in str(e.value)


def test_RT18_en_cours_et_essai_conserves(tmp_path, monkeypatch, capsys):
    """Une copie « en cours » (arrêt brutal) n'est pas retirée ; une session d'ESSAI ne bloque rien et n'est
    pas touchée."""
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    essai = tmp_path / "essai"
    (tmp_path / "r2").mkdir()
    plan(tmp_path, db, rules(tmp_path / "r2", racine=str(lib)))       # plan sans l'exclusion, pour l'essai
    app(db, "--echantillon", "5", "--racine", str(essai))
    c = sqlite3.connect(db)
    d = c.execute("SELECT dest FROM journal WHERE session=1 AND src LIKE '%G001%'").fetchone()[0]
    c.execute("INSERT INTO journal (session, src, dest, status) VALUES (1, ?, ?, 'en_cours')",
              (str(tmp_path / "src" / "Projets vidéo" / "G001.JPG"), d))
    c.commit()
    c.close()
    n_essai = len(files_in(essai))
    retirer(db, "--source", pv, "--appliquer")
    out = capsys.readouterr().out
    assert "en cours de copie" in out and "1  mis à l'écart" in out
    assert os.path.isfile(d) and len(files_in(essai)) == n_essai


def test_RT19_bout_en_bout_doublon_dans_une_source_gardee(tmp_path, monkeypatch, capsys):
    """Cas réel : une image de « Projets vidéo » existe aussi dans une source gardée. Retrait, rescan, plan,
    reprise de la copie : l'image revient depuis la source gardée, et le contrôle complet est COMPLET."""
    from tri_photos import controle as KO
    jpeg(tmp_path / "src/DCIM/IMG_A.jpg", DateTimeOriginal="2019:06:15 14:00:00", Model="Pixel 7")
    g = jpeg(tmp_path / "src/Projets vidéo/G003.JPG", color=(7, 7, 7), DateTimeOriginal="2013:01:01 00:00:03",
             Model="HERO")
    os.makedirs(tmp_path / "src/Telephone")
    shutil.copy2(g, tmp_path / "src/Telephone/G003.JPG")         # même contenu, dans une source GARDÉE
    lib = tmp_path / "Phototheque"
    db = scan(tmp_path, tmp_path / "src")
    plan(tmp_path, db, rules(tmp_path, racine=str(lib)))
    c = sqlite3.connect(db)
    c.execute("UPDATE plan SET action='doublon' WHERE src LIKE '%Telephone%'")   # P gardé comme original (pire cas)
    c.execute("UPDATE plan SET action='copier' WHERE src LIKE '%Projets%'")
    c.commit()
    c.close()
    app(db)
    travail = tmp_path / "TriPhotos" / "travail"
    travail.mkdir(parents=True)
    monkeypatch.setattr(C.P, "TRAVAIL", str(travail))
    pv = str(tmp_path / "src" / "Projets vidéo")
    regles = rules(tmp_path, racine=str(lib))
    txt = open(regles, encoding="utf-8").read().replace("exclure_dossiers = [", f"exclure_dossiers = ['{pv}', ", 1)
    open(regles, "w", encoding="utf-8").write(txt)
    monkeypatch.setattr(C.P, "REGLES", regles)
    retirer(db, "--source", pv, "--appliquer")
    assert "1  mis à l'écart" in capsys.readouterr().out
    subprocess.run([sys.executable, TRIER, "scan", str(tmp_path / "src"), str(lib), "--db", db],
                   capture_output=True, check=True)
    ps = plan(tmp_path, db, regles)
    assert ps["G003.JPG"]["action"] in ("copier", "exclu")
    assert any(p["action"] == "copier" and "Telephone" in p["src"] for p in ps.values())
    app(db)                                                      # la copie reprend : l'image revient
    with open(g, "rb") as f:
        contenu = f.read()
    assert any(open(os.path.join(dp, f), "rb").read() == contenu for dp, _, fs in os.walk(lib) for f in fs
               if "_TriPhotos" not in dp)
    KO.main_args(["--db", db, "--complet"])
    c = sqlite3.connect(db)
    assert c.execute("SELECT complet FROM controles ORDER BY id DESC LIMIT 1").fetchone()[0] == 1
    c.close()


def test_RT20_remettre_refuse_si_disque_non_reconnu(tmp_path, monkeypatch):
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    retirer(db, "--source", pv, "--appliquer")
    ecart = _ecart(travail)
    n = sum(len(fs) for _, _, fs in os.walk(ecart))
    monkeypatch.setattr(C, "_disque_absent", lambda db, racine, real: "numéro de série différent")
    with pytest.raises(SystemExit) as e:
        retirer(db, "--remettre", ecart)
    assert "n'est pas reconnue" in str(e.value) and sum(len(fs) for _, _, fs in os.walk(ecart)) == n
