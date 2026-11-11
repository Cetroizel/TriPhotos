"""outils — vérifie et installe les outils externes nécessaires.

    python trier.py installer          # installe ce qui manque (après confirmation)

  exiftool : dates et métadonnées (inventaires)      -> winget (Windows)
  adb      : téléphones Android                       -> winget (Windows)
  Pillow   : souvenirs (photos allégées)              -> pip, dans CE Python
"""
import os
import sys
import shutil
import argparse
import importlib
import subprocess
from . import socle as _S_

TOOLS = {
    # nom : (à quoi il sert, commande d'installation, instructions manuelles)
    "exiftool": ("les inventaires (dates, métadonnées)",
                 ["winget", "install", "-e", "--id", "OliverBetz.ExifTool",
                  "--accept-source-agreements", "--accept-package-agreements"],
                 "exiftool.org : télécharger le zip Windows, renommer exiftool(-k).exe en exiftool.exe, "
                 "le placer dans un dossier du PATH"),
    "adb": ("les téléphones Android",
            ["winget", "install", "-e", "--id", "Google.PlatformTools",
             "--accept-source-agreements", "--accept-package-agreements"],
            "developer.android.com/tools/releases/platform-tools : dézipper, ajouter le dossier au PATH"),
    "Pillow": ("les souvenirs (photos allégées)",
               [sys.executable, "-m", "pip", "install", "--upgrade", "pillow"],
               f"{os.path.basename(sys.executable)} -m pip install pillow"),
}


def present():
    out = {"exiftool": bool(shutil.which("exiftool")), "adb": bool(shutil.which("adb"))}
    try:
        importlib.import_module("PIL")
        out["Pillow"] = True
    except ImportError:
        out["Pillow"] = False
    return out


def missing():
    return [k for k, ok in present().items() if not ok]


def install(names, confirm=input, run=subprocess.run, out=print):
    """Installe les outils demandés, après confirmation. Renvoie {nom: "ok" | "refusé" | "échec" | "manuel"}."""
    res = {}
    if not names:
        out("Tous les outils sont déjà là : exiftool, adb, Pillow.")
        return res
    out("Outils manquants :")
    for n in names:
        out(f"  - {n} : nécessaire pour {TOOLS[n][0]}")
    winget = shutil.which("winget") if os.name == "nt" else None
    for n in names:
        cmd = TOOLS[n][1]
        if cmd[0] == "winget" and not winget:
            out(f"\n{n} : installation automatique impossible ici (winget absent"
                f"{'' if os.name == 'nt' else ', pas sous Windows'}). À la main : {TOOLS[n][2]}")
            res[n] = "manuel"
            continue
        out(f"\nCommande : {' '.join(cmd)}")
        try:
            rep = confirm(f"Installer {n} ? [o/N] ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            rep = ""
        if rep not in ("o", "oui", "y", "yes"):
            out(f"{n} : non installé.")
            res[n] = "refusé"
            continue
        try:
            code = run(cmd).returncode
        except (OSError, KeyboardInterrupt) as e:
            out(f"{n} : échec ({type(e).__name__}). À la main : {TOOLS[n][2]}")
            res[n] = "échec"
            continue
        if code != 0:
            out(f"{n} : winget/pip a répondu avec le code {code}.")
            if cmd[0] == "winget":
                out("  S'il dit « déjà installé » : il l'est, mais cette fenêtre PowerShell ne le voit pas encore. "
                    "Ferme-la, rouvre-la, puis « " + ("exiftool -ver" if n == "exiftool" else "adb version") + " ».")
            out(f"  Sinon, à la main : {TOOLS[n][2]}")
            res[n] = "échec"
        else:
            res[n] = "ok"
    if any(v == "ok" and n != "Pillow" for n, v in res.items()):
        out("\n⚠ Ferme puis rouvre PowerShell : Windows ne voit les nouveaux outils (exiftool, adb) que dans une "
            "NOUVELLE fenêtre. Ensuite : « exiftool -ver » et « adb version » pour vérifier.")
    if res.get("Pillow") == "ok":
        importlib.invalidate_caches()
    return res


@_S_.ferme_bases
def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(prog="trier.py installer", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("outil", nargs="*", help="exiftool, adb ou Pillow (par défaut : tous ceux qui manquent)")
    args = ap.parse_args(sys.argv[1:] if argv is None else argv)
    from . import journal as _J_
    _J_.demarrer("installer", getattr(args, "db", None), argv)
    by_lower = {k.lower(): k for k in TOOLS}
    bad = [o for o in args.outil if o.lower() not in by_lower]
    if bad:
        sys.exit(f"Outil inconnu : {', '.join(bad)}  (possibles : {', '.join(TOOLS)})")
    names = [by_lower[o.lower()] for o in args.outil] or missing()
    res = install(names)
    if any(v == "échec" for v in res.values()):
        sys.exit(1)
