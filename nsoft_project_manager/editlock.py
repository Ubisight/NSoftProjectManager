from __future__ import annotations

import json
import os
import socket
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .storage import FileLock, now_iso, parse_timestamp


LOCK_FILE_NAME = "edition.lock"
LOCK_MUTEX_NAME = ".nsoft_editlock.lock"
HEARTBEAT_SECONDS = 20
STALE_AFTER_SECONDS = 300
# Un fichier illisible est presque toujours un fichier en cours de livraison par
# Proton Drive : une seule relecture courte suffit a absorber le cas normal.
READ_RETRY_SECONDS = 0.3
# Battement de coeur joue sur le thread Tk : mieux vaut rater un battement que
# figer l'interface pendant le delai d'attente par defaut de FileLock.
HEARTBEAT_LOCK_TIMEOUT_SECONDS = 1.5


@dataclass
class LockState:
    holder_user: str = ""
    holder_host: str = ""
    claim_id: str = ""
    mode: str = ""
    acquired_at: str = ""
    heartbeat: str = ""
    requests: list = field(default_factory=list)
    # Vrai quand edition.lock existe mais n'a pas pu etre lu : l'etat reel est
    # inconnu, on ne doit ni le declarer libre ni le declarer perime.
    is_unknown: bool = False

    @property
    def is_free(self) -> bool:
        if self.is_unknown:
            return False
        return not self.claim_id

    def is_stale(self, now: datetime | None = None) -> bool:
        if self.is_unknown:
            return False
        if self.is_free:
            return False
        reference = parse_timestamp(self.heartbeat) or parse_timestamp(self.acquired_at)
        if reference is None:
            return True
        return ((now or datetime.now()) - reference).total_seconds() > STALE_AFTER_SECONDS

    def holder_label(self) -> str:
        if self.is_free:
            return ""
        if self.holder_host:
            return f"{self.holder_user} ({self.holder_host})"
        return self.holder_user

    def pending_requests(self, user_name: str, host_name: str) -> list[str]:
        labels = []
        for item in self.requests or []:
            requester = (item.get("user") or "").strip()
            requester_host = (item.get("host") or "").strip()
            if requester == user_name and requester_host == host_name:
                continue
            label = f"{requester} ({requester_host})" if requester_host else requester
            if label and label not in labels:
                labels.append(label)
        return labels

    def to_payload(self) -> dict:
        return {
            "holder_user": self.holder_user,
            "holder_host": self.holder_host,
            "claim_id": self.claim_id,
            "mode": self.mode,
            "acquired_at": self.acquired_at,
            "heartbeat": self.heartbeat,
            "requests": list(self.requests or []),
        }

    @classmethod
    def from_payload(cls, payload: dict) -> "LockState":
        requests = payload.get("requests")
        return cls(
            holder_user=str(payload.get("holder_user", "")),
            holder_host=str(payload.get("holder_host", "")),
            claim_id=str(payload.get("claim_id", "")),
            mode=str(payload.get("mode", "")),
            acquired_at=str(payload.get("acquired_at", "")),
            heartbeat=str(payload.get("heartbeat", "")),
            requests=list(requests) if isinstance(requests, list) else [],
        )


