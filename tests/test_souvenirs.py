"""Tests de souvenirs.py — N = nominal, A = alternatif, E = erreur.
    python -m pytest -q tests/test_souvenirs.py"""
import os
import sys
import json
import random
import shutil
import subprocess
from datetime import datetime

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.dirname(HERE)
TRIER = os.path.join(BASE, "trier.py")
sys.path.insert(0, BASE)
from tri_photos import souvenirs as S  # noqa: E402

HAS_EXIF = shutil.which("exiftool") is not None


def photo(lib, rel, seed=0, size=(1600, 1200), orientation=None):
    """Vraie photo JPEG (bruit : se compresse mal, comme une vraie photo), datée en EXIF."""
    from PIL import Image
    p = lib / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    rnd = random.Random(seed)
    im = Image.frombytes("RGB", (size[0] // 8, size[1] // 8), bytes(rnd.getrandbits(8) for _ in range(size[0] // 8 * size[1] // 8 * 3)))
    im = im.resize(size)
    dt = S.when(rel)[0]
    exif = Image.Exif()
    exif[0x0132] = dt.strftime("%Y:%m:%d %H:%M:%S")
    if orientation:
        exif[0x0112] = orientation
    im.save(p, "JPEG", quality=95, exif=exif.tobytes())
    return p


def video(lib, rel, mb):
    p = lib / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"\0\0\0\x18ftypmp42" + os.urandom(int(mb * 2**20)))
    return p


def lib_basic(tmp_path, per_year=None):
    lib = tmp_path / "Phototheque"
    per_year = per_year or {2019: 6, 2021: 6, 2023: 6, 2025: 6}
    i = 0
    for y, n in per_year.items():
        for k in range(n):
            i += 1
            m = 1 + k % 12
            photo(lib, f"Photos/{y}/{y}-{m:02d}/{y}-{m:02d}-1{k % 9}_120000_IMG_{i}.jpg", seed=i)
    return lib


def tirage(lib, out, *extra):
    S.main_args(["--phototheque", str(lib), "--sortie", str(out), *extra])


def outfiles(out):
    return sorted(f for f in os.listdir(out) if not f.startswith("."))


def etat(out):
    return str(out) + "_etat"


def snapshot(d):
    return {str(p): (p.stat().st_size, p.stat().st_mtime) for p in d.rglob("*") if p.is_file()}


# ============================================================================= NOMINAL

def test_N1_tirage_respecte_le_budget_et_allege(tmp_path, capsys):
    lib = lib_basic(tmp_path)
    out = tmp_path / "Souvenirs"
    tirage(lib, out, "--budget", "0.002", "--graine", "1")        # ~2 Mo
    files = outfiles(out)
    total = sum(os.path.getsize(out / f) for f in files)
    assert files and total <= 0.002 * 2**30
    from PIL import Image
    with Image.open(out / files[0]) as im:
        assert max(im.size) <= 2048 and im.getexif().get(0x0132)        # date EXIF conservée
    src = next(lib.rglob(files[0].replace(".jpg", "") + "*"))
    assert os.path.getsize(out / files[0]) < os.path.getsize(src)       # allégée
    assert int(os.path.getmtime(out / files[0])) == int(S.when(files[0])[0].timestamp())
    printed = capsys.readouterr().out
    assert "IMG_" not in printed                                        # résumé sans nom de fichier


def test_N2_equilibre_par_annee(tmp_path):
    lib = lib_basic(tmp_path, {2015: 3, 2019: 3, 2024: 60})
    out = tmp_path / "S"
    tirage(lib, out, "--budget", "0.003", "--graine", "2", "--ce-jour", "0")
    years = {S.when(f)[0].year for f in outfiles(out)}
    assert {2015, 2019, 2024} <= years                                 # 2024 ne noie pas les autres


def test_N3_pas_de_repetition_puis_rotation(tmp_path):
    lib = lib_basic(tmp_path, {2020: 10, 2022: 10})
    out = tmp_path / "S"
    tirage(lib, out, "--budget", "0.004", "--graine", "3", "--ce-jour", "0")
    first = set(outfiles(out))
    tirage(lib, out, "--budget", "0.004", "--graine", "4", "--ce-jour", "0")
    second = set(outfiles(out))
    assert len(first) < 20, "budget trop large pour tester la rotation"
    assert first and second and not (first & second)                 # aucune répétition
    for _ in range(6):
        tirage(lib, out, "--budget", "0.004", "--ce-jour", "0")
    assert len(json.load(open(os.path.join(etat(out), S.HISTORY)))["vus"]) == 20   # tout a fini par sortir


def test_N4_ce_jour_la(tmp_path):
    lib = tmp_path / "L"
    photo(lib, "Photos/2018/2018-11/2018-11-02_100000_anniv.jpg", seed=1)
    photo(lib, "Photos/2021/2021-10-30_090000_x.jpg".replace("2021-10-30", "2021-10/2021-10-30"), seed=2)
    for k in range(30):
        photo(lib, f"Photos/2022/2022-05/2022-05-1{k % 9}_10000{k % 10}_p{k}.jpg", seed=10 + k)
    out = tmp_path / "S"
    tirage(lib, out, "--budget", "0.003", "--date", "2026-11-01", "--graine", "5")
    names = outfiles(out)
    assert any("anniv" in n for n in names) and any("_x" in n for n in names)


# ============================================================================= ALTERNATIFS

def test_A1_exclusions(tmp_path):
    lib = lib_basic(tmp_path, {2020: 2})
    photo(lib, "Captures d'écran/2020/2020-01-01_000000_cap.jpg", seed=91)
    photo(lib, "Images diverses/2020/2020-01-01_000000_meme.jpg", seed=92)
    out = tmp_path / "S"
    tirage(lib, out, "--budget", "1")
    names = " ".join(outfiles(out))
    assert "cap" not in names and "meme" not in names and len(outfiles(out)) == 2


def test_A2_orientation_appliquee(tmp_path):
    lib = tmp_path / "L"
    photo(lib, "Photos/2020/2020-01/2020-01-01_000000_rot.jpg", size=(1600, 1200), orientation=6)
    out = tmp_path / "S"
    tirage(lib, out, "--budget", "1")
    from PIL import Image
    with Image.open(out / outfiles(out)[0]) as im:
        assert im.size[1] > im.size[0] and im.getexif().get(0x0112, 1) == 1


def test_A3_videos_plafonnees(tmp_path):
    lib = lib_basic(tmp_path, {2020: 4})
    video(lib, "Photos/2020/2020-02/2020-02-01_000000_v1.mp4", 1)
    video(lib, "Photos/2020/2020-02/2020-02-02_000000_v2.mp4", 1)
    video(lib, "Photos/2020/2020-02/2020-02-03_000000_enorme.mp4", 3)
    out = tmp_path / "S"
    tirage(lib, out, "--budget", "0.004", "--videos", "30", "--video-max", "2", "--graine", "6")
    vids = [f for f in outfiles(out) if f.endswith(".mp4")]
    assert len(vids) <= 1 and "enorme" not in " ".join(vids)


def test_A4_originaux(tmp_path):
    lib = lib_basic(tmp_path, {2020: 1})
    out = tmp_path / "S"
    tirage(lib, out, "--budget", "1", "--originaux")
    f = outfiles(out)[0]
    assert (out / f).read_bytes() == next(lib.rglob(f)).read_bytes()


def test_A5_graine_reproductible(tmp_path):
    lib = lib_basic(tmp_path)
    tirage(lib, tmp_path / "a", "--budget", "0.003", "--graine", "7")
    tirage(lib, tmp_path / "b", "--budget", "0.003", "--graine", "7")
    assert outfiles(tmp_path / "a") == outfiles(tmp_path / "b")


def test_A6_29_fevrier(tmp_path):
    lib = tmp_path / "L"
    photo(lib, "Photos/2024/2024-02/2024-02-29_120000_bissextile.jpg")
    out = tmp_path / "S"
    tirage(lib, out, "--budget", "1", "--date", "2026-03-01")
    assert outfiles(out)


def test_A7_a_verifier_et_date_par_dossier(tmp_path):
    lib = tmp_path / "L"
    photo(lib, "À vérifier/2019/2019-03/2019-03-01_000000_flou.jpg", seed=1)
    p = photo(lib, "Photos/2018/2018-07/2018-07-01_000000_y.jpg", seed=2)
    os.rename(p, p.parent / "sans_prefixe.jpg")
    assert S.when("Photos/2018/2018-07/sans_prefixe.jpg") == (datetime(2018, 7, 1), False)
    out = tmp_path / "S"
    tirage(lib, out, "--budget", "1")
    assert len(outfiles(out)) == 2


# ============================================================================= ERREURS

def test_E1_sortie_dans_la_phototheque_refusee(tmp_path):
    lib = lib_basic(tmp_path, {2020: 1})
    with pytest.raises(SystemExit) as e:
        tirage(lib, lib / "Souvenirs")
    assert "À CÔTÉ" in str(e.value)
    with pytest.raises(SystemExit):
        tirage(tmp_path / "nexiste_pas", tmp_path / "S")


def test_E2_seul_le_tirage_precedent_est_remplace(tmp_path):
    lib = lib_basic(tmp_path, {2020: 4, 2021: 4})
    out = tmp_path / "S"
    out.mkdir()
    (out / "a_moi.txt").write_text("perso")
    (tmp_path / "victime.jpg").write_text("ne pas toucher")
    tirage(lib, out, "--budget", "0.002", "--graine", "8")
    mp = os.path.join(etat(out), S.MANIFEST)
    m = json.load(open(mp))
    m["fichiers"].append({"nom": "../victime.jpg", "size": 14, "mtime": 0})   # manifeste trafiqué
    json.dump(m, open(mp, "w"))
    tirage(lib, out, "--budget", "0.002", "--graine", "9")
    assert (out / "a_moi.txt").exists() and (tmp_path / "victime.jpg").exists()


def test_E3_photo_illisible_copiee_sans_fichier_partiel(tmp_path):
    lib = tmp_path / "L"
    p = lib / "Photos/2020/2020-01/2020-01-01_000000_casse.jpg"
    p.parent.mkdir(parents=True)
    p.write_bytes(b"\xff\xd8\xff pas vraiment une image" * 10)
    out = tmp_path / "S"
    tirage(lib, out, "--budget", "1", "--garder-gps")             # illisible : copié tel quel (si GPS gardé)
    assert (out / "2020-01-01_000000_casse.jpg").read_bytes() == p.read_bytes()


def test_E4_heic_sans_module_copie_l_original(tmp_path, monkeypatch):
    lib = tmp_path / "L"
    p = lib / "Photos/2020/2020-01/2020-01-01_000000_iphone.heic"
    p.parent.mkdir(parents=True)
    p.write_bytes(b"\0\0\0\x18ftypheic" + b"x" * 500)
    out = tmp_path / "S"
    tirage(lib, out, "--budget", "1", "--garder-gps")
    assert outfiles(out) == ["2020-01-01_000000_iphone.heic"]


def test_E5_budget_trop_petit_tirage_precedent_intact(tmp_path):
    lib = lib_basic(tmp_path, {2020: 3})
    out = tmp_path / "S"
    tirage(lib, out, "--budget", "1")
    before = outfiles(out)
    with pytest.raises(SystemExit):
        tirage(lib, out, "--budget", "0.000000001")
    assert outfiles(out) == before


def test_E6_interruption_tirage_precedent_intact(tmp_path, monkeypatch):
    lib = lib_basic(tmp_path, {2020: 5})
    out = tmp_path / "S"
    tirage(lib, out, "--budget", "1")
    before = outfiles(out)
    calls = []

    def boom(*a, **k):
        calls.append(1)
        if len(calls) == 2:
            raise KeyboardInterrupt
        return real(*a, **k)
    real = S.make_light
    monkeypatch.setattr(S, "make_light", boom)
    with pytest.raises(KeyboardInterrupt):
        tirage(lib, out, "--budget", "1")
    assert outfiles(out) == before
    monkeypatch.undo()
    tirage(lib, out, "--budget", "1")
    assert not [d for d in os.listdir(out) if d.startswith(".nouveau_tirage")]


def test_E7_phototheque_jamais_modifiee(tmp_path):
    lib = lib_basic(tmp_path)
    before = snapshot(lib)
    tirage(lib, tmp_path / "S", "--budget", "0.003")
    tirage(lib, tmp_path / "S", "--budget", "0.003")
    assert snapshot(lib) == before


def test_E8_ancien_fichier_verrouille_non_fatal(tmp_path, monkeypatch, capsys):
    lib = lib_basic(tmp_path, {2020: 3})
    out = tmp_path / "S"
    tirage(lib, out, "--budget", "1")
    real = os.remove
    monkeypatch.setattr(S.os, "remove", lambda p: (_ for _ in ()).throw(PermissionError(13, "verrou")))
    tirage(lib, out, "--budget", "1")
    assert "non supprimé" in capsys.readouterr().out


# ============================================================================= passe de suspicion

def small(lib, rel, seed=0):
    return photo(lib, rel, seed=seed, size=(240, 180))


def test_R1_budget_rempli_malgre_beaucoup_de_ce_jour_la(tmp_path):
    lib = tmp_path / "L"
    for i in range(120):                                       # beaucoup de « ce jour-là »
        small(lib, f"Photos/20{10 + i % 10}/20{10 + i % 10}-11/20{10 + i % 10}-11-0{1 + i % 3}_1000{i % 10}0_j{i}.jpg", i)
    for i in range(120):
        small(lib, f"Photos/2015/2015-05/2015-05-1{i % 9}_1200{i % 10}0_r{i}.jpg", 500 + i)
    out = tmp_path / "S"
    tirage(lib, out, "--budget", "0.0005", "--date", "2026-11-01", "--graine", "1")
    total = sum(os.path.getsize(out / f) for f in outfiles(out))
    assert total > 0.8 * 0.0005 * S.GB                        # rempli, pas bloqué à 20 %
    assert any("_r" in f for f in outfiles(out))


def test_R2_interruption_pendant_la_bascule_sans_orphelin(tmp_path, monkeypatch):
    lib = lib_basic(tmp_path, {2020: 4, 2021: 4})
    out = tmp_path / "S"
    tirage(lib, out, "--budget", "0.002", "--graine", "1")
    real, n = S._S_.deplacer_sans_ecraser, []

    def flaky(a, b):
        if ".nouveau_tirage" in str(a):
            n.append(1)
            if len(n) == 2:
                raise KeyboardInterrupt
        return real(a, b)
    monkeypatch.setattr(S._S_, "deplacer_sans_ecraser", flaky)
    with pytest.raises(KeyboardInterrupt):
        tirage(lib, out, "--budget", "0.002", "--graine", "2")
    monkeypatch.undo()
    tirage(lib, out, "--budget", "0.002", "--graine", "3")
    listed = {r["nom"] for r in json.load(open(os.path.join(etat(out), S.MANIFEST)))["fichiers"]}
    assert set(outfiles(out)) == listed                       # aucun fichier orphelin


def test_R3_fichier_verrouille_retente_sans_accumulation(tmp_path, monkeypatch):
    lib = lib_basic(tmp_path, {2020: 3})
    out = tmp_path / "S"
    tirage(lib, out, "--budget", "1")
    real = os.remove
    monkeypatch.setattr(S.os, "remove", lambda p: (_ for _ in ()).throw(PermissionError(13, "verrou"))
                        if not ".nouveau" in str(p) else real(p))
    tirage(lib, out, "--budget", "1")
    monkeypatch.undo()
    tirage(lib, out, "--budget", "1")
    tirage(lib, out, "--budget", "1")
    assert len(outfiles(out)) == 3                            # pas de doublons qui s'empilent


def test_R4_etat_corrompu_signale(tmp_path):
    lib = lib_basic(tmp_path, {2020: 2})
    out = tmp_path / "S"
    tirage(lib, out, "--budget", "1")
    open(os.path.join(etat(out), S.MANIFEST), "w").write("{pas du json")
    with pytest.raises(SystemExit) as e:
        tirage(lib, out, "--budget", "1")
    assert "illisible" in str(e.value)


def test_R5_petite_annee_pas_repetee_d_un_tirage_a_l_autre(tmp_path):
    lib = tmp_path / "L"
    small(lib, "Photos/2015/2015-03/2015-03-01_100000_a.jpg", 1)
    small(lib, "Photos/2015/2015-03/2015-03-02_100000_b.jpg", 2)
    for i in range(60):
        small(lib, f"Photos/2024/2024-0{1 + i % 9}/2024-0{1 + i % 9}-1{i % 9}_10000{i % 10}_p{i}.jpg", 10 + i)
    out = tmp_path / "S"
    tirage(lib, out, "--budget", "0.0002", "--graine", "1", "--ce-jour", "0")
    first = {f for f in outfiles(out) if f.startswith("2015")}
    tirage(lib, out, "--budget", "0.0002", "--graine", "2", "--ce-jour", "0")
    second = {f for f in outfiles(out) if f.startswith("2015")}
    assert not (first & second)


def test_R6_ce_jour_la_au_nouvel_an():
    from datetime import date
    assert S.ce_jour(datetime(2020, 12, 30), date(2027, 1, 1))
    assert S.ce_jour(datetime(2021, 1, 2), date(2026, 12, 31))
    assert not S.ce_jour(datetime(2020, 12, 20), date(2027, 1, 1))


def test_R7_grand_panorama_allege(tmp_path, monkeypatch):
    from PIL import Image
    p = small(tmp_path / "L", "Photos/2020/2020-01/2020-01-01_000000_pano.jpg")
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 10)             # simule la limite anti-bombe
    assert S.make_light(str(p), str(tmp_path / "o.jpg"), 2048, 85)


