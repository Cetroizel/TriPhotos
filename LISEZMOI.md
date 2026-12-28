# Tri des photos — mode d'emploi complet

Une chaîne de scripts pour **retrouver toutes tes photos et vidéos** (PC, disques, téléphones),
**éliminer les doublons** et les **classer par date** dans une photothèque propre.

**Le plus simple** : `python trier.py`, un menu qui propose chaque étape dans l'ordre (section 3).

> Les exemples utilisent les chemins de l'ordinateur où l'outil a été écrit
> (`C:\Users\Moi\Perso\TriPhotos`, `…\Phototheque`). Sur un autre ordinateur,
> remplace-les par **ton** dossier TriPhotos et **ta** photothèque (par exemple `E:\TriPhotos`,
> `E:\Phototheque`). Un chemin d'essai recopié tel quel créerait des dossiers au mauvais endroit.

```
 1. INVENTAIRE   trier.py scan             PC et disques  ─┐
                 trier.py telephone …      téléphones     ─┤──>  travail\inventaire.db ──>  3. PLAN       trier.py plan
 2. ARBITRAGE    regles.toml               tes choix      ─┘                              4. APPLIQUER  trier.py appliquer
                                                                                          5. CONTRÔLE   trier.py controle --complet
                                                                                          6. SOUVENIRS  trier.py souvenirs
```

---

## Sommaire

