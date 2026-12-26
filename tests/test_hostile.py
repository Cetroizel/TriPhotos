"""Relecture hostile : chaque test affirme le comportement SUR ; un echec = defaut reproduit."""
import os, sys, csv, json, shutil, sqlite3, subprocess, hashlib
import pytest
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_classer import (C, TRIER, jpeg, scan, plan, rules, app, retirer, _setup_retrait, _ecart, annuler_reel)
from test_menage import env, mg, M, B, S, K, fstates, files
I = C.I


def sha(p):
    return hashlib.sha256(open(p, "rb").read()).hexdigest()


def shas(d, sauf=()):
    out = {}
    for dp, dn, fs in os.walk(d):
        dn[:] = [x for x in dn if os.path.join(dp, x) not in sauf]
        for f in fs:
            out.setdefault(sha(os.path.join(dp, f)), []).append(os.path.join(dp, f))
    return out


def rescan(db, *roots):
    r = subprocess.run([sys.executable, TRIER, "scan", *map(str, roots), "--db", db], capture_output=True,
                       encoding="utf-8", errors="replace")
    assert r.returncode == 0, r.stderr
    return r.stdout


def suite(tmp_path, db, lib, capsys):
    """Ce que la commande dit de faire ensuite : rescan, plan, reprise de la copie, controle complet."""
    rescan(db, tmp_path / "src", lib)
    plan(tmp_path, db, C.P.REGLES)
    try:
        app(db)
    except SystemExit as e:
        print("appliquer :", str(e.code)[:90])
    capsys.readouterr()
    try:
        K.main_args(["--db", db, "--complet"])
    except SystemExit:
        pass
    o = capsys.readouterr().out
    return [l for l in o.splitlines() if l.startswith("VERDICT")][0], o


@pytest.mark.parametrize("cas", ["intacte", "supprimee", "abimee"])
def test_H1_seul_exemplaire_retire(tmp_path, monkeypatch, capsys, cas):
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    orig = {sha(os.path.join(pv, f)) for f in os.listdir(pv)}
    if cas == "supprimee":
        shutil.rmtree(pv)
    elif cas == "abimee":
        for f in os.listdir(pv):
            p = os.path.join(pv, f); b = bytearray(open(p, "rb").read()); b[-9:-2] = b"\0" * 7; open(p, "wb").write(b)
    capsys.readouterr()
    retirer(db, "--source", pv)
    simu = capsys.readouterr().out
    retirer(db, "--source", pv, "--appliquer")
    out = capsys.readouterr().out
    verdict, o = suite(tmp_path, db, lib, capsys)
    if cas != "intacte":                       # rien n'est retiré : les deux copies restent dans la photothèque
        assert "SEUL EXEMPLAIRE CONNU" in simu and "SEUL EXEMPLAIRE CONNU" in out
        assert os.listdir(travail) == [] and orig <= set(shas(lib))
        return
    ecart = _ecart(travail)
    reste = set(shas(tmp_path, sauf=(ecart,)))
    with capsys.disabled():
        print("\nH1", cas, "| simulation avertit :", any(m in simu.lower() for m in ("introuvable", "seul exemplaire", "source absente")))
        print("  ", [l.strip() for l in out.splitlines() if "l'écart" in l][:1], "|", verdict)
        print("   exemplaires perdus si l'on supprime retires_… comme conseille :", len(orig - reste), "/", len(orig))
    assert not (orig - reste), "le retrait a pris le seul exemplaire sans le dire"


def test_H2_inclure_toujours_ignore(tmp_path, monkeypatch, capsys):
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    t = open(C.P.REGLES, encoding="utf-8").read().replace("inclure_toujours = []", f"inclure_toujours = ['{pv}']")
    open(C.P.REGLES, "w", encoding="utf-8").write(t)
    ps = plan(tmp_path, db, C.P.REGLES)
    avant = ps["G001.JPG"]["action"]
    capsys.readouterr()
    retirer(db, "--source", pv, "--appliquer")
    out = capsys.readouterr().out
    with capsys.disabled():
        print("\nH2 plan (memes regles) :", avant, "| retirer :", [l.strip() for l in out.splitlines() if "mis à l'écart" in l])
    assert "mis à l'écart" not in out, "une photo que les regles GARDENT a ete retiree"