class EditLock:
    """Verrou d'edition consultatif partage via un fichier du dossier commun.

    Le dossier partage est synchronise par Proton Drive, qui n'offre aucune
    primitive d'exclusion mutuelle. Ce verrou coordonne l'equipe mais ne garantit
    rien a lui seul : le controle expected_updated_at de CsvRepository sert de
    filet de securite.
    """

    def __init__(self, base_folder: str, user_name: str, host_name: str | None = None):
        self.base_folder = Path(base_folder)
        self.path = self.base_folder / LOCK_FILE_NAME
        self.mutex_path = self.base_folder / LOCK_MUTEX_NAME
        self.user_name = (user_name or "Utilisateur").strip()
        self.host_name = (host_name or socket.gethostname() or "").strip()
        self.claim_id = ""
        self.mode = ""

    def read_state(self) -> LockState:
        """Lit edition.lock. Un echec de lecture n'est jamais interprete comme libre.

        Un fichier absent signifie reellement "personne ne detient la main". Un
        fichier present mais illisible (JSON tronque par une synchronisation en
        cours, dossier partage injoignable) rend un etat `is_unknown` : ni libre,
        ni perime, pour que les appelants refusent d'agir au lieu de voler le
        verrou d'un collegue.
        """
        for attempt in range(2):
            if attempt:
                time.sleep(READ_RETRY_SECONDS)
            try:
                raw = self.path.read_text(encoding="utf-8")
            except FileNotFoundError:
                return LockState()
            except (OSError, UnicodeDecodeError):
                continue
            try:
                payload = json.loads(raw)
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
            if not isinstance(payload, dict):
                continue
            return LockState.from_payload(payload)
        return LockState(is_unknown=True)

    def holds_lock(self) -> bool:
        if not self.claim_id:
            return False
        return self.read_state().claim_id == self.claim_id

    def acquire(self, mode: str = "auto", force: bool = False) -> bool:
        with FileLock(self.mutex_path):
            state = self.read_state()
            if state.is_unknown:
                # Prendre la main sur un etat qu'on ne sait pas lire, meme en
                # force, c'est exactement l'ecrasement qu'on veut eviter.
                return False
            same_holder = bool(self.claim_id) and state.claim_id == self.claim_id
            if not state.is_free and not same_holder and not force:
                # Une reprise sur verrou perime reste une reprise : elle doit etre
                # demandee explicitement par l'appelant, qui porte la confirmation.
                return False
            claim_id = uuid.uuid4().hex
            timestamp = now_iso()
            if same_holder:
                # Meme session en cours : on rafraichit sans perdre les demandes
                # deposees entre-temps par un autre poste.
                acquired_at = state.acquired_at or timestamp
                requests = list(state.requests or [])
            else:
                # Nouvelle prise (verrou libre, perime, ou forcee) : etat propre.
                acquired_at = timestamp
                requests = []
            self._write(
                LockState(
                    holder_user=self.user_name,
                    holder_host=self.host_name,
                    claim_id=claim_id,
                    mode=mode,
                    acquired_at=acquired_at,
                    heartbeat=timestamp,
                    requests=requests,
                )
            )
            self.claim_id = claim_id
            self.mode = mode
            return True

    def release(self) -> None:
        if not self.claim_id:
            return
        with FileLock(self.mutex_path):
            state = self.read_state()
            if state.claim_id == self.claim_id:
                self._write(LockState())
        self.claim_id = ""
        self.mode = ""

    def beat(self, timeout_seconds: float | None = None) -> LockState:
        options = {} if timeout_seconds is None else {"timeout_seconds": timeout_seconds}
        with FileLock(self.mutex_path, **options):
            state = self.read_state()
            if state.is_unknown or state.claim_id != self.claim_id:
                return state
            state.heartbeat = now_iso()
            self._write(state)
            return state

    def request(self) -> None:
        with FileLock(self.mutex_path):
            state = self.read_state()
            if state.is_free or state.is_unknown:
                # Ecrire une demande par-dessus un etat illisible reviendrait a
                # remplacer le verrou du detenteur par un fichier vide.
                return
            for item in state.requests:
                if item.get("user") == self.user_name and item.get("host") == self.host_name:
                    return
            state.requests.append(
                {"user": self.user_name, "host": self.host_name, "at": now_iso()}
            )
            self._write(state)

    def _write(self, state: LockState) -> None:
        self.base_folder.mkdir(parents=True, exist_ok=True)
        handle, temp_name = tempfile.mkstemp(
            prefix="edition_", suffix=".tmp", dir=str(self.base_folder)
        )
        os.close(handle)
        temp_path = Path(temp_name)
        try:
            temp_path.write_text(
                json.dumps(state.to_payload(), indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            os.replace(temp_path, self.path)
        finally:
            if temp_path.exists():
                temp_path.unlink(missing_ok=True)
