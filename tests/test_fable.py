"""Relecture hostile 2 (fable-1). Un test qui ECHOUE = defaut reproduit ; les temoins doivent PASSER."""
import os
import sys
import json
import sqlite3
from datetime import datetime

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)
from tri_photos import socle as S             # noqa: E402
from tri_photos import controle as K          # noqa: E402
from tri_photos import menage as M            # noqa: E402
from tri_photos import classer as C           # noqa: E402
from tri_photos import telephone as T         # noqa: E402
from tri_photos import inventaire as I        # noqa: E402
from test_classer import _setup_lib, app, plan, rules   # noqa: E402
from test_menage_ref import env, mg, snap     # noqa: E402,F401



def note(name, text):
    print(name, text)


def add_phone(db_path, files):
    """Memes lignes que telephone.cmd_scan (INSERT recopie), sans telephone."""
    c = sqlite3.connect(db_path)
    root = "android://TEL1/sdcard/DCIM"
    S.bump(c, "inventaire")
    now = datetime.now().isoformat(timespec="seconds")
    run = c.execute("INSERT INTO runs (started, roots, finished) VALUES (?,?,?)",
                    (now, json.dumps([root]), now)).lastrowid
    for name, size, sha_ in files:
        full = root + "/Camera/" + name
        c.execute("""INSERT OR REPLACE INTO files
            (path, root, dir, name, ext, size, mtime, birthtime, dev, ino, magic, kind,
             sha256, exif_json, exif_error, seen_run)
            VALUES (?,?,?,?,?,?,?,NULL,NULL,NULL,'telephone',?,?,NULL,NULL,?)""",
                  (full, root, root + "/Camera", name, ".jpg", size, 1700000000.0, "photo", sha_, run))
    c.commit()
    c.close()


def _controle(db, capsys):
    capsys.readouterr()
    code = 0
    try:
        K.main_args(["--db", db, "--complet"])
    except SystemExit as e:
        code = e.code
    return code, capsys.readouterr().out


def _chaine(tmp_path, capsys, sha_):
    db, lib = _setup_lib(tmp_path)
    app(db)
    add_phone(db, [("IMG_TEL.jpg", 1234, sha_)])
    plan(tmp_path, db, rules(tmp_path, racine=str(lib)))
    try:
        app(db)
        a = "appliquer : termine sans refus"
    except SystemExit as e:
        a = "appliquer : SystemExit " + str(e)[:300]
    code, out = _controle(db, capsys)
    return a + "\ncode controle = " + str(code) + "\n" + out


def test_F1a_temoin_media_du_telephone_avec_empreinte_jamais_copie(tmp_path, capsys):
    txt = _chaine(tmp_path, capsys, "a" * 64)
    note("F1a", txt)
    assert "VERDICT : COMPLET" not in txt and "téléphone" in txt


def test_F1b_media_du_telephone_SANS_empreinte_jamais_copie(tmp_path, capsys):
    txt = _chaine(tmp_path, capsys, None)
    note("F1b", txt)
    assert "VERDICT : COMPLET" not in txt, "COMPLET alors qu'un media du telephone n'est nulle part sur le PC"


def test_F2_copie_du_telephone_disparue_copier_ne_la_refait_pas(tmp_path, capsys):
    db, lib = _setup_lib(tmp_path)
    app(db)
    add_phone(db, [("IMG_TEL2.jpg", 1234, "b" * 64)])
    c = I.open_db(db, create=False)
    c.executescript(T.COPY_SCHEMA)
    gone = os.path.join(str(tmp_path), "copies_telephones", "Pixel_TEL1", "sdcard", "DCIM", "Camera", "IMG_TEL2.jpg")
    c.execute("INSERT INTO android_copies2 VALUES (?,?,?,?,?,?)",
              ("android://TEL1/sdcard/DCIM/Camera/IMG_TEL2.jpg", "b" * 64, gone, "ok", None, "2026-01-01T00:00:00"))
    c.commit()
    phone, pc_sha = T.load(c, "TEL1")
    todo, done = T.plan(c, phone, pc_sha)
    orph = dict(C.phone_orphans(c, []))
    c.close()
    note("F2", f"copie existe sur le disque : {os.path.exists(gone)}\ntelephone.plan -> a copier {len(todo)}, deja copies {done}\n"
               f"classer.phone_orphans -> {orph}\n")
    assert todo, "la copie a disparu du PC, mais telephone copier dirait « Rien a copier »"


def test_F3_stockage_externe_du_telephone_jamais_liste():
    class Faux:
        def __init__(self):
            self.cmds = []

        def sh(self, cmd, timeout=600):
            self.cmds.append(cmd)
            return "DCIM\nPictures\nAndroid\n" + T.END + "\n"
    a = Faux()
    folders = T.phone_folders(a, None)
    note("F3", "dossiers : " + repr(folders) + "\ncommandes : " + repr(a.cmds) + "\n")
    assert any("/storage" in x or "/mnt" in x for x in a.cmds + folders), "seul /sdcard est liste"