@pytest.mark.parametrize("annule", [False, True])
def test_H3_annuler_efface_la_source_gardee(tmp_path, monkeypatch, capsys, annule):
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    os.makedirs(tmp_path / "src/Telephone")
    tel = tmp_path / "src/Telephone/G001.JPG"
    shutil.copy2(os.path.join(pv, "G001.JPG"), tel)
    rescan(db, tmp_path / "src")
    plan(tmp_path, db, C.P.REGLES)
    app(db)                                              # session 2 : Telephone\G001 « deja present »
    def lignes():
        c = sqlite3.connect(db)
        r = [(s, os.path.relpath(x, tmp_path / "src"), st) for s, x, st in c.execute(
            "SELECT session, src, status FROM journal WHERE src LIKE '%G001%' ORDER BY rowid")]
        c.close(); return r
    l1 = lignes()
    if annule:
        annuler_reel(["annuler", "--session", "1", "--db", db])
    l2 = lignes()
    capsys.readouterr()
    retirer(db, "--source", pv, "--appliquer")
    out = capsys.readouterr().out
    with capsys.disabled():
        print("\nH3 annuler avant =", annule, "\n   avant", l1, "\n   apres", l2, "\n  ",
              [l.strip() for l in out.splitlines() if "CONSERV" in l or "mis à l'écart" in l])
    assert "que tes règles gardent : CONSERVÉ" in out if annule else "sert aussi à une source gardée" in out
    assert any(f.endswith("G001.JPG") for _, _, fs in os.walk(tmp_path / "src/Telephone") for f in fs)


def test_H4_remettre_apres_changement_de_lettre(tmp_path, monkeypatch, capsys):
    E, F = tmp_path / "E", tmp_path / "F"
    E.mkdir()
    monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps({str(E): {"serial": "AAAA", "label": "T"}}))
    db, lib, travail, pv = _setup_retrait(E, monkeypatch)
    retirer(db, "--source", pv, "--appliquer")
    nom = os.path.basename(_ecart(travail))
    try:
        os.rename(E, F)
    except OSError as ex:                       # fichier tenu ouvert par le processus de test : meme etat, par copie
        with capsys.disabled():
            print("\nH4 rename refuse :", type(ex).__name__, "-> copie de l'arbre")
        shutil.copytree(E, F); shutil.rmtree(E, ignore_errors=True)
    monkeypatch.setenv("TRIPHOTOS_VOLUMES", json.dumps({str(F): {"serial": "AAAA", "label": "T"}}))
    monkeypatch.setattr(C.P, "TRAVAIL", str(F / "TriPhotos/travail"))
    monkeypatch.setattr(C.P, "REGLES", str(F / "regles.toml"))
    capsys.readouterr()
    try:
        retirer(str(F / "i.db"), "--remettre", str(F / "TriPhotos/travail" / nom)); err = ""
    except SystemExit as e:
        err = str(e.code)
    out = capsys.readouterr().out
    with capsys.disabled():
        print("\nH4", out.replace(str(tmp_path), "…").strip()[:500], "\n   refus :", err.replace(str(tmp_path), "…"))
    assert "2  remis à sa place" in out