def test_R8_fichier_utilisateur_du_meme_nom_conserve(tmp_path):
    lib = lib_basic(tmp_path, {2020: 2})
    out = tmp_path / "S"
    tirage(lib, out, "--budget", "1")
    f = outfiles(out)[0]
    (out / f).write_bytes(b"ma version a moi")                    # l'utilisateur a remplacé le fichier
    tirage(lib, out, "--budget", "1")
    assert (out / f).read_bytes() == b"ma version a moi"


def test_R9_dossier_mois_invalide_sans_plantage(tmp_path):
    lib = tmp_path / "L"
    p = small(lib, "Photos/2023/2023-07/2023-07-01_000000_ok.jpg")
    os.makedirs(lib / "Photos/2023/2023-13")
    shutil.copy(p, lib / "Photos/2023/2023-13/sans_date.jpg")
    out = tmp_path / "S"
    tirage(lib, out, "--budget", "1")
    assert len(outfiles(out)) == 2                                 # daté par l'année du dossier


def test_R10_dossier_temporaire_bloque_sans_effet(tmp_path):
    lib = lib_basic(tmp_path, {2020: 2})
    out = tmp_path / "S"
    os.makedirs(out / ".nouveau_tirage_1_1")
    (out / ".nouveau_tirage_1_1" / "x").write_text("reste")
    tirage(lib, out, "--budget", "1")
    assert len(outfiles(out)) == 2


