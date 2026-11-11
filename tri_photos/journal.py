"""journal — un fichier par commande, pour comprendre après coup ce qui s'est passé.

    <dossier de la base>\\journaux\\AAAA-MM-JJ_HHMMSS_<commande>.log

Contenu : en-tête (version de Python, système, arguments), COPIE HORODATÉE DE L'ÉCRAN (seulement les lignes
terminées : une ligne de progression n'y figure qu'à son dernier état, plus un point d'étape par minute),
détails écrits par les commandes (erreurs fichier par fichier), et, sur une erreur inattendue, la trace
Python complète. Le journal RESTE SUR L'ORDINATEUR, à côté de la base : comme elle, il contient des chemins
et des noms de fichiers. À l'écran, rien de plus qu'avant (jamais de nom de photo, jamais de trace).

Règles :
  - un journal ne fait JAMAIS échouer ni ne débloque une commande : toute erreur d'écriture le désactive,
    avec un seul avertissement ;
  - une commande appelée par une autre (l'assistant enchaîne les commandes) écrit dans son propre journal,
    une commande appelée À L'INTÉRIEUR d'une commande (rare) écrit dans celui de l'appelante ;
  - rotation : au plus GARDER journaux dans le dossier ; seuls des fichiers au nom exact d'un journal
    de l'outil peuvent être supprimés.
"""
import os
import re
import sys
import time
import platform
import traceback
from datetime import datetime

GARDER = 200
DOSSIER = "journaux"
NOM_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{6}_[a-z0-9_]{1,40}(?:_\d{1,6})?\.log$")
POINT_PROGRESSION = 60          # secondes : une ligne de progression en cours est notée au plus toutes les minutes

_etat = {"profondeur": 0, "journal": None, "dernier": None}


def dernier():
    """Chemin du journal de la dernière commande terminée (ou en cours), sinon None."""
    j = _etat["journal"]
    return j.path if j is not None and j.path else _etat["dernier"]


def _nettoyer_nom(s):
    return re.sub(r"[^a-z0-9_]+", "_", (s or "commande").lower()).strip("_")[:40] or "commande"


class _Copie:
    """Remplace sys.stdout / sys.stderr : écrit à l'écran comme avant, et recopie les lignes terminées."""

    def __init__(self, flux, journal, marque=""):
        self._flux, self._j, self._marque = flux, journal, marque
        self._ligne, self._t_point = "", time.time()

    def write(self, s):
        n = self._flux.write(s)
        try:
            self._ajouter(s)
        except Exception:                        # noqa: BLE001 — le journal ne gêne jamais l'affichage
            pass
        return n

    def _ajouter(self, s):
        for morceau in re.split(r"(\n)", s):
            if morceau == "\n":
                self._j.ligne(self._marque + self._ligne)
                self._ligne = ""
                continue
            if "\r" in morceau:                  # ligne de progression réécrite sur place
                self._ligne = morceau.rsplit("\r", 1)[1]
                if time.time() - self._t_point >= POINT_PROGRESSION and self._ligne.strip():
                    self._t_point = time.time()
                    self._j.ligne("(en cours) " + self._ligne.strip())
            else:
                self._ligne += morceau

    def vider(self):
        if self._ligne.strip():
            self._j.ligne(self._marque + self._ligne)
        self._ligne = ""

    def flush(self):
        return self._flux.flush()

    def __getattr__(self, nom):                  # isatty, encoding, fileno, reconfigure… : ceux du vrai flux
        return getattr(self._flux, nom)