@pytest.mark.parametrize("avec_retrait", [False, True])
def test_H5_lien_dur_dossier_exclu(tmp_path, monkeypatch, capsys, avec_retrait):
    if avec_retrait:
        db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    else:
        jpeg(tmp_path / "src/DCIM/IMG_A.jpg", DateTimeOriginal="2019:06:15 14:00:00", Model="Pixel 7")
        pv = str(tmp_path / "src/Projets vidéo"); lib = tmp_path / "Phototheque"
        jpeg(os.path.join(pv, "G001.JPG"), color=(9, 9, 9), DateTimeOriginal="2013:01:01 00:00:00", Model="HERO")
        rg = rules(tmp_path, racine=str(lib))
        t = open(rg, encoding="utf-8").read().replace("exclure_dossiers = [", f"exclure_dossiers = ['{pv}', ", 1)
        open(rg, "w", encoding="utf-8").write(t); monkeypatch.setattr(C.P, "REGLES", rg)
        db = str(tmp_path / "i.db")
    os.makedirs(tmp_path / "src/Vacances")
    v = tmp_path / "src/Vacances/plage.jpg"
    os.link(os.path.join(pv, "G001.JPG"), v)
    if avec_retrait:
        retirer(db, "--source", pv, "--appliquer")
        sc = ""
    else:
        sc = rescan(db, tmp_path / "src")
        plan(tmp_path, db, C.P.REGLES); app(db)
    verdict, o = suite(tmp_path, db, lib, capsys)
    dedans = sha(v) in shas(lib)
    with capsys.disabled():
        print("\nH5 retrait =", avec_retrait, "| Vacances\\plage.jpg dans la phototheque :", dedans, "|", verdict)
        print("  ", [l.strip() for l in sc.splitlines() if "double" in l or "cause" in l])
    assert dedans or "INCOMPLET" in verdict


def test_H6_ctrl_c_pendant_retirer(tmp_path, monkeypatch, capsys):
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    vrai = S.deplacer_sans_ecraser
    def coupe(a, b):
        vrai(a, b); raise KeyboardInterrupt
    monkeypatch.setattr(S, "deplacer_sans_ecraser", coupe)
    capsys.readouterr()
    with pytest.raises(BaseException) as e:
        retirer(db, "--source", pv, "--appliquer")
    o1 = capsys.readouterr().out
    monkeypatch.setattr(S, "deplacer_sans_ecraser", vrai)
    c = sqlite3.connect(db); st = sorted(s for (s,) in c.execute("SELECT status FROM journal")); c.close()
    ecart = _ecart(travail)
    retirer(db, "--source", pv)
    o2 = capsys.readouterr().out
    retirer(db, "--remettre", ecart)
    o3 = capsys.readouterr().out
    with capsys.disabled():
        print("\nH6", type(e.value).__name__, "| journal", st, "| dossier retires_ nomme a l'ecran :", "retires_" in o1)
        print("   relance :", [l.strip() for l in o2.splitlines() if "absent" in l], "| remettre :", [l.strip() for l in o3.splitlines() if "remis" in l])
    assert "2013" in " ".join(p for v in shas(lib).values() for p in v)