def test_R11_date_avant_1970_sans_erreur(tmp_path):
    p = tmp_path / "f"
    p.write_text("x")
    S.set_time(str(p), datetime(1955, 5, 5))                       # ne lève pas


def test_R12_couleurs_preservees(tmp_path):
    from PIL import Image, ImageCms
    d = tmp_path / "L/Photos/2020/2020-01"
    d.mkdir(parents=True)
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    Image.new("RGB", (300, 200), (10, 120, 200)).save(d / "2020-01-01_000000_icc.jpg", icc_profile=icc)
    Image.new("I;16", (300, 200), 30000).save(d / "2020-01-02_000000_seize.png")
    rgba = Image.new("RGBA", (300, 200), (0, 0, 0, 0))
    rgba.save(d / "2020-01-03_000000_transparent.png")
    out = tmp_path / "S"
    tirage(tmp_path / "L", out, "--budget", "1")
    with Image.open(out / "2020-01-01_000000_icc.jpg") as im:
        assert im.info.get("icc_profile")
    with Image.open(out / "2020-01-02_000000_seize.jpg") as im:
        assert 100 < im.convert("L").getpixel((5, 5)) < 140           # gris, pas blanc
    with Image.open(out / "2020-01-03_000000_transparent.jpg") as im:
        assert im.getpixel((5, 5)) == (255, 255, 255)                   # fond blanc


