"""assistant — `python trier.py` sans argument : un menu qui déroule tout, pas à pas.

Il ne contient AUCUNE logique de tri : il lit l'état de la base (sans la modifier), propose
l'étape suivante, et lance les mêmes commandes que celles qu'on tape à la main.
Rien n'est écrit sans confirmation (« non » par défaut).
"""
import os
import re
import sys
import json
import shutil
import sqlite3
import argparse
import importlib
import pathlib
import time
from datetime import datetime

from . import socle as _S_
from . import chemins as P
from . import volumes as V

OUI = ("o", "oui", "y", "yes")


class Quit(Exception):
    """Fin de l'entrée (Ctrl+Z / Ctrl+D) ou « 0 » : on sort proprement."""


class Back(Exception):
    """Ctrl+C dans un menu : retour au menu principal."""


# ----------------------------------------------------------------------------- saisie

def ask(prompt):
    try:
        return input(prompt).strip()
    except EOFError:
        # Windows : Ctrl+C pendant input() donne d'abord EOFError, puis le KeyboardInterrupt arrive
        # un instant après (sinon : trace « Exception ignored … threading » à la sortie).
        try:
            time.sleep(0.3)
        except KeyboardInterrupt:
            print()
            raise Back()
        raise Quit()
    except KeyboardInterrupt:
        print()
        raise Back()


def yes(prompt, default=False):
    rep = ask(f"{prompt} [{'O/n' if default else 'o/N'}] ").lower()
    return default if not rep else rep in OUI


def choose(title, options, allow_back=True):
    """options : liste de (clé, libellé). Renvoie la clé choisie, ou None (retour)."""
    print(f"\n{title}")
    for i, (_, label) in enumerate(options, 1):
        print(f"  {i}  {label}")
    if allow_back:
        print("  0  Retour")
    while True:
        rep = ask("Ton choix (numéro, 0 = retour) : " if allow_back else "Ton choix (numéro) : ")
        if allow_back and rep in ("0", ""):
            return None
        if rep.isdigit() and 1 <= int(rep) <= len(options):
            return options[int(rep) - 1][0]
        print(f"  Tape un nombre entre {0 if allow_back else 1} et {len(options)}.")


def clean_path(raw):
    """Chemin collé depuis l'Explorateur : guillemets, espaces, « E: » -> « E:\\ », ~."""
    p = raw.strip().strip('"').strip("'").strip()
    if not p:
        return ""
    if re.fullmatch(r"[A-Za-z]:", p):
        p += "\\"
    p = os.path.expanduser(p)
    if len(p) > 3 and p[-1] in "\\/":
        p = p.rstrip("\\/")
    return p


def ask_path(prompt, must_exist=True):
    while True:
        raw = ask(prompt)
        if not raw:
            return None
        p = clean_path(raw)
        if must_exist and not os.path.isdir(p):
            print(f"  Dossier introuvable : {p}  (Entrée vide pour revenir)")
            continue
        return os.path.abspath(p)


def ask_number(prompt, default, lo, hi):
    while True:
        rep = ask(f"{prompt} [{default}] ").replace(",", ".")
        if not rep:
            return default
        try:
            v = float(rep)
            if lo <= v <= hi:
                return v
        except ValueError:
            pass
        print(f"  Un nombre entre {lo} et {hi}.")


# ----------------------------------------------------------------------------- lancer une commande

def run(module, argv):
    """Lance une commande existante ; ses erreurs (sys.exit) et Ctrl+C reviennent au menu."""
    mod = importlib.import_module(f"tri_photos.{module}")
    print()
    from . import journal
    journal.reinitialiser()
    try:
        (mod.main_args if hasattr(mod, "main_args") else mod.main)(argv)
        return 0
    except SystemExit as e:
        if isinstance(e.code, str):
            print(e.code)
            _journal_vu()
            return 1
        if e.code:
            _journal_vu()
        return e.code or 0
    except KeyboardInterrupt:
        print("\nInterrompu. Relance la même action pour reprendre.")
        _journal_vu()
        return 130
    except EOFError:
        print("\n(entrée fermée : retour au menu)")
        return 1
    except Exception as e:                               # noqa: BLE001 — jamais de trace, jamais de chemin
        from . import journal
        print(f"\nErreur inattendue : {journal.expliquer(e)}. Retour au menu ; rien d'autre n'a été lancé.")
        _journal_vu()
        return 1


def _journal_vu():
    """Où trouver le détail de la commande qui vient de s'arrêter (le journal reste sur cet ordinateur)."""
    from . import journal
    p = journal.dernier()
    if p:
        print(f"(détail dans le journal : {p})")


def pause():
    ask("\n(Entrée pour revenir au menu) ")


def open_in_explorer(path):
    if _S_.windows_reel() and os.path.exists(path):
        try:
            os.startfile(path)                     # noqa: S606 (ouvre l'Explorateur / l'application)
            return
        except OSError:
            pass
    print(f"  Emplacement : {path}")


# ----------------------------------------------------------------------------- état (lecture seule)

