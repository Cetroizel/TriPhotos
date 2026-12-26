"""socle — garde-fous communs à toutes les commandes (base sur laquelle repose le ménage).

- époques : compteurs monotones dans la base (jamais d'horodatage pour juger « avant / après ») ;
- verrou d'écriture : une seule commande TriPhotos écrit dans une base à un instant donné ;
- identité de l'ordinateur : identifiant Windows (MachineGuid), qui survit à un renommage du PC ;
- marqueurs posés SUR LES DISQUES (photothèque, sauvegarde, quarantaine) : ils protègent même si
  la base est perdue, restaurée, ou si une autre base regarde le même disque ;
- registre des CONTENUS CONFIÉS (empreintes dont une source a été écartée) : dans la base ET dans
  un fichier sur le disque de la photothèque ; rien ne doit jamais les faire disparaître.
"""
import os
import re
import sys
import platform
import sqlite3
from datetime import datetime

# ----------------------------------------------------------------------------- noms posés sur les disques
DOSSIER_OUTIL = "_TriPhotos"                         # dans la photothèque : registres de l'outil
MARQUEUR_P = "PHOTOTHEQUE.txt"                       # P\_TriPhotos\PHOTOTHEQUE.txt
MARQUEUR_SAUVEGARDE = "_TriPhotos_SAUVEGARDE.txt"    # à la racine d'une sauvegarde
QUARANTAINE = "_TriPhotos_NE_PAS_SUPPRIMER"          # à la racine d'un volume
REGISTRE = "contenus_confies.tsv"                    # P\_TriPhotos\contenus_confies.tsv

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (cle TEXT PRIMARY KEY, valeur TEXT);
CREATE TABLE IF NOT EXISTS contenus_confies (
    sha TEXT PRIMARY KEY, taille INTEGER, lot TEXT, date TEXT,
    etat TEXT NOT NULL DEFAULT 'confie'          -- confie | renonce (volontairement supprimé de P)
);
"""


def schema(db):
    db.executescript(SCHEMA)


# ----------------------------------------------------------------------------- époques
def epoque(db, nom="epoque"):
    row = db.execute("SELECT valeur FROM meta WHERE cle=?", (nom,)).fetchone()
    return int(row[0]) if row else 0


def bump(db, *noms):
    """Incrémente les compteurs (« epoque » toujours). À appeler dans la transaction de l'écriture."""
    for nom in dict.fromkeys(("epoque",) + noms):
        db.execute("INSERT INTO meta VALUES (?, '1') ON CONFLICT(cle) DO UPDATE SET valeur=CAST(valeur AS INTEGER)+1",
                   (nom,))


# ----------------------------------------------------------------------------- simulations (tests seulement)
# Les tests simulent disques, démarrages et identité par des variables d'environnement. Elles ne sont lues
# que si TRIPHOTOS_MODE_TEST=1 (posé par tests/conftest.py) ; sinon elles sont IGNORÉES, avec un avertissement :
# une variable oubliée dans une fenêtre ne peut jamais « prouver » une sauvegarde ou fausser un disque.
MODE_TEST = "TRIPHOTOS_MODE_TEST"
_SIGNALEES = set()


def windows_reel():
    """Vrai Windows, hors tests : les sondes du matériel (registre, disques, lettres) et les fenêtres de
    l'Explorateur n'agissent que là. En mode test, le matériel est UNIQUEMENT celui qui est simulé (les tests
    donnent alors le même résultat sous Windows que sous Linux)."""
    if os.name != "nt":
        return False
    if os.environ.get(MODE_TEST) != "1":
        return True
    if "pytest" not in sys.modules and MODE_TEST not in _SIGNALEES:     # oubliée dans une fenêtre ?
        _SIGNALEES.add(MODE_TEST)
        print(f"⚠ {MODE_TEST}=1 : MODE TEST, tes vrais disques et ton Windows sont IGNORÉS (aucune sauvegarde ne "
              f"pourra être prouvée). Si ce n'est pas voulu : Remove-Item Env:{MODE_TEST}", file=sys.stderr)
    return False


