from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import Enum

from .protoncli import CliOutcome, ProtonCli, node_author, node_name


LOCK_DIR_NAME = ".nsoft-locks"
MUTEX_NAME = "edition"
STAMP_PREFIX = "stamp-"
COUNTER_WIDTH = 6


class LockResult(Enum):
    ACQUIRED = "ACQUIRED"
    ALREADY_LOCKED = "ALREADY_LOCKED"
    NETWORK_ERROR = "NETWORK_ERROR"
    CLI_UNAVAILABLE = "CLI_UNAVAILABLE"
    OTHER_ERROR = "OTHER_ERROR"


@dataclass
class LockHolder:
    email: str = ""
    since: str = ""

    def label(self) -> str:
        if self.email and self.since:
            return f"{self.email}, depuis {self.since}"
        return self.email or self.since


@dataclass
class AcquireOutcome:
    result: LockResult
    holder: LockHolder | None = None
    message: str = ""

    @property
    def may_write(self) -> bool:
        return self.result is LockResult.ACQUIRED


@dataclass(frozen=True)
class Stamp:
    counter: int
    write_id: str
    folder_name: str


@dataclass(frozen=True)
class WriteTicket:
    generation: int
    write_id: str


def parse_stamp(name: str) -> Stamp | None:
    """stamp-<compteur>-<write_id>. Rend None pour tout autre nom."""
    if not name.startswith(STAMP_PREFIX):
        return None
    remainder = name[len(STAMP_PREFIX):]
    counter_text, separator, write_id = remainder.partition("-")
    if not separator or not write_id or not counter_text.isdigit():
        return None
    return Stamp(int(counter_text), write_id, name)


class ProtonLockManager:
    """Mutex distant et compteur de generation, adosses au CLI Proton.

    La creation d'un dossier distant est la seule operation atomique
    disponible : elle echoue si le nom existe deja. C'est la porte du verrou.
    Aucune decision ne repose sur le texte d'erreur du CLI, qui n'est ni
    structure ni stable ; la cause d'un echec est determinee par une lecture
    de suivi, apres coup, uniquement pour le message affiche.
    """

    def __init__(self, cli: ProtonCli, remote_lock_dir: str):
        self.cli = cli
        self.remote_lock_dir = remote_lock_dir.rstrip("/")
        self.holds_lock = False

    @property
    def mutex_path(self) -> str:
        return f"{self.remote_lock_dir}/{MUTEX_NAME}"

    def acquire(self) -> AcquireOutcome:
        outcome = self._attempt_acquire()
        if outcome.result is LockResult.OTHER_ERROR:
            # Un echec sans verrou present est probablement transitoire.
            outcome = self._attempt_acquire()
        return outcome

    def _attempt_acquire(self) -> AcquireOutcome:
        created = self.cli.create_folder(self.remote_lock_dir, MUTEX_NAME)
        if created.ok:
            self.holds_lock = True
            return AcquireOutcome(LockResult.ACQUIRED)
        if created.outcome is CliOutcome.UNAVAILABLE:
            return AcquireOutcome(
                LockResult.CLI_UNAVAILABLE,
                message="Le programme Proton Drive est introuvable ou ne repond pas.",
            )
        # La creation a echoue. On ne lit pas le message : on regarde l'etat.
        listed = self.cli.list_nodes(self.remote_lock_dir)
        if listed.outcome is CliOutcome.UNAVAILABLE:
            return AcquireOutcome(
                LockResult.CLI_UNAVAILABLE,
                message="Le programme Proton Drive ne repond pas.",
            )
        if not listed.ok:
            return AcquireOutcome(
                LockResult.NETWORK_ERROR,
                message="Proton Drive est injoignable ou la session a expire.",
            )
        holder = self._find_holder(listed.nodes())
        if holder is not None:
            return AcquireOutcome(LockResult.ALREADY_LOCKED, holder=holder)
        return AcquireOutcome(
            LockResult.OTHER_ERROR,
            message="La prise du verrou a echoue pour une raison inconnue.",
        )

    def _find_holder(self, nodes: list[dict]) -> LockHolder | None:
        for node in nodes:
            if node_name(node) != MUTEX_NAME:
                continue
            return LockHolder(
                email=node_author(node),
                since=str(node.get("creationTime") or ""),
            )
        return None

    def release(self) -> bool:
        result = self.cli.trash(self.mutex_path)
        if result.ok:
            self.holds_lock = False
        return result.ok

    def force_release(self) -> bool:
        """Retire le verrou d'un autre poste. Reserve a une action explicite."""
        return self.cli.trash(self.mutex_path).ok

    def preflight(self) -> AcquireOutcome:
        """Valide en un seul appel l'executable, la session et le chemin distant.

        Le CLI n'offre pas de commande auth status : lister le dossier de
        verrous est le controle le plus economique qui couvre les trois.
        """
        listed = self.cli.list_nodes(self.remote_lock_dir)
        if listed.outcome is CliOutcome.UNAVAILABLE:
            return AcquireOutcome(
                LockResult.CLI_UNAVAILABLE,
                message="Le programme Proton Drive est introuvable ou ne repond pas.",
            )
        if not listed.ok:
            return AcquireOutcome(
                LockResult.NETWORK_ERROR,
                message="Proton Drive est injoignable, la session a expire, "
                "ou le dossier de verrous est mal configure.",
            )
        return AcquireOutcome(LockResult.ACQUIRED)

    def read_stamp(self) -> Stamp | None:
        """Jalon de generation faisant autorite : le compteur le plus eleve."""
        listed = self.cli.list_nodes(self.remote_lock_dir)
        if not listed.ok:
            return None
        best: Stamp | None = None
        for node in listed.nodes():
            stamp = parse_stamp(node_name(node))
            if stamp is None:
                continue
            if best is None or stamp.counter > best.counter:
                best = stamp
        return best

    def publish_generation(self, previous: Stamp | None) -> WriteTicket | None:
        """Annonce la generation suivante AVANT toute ecriture locale.

        Publier apres l'ecriture laisserait une fenetre de panne ou une
        ecriture terminee n'est jamais annoncee, et les autres postes se
        croiraient a jour : c'est exactement le defaut d'origine. Publier
        avant echoue dans l'autre sens, en lecture seule pour tous, ce qui
        est sur et recuperable.
        """
        generation = 1 if previous is None else previous.counter + 1
        write_id = uuid.uuid4().hex[:12]
        name = f"{STAMP_PREFIX}{generation:0{COUNTER_WIDTH}d}-{write_id}"
        if not self.cli.create_folder(self.remote_lock_dir, name).ok:
            return None
        return WriteTicket(generation, write_id)

    def trash_stamp(self, stamp: Stamp | None) -> None:
        """Menage au mieux. Un jalon ancien qui subsiste est sans consequence :
        la lecture retient de toute facon le compteur le plus eleve."""
        if stamp is None:
            return
        self.cli.trash(f"{self.remote_lock_dir}/{stamp.folder_name}")