def free_space(path):
    """Place libre sur le disque de path (dossier pas encore créé : son premier parent existant)."""
    p = os.path.abspath(path or ".")
    while p and not os.path.isdir(p):
        parent = os.path.dirname(p)
        if parent == p:
            return None
        p = parent
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return None


def no_room(st):
    """Message si la copie réelle complète ne tient pas sur le disque de destination."""
    if st["libre"] is None or not st["besoin"] or st["libre"] >= st["besoin"] + 2 * 2**30:
        return None
    return (f"la destination n'a que {st['libre'] / 2**30:.0f} Go libres pour {st['besoin'] / 2**30:.0f} Go à copier : "
            "choisis une destination sur un disque plus grand (Plan > « Changer la destination »), "
            "ou avance année par année si elles tiennent")


def ro_uri(path):
    """URI SQLite en lecture seule ; « # » ou « % » dans le chemin ne la cassent pas."""
    return pathlib.Path(os.path.abspath(path)).as_uri() + "?mode=ro"


def tools():
    from . import outils
    return outils.present()


def rules_racine(regles):
    """(racine, définie ?, message d'erreur) d'après regles.toml, sans jamais quitter."""
    try:
        from .classer import Rules
        r = Rules(regles)
        return r.racine, r.racine_ok, None
    except SystemExit as e:
        return None, False, str(e.code)
    except Exception as e:                       # noqa: BLE001
        return None, False, f"{type(e).__name__}"