def simulation(var):
    """Valeur de la variable de simulation var, ou None (absente, ou mode test non activé)."""
    v = os.environ.get(var)
    if not v:
        return None
    if os.environ.get(MODE_TEST) == "1":
        if var not in _SIGNALEES:
            _SIGNALEES.add(var)
            print(f"⚠ MODE TEST : {var} simule le matériel (jamais sur tes vraies photos).", file=sys.stderr)
        return v
    if var not in _SIGNALEES:
        _SIGNALEES.add(var)
        print(f"⚠ {var} est définie dans cette fenêtre mais IGNORÉE (réservée aux tests). Tu peux la retirer : "
              f"Remove-Item Env:{var}", file=sys.stderr)
    return None


# ----------------------------------------------------------------------------- identité de l'ordinateur
def machine_guid():
    """Identifiant Windows de l'installation (registre), ou None ailleurs / si illisible."""
    env = simulation("TRIPHOTOS_MACHINE_ID")             # tests
    if env:
        return env
    if not windows_reel():
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                            winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0)) as k:
            return str(winreg.QueryValueEx(k, "MachineGuid")[0])
    except OSError:
        return None


def machine_name():
    return os.environ.get("COMPUTERNAME") or platform.node() or "?"


def same_machine(stored_name, stored_guid):
    """Même ordinateur ? L'identifiant prime (survit au renommage) ; à défaut, le nom."""
    guid = machine_guid()
    if stored_guid and guid:
        return stored_guid.lower() == guid.lower()
    return (stored_name or "").lower() == machine_name().lower()


# ----------------------------------------------------------------------------- verrou d'écriture
_held = {}
_attente = {}        # verrous demandés alors que la base n'existait pas encore : pris dès qu'elle est créée


def _prendre(path):
    """Prend le verrou système sur path (.lock) ; sinon arrête la commande (rien n'a été modifié)."""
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
        sys.exit("Une autre commande TriPhotos travaille déjà sur cette base (autre fenêtre, ou l'assistant "
                 "ouvert ?). Attends qu'elle finisse, puis relance. Rien n'a été modifié.")
    return f