def _retour_perso(env, monkeypatch):
    fam = env.tmp / "FAM"
    os.rename(env.tmp / "FAM2", fam)
    monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps({str(fam): {"serial": "F1", "label": "Famille"}}))
    monkeypatch.setenv("TRIPHOTOS_MACHINE_ID", "PERSO")
    return str(fam / "i.db"), str(fam / "Phototheque")


def _annuler(env, capsys, monkeypatch, casser_registre):
    before = snap(env.src)
    mg(env, capsys, "preparer", "--source", env.src, "--reference", env.ref)
    o_ec = mg(env, capsys, "ecarter", "--lot", "1")
    db_a, lib = _retour_perso(env, monkeypatch)
    reg = os.path.join(lib, S.DOSSIER_OUTIL, S.REGISTRE)
    txt = f"registre present apres ecarter : {os.path.isfile(reg)}\n"
    if casser_registre:
        os.remove(reg)
    txt += f"marqueur present : {S.is_marked_P(lib)}\n"
    monkeypatch.setattr("builtins.input", lambda *a: "ANNULER")
    capsys.readouterr()
    try:
        C.main_args(["annuler", "--session", "1", "--db", db_a])
        txt += "annuler : termine\n"
    except SystemExit as e:
        txt += "annuler : SystemExit " + str(e)[:400] + "\n"
    txt += capsys.readouterr().out
    after = set(snap(lib).values())
    lost = set(before.values()) - after
    txt += f"\ncontenus ecartes au PC de travail : {len(set(before.values()))} ; absents de la phototheque apres annuler : {len(lost)}\n"
    return txt, lost


def test_F4a_temoin_annuler_au_pc_perso_garde_les_contenus_confies_par_le_pc_de_travail(env, capsys, monkeypatch):
    txt, lost = _annuler(env, capsys, monkeypatch, False)
    note("F4a", txt)
    assert not lost


def test_F4b_registre_disparu_annuler_au_pc_perso(env, capsys, monkeypatch):
    txt, lost = _annuler(env, capsys, monkeypatch, True)
    note("F4b", txt)
    assert not lost, "registre absent = vide : la base du PC perso ne sait rien des contenus confies par l'autre PC"


def test_F4c_restaurer_sans_complet_contenu_confie_par_l_autre_pc(env, capsys, monkeypatch):
    before = set(snap(env.src).values())
    mg(env, capsys, "preparer", "--source", env.src, "--reference", env.ref)
    mg(env, capsys, "ecarter", "--lot", "1")
    db_a, lib = _retour_perso(env, monkeypatch)
    victim = next(os.path.join(lib, rel) for rel, h in sorted(snap(lib).items()) if h in before)
    os.chmod(victim, 0o666)
    old = os.path.getsize(victim)
    with open(victim, "wb") as f:
        f.write(b"abime")
    capsys.readouterr()
    try:
        M.main(["restaurer", "--db", db_a])
        txt = "restaurer : termine\n"
    except SystemExit as e:
        txt = "restaurer : SystemExit " + str(e)[:400] + "\n"
    txt += capsys.readouterr().out
    note("F4c", f"copie abimee : {old} octets -> 5 octets\n" + txt)
    assert "manquent" in txt, "taille annoncee verifiee, mais la copie abimee (autre taille) n'est pas vue"


def test_F5_abandonner_puis_adopter_au_pc_de_travail(env, capsys, monkeypatch):
    before = snap(env.src)
    mg(env, capsys, "preparer", "--source", env.src, "--reference", env.ref)
    mg(env, capsys, "ecarter", "--lot", "1")
    vols = json.loads(os.environ["TRIPHOTOS_VOLUMES"])
    sans = {k: v for k, v in vols.items() if v["serial"] != "W1"}
    monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps(sans))
    monkeypatch.setattr("builtins.input", lambda *a: "ABANDONNER 1")
    txt = ""
    for etape, a in (("abandonner", ["abandonner", "--lot", "1"]),):
        try:
            txt += etape + " : " + mg(env, capsys, *a)
        except SystemExit as e:
            txt += etape + " : SystemExit " + str(e)[:400] + "\n"
    monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps(vols))
    qroot = os.path.join(env.work, S.QUARANTAINE)
    lots = [dp for dp, _ds, fs in os.walk(qroot) if "index.csv" in fs]
    txt += f"dossiers de lot avec index.csv : {len(lots)}\n"
    for etape, a in (("adopter", ["adopter", lots[0]]), ("remettre lot 1", ["remettre", "--lot", "1"]),
                     ("remettre lot 2", ["remettre", "--lot", "2"]), ("etat", ["etat"])):
        try:
            txt += etape + " : " + mg(env, capsys, *a)
        except SystemExit as e:
            txt += etape + " : SystemExit " + str(e)[:400] + "\n"
    back = snap(env.src)
    txt += f"\nsources revenues a leur place : {len(back)} sur {len(before)}\n"
    note("F5", txt.replace(str(env.tmp), "<tmp>"))
    assert back == before