class Journal:
    """Le fichier n'est créé que lorsque la BASE existe (ou, sans base, le dossier travail\\) : une commande
    refusée avant d'avoir rien créé (--db mal tapée, ancienne base…) ne crée rien non plus, pas même un
    dossier « journaux » dans un dossier qui n'est pas à l'outil. D'ici là, les lignes attendent en mémoire."""
    ATTENTE_MAX = 20000

    def __init__(self, dossier, commande, argv, base=None):
        self.dossier, self.commande, self.base = dossier, commande, base
        self.path, self.f, self.copies = None, None, []
        self.actif, self.attente = True, []
        self.t0 = time.time()
        self.ligne(f"TriPhotos — commande : {commande}")
        self.ligne(f"arguments : {argv!r}")
        self.ligne(f"Python {platform.python_version()} · {platform.platform()} · dossier courant {os.getcwd()}")
        self.ligne("-" * 78)

    def _ouvrir(self):
        """Ouvre le fichier si le dossier de la base existe ; True si le journal est écrit sur le disque."""
        if self.f is not None:
            return True
        if self.base and not os.path.isfile(self.base):
            return False                         # base pas (encore) là : une --db mal tapée ne crée RIEN
        if not os.path.isdir(os.path.dirname(self.dossier)):
            return False
        os.makedirs(self.dossier, exist_ok=True)
        base = f"{datetime.now():%Y-%m-%d_%H%M%S}_{_nettoyer_nom(self.commande)}"
        for i in range(0, 1000):
            nom = base + (f"_{i}" if i else "") + ".log"
            try:
                self.f = open(os.path.join(self.dossier, nom), "x", encoding="utf-8", newline="\n")
                self.path = os.path.join(self.dossier, nom)
                break
            except FileExistsError:
                continue
        if self.f is None:
            raise OSError("aucun nom libre")
        self.f.write("".join(self.attente))
        self.attente = []
        _rotation(self.dossier, garder_aussi=self.path)
        return True

    def ligne(self, texte, *, sur_disque=False):
        if not self.actif:
            return
        try:
            txt = f"{datetime.now():%H:%M:%S} {texte}\n"
            if not self._ouvrir():
                if len(self.attente) < self.ATTENTE_MAX:
                    self.attente.append(txt)
                return
            self.f.write(txt)
            self.f.flush()                       # ligne par ligne : une coupure brutale garde le début
            if sur_disque:
                os.fsync(self.f.fileno())
        except Exception as e:                   # noqa: BLE001
            self._desactiver(e)

    def _desactiver(self, e):
        self.actif = False
        f, self.f = self.f, None
        try:
            if f:
                f.close()
        except Exception:                        # noqa: BLE001
            pass
        try:
            sys.stderr.write(f"(journal désactivé pour cette commande : {type(e).__name__})\n")
        except Exception:                        # noqa: BLE001
            pass

    def brancher(self):
        if not self.actif:
            return
        self.copies = [(sys, "stdout", sys.stdout), (sys, "stderr", sys.stderr)]
        sys.stdout = _Copie(sys.stdout, self)
        sys.stderr = _Copie(sys.stderr, self, marque="[err] ")

    def debrancher(self):
        for mod, nom, ancien in reversed(self.copies):
            cur = getattr(mod, nom)
            if isinstance(cur, _Copie):
                cur.vider()
            setattr(mod, nom, ancien)
        self.copies = []

    def fermer(self, statut):
        self.debrancher()
        self.ligne("-" * 78)
        self.ligne(f"FIN : {statut} (durée {_duree(time.time() - self.t0)})", sur_disque=True)
        self.actif, self.attente = False, []     # rien sur le disque si le dossier de la base n'existe toujours pas
        if self.f:
            try:
                self.f.close()
            except Exception:                    # noqa: BLE001
                pass
            self.f = None


def _duree(s):
    s = int(s)
    return f"{s // 3600} h {s % 3600 // 60:02d}" if s >= 3600 else f"{s // 60} min {s % 60:02d}" if s >= 60 else f"{s} s"


def _rotation(dossier, garder_aussi=None):
    """Ne garde que les GARDER journaux les plus récents. Seuls les noms de journaux de l'outil sont touchés."""
    noms = [n for n in os.listdir(dossier) if NOM_RE.match(n) and os.path.isfile(os.path.join(dossier, n))]
    noms.sort(key=lambda n: (n[:17], os.path.getmtime(os.path.join(dossier, n)), n))   # date du nom, puis l'ordre réel
    for n in noms[:max(0, len(noms) - GARDER)]:
        p = os.path.join(dossier, n)
        if garder_aussi and os.path.normcase(p) == os.path.normcase(garder_aussi):
            continue
        try:
            os.remove(p)
        except OSError:
            pass


# ----------------------------------------------------------------------------- appelé par les commandes