def test_R14_sortie_ne_contient_que_des_medias_et_erreurs_sans_chemin(tmp_path, monkeypatch):
    lib = lib_basic(tmp_path, {2020: 2})
    out = tmp_path / "S"
    tirage(lib, out, "--budget", "1")
    assert all(f.endswith(".jpg") for f in os.listdir(out))
    monkeypatch.setattr(S, "collect", lambda *a: (_ for _ in ()).throw(RuntimeError(str(lib) + "/secret.jpg")))
    with pytest.raises(SystemExit) as e:
        tirage(lib, out, "--budget", "1")
    assert "secret" not in str(e.value) and "RuntimeError" in str(e.value)


def test_R15_dates_imprecises_pas_dans_ce_jour_la(tmp_path):
    lib = tmp_path / "L"
    small(lib, "À vérifier/2019/2019-11/2019-11-01_000000_douteux.jpg", 1)
    p = small(lib, "Photos/2018/2018-11/2018-11-01_000000_tmp.jpg", 2)
    os.rename(p, p.parent / "sans_prefixe.jpg")
    items = S.collect(str(lib), S.DEFAULT_EXCLUDE)
    from datetime import date
    jour, _ = S.order(items, {}, 0, date(2026, 11, 1), 10**9, random.Random(1))
    assert jour == []


