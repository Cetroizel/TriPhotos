"""Emplacements par défaut, tous relatifs au dossier de l'outil (pas au dossier courant)."""
import os

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))   # dossier TriPhotos
TRAVAIL = os.path.join(BASE, "travail")                               # base, plan.csv
DB = os.path.join(TRAVAIL, "inventaire.db")
CSV = os.path.join(TRAVAIL, "plan.csv")
REGLES = os.path.join(BASE, "regles.toml")
REGLES_EXEMPLE = os.path.join(BASE, "regles.exemple.toml")
COPIES_TEL = os.path.join(BASE, "copies_telephones")
TRIER = os.path.join(BASE, "trier.py")


def _cmd():
    """Commande à recopier : courte depuis le dossier de l'outil, chemin complet ailleurs."""
    try:
        here = os.path.normcase(os.getcwd()) == os.path.normcase(BASE)
    except OSError:
        here = False
    return "python trier.py" if here else f'python "{TRIER}"'


CMD = _cmd()
HINTS = True          # « Suite : … » ; l'assistant les coupe (il propose lui-même la suite)


def suite(text):
    """Conseil « Suite : … » affiché seulement hors assistant."""
    return f"Suite : {text}" if HINTS else ""


def ancienne_base(path):
    """Ancien emplacement (à côté de trier.py) de la base par défaut, s'il existe encore."""
    if os.path.normcase(os.path.abspath(path)) != os.path.normcase(DB):
        return None
    old = os.path.join(BASE, "inventaire.db")
    return old if os.path.isfile(old) else None


def opt_db(db):
    """« --db … » à recopier dans un conseil, seulement si ce n'est pas la base par défaut."""
    if not db or os.path.normcase(os.path.abspath(db)) == os.path.normcase(DB):
        return ""
    return f' --db "{db}"'


def regles_par_defaut(path):
    """Première utilisation : regles.toml (tes choix) est créé à partir de regles.exemple.toml."""
    if os.path.normcase(os.path.abspath(path)) != os.path.normcase(REGLES) or os.path.exists(REGLES):
        return
    if os.path.isfile(REGLES_EXEMPLE):
        import sys
        try:
            with open(REGLES_EXEMPLE, "rb") as src, open(REGLES, "xb") as dst:      # jamais d'écrasement
                dst.write(src.read())
        except FileExistsError:
            return
        except OSError as e:
            sys.exit(f"Impossible de créer {REGLES} ({type(e).__name__}) : copie toi-même regles.exemple.toml "
                     "en regles.toml dans le dossier de l'outil.")
        print(f"Règles créées à partir de l'exemple : {REGLES} (indique-y la racine de ta photothèque).")
