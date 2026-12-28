# Note pour une relecture hostile de TriPhotos

À lire avant de relire le code. Le but de la relecture : **trouver comment perdre, abîmer ou exposer une
photo de famille**, pas juger le style. Les photos sont irremplaçables : la tolérance est zéro.

## 0. Règles pour le relecteur

- **Ne jamais ouvrir, lister ni copier les photos de l'utilisateur** (`copies_telephones\`, `autres_sources\`,
  la photothèque, les sauvegardes, `travail\` qui contient la base avec des noms de fichiers). Travailler
  sur le **code** et sur des données **fabriquées** (les tests le font).
- Ne rien lancer sur les vrais disques sans l'accord de l'utilisateur : les essais réels se font sur des
  copies (`essai_reel\`, section 5).
- Chaque constat : gravité (critique / majeur / mineur), endroit précis, **scénario concret** de perte ou de
  blocage, correction proposée, et si possible un test qui échoue.

## 1. Ce que fait l'outil (une phrase par module)

| Module | Rôle |
|---|---|
| `trier.py` | Point d'entrée unique (`python trier.py <commande>`) ; sans argument : l'assistant |
| `tri_photos/inventaire.py` | `scan` (lecture seule) : inventaire SQLite, exiftool, SHA-256 ; une base **par ordinateur** |
| `tri_photos/volumes.py` | Suivi des disques par **numéro de série** (lettres qui changent, disques débranchés) |
| `tri_photos/telephone.py` | Copie des téléphones Android (adb), vérifiée, jamais d'écrasement |
| `tri_photos/classer.py` | `plan` (rien n'est copié), `appliquer` (copie vérifiée vers la photothèque), `annuler` |
| `tri_photos/controle.py` | `controle --complet` : chaque contenu attendu est dans la photothèque, empreinte relue |
| `tri_photos/sauvegarde.py` | 2ᵉ copie **additive** sur un autre disque physique ; preuve par relecture après redémarrage/débranchement |
| `tri_photos/menage.py` | Ménage des originaux : `preparer` → `ecarter` (quarantaine, réversible) → `purger` (≥ 7 jours) ; secours |
| `tri_photos/socle.py` | Garde-fous communs : verrou, époques, identité du PC, marqueurs sur disque, registre des contenus confiés, disques physiques, démarrage Windows |
| `tri_photos/assistant.py` | Menu pas à pas (appelle les commandes ci-dessus) |
| `tri_photos/manifeste.py` | Prouver qu'un transfert du dossier vers un autre PC n'a rien abîmé |
| `tri_photos/journal.py` | Un journal par commande (copie de l'écran, détails, trace des erreurs inattendues) ; jamais bloquant |
| `tri_photos/bilan.py` | `bilan` : état de la base en nombres, en LECTURE SEULE |
| `tri_photos/exports.py` | `exporter` : listes CSV pour Excel (lecture seule ; jamais d'écrasement ; anti-formules) |
| `tri_photos/souvenirs.py` | Tirage de photos allégées pour le téléphone (sorties de l'outil, jamais des sources) |
| `tri_photos/outils.py` | Installation d'exiftool / adb / Pillow |

Mode d'emploi complet : `LISEZMOI.md`.

## 2. Les règles qui ne doivent JAMAIS être enfreintes

1. **Aucune source n'est modifiée.** Un original ne quitte sa place que par `menage ecarter` : renommage sur
   le **même disque**, sans écrasement, après relecture de l'original, de sa copie dans la photothèque et de
   sa copie dans une sauvegarde prouvée. `remettre` le ramène à tout moment.
2. **Rien n'est jamais écrasé** (photothèque, sauvegarde, quarantaine, retour). Primitive unique :
   `socle.deplacer_sans_ecraser` ; copies via fichier temporaire + empreinte + placement sans écrasement.
3. **Une seule voie de suppression d'une photo que l'outil n'a pas créée : `menage purger`** — après 7 jours,
   confirmation tapée dans un terminal, et, **juste avant chaque suppression**, relecture de la copie de la
   photothèque **et** de la copie de la sauvegarde (vrais fichiers, pas des liens, sur deux disques
   physiques différents), puis de la copie à l'écart, supprimée par le même accès verrouillé (Windows).
4. **Contenus confiés à vie** : dès qu'un original est écarté, son empreinte est inscrite (base + fichier
   `Photothèque\_TriPhotos\contenus_confies.tsv`) **avant** le geste ; `annuler` ne peut plus jamais supprimer
   ce contenu de la photothèque, `controle` l'attend pour toujours.
5. **Une sauvegarde ne compte** que sur un **autre disque physique** que la photothèque, hors dossier
   synchronisé / chiffré EFS, et **relue depuis le disque** après un vrai redémarrage (compteur `BootId`,
   démarrage complet) ou un débranchement observé. Elle n'efface ni n'écrase jamais rien (`_versions\`).
6. **Isolation par marqueurs posés sur les disques** : photothèque (`_TriPhotos\PHOTOTHEQUE.txt`),
   sauvegarde (`_TriPhotos_SAUVEGARDE.txt`), quarantaine (`_TriPhotos_NE_PAS_SUPPRIMER`) ne sont jamais des
   sources ; ils protègent même si la base est perdue ou remplacée.
7. **Toute coupure (Ctrl+C, plantage, câble arraché) laisse un état récupérable** : écriture anticipée
   (intention → geste → résultat), rapprochement au lancement suivant, jamais résolu par une suppression.
8. **Confidentialité** : aucun nom de photo (fichier) à l'écran sans `--exemples` (y compris dans les erreurs
   et `rapport`, qui montre les dossiers seulement) ; aucune position GPS dans les souvenirs (sauf
   `--garder-gps`).
9. **Le disque est identifié avant chaque geste** (numéro de série à la lettre attendue) ; sinon « en attente »
   ou refus (`annuler`).

## 3. Les endroits délicats (à attaquer en priorité)

- `menage.py` : `_verifier_un`, `_ecarter_groupe` (tout le groupe ou rien : Live Photo, compagnons),
  `_deplacer_un`, `_purger_un` / `supprimer_verrouille`, `rapprocher` (table d'états), `Ctx.garant_relu` /
  `sauvegarde_relue`, `Ref` (base d'un **autre** ordinateur en référence : remappage par numéro de série,
  estampille du dernier contrôle), `_adopter` (journal `index.csv` non fiable par nature).
- `sauvegarde.py` : `cmd_copier` (écriture anticipée `invalider`, mise de côté des anciennes versions),
  `cmd_verifier` (preuve : ne jamais marquer « prouvé » un fichier non relu après redémarrage),
  `retrouver` / `confirmer_nouvelle` (la bonne lettre, le mauvais disque).
- `classer.py` : `annuler_session` (ne supprime que des copies intactes de l'outil, jamais un contenu confié),
  `appliquer` (reprise, verrou, estampille périmée avant de toucher à la photothèque).
- `volumes.py` : `suivre` / `remap_prefix` (disques qui changent de lettre, débranchés, clonés).
- `socle.py` : `Verrou`, `confier` / `confies` (registre illisible ⇒ on refuse), `boot_id` / `meme_demarrage`,
  `disque_physique` (ctypes, IOCTL), `attributs_refuses` (liens, jonctions, fichiers en ligne).
- Windows : lettres réutilisées, chemins > 260 caractères (`long_path`), casse, exFAT, démarrage rapide,
  OneDrive « en ligne seulement », antivirus qui garde un fichier ouvert.

## 4. Lancer les tests

```powershell
python -m pip install pytest pillow
python -m pytest -q tests                      # ~550 tests, ~7 min ; exiftool requis
```

- Les tests fabriquent leurs propres photos dans un dossier temporaire ; ils ne lisent jamais les vraies.
- Des variables d'environnement simulent les disques : `TRIPHOTOS_VOLUMES` (dossier → numéro de série),
  `TRIPHOTOS_DISQUES` (dossier → disque physique), `TRIPHOTOS_BOOT` (numéro de démarrage),
  `TRIPHOTOS_MACHINE_ID` (identité du PC). Elles ne sont lues qu'avec `TRIPHOTOS_MODE_TEST=1` (posé par
  `tests\conftest.py`) ; en mode test, l'outil ne voit QUE le matériel simulé (ni registre, ni vrais
  disques), si bien que la suite donne le même résultat sous Windows et sous Linux. Hors mode test, elles
  sont ignorées avec un avertissement (`socle.simulation`, `socle.windows_reel`).
- `tests\test_telephone.py` simule un téléphone et ne tourne que sous Linux/macOS ; les tests qui fabriquent
  des vidéos demandent ffmpeg (ignorés sans lui ; l'outil n'en a pas besoin).
- Les familles de tests : N (nominal), A (alternatif), E (erreur), R/X/L (constats des relectures
  hostiles précédentes, gardés comme tests de non-régression).

## 5. Essai réel sous Windows (sur des copies)

`essai_reel\` : `essai_1.ps1 [-Disque E] [-Photos <dossier>]` (échantillon copié depuis `copies_telephones`
ou `-Photos`, scan, plan, photothèque d'essai, contrôle, sauvegarde sur le disque externe), **redémarrage**, `essai_2.ps1` (preuve, écarter, remettre, comparaison des
empreintes), `essai_3.ps1` (écarter puis **supprimer** les copies ; délai ramené à 0 pour la base d'essai
seulement), `essai_nettoyer.ps1`. Les trois essais ont réussi le 3 novembre 2026 sur un PC Windows 11
(C: + disque USB), puis de nouveau le même soir avec la version actuelle (après la relecture Claude Code) :
redémarrage complet détecté (`b:67` -> `b:68`), sauvegarde prouvée, 34 sources identiques après
écarter/remettre, purge de 31 fichiers (délai levé par le marqueur de la base d'essai), `.xmp` gardé puis
remis, 0 contenu perdu. Les refaire après toute modification de `menage.py`, `sauvegarde.py` ou `socle.py`.

## 6. Déjà vu par les relectures précédentes (ne pas s'y arrêter, sauf régression)

Chaque phase a eu au moins deux relectures hostiles ; les constats sont corrigés et couverts par des tests :
fausses preuves de sauvegarde (fichier disparu ou illisible qui gardait sa preuve, coupure brutale, horloge
au lieu du compteur de démarrages, démarrage rapide), compagnons partagés et Live Photos coupées en deux,
lettre changée entre écarter et remettre, copie de la photothèque qui était un **lien** vers la quarantaine,
fichier modifié entre relecture et suppression, `index.csv` forgé (`adopter`), ancienne copie de la base de
référence, sauvegarde retrouvée sous une autre lettre, mauvais disque sous la bonne lettre.

Relecture Claude Code de novembre 2026 (sur un clone, sous Windows), corrigée et couverte par les tests
`V*` : `annuler` avec la photothèque débranchée (refus, contenus confiés testés avant l'existence),
`annuler --oui` sur une copie réelle (confirmation toujours tapée), jonctions suivies par la sauvegarde,
délai d'essai reconnu au chemin (base marquée `essai=1`), variables de test lues en production (mode test),
lecture seule perdue sur une purge refusée, `os.replace` dans souvenirs et téléphone, GPS des souvenirs,
noms de fichiers dans `rapport`, verdict du manifeste (la base n'est volontairement pas transférée : le
verdict le dit), connexions SQLite jamais refermées (`socle.connecter` / `@ferme_bases`), et une suite de
tests rendue portable sous Windows (Ctrl+C simulé sans `os.kill`, coupure de purge injectée dans
`supprimer_verrouille`, encodage UTF-8, règles d'exemple au lieu de `regles.toml`). Relecture des
corrections elles-mêmes : disque REvérifié après la confirmation d'`annuler`, marqueur exigé pour une copie
réelle, racine dans une sauvegarde refusée, GPS retiré de TOUT le tirage des souvenirs (copies telles quelles
et vidéos comprises, relues par exiftool), jonctions reconnues à leur étiquette (pas les fichiers WOF ou
OneDrive), `TRIPHOTOS_MODE_TEST` oublié annoncé, placement sans liens durs (FAT sous Linux/macOS).
Première suite lancée sur le PC perso, depuis le disque familial (`G:`) : `plan` plantait (ValueError de
`os.path.relpath`) dès qu'une source était sur un disque débranché, parce que l'outil tourne depuis un autre
lecteur que la racine scannée ; corrigé par `inventaire.rel_racine`. Les tests à lien symbolique passent par une
jonction ou un lien dur (Windows sans « mode développeur » refuse les liens symboliques).
Journal, bilan, exports et reprise de scan (novembre 2026) : relus de façon hostile (tests `test_journal.py`,
famille V) — `--db` mal tapée qui créait un journal et un `.lock` dans un dossier qui n'est pas à l'outil,
Ctrl+C au pire moment qui laissait la sortie de l'écran détournée pour les commandes suivantes de l'assistant,
journal d'une autre commande montré, base d'un autre PC migrée avant d'être refusée, export partiel laissé
sur une coupure, exclusions reconduites en silence (désormais montrées, et abandonnables). Relecture de ces
corrections : le premier scan d'une base NEUVE tournait sans verrou (le verrou est désormais pris dès la
création de la base, `socle.verrou_base_creee`) ; `copies_erreurs` listait des erreurs réglées depuis par une
reprise ; le bilan montrait des exclusions abandonnées. Accepté : sous Linux/macOS seulement, un export placé
par lien dur dont le fichier temporaire ne peut pas être retiré est signalé « impossible » alors qu'il est
complet (aucune perte).
Relecture indépendante de novembre 2026 (autre modèle, 7 constats, aucun scénario de perte) : un lot du
ménage préparé puis un disque source passé sous une autre lettre donnait « introuvable dans l'inventaire »
au lieu de la vraie cause — refus voulu (un lot n'est pas suivi d'une lettre à l'autre), désormais net et
avant la confirmation, avec la bonne raison (`menage._disque_change`, tests R2b/R2c) ; `D:` tapé sans barre
lu comme le dossier courant du lecteur dans plusieurs commandes (`socle.chemin_saisi` partout, test de
garde) ; md5 de l'échantillon refusé en mode FIPS ; variables OneDrive du vrai PC lues pendant les tests.
Non retenu : remapper les tables du ménage à chaque changement de lettre (le refus est plus sûr) ; le lot
qui saute un groupe plus grand que la limite (groupes de 3 au plus, limite d'au moins 50) ; le comptage
`find | wc -l` du téléphone faussé par un retour à la ligne dans un nom (refus sûr) ; les doubles imports.
Relecture de décembre 2026 (deux passes, tests `test_hostile.py` et `test_fable.py`) : `retirer` prenait le seul
exemplaire d'une photo dont la source avait disparu ou était abîmée, puis conseillait de supprimer le dossier
(source relue désormais, et `retirer --verifier`) ; il ignorait `inclure_toujours` ; `annuler` oubliait la source
gardée d'une autre session ; `--remettre` refusé après un changement de lettre ; lien dur entre un dossier gardé et
un dossier exclu jamais copié alors que le contrôle disait COMPLET (table `alias` ; un scan d'une ancienne version
bloque COMPLET jusqu'au rescan) ; purge d'un compagnon sans sa photo ; média du téléphone sans empreinte absent de
tout compte ; copie du téléphone disparue jamais refaite ; registre des contenus confiés disparu lu comme vide
(double `contenus_confies.secours.tsv`, ligne `registre=` du marqueur) ; « Tout est revenu » après `abandonner` ;
`restaurer` qui comparait une taille à elle-même. Dossiers sautés, archives, formats non gérés et cartes SD de
téléphone sont annoncés. Relecture de ces corrections : le contrôle relit
lui-même les liens durs d'un ancien scan (un plan d'avant la mise à jour disait encore COMPLET) ; lien dur dont
l'autre nom a disparu ; `annuler` garde le seul exemplaire (source absente, changée ou débranchée : session encore
active) ; une inscription ne recrée pas un registre disparu. Changement voulu : la purge garde la photo tant que
son fichier de réglages n'est pas dans une sauvegarde prouvée (avant, la photo partait seule). Relecture de `appliquer`,
`sauvegarde copier` et `verifier` : « PROUVÉE » compare maintenant la sauvegarde à la photothèque (INCOMPLÈTE sinon,
« impossible de dire si tout y est » si elle est débranchée ou sans marqueur) ; une ancienne version abîmée reste signalée à chaque
vérification ; un reste abîmé ou disparu, sorti de la photothèque, donne « AVEC RÉSERVE » (jamais
PROUVÉE) ; une copie du dossier de sauvegarde, même au même chemin sur un autre disque, est refusée tant que la vraie
est branchée, et une sauvegarde déplacée perd ses preuves (la base note le numéro
de série du disque et le chemin dessus : eux seuls font foi, jamais la lettre) ; une ligne `en_cours` porte l'empreinte dès que le fichier
est à nous : sans elle, un fichier trouvé à sa place n'est jamais supprimé par `annuler` ; une source en lecture seule est copiée ; `appliquer` refuse de commencer une autre
photothèque quand la vraie est débranchée (`--forcer`).
Constat de fin décembre 2026, après la vraie copie (tests P1 à P7 de `test_partiels.py`) : le scan prenait les copies
inachevées `.part~` de la photothèque pour des photos « déjà en place ». Un original en lecture seule, dont la copie
échouait, devenait alors le doublon de son propre reste et n'était jamais recopié, alors que le contrôle disait
COMPLET. Elles sont ignorées dans une photothèque marquée, et annoncées ; ailleurs, elles restent examinées.

## 7. Limites connues (choix assumés)

- Une carte SD de téléphone est signalée, jamais parcourue ; les archives (.zip…) sont comptées, jamais ouvertes.

- Une base par ordinateur ; une photothèque appartient à la base qui l'a créée (`--reference` pour faire le
  ménage d'un autre PC en s'appuyant dessus, en lecture seule).
- Les téléphones ne sont jamais touchés par l'outil.
- Le relecteur peut contester ces choix, mais un constat doit montrer un scénario concret.