# ============================================================================= dossiers du haut numérotés

def test_R16_dossiers_numerotes_exclus_et_imprecis(tmp_path):
    """N : « 2 Captures d'écran », « 3 Images diverses » exclus ; « 9 À vérifier » jamais dans « ce jour-là »."""
    lib = tmp_path / "L"
    small(lib, "1 Photos et vidéos/2019/2019-11/2019-11-01_000000_ok.jpg", 1)
    small(lib, "2 Captures d'écran/2019/2019-11-01_000000_cap.jpg", 2)
    small(lib, "3 Images diverses/2019/2019-11-01_000000_meme.jpg", 3)
    small(lib, "9 À vérifier/2019/2019-11/2019-11-01_000000_douteux.jpg", 4)
    items = S.collect(str(lib), S.DEFAULT_EXCLUDE)
    by = {os.path.basename(i["rel"]): i for i in items}
    assert set(by) == {"2019-11-01_000000_ok.jpg", "2019-11-01_000000_douteux.jpg"}
    assert by["2019-11-01_000000_ok.jpg"]["precise"] and not by["2019-11-01_000000_douteux.jpg"]["precise"]


def test_R17_top_key():
    """A/E : numéro d'ordre ignoré ; un nom purement numérique (année) reste comparable tel quel."""
    assert S.top_key("2 Captures d'écran") == S.top_key("Captures d'écran") == "captures d'écran"
    assert S.top_key("09-À vérifier") == "à vérifier"
    assert S.top_key("2019") == "2019" and S.top_key("2019") != S.top_key("2020")


