"""Rend le paquet tri_photos importable depuis tests\\ (python -m pytest -q tests)."""
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TRIER = os.path.join(BASE, "trier.py")
if BASE not in sys.path:
    sys.path.insert(0, BASE)

# Les simulations de matériel (TRIPHOTOS_VOLUMES, _DISQUES, _BOOT, _MACHINE_ID) ne sont lues qu'en mode test.
os.environ["TRIPHOTOS_MODE_TEST"] = "1"
