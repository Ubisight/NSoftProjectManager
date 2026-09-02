from __future__ import annotations

from .freshness import FreshnessState, evaluate_freshness
from .protonlock import ProtonLockManager, Stamp, WriteTicket
from .storage import CsvRepository


class WriteGuard:
    """Ordonne la publication distante et l'ecriture locale.

    L'ordre est impose : le jalon de la generation suivante est publie AVANT
    que le moindre octet ne soit ecrit localement.

    Publier apres l'ecriture laisserait une fenetre de panne ou une ecriture
    terminee n'est jamais annoncee, et les autres postes se croiraient a jour :
    c'est exactement le defaut d'origine. Publier avant echoue dans l'autre
    sens, en lecture seule pour tous, ce qui est sur et recuperable.
    """

    def __init__(self, repository: CsvRepository, lock_manager: ProtonLockManager):
        self.repository = repository
        self.lock_manager = lock_manager
        self.last_stamp: Stamp | None = None

    def check_freshness(self) -> FreshnessState:
        self.last_stamp = self.lock_manager.read_stamp()
        return evaluate_freshness(self.repository, self.last_stamp)

    def begin_write(self) -> WriteTicket | None:
        """Annonce la generation suivante. None signifie : ne pas ecrire."""
        previous = self.lock_manager.read_stamp()
        self.last_stamp = previous
        return self.lock_manager.publish_generation(previous)

    def complete_write(self, ticket: WriteTicket) -> None:
        """Inscrit generation et empreintes une fois les CSV ecrits."""
        self.repository.stamp_write(ticket.write_id, ticket.generation)
        self.lock_manager.trash_stamp(self.last_stamp)
        self.last_stamp = None