def test_R18_exclure_une_annee_n_exclut_pas_les_autres(tmp_path):
    lib = tmp_path / "L"
    small(lib, "2019/2019-11/2019-11-01_000000_a.jpg", 1)
    small(lib, "2020/2020-11/2020-11-01_000000_b.jpg", 2)
    items = S.collect(str(lib), ["2019"])
    assert [os.path.basename(i["rel"]) for i in items] == ["2020-11-01_000000_b.jpg"]


# ============================================================================= V : relecture Claude Code (nov. 2026)

def _gps(path):
    return subprocess.run(["exiftool", "-n", "-GPSLatitude", "-GPSLongitude", "-DateTimeOriginal", str(path)],
                          capture_output=True, encoding="utf-8").stdout


@pytest.mark.skipif(not HAS_EXIF, reason="exiftool requis")
def test_V1_gps_retire_par_defaut_garde_sur_demande(tmp_path):
    """Constat 6 : la position GPS ne part pas avec les souvenirs, sauf --garder-gps ; la date reste."""
    sys.path.insert(0, HERE)
    from test_classer import jpeg
    src = jpeg(tmp_path / "IMG_1.jpg", DateTimeOriginal="2020:01:01 10:00:00",
               GPSLatitude="48.8566", GPSLatitudeRef="N", GPSLongitude="2.3522", GPSLongitudeRef="E")
    assert "48.85" in _gps(src)
    sans, avec = tmp_path / "sans.jpg", tmp_path / "avec.jpg"
    assert S.make_light(src, str(sans), 2048, 85) and S.make_light(src, str(avec), 2048, 85, garder_gps=True)
    out = _gps(sans)
    assert "48.85" not in out and "2.35" not in out and "2020:01:01 10:00:00" in out
    assert "48.85" in _gps(avec)


def test_V2_tirage_annonce_le_gps(tmp_path, capsys):
    lib = lib_basic(tmp_path)
    tirage(lib, tmp_path / "out", "--budget", "1")
    assert "position GPS : retirée de tout le tirage" in capsys.readouterr().out