class Verrou:
    """Verrou système sur <base>.lock : libéré automatiquement si le processus meurt.
    Réentrant dans un même processus (l'assistant enchaîne les commandes).
    Base pas encore créée : rien n'est créé tout de suite (une --db mal tapée vers un dossier existant n'y
    laisse aucun « .lock ») ; le verrou est pris DÈS que la base est créée (verrou_base_creee, par open_db),
    si bien qu'un premier scan de plusieurs heures est protégé comme les autres."""

    def __init__(self, db_path):
        self.path = os.path.abspath(db_path) + ".lock"

    def __enter__(self):
        key = os.path.normcase(self.path)
        if key in _held:
            _held[key][1] += 1
        elif key in _attente:
            _attente[key][1] += 1
        elif not os.path.isfile(self.path[:-len(".lock")]):
            _attente[key] = [self.path, 1]
        else:
            _held[key] = [_prendre(self.path), 1]
        return self

    def __exit__(self, *exc):
        key = os.path.normcase(self.path)
        if key in _attente:
            _attente[key][1] -= 1
            if _attente[key][1] <= 0:
                del _attente[key]
            return False
        ent = _held.get(key)
        if not ent:
            return False
        ent[1] -= 1
        if ent[1] == 0:
            try:
                if os.name == "nt":
                    import msvcrt
                    ent[0].seek(0)
                    msvcrt.locking(ent[0].fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            ent[0].close()
            del _held[key]
        return False


def verrou_base_creee(db_path):
    """À appeler juste après avoir ouvert (donc créé) la base : prend le verrou demandé quand elle n'existait pas."""
    key = os.path.normcase(os.path.abspath(db_path) + ".lock")
    if key in _attente and key not in _held:
        path, n = _attente.pop(key)
        _held[key] = [_prendre(path), n]


# ----------------------------------------------------------------------------- marqueurs
def poser_marqueur_P(racine, base_id):
    """Marque la photothèque (créée par appliquer) : ses fichiers ne seront jamais des sources d'une autre base."""
    d = os.path.join(racine, DOSSIER_OUTIL)
    os.makedirs(d, exist_ok=True)
    p = os.path.join(d, MARQUEUR_P)
    if not os.path.exists(p):
        with open(p, "w", encoding="utf-8") as f:
            f.write("Photothèque TriPhotos. Ne pas supprimer ce dossier : il contient les registres qui protègent "
                    f"tes photos.\nbase={base_id}\ncreee={datetime.now().isoformat(timespec='seconds')}\n")


# ----------------------------------------------------------------------------- bases ouvertes
# Toute connexion SQLite de l'outil passe par connecter() ; les commandes (décorées par @ferme_bases) les
# referment en sortant, même sur erreur. Sans cela, l'assistant (un seul processus) garderait la base ouverte :
# sous Windows, son disque ne pourrait plus être éjecté ni son dossier déplacé.
_BASES = []


class _Connexion(sqlite3.Connection):
    """Une connexion ordinaire, mais qui accepte une référence faible."""


def connecter(*a, **kw):
    """sqlite3.connect, notée (par référence faible : une connexion abandonnée reste libérable)."""
    import weakref
    c = sqlite3.connect(*a, factory=_Connexion, **kw)
    _BASES.append(weakref.ref(c))
    return c


def fermer_bases(garder=0):
    while len(_BASES) > garder:
        c = _BASES.pop()()
        if c is not None:
            try:
                c.close()
            except Exception:
                pass


def ferme_bases(f):
    """Décorateur des points d'entrée : en sortant (même sur erreur), la commande ferme les bases qu'elle a
    ouvertes, et seulement celles-là (une commande appelée par une autre ne ferme pas la base de l'appelante),
    puis termine son journal (journal.py) en y notant l'issue."""
    import functools

    @functools.wraps(f)
    def g(*a, **kw):
        from . import journal
        avant = len(_BASES)
        issue = None
        try:
            journal.entree()
            return f(*a, **kw)
        except BaseException as e:
            issue = e
            raise
        finally:
            try:
                fermer_bases(avant)              # seulement celles ouvertes PENDANT cette commande
            finally:
                journal.sortie(issue)            # le journal note l'issue (arrêt, Ctrl+C, erreur et sa trace)
    return g


def base_id_of_P(racine):
    p = os.path.join(racine, DOSSIER_OUTIL, MARQUEUR_P)
    try:
        for line in open(p, encoding="utf-8"):
            if line.startswith("base="):
                return line.strip()[5:]
    except OSError:
        pass
    return None


def is_marked_backup(d):
    return os.path.isfile(os.path.join(d, MARQUEUR_SAUVEGARDE))


def is_marked_P(d):
    return os.path.isfile(os.path.join(d, DOSSIER_OUTIL, MARQUEUR_P))


def protected_ancestor(path, stop_at=None, cache=None):
    """Dossier marqué qui contient path, sinon None : (dossier, genre), genre ∈ {'quarantaine', 'sauvegarde',
    'phototheque'}. On remonte JUSQU'EN HAUT : une sauvegarde contient une photothèque (avec son marqueur),
    et c'est la sauvegarde qui compte (priorité : quarantaine, sauvegarde, puis photothèque)."""
    cache = {} if cache is None else cache
    d = os.path.dirname(os.path.abspath(path))
    found = []
    while True:
        if d not in cache:
            name = os.path.basename(d.rstrip("\\/"))
            cache[d] = ("quarantaine" if name == QUARANTAINE else "sauvegarde" if is_marked_backup(d)
                        else "phototheque" if is_marked_P(d) else None)
        if cache[d]:
            found.append((d, cache[d]))
        if stop_at and os.path.normcase(d) == os.path.normcase(stop_at):
            break
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    for genre in ("quarantaine", "sauvegarde", "phototheque"):
        for d, g in found:
            if g == genre:
                return d, g
    return None


# ----------------------------------------------------------------------------- registre des contenus confiés
def registre_path(racine):
    return os.path.join(racine, DOSSIER_OUTIL, REGISTRE)


class RegistreIllisible(Exception):
    """Le registre posé sur le disque existe mais ne peut pas être lu : on refuse toute suppression."""


_SHA = re.compile(r"([0-9a-f]{64})")


def _append(path, lines):
    """Ajout seul, synchronisé ; commence par un saut de ligne si une écriture précédente a été coupée."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a+b") as f:
        f.seek(0, os.SEEK_END)
        if f.tell():
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                f.write(b"\n")
        f.write("".join(l + "\n" for l in lines).encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())


REGISTRE_SECOURS = "contenus_confies.secours.tsv"       # double du registre, même dossier
_ANNONCE = "registre=" + REGISTRE                         # ligne du marqueur : un registre a existé ici


def _inscrire(racine, lignes):
    """Ajoute au registre ET à son double, puis note dans le marqueur qu'un registre existe : s'ils disparaissent
    tous les deux, on refuse de supprimer au lieu de croire que rien n'a été confié."""
    p, d = registre_path(racine), os.path.join(racine, DOSSIER_OUTIL)
    secours = os.path.join(d, REGISTRE_SECOURS)
    _etats_registre(d)                                    # disparus tous les deux : refuse, ne repart pas de zéro
    for a, b in ((p, secours), (secours, p)):             # l'un manque (ancienne version, supprimé) : refait d'abord
        if os.path.exists(a) and not os.path.exists(b):
            tmp = b + ".part"                             # jamais un double à moitié recopié sous son vrai nom
            if os.path.exists(tmp):
                os.remove(tmp)
            with open(a, encoding="utf-8-sig", errors="replace") as f:
                _append(tmp, [x.rstrip("\r\n") for x in f if x.strip()])
            os.rename(tmp, b)
    _append(p, lignes)
    _append(secours, lignes)
    m = os.path.join(d, MARQUEUR_P)
    if os.path.exists(m) and not _registre_annonce(d):
        _append(m, [_ANNONCE])


def _registre_annonce(dossier):
    try:
        with open(os.path.join(dossier, MARQUEUR_P), encoding="utf-8-sig", errors="replace") as f:
            return any(x.strip() == _ANNONCE for x in f)
    except FileNotFoundError:
        return False
    except OSError as e:
        raise RegistreIllisible(f"{dossier} : {type(e).__name__}")


def _etats_registre(dossier):
    """{empreinte: état} d'un dossier _TriPhotos : le registre, complété par son double."""
    a, b = os.path.join(dossier, REGISTRE), os.path.join(dossier, REGISTRE_SECOURS)
    if not os.path.exists(a) and not os.path.exists(b) and _registre_annonce(dossier):
        raise RegistreIllisible(f"{a} : disparu, ainsi que son double. Remets-le depuis la sauvegarde de la photothèque "
                                f"(ou, si tu acceptes d'oublier ces protections, retire la ligne « {_ANNONCE} » de {MARQUEUR_P})")
    return {**_read_registre(b), **_read_registre(a)}


def taille_confiee(racine):
    """{empreinte: taille} d'après le registre du disque (contenus confiés par une autre base)."""
    out = {}
    for nom in (REGISTRE_SECOURS, REGISTRE):
        try:
            with open(os.path.join(racine, DOSSIER_OUTIL, nom), encoding="utf-8-sig", errors="replace") as f:
                for x in f:
                    c = x.rstrip("\r\n").split("\t")
                    if len(c) >= 2 and _SHA.fullmatch(c[0]) and c[1].isdigit():
                        out[c[0]] = int(c[1])
        except OSError:
            pass
    return out


def confier(db, racine, items, lot):
    """Inscrit des contenus (sha, taille) : fichier sur le disque de la photothèque D'ABORD, puis base.
    Ne valide PAS la transaction de l'appelant (le schéma est créé à l'ouverture de la base)."""
    if not items:
        return
    now = datetime.now().isoformat(timespec="seconds")
    _inscrire(racine, [f"{sha}\t{taille}\t{lot}\t{now}" for sha, taille in items])
    db.executemany("""INSERT INTO contenus_confies (sha, taille, lot, date, etat) VALUES (?,?,?,?,'confie')
                      ON CONFLICT(sha) DO UPDATE SET etat='confie', lot=excluded.lot, date=excluded.date""",
                   [(s, t, lot, now) for s, t in items])


def renoncer(db, racine, shas):
    """L'utilisateur renonce volontairement à des contenus : écrit dans le fichier ET la base."""
    now = datetime.now().isoformat(timespec="seconds")
    _inscrire(racine, [f"RENONCE\t{sha}\t{now}" for sha in shas])
    db.executemany("UPDATE contenus_confies SET etat='renonce', date=? WHERE sha=?", [(now, s) for s in shas])


def _read_registre(path):
    """État final par empreinte d'après le fichier (dernier événement gagnant). Absent : {}.
    Illisible (droits, disque) : RegistreIllisible — jamais « vide » par défaut."""
    state = {}
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as f:
            for line in f:
                low = line.strip().lower()
                renonce = low.startswith("renonce")
                for sha in _SHA.findall(low)[:1]:
                    state[sha] = "renonce" if renonce else "confie"
    except FileNotFoundError:
        return {}
    except OSError as e:
        raise RegistreIllisible(f"{path} : {type(e).__name__}")
    return state


def confies(db, racine=None, extra_dirs=()):
    """Empreintes confiées : un contenu est protégé si la base OU l'un des registres sur disque le dit
    confié (une base restaurée ou une autre base ne l'« oublie » pas). Lève RegistreIllisible si un
    registre existe mais ne peut pas être lu."""
    out = set()
    try:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='contenus_confies'").fetchone():
            out |= {s for (s,) in db.execute("SELECT sha FROM contenus_confies WHERE etat='confie'")}
    except Exception as e:                               # noqa: BLE001
        raise RegistreIllisible(f"base : {type(e).__name__}")
    for d in ([os.path.join(racine, DOSSIER_OUTIL)] if racine else []) + list(extra_dirs):
        out |= {s for s, st in _etats_registre(d).items() if st == "confie"}
    return out


# ----------------------------------------------------------------------------- disques physiques, démarrage, nuage
def _env_prefix_map(var, path):
    """Tests : {préfixe de dossier: valeur} ; la valeur du plus long préfixe qui contient path."""
    import json
    m = json.loads(simulation(var))
    k = os.path.normcase(os.path.abspath(path)).rstrip("\\/") + os.sep
    best = None
    for pre in m:
        kp = os.path.normcase(os.path.abspath(pre)).rstrip("\\/") + os.sep
        if k.startswith(kp) and (best is None or len(kp) > len(best[0])):
            best = (kp, m[pre])
    return best[1] if best else None


def _existing(path):
    p = os.path.abspath(path)
    while not os.path.exists(p):
        parent = os.path.dirname(p)
        if parent == p:
            break
        p = parent
    return p


def _win_disk_number(path):
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetVolumePathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    k32.GetVolumeNameForVolumeMountPointW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                    ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    root = ctypes.create_unicode_buffer(1024)
    if not k32.GetVolumePathNameW(_existing(path), root, 1024):
        return None
    guid = ctypes.create_unicode_buffer(128)
    if not k32.GetVolumeNameForVolumeMountPointW(root.value, guid, 128):
        return None

    class SDN(ctypes.Structure):
        _fields_ = [("DeviceType", wintypes.DWORD), ("DeviceNumber", wintypes.DWORD),
                    ("PartitionNumber", wintypes.DWORD)]
    h = k32.CreateFileW(guid.value.rstrip("\\"), 0, 3, None, 3, 0, None)
    if h is None or h == wintypes.HANDLE(-1).value:
        return None
    try:
        sdn, got = SDN(), wintypes.DWORD()
        if not k32.DeviceIoControl(h, 0x2D1080, None, 0, ctypes.byref(sdn), ctypes.sizeof(sdn),
                                   ctypes.byref(got), None):
            return None                                  # volume sur plusieurs disques, virtuel… : inconnu
        # disque VIRTUEL (fichier VHD posé sur un autre disque, espace de stockage…) : on ne sait pas
        # sur quel disque physique il vit -> inconnu
        query = (ctypes.c_ubyte * 12)()                    # STORAGE_PROPERTY_QUERY : StorageDeviceProperty, standard
        desc = (ctypes.c_ubyte * 1024)()
        if not k32.DeviceIoControl(h, 0x2D1400, ctypes.byref(query), 12, ctypes.byref(desc), 1024,
                                   ctypes.byref(got), None) or got.value < 32:
            return None
        bus = int.from_bytes(bytes(desc[28:32]), "little")  # STORAGE_DEVICE_DESCRIPTOR.BusType
        if bus in (14, 15, 16, 0):                          # Virtual, FileBackedVirtual, Spaces, inconnu
            return None
        return f"{sdn.DeviceType}:{sdn.DeviceNumber}"
    finally:
        k32.CloseHandle(h)


def disque_physique(path):
    """Identifiant du DISQUE PHYSIQUE (pas de la partition) qui porte path, ou None si inconnu.
    Deux partitions C: et D: d'un même disque donnent le même identifiant. À comparer en direct :
    les numéros de disque peuvent changer d'un démarrage à l'autre."""
    if simulation("TRIPHOTOS_DISQUES"):
        return _env_prefix_map("TRIPHOTOS_DISQUES", path)
    if not windows_reel():
        return None
    try:
        return _win_disk_number(path)
    except Exception:                                    # noqa: BLE001 — inconnu = ne compte pas
        return None


def _reg_dword(path, name):
    import winreg
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0,
                        winreg.KEY_READ | getattr(winreg, "KEY_WOW64_64KEY", 0)) as k:
        return int(winreg.QueryValueEx(k, name)[0])