def state(db_path, regles):
    st = {"db": os.path.isfile(db_path), "sources": [], "phones": [], "interrupted": None, "last_scan": None,
          "plan": None, "plan_stale": False, "essais": [], "reels": [], "reel_en_cours": None,
          "controle": None, "reel_annee": None, "besoin": 0, "libre": None, "racine": None, "racine_ok": False, "regles_err": None}
    st["racine"], st["racine_ok"], st["regles_err"] = rules_racine(regles)
    if not st["db"]:
        return st
    db = _S_.connecter(ro_uri(db_path), uri=True, timeout=30)
    has = {t for (t,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "runs" in has:
        roots, phones = [], set()
        for rid, roots_json, fin in db.execute("SELECT id, roots, finished FROM runs ORDER BY id"):
            for r in json.loads(roots_json or "[]"):
                if r.startswith("android://"):
                    phones.add(r[len("android://"):].split("/", 1)[0])
                elif r not in roots:
                    roots.append(r)
        st["sources"], st["phones"] = roots, sorted(phones)
        last = db.execute("SELECT id, roots, finished FROM runs ORDER BY id DESC LIMIT 1").fetchone()
        if last and last[2] is None:
            st["interrupted"] = json.loads(last[1] or "[]")
        st["last_scan"] = db.execute("SELECT MAX(COALESCE(finished, started)) FROM runs").fetchone()[0]
    if "plan_info" in has:
        info = dict(db.execute("SELECT cle, valeur FROM plan_info").fetchall())
        n = db.execute("SELECT COUNT(*) FROM plan WHERE action='copier'").fetchone()[0] if "plan" in has else 0
        if info.get("cree") and n:
            st["plan"] = info
            st["plan_stale"] = (st["last_scan"] or "") > info["cree"]
            try:
                ep = db.execute("SELECT valeur FROM meta WHERE cle='inventaire'").fetchone()
                st["plan_stale"] = st["plan_stale"] or int(ep[0] if ep else 0) > int(info.get("epoque_inventaire", "-1"))
            except (sqlite3.Error, ValueError):
                st["plan_stale"] = True
            st["besoin"] = db.execute("SELECT COALESCE(SUM(size), 0) FROM plan WHERE action='copier'").fetchone()[0]
            st["libre"] = free_space(info.get("racine", ""))
    if "sessions" in has:
        for sid, rac, fin, started, filtre in db.execute(
                "SELECT id, racine, finished, started, filtre FROM sessions WHERE annulee IS NULL ORDER BY id"):
            try:
                f = json.loads(filtre or "{}")
            except ValueError:
                f = {}
            essai = bool(f.get("echantillon"))                 # un essai = un ÉCHANTILLON, quelle que soit sa racine
            (st["essais"] if essai else st["reels"]).append((sid, rac, fin, started, f))
            if not essai and fin is None:
                st["reel_en_cours"] = sid
                st["reel_annee"] = f.get("annee")
    if "controles" in has:
        row = db.execute("""SELECT at, mode, complet, plan_cree, reste, racine FROM controles
                            ORDER BY id DESC LIMIT 1""").fetchone()
        if row:
            st["controle"] = {"at": row[0], "mode": row[1], "complet": bool(row[2]), "plan_cree": row[3],
                              "reste": row[4] or 0, "racine": row[5]}
    db.close()
    return st


def recommend(st, t=None):
    """Clé du menu à mettre en avant, et pourquoi."""
    if t is not None and not t.get("exiftool", True) and (not st["db"] or not st["sources"]):
        return "installer", "exiftool est nécessaire pour inventorier : installe-le d'abord"
    if st["regles_err"]:
        return "plan", "regles.toml contient une erreur"
    if not st["db"] or not (st["sources"] or st["phones"]):
        return "inventaire", "commence par inventorier tes photos"
    if st["interrupted"]:
        return "reprendre", "le dernier scan a été interrompu"
    if not st["plan"] or st["plan_stale"]:
        return "plan", "le plan est à faire (ou à refaire après un scan)"
    if st["reel_en_cours"]:
        return "appliquer", f"la copie réelle (session {st['reel_en_cours']}) a été interrompue : la reprendre"
    if not st["reels"]:
        room = no_room(st) if st["essais"] else None
        if room:
            return "plan", room
        return "appliquer", "essai réversible d'abord, puis copie réelle" if not st["essais"] else \
            "l'essai est fait : regarde-le, puis copie réelle"
    c = st["controle"]
    same_plan = c and (c["plan_cree"] or "") >= st["plan"]["cree"] and \
        os.path.normcase(c["racine"] or "") == os.path.normcase(st["plan"].get("racine", ""))
    if same_plan and c["reste"]:
        return "appliquer", f"le dernier contrôle a trouvé {c['reste']} contenus à copier : copie réelle"
    if not same_plan or not c["complet"]:
        return "controle", "vérifie que tout est dans la photothèque (contrôle complet)"
    return "souvenirs", "tout est classé et vérifié"


def summary(st, t):
    parts = []
    if not st["db"]:
        parts.append("aucune base (rien d'inventorié)")
    else:
        parts.append(f"{len(st['sources'])} source(s) scannée(s)")
        if st["phones"]:
            parts.append(f"{len(st['phones'])} téléphone(s)")
        if st["interrupted"]:
            parts.append("⚠ dernier scan interrompu")
        parts.append("pas de plan" if not st["plan"] else "plan PÉRIMÉ" if st["plan_stale"] else "plan à jour")
        if st["essais"]:
            parts.append(f"{len(st['essais'])} essai(s)")
        if st["reels"]:
            parts.append("copie réelle " + ("INTERROMPUE" if st["reel_en_cours"] else "faite"))
        c = st["controle"]
        if c:
            if st["plan"] and os.path.normcase(c.get("racine") or "") != os.path.normcase(st["plan"].get("racine", "")):
                parts.append("dernier contrôle : sur l'essai")
            elif c["complet"]:
                parts.append("contrôle : COMPLET")
            else:
                parts.append(f"dernier contrôle : {c['mode']}, " + (f"{c['reste']} à copier" if c["reste"] else "pas COMPLET"))
    dest = st["racine"] if st["racine_ok"] else "NON DÉFINIE"
    if st["racine_ok"]:
        free = free_space(st["racine"])
        if free is not None:
            dest += f"   ({free / 2**30:.0f} Go libres" + (f", {st['besoin'] / 2**30:.0f} Go à copier selon le plan)"
                                                       if st["besoin"] else ")")
    print("\n" + "=" * 78)
    print("TriPhotos — " + " · ".join(parts))
    print(f"Destination : {dest}")
    print("Outils : " + " · ".join(f"{k} {'OK' if v else 'ABSENT'}" for k, v in t.items()))
    if st["regles_err"]:
        print(f"⚠ regles.toml : {st['regles_err']}")


# ----------------------------------------------------------------------------- actions

class Assistant:
    def __init__(self, db, regles):
        self.db, self.regles = db, regles
        self.dbarg = [] if os.path.normcase(os.path.abspath(db)) == os.path.normcase(P.DB) else ["--db", db]

    # --- inventaire
    def inventaire(self, t):
        k = choose("Inventorier quoi ?", [("pc", "Ce PC (ton dossier personnel, ou tout le disque système)"),
                                         ("disque", "Un disque externe"),
                                         ("tel", "Un téléphone Android (câble USB, débogage USB activé)"),
                                         ("dossier", "Un dossier précis")])
        if k is None:
            return
        if k in ("pc", "disque", "dossier") and not t["exiftool"]:
            print("exiftool est absent : menu « Installer les outils manquants » (ou « python trier.py installer »), puis rouvre PowerShell.")
            return
        if k == "tel":
            return self.telephone(t)
        if k == "pc":
            home = os.path.expanduser("~")
            sysdrive = os.environ.get("SystemDrive", "C:") + "\\"
            w = choose("Quelle partie du PC ?", [("home", f"Ton dossier personnel : {home}"),
                                                ("sys", f"Tout le disque {sysdrive} (sauf Windows et les programmes)")])
            if w is None:
                return
            if w == "home":
                return self.scan([home])
            ex = [os.path.join(sysdrive, d) for d in ("Windows", "Program Files", "Program Files (x86)")]
            return self.scan([sysdrive], ex)
        if k == "disque":
            return self.disque_externe()
        p = ask_path("Dossier à inventorier (glisse-le ou colle son chemin, Entrée = retour) : ")
        if p:
            self.scan([p])

    def disque_externe(self):
        ls = V.letters()
        sysdrive = os.path.normcase(os.environ.get("SystemDrive", "C:") + "\\")
        opts = []
        for m, v in sorted(ls.items()):
            if os.path.normcase(m) == sysdrive or v is None:
                continue
            try:
                du = shutil.disk_usage(m)
                size = f"{du.total / 2**30:.0f} Go, {du.used / 2**30:.0f} Go utilisés"
            except OSError:
                size = "taille inconnue"
            opts.append((m, f"{m}  « {v.get('label') or 'sans nom'} »  ({size})"))
        if not opts:
            print("Aucun disque externe détecté. Branche-le, attends qu'il apparaisse dans l'Explorateur,")
            p = ask_path("ou colle le chemin du disque (ex. E:) — Entrée = retour : ")
            if p:
                self.scan([p])
            return
        m = choose("Quel disque ?", opts)
        if m:
            self.scan([m])

    def scan(self, roots, exclure=()):
        print("Inventaire (lecture seule : rien n'est modifié) de :\n  " + "\n  ".join(roots))
        if not yes("Lancer ?", default=True):
            return
        argv = ["scan", *roots, *self.dbarg]
        for e in exclure:
            argv += ["--exclure", e]
        run("inventaire", argv)
        pause()

    def telephone(self, t):
        if not t["adb"]:
            print("adb est absent : menu « Installer les outils manquants » (ou « python trier.py installer »), puis rouvre PowerShell.")
            return
        print("Branche le téléphone (déverrouillé, débogage USB autorisé). Un seul à la fois.")
        if not yes("Lancer l'inventaire du téléphone ?", default=True):
            return
        while run("telephone", ["scan", *self.dbarg]) != 0:
            if not yes("\nCorrige ce qui est indiqué ci-dessus (câble, déverrouillage, autorisation), puis : réessayer ?",
                       default=True):
                return

        run("telephone", ["bilan", *self.dbarg])
        if not yes("\nCopier vers le PC ce qui n'y est pas encore (vérifié, le téléphone n'est jamais modifié) ?"):
            return pause()
        if run("telephone", ["copier", *self.dbarg]) != 0:
            return pause()
        print("\nLecture des métadonnées des copies…")
        run("inventaire", ["scan", P.COPIES_TEL, *self.dbarg])
        run("telephone", ["verifier", *self.dbarg])
        pause()

    def _scan_argv(self, roots, reprise=False):
        """Arguments d'un rescan : mêmes exclusions que la dernière fois pour ces dossiers (sinon un rescan de
        C: entier repasserait dans Windows et les programmes) ; pas de recomptage pour une reprise."""
        argv = ["scan", *roots, *self.dbarg]
        ex = []
        if os.path.isfile(self.db):
            try:
                from . import inventaire as I
                c = _S_.connecter(ro_uri(self.db), uri=True, timeout=30)
                try:
                    ex = I.exclusions_connues(c, roots)
                finally:
                    c.close()
            except sqlite3.Error:                        # base d'avant cette version : pas d'exclusions notées
                ex = []
        ex = [e for e in ex if os.path.isdir(e)]
        if ex:                                           # jamais reconduites en silence : on les montre
            print("  Exclus la dernière fois (ils ne seront pas parcourus) :\n    " + "\n    ".join(ex))
            if not yes("  Garder ces exclusions ?", default=True):
                ex = []
        for e in ex:
            argv += ["--exclure", e]
        if reprise:
            argv.append("--sans-comptage")              # le total du scan précédent sert au pourcentage
        return argv

    def reprendre(self, st):
        if st["interrupted"]:
            pcs = [r for r in st["interrupted"] if not r.startswith("android://")]
            print("Le dernier scan a été interrompu. Le relancer reprend là où il s'était arrêté.")
            absents = [r for r in pcs if not os.path.isdir(r)]
            pcs_ici = [r for r in pcs if r not in absents]
            if absents:
                print(f"  Pas accessible(s) maintenant (disque débranché ?) : {', '.join(absents)}")
            if pcs_ici and yes(f"Reprendre ({', '.join(pcs_ici)})" + (" sans les autres" if absents else "") + " ?",
                               default=True):
                run("inventaire", self._scan_argv(pcs_ici, reprise=True))
                return pause()
            if not pcs:
                print("C'était un téléphone : rebranche-le, puis Inventorier > Un téléphone.")
                return pause()
            if not pcs_ici:
                print("Rebranche ces disques, puis relance « Reprendre ».")
                return pause()
        here = [r for r in st["sources"] if os.path.isdir(r) and not V.is_parked(r)]
        gone = [r for r in st["sources"] if r not in here]
        if not here:
            print("Aucune source connue n'est accessible (disques débranchés ?).")
            return pause()
        opts = [("tout", f"Tout rescanner ({len(here)} source(s) ; seul ce qui a changé est relu)")]
        opts += [(r, r) for r in here]
        k = choose("Rescanner :", opts)
        if gone:
            print(f"  ({len(gone)} source(s) inaccessible(s) non proposée(s) : disque débranché ?)")
        if k:
            run("inventaire", self._scan_argv(here if k == "tout" else [k]))
            pause()

    # --- plan
    def set_racine(self, path):
        txt = open(self.regles, encoding="utf-8").read()
        val = f"'{path}'" if "'" not in path else '"' + path.replace("\\", "\\\\") + '"'
        new, n = re.subn(r"(?m)^(\s*racine\s*=\s*).*$", lambda m: m.group(1) + val, txt, count=1)
        if not n:
            print("Ligne « racine = … » introuvable dans regles.toml : ajoute-la à la main, section [destination].")
            return False
        bak = self.regles + datetime.now().strftime(".%Y%m%d-%H%M%S.bak")
        shutil.copy2(self.regles, bak)
        with open(self.regles, "w", encoding="utf-8", newline="") as f:
            f.write(new)
        print(f"regles.toml : racine = {path}   (ancienne version : {os.path.basename(bak)})")
        return True

    def choisir_destination(self):
        print("\nOù créer la photothèque ? Un dossier À CÔTÉ des sources (un autre disque, idéalement).")
        opts = []
        for m, v in sorted(V.letters().items()):
            try:
                free = shutil.disk_usage(m).free / 2**30
            except OSError:
                continue
            label = (v or {}).get("label") or ""
            opts.append((os.path.join(m, "Phototheque"), f"{os.path.join(m, 'Phototheque')}   ({free:.0f} Go libres"
                         + (f", « {label} »" if label else "") + ")"))
        opts.append(("autre", "Un autre dossier (à saisir)"))
        k = choose("Destination :", opts)
        if k is None:
            return False
        if k == "autre":
            parent = ask_path("Dossier PARENT de la photothèque (elle sera créée dedans) : ")
            if not parent:
                return False
            k = os.path.join(parent, "Phototheque")
        return self.set_racine(k)

    def plan(self, st):
        if st["regles_err"]:
            print(f"regles.toml contient une erreur : {st['regles_err']}\nCorrige-la (voir LISEZMOI), puis reviens.")
            return pause()
        if not st["db"]:
            print("Rien n'est encore inventorié : commence par « Inventorier ».")
            return pause()
        if not st["racine_ok"]:
            print("La destination (racine) n'est pas encore définie dans regles.toml.")
            if not self.choisir_destination():
                return
            if not yes("Faire le plan maintenant ?", default=True):
                return
        elif not yes(f"Destination : {st['racine']}. Faire le plan vers cette destination ?", default=True):
            if not yes("Changer la destination ?"):
                return
            if st["reels"]:
                print("⚠ Une copie réelle a déjà eu lieu vers l'ancienne destination : en changer crée une "
                      "SECONDE photothèque (l'ancienne n'est pas déplacée).")
                if not yes("Changer quand même ?"):
                    return
            if not self.choisir_destination():
                return
        run("classer", ["plan", *self.dbarg, "--regles", self.regles])
        if _S_.windows_reel() and yes("Ouvrir plan.csv dans Excel ?"):
            open_in_explorer(P.CSV)
        pause()

    # --- appliquer
    def essai_racine(self, st):
        if st["essais"]:
            return st["essais"][-1][1]                         # là où l'essai a VRAIMENT été copié
        return (st["plan"] or {}).get("racine", "").rstrip("\\/") + "_essai"

    def appliquer(self, st):
        if not st["plan"]:
            print("Pas de plan : fais d'abord le plan.")
            return pause()
        if st["plan_stale"]:
            print("⚠ Le plan est PÉRIMÉ (un scan a eu lieu depuis) : refais-le d'abord.")
            return pause()
        opts = [("essai", "Essai réversible : 5 fichiers par catégorie et par année, dans un dossier à part")]
        if st["reel_en_cours"]:
            opts.append(("reel", f"Reprendre la copie réelle interrompue (session {st['reel_en_cours']})"))
        else:
            opts.append(("reel", "Copie réelle vers la photothèque (vérifiée, rien n'est jamais écrasé)"))
        if st["essais"]:
            opts.append(("annuler_essais", f"Annuler les essais ({len(st['essais'])}) : supprime leurs copies"))
        room = no_room(st)
        if room:
            print(f"\n⚠ Copie réelle : {room}.")
        k = choose("Appliquer le plan :", opts)
        if k == "essai":
            dest = self.essai_racine(st)
            print(f"L'essai sera copié dans : {dest}")
            if yes("Lancer l'essai ?", default=True):
                run("classer", ["appliquer", "--echantillon", "5", "--racine", dest, *self.dbarg])
                if _S_.windows_reel() and yes("Ouvrir le dossier d'essai pour regarder ?", default=True):
                    open_in_explorer(dest)
                print("\nQuand tu as regardé : Appliquer > Annuler les essais, puis Appliquer > Copie réelle.")
                pause()
        elif k == "annuler_essais":
            for sid, rac, _, started, _ in st["essais"]:
                print(f"\nEssai {sid} du {(started or '')[:16]} dans « {rac} » :")
                run("classer", ["annuler", "--session", str(sid), *self.dbarg])      # classer demande o/N
            pause()
        elif k == "reel":
            self.reel(st)

    def reel(self, st):
        if st["essais"]:
            print(f"({len(st['essais'])} essai(s) existent dans un dossier à part : ils ne gênent pas. "
                  "Pour les supprimer : Appliquer > Annuler les essais.)")
        argv = ["appliquer", *self.dbarg]
        annee = None
        if st["reel_en_cours"]:
            annee = st["reel_annee"]                           # même filtre : la session reprend vraiment
        else:
            w = choose("Quoi ?", [("tout", "Tout"), ("annee", "Une seule année (pour avancer par étapes)")])
            if w is None:
                return
            if w == "annee":
                annee = int(ask_number("Année :", datetime.now().year, 1900, 2100))
        if annee:
            argv += ["--annee", str(annee)]
        print(f"\nCopie vers : {st['plan'].get('racine')}  —  " + (f"année {annee} seulement" if annee else "TOUT le plan"))
        if ask("Tape COPIER pour confirmer (autre chose = annuler) : ") != "COPIER":
            print("Annulé : rien n'a été copié.")
            return pause()
        run("classer", argv)
        print("\nEnsuite : Contrôle final.")
        pause()

    # --- contrôle, souvenirs
    def controle(self, st):
        if not st["plan"]:
            print("Pas de plan : rien à contrôler.")
            return pause()
        k = choose("Contrôle final :", [("rapide", "Rapide (taille + date, quelques secondes)"),
                                        ("complet", "Complet (relit chaque fichier : long, obligatoire avant un ménage)"),
                                        ("essai", "Contrôler l'essai")])
        if k == "rapide":
            run("controle", [*self.dbarg])
        elif k == "complet":
            run("controle", ["--complet", *self.dbarg])
        elif k == "essai":
            run("controle", ["--racine", self.essai_racine(st), *self.dbarg])
        if k:
            pause()

    def souvenirs(self, st, t):
        if not t["Pillow"]:
            print("Pillow est absent : menu « Installer les outils manquants », ou « python trier.py installer ».")
            return pause()
        lib = st["plan"].get("racine") if st["plan"] else (st["racine"] if st["racine_ok"] else None)
        if not lib or not os.path.isdir(lib):
            print("Aucune photothèque trouvée : applique d'abord le plan.")
            if not st["essais"] or not yes("Utiliser la photothèque d'ESSAI ?"):
                return pause()
            lib = self.essai_racine(st)
        out = os.path.join(os.path.dirname(lib.rstrip("\\/")), "Souvenirs")
        print(f"Photothèque : {lib}\nTirage dans : {out}  (son contenu est remplacé à chaque tirage)")
        budget = ask_number("Taille du tirage, en Go :", 3, 0.1, 500)
        if yes("Lancer le tirage ?", default=True):
            run("souvenirs", ["--phototheque", lib, "--sortie", out, "--budget", f"{budget:g}"])
            if _S_.windows_reel() and yes("Ouvrir le dossier du tirage ?"):
                open_in_explorer(out)
            pause()

    # --- sauvegarde et ménage
    def _ro(self, sql, args=()):
        """Lecture seule de la base (liste vide si la table n'existe pas encore)."""
        if not os.path.isfile(self.db):
            return []
        try:
            c = _S_.connecter(ro_uri(self.db), uri=True, timeout=30)
            try:
                return c.execute(sql, args).fetchall()
            finally:
                c.close()
        except sqlite3.Error:
            return []

    def _sauvegarde_cible(self, prompt):
        """Sauvegardes connues, à leur emplacement ACTUEL (le disque a pu changer de lettre)."""
        opts = []
        rows = self._ro("SELECT id, cible FROM sauvegardes ORDER BY cree")
        if rows:
            from . import sauvegarde as SV
            try:
                c = _S_.connecter(ro_uri(self.db), uri=True, timeout=30)
                try:
                    for sid, cible in rows:
                        found = SV.retrouver(c, sid, cible)
                        if len(found) == 1:
                            opts.append((found[0], found[0] + ("" if found[0] == cible else f"   (avant : {cible})")))
                        else:
                            opts.append((cible, cible + ("   (disque non branché)" if not found else
                                                         "   (trouvée à plusieurs endroits !)")))
                finally:
                    c.close()
            except sqlite3.Error:
                opts = [(r[1], r[1]) for r in rows]
        opts.append(("autre", "Un autre dossier (à saisir) — sur un AUTRE disque que la photothèque"))
        k = choose(prompt, opts)
        if k == "autre":
            return ask_path("Dossier de la sauvegarde (vide ou nouveau, ou une sauvegarde existante) : ",
                            must_exist=False)
        return k

    def _lot(self, prompt, etats, adoptes=True):
        rows = self._ro(f"SELECT id, etat, n, ecarte_le FROM menage_lots WHERE etat IN ({','.join('?' * len(etats))}) "
                        + ("" if adoptes else "AND adopte IS NULL ") + "ORDER BY id DESC", etats)
        if not rows:
            print("Aucun lot dans cet état.")
            return None
        return choose(prompt, [(str(r[0]), f"Lot {r[0]} : {r[1]}, {r[2]} photos/vidéos"
                                + (f", écarté le {r[3][:16]}" if r[3] else "")) for r in rows])

    def menage(self, st):
        k = choose("Sauvegarde et ménage (rien n'est supprimé sans que tu tapes une confirmation) :", [
            ("sv_etat", "Sauvegardes : état"),
            ("sv", "Sauvegarder la photothèque sur un AUTRE disque (créer / mettre à jour)"),
            ("sv_verif", "Prouver une sauvegarde (après « Redémarrer », ou en débranchant le disque)"),
            ("m_etat", "Ménage : état des lots"),
            ("m_prep", "Ménage : préparer un lot d'originaux à écarter (rien ne bouge)"),
            ("m_ecart", "Ménage : écarter un lot (réversible)"),
            ("m_remettre", "Ménage : remettre un lot en place"),
            ("m_purger", "Ménage : supprimer DÉFINITIVEMENT un lot (après 7 jours)"),
            ("m_restaurer", "Secours : recopier dans la photothèque ce qui y manque")])
        if k == "sv_etat":
            run("sauvegarde", [*self.dbarg])
        elif k in ("sv", "sv_verif"):
            cible = self._sauvegarde_cible("Quelle sauvegarde ?")
            if not cible:
                return
            run("sauvegarde", ([cible] if k == "sv" else ["--verifier", cible]) + self.dbarg)
        elif k == "m_etat":
            run("menage", ["etat", *self.dbarg])
        elif k == "m_prep":
            src = ask_path("Dossier d'originaux à examiner (ex. E:\\Photos) : ")
            if not src:
                return
            run("menage", ["preparer", "--source", src, *self.dbarg])
        elif k == "m_ecart":
            lid = self._lot("Quel lot écarter ?", ("PREPARE", "ECARTEMENT"))
            if lid:
                run("menage", ["ecarter", "--lot", lid, *self.dbarg])
        elif k == "m_remettre":
            lid = self._lot("Quel lot remettre en place ?", ("ECARTEMENT", "ECARTE", "REMISE", "PURGE_PARTIEL"))
            if lid:
                run("menage", ["remettre", "--lot", lid, *self.dbarg])
        elif k == "m_purger":
            lid = self._lot("Quel lot supprimer définitivement ?", ("ECARTE", "PURGE_PARTIEL"), adoptes=False)
            if lid:
                run("menage", ["purger", "--lot", lid, *self.dbarg])
        elif k == "m_restaurer":
            run("menage", ["restaurer", *self.dbarg])
        else:
            return
        pause()

    # --- avancé
    def avance(self, st, t):
        k = choose("Avancé :", [("annuler", "Annuler une session d'application"),
                                ("disques", "Disques branchés et disques connus"),
                                ("deplacer", "J'ai déplacé un dossier déjà scanné : mettre la base à jour"),
                                ("verifier", "Vérifier les copies d'un téléphone"),
                                ("rapport", "Rapport détaillé de l'inventaire (dossiers, sans noms de fichiers)"),
                                ("bilan", "Bilan de la base : où en est chaque disque (nombres seulement)"),
                                ("exporter", "Exporter une liste détaillée pour Excel (erreurs, À vérifier, doublons…)"),
                                ("journaux", "Ouvrir le dossier des journaux (détail de chaque commande)"),
                                ("lisezmoi", "Ouvrir le mode d'emploi (LISEZMOI.md)")])
        if k == "annuler":
            sess = st["essais"] + st["reels"]
            if not sess:
                print("Aucune session à annuler.")
                return pause()
            sid = choose("Quelle session ?", [(s[0], f"{'essai' if s in st['essais'] else 'RÉELLE'} {s[0]} du "
                                               f"{(s[3] or '')[:16]} -> {s[1]}") for s in sess])
            if sid:
                run("classer", ["annuler", "--session", str(sid), *self.dbarg])
                pause()
        elif k == "disques":
            run("volumes", [*self.dbarg])
            pause()
        elif k == "deplacer":
            old = ask_path("Ancien emplacement (qui n'existe plus) : ", must_exist=False)
            new = ask_path("Nouvel emplacement : ") if old else None
            if old and new:
                run("inventaire", ["deplacer", "--ancien", old, "--nouveau", new, *self.dbarg])
                pause()
        elif k == "verifier":
            run("telephone", ["verifier", *self.dbarg])
            pause()
        elif k == "rapport":
            run("inventaire", ["rapport", *self.dbarg])
            pause()
        elif k == "bilan":
            run("bilan", [*self.dbarg])
            pause()
        elif k == "exporter":
            from .exports import LISTES
            li = choose("Quelle liste ?", [(x, {"erreurs": "Erreurs du dernier scan",
                                                 "scan_restant": "Médias sans métadonnées ou sans empreinte",
                                                 "illisibles": "Fichiers que le plan ne peut pas prendre en compte",
                                                 "a_verifier": "Fichiers rangés dans « À vérifier »",
                                                 "exclus": "Fichiers exclus par le plan",
                                                 "doublons": "Copies en trop (et le fichier gardé)",
                                                 "telephone_absents": "Contenus d'un téléphone qui n'arriveraient pas",
                                                 "copies_erreurs": "Fichiers qu'une copie (essai ou réelle) n'a pas pu copier"}[x])
                                            for x in LISTES])
            if li:
                run("exports", [li, *self.dbarg, "--regles", self.regles])
                pause()
        elif k == "journaux":
            d = os.path.join(os.path.dirname(os.path.abspath(self.db)), "journaux")
            if os.path.isdir(d):
                open_in_explorer(d)
            else:
                print("Pas encore de journal.")
                pause()
        elif k == "lisezmoi":
            open_in_explorer(os.path.join(P.BASE, "LISEZMOI.md"))

    # --- boucle
    def loop(self):
        while True:
            t = tools()
            try:
                st = state(self.db, self.regles)
            except Exception as e:                       # noqa: BLE001
                print(f"\nBase illisible pour l'instant ({type(e).__name__}) : une autre commande l'utilise ? "
                      "Réessaie dans un moment.")
                if ask("Entrée pour réessayer, 0 pour quitter : ") == "0":
                    raise Quit()
                continue
            summary(st, t)
            rec, why = recommend(st, t)
            items = [("inventaire", "Inventorier : ce PC, un disque externe, un téléphone, un dossier"),
                     ("reprendre", "Reprendre ou rescanner les sources connues"),
                     ("plan", "Plan de classement (rien n'est copié)"),
                     ("appliquer", "Appliquer : essai réversible, puis copie réelle"),
                     ("controle", "Contrôle final"),
                     ("souvenirs", "Souvenirs : tirage pour le téléphone"),
                     ("menage", "Sauvegarde et ménage : 2ᵉ copie, mise à l'écart des originaux, suppression"),
                     ("avance", "Avancé : annuler, disques, déplacer, vérifier un téléphone, rapport, bilan, exports, journaux")]
            absents = [k for k, ok in t.items() if not ok]
            if absents:
                items.append(("installer", f"Installer les outils manquants ({', '.join(absents)})"))
            print()
            n_rec = next(i for i, (key, _) in enumerate(items, 1) if key == rec)
            for i, (key, label) in enumerate(items, 1):
                print(f"{'→' if key == rec else ' '} {i}  {label}" + ("   ← conseillé" if key == rec else ""))
            print("  0  Quitter")
            print(f"\nConseil : {why}.")
            print("(La flèche n'est pas un curseur : tape le NUMÉRO de ton choix puis Entrée ; "
                  f"Entrée seule = {n_rec}.)")
            try:
                rep = ask(f"Ton choix [{n_rec}] : ")
            except Back:
                print("(0 pour quitter)")
                continue
            if rep == "0":
                raise Quit()
            if rep == "":
                key = rec
            elif rep.isdigit() and 1 <= int(rep) <= len(items):
                key = items[int(rep) - 1][0]
            else:
                print("  Choix inconnu.")
                continue
            try:
                if key == "inventaire":
                    self.inventaire(t)
                elif key == "reprendre":
                    self.reprendre(st)
                elif key == "plan":
                    self.plan(st)
                elif key == "appliquer":
                    self.appliquer(st)
                elif key == "controle":
                    self.controle(st)
                elif key == "souvenirs":
                    self.souvenirs(st, t)
                elif key == "menage":
                    self.menage(st)
                elif key == "avance":
                    self.avance(st, t)
                elif key == "installer":
                    from . import outils
                    outils.install([k for k, ok in t.items() if not ok], confirm=lambda q: ask(q))
                    pause()
            except Back:
                print("(retour au menu)")


# ----------------------------------------------------------------------------- verrou

def lock(path):
    """Verrou système : un seul assistant à la fois ; libéré automatiquement si le processus meurt."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    f = open(path, "a+")
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="trier.py", description=__doc__)
    ap.add_argument("--db", default=P.DB)
    ap.add_argument("--regles", default=P.REGLES)
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    P.regles_par_defaut(args.regles)
    if not os.path.isfile(args.regles):
        sys.exit(f"Fichier de règles introuvable : {args.regles}")
    old = P.ancienne_base(args.db)
    if old and not os.path.isfile(args.db):
        sys.exit(f"Une base existe encore à l'ancien emplacement : {old} — voir LISEZMOI, annexe "
                 "« Historique ».")
    from .inventaire import other_machine, machine_message
    other = other_machine(args.db)
    if other:
        sys.exit(machine_message(other, args.db))
    lk = lock(os.path.abspath(args.db) + ".assistant.lock")
    P.HINTS = False                              # l'assistant enchaîne lui-même : pas de « Suite : … »
    if lk is None:
        sys.exit("Un autre assistant est déjà ouvert sur cette base : ferme-le d'abord (une commande à la fois).")
    try:
        Assistant(args.db, args.regles).loop()
    except (Quit, Back):
        print("\nÀ bientôt.")
    finally:
        P.HINTS = True
        lk.close()
