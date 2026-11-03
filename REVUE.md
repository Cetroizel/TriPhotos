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
8. **Confidentialité** : aucun nom de photo à l'écran sans `--exemples` (y compris dans les erreurs).
9. **Le disque est identifié avant chaque geste** (numéro de série à la lettre attendue) ; sinon « en attente ».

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
  `TRIPHOTOS_MACHINE_ID` (identité du PC). Elles ne servent qu'aux tests.
- `tests\test_telephone.py` simule un téléphone et ne tourne que sous Linux/macOS.
- Les familles de tests : N (nominal), A (alternatif), E (erreur), R/X/L (constats des relectures
  hostiles précédentes, gardés comme tests de non-régression).

## 5. Essai réel sous Windows (sur des copies)

`essai_reel\` : `essai_1.ps1 [-Disque E] [-Photos <dossier>]` (échantillon copié depuis `copies_telephones`
ou `-Photos`, scan, plan, photothèque d'essai, contrôle, sauvegarde sur le disque externe), **redémarrage**, `essai_2.ps1` (preuve, écarter, remettre, comparaison des
empreintes), `essai_3.ps1` (écarter puis **supprimer** les copies ; délai ramené à 0 pour la base d'essai
seulement), `essai_nettoyer.ps1`. Les trois essais ont réussi le 3 novembre 2026 sur un PC Windows 11
(C: + disque USB), avant que les scripts ne prennent l'option `-Disque` : à refaire avec la version actuelle.

## 6. Déjà vu par les relectures précédentes (ne pas s'y arrêter, sauf régression)

Chaque phase a eu au moins deux relectures hostiles ; les constats sont corrigés et couverts par des tests :
fausses preuves de sauvegarde (fichier disparu ou illisible qui gardait sa preuve, coupure brutale, horloge
au lieu du compteur de démarrages, démarrage rapide), compagnons partagés et Live Photos coupées en deux,
lettre changée entre écarter et remettre, copie de la photothèque qui était un **lien** vers la quarantaine,
fichier modifié entre relecture et suppression, `index.csv` forgé (`adopter`), ancienne copie de la base de
référence, sauvegarde retrouvée sous une autre lettre, mauvais disque sous la bonne lettre.

## 7. Limites connues (choix assumés)

- Une base par ordinateur ; une photothèque appartient à la base qui l'a créée (`--reference` pour faire le
  ménage d'un autre PC en s'appuyant dessus, en lecture seule).
- Les téléphones ne sont jamais touchés par l'outil.
- Le relecteur peut contester ces choix, mais un constat doit montrer un scénario concret.