def _last_boot_type():
    """Type du dernier démarrage d'après le journal Windows (Kernel-Boot, événement 27) :
    0 = démarrage complet, 1 = « démarrage rapide », 2 = sortie d'hibernation ; None si inconnu."""
    import subprocess
    try:
        r = subprocess.run(["wevtutil", "qe", "System", "/c:1", "/rd:true", "/f:xml",
                            "/q:*[System[Provider[@Name='Microsoft-Windows-Kernel-Boot'] and (EventID=27)]]"],
                           capture_output=True, text=True, timeout=20,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        m = re.search(r"<Data Name=.BootType.>\s*(\d+)\s*<", r.stdout or "")
        return int(m.group(1)) if m else None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def boot_id():
    """Démarrage de Windows en cours : « b:<n> » si c'était un démarrage COMPLET (n = compteur BootId, +1 à chaque
    démarrage) ; « u:<n> » si ce n'est pas sûr (« démarrage rapide » après « Arrêter », sortie d'hibernation :
    la mémoire a pu survivre) ; None si illisible (seul un débranchement observé prouvera une sauvegarde).
    Jamais d'après l'horloge : une mise à l'heure ferait croire à un redémarrage."""
    env = simulation("TRIPHOTOS_BOOT")
    if env:
        return env if ":" in env else f"b:{env}"
    if not windows_reel():
        return None
    try:
        n = _reg_dword(r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management\PrefetchParameters",
                       "BootId")
    except (OSError, ValueError, TypeError):
        return None
    t = _last_boot_type()
    if t is None:
        try:
            if _reg_dword(r"SYSTEM\CurrentControlSet\Control\Session Manager\Power", "HiberbootEnabled"):
                return f"u:{n}"                   # démarrage rapide activé et type inconnu : pas sûr
        except (OSError, ValueError, TypeError):
            pass
    elif t != 0:
        return f"u:{n}"                           # « démarrage rapide » ou sortie d'hibernation : pas sûr
    return f"b:{n}"


def meme_demarrage(copie, maintenant):
    """Faut-il considérer qu'aucun VRAI redémarrage n'a eu lieu depuis la copie ? Oui (prudent) sauf si le
    démarrage actuel est complet (« b: ») et porte un autre numéro que celui de la copie (« b: » ou « u: »).
    Inconnu, ou valeur d'un ancien format : oui."""
    if not (isinstance(maintenant, str) and maintenant.startswith("b:")):
        return True
    if not (isinstance(copie, str) and copie[:2] in ("b:", "u:")):
        return True
    return copie[2:] == maintenant[2:]


_CLOUD_NAMES = ("onedrive", "google drive", "googledrive", "my drive", "mon drive", "dropbox", "icloud",
                "nextcloud", "synologydrive", "synology drive", "pcloud", "box sync", "tresorit", "megasync")
_CLOUD_MARKERS = (".stfolder", ".dropbox", ".dropbox.cache", ".sync", ".SynologyWorkingDirectory", ".nextcloudsync.log")


def chemin_saisi(p, nt=None):
    """Chemin tapé par l'utilisateur, rendu absolu. Sous Windows, « D: » seul désigne le dossier COURANT du
    lecteur D:, pas sa racine : il est lu comme « D:\\ » (comme le fait déjà scan)."""
    nt = os.name == "nt" if nt is None else nt
    if nt:
        import ntpath
        if re.fullmatch(r"\s*[A-Za-z]:\s*", p):
            p = p.strip() + "\\"
        return ntpath.abspath(p)
    return os.path.abspath(p)


def raison_nuage(path):
    """Raison pour laquelle path est (ou semble) synchronisé avec un service en ligne, sinon None.
    Dans le doute, on répond oui : un fichier « en ligne seulement » n'est pas une copie."""
    p = os.path.abspath(path)
    for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial") if windows_reel() else ():
        v = os.environ.get(var)                       # en mode test : jamais le vrai OneDrive du PC
        if v and (os.path.normcase(p) + os.sep).startswith(os.path.normcase(os.path.abspath(v)).rstrip("\\/") + os.sep):
            return "dossier OneDrive"
    parts = [x.casefold() for x in re.split(r"[\\/]+", p) if x]
    for x in parts:
        if any(x.startswith(n) for n in _CLOUD_NAMES):
            return f"dossier synchronisé (« {x} »)"
    d = _existing(p)
    while True:
        for m in _CLOUD_MARKERS:
            if os.path.exists(os.path.join(d, m)):
                return "dossier synchronisé (marqueur de synchronisation)"
        try:
            attrs = getattr(os.stat(d), "st_file_attributes", 0)
        except OSError:
            attrs = 0
        if attrs & (0x400000 | 0x40000 | 0x80000 | 0x100000):
            return "dossier géré par un service en ligne (attributs Windows)"
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent


def chiffre_efs(path):
    """Dossier chiffré par Windows (EFS, lié à TON compte : illisible après réinstallation)."""
    try:
        return bool(getattr(os.stat(_existing(path)), "st_file_attributes", 0) & 0x4000)
    except OSError:
        return False


def long_path(p):
    """Chemin utilisable au-delà de 260 caractères sous Windows."""
    p = os.path.abspath(p)
    if os.name == "nt" and not p.startswith("\\\\?\\"):
        return "\\\\?\\UNC\\" + p[2:] if p.startswith("\\\\") else "\\\\?\\" + p
    return p


def deplacer_sans_ecraser(src, dst):
    """Renommage sur le MÊME disque, qui échoue (FileExistsError) si dst existe : jamais d'écrasement,
    jamais de copie+suppression."""
    s, d = long_path(src), long_path(dst)
    if os.name == "nt":
        os.rename(s, d)                                   # Windows : refuse si la destination existe
    else:
        import errno
        try:
            os.link(s, d)                                 # POSIX : link refuse aussi si elle existe
        except OSError as e:
            if e.errno not in (errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS):
                raise
            # système de fichiers sans liens durs (FAT, exFAT, certains montages) : on RÉSERVE le nom
            # (création exclusive, refusée s'il existe), puis le renommage ne remplace que notre réservation
            fd = os.open(d, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.close(fd)
            try:
                os.rename(s, d)
            except BaseException:
                try:
                    os.unlink(d)
                except OSError:
                    pass
                raise
            return
        os.unlink(s)


def attributs_refuses(path, stop=None):
    """Raison pour laquelle un fichier ne doit pas être déplacé par le ménage, sinon None : lien ou jonction
    sur son chemin (jusqu'à stop), fichier système, chiffré, ou « en ligne seulement »."""
    import stat as st_
    try:
        st = os.lstat(path)
    except OSError:
        return "introuvable"
    attrs = getattr(st, "st_file_attributes", 0)
    if st_.S_ISLNK(st.st_mode) or attrs & 0x400:
        return "lien ou jonction"
    if attrs & 0x4:
        return "fichier système"
    if attrs & 0x4000:
        return "fichier chiffré (EFS)"
    if attrs & (0x1000 | 0x40000 | 0x400000):
        return "fichier en ligne seulement"
    if not st_.S_ISREG(st.st_mode):
        return "pas un fichier ordinaire"
    d = os.path.dirname(os.path.abspath(path))
    while True:
        if stop and os.path.normcase(d.rstrip("\\/")) == os.path.normcase(stop.rstrip("\\/")):
            break
        try:
            ds = os.lstat(d)
        except OSError:
            return "dossier illisible"
        if st_.S_ISLNK(ds.st_mode) or getattr(ds, "st_file_attributes", 0) & 0x400:
            return "lien ou jonction sur le chemin"
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return None
