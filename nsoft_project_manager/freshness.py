from __future__ import annotations

from enum import Enum

from .protonlock import Stamp
from .storage import CsvRepository, MetaUnavailableError


FRESHNESS_TIMEOUT_SECONDS = 120.0
FRESHNESS_POLL_SECONDS = 2.0


class FreshnessState(Enum):
    FRESH = "FRESH"
    # La copie locale est en retard : attendre la synchronisation Proton.
    STALE = "STALE"
    # Etat incoherent : ne jamais ecrire, ne jamais attendre indefiniment.
    UNKNOWN = "UNKNOWN"


def evaluate_freshness(
    repository: CsvRepository, remote_stamp: Stamp | None
) -> FreshnessState:
    """Determine si la copie locale peut servir de base a une ecriture.

    Le jalon distant fait autorite ; les empreintes prouvent que les CSV
    correspondants sont reellement arrives. Les deux sont necessaires : le
    jalon seul ne dit rien de ce qui a effectivement ete livre sur ce poste.
    """
    try:
        local_generation, local_write_id = repository.local_generation()
    except MetaUnavailableError:
        # meta.json present mais illisible : le prendre pour une installation
        # neuve autoriserait une ecriture sur un etat inconnu.
        return FreshnessState.UNKNOWN

    if remote_stamp is None:
        # Aucun jalon distant : dossier partage jamais ecrit par une version a
        # jour. Si ce poste en a deja publie un, le serveur devrait le montrer.
        return FreshnessState.FRESH if local_generation == 0 else FreshnessState.UNKNOWN

    if local_generation > remote_stamp.counter:
        # Local en avance sur le serveur : incoherent. Refuser plutot que
        # d'ecraser un etat qu'on ne sait pas expliquer.
        return FreshnessState.UNKNOWN

    if local_generation < remote_stamp.counter:
        return FreshnessState.STALE

    if local_write_id != remote_stamp.write_id:
        # Meme compteur, ecriture differente : deux postes ont publie la meme
        # generation. Ne pas ecrire.
        return FreshnessState.UNKNOWN

    return FreshnessState.FRESH if repository.hashes_match() else FreshnessState.STALE