def demarrer(commande, db=None, argv=None):
    """Ouvre le journal de la commande la plus externe (à appeler juste après la lecture des arguments).
    Le dossier : <dossier de la base>\\journaux, sinon travail\\journaux à côté de l'outil."""
    if _etat["journal"] is not None:
        return                                   # commande lancée PAR une autre : le journal de l'appelante suffit
    if db:
        dossier = os.path.join(os.path.dirname(os.path.abspath(db)), DOSSIER)
    else:
        from . import chemins as P
        dossier = os.path.join(P.TRAVAIL, DOSSIER)
    j = Journal(dossier, commande, list(argv) if argv is not None else sys.argv[1:],
                base=os.path.abspath(db) if db else None)
    if j.actif:
        _etat["journal"] = j
        j.brancher()


def note(texte):
    """Détail écrit SEULEMENT dans le journal (jamais à l'écran) : il peut contenir des chemins."""
    j = _etat["journal"]
    if j is not None:
        j.ligne("· " + str(texte))


def entree():
    if _etat["profondeur"] == 0:
        _etat["dernier"] = None                  # sinon « détail dans » montrerait le journal d'une AUTRE commande
    _etat["profondeur"] += 1


def reinitialiser():
    """Remet tout à zéro (l'assistant l'appelle avant chaque commande) : un état laissé par une commande
    interrompue au pire moment ne peut pas déteindre sur les suivantes."""
    j, _etat["journal"] = _etat["journal"], None
    _etat["profondeur"] = 0
    if j is not None:
        try:
            j.fermer("INTERROMPU (état repris par la commande suivante)")
        except Exception:                        # noqa: BLE001
            pass
        _etat["dernier"] = j.path
    for nom in ("stdout", "stderr"):             # jamais un flux de journal qui traîne
        cur = getattr(sys, nom)
        while isinstance(cur, _Copie):
            cur = cur._flux
        setattr(sys, nom, cur)


def sortie(exc):
    """Fin d'une commande décorée ; ne ferme le journal qu'en sortant de la plus externe."""
    _etat["profondeur"] = max(0, _etat["profondeur"] - 1)
    if _etat["profondeur"]:
        return
    j, _etat["journal"] = _etat["journal"], None
    if j is None:
        return
    try:
        if exc is None:
            statut = "terminé"
        elif isinstance(exc, SystemExit):
            code = exc.code
            statut = ("terminé" if code in (None, 0) else
                      f"arrêt (code {code})" if isinstance(code, int) else "arrêt : " + str(code).replace("\n", " | "))
        elif isinstance(exc, KeyboardInterrupt):
            statut = "INTERROMPU (Ctrl+C) — relancer la même commande reprend"
        else:
            j.debrancher()
            j.ligne(f"ERREUR INATTENDUE : {expliquer(exc)}")
            for l in traceback.format_exception(type(exc), exc, exc.__traceback__):
                for sous in l.rstrip("\n").split("\n"):
                    j.ligne("  " + sous)
            statut = f"ERREUR INATTENDUE ({type(exc).__name__})"
        j.fermer(statut)
    finally:
        _etat["dernier"] = j.path


def expliquer(e):
    """Cause lisible d'une erreur inattendue, SANS chemin (pour l'écran)."""
    import sqlite3
    m = str(e).lower()
    if isinstance(e, sqlite3.OperationalError):
        if "locked" in m or "busy" in m:
            return ("base occupée par un autre programme (DB Browser ouvert ? une autre fenêtre TriPhotos ?) : "
                    "ferme-le, puis relance")
        if "disk i/o" in m or "unable to open" in m or "readonly" in m:
            return ("disque de la base inaccessible (câble, mise en veille ?) : vérifie-le, rien n'est perdu, "
                    "puis relance")
        if "malformed" in m or "not a database" in m:
            return "base abîmée : ne lance plus rien et demande de l'aide (sa copie est dans ta sauvegarde)"
        return "OperationalError (base SQLite)"
    if isinstance(e, sqlite3.DatabaseError) and ("malformed" in m or "not a database" in m):
        return "base abîmée : ne lance plus rien et demande de l'aide (sa copie est dans ta sauvegarde)"
    if isinstance(e, OSError) and getattr(e, "winerror", None) in (21, 1117, 23):
        return "disque inaccessible ou erreur de lecture (câble, disque qui faiblit ?) : rien n'est perdu, relance"
    return type(e).__name__
