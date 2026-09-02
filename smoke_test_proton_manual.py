"""Test de concurrence a deux comptes Proton. Manuel.

Lancer simultanement sur les deux postes collaborants:

    python smoke_test_proton_manual.py <chemin-cli> <dossier-verrous-distant>

Exemple:

    python smoke_test_proton_manual.py "C:/.../proton-drive.exe" "/my-files/Projets/.nsoft-locks"

Exactement une instance doit afficher ACQUIS, l'autre ALREADY_LOCKED.

Ce test ne peut pas etre automatise: la garantie repose specifiquement sur le
comportement serveur de collision de noms de Proton, pas sur la synchronisation
du dossier Windows. C'est le seul endroit ou elle est reellement verifiee.
"""

from __future__ import annotations

import sys
import time

from nsoft_project_manager.protoncli import ProtonCli
from nsoft_project_manager.protonlock import LockResult, ProtonLockManager


HOLD_SECONDS = 20


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2

    cli = ProtonCli(sys.argv[1])
    manager = ProtonLockManager(cli, sys.argv[2])

    print("1. Preflight (executable, session Proton, chemin distant)...")
    preflight = manager.preflight()
    if not preflight.may_write:
        print(f"   ECHEC: {preflight.result.value} {preflight.message}")
        print("   Lancez 'proton-drive auth login' si la session a expire.")
        return 1
    print("   OK")

    print("2. Jalon de generation courant...")
    stamp = manager.read_stamp()
    print(f"   {stamp.folder_name if stamp else 'aucun (dossier neuf)'}")

    print("3. Prise du verrou...")
    outcome = manager.acquire()
    print(f"   Resultat: {outcome.result.value}")

    if outcome.result is LockResult.ALREADY_LOCKED:
        holder = outcome.holder.label() if outcome.holder else "inconnu"
        print(f"   Detenu par: {holder}")
        print()
        print("   ATTENDU si l'autre poste a gagne la course.")
        print("   Verifiez que l'adresse ci-dessus est bien celle de l'autre")
        print("   compte: c'est le point 6 du test exige par la conception.")
        print(f"   Attendez sa liberation, puis relancez pour verifier la reprise.")
        return 0

    if outcome.result is not LockResult.ACQUIRED:
        print(f"   ECHEC inattendu: {outcome.message}")
        return 1

    print()
    print("   ACQUIS. L'autre poste doit afficher ALREADY_LOCKED.")
    print(f"   Liberation dans {HOLD_SECONDS} secondes...")
    try:
        time.sleep(HOLD_SECONDS)
    finally:
        released = manager.release()
        print(f"4. Libere: {released}")
    print("   L'autre poste doit maintenant pouvoir prendre le verrou.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