def test_V3_fichier_apparu_pendant_la_bascule_jamais_ecrase(tmp_path, monkeypatch):
    """Constat 9 : un fichier qui apparaît entre la vérification et le placement n'est jamais écrasé."""
    lib = lib_basic(tmp_path)
    out = tmp_path / "out"
    real = S._S_.deplacer_sans_ecraser
    intrus = {}

    def course(src, dst):
        if not intrus:                                           # un synchroniseur écrit au même nom, juste avant
            open(dst, "wb").write(b"fichier d'un autre")
            intrus[dst] = True
        return real(src, dst)
    monkeypatch.setattr(S._S_, "deplacer_sans_ecraser", course)
    tirage(lib, out, "--budget", "1")
    (p,) = intrus
    assert open(p, "rb").read() == b"fichier d'un autre"
    assert len(outfiles(out)) == len(json.load(open(os.path.join(etat(out), S.MANIFEST)))["fichiers"]) + 1


def test_V4_illisible_sans_gps_retirable_pas_tire(tmp_path, capsys):
    """Revue des corrections : une photo illisible (HEIC sans module, fichier abîmé) n'est plus copiée telle
    quelle avec sa position ; si on ne peut pas la relire sans position, elle n'est pas tirée."""
    lib = tmp_path / "L"
    p = lib / "Photos/2020/2020-01/2020-01-01_000000_iphone.heic"
    p.parent.mkdir(parents=True)
    p.write_bytes(b"\x00\x01\x02 ni image ni EXIF lisibles" * 20)
    photo(lib, "Photos/2021/2021-01/2021-01-01_120000_ok.jpg", seed=3)
    out = tmp_path / "S"
    tirage(lib, out, "--budget", "1")
    txt = capsys.readouterr().out
    assert outfiles(out) == ["2021-01-01_120000_ok.jpg"]
    assert "non tirés : position GPS impossible à retirer" in txt


@pytest.mark.skipif(not HAS_EXIF, reason="exiftool requis")
def test_V5_copie_telle_quelle_sans_gps(tmp_path, capsys):
    """Photo que Pillow ne décode pas mais dont exiftool lit l'EXIF : copiée SANS sa position."""
    sys.path.insert(0, HERE)
    from test_classer import jpeg
    lib = tmp_path / "L" / "Photos" / "2020" / "2020-01"
    src = jpeg(lib / "x.jpg", DateTimeOriginal="2020:01:01 10:00:00",
               GPSLatitude="48.8566", GPSLatitudeRef="N", GPSLongitude="2.3522", GPSLongitudeRef="E")
    data = open(src, "rb").read()
    os.remove(src)
    (lib / "2020-01-01_100000_IMG_1.heic").write_bytes(data[: len(data) // 2])   # tronquée, EXIF lisible
    photo(tmp_path / "L", "Photos/2021/2021-01/2021-01-01_120000_ok.jpg", seed=3)
    out = tmp_path / "S"
    tirage(tmp_path / "L", out, "--budget", "1")
    assert outfiles(out)
    for f in outfiles(out):                                      # tirée sans position, ou pas tirée du tout
        assert "48.85" not in _gps(out / f)


@pytest.mark.skipif(not HAS_EXIF or not shutil.which("ffmpeg"), reason="exiftool et ffmpeg requis")
def test_V6_video_sans_gps(tmp_path):
    vdir = tmp_path / "L" / "Photos" / "2020" / "2020-01"
    vdir.mkdir(parents=True)
    v = vdir / "2020-01-01_100000_VID_1.mp4"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=red:s=64x48:d=1",
                    "-metadata", "location=+48.8566+002.3522/", "-movflags", "use_metadata_tags", str(v)],
                   check=True)
    assert "48.85" in _gps(v) + subprocess.run(["exiftool", "-n", "-GPSCoordinates", str(v)],
                                               capture_output=True, encoding="utf-8").stdout
    out = tmp_path / "S"
    tirage(tmp_path / "L", out, "--budget", "1")
    assert outfiles(out) == [v.name]
    lu = subprocess.run(["exiftool", "-n", "-GPSCoordinates", "-GPSPosition", "-GPSLatitude", str(out / v.name)],
                        capture_output=True, encoding="utf-8").stdout
    assert "48.85" not in lu