def test_H7_audio_sorti_du_plan_sans_etre_compte(tmp_path, monkeypatch, capsys):
    import wave
    d = tmp_path / "src/node_modules"
    jpeg(d / "a.jpg")
    with wave.open(str(d / "memo.wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000); w.writeframes(b"\1\2" * 8000)
    db = str(tmp_path / "i.db")
    monkeypatch.setattr(I, "SKIP_DIRS", I.SKIP_DIRS - {"node_modules"})
    I.main_args(["scan", str(tmp_path / "src"), "--db", db])
    monkeypatch.setattr(I, "SKIP_DIRS", I.SKIP_DIRS | {"node_modules"})
    capsys.readouterr()
    I.main_args(["scan", str(tmp_path / "src"), "--db", db])
    o = capsys.readouterr().out
    assert "2 média(s)" in o


def test_H8_compagnon_purge_alors_que_sa_photo_est_gardee(env, monkeypatch, capsys):
    src = sorted(p for v in shas(env.src).values() for p in v if p.lower().endswith(".jpg"))[0]
    xmp = os.path.splitext(src)[0] + ".xmp"
    open(xmp, "w").write("<x:xmpmeta>reglages</x:xmpmeta>")
    mg(env, capsys, "preparer", "--source", env.src)
    mg(env, capsys, "ecarter", "--lot", "1")
    B.main([env.bk, "--db", env.db])
    monkeypatch.setenv("TRIPHOTOS_BOOT", "3000")
    B.main(["--verifier", env.bk, "--db", env.db])
    c = sqlite3.connect(env.db)
    s, g = c.execute("SELECT sha, garant FROM menage_fichiers WHERE src=? AND role='media'", (src,)).fetchone()
    c.close()
    os.chmod(g, 0o666)
    with open(g, "ab") as f:
        f.write(b"x")
    from datetime import datetime, timedelta
    monkeypatch.setattr(M, "maintenant", lambda: datetime.now() + timedelta(days=8))
    monkeypatch.setattr(M, "_tty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda *a: "PURGER 1")
    capsys.readouterr()
    out = mg(env, capsys, "purger", "--lot", "1")
    et = fstates(env)
    k = os.path.relpath(src, env.tmp); kx = os.path.relpath(xmp, env.tmp)
    with capsys.disabled():
        print("\nH8 photo :", et[k], "| compagnon :", et[kx], "|", [l.strip() for l in out.splitlines() if "GARD" in l])
    assert not (et[k][0] == "ecarte" and et[kx][0] == "purge")


def test_H9_formats_ignores(tmp_path, capsys):
    ech = {"a.jxl": b"\xff\x0a" + b"\0" * 64, "b.jxl": b"\0\0\0\x0cJXL \r\n\x87\n" + b"\0" * 64, "c.flv": b"FLV\x01\x05\0\0\0\x09" + b"\0" * 64,
           "d.psd": b"8BPS\0\1" + b"\0" * 64, "e.zip": b"PK\x03\x04" + b"\0" * 64, "f.insp": b"\xff\xd8\xff\xe1" + b"\0" * 64}
    r = {}
    for n, b in ech.items():
        p = tmp_path / n; p.write_bytes(b); r[n] = I.classify_kind(n, os.path.splitext(n)[1], I.sniff(str(p)))
    assert (r["a.jxl"], r["b.jxl"], r["c.flv"], r["d.psd"], r["e.zip"]) == (I.TO_IDENTIFY, "image", "video", "autre", "autre")
    assert {".psd", ".zip"} <= I.NON_GERES_EXT


def test_H11_photo_dans_travail_jamais_annoncee(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(C.P, "TRAVAIL", str(tmp_path / "src/TriPhotos/travail"))
    jpeg(tmp_path / "src/TriPhotos/travail/vacances.jpg", color=(3, 3, 3)); jpeg(tmp_path / "src/b.jpg")
    db = str(tmp_path / "i.db")
    I.main_args(["scan", str(tmp_path / "src"), "--db", db])
    o = capsys.readouterr().out
    c = sqlite3.connect(db); n = c.execute("SELECT count(*) FROM files").fetchone()[0]; e = c.execute("SELECT count(*) FROM errors").fetchone()[0]; c.close()
    with capsys.disabled():
        print("\nH11 fichiers inventories :", n, "| erreurs notees :", e, "| ecran parle de dossier saute :", "saut" in o.lower().replace("comptage saut", ""))
    assert e or "saut" in o.lower()


def _verdict(db, capsys):
    capsys.readouterr()
    try:
        K.main_args(["--db", db, "--complet"])
    except SystemExit:
        pass
    return next(x for x in capsys.readouterr().out.splitlines() if x.startswith("VERDICT"))


def test_H14_plan_d_avant_la_mise_a_jour_jamais_complet(tmp_path, monkeypatch, capsys):
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    os.makedirs(tmp_path / "src/Vacances")
    os.link(os.path.join(pv, "G001.JPG"), tmp_path / "src/Vacances/plage.jpg")
    suite(tmp_path, db, lib, capsys)
    c = sqlite3.connect(db)                                      # base telle que l'ancienne version l'aurait laissée
    c.execute("UPDATE runs SET alias=NULL"); c.execute("DELETE FROM alias"); c.commit(); c.close()
    assert not _verdict(db, capsys).startswith("VERDICT : COMPLET")


def test_H15_lien_dur_dont_l_autre_nom_a_disparu(tmp_path, monkeypatch, capsys):
    lib = tmp_path / "Phototheque"
    jpeg(tmp_path / "A/IMG_A.jpg", DateTimeOriginal="2019:06:15 14:00:00", Model="Pixel 7")
    jpeg(tmp_path / "A/G001.JPG", color=(9, 9, 9), DateTimeOriginal="2013:01:01 00:00:00", Model="HERO")
    jpeg(tmp_path / "B/IMG_B.jpg", color=(90, 9, 9), DateTimeOriginal="2018:06:15 14:00:00", Model="Pixel 7")
    os.link(tmp_path / "A/G001.JPG", tmp_path / "B/plage.jpg")
    monkeypatch.setattr(C.P, "REGLES", rules(tmp_path, racine=str(lib)))
    db = str(tmp_path / "i.db")
    rescan(db, tmp_path / "A", tmp_path / "B")
    c = sqlite3.connect(db)
    autre, cible = c.execute("SELECT path, cible FROM alias").fetchone()
    rac = c.execute("SELECT root FROM files WHERE path=?", (cible,)).fetchone()[0]
    c.close()
    h = sha(autre)
    os.remove(cible)
    rescan(db, rac)
    plan(tmp_path, db, C.P.REGLES); app(db)
    rescan(db, rac, lib)
    plan(tmp_path, db, C.P.REGLES)
    assert h not in shas(lib) and not _verdict(db, capsys).startswith("VERDICT : COMPLET")
    rescan(db, tmp_path / "A", tmp_path / "B")                   # ce que le message demande suffit
    plan(tmp_path, db, C.P.REGLES); app(db)
    rescan(db, tmp_path / "A", tmp_path / "B", lib)
    plan(tmp_path, db, C.P.REGLES)
    assert h in shas(lib) and _verdict(db, capsys).startswith("VERDICT : COMPLET")


def test_H16_annuler_garde_le_seul_exemplaire(tmp_path, monkeypatch, capsys):
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    srcs = [os.path.join(dp, f) for dp, _, fs in os.walk(pv) for f in fs]
    hs = {sha(p) for p in srcs}
    avant = hs & set(shas(lib))
    for p in srcs:
        os.remove(p)
    c = I.open_db(db, create=False)
    for (s,) in c.execute("SELECT id FROM sessions WHERE annulee IS NULL").fetchall():
        C.annuler_session(c, s)
    c.close()
    assert avant and avant <= set(shas(lib)) and "SEUL EXEMPLAIRE CONNU" in capsys.readouterr().out


def test_H17_sous_dossier_de_photos_nomme_retires(tmp_path):
    import csv
    ecart = tmp_path / "travail" / "retires_20261226_101010"
    f = ecart / "P1" / "retires_du_salon" / "a.jpg"
    os.makedirs(f.parent); f.write_bytes(b"x")
    with open(ecart / C.MANIFESTE_RETRAIT, "w", newline="", encoding="utf-8-sig") as m:
        w = csv.writer(m, delimiter=";")
        w.writerow(["phototheque", "ecart", "racine"]); w.writerow(["L/a.jpg", str(f), "L"])
    assert C._key(C._lire_retrait(str(ecart))[0]["cible"]) == C._key(str(f))


def test_H18_registres_disparus_une_inscription_ne_repart_pas_de_zero(tmp_path):
    from tri_photos import socle as S
    lib = str(tmp_path / "Lib")
    S.poser_marqueur_P(lib, "x")
    S._inscrire(lib, ["a" * 64 + "\t1\tL1\tx"])
    d = os.path.join(lib, S.DOSSIER_OUTIL)
    os.remove(os.path.join(d, S.REGISTRE))
    assert S._etats_registre(d) == {"a" * 64: "confie"}          # le double suffit
    os.remove(os.path.join(d, S.REGISTRE_SECOURS))
    with pytest.raises(S.RegistreIllisible):
        S._inscrire(lib, ["b" * 64 + "\t1\tL2\tx"])


def test_H19_source_en_lecture_seule(tmp_path):
    import stat
    ro, lib = tmp_path / "src/DCIM/IMG_RO.jpg", tmp_path / "Phototheque"
    jpeg(ro, DateTimeOriginal="2019:06:15 14:00:00")
    os.chmod(ro, stat.S_IREAD)
    try:
        db = scan(tmp_path, tmp_path / "src")
        plan(tmp_path, db, rules(tmp_path, racine=str(lib)))
        c = sqlite3.connect(db)
        d = c.execute("SELECT dest FROM plan WHERE action='copier'").fetchone()[0]
        c.close()
        os.makedirs(os.path.dirname(d))
        shutil.copy2(ro, d + C.PART)                             # laissé par l'ancienne version, en lecture seule
        app(db)
        assert sha(d) == sha(ro) and not os.path.exists(d + C.PART)
        assert not os.access(ro, os.W_OK)                        # la source n'a pas changé
    finally:
        os.chmod(ro, stat.S_IWRITE | stat.S_IREAD)


def test_H20_coupure_entre_placement_et_journal(tmp_path, monkeypatch):
    jpeg(tmp_path / "src/DCIM/IMG_A.jpg", DateTimeOriginal="2019:06:15 14:00:00")
    db = scan(tmp_path, tmp_path / "src")
    plan(tmp_path, db, rules(tmp_path, racine=str(tmp_path / "Phototheque")))

    def coupure(*a):
        raise KeyboardInterrupt
    with monkeypatch.context() as m:
        m.setattr(C, "_copy_birthtime", coupure)
        with pytest.raises(SystemExit):
            app(db)
    app(db)
    c = sqlite3.connect(db)
    assert [s for (s,) in c.execute("SELECT status FROM journal")] == ["copie"]
    c.close()


def test_H24_reprise_sans_la_source_garde_la_trace(tmp_path, monkeypatch):
    src = tmp_path / "src/DCIM/IMG_A.jpg"
    jpeg(src, DateTimeOriginal="2019:06:15 14:00:00")
    db = scan(tmp_path, tmp_path / "src")
    plan(tmp_path, db, rules(tmp_path, racine=str(tmp_path / "Phototheque")))

    def coupure(*a):
        raise KeyboardInterrupt
    with monkeypatch.context() as m:
        m.setattr(C, "_copy_birthtime", coupure)
        with pytest.raises(SystemExit):
            app(db)
    os.rename(tmp_path / "src", tmp_path / "src_debranche")
    try:
        app(db)
    except SystemExit:
        pass
    os.rename(tmp_path / "src_debranche", tmp_path / "src")
    c = sqlite3.connect(db)
    d, sha = c.execute("SELECT dest, sha256 FROM journal WHERE status='en_cours'").fetchone()
    assert sha and os.path.exists(d)
    c.close()
    app(db)                                              # session 2 : elle compte sur ce fichier et en hérite
    annuler_reel(["annuler", "--db", db, "--session", "1", "--oui"])
    assert os.path.exists(d)
    annuler_reel(["annuler", "--db", db, "--session", "2", "--oui"])
    assert not os.path.exists(d) and os.path.exists(src)


@pytest.mark.parametrize("a_la_main", [True, False])
def test_H22_coupure_pendant_la_copie(tmp_path, monkeypatch, capsys, a_la_main):
    """La ligne est soldée, pas doublée ; un fichier posé à la main entre-temps n'est jamais supprimé par annuler."""
    src = tmp_path / "src/DCIM/IMG_A.jpg"
    jpeg(src, DateTimeOriginal="2019:06:15 14:00:00")
    db = scan(tmp_path, tmp_path / "src")
    plan(tmp_path, db, rules(tmp_path, racine=str(tmp_path / "Phototheque")))
    c = sqlite3.connect(db)
    d = c.execute("SELECT dest FROM plan WHERE action='copier'").fetchone()[0]
    c.close()

    def coupure(*a, **k):
        raise KeyboardInterrupt
    with monkeypatch.context() as m:
        m.setattr(C.shutil, "copy2", coupure)
        with pytest.raises(SystemExit):
            app(db)
    if a_la_main:
        shutil.copy2(src, d)
    app(db)
    c = sqlite3.connect(db)
    assert [s for (s,) in c.execute("SELECT status FROM journal")] == ["deja_present" if a_la_main else "copie"]
    c.close()
    annuler_reel(["annuler", "--db", db, "--session", "1", "--oui"])
    assert os.path.exists(d) == a_la_main and os.path.exists(src)


@pytest.mark.parametrize("ancienne", [False, True])
def test_H23_essai_complet_gare_ne_bloque_pas_la_vraie(tmp_path, ancienne):
    jpeg(tmp_path / "src/DCIM/IMG_A.jpg", DateTimeOriginal="2019:06:15 14:00:00")
    db = scan(tmp_path, tmp_path / "src")
    plan(tmp_path, db, rules(tmp_path, racine=str(tmp_path / "Phototheque")))
    app(db, "--racine", str(tmp_path / "essai"))
    c = sqlite3.connect(db)
    c.execute("UPDATE sessions SET racine='[disque débranché KKK1]\\essai'")
    if ancienne:                                         # session d'avant la colonne
        c.execute("UPDATE sessions SET racine_origine=NULL")
    c.commit()
    c.close()
    app(db)
    assert os.path.isdir(tmp_path / "Phototheque")


def test_H21_pas_de_seconde_phototheque_quand_le_disque_est_debranche(tmp_path):
    lib = tmp_path / "Phototheque"
    jpeg(tmp_path / "src/DCIM/IMG_A.jpg", DateTimeOriginal="2019:06:15 14:00:00")
    db = scan(tmp_path, tmp_path / "src")
    plan(tmp_path, db, rules(tmp_path, racine=str(lib)))
    c = sqlite3.connect(db)
    app(db)
    c = sqlite3.connect(db)
    c.execute("UPDATE sessions SET racine='[disque débranché AAA1]\\Phototheque'"); c.commit(); c.close()
    with pytest.raises(SystemExit) as e:
        app(db)
    assert "disque débranché" in str(e.value) and "--forcer" in str(e.value)


@pytest.mark.parametrize("cas", ["intactes", "source_disparue", "intrus"])
def test_H12_verifier_avant_de_supprimer_le_retrait(tmp_path, monkeypatch, capsys, cas):
    """« retirer --verifier » ne répond SANS PERTE que si chaque fichier à l'écart a un autre exemplaire intact."""
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    retirer(db, "--source", pv, "--appliquer")
    ecart = _ecart(travail)
    if cas == "source_disparue":
        os.remove(os.path.join(pv, "G001.JPG"))
    elif cas == "intrus":
        open(os.path.join(ecart, "ajoute.txt"), "w").write("x")
    avant = shas(ecart)
    capsys.readouterr()
    if cas == "intactes":
        retirer(db, "--verifier", ecart)
        assert "SANS PERTE" in capsys.readouterr().out
    else:
        with pytest.raises(SystemExit) as e:
            retirer(db, "--verifier", ecart)
        assert "NE SUPPRIME PAS" in str(e.value)
    assert shas(ecart) == avant                                  # lecture seule


def test_H13_remettre_refuse_un_contenu_change(tmp_path, monkeypatch, capsys):
    db, lib, travail, pv = _setup_retrait(tmp_path, monkeypatch)
    retirer(db, "--source", pv, "--appliquer")
    ecart = _ecart(travail)
    f = next(os.path.join(dp, x) for dp, _, fs in os.walk(ecart) for x in fs if x.upper().endswith(".JPG"))
    open(f, "ab").write(b"x")
    capsys.readouterr()
    retirer(db, "--remettre", ecart)
    out = capsys.readouterr().out
    assert "contenu CHANGÉ" in out and "1  remis à sa place" in out and os.path.isfile(f)
