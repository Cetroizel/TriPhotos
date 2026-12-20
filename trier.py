#!/usr/bin/env python3
"""TriPhotos — point d'entrée unique.

Sans argument : assistant pas à pas (menu qui propose l'étape suivante). Avec une commande :

  Inventaire (lecture seule)
    python trier.py scan  <dossier ou disque> [...]     inventorie des dossiers du PC / disques
    python trier.py rapport                             synthèse chiffrée de la base
    python trier.py deplacer --ancien X --nouveau Y     après avoir déplacé un dossier déjà scanné
  Téléphone Android (ADB)
    python trier.py telephone scan | bilan | copier | verifier
  Classement
    python trier.py plan                                calcule le plan (rien n'est copié)
    python trier.py appliquer [--echantillon N --racine <dossier d'essai>]
    python trier.py annuler --session N | --toutes
    python trier.py retirer --source <dossier> [--appliquer]   copies venues d'un dossier exclu après coup :
                                                        mises à l'écart (réversible : --remettre <dossier>)
    python trier.py controle [--complet]                contrôle final : tout est dans la photothèque, intact
  Outils
    python trier.py installer                           installe exiftool, adb, Pillow s'ils manquent
  Sauvegarde (2e copie, sur un AUTRE disque)
    python trier.py sauvegarde <dossier>                copie ce qui manque ; n'efface ni n'écrase jamais rien
    python trier.py sauvegarde --verifier <dossier>     relit tout (après redémarrage ou débranchement du disque)
  Ménage (réversible ; après contrôle complet et sauvegarde prouvée)
    python trier.py menage preparer --source <dossier>  ce qui peut être mis à l'écart (rien ne bouge)
    python trier.py menage ecarter --lot N | remettre --lot N | etat
  Transfert vers un autre ordinateur
    python trier.py manifeste creer | verifier          empreintes avant / vérification après la copie
  Disques
    python trier.py disques                             lettres, numéros de série, disques connus de la base
  Comprendre ce qui se passe (lecture seule)
    python trier.py bilan [--exemples N]                état de la base, disque par disque, en nombres
    python trier.py exporter <liste>                    liste détaillée en CSV pour Excel (erreurs, a_verifier…)
    (chaque commande écrit aussi son journal : travail\\journaux\\)
  Souvenirs
    python trier.py souvenirs --phototheque <dossier> --sortie <dossier> --budget 3

Aide d'une commande : python trier.py <commande> -h
Par défaut : base dans travail\\inventaire.db, règles dans regles.toml (à côté de ce fichier).
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

if sys.version_info < (3, 11):
    sys.exit(f"Python 3.11 ou plus récent est nécessaire (installé : {sys.version.split()[0]}). "
             "https://www.python.org/downloads/")

GROUPES = {
    "scan": "inventaire", "rapport": "inventaire", "deplacer": "inventaire", "rattacher": "inventaire",
    "plan": "classer", "appliquer": "classer", "annuler": "classer", "retirer": "classer",
    "telephone": "telephone", "souvenirs": "souvenirs", "disques": "volumes",
    "controle": "controle",
    "installer": "outils",
    "manifeste": "manifeste",
    "sauvegarde": "sauvegarde",
    "menage": "menage",
    "bilan": "bilan", "exporter": "exports",
}


def main(argv):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")      # console Windows
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")      # messages d'arrêt (sys.exit) compris
    if argv and argv[0] in ("-h", "--help", "aide"):
        print(__doc__)
        return
    if not argv or argv[0] == "assistant":
        from tri_photos import assistant
        return assistant.main(argv[1:])
    cmd = argv[0]
    if cmd not in GROUPES:
        sys.exit(f"Commande inconnue : {cmd}\nCommandes : {', '.join(GROUPES)}   (aide : python trier.py -h)")
    import importlib
    mod = importlib.import_module(f"tri_photos.{GROUPES[cmd]}")
    # inventaire et classer ont des sous-commandes (scan, plan…) ; telephone et souvenirs reçoivent la suite
    try:
        mod.main(argv if GROUPES[cmd] in ("inventaire", "classer") else argv[1:])
    except KeyboardInterrupt:
        sys.exit("\nInterrompu (Ctrl+C) : relance la même commande, elle reprend où elle en était.")
    except Exception as e:                    # noqa: BLE001 — jamais de trace à l'écran (elle contient des chemins)
        from tri_photos import journal
        p = journal.dernier()
        sys.exit(f"Erreur inattendue : {journal.expliquer(e)}."
                 + (f"\nDétail (trace complète) dans le journal : {p}" if p else ""))


if __name__ == "__main__":
    main(sys.argv[1:])