1. [Ce qui est garanti](#1-ce-qui-est-garanti)
2. [Installation (sur chaque ordinateur)](#2-installation-sur-chaque-ordinateur)
3. [Le plus simple : l'assistant](#3-le-plus-simple--lassistant)
4. [Le dossier de travail](#4-le-dossier-de-travail)
5. [Inventorier un PC ou un disque](#5-inventorier-un-pc-ou-un-disque)
6. [Inventorier et copier un téléphone Android](#6-inventorier-et-copier-un-téléphone-android)
7. [Disques externes et lettres de lecteur](#7-disques-externes-et-lettres-de-lecteur)
8. [Les règles de classement (`regles.toml`)](#8-les-règles-de-classement-reglestoml)
9. [Le plan de classement](#9-le-plan-de-classement)
10. [Appliquer le plan (créer la photothèque)](#10-appliquer-le-plan-créer-la-photothèque)
11. [Contrôle final (avant tout ménage)](#11-contrôle-final-avant-tout-ménage)
12. [Sauvegarde : une 2ᵉ copie sur un autre disque](#12-sauvegarde--une-2ᵉ-copie-sur-un-autre-disque)
13. [Ménage : mettre les originaux à l'écart](#13-ménage--mettre-les-originaux-à-lécart)
14. [Souvenirs : une sélection tournante pour le téléphone](#14-souvenirs--une-sélection-tournante-pour-le-téléphone)
15. [Travailler sur un autre ordinateur](#15-travailler-sur-un-autre-ordinateur)
16. [La base de données](#16-la-base-de-données)
17. [Confidentialité](#17-confidentialité)
18. [Dépannage](#18-dépannage)
19. [Tests](#19-tests)
20. [Aide-mémoire des commandes](#20-aide-mémoire-des-commandes)

Annexe : [Historique (dossiers créés avec une ancienne version)](#annexe--historique-dossiers-créés-avec-une-ancienne-version)

---

## 1. Ce qui est garanti

- **Aucun fichier source n'est jamais modifié ni supprimé**, ni sur le PC ni sur les téléphones ;
  il n'est **déplacé** que par `menage ecarter`, que tu lances toi-même, lot par lot, de façon
  réversible (voir ci-dessous). Seules deux commandes créent des **copies de tes photos**, toujours **nouvelles**
  et dans le dossier indiqué : la copie depuis un téléphone, et l'application du plan
  (`souvenirs` crée des versions allégées dans son propre dossier ; `plan` écrit `plan.csv`).
- **Rien n'est jamais écrasé** dans la photothèque. `annuler` ne supprime que les fichiers
  créés par l'outil, intacts, et dont aucune autre session n'a besoin — et **jamais** un contenu
  « confié » au ménage (dont la source a été écartée ou supprimée), présent ou non. Il refuse de
  toucher à quoi que ce soit si le disque de la photothèque n'est pas là ou n'est pas reconnu
  (numéro de série, marqueur), et une copie réelle exige toujours de taper `ANNULER`.
- **Le ménage ne supprime qu'à ta demande, et seulement ce qui existe deux fois ailleurs** (section 13) :
  il **renomme** d'abord les originaux, sur leur disque, dans une quarantaine (tout peut revenir avec
  `menage remettre`) ; `menage purger` ne supprime qu'après **7 jours**, une confirmation tapée, et
  la **relecture**, juste avant chaque suppression, de la copie dans la photothèque **et** dans la
  sauvegarde prouvée.
- **La sauvegarde ne fait qu'ajouter** (section 12) : rien n'y est jamais effacé ni écrasé ; une
  photo modifiée depuis garde son ancienne version à côté.
- **Une seule commande écrit à la fois** dans une base : une deuxième fenêtre est refusée
  (« Une autre commande TriPhotos travaille déjà… ») ; le verrou se libère tout seul si le
  programme s'arrête.
- **Ctrl+C à tout moment, sans risque** : relancer la même commande reprend là où elle s'était
  arrêtée. Le travail déjà fait est conservé.
- **Aucune erreur silencieuse** : une erreur sur un fichier ne bloque pas les autres. Elle est
  comptée à l'écran et enregistrée dans la base (scans : table `errors` ; application :
  `journal` ; copies de téléphone : `android_copies2`).
- **Une copie n'est jamais incomplète** : chaque fichier copié (téléphone ou photothèque) est
  vérifié par taille et empreinte SHA-256 **avant** d'être mis à sa place.
- **Le contenu fait foi, pas l'extension** : un JPEG nommé `.png`, une vidéo nommée `.mp3` ou
  une photo sans extension sont reconnus.

---

## 2. Installation (sur chaque ordinateur)

Dans **PowerShell**, installer Python (une fois), puis laisser l'outil installer le reste :

```powershell
winget install Python.Python.3.12           # Python 3.11 au minimum
# fermer puis rouvrir PowerShell
cd C:\Users\Moi\Perso\TriPhotos
python trier.py installer                   # exiftool, adb et Pillow s'ils manquent (chacun confirmé)
```

`installer` montre chaque commande et demande confirmation avant de la lancer. Le même choix
est dans l'assistant (« Installer les outils manquants », affiché seulement s'il en manque un).
`python trier.py installer pillow` n'installe que Pillow.

| Outil | Sert à | Installé par |
|---|---|---|
| exiftool | Inventaires (dates, métadonnées) | `winget` |
| adb | Téléphones Android | `winget` |
| Pillow | Souvenirs (photos allégées) | `pip`, dans le Python qui lance l'outil |

À la main, c'est équivalent à :

```powershell
winget install OliverBetz.ExifTool          # lecture des dates et métadonnées
winget install Google.PlatformTools         # adb : seulement pour les téléphones
python -m pip install pillow                # souvenirs
```

**Ferme puis rouvre PowerShell** (Windows ne voit exiftool et adb que dans une nouvelle
fenêtre ; si winget répond « déjà installé », c'est la raison), et vérifie :

```powershell
python --version        # 3.11 ou plus
exiftool -ver           # 12.58 ou plus
adb version             # seulement pour les téléphones
```

Installation manuelle d'exiftool (si winget n'est pas disponible) : télécharger le zip
sur exiftool.org, renommer `exiftool(-k).exe` en `exiftool.exe`, et placer le fichier dans un
dossier du PATH.

---

## 3. Le plus simple : l'assistant

```powershell
cd C:\Users\Moi\Perso\TriPhotos
python trier.py
```

Sans argument, `trier.py` ouvre un **menu** qui lit l'état de la base (sans la modifier), le
résume en une ligne et met en avant **l'étape suivante logique** (`→ … ← conseillé`). La flèche
n'est **pas un curseur** : on tape le **numéro** voulu puis Entrée ; Entrée seule lance le conseil.

```
TriPhotos — 2 source(s) scannée(s) · 2 téléphone(s) · plan à jour · 1 essai(s) · dernier contrôle : sur l'essai
Destination : D:\Phototheque   (900 Go libres, 270 Go à copier selon le plan)
Outils : exiftool OK · adb OK · Pillow OK

  1  Inventorier : ce PC, un disque externe, un téléphone, un dossier
  2  Reprendre ou rescanner les sources connues
  3  Plan de classement (rien n'est copié)
→ 4  Appliquer : essai réversible, puis copie réelle   ← conseillé
  5  Contrôle final
  6  Souvenirs : tirage pour le téléphone
  7  Sauvegarde et ménage : 2ᵉ copie, mise à l'écart des originaux, suppression
  8  Avancé : annuler, disques, déplacer, vérifier un téléphone, rapport, bilan, exports, journaux
  0  Quitter

Conseil : l'essai est fait : regarde-le, puis copie réelle.
(La flèche n'est pas un curseur : tape le NUMÉRO de ton choix puis Entrée ; Entrée seule = 4.)
Ton choix [4] :
```

Ce qu'il faut savoir :

- l'assistant **lance les mêmes commandes** que celles décrites dans la suite de ce document :
  mêmes garanties, mêmes messages, même base ;
- **rien ne s'écrit sans confirmation**. Entrée seule accepte les actions sans risque (scan en
  lecture seule, plan, essai, tirage des souvenirs) ; la copie vers le PC d'un téléphone est
  « non » par défaut ; la copie réelle exige de taper `COPIER` (en majuscules) et annonce ce qui
  sera copié (tout, ou une année) ; annuler une copie réelle exige de taper `ANNULER` ;
- **Inventorier** propose : ton dossier personnel, tout le disque système (sans Windows ni les
  programmes), un autre disque, **interne ou externe** (menu « Un disque externe » : liste avec
  nom et taille), un téléphone (scan, bilan, copie,
  lecture des copies et vérification, enchaînés ; si le téléphone n'est pas détecté ou pas
  autorisé, il propose de **réessayer** sans repasser par les menus), ou un dossier précis
  (glisser-déposer accepté) ;
- **Plan** : si la destination n'est pas définie, il la demande (disques avec place libre) et
  l'écrit dans `regles.toml` — **seule la ligne `racine`** est modifiée, l'ancienne version est
  gardée en `regles.toml.<date>.bak` ;
- **Appliquer** : un essai (5 fichiers par catégorie et par année, dans `<destination>_essai`),
  à regarder dans l'Explorateur, puis à annuler ; puis la copie réelle, tout ou une année. Une
  copie interrompue est **reprise** avec la même étendue. Si la destination n'a **pas assez de
  place** pour tout le plan, l'en-tête et le menu le disent avant la copie (changer de
  destination dans Plan, ou avancer année par année) ;
- **Contrôle** : rapide, complet (obligatoire avant tout ménage), ou de l'essai ;
- **Ctrl+C** : pendant une action, l'arrête et revient au menu (la relancer reprend) ; dans le
  menu principal, ne quitte pas (taper `0`) ;
- **Outils** : `Pillow ABSENT` désactive seulement les souvenirs ; `adb ABSENT`, seulement les
  téléphones ; `exiftool ABSENT`, les inventaires. S'il en manque un, le menu affiche une entrée
  **« Installer les outils manquants »** (voir section 2) ;
- les conseils « Suite : python trier.py … » des commandes ne s'affichent pas dans l'assistant :
  c'est lui qui propose la suite ;
- **un seul assistant à la fois** par base ; une commande tapée à la main en même temps reste
  déconseillée (section 16).

---

## 4. Le dossier de travail

**Un seul point d'entrée : `trier.py`.** Le plus simple est de se placer dans le dossier de l'outil :

```powershell
cd C:\Users\Moi\Perso\TriPhotos
python trier.py -h          # liste des commandes
python trier.py plan -h     # aide d'une commande
```

```
TriPhotos\
  trier.py                 point d'entrée unique
  regles.toml              TES CHOIX de classement (le seul fichier à modifier) ; créé à la première
                           utilisation à partir de regles.exemple.toml
  regles.exemple.toml      modèle neutre (ne pas modifier)
  LISEZMOI.md              ce document
  REVUE.md                 note pour une relecture du code
  essai_reel\              scripts d'essai réel sous Windows (sur des copies)
  tri_photos\              le code — ne pas modifier
  tests\                   tests automatiques (facultatifs)
  travail\                 créé automatiquement :
    inventaire.db            la base : tout ce qui a été trouvé
    inventaire.db-wal/-shm   fichiers de travail de la base (voir section 16)
    plan.csv                 le plan, fichier par fichier (créé par « trier.py plan »)
    journaux\                un journal par commande (section 16) : contient des noms de fichiers
    exports\                 listes pour Excel créées par « trier.py exporter » (section 16)
  copies_telephones\       copies des téléphones (un sous-dossier par téléphone)
  autres_sources\          médias rapportés d'un autre ordinateur (section 15), s'il y a lieu
  manifeste_transfert.tsv  empreintes pour vérifier un transfert (section 15), s'il y a lieu
```

**Emplacements par défaut** : la base (`travail\inventaire.db`), les règles (`regles.toml`),
le plan (`travail\plan.csv`) et les copies des téléphones (`copies_telephones`) sont pris **dans
le dossier de l'outil**, quel que soit le dossier courant de PowerShell. `--db`, `--regles`,
`--csv` et `--dest` restent possibles pour utiliser un autre emplacement (un chemin relatif
y est lu depuis le dossier courant). La première fois, l'outil affiche « Nouvelle base créée ».

**Une lettre seule désigne la racine du disque** : dans toutes les commandes, `D:` est lu comme
`D:\` (pour Windows, `D:` sans barre serait le dossier courant du lecteur D:, pas sa racine).

**Une seule base par ordinateur** : le PC, les disques et les téléphones s'y cumulent.

---

## 5. Inventorier un PC ou un disque

### Lancer un inventaire

```powershell
python trier.py scan "D:\Photos"
python trier.py scan "E:\"                     # un disque externe
python trier.py scan "D:\Photos" "E:\Sauvegardes"   # plusieurs à la fois
```

Pour le disque système entier, exclure les dossiers de Windows :

```powershell
python trier.py scan "C:" --exclure "C:\Windows" --exclure "C:\Program Files" --exclure "C:\Program Files (x86)"
```

Les étapes affichées :

| Étape | Ce qu'elle fait | Durée indicative |
|---|---|---|
| 0/3 Comptage | Compte les fichiers pour afficher un pourcentage | secondes à 1 min |
| 1/3 Parcours | Liste chaque fichier, reconnaît son type d'après son contenu | ~30 min pour 500 000 fichiers |
| 2/3 Métadonnées | exiftool lit les dates, l'appareil, etc. | ~40 min pour 15 000 médias |
| 3/3 Empreintes | SHA-256 de chaque média (détection des doublons) | ~5 min pour 75 Go |

### Options de `scan`

| Option | Effet |
|---|---|
| `--exclure DOSSIER` | Ne pas parcourir ce dossier (répétable) |
| `--sans-comptage` | Sauter l'étape 0 (pas de pourcentage) |
| `--no-hash` | Sauter les empreintes (déconseillé : plus de détection des doublons) |
| `--batch N` | Fichiers par appel exiftool (100 par défaut) |

### Relancer un scan

- Un nouveau scan du même endroit **ne retraite que ce qui a changé** (taille ou date
  différentes) et retente les échecs. Il va donc très vite.
- Plusieurs disques ou dossiers peuvent être scannés **en plusieurs fois** dans la même base :
  chaque endroit est suivi séparément, et scanner l'un ne touche pas aux autres.
- **Reprendre un scan interrompu** : relancer la même commande. Ajouter `--sans-comptage` évite de
  recompter (souvent 20 minutes sur de gros disques) : le total du scan précédent des mêmes dossiers
  sert alors au pourcentage. L'assistant (« Reprendre ») le fait tout seul, réutilise les exclusions
  du scan précédent **après te les avoir montrées** (tu peux les abandonner), et propose de continuer
  sans un disque débranché.
- En fin de scan : un **récapitulatif** (durée de chaque étape) et les **erreurs par cause** ;
  « rien à lire / rien à calculer » quand une étape n'avait plus rien à faire.

### Le rapport

```powershell
python trier.py rapport
python trier.py rapport --top 30     # plus d'exemples par section
```

Il présente :

- la répartition **par nature**, déterminée d'après le contenu ;
- les **médias déguisés**, dont l'extension est absente ou trompeuse ;
- les médias situés dans des **emplacements techniques** (caches, AppData, jeux, dossiers temporaires) ;
- les **doublons exacts**, et la même photo avec des métadonnées différentes ;
- la **source de la date** (EXIF, nom de fichier, date système) et les dates à vérifier ;
- les **dossiers suspects** (icônes, caches) ;
- les erreurs du dernier scan.

**Téléphones scannés** (`trier.py telephone scan`) : ils ont leur propre ligne
« Téléphones », avec pour chaque téléphone le nombre de médias **déjà sur le PC**
(contenu identique), **seulement sur le téléphone** et **sans empreinte**.
Toutes les autres statistiques, doublons compris, portent **uniquement sur les fichiers du PC**.
Sans cela, chaque photo copiée du téléphone vers le PC compterait comme un « doublon récupérable ».

⚠ Le rapport affiche de **nombreux dossiers** (doublons, dossiers techniques et suspects), mais
**aucun nom de fichier** : à leur place, `…`. Pour voir les noms : `python trier.py rapport --exemples`.
Ne le partage pas tel quel (tes dossiers et ton nom de compte y figurent).

### Cas particuliers

- **OneDrive** : les fichiers « en ligne uniquement » sont listés mais **pas ouverts**, sinon
  Windows les téléchargerait tous. Pour les inclure : clic droit sur le dossier ›
  « Toujours conserver sur cet appareil », puis relancer le scan.
- **Droits** : sans droits administrateur, certains dossiers d'autres comptes sont
  inaccessibles. Les erreurs « accès refusé » sont normales.
- **Liens et jonctions** : ils ne sont pas suivis, et un même fichier atteint par deux chemins
  n'est compté qu'une fois (les « alias »). Dans les erreurs, les alias d'un même dossier tiennent
  sur **une ligne** (nombre de fichiers et **un seul exemple** de couple de chemins) ; un alias seul
  garde sa ligne. Les « erreurs par cause » du bilan et de fin de scan comptent bien des **fichiers**.
- **Jamais parcourus**, sans ligne d'erreur (ce ne sont jamais des photos) :
  - les corbeilles, `System Volume Information`, `.git`, `node_modules`, les vignettes, la quarantaine
    du ménage et les sauvegardes TriPhotos, comme avant ;
  - le dossier **`travail\` de l'outil** (base, journaux, exports, verrou), même atteint par un
    lecteur substitué ou une jonction ; un autre dossier qui s'appelle « travail » reste parcouru.
    Une base rangée ailleurs (`--db`) et ses fichiers annexes (`-wal`, `-shm`, `.lock`) sont sautés
    aussi ; en revanche ses dossiers `journaux\` et `exports\` voisins restent parcourus (un dossier
    « exports » à toi pourrait contenir des photos) : ils ne contiennent que des `.log` et `.csv` ;
  - les **caches régénérables** reconnus par la fin de leur chemin : `AppData\Local\uv` (paquets
    Python d'uv : des dizaines de milliers de liens durs) et `.cache\huggingface` (modèles d'IA). Un
    dossier « uv » ou « huggingface » rangé ailleurs reste parcouru ;
  - le **dossier temporaire des tests de l'outil** : tout dossier dont le nom commence par `pytest-of-`
    (casse indifférente) et qui est **directement** dans `AppData\Local\Temp` (pytest y crée de fausses photos d'appareil
    et des jonctions à chaque lancement des tests). Le reste de `Temp` reste parcouru (pièces jointes
    ouvertes, exports d'applications : il peut y avoir de vraies photos), ainsi qu'un dossier
    `pytest-of-…` rangé ailleurs ;
  - les **fichiers système** `pagefile.sys`, `hiberfil.sys`, `swapfile.sys`, `DumpStack.log(.tmp)`, et
    le dossier `$SysReset` : toujours verrouillés, ils revenaient en « illisible » à chaque scan ;
  - les **copies inachevées de la photothèque** (`….part~`, laissées par une copie interrompue ou en
    erreur) : ce ne sont pas des photos. Inventoriées, elles prenaient la place de l'original dans le plan,
    et le contrôle pouvait dire COMPLET avec une photo nommée `….jpg.part~`. Le scan les annonce par une
    ligne « ⓘ N copie(s) inachevée(s) » (un nombre, sans nom), tant qu'il y en a. Refais le plan puis la
    copie : l'original est recopié sous son vrai nom et le reste de cette copie est nettoyé. S'il en
    subsiste ensuite, vérifie que l'original existe toujours avant d'en effacer un : ce serait sinon
    peut-être le seul exemplaire. **Hors** d'une photothèque de l'outil, un fichier `.part~` est examiné
    comme les autres.

  Un dossier donné **lui-même** comme racine du scan est toujours parcouru. Si ces dossiers avaient
  été inventoriés par un scan plus ancien, leurs médias sortent du plan : le scan l'annonce par une
  ligne « ⓘ N média(s) vu(s) lors d'un scan précédent sont dans un dossier désormais sauté » (un
  nombre, sans nom), et ils **restent comptés en « disparus »** dans le bilan et le rapport. C'est
  normal : rien n'est touché sur le disque. La ligne n'apparaît qu'au scan où ils sortent du plan, pas aux
  suivants. Pour qu'ils sortent, il faut rescanner **la même racine** (par exemple `C:\` si c'est `C:\` qui
  les avait inventoriés), **jusqu'au bout** : un scan d'un sous-dossier seulement, ou un scan interrompu,
  ne les retire pas du plan.
- **Dossier déplacé à la main** : voir `deplacer` en section 16.

---

## 6. Inventorier et copier un téléphone Android

Pourquoi ne pas passer par l'import de Windows (MTP/PTP) : avec des dizaines de milliers de
fichiers, l'énumération n'aboutit pas. ADB lit le téléphone directement, et c'est le
téléphone lui-même qui calcule les empreintes, avant toute copie.

### Préparer le téléphone (une seule fois)

1. Paramètres › À propos du téléphone › toucher **7 fois** « Numéro de build ».
2. Paramètres › Système › Options pour les développeurs › activer **Débogage USB**.
3. Brancher le téléphone et choisir le mode USB **« Pas de transfert de données »**.
4. `adb devices`, puis, sur le téléphone, accepter « Autoriser le débogage USB » et cocher
   **« Toujours autoriser depuis cet ordinateur »**.
5. `adb devices` doit afficher un numéro de série suivi de `device`.

### Le cycle complet (un téléphone branché à la fois)

```powershell
python trier.py telephone scan
python trier.py telephone bilan
python trier.py telephone copier
python trier.py scan "C:\Users\Moi\Perso\TriPhotos\copies_telephones"
python trier.py telephone verifier
```

| Commande | Ce qu'elle fait | Copie ? |
|---|---|---|
| `scan` | Liste tout `/sdcard`, sauf les données privées des applis. Identifie d'après leur contenu les fichiers sans extension connue, puis le téléphone calcule les empreintes. | Non |
| `bilan` | Ce qui est sur le téléphone, déjà sur le PC, à copier, et si l'espace libre suffit | Non |
| `copier` | Copie **un exemplaire** de chaque contenu absent du PC, vérifié puis placé | **Oui** |
| `trier.py scan …\copies_telephones` | Lit les métadonnées EXIF des fichiers copiés | Non |
| `verifier` | Contrôle que chaque copie existe, avec la bonne taille et la bonne empreinte | Non |

### Options

| Commande | Option | Effet |
|---|---|---|
| `scan` | `--dossier /sdcard/DCIM` | Rescanner un seul dossier du téléphone (répétable) |
| `scan` | `--sans-empreinte` | Ne pas calculer les empreintes (déconseillé) |
| toutes | `--serial NUMÉRO` | Choisir un téléphone quand plusieurs sont branchés ou présents dans la base |
| `bilan`, `copier` | `--dest DOSSIER` | Autre dossier de copies que `copies_telephones` |
| `copier` | `--inclure-corbeille` | Copier aussi la corbeille de Google Photos |
| `copier` | `--inclure-presents` | Copier même ce qui existe déjà sur le PC |
| `verifier` | `--exemples N` | Afficher N noms de fichiers par problème (sur ton écran uniquement) |

### Plusieurs téléphones

- Chaque téléphone a **son sous-dossier** : `copies_telephones\<modèle>_<numéro de série>`. Rien n'est
  écrasé, même entre deux téléphones du même modèle.
- Un contenu présent sur les deux téléphones (une photo WhatsApp reçue des deux côtés, par
  exemple) n'est **copié qu'une fois**.
- `bilan` sans `--serial` montre les deux téléphones ensemble, avec une ligne par téléphone.
  `--serial NUMÉRO` n'en montre qu'un.
- `copier` ne copie que le téléphone **branché**.

### Ce qui n'est pas copié (le bilan donne les nombres)

| Type | Pourquoi |
|---|---|
| Corbeille Google Photos (`.trashed-…`) | Photos que tu as supprimées (option `--inclure-corbeille`) |
| Statuts WhatsApp (`.Statuses`) | Les photos des autres, éphémères |
| Aperçus de liens et fichiers temporaires WhatsApp (`.Links`, `.Shared`) | Ce ne sont pas des souvenirs |
| Vignettes (`.thumbnails`), fichiers `.pending-` | Fichiers techniques |
| Fichiers qui ne sont pas des médias (PDF, jeux…) | Hors sujet |
| `Android/data`, `Android/obb` | Données privées des applications, inaccessibles |

⚠ Si Google Photos a « libéré de l'espace » sur le téléphone, certaines photos ne sont **plus**
sur le téléphone mais seulement dans le cloud. Elles se récupèrent par un export
**Google Takeout** (takeout.google.com), à décompresser puis à inventorier comme un dossier
du PC. Les fichiers `.json` de Takeout sont reconnus.

### Pendant une copie

- Laisser le téléphone **branché et déverrouillé**. La mise en veille de l'écran ne gêne pas.
- Compter environ **1 heure pour 75 Go**, selon le câble et le port USB.
- En cas d'interruption, relancer la même commande : seules les copies manquantes ou en erreur
  sont refaites. Un fichier déjà en place et identique (vérifié par empreinte) est simplement
  noté, jamais recopié en « (2) ».
- Le sous-dossier temporaire `.en_cours` est nettoyé à chaque copie et n'est jamais inventorié.
- **Ne lance pas d'autre commande pendant une copie** : elle écrit en continu dans la base.

---

## 7. Disques externes et lettres de lecteur

Windows donne une lettre à chaque disque branché, et **elle peut changer** d'un branchement à
l'autre (E: aujourd'hui, F: demain), surtout avec plusieurs disques. L'outil reconnaît chaque
disque à son **numéro de série de volume**, noté à chaque scan, copie et application.

À **chaque commande**, la base est remise d'accord avec les disques branchés :

| Situation | Ce qui se passe |
|---|---|
| Disque connu, branché sous une **autre lettre** | Ses chemins sont mis à jour (`Disque « … » retrouvé sous F:\`). Un rescan ne refait rien. Le plan est à refaire. |
| Deux disques qui ont **échangé** leurs lettres | Les deux sont remis à leur place, sans mélange. |
| Disque **débranché**, lettre libre | Rien ne change : ses fichiers restent dans la base et dans le plan. |
| Disque débranché, et sa lettre prise par **autre chose** (autre disque, lecteur réseau, disque verrouillé) | Ses chemins sont **mis de côté** (`[disque débranché …]`) : ils ne seront jamais confondus avec le nouveau disque, et reviennent dès qu'il est rebranché. |
| Disque retrouvé, mais ses fichiers connus n'y sont **pas** (échantillon de 30 fichiers, taille et date) | **Rien n'est modifié** ; un message propose `deplacer` si c'est bien lui. |
| Même numéro sous **deux lettres** (disque cloné, lecteur virtuel `subst`) | Rien n'est modifié ; message. N'en brancher qu'un. |
| Un chemin d'arrivée existe déjà dans la base | **Tout est annulé**, rien n'est écrasé ; message. |
| Disque d'une source passé sous une autre lettre **après `menage preparer`** | Le lot n'est pas « suivi » : `ecarter` le refuse avant de demander la confirmation (« Disque passé sous une autre lettre depuis la préparation », rien n'est fait). Refaire `plan`, `controle --complet`, puis `menage preparer` : le nouveau lot remplace l'ancien. Si le lot était déjà commencé, les fichiers restants sont laissés en place avec cette raison ; ceux déjà écartés se remettent normalement. |

Conseils :
- avant `appliquer`, **brancher tous les disques** qui contiennent des sources. Si un disque
  manque et que sa lettre est libre, l'application **n'est pas refusée** : ses fichiers sont
  comptés en erreur « source introuvable », et le contrôle dira « reste à copier » (rebrancher,
  puis relancer `appliquer`). Elle n'est refusée que si sa lettre est prise par un autre disque ;
- donner un **nom** à chaque disque (clic droit › Propriétés) : il apparaît dans les messages ;
- la base suit les changements de lettre, **pas `regles.toml`** : si c'est le disque de la
  photothèque qui a changé de lettre, corrige `racine` (et les chemins de `exclure_dossiers`)
  avec la nouvelle lettre, puis `plan` (l'application le rappelle si tu oublies) ;
- base créée avant ce suivi : au premier passage, chaque dossier scanné est rattaché au disque
  présent à sa lettre, **seulement** si ses fichiers y sont bien retrouvés.

Pour voir ce que l'outil voit : `python trier.py disques` (lettres, numéros, noms, et disques
connus de la base, branchés ou non ; aucun nom de fichier).

Le suivi ne fonctionne que sous Windows (lecteurs locaux et USB).

---

## 8. Les règles de classement (`regles.toml`)

C'est **le seul fichier à modifier** pour changer le classement. À la première utilisation, il est créé
à partir de `regles.exemple.toml` (racine `A_DEFINIR` : l'assistant te la fait choisir). Tout ce qui suit un `#` est
un commentaire. Les chemins s'écrivent **entre apostrophes** : `'D:\Phototheque'`. Entre
guillemets doubles, `\t`, `\n`… sont des codes spéciaux ; si tu en utilises, double les `\`.

| Section | Clé | Rôle | Exemple |
|---|---|---|---|
| `[destination]` | `racine` | Où créer la photothèque. Elle ne doit **contenir** aucun dossier scanné (pas `E:\` si `E:\Photos` est scanné) ; elle peut être **sur** un disque scanné (`E:\Phototheque` avec `E:\` scanné) | `C:\Users\Moi\Perso\Phototheque` |
| | `dossier` | Arborescence par date | `{annee}\{annee}-{mois}` → `2023\2023-07` |
| | `nom` | Nom des fichiers | `{date}_{heure}_{nom}` → `2023-07-14_153210_PXL_….jpg` |
| `[sources]` | `exclure_emplacements` | Emplacements techniques ignorés (caches, AppData, jeux…) | les 5 types |
| | `exclure_dossiers` | Dossiers entiers ignorés | dossiers de dev, autres comptes |
| | `inclure_toujours` | Exceptions aux deux exclusions ci-dessus | aucune |
| `[categories]` | `captures` | Captures d'écran | `2 Captures d'écran\{annee}` |
| | `whatsapp` | Photos et vidéos WhatsApp | `1 Photos et vidéos\{base}` (avec les photos) |
| | `photos`, `videos` | Appareil photo et téléphone | `1 Photos et vidéos\{base}` |
| | `images` | PNG, GIF, WebP sans appareil (mèmes, images web) | `3 Images diverses\{annee}` |
| | `stickers` | Stickers WhatsApp | `3 Images diverses\{annee}` |
| | `audio` | Mémos et notes vocales | `ignorer` |
| | `corbeille` | Corbeille Google Photos | `ignorer` |
| `[dates]` | `date_systeme_seule` | Aucune date fiable (ni EXIF, ni date dans le nom) | `9 À vérifier\{base}` |
| | `desaccord_jours`, `desaccord` | Désaccord entre l'EXIF et le nom, ou date suspecte | 2 jours, `9 À vérifier\{base}` |
| | `heure_locale_videos_marques` | Caméras qui écrivent l'heure locale (GoPro, DJI) | `GoPro`, `DJI` |
| | `date_telephone_fiable` | Pour un fichier copié depuis un téléphone sans autre date : utiliser la date d'enregistrement sur le téléphone plutôt que « À vérifier » | `true` |
| `[categories_par_dossier]` | `'texte' = 'catégorie'` | Force la catégorie de tout média dont un dossier parent contient ce texte | `'100PINT' = 'images'` (Pinterest) |
| `[doublons]` | `meme_image_metadonnees_differentes` | Même photo, métadonnées différentes : `plus_recente` ou `toutes` | `plus_recente` |
| | `preferer` | **Sans effet** (gardé pour mémoire) : l'ordre de choix de la copie gardée est fixe, voir section 9 | — |

**Rangement de la photothèque** (choix validé) :

```
Phototheque\
  1 Photos et vidéos\2025\2025-03\2025-03-14_153210_PXL_20250314_143210123.jpg
  2 Captures d'écran\2025\…
  3 Images diverses\2025\…
  9 À vérifier\2026\2026-06\…
```

Les numéros fixent l'ordre dans l'Explorateur (« À vérifier » en dernier). Pour en changer,
modifie les valeurs de `[categories]` et `[dates]` **avant** la vraie application : ensuite,
un changement de nom créerait de nouveaux dossiers à côté des anciens.

Les modèles utilisables : `{annee}`, `{mois}`, `{base}` (= le modèle `dossier`), et dans
`nom` : `{date}`, `{heure}`, `{nom}`. La valeur `ignorer` laisse les fichiers non classés
(**rien n'est supprimé**).

---

## 9. Le plan de classement

```powershell
python trier.py plan
python trier.py plan --csv autre_nom.csv       # relatif au dossier courant
```

**Rien n'est copié ni déplacé.** Le plan décide, pour chaque média :

| Action | Sens |
|---|---|
| `copier` | Ira dans la photothèque, à l'emplacement indiqué |
| `en_place` | Déjà dans la photothèque |
| `doublon` | Même contenu qu'un autre fichier, qui sera gardé à sa place (colonne destination) |
| `exclu` | Non classé : emplacement ou dossier exclu, catégorie ignorée (colonne raison) |

**Comment le plan décide :**

- **Stickers** : tout dossier dont le nom contient « stickers » (dont « WhatsApp Backup
  Excluded Stickers ») est reconnu.
- **Doublons** : une seule copie est gardée par contenu identique. C'est celle d'une catégorie
  non ignorée, avec une date de prise de vue, la plus grande et hors cache. Une Motion Photo
  (photo et vidéo) n'est **jamais** confondue avec sa version fixe.
- **Date** : elle est choisie parmi **toutes** les copies d'un même contenu, dans l'ordre :
  EXIF, puis nom de fichier, puis date d'enregistrement sur le téléphone (pour les copies de
  téléphone, voir `date_telephone_fiable`), puis date système. Une date d'appareil jamais réglée
  (1er janvier vers minuit, an 2000) est mise de côté.
- **« À vérifier »** : y vont les fichiers sans date fiable, ceux dont l'EXIF et le nom se
  contredisent, et les photos d'appareil trouvées **seulement** dans un cache.
- **Noms** : ils sont uniques, sans tenir compte des majuscules, et compatibles Windows.
  L'extension est corrigée si elle était fausse ou absente.

**Le résumé à l'écran** ne contient **que des nombres** : répartition par destination, par
année, par source de date, alertes et exclusions. La section **« NON pris en compte »** liste
ce qui échappe au plan : **à regarder avant d'appliquer**. Les médias situés dans des dossiers ou
emplacements **exclus par tes règles** n'y sont pas comptés (ce sont des choix). Ces lignes sont
aussi gardées avec le plan : le contrôle final (section 11) refuse le verdict `COMPLET` tant
qu'il en reste, sauf le contenu illisible.

| Ligne | Sens | Que faire |
|---|---|---|
| `contenu du téléphone absent du PC` | Pas encore copié depuis le téléphone, ou copie supprimée ou modifiée depuis. Une copie réussie et intacte n'est **jamais** comptée ici : si le PC la juge illisible (sticker animé) ou si c'est de l'audio, elle apparaît dans sa propre ligne | Finir `trier.py telephone copier`, puis rescanner `copies_telephones` |
| `contenu du téléphone exclu par un dossier/emplacement exclu` | Photo du téléphone **non copiée** parce qu'une copie existait sur le PC… mais cette copie est exclue par tes règles | Ajouter son dossier à `inclure_toujours`, ou recopier avec `copier --inclure-presents` |
| `en ligne uniquement (OneDrive…)` | Jamais analysés | « Toujours conserver sur cet appareil », puis rescanner |
| `contenu illisible` | Extension média, contenu non reconnu (ex. stickers animés WhatsApp) | Rien, en général |
| `pas encore identifiés` | Scan interrompu | Relancer le scan |
| `illisibles au dernier scan` | Fichier verrouillé ou droits insuffisants au moment du scan | Fermer l'application qui le tient, puis rescanner |

Une copie du téléphone exclue **par tes règles** (par exemple les vignettes de jeux d'un
émulateur, rangées dans un dossier de type « cache ») est un choix, pas une perte : elle
n'apparaît pas dans cette section.

**`plan.csv`** (ouvrir avec Excel), une ligne par fichier :
`action ; categorie ; date ; source_date ; alerte ; source ; destination ; taille_octets ; groupe ; raison`.
Trie ou filtre par `action`, `categorie` ou `alerte`. **Ferme-le avant de relancer le plan**
(Windows le verrouille).

**Ajuster** : modifier `regles.toml`, relancer `plan`, recommencer autant de fois que
nécessaire.

---

## 10. Appliquer le plan (créer la photothèque)

`appliquer` **copie** chaque fichier marqué `copier` vers sa destination. Les sources ne sont
jamais touchées.

### Toujours commencer par un essai

```powershell
python trier.py appliquer --echantillon 5 --racine "C:\Users\Moi\Perso\Phototheque_essai"
```

- `--echantillon 5` prend jusqu'à **5 fichiers par catégorie et par année** (photos 2019,
  vidéos 2021, captures 2022, « À vérifier »…). Ce sont toujours les mêmes d'un essai à
  l'autre.
- `--racine` envoie l'essai **dans un dossier à part**. Il est **obligatoire** avec
  `--echantillon`, et doit se trouver à côté de la vraie photothèque, jamais dedans.
- Regarde le résultat dans l'Explorateur : dossiers, noms, dates, catégories.
- Puis défais l'essai (dans l'assistant : Appliquer › Annuler les essais) :

```powershell
python trier.py annuler            # le dernier essai
python trier.py annuler --toutes   # tous les essais
```

`annuler` sans `--session` et `--toutes` ne touchent **que les essais**, jamais une copie
réelle.

Modifie `regles.toml`, relance `plan`, refais un essai… jusqu'à ce que le résultat te
convienne.

### L'application réelle

```powershell
python trier.py appliquer                 # tout
python trier.py appliquer --annee 2021    # une année à la fois
```

| Option | Effet |
|---|---|
| `--echantillon N` | N fichiers par catégorie et par année (essai, exige `--racine`) |
| `--racine DOSSIER` | Destination différente de celle du plan (essai) |
| `--annee AAAA` | Seulement cette année |
| `--forcer` | Passer outre les refus **contournables** ci-dessous (déconseillé) |

**Refus de sécurité contournables** (application réelle, sans `--forcer`) :

- un scan a eu lieu **après** le plan : relancer `plan` ;
- du contenu d'un téléphone n'arriverait pas dans la photothèque (voir « NON pris en compte »
  dans le plan) ;
- des sources sont sur un disque **débranché** dont la lettre est prise par un autre (section 7) ;
- le disque de la photothèque a **changé de lettre** alors que `regles.toml` garde l'ancienne
  (le message donne le nouveau chemin à mettre dans `racine`).

**Refus jamais contournables** :

- la racine n'est pas définie, ou son disque est introuvable ;
- l'espace libre est insuffisant (seul ce qui **reste** à copier est compté) ;
- une autre application tourne déjà sur cette photothèque (fichier `.appliquer.lock`).

**Pour chaque fichier :**

1. la source est contrôlée : elle existe, et sa taille est celle du plan ;
2. le fichier est copié sous un nom temporaire (`….part~`) ;
3. la copie est vérifiée par son **empreinte** ;
4. elle prend sa place **sans jamais écraser** un fichier existant ;
5. elle garde la **date de modification**, et sous Windows la date de création, de l'original.

Si un fichier identique est déjà en place, il est noté « déjà présent » ; un fichier différent
est laissé tel quel et signalé.

**Refaire le plan entre deux applications** (par exemple `--annee 2021`, puis un nouveau disque
scanné, puis `plan`, puis `--annee 2022`) est sans risque : ce qui a déjà été copié dans cette
photothèque, et n'a pas été modifié depuis, garde **la même destination**. Rien n'est recopié en
« (2) ». Un fichier copié puis supprimé à la main est recopié ; un fichier copié puis remplacé à
la main par un autre est laissé tel quel, et l'original est recopié à côté.

**Interruption** (Ctrl+C, disque débranché, fenêtre fermée) : relancer **la même commande**.
La session reprend où elle en était, sans relire ce qui est déjà vérifié, et les fichiers
temporaires sont nettoyés.

Le résumé final ne contient que des nombres (copiés, déjà présents, erreurs par type,
répartition par dossier).

### Annuler

```powershell
python trier.py annuler                 # le dernier ESSAI
python trier.py annuler --toutes        # tous les ESSAIS (jamais les copies réelles)
python trier.py annuler --session 3     # une session précise, essai ou copie réelle
```

Pour un essai, une confirmation `o/N` est demandée (`--oui` la saute) ; pour une **copie réelle**, il
faut **toujours** taper `ANNULER` (`--oui` n'y change rien), car elle supprime des fichiers de la vraie
photothèque. Avant toute question, le disque de la photothèque est identifié (numéro de série et
marqueur) : s'il est débranché ou si un autre disque a pris sa lettre, l'annulation est **refusée** et
rien n'est modifié — rebranche-le et relance.

> ⚠ **Après le ménage des sources, n'annule plus jamais une copie réelle** : la photothèque est
> alors le seul exemplaire de tes photos.
 `annuler` supprime **uniquement** les
fichiers créés par la session :

- **intacts** (même empreinte) : un fichier retouché depuis est conservé ;
- dont **aucune autre session** active n'a besoin.

Les dossiers devenus vides sont retirés, sans jamais remonter au-dessus de la racine. Si une
suppression échoue (fichier verrouillé), la session reste annulable : il suffit de relancer.

Un fichier dont la **source** n'existe plus, a changé ou est sur un disque débranché n'est pas supprimé
(« SEUL EXEMPLAIRE CONNU ») : rebranche le disque et relance la même commande, ou garde ces fichiers.

### Retirer les copies d'un dossier exclu après coup (`retirer`)

Cas typique : un dossier (par exemple « Projets vidéo ») a été copié dans la photothèque avant d'être
ajouté à `exclure_dossiers`. Annuler toute la session retirerait aussi tout le reste ; `retirer` ne
touche **que** les copies venues de ce dossier.

```powershell
python trier.py retirer --source "E:\Images\Projets vidéo"               # simulation : rien ne bouge
python trier.py retirer --source "E:\Images\Projets vidéo" --appliquer   # mise à l'écart
python trier.py retirer --remettre "<dossier travail\retires_…>"          # tout remettre en place
python trier.py retirer --verifier "<dossier travail\retires_…>"          # juste AVANT de le supprimer toi-même
```

`--source` est répétable, et chaque dossier doit **déjà** figurer dans `exclure_dossiers` de tes règles
(sinon refus : le plan suivant les recopierait, et un `--source` mal choisi retirerait de vraies photos).
Une copie n'est mise à l'écart que si :

- elle a été **créée** par une copie **réelle** (session non annulée) depuis l'un de ces dossiers ; les
  essais ne sont ni touchés ni bloquants ;
- **aucune source gardée** ne compte dessus (une autre source qui l'a trouvée « déjà présente », ou un
  dossier de `inclure_toujours`) ;
- une de ses **sources existe encore**, relue avec la même empreinte : sinon c'est peut-être le seul
  exemplaire, et la photothèque le garde (« SEUL EXEMPLAIRE CONNU ») ;
- elle n'était pas **en cours** de copie lors d'un arrêt brutal ;
- son contenu n'a pas été **confié** par le ménage ;
- elle est **intacte** (même taille et même empreinte qu'à la copie) : une copie retouchée depuis,
  illisible ou déjà absente est laissée telle quelle et comptée à part.

La simulation relit l'empreinte de chaque copie (une barre de progression s'affiche) : sur des vidéos,
compte du temps.

Rien n'est supprimé : les copies sont **déplacées** dans `travail\retires_<date>_a_supprimer_apres_le_<date+7>\`
(sur le même disque, sinon refus ; un sous-dossier `P1`, `P2`… par photothèque ; jamais d'écrasement), avec un
`manifeste.csv` écrit **avant** chaque déplacement. Le journal de la copie est mis à jour fichier par
fichier (statuts `retire` / `retire_dp`) : un arrêt en plein milieu laisse un état cohérent, et
`--remettre` restaure chaque ligne dans son état d'avant. Le scan ne parcourt jamais `travail\`. Les dossiers
de la photothèque devenus vides sont retirés (`--remettre` les recrée). Les sources ne bougent jamais. Le
disque de la photothèque est identifié avant (numéro de série et marqueur), pour retirer comme pour
remettre ; une photothèque située **dans** un dossier `--source` est refusée, et `--remettre` refuse une
photothèque dont la session a été annulée depuis.

Les copies retirées sont aussitôt comptées « disparues » dans la base, et le plan devient **périmé**. Ensuite :
**rescanne le disque de la photothèque (même racine que d'habitude, par exemple `E:\`), refais le plan,
reprends la copie, puis `controle --complet`**. Un doublon de ces copies trouvé dans une source gardée (par
exemple la même image dans une sauvegarde de téléphone) redevient alors « à classer » et est recopié à sa
date : c'est voulu. Quand le contrôle est COMPLET et au bout de 7 jours, lance `retirer --verifier`
sur le dossier `retires_…` : il relit un autre exemplaire de chaque fichier. Ne supprime ce dossier que s'il
répond « SANS PERTE ». Une sauvegarde faite **avant** le retrait garde ces copies (la sauvegarde n'efface jamais rien).

---

## 11. Contrôle final (avant tout ménage)

`trier.py controle` vérifie, **contenu par contenu**, que chaque photo ou vidéo que le plan garde
est bien dans la photothèque, intacte. Il ne modifie rien, ni les fichiers ni la base (il y note
seulement son résultat, table `controles`, et, pour `--complet`, une estampille dans
`Photothèque\_TriPhotos\dernier_controle.txt` : elle permet au ménage d'un autre ordinateur de vérifier
qu'il lit la base à jour ; `appliquer`, `annuler` et `menage restaurer` la périment avant de toucher à la
photothèque).

```powershell
python trier.py controle                  # rapide : taille + date des fichiers placés par l'outil
python trier.py controle --complet        # relit l'empreinte de CHAQUE fichier (long : ~ la durée d'une copie)
python trier.py controle --racine "C:\Users\Moi\Perso\Phototheque_essai"   # un essai
python trier.py controle --exemples 5     # + 5 chemins par problème (sur ton écran uniquement)
```

**Verdicts** :

| Verdict | Sens |
|---|---|
| `COMPLET` | Seulement avec `--complet` : chaque contenu gardé par le plan est présent, empreinte vérifiée, plan à jour, rien de laissé hors du plan. **Seul verdict qui autorise un ménage.** |
| `rien d'anormal (contrôle rapide)` | Le rapide ne voit pas une corruption à taille et date identiques : refaire avec `--complet` avant tout ménage |
| `INCOMPLET` | Un ou plusieurs problèmes ci-dessous : **aucun ménage** |
| `essai contrôlé` | Avec `--racine` d'essai : seul ce qui a été copié compte |

**Ce qui empêche `COMPLET`** :

| Ligne | Sens | Que faire |
|---|---|---|
| `reste à copier` | Contenu prévu, absent de la photothèque | `appliquer` (disques des sources branchés), puis contrôle |
| `un AUTRE contenu` | À sa place, un autre fichier (retouché, remplacé), et le contenu n'est nulle part ailleurs | `--exemples 5` ; remettre l'original, ou rescanner la photothèque puis `plan` + `appliquer` (l'original est recopié à côté) |
| `invérifiables` | Contenu sans empreinte (scan `--no-hash`, fichier verrouillé au scan) | Rescanner la source, puis `plan` |
| `illisibles` | Droits, disque | Vérifier le disque |
| `plan périmé` | Un scan a eu lieu après le plan | `plan`, puis contrôle |
| `contenus de téléphone n'arriveraient pas` | Voir le plan | Voir section 9 |
| `médias hors du plan : en ligne uniquement / pas encore identifiés / illisibles` | Peut-être des photos jamais analysées | Les rendre disponibles (OneDrive : « Toujours conserver sur cet appareil »), rescanner, `plan` ; ou exclure leur dossier dans `regles.toml` |

Non bloquants : les médias au **contenu illisible** (stickers animés WhatsApp…), signalés « à
garder », et les fichiers **retouchés dans la photothèque** après leur copie, si leur contenu
d'origine est présent ailleurs (une rotation faite dans la Visionneuse, par exemple, après un
rescan de la photothèque, puis `plan` et `appliquer`).

Un fichier copié à la main dans la photothèque, au bon endroit, est accepté après vérification de
son empreinte.

---

## 12. Sauvegarde : une 2ᵉ copie sur un autre disque

La photothèque est **une** copie. Avant de supprimer quoi que ce soit ailleurs (le futur
« ménage »), il en faut une **deuxième, sur un autre disque physique**, et **prouvée**.

```powershell
python trier.py sauvegarde "F:\SauvegardePhotos"             # copie ce qui manque (la 1ʳᵉ fois : tout)
python trier.py sauvegarde --verifier "F:\SauvegardePhotos"  # PROUVE la sauvegarde (voir plus bas)
python trier.py sauvegarde                                    # état des sauvegardes connues
```

**Ce qu'elle fait** — elle ne fait qu'**ajouter** :

- elle copie dans `<dossier>\Phototheque\` chaque fichier de la photothèque qui n'y est pas encore
  (y compris le dossier `_TriPhotos` et ses registres), vérifié par empreinte, puis mis en place
  **sans jamais écraser** ;
- une photo **modifiée** dans la photothèque depuis (rotation…) ne remplace jamais l'ancienne :
  l'ancienne est rangée dans `<dossier>\_versions\<date>\` ;
- une photo **retirée** de la photothèque reste dans la sauvegarde (elle n'efface jamais rien) ;
- elle met aussi une copie de la base et de `regles.toml` dans `<dossier>\_TriPhotos_base\` ;
- la relancer ne recopie que ce qui a changé ; `--complet` relit toute la photothèque au lieu de
  se fier à la taille et à la date ; Ctrl+C sans risque, la relance reprend ;
- un **lien** ou une **jonction** dans la photothèque n'est jamais suivi ni copié (il pourrait mener
  à tes documents) : il est signalé, et la sauvegarde reste incomplète tant qu'il est là.

**Où la mettre** : un dossier **vide ou nouveau** (jamais la racine d'un disque, jamais un dossier
qui contient autre chose), sur un **autre disque physique** que la photothèque : un disque interne
d'un autre PC, ou un deuxième disque externe. Elle est **faite, mais ne compte pas** pour le ménage si :

| Raison affichée | Pourquoi |
|---|---|
| `sur le MÊME disque physique` | Une partition D: du même disque que C: meurt avec lui |
| `disque … non identifiable` | Lecteur réseau, disque virtuel (VHD), volume réparti : on ne sait pas où sont les données |
| `dossier OneDrive` / `dossier synchronisé` | Une copie synchronisée peut n'être qu'« en ligne », ou disparaître avec l'original |
| `chiffré par Windows (EFS)` | Illisible après une réinstallation de Windows |

`python trier.py disques` affiche le numéro de **disque physique** de chaque lettre : deux lettres
avec le même numéro sont sur le même disque.

**La bonne lettre, le mauvais disque** : Windows redonne souvent la même lettre (E:) à des disques
différents. Si la base connaît déjà une sauvegarde et que le dossier indiqué n'en est pas une (par exemple
`E:\SauvegardePhotos` tapé par habitude alors qu'un AUTRE disque est en E:), l'outil ne crée rien : il liste
les sauvegardes connues **et où elles sont en ce moment** (retrouvées par le numéro de série de leur disque),
puis ne crée une **nouvelle** sauvegarde que si tu tapes `NOUVELLE` (ou avec `--nouvelle`).

**La prouver (`--verifier`)** : juste après une copie, Windows garde les fichiers en mémoire ; les
relire tout de suite pourrait lire la mémoire au lieu du disque, et ne prouverait rien (clé USB
contrefaite, adaptateur défaillant…). Donc, **après** la copie :

- **soit** tu **redémarres** Windows (menu Démarrer → « Redémarrer », **pas** « Arrêter » : avec
  le « démarrage rapide », « Arrêter » garde une partie de la mémoire ; l'outil le détecte et le
  dit), puis tu lances `--verifier` ;
- **soit** (disque externe) tu lances `--verifier --debrancher` : il te demande de **débrancher**
  le disque (« Retirer le périphérique »), attend qu'il ait disparu, puis de le **rebrancher**, et
  relit tout. Sans `--debrancher`, il te le propose s'il y a lieu.

`--verifier` relit **chaque** fichier (aussi long qu'une copie) et compare son empreinte ;
`--nouveaux` ne relit que ce qui n'est pas encore prouvé. Verdicts :

| Verdict | Sens / que faire |
|---|---|
| `sauvegarde PROUVÉE` | Tout a été relu depuis le disque et est identique |
| `pas encore PROUVÉ pour tout` | Des fichiers ont été copiés depuis le dernier démarrage : redémarre (ou `--debrancher`) puis relance |
| `sauvegarde ABÎMÉE` | Des fichiers manquent ou diffèrent : relance `sauvegarde <dossier>` (elle recopie, et range les copies abîmées dans `_versions` sans rien effacer), puis `--verifier`. Si ça revient : le disque faiblit |

À faire ensuite **régulièrement** (après chaque `appliquer`) : `sauvegarde <dossier>`, redémarrage,
`--verifier --nouveaux`. Et de temps en temps un `--verifier` complet, pour détecter un disque qui
s'abîme.

**Ne rien modifier à la main** dans le dossier de sauvegarde (le fichier `_TriPhotos_SAUVEGARDE.txt`
l'identifie). Un fichier ajouté à la main est signalé et ignoré. Le dossier n'est jamais inventorié
par `scan` (ce n'est pas une source).

---

## 13. Ménage : mettre les originaux à l'écart

But : que la photothèque ne soit pas « une copie de plus ». Le ménage retire les **originaux**
(dossiers du PC, disques, `copies_telephones`…) dont le contenu **exact** est dans la photothèque
**et** dans une sauvegarde prouvée. Il se fait en deux temps : **mettre à l'écart** (réversible, ici),
puis, après un délai de réflexion de 7 jours, **supprimer** (`menage purger`).

**Conditions** (la commande les vérifie et dit ce qui manque) :

1. `plan` à jour, puis `controle --complet` avec le verdict `COMPLET`, refait après chaque
   `appliquer` ou `annuler` ;
2. une sauvegarde **prouvée** sur un autre disque physique (section 12).

```powershell
python trier.py menage preparer --source "E:\Photos"     # ce qui peut être écarté — RIEN ne bouge
python trier.py menage ecarter --lot 1                   # taper ECARTER 1 : mise à l'écart
python trier.py menage remettre --lot 1                  # tout revient à sa place, à tout moment
python trier.py menage etat                              # lots, anomalies, ce qui reste dans les sources
```

**Ce que fait `ecarter`** : chaque fichier est **renommé**, sur **le même disque**, dans
`<racine du disque>\_TriPhotos_NE_PAS_SUPPRIMER\<base>\L<N>\<son chemin d'origine>`. Rien n'est
copié ni supprimé, rien n'est écrasé : cela **ne libère pas encore de place**. Juste avant, pour chaque
fichier, l'outil relit : l'original, sa copie dans la photothèque, et sa copie dans la sauvegarde —
les trois doivent avoir exactement la même empreinte. Un fichier modifié, déplacé, ou dont une
copie manque reste à sa place (la raison est comptée). Le disque doit aussi être sous la **même
lettre** qu'à la préparation (sinon : refaire `preparer`, voir section 7).

Le premier lot est limité à **50** photos/vidéos (`--max N` ensuite). Ctrl+C à tout moment : chaque
fichier est soit à sa place, soit à l'écart ; relancer la même commande termine, et `remettre` défait.

**Ce qui n'est jamais écarté** (gardé, avec la raison) : ce qui n'est pas une photo ou une vidéo ;
ce dont le contenu exact n'est pas dans la photothèque (une « même image aux métadonnées
différentes » n'est PAS le même contenu) ou pas dans une sauvegarde prouvée ; les dossiers
synchronisés (OneDrive…), gérés par un logiciel de photos (Picasa, Lightroom, digiKam, AVCHD…),
protégés par l'outil (photothèque, sauvegarde, quarantaine), les liens et jonctions, les disques
réseau ou non identifiés ; une photo accompagnée d'un fichier **du même nom d'un type inconnu**
(`IMG_1.wav`, `IMG_1.psd`…) ; une Live Photo dont une moitié doit rester (les deux partent ensemble
ou aucune) ; ce qui a été exclu par `regles.toml`.

**Compagnons** (`.xmp`, `.aae`, `.json` de Google Takeout, `._nom` des Mac, `.thm`…) : ils
contiennent tes réglages ou métadonnées. Ils sont d'abord **copiés et vérifiés** dans
`Photothèque\_TriPhotos\compagnons\L<N>\`, puis écartés **avec** leur photo. Refais une `sauvegarde`
ensuite pour qu'ils y soient aussi.

**Après l'écartement** : les contenus écartés sont « confiés » à la photothèque pour toujours —
`annuler` ne les supprimera jamais, `controle` les attend à vie. Leur provenance (chemin d'origine)
est notée dans `Photothèque\_TriPhotos\provenance.tsv`. **Regarde ta photothèque pendant
quelques jours** ; au moindre doute : `menage remettre --lot N`.

**Ne supprime JAMAIS à la main** un dossier `_TriPhotos_NE_PAS_SUPPRIMER`, ni un dossier source
« qui a l'air vide » : `menage etat` dit, pour chaque source, combien de fichiers y restent et
combien ne sont **pas** dans la photothèque. Le fichier `LISEZ-MOI.txt` de la quarantaine et son
`index.csv` (journal : la dernière ligne d'un fichier donne son état) permettent de s'y retrouver
même sans l'outil.

**Après un changement de lettre** du disque, `remettre` retrouve les fichiers par le numéro de série
du disque. Un disque débranché est « en attente » : rien n'est touché.

### Supprimer définitivement (`menage purger`)

```powershell
python trier.py menage etat                  # dit à partir de quand chaque lot peut être purgé
python trier.py menage purger --lot 1        # taper PURGER 1 ; dans une fenêtre où TU tapes
```

Possible **7 jours** au moins après l'écartement, avec le contrôle complet et la sauvegarde toujours
valables. Pour **chaque** fichier, juste avant de le supprimer, l'outil relit : sa copie à l'écart, sa copie
dans la photothèque, et sa copie dans la sauvegarde prouvée (disque de sauvegarde **branché**). Si l'une
manque ou diffère, le fichier est **gardé** à l'écart (la raison est comptée) ; le lot est alors
`PURGE_PARTIEL` et peut être relancé après correction. Les compagnons (`.xmp`…) ne sont supprimés que si
leur archive dans la photothèque est elle-même dans une sauvegarde prouvée : refais `sauvegarde` puis
`--verifier` après un écartement. C'est seulement là que la place est libérée.

### Ménage d'un AUTRE ordinateur (ex. le PC de travail)

La photothèque et sa sauvegarde ont été faites sur un autre ordinateur (le PC perso). Pour faire le ménage
des photos d'**ici**, branche ici le disque de la photothèque **et** le disque de la sauvegarde, inventorie
les dossiers d'ici avec la base d'ici, puis désigne la base de l'autre ordinateur comme **référence** :

```powershell
python trier.py scan "C:\Users\…\Images"
python trier.py menage preparer --source "C:\Users\…\Images" --reference "D:\TriPhotos\travail\inventaire.db"
python trier.py menage ecarter --lot 1          # la référence est retenue avec le lot
python trier.py menage purger --lot 1           # 7 jours plus tard, les deux disques branchés
```

- La base de référence est ouverte en **lecture seule** : elle n'est jamais modifiée. Ses disques sont
  retrouvés par leur numéro de série, même sous d'autres lettres ; si sa lettre a changé entre deux
  commandes, ajoute `--reference "<nouveau chemin>"` à `ecarter` ou `purger`.
- Ce qui compte : **le dernier contrôle complet de l'autre ordinateur** doit être `COMPLET` et postérieur à
  toute modification de sa photothèque ; chaque original n'est écarté puis supprimé que si son contenu
  exact est relu dans **cette** photothèque et dans **cette** sauvegarde prouvée.
- Le plan d'ici n'intervient pas (seul le contenu exact fait foi). Les contenus écartés sont inscrits dans
  le registre de la photothèque (`_TriPhotos\contenus_confies.tsv`) : la base de l'autre ordinateur ne
  pourra jamais les retirer.

### Commandes de secours (aucune ne supprime)

| Commande | Quand |
|---|---|
| `menage restaurer [--complet]` | Une photo dont l'original a été écarté manque dans la photothèque : elle est recopiée (depuis la quarantaine, sinon la sauvegarde) dans `9 Restaurés`, sans rien écraser. Ensuite : rescanner la photothèque, `plan`, `controle --complet` |
| `menage renoncer` | Tu as **volontairement** supprimé de la photothèque des photos dont l'original a été écarté : elles ne sont plus attendues (taper `RENONCER N` ; `--exemples` montre leur origine) |
| `menage abandonner --lot N` | Le disque d'un lot est perdu : ses fichiers sont notés « abandonnés » pour débloquer le ménage (taper `ABANDONNER N`) |
| `menage adopter <dossier L<N>>` | La base est perdue mais une quarantaine reste : elle est reprise d'après son `index.csv`, pour **remettre** les fichiers en place (pas de purge possible pour un lot repris) |

---

## 14. Souvenirs : une sélection tournante pour le téléphone

Une fois la photothèque construite et contrôlée, le téléphone n'a plus besoin de tout garder.
`trier.py souvenirs` tire **quelques Go de souvenirs**, différents à chaque tirage.

```powershell
python trier.py installer pillow   # une seule fois
python -m pip install pillow-heif  # en plus, pour les photos HEIC (iPhone) : non installé par « installer »
python trier.py souvenirs --phototheque "C:\Users\Moi\Perso\Phototheque" --sortie "C:\Users\Moi\Perso\Souvenirs" --budget 3
```

**Ce que contient un tirage :**

- **environ 20 % « ce jour-là »** : photos prises à ± 3 jours de la date du jour, les années
  précédentes, y compris à cheval sur le Nouvel An. Seules les photos à date précise y entrent
  (pas « À vérifier ») ;
- **le reste au hasard, équilibré par année** : une année chargée ne noie pas les autres ;
- **la priorité à ce qui n'a jamais été tiré.** Le tirage précédent passe en dernier, et ne
  revient que si tout le reste est déjà pris ;
- **des photos allégées** à 2 048 px (environ 0,3 à 0,6 Mo au lieu de 3 à 5 Mo), qui
  conservent la date, l'appareil, le profil couleur et l'orientation ;
- **des vidéos** copiées telles quelles, au plus 30 % du budget, sans celles de plus de 150 Mo ;
- **aucune position GPS** (photos et vidéos ; ces fichiers repartent souvent du téléphone :
  messageries, réseaux). Chaque copie est relue pour s'en assurer ; un fichier dont la position ne
  peut pas être retirée (illisible) n'est pas tiré. `--garder-gps` garde la position ;
- **ni captures d'écran, ni images diverses.**

| Option | Effet | Défaut |
|---|---|---|
| `--budget N` | Taille du tirage, en Go (1 Go = 10⁹ octets, comme sur le téléphone) | 3 |
| `--ce-jour P` | Part du budget pour « ce jour-là », en % | 20 |
| `--videos P` | Part maximale pour les vidéos, en % | 30 |
| `--video-max M` | Taille maximale d'une vidéo, en Mo | 150 |
| `--cote PX` / `--qualite Q` | Taille et qualité des photos allégées | 2048 / 85 |
| `--originaux` | Copier les photos sans les alléger | — |
| `--garder-gps` | Garder la position GPS (photos et vidéos) | retirée |
| `--exclure DOSSIER` | Dossier de premier niveau à exclure (remplace les exclusions par défaut). Le numéro d'ordre est ignoré : `Captures d'écran` exclut aussi `2 Captures d'écran` | captures, images diverses |
| `--graine N` | Refaire exactement le même tirage | aléatoire |
| `--date AAAA-MM-JJ` | Choisir la date du jour pour « ce jour-là » | aujourd'hui |
| `--etat DOSSIER` | Où ranger l'historique | `<sortie>_etat` |

**Sur le téléphone :**

1. Copie **tout le contenu** du dossier de sortie dans un dossier dédié du téléphone, par
   exemple `Pictures\Souvenirs`. Supprime d'abord l'ancien contenu de **ce dossier-là**
   seulement.
2. Dans Google Photos, **désactive la sauvegarde de ce dossier**. Sinon, chaque tirage serait
   sauvegardé à nouveau dans le cloud.
3. Le dossier de sortie ne contient **que des médias**. L'historique (les noms déjà tirés)
   reste sur le PC, dans `<sortie>_etat`.

**Sécurité :**

- La photothèque n'est jamais modifiée.
- Dans le dossier de sortie, seuls les fichiers du tirage précédent sont remplacés, et
  seulement s'ils sont **intacts** (même nom, même taille, même date). Un fichier que tu y as
  mis ou modifié est conservé.
- Une interruption laisse le tirage précédent en place, ou il est nettoyé au lancement suivant.
- Un fichier d'état illisible arrête le script avec un message, au lieu de repartir à zéro en
  silence.

**Durée :** environ 0,1 à 0,2 seconde par photo allégée, soit une dizaine de minutes pour un
tirage de 3 Go.

---

## 15. Travailler sur un autre ordinateur

Les chemins enregistrés dans une base ne valent que pour l'ordinateur qui l'a créée. La base
note le nom de son ordinateur : ouverte ailleurs, **toutes les commandes refusent** de
l'utiliser (message « Cette base a été créée sur l'ordinateur … ») et expliquent comment repartir
d'une base neuve.

### Option retenue — Emporter le dossier TriPhotos, copies des téléphones comprises

**Sur l'ancien ordinateur, avant le transfert :**

1. **Rassembler les médias du PC qui ne sont pas dans `copies_telephones`** : tout ce que le
   plan garde ailleurs (une centaine de fichiers ici : Images, Documents, Téléchargements… et
   aussi les photos de téléphone qui étaient déjà sur le PC, donc jamais copiées). Avec un plan
   à jour, la liste se fabrique depuis `plan.csv`, puis les fichiers sont copiés dans
   `TriPhotos\autres_sources\` en gardant arborescence et dates :

   ```powershell
   cd C:\Users\Moi\Perso\TriPhotos
   Import-Csv .\travail\plan.csv -Delimiter ';' -Encoding UTF8 |
     Where-Object { $_.action -eq 'copier' -and $_.source -notlike '*\copies_telephones\*' } |
     ForEach-Object { $_.source } | Set-Content .\travail\a_emporter.txt -Encoding UTF8
   $echecs = 0
   Get-Content .\travail\a_emporter.txt -Encoding UTF8 | ForEach-Object {
     $d = Join-Path .\autres_sources ($_ -replace '^([A-Za-z]):', '$1')
     New-Item -ItemType Directory -Force (Split-Path $d) | Out-Null
     try { Copy-Item -LiteralPath $_ -Destination $d -ErrorAction Stop } catch { $echecs++ } }
   "Échecs : $echecs"
   ```

   `Échecs : 0` attendu.

2. **Créer le manifeste** (empreinte de chaque fichier à transférer ; reprend celles de la base,
   ne relit que le reste) :

   ```powershell
   python trier.py manifeste creer
   ```

3. **Copier le dossier SANS `travail\`** (la base de cet ordinateur reste ici) vers le disque de
   transfert (ici `D:`) avec `robocopy`, qui reprend après une coupure et garde les dates. Le
   dossier exclu s'écrit **en chemin complet** : `/XD travail` tout court exclurait aussi tout
   dossier de photos qui s'appellerait « travail ».

   ```powershell
   robocopy C:\Users\Moi\Perso\TriPhotos D:\TriPhotos /E /DCOPY:T /COPY:DAT /R:2 /W:5 /XD C:\Users\Moi\Perso\TriPhotos\travail __pycache__
   $LASTEXITCODE
   ```

   `/E` (et non `/D`) copie tous les sous-dossiers. À la fin, la colonne « Échec » du tableau
   doit être à 0, et `$LASTEXITCODE` inférieur à 8 (0 à 7 = réussite pour robocopy). Environ
   270 Go : plusieurs heures. Relancer la même commande reprend là où elle s'est arrêtée.

**Sur le nouvel ordinateur :**

4. Brancher le disque (ou copier `TriPhotos` sur un disque interne). Installer Python, puis :

   ```powershell
   cd D:\TriPhotos                  # ta lettre
   python trier.py installer
   python trier.py manifeste verifier
   ```

   `VERDICT : transfert COMPLET et intact …` est **obligatoire** avant de continuer. Sinon,
   relancer robocopy sur l'ancien ordinateur (il ne recopie que ce qui manque). Le verdict porte sur
   `copies_telephones` et `autres_sources` **seulement** : la base (`travail\`) et `regles.toml` sont
   propres à chaque ordinateur. Celle de l'ancien ordinateur y reste, et elle seule connaît ses lots du
   ménage et ses preuves : ne supprime pas le dossier TriPhotos de l'ancien ordinateur avant d'en avoir
   fini avec son ménage (section 13).

5. **Avant le premier plan**, corriger `regles.toml` : `racine` (par exemple
   `'D:\Phototheque'`) et `exclure_dossiers` avec les chemins de **cet** ordinateur.
6. `python trier.py` : la base neuve est créée au premier inventaire. Inventorier, dans
   l'ordre : le disque qui contient `TriPhotos` (tout le disque, ou `copies_telephones` et
   `autres_sources` par « Un dossier précis »), puis « Ce PC » (dossier perso ou disque C:),
   puis chaque autre disque, **interne ou externe** (menu « Un disque externe »).
7. **Rebrancher chaque téléphone** (Inventorier › Un téléphone), obligatoire avant d'effacer
   quoi que ce soit sur un téléphone : seul le téléphone peut confirmer qu'aucun de ses
   contenus ne manque. Réponds oui à la copie : seul ce qui manque est copié.
8. Plan, essai, copie réelle, `controle --complet`. **Ne rien effacer** sur l'ancien
   ordinateur ni sur les téléphones avant `COMPLET` sur le nouveau.

**Tout sur un grand disque externe** (par exemple le disque familial de 4 To) :

- la photothèque peut être sur ce même disque, à côté de `TriPhotos` (`D:\Phototheque`) ;
  inventorier le disque entier est permis : ce qui est déjà dans la photothèque est reconnu et
  jamais recopié ; la base de l'outil, les photothèques **d'essai** et les tirages de
  **souvenirs** ne sont jamais repris comme sources ;
- pendant le tri, chaque photo existe **deux fois** (source et photothèque) : prévoir environ
  deux fois le volume des photos uniques (le plan l'indique) jusqu'au ménage ;
- la base est liée à l'ordinateur qui l'a créée : utiliser le disque **toujours depuis le même
  ordinateur** ; si sa lettre change, la base suit (section 7), mais pas `regles.toml` ;
- un seul disque = une seule copie : après le ménage, garder une **sauvegarde** de la
  photothèque ailleurs (autre disque, cloud).

### Autres options

#### Option A — Tout ramener sur un seul ordinateur

Brancher les disques de sauvegarde de l'autre ordinateur sur celui-ci, ou copier les
sauvegardes sur un disque externe, puis les inventorier dans **la même base** :

```powershell
python trier.py scan "E:\"
```

C'est la seule façon de détecter les doublons **entre** les deux ordinateurs avant le
classement.

#### Option B — Partir de zéro sur l'autre ordinateur (sans les copies des téléphones)

1. Installer les outils (section 2).
2. Copier **uniquement l'outil** : `trier.py`, le dossier `tri_photos\`, `regles.toml`,
   `LISEZMOI.md` (et `tests\` si tu veux). **Ne pas copier `travail\` ni `copies_telephones\`** :
   on part d'une base neuve, propre à cet ordinateur.
3. Adapter `regles.toml` : `racine`, et `exclure_dossiers` avec les chemins de **cet**
   ordinateur.
4. Inventorier, faire le plan, l'essayer sur un échantillon, puis l'appliquer, comme ici.
5. Pour fusionner ensuite les deux photothèques : inventorier la photothèque de l'autre
   ordinateur (sur disque externe) depuis celui-ci, comme une source ordinaire. Le plan ne
   gardera que les photos absentes de ta photothèque principale ; les autres deviendront des
   doublons.

**Lecteur réseau ou NAS** : les chemins `\\serveur\partage\Photos` fonctionnent, mais
attribuer une lettre de lecteur est plus simple (clic droit sur « Ce PC » › « Connecter un
lecteur réseau »). Les lecteurs réseau ne bénéficient pas du suivi de la section 7 : garde
toujours la même lettre.

---

## 16. La base de données

### Ce qui se passe à chaque scan

| Situation | Effet dans la base |
|---|---|
| Fichier inchangé | Juste marqué « revu » ; empreinte et EXIF conservés |
| Fichier nouveau ou modifié | Ajouté ou remplacé, puis analysé |
| Fichier disparu | Gardé mais marqué « disparu » ; ignoré par le rapport et le plan |
| Échec précédent | Retenté |

**Rien n'est jamais effacé** de la base : historique des scans (`runs`), erreurs (`errors`),
journal des copies du téléphone (`android_copies2`), sessions d'application (`sessions`) et
leur journal fichier par fichier (`journal`). Seul le **dernier plan** (`plan`) est remplacé à
chaque `trier.py plan`, et vidé par `deplacer` (ses chemins ne sont plus valables).

### Comprendre ce qui s'est passé : journal, bilan, exports

**Le journal** : chaque commande écrit un fichier dans `travail\journaux\` (à côté de la base ;
pour une autre base `--db`, à côté d'elle), nommé `AAAA-MM-JJ_HHMMSS_<commande>.log`. Il contient la
copie horodatée de l'écran (une ligne de progression n'y figure qu'à son dernier état, avec un point
d'étape par minute), les erreurs fichier par fichier, l'issue (« terminé », « INTERROMPU », « arrêt :
… ») et, sur une **erreur inattendue**, la trace Python complète. À l'écran, l'outil n'affiche que la
cause et le chemin du journal (« détail dans le journal : … »). Les 200 derniers journaux sont gardés.
Une commande refusée avant d'avoir rien créé (`--db` mal tapée…) n'écrit pas de journal.
Ouvre-le avec le Bloc-notes ; l'assistant l'ouvre par « Avancé > Ouvrir le dossier des journaux ».

**Le bilan** : l'état de la base, **disque par disque, en nombres**, sans rien modifier :

```powershell
python trier.py bilan                 # fichiers, médias, métadonnées et empreintes faites / à faire,
                                      # scans interrompus, erreurs par cause, plan, copies, sauvegardes, ménage
python trier.py bilan --exemples 5    # + 5 noms de fichiers par cas (écran seulement)
```

C'est ce qu'il faut coller pour demander de l'aide (pas le journal, qui contient des noms).

**Les exports** : une liste détaillée en CSV, qui s'ouvre directement dans Excel (séparateur `;`,
accents corrects), dans `travail\exports\` ; jamais d'écrasement (date et heure dans le nom), et un
export interrompu ne laisse aucun fichier à moitié écrit.

```powershell
python trier.py exporter erreurs            # erreurs du dernier scan (--tous : tous les scans), avec la cause
python trier.py exporter scan_restant       # médias encore sans métadonnées / sans empreinte
python trier.py exporter illisibles         # ce que le plan ne peut pas prendre en compte
python trier.py exporter a_verifier         # ce que le plan range dans « À vérifier »
python trier.py exporter exclus             # ce que le plan exclut, et pourquoi
python trier.py exporter doublons           # chaque copie en trop, avec le fichier gardé
python trier.py exporter telephone_absents  # contenus d'un téléphone qui n'arriveraient pas
python trier.py exporter copies_erreurs     # fichiers qu'une copie (essai ou réelle) n'a pas pu copier, et pourquoi
                                            # (une erreur réglée depuis par une reprise n'y figure plus)
```

La **cause** d'une erreur (colonne `cause` de l'export, « erreurs par cause » du bilan et de fin de
scan) est déduite du message **après en avoir retiré les chemins** : un fichier nommé `timeout.py` ou un
dossier `verrouillé` ne change pas la cause. Une erreur d'exiftool « File not found » est classée
« fichier disparu ».

Dans le bilan, un **téléphone** tient sur une ligne, et ses colonnes « méta » affichent `—` : les
métadonnées ne sont jamais lues sur le téléphone, mais sur sa copie au PC (`copies_telephones`).

Les listes tirées du plan sont refusées si le plan est périmé (refais-le d'abord). Un nom de fichier
qui commence par `=`, `+`, `-` ou `@` est précédé d'une apostrophe, pour qu'Excel ne l'exécute pas
comme une formule.

### Explorer la base (pour aller plus loin)

**DB Browser for SQLite** (sqlitebrowser.org) ouvre `travail\inventaire.db`. Deux règles :

- l'ouvrir **en lecture seule** (« Fichier > Ouvrir une base de données en lecture seule ») ;
- le **fermer avant de lancer une commande** : une base ouverte ailleurs donne « base occupée par
  un autre programme ».

Requêtes utiles (onglet « Exécuter le SQL ») :

```sql
-- médias par nature et état des métadonnées
SELECT kind, COUNT(*), SUM(exif_json IS NOT NULL) AS meta_ok, SUM(exif_error IS NOT NULL) AS meta_err
FROM files GROUP BY kind ORDER BY 2 DESC;
-- les scans
SELECT id, started, finished, roots FROM runs ORDER BY id;
-- erreurs du dernier scan, par étape
SELECT stage, COUNT(*) FROM errors WHERE run = (SELECT MAX(id) FROM runs) GROUP BY stage;
-- le plan, par action
SELECT action, COUNT(*), SUM(size) / 1e9 AS Go FROM plan GROUP BY action;
```

Les tables : `files` (chaque fichier vu), `runs` (scans), `errors`, `plan` / `plan_info`,
`sessions` / `journal` (copies vers la photothèque), `controles`, `sauvegardes` /
`sauvegarde_fichiers`, `menage_lots` / `menage_fichiers`, `contenus_confies`, `volumes`, `meta`.

### Fichiers `-wal` et `-shm`

`travail\inventaire.db-wal` (journal des dernières écritures) et `inventaire.db-shm` (index du
journal) sont des fichiers de travail de SQLite. Ils apparaissent quand un script tourne.

- **Ne jamais les supprimer à la main** : après un plantage, le `-wal` peut contenir les
  dernières écritures.
- Pour sauvegarder, copier ou renommer la base : **quand aucun script ne tourne**, et prendre
  les trois fichiers ensemble.

### Sauvegarder la base

C'est la mémoire de tout le projet : empreintes des téléphones, journal des copies, plan.
Faire un copier-coller de `travail\inventaire.db` (et de ses `-wal` et `-shm` s'ils existent) quand
aucun script ne tourne, surtout avant une étape importante. La commande `sauvegarde` (section 12)
en met aussi une copie cohérente dans le dossier de sauvegarde, à chaque passage.

### Après un déplacement de dossier

```powershell
python trier.py deplacer --ancien "C:\TriPhotos" --nouveau "C:\Users\Moi\Perso\TriPhotos"
python trier.py scan "C:\Users\Moi\Perso\TriPhotos\copies_telephones"
```

`deplacer` met à jour les chemins dans la base en quelques secondes, sans rien rescanner. Le
scan qui suit doit afficher « 0 nouveaux/modifiés ». L'ancien dossier ne doit plus exister.
Le plan est à relancer ensuite.

`deplacer` suit aussi la **photothèque** (sessions d'application) : après l'avoir déplacée à la
main, `deplacer --ancien … --nouveau …` permet à `annuler` de la retrouver. Pense à corriger
`racine` dans `regles.toml`.

### Une seule commande à la fois

Chaque commande qui écrit dans la base prend un **verrou** (fichier `travail\inventaire.db.lock`).
Une deuxième commande lancée en même temps, dans une autre fenêtre, est refusée sans rien
modifier. L'assistant ouvert compte comme une commande : ferme-le avant de taper une commande à
la main. Le verrou est libéré automatiquement à la fin de la commande, ou si elle plante.

### Le dossier `_TriPhotos` de la photothèque

À la première copie réelle, l'outil crée `<photothèque>\_TriPhotos\` : un marqueur
(`PHOTOTHEQUE.txt`) et, plus tard, le registre des contenus confiés au ménage
(`contenus_confies.tsv`). **Ne le supprime pas** : ces fichiers protègent tes photos même si la
base est perdue ou restaurée. Le contrôle et `annuler` les lisent.

### Identité de l'ordinateur

La base retient l'identifiant de l'installation de Windows (pas seulement le nom du PC) :
renommer l'ordinateur ne bloque rien. Après une **réinstallation de Windows sur le même PC**,
l'outil refuse la base et propose `python trier.py rattacher` (taper `RATTACHER`). Ne le fais
pas sur un autre ordinateur : les chemins de la base y seraient faux.

---

## 17. Confidentialité

- Tout tourne **sur ton ordinateur**. Les scripts n'envoient rien sur Internet.
- **Que des nombres** : `verifier`, `controle` et `manifeste verifier` (sans `--exemples`),
  `annuler`, `disques`.
- **Contiennent des noms de dossiers ou des chemins** (pas de noms de photos, mais ton nom de
  compte, tes dossiers) : `bilan` (disques et dossiers scannés, exclusions), `telephone bilan`
  (dossiers du téléphone, numéro de série), `scan` (dossiers parcourus), `rapport` (dossiers, `…` à
  la place des noms de fichiers), `plan` et `appliquer` (chemins de la base, de la racine),
  l'assistant (qui affiche tout cela).
- **Contiennent des noms de fichiers** : `plan.csv`, `manifeste_transfert.tsv`, les **journaux**
  (`travail\journaux\`), les **exports** (`travail\exports\`), toute commande avec `--exemples`
  (`rapport --exemples`, `bilan --exemples` compris), la base elle-même.
- **Position GPS** : retirée de tout le tirage des souvenirs (section 14), sauf `--garder-gps`.
- Ils restent chez toi ; masque les chemins avant de partager quoi que ce soit.

---

## 18. Dépannage

| Message ou symptôme | Que faire |
|---|---|
| `exiftool introuvable` | `python trier.py installer` (ou `winget install OliverBetz.ExifTool`), puis rouvrir PowerShell |
| `adb introuvable` | `python trier.py installer` (ou `winget install Google.PlatformTools`), puis rouvrir PowerShell |
| `Pillow ABSENT` / souvenirs impossibles | `python trier.py installer pillow` |
| `aucun téléphone détecté` | Autre câble ou port ; si `adb devices` reste vide en mode USB « Pas de transfert de données », essayer « Transfert de fichiers » |
| `téléphone non autorisé` | Déverrouiller le téléphone, accepter « Autoriser le débogage USB » |
| `plusieurs appareils branchés` | En débrancher un, ou ajouter `--serial NUMÉRO` |
| `ERREUR de communication` / `liste … incomplète` | Câble ou veille : **rien de faux n'est enregistré**, relancer |
| `espace INSUFFISANT` / `Copie annulée` | Libérer de la place, ou choisir une autre `--dest` |
| Copies « en erreur » | Relancer `copier` : seules celles-ci sont refaites |
| `Une autre commande TriPhotos travaille déjà sur cette base` | Une autre fenêtre (ou l'assistant) tourne : attends la fin ou ferme-la, puis relance |
| `… comme celui-ci, mais l'identifiant de Windows a changé` | Windows réinstallé sur le même PC : `python trier.py rattacher` (section 16) |
| `Annulation REFUSÉE : le registre des contenus confiés est illisible` | Vérifie le disque de la photothèque (droits, câble) ; rien n'a été supprimé |
| `Annulation REFUSÉE : le disque de la photothèque … n'est pas là ou n'est pas reconnu` | Branche le disque de la photothèque (le bon : même numéro de série), puis relance ; rien n'a été modifié |
| `contenu CONFIÉ …, ABSENT de la photothèque` (annuler) | Un contenu confié au ménage manque : `menage restaurer` le recopie ; `menage renoncer` si tu l'as supprimé exprès |
| `TRIPHOTOS_… est définie dans cette fenêtre mais IGNORÉE` | Variable de test oubliée : sans effet ; `Remove-Item Env:<nom>` pour ne plus voir le message |
| `lien(s) ou jonction(s) dans la photothèque` (sauvegarde) | Jamais suivis ni sauvegardés : remplace-les par de vrais dossiers (ou retire-les), puis relance la sauvegarde |
| `Cette base a été créée sur l'ordinateur …` | Le dossier `travail\` vient d'un autre ordinateur : renomme-le (le message dit comment) ; une base neuve sera créée ici (section 15) |
| `Une base existe encore à l'ancien emplacement` | Base d'une ancienne version à la racine de TriPhotos : voir l'annexe « Historique » |
| `Un autre assistant est déjà ouvert sur cette base` | Ferme l'autre fenêtre ; s'il n'y en a pas (plantage), le verrou se libère tout seul : relance |
| `APERÇU seulement (aucun lot créé)` (ménage) | Une condition manque (plan, contrôle complet, lot interrompu) : fais ce qui est indiqué |
| `contenu absent d'une sauvegarde prouvée` (ménage) | `sauvegarde <dossier>`, redémarrage, `sauvegarde --verifier`, puis `menage preparer` |
| `en attente de leur disque` (ménage) | Branche le disque des fichiers concernés, puis relance |
| `place d'origine occupée (rien écrasé)` | Un autre fichier est revenu à cet endroit : déplace-le, puis `menage remettre --lot N` |
| `Délai de réflexion : … pourra être purgé à partir du …` | Normal : attends la date indiquée (`menage etat` la rappelle) |
| `GARDÉS à l'écart : …` (purge) | Rien n'est perdu : corrige ce qui est dit (sauvegarde à refaire et prouver, disque à brancher…) puis relance `purger`, ou `remettre` |
| `La suppression définitive ne se lance que dans une fenêtre où tu tapes…` | Lance `purger` toi-même dans PowerShell (pas depuis un script) |
| `ANOMALIE` (ménage) | Rien n'est supprimé : `menage etat --exemples`, puis `menage remettre --lot N` ; demande de l'aide si elle reste |
| `sauvegarde … NE COMPTE PAS` | Elle est faite, mais pas sur un autre disque physique (ou synchronisée, chiffrée) : choisis un dossier sur un autre disque (section 12) |
| `Ce dossier n'est pas vide et n'est pas une sauvegarde TriPhotos` | Choisis un dossier vide ou nouveau ; rien n'a été touché |
| `… n'est PAS une sauvegarde existante, et cette base en connaît déjà` | Mauvais disque sous la bonne lettre ? Utilise l'emplacement « branchée en ce moment » affiché ; pour une vraie 2ᵉ sauvegarde, tape `NOUVELLE` |
| `sauvegarde d'une AUTRE base TriPhotos` | Ce dossier appartient à une autre base (autre PC) : choisis-en un autre |
| `pas encore PROUVÉ` (sauvegarde) | Redémarre Windows (« Redémarrer ») ou utilise `--debrancher`, puis relance `--verifier` |
| `démarrage rapide` / `numéro de démarrage … pas lisible` | « Arrêter » ne vide pas la mémoire : utilise « Redémarrer », ou `--verifier --debrancher` |
| `AVEC RÉSERVE` (sauvegarde) | D'anciens fichiers gardés en plus sont abîmés ou ont disparu. Si tu n'as pas retiré ces photos toi-même, ne vide aucune source et lance `controle --complet` |
| `COPIE de la sauvegarde` / `n'est pas là où cette base connaît la sauvegarde` | Deux dossiers portent le même marqueur, ou la sauvegarde a été déplacée : suis le message ; une sauvegarde déplacée est à prouver de nouveau |
| `sauvegarde INCOMPLÈTE` | Des photos de la photothèque n'y sont pas encore : relance `sauvegarde <dossier>`, puis `--verifier` |
| `sauvegarde ABÎMÉE` | Relance `sauvegarde <dossier>` (recopie, garde les copies abîmées dans `_versions`), puis `--verifier` ; si ça revient, le disque faiblit |
| `Le disque de la sauvegarde a disparu pendant la vérification` | Câble ou alimentation : rebranche et relance ; rien n'a été noté « manquant » |
| `manifeste … INCOMPLET` | Transfert incomplet : relance robocopy sur l'ancien ordinateur, puis `manifeste verifier` (section 15) |
| `Base introuvable` | Aucun scan encore fait, ou `--db` erroné. Sans `--db`, la base est `travail\inventaire.db` à côté de `trier.py` |
| `Dossier introuvable` | Vérifier le chemin ; pour un disque entier, écrire `"E:\"` |
| `Disque « … » retrouvé sous X:` | Normal : le disque a changé de lettre, la base suit. Refaire le plan |
| `mis de côté … reviendront quand il sera rebranché` | Normal : rebrancher ce disque avant `appliquer` |
| `fichiers connus n'y sont pas retrouvés : chemins NON modifiés` | Pas le bon disque, ou contenu changé : vérifier, puis `deplacer` si c'est bien lui |
| `apparaît sous plusieurs lettres` | Disque cloné ou lecteur `subst` : n'en brancher qu'un |
| `Mise à jour des disques ANNULÉE` | Conflit de chemins : `deplacer` pour trancher (rien n'a changé) |
| `fichiers sont sur un disque débranché` (appliquer) | Rebrancher le disque, puis `plan` |
| `la photothèque … est maintenant sous …` | Mettre ce chemin dans `racine` de `regles.toml`, puis `plan` |
| `plan.csv … ouvert dans Excel` | Fermer Excel, relancer (le plan précédent est intact) |
| `racine … contient un dossier scanné` | Choisir une racine **à côté** des sources |
| `Erreur dans regles.toml` | Chemins entre apostrophes `'C:\…'` ; voir la ligne indiquée |
| `Un échantillon s'applique dans une racine d'ESSAI` | Ajouter `--racine "<dossier d'essai>"` |
| `La racine d'essai doit être À CÔTÉ` | Choisir un dossier d'essai hors de la photothèque |
| `Application refusée : … APRÈS le plan` | Relancer `trier.py plan`, puis appliquer |
| `Une autre application semble en cours` | Attendre ; si rien ne tourne (plantage), supprimer le `.appliquer.lock` indiqué |
| `destination déjà occupée par un AUTRE fichier` | Un fichier différent porte déjà ce nom : il est conservé ; voir `plan.csv` |
| `source introuvable` / `source modifiée depuis le plan` | Relancer le scan de la source, puis le plan |
| `copie différente de l'original` | Disque ou câble instable, ou source modifiée pendant la copie : relancer |
| `modifié ou non vérifiable : CONSERVÉ` (annuler) | Fichier retouché après la copie : volontairement gardé |
| `conservé : utilisé par la session N` (annuler) | Une autre session en dépend : annuler aussi celle-ci, si voulu |
| `caractère invisible` dans les règles | Un `\t` ou `\n` entre guillemets doubles : passer en apostrophes |
| Beaucoup de « disparus » dans le rapport | Normal après un `--exclure`, un déplacement (voir section 16), ou le premier scan qui saute les caches et le dossier `travail\` (section 5, « Cas particuliers ») |
| Erreurs « accès refusé » | Normal sur les dossiers système ou d'autres comptes |
| `Traceback … KeyboardInterrupt` / `Interrompu (Ctrl+C)` | C'est un Ctrl+C : relancer la même commande |
| `Erreur inattendue : … détail dans le journal : …` | La cause est sur l'écran ; le détail (trace complète) est dans le journal indiqué. Colle-moi la cause et `python trier.py bilan`, pas le journal (il contient des noms de fichiers) |
| `base occupée par un autre programme` | DB Browser (ou une autre fenêtre TriPhotos) a la base ouverte : ferme-le, puis relance |
| `disque de la base inaccessible` | Le disque qui porte `travail\` a décroché (câble, mise en veille) : rebranche-le, puis relance ; rien n'est perdu |
| `Cette liste vient du plan : plan PÉRIMÉ` (exporter) | Un scan a eu lieu depuis le plan : `python trier.py plan`, puis relance l'export |
| `(journal désactivé pour cette commande …)` | Le journal n'a pas pu être écrit (disque plein, droits) : la commande continue normalement |
| `database is locked` | Deux commandes écrivaient dans la base en même temps : relancer celle qui s'est arrêtée. Rien n'est perdu ; une copie de téléphone reconnaît les fichiers déjà en place. Les scripts attendent désormais jusqu'à 5 minutes leur tour, mais **une commande à la fois** reste la règle. |

Pour comprendre ce qui s'est passé : `python trier.py bilan`, les journaux et les exports
(section 16, « Comprendre ce qui s'est passé »). Pour aller plus loin : DB Browser for SQLite, en
lecture seule (section 16, « Explorer la base »).
Par exemple : `SELECT * FROM errors ORDER BY run DESC`.

---

## 19. Tests

Facultatif, pour vérifier les scripts sur un nouvel ordinateur :

```powershell
python -m pip install pytest pillow
python -m pytest -q tests
```

Les tests du téléphone (`tests\test_telephone.py`) simulent un téléphone et ne tournent
que sous Linux ou macOS.

Quelques tests fabriquent des vidéos avec **ffmpeg** (dont celui qui vérifie que la position GPS est
retirée des vidéos des souvenirs) : sans ffmpeg, ils sont ignorés (« skipped »). L'outil, lui, n'en a
jamais besoin. Pour les faire tourner : `winget install Gyan.FFmpeg`, puis rouvrir le terminal. Sous
Windows, une suite complète donne environ 510 tests réussis et 72 ignorés (téléphone, tests propres à
Linux, et ceux qui demandent ffmpeg s'il manque), en une quinzaine de minutes.

Les tests simulent les disques, les démarrages de Windows et l'identité du PC par des variables
(`TRIPHOTOS_VOLUMES`, `TRIPHOTOS_DISQUES`, `TRIPHOTOS_BOOT`, `TRIPHOTOS_MACHINE_ID`). Elles ne sont lues
qu'en **mode test** (`TRIPHOTOS_MODE_TEST=1`, posé par `tests\conftest.py`) : en mode test, l'outil ne
voit **que** le matériel simulé (ni tes disques, ni le registre) ; hors mode test, ces variables sont
ignorées, avec un avertissement. Une variable oubliée ne peut donc jamais « prouver » une sauvegarde.

**Essai réel sous Windows** (sauvegarde + ménage, sur des **copies**) : le dossier `essai_reel\`
contient trois scripts. `essai_1.ps1` copie une trentaine de photos des téléphones dans
`D:\TP_essai\sources`, crée une photothèque d'essai dans `C:\Users\…\Perso\TP_essai`, la contrôle et
la sauvegarde sur D: ; après un **redémarrage**, `essai_2.ps1` prouve la sauvegarde, écarte puis remet
le lot, et vérifie que les sources sont exactement comme avant ; `essai_3.ps1` (facultatif) écarte puis
**supprime définitivement** les copies de l'essai — le délai de 7 jours est ramené à 0 pour cette base
d'essai seulement (variable `TRIPHOTOS_ESSAI_DELAI_JOURS`, qui n'agit que sur une base **marquée
« essai »** par le script, et jamais sur la base normale, même atteinte par un autre chemin) — et vérifie
qu'aucun contenu n'est perdu ; `essai_nettoyer.ps1` efface l'essai.

```powershell
powershell -ExecutionPolicy Bypass -File .\essai_reel\essai_1.ps1
```

---

## 20. Aide-mémoire des commandes

```powershell
# --- Tout, pas à pas
python trier.py

# --- Outils manquants (exiftool, adb, Pillow)
python trier.py installer

# --- Transfert vers un autre ordinateur (section 15)
python trier.py manifeste creer           # avant, sur l'ancien
python trier.py manifeste verifier        # après, sur le nouveau

# --- PC / disques
python trier.py scan "<dossier ou E:\>" [--exclure "<dossier>"]
python trier.py rapport [--top 30] [--exemples]
python trier.py deplacer --ancien "<ancien>" --nouveau "<nouveau>"
python trier.py rattacher                 # Windows réinstallé sur le même PC
python trier.py scan "<…>" --sans-comptage  # reprise sans recompter (total du scan précédent)

# --- Comprendre ce qui se passe (lecture seule ; journaux : travail\journaux\)
python trier.py bilan [--exemples 5]
python trier.py exporter erreurs|scan_restant|illisibles|a_verifier|exclus|doublons|telephone_absents|copies_erreurs

# --- Téléphone (un seul branché)
python trier.py telephone scan [--dossier /sdcard/DCIM]
python trier.py telephone bilan [--serial N]
python trier.py telephone copier [--inclure-corbeille]          # vers copies_telephones
python trier.py telephone verifier [--serial N] [--exemples 5]

# --- Disques
python trier.py disques                   # lettres, numéros de série, disques physiques

# --- Ménage (section 13 ; réversible)
python trier.py menage preparer --source "<dossier>" [--max N] [--reference "<base d'un autre PC>"] [--exemples]
python trier.py menage ecarter --lot N
python trier.py menage remettre --lot N
python trier.py menage etat [--exemples]
python trier.py menage purger --lot N               # après 7 jours ; taper PURGER N
python trier.py menage restaurer | renoncer | abandonner --lot N | adopter "<dossier L<N>>"

# --- Sauvegarde (section 12)
python trier.py sauvegarde "<dossier sur un AUTRE disque>" [--complet] [--nouvelle]
python trier.py sauvegarde --verifier "<dossier>" [--nouveaux] [--debrancher] [--exemples]
python trier.py sauvegarde

# --- Classement
python trier.py plan
python trier.py appliquer --echantillon 5 --racine "<dossier d'essai>"
python trier.py appliquer [--annee 2021] [--forcer]
python trier.py annuler [--session N | --toutes] [--oui]   # --oui : essais seulement ; une copie réelle demande ANNULER
python trier.py retirer --source "<dossier exclu après coup>" [--appliquer]   # sans --appliquer : simulation
python trier.py retirer --remettre "<dossier travail\retires_…>"
python trier.py controle [--complet] [--racine "<essai>"] [--exemples 5]

# --- Souvenirs pour le téléphone
python trier.py souvenirs --phototheque "<photothèque>" --sortie "<dossier>" [--budget 3] [--ce-jour 20] [--videos 30] [--garder-gps]
```

---

## La suite (pas encore faite)

- **Projet annexe (v2)** : rassembler les « sauvegardes de sauvegardes » (documents, téléchargements,
  vidéos…) dans une seule sauvegarde organisée comme un compte Windows. Hors photos : à part.
- **Téléphones** : jamais touchés par l'outil ; un rapport dira « tout le contenu du téléphone X est
  dans la photothèque et la sauvegarde », et c'est toi qui libéreras la place.
- **Option possible** : déplacer plutôt que copier depuis le dossier `copies_telephones` (qui ne contient
  que nos copies), si l'espace disque manque.

---

## Annexe — Historique (dossiers créés avec une ancienne version)

Inutile sur un nouvel ordinateur. À lire seulement si le dossier TriPhotos date d'avant le point d'entrée unique `trier.py`.

### Passage au point d'entrée unique (une seule fois, sur un dossier créé avant)

Avant, les scripts étaient à la racine, la base `inventaire.db` aussi, et les copies des
téléphones dans `Pixel\`. **Aucune commande ne doit tourner** pendant ces étapes :

```powershell
cd C:\Users\Moi\Perso\TriPhotos
mkdir travail
Move-Item inventaire.db* travail\          # la base + ses -wal / -shm s'ils existent
Move-Item plan.csv travail\
Rename-Item Pixel copies_telephones
python trier.py deplacer --ancien "C:\Users\Moi\Perso\TriPhotos\Pixel" --nouveau "C:\Users\Moi\Perso\TriPhotos\copies_telephones"
python trier.py telephone verifier          # doit dire « restant à copier selon le plan : 0 » et « … : OK »
python trier.py scan "C:\Users\Moi\Perso\TriPhotos\copies_telephones"   # doit dire 0 nouveaux/modifiés
python trier.py plan                        # le plan est toujours à refaire après deplacer
Remove-Item inventaire.py, inventaire_android.py, classer.py, souvenirs.py, test_*.py
Remove-Item __pycache__ -Recurse
```

Garde-fous :
- tant que l'ancienne base est à la racine, les commandes **refusent** de démarrer (pour ne pas
  créer une base vide à côté) ;
- `telephone copier` **refuse** de copier ailleurs que là où sont déjà les copies précédentes ;
  si ce dossier est introuvable (disque débranché), il **avertit** seulement : Ctrl+C, rebrancher,
  puis relancer avec `--dest` ;
- ne rejoue pas d'anciennes commandes de l'historique avec `--db inventaire.db` : ce chemin
  relatif créerait une nouvelle base vide à la racine.

**Anciennes commandes** (avant le point d'entrée unique). Mêmes options, mais **sans
`--db inventaire.db`** (la base est maintenant dans `travail\`), et `--dest` n'est plus
nécessaire pour `telephone copier` :

| Avant | Maintenant |
|---|---|
| `python inventaire.py scan / rapport / deplacer …` | `python trier.py scan / rapport / deplacer …` |
| `python inventaire_android.py scan / bilan / copier / verifier …` | `python trier.py telephone scan / bilan / copier / verifier …` |
| `python classer.py plan / appliquer / annuler …` | `python trier.py plan / appliquer / annuler …` |
| `python souvenirs.py …` | `python trier.py souvenirs …` |
