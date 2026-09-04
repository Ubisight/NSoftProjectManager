# Verrou distant Proton CLI et controle de fraicheur - Plan d'implementation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Empecher deux postes d'ecrire simultanement les CSV du dossier Proton partage, et empecher tout poste d'ecrire a partir d'une copie locale en retard, en utilisant le CLI officiel `proton-drive` comme backend de verrou distant et de compteur de generation.

**Architecture:** Le CLI est livre a cote de l'application. `protoncli.py` encapsule les appels `subprocess` avec un lanceur injectable. `protonlock.py` en tire un mutex distant (creation atomique d'un dossier) et un jalon de generation cote serveur. `storage.py` inscrit dans `meta.json` un `write_id` et un `sha256` par CSV, ce qui permet de prouver qu'une copie locale est complete et a jour avant d'autoriser une ecriture. `app.py` fait tout cela sur un thread de travail et degrade en lecture seule des que le verrou distant est indisponible.

**Tech Stack:** Python 3.11+, `tkinter` / `ttk`, `subprocess`, `hashlib`, `json`, `msvcrt` (Windows), CLI externe `proton-drive.exe`. Aucune dependance Python nouvelle.

**Spec:** `docs/superpowers/specs/2026-09-02-verrou-proton-cli-design.md`

## Global Constraints

- Windows uniquement : `msvcrt` est deja une dependance dure de `storage.py`.
- Aucune dependance Python externe nouvelle. Bibliotheque standard seulement.
- Tout le texte affiche a l'utilisateur est en francais **sans accents**, comme le reste du code (`Termine`, `Echeance`, `Verrou d'edition`).
- Les dates sont saisies et affichees en `JJ/MM/YYYY`, stockees en `YYYY-MM-DD`.
- Les horodatages utilisent `now_iso()`, format `YYYY-MM-DD HH:MM:SS`.
- Les tests sont des fonctions a assertions listees dans `run()`, lancees par `python smoke_test_core.py`. Pas de `pytest` dans ce projet.
- **Aucun appel CLI ne doit passer par un shell.** Toujours `subprocess.run` avec une liste d'arguments et `shell=False`. `Git Bash` reecrit sinon `/my-files` en `C:/Program Files/Git/my-files`.
- **Aucun texte d'erreur du CLI ne doit etre analyse.** Le code de sortie vaut `1` pour toutes les erreurs et `--json` ne couvre que le chemin de succes. La classification passe par une lecture de suivi.
- Delai d'attente de fraicheur : `120` secondes, re-verification toutes les `2` secondes.
- Nom du dossier distant de verrous : `.nsoft-locks`. Nom du mutex : `edition`.
- Chaque tache se termine par un commit.

---

### Task 1: Encapsulation du CLI Proton

**Files:**
- Create: `nsoft_project_manager/protoncli.py`
- Modify: `smoke_test_core.py`

**Interfaces:**
- Consumes: rien.
- Produces:
  - `class CliOutcome(Enum)` avec `OK`, `FAILED`, `UNAVAILABLE`
  - `@dataclass CliResult` : `outcome: CliOutcome`, `stdout: str`, `stderr: str`, `exit_code: int | None`, propriete `ok: bool`, methode `nodes() -> list[dict]`
  - `node_name(node: dict) -> str`
  - `node_author(node: dict) -> str` (adresse du compte auteur du nom, chaine vide si indisponible)
  - `locate_cli(explicit_path: str = "") -> Path | None`
  - `class ProtonCli` : `__init__(self, exe_path, runner=None, timeout_seconds=30.0)`, `run(*args, timeout_seconds=None) -> CliResult`, `list_nodes(remote_path) -> CliResult`, `create_folder(parent_path, name) -> CliResult`, `trash(remote_path) -> CliResult`, `login() -> CliResult`
  - Le lanceur injectable a la signature `runner(args: list[str], timeout_seconds: float) -> tuple[int, str, str]` rendant `(exit_code, stdout, stderr)`.

- [ ] **Step 1: Write the failing test**

Ajouter a `smoke_test_core.py` :

```python
from nsoft_project_manager.protoncli import (
    CliOutcome,
    ProtonCli,
    node_name,
)


def _fake_runner(responses: list[tuple[int, str, str]]):
    """Lanceur injectable : rend les reponses dans l'ordre, et note les appels."""
    calls: list[list[str]] = []

    def runner(args: list[str], timeout_seconds: float) -> tuple[int, str, str]:
        calls.append(list(args))
        if not responses:
            raise AssertionError("appel CLI inattendu")
        return responses.pop(0)

    runner.calls = calls  # type: ignore[attr-defined]
    return runner


def test_cli_success_parses_nodes() -> None:
    payload = '[{"name":{"ok":true,"value":"edition"},"type":"folder",'
    payload += '"nameAuthor":{"ok":true,"value":"a@b.c"},'
    payload += '"creationTime":"2026-09-02T15:59:04.000Z"}]'
    runner = _fake_runner([(0, payload, "")])
    cli = ProtonCli("proton-drive.exe", runner=runner)
    result = cli.list_nodes("/my-files/.nsoft-locks")
    assert result.outcome is CliOutcome.OK
    assert result.ok is True
    nodes = result.nodes()
    assert len(nodes) == 1
    assert node_name(nodes[0]) == "edition"
    # Les arguments partent en liste, jamais via un shell, et --json est ajoute.
    assert runner.calls[0][1:] == [
        "filesystem",
        "list",
        "/my-files/.nsoft-locks",
        "--json",
    ]


def test_cli_failure_is_not_parsed_as_text() -> None:
    runner = _fake_runner([(1, "", "A file or folder with that name already exists")])
    cli = ProtonCli("proton-drive.exe", runner=runner)
    result = cli.create_folder("/my-files/.nsoft-locks", "edition")
    assert result.outcome is CliOutcome.FAILED
    assert result.ok is False
    assert result.exit_code == 1
    # Le texte est conserve pour le journal, mais aucune decision ne s'y appuie.
    assert result.nodes() == []


def test_cli_unavailable_when_runner_raises() -> None:
    def runner(args: list[str], timeout_seconds: float):
        raise OSError("introuvable")

    cli = ProtonCli("proton-drive.exe", runner=runner)
    result = cli.list_nodes("/my-files")
    assert result.outcome is CliOutcome.UNAVAILABLE
    assert result.ok is False


def test_cli_empty_listing_is_ok() -> None:
    runner = _fake_runner([(0, "", "")])
    cli = ProtonCli("proton-drive.exe", runner=runner)
    result = cli.list_nodes("/my-files/.nsoft-locks")
    assert result.ok is True
    assert result.nodes() == []
```

Enregistrer les quatre tests dans `run()`.

- [ ] **Step 2: Run test to verify it fails**

Run: `python smoke_test_core.py`
Expected: FAIL avec `ModuleNotFoundError: No module named 'nsoft_project_manager.protoncli'`

- [ ] **Step 3: Write minimal implementation**

Creer `nsoft_project_manager/protoncli.py` :

```python
from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


CLI_FILE_NAME = "proton-drive.exe"
DEFAULT_TIMEOUT_SECONDS = 30.0
# auth login ouvre le navigateur et attend l'utilisateur : le delai court ne
# convient pas.
LOGIN_TIMEOUT_SECONDS = 300.0


class CliOutcome(Enum):
    OK = "OK"
    # Le CLI a bien tourne mais a rendu un code non nul. Le code vaut 1 pour
    # toutes les erreurs et le texte n'est pas exploitable : l'appelant doit
    # classifier par une lecture de suivi, jamais en lisant stderr.
    FAILED = "FAILED"
    # Executable introuvable, delai depasse, processus impossible a lancer.
    UNAVAILABLE = "UNAVAILABLE"


@dataclass
class CliResult:
    outcome: CliOutcome
    stdout: str = ""
    stderr: str = ""
    exit_code: int | None = None

    @property
    def ok(self) -> bool:
        return self.outcome is CliOutcome.OK

    def nodes(self) -> list[dict]:
        """Rend le tableau de noeuds de --json. Vide si absent ou illisible."""
        if not self.ok:
            return []
        raw = (self.stdout or "").strip()
        if not raw:
            return []
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError:
            return []
        if isinstance(payload, dict):
            return [payload]
        if not isinstance(payload, list):
            return []
        return [item for item in payload if isinstance(item, dict)]


def node_name(node: dict) -> str:
    """Extrait le nom d'un noeud. Le CLI enveloppe les champs chiffrables dans
    {"ok": true, "value": ...} : un nom non dechiffrable rend une chaine vide."""
    raw = node.get("name")
    if isinstance(raw, dict):
        if not raw.get("ok"):
            return ""
        return str(raw.get("value") or "")
    return str(raw or "")


def node_author(node: dict) -> str:
    raw = node.get("nameAuthor")
    if isinstance(raw, dict) and raw.get("ok"):
        return str(raw.get("value") or "")
    return ""


def locate_cli(explicit_path: str = "") -> Path | None:
    """Cherche proton-drive.exe : chemin configure, puis a cote de
    l'executable livre, puis a cote des sources, puis dans le PATH."""
    candidates: list[Path] = []
    if explicit_path:
        candidates.append(Path(explicit_path))
    # Build --onedir : le CLI est livre a cote de NSoftProjectManager.exe.
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).parent / CLI_FILE_NAME)
    here = Path(__file__).resolve().parent
    candidates.append(here.parent / "dist" / CLI_FILE_NAME)
    candidates.append(here.parent / CLI_FILE_NAME)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    from shutil import which

    found = which("proton-drive")
    return Path(found) if found else None


def _default_runner(args: list[str], timeout_seconds: float) -> tuple[int, str, str]:
    # shell=False et une liste d'arguments : indispensable, sinon un shell de
    # type MSYS reecrit /my-files en chemin Windows.
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    completed = subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_seconds,
        shell=False,
        creationflags=creationflags,
    )
    return completed.returncode, completed.stdout or "", completed.stderr or ""


class ProtonCli:
    def __init__(self, exe_path, runner=None, timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS):
        self.exe_path = str(exe_path)
        self.runner = runner or _default_runner
        self.timeout_seconds = timeout_seconds

    def run(self, *args: str, timeout_seconds: float | None = None) -> CliResult:
        command = [self.exe_path, *args]
        delay = self.timeout_seconds if timeout_seconds is None else timeout_seconds
        try:
            exit_code, stdout, stderr = self.runner(command, delay)
        except subprocess.TimeoutExpired:
            return CliResult(CliOutcome.UNAVAILABLE, stderr="Delai depasse")
        except (OSError, ValueError) as error:
            return CliResult(CliOutcome.UNAVAILABLE, stderr=str(error))
        outcome = CliOutcome.OK if exit_code == 0 else CliOutcome.FAILED
        return CliResult(outcome, stdout=stdout, stderr=stderr, exit_code=exit_code)

    def list_nodes(self, remote_path: str) -> CliResult:
        return self.run("filesystem", "list", remote_path, "--json")

    def create_folder(self, parent_path: str, name: str) -> CliResult:
        return self.run("filesystem", "create-folder", parent_path, name)

    def trash(self, remote_path: str) -> CliResult:
        return self.run("filesystem", "trash", remote_path)

    def login(self) -> CliResult:
        return self.run("auth", "login", timeout_seconds=LOGIN_TIMEOUT_SECONDS)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python smoke_test_core.py`
Expected: `Core smoke test: OK`

- [ ] **Step 5: Commit**

```bash
git add nsoft_project_manager/protoncli.py smoke_test_core.py
git commit -m "Encapsuler le CLI Proton derriere un lanceur injectable"
```

---

### Task 2: Mutex distant et jalon de generation

**Files:**
- Create: `nsoft_project_manager/protonlock.py`
- Modify: `smoke_test_core.py`

**Interfaces:**
- Consumes: `ProtonCli`, `CliResult`, `CliOutcome`, `node_name`, `node_author` de la tache 1.
- Produces:
  - `class LockResult(Enum)` : `ACQUIRED`, `ALREADY_LOCKED`, `NETWORK_ERROR`, `CLI_UNAVAILABLE`, `OTHER_ERROR`
  - `@dataclass LockHolder` : `email: str`, `since: str`
  - `@dataclass AcquireOutcome` : `result: LockResult`, `holder: LockHolder | None`, `message: str`, propriete `may_write: bool`
  - `@dataclass Stamp` : `counter: int`, `write_id: str`, `folder_name: str`
  - `@dataclass WriteTicket` : `generation: int`, `write_id: str`
  - `class ProtonLockManager` : `__init__(self, cli, remote_lock_dir)`, `acquire() -> AcquireOutcome`, `release() -> bool`, `force_release() -> bool`, `read_stamp() -> Stamp | None`, `publish_generation(previous: Stamp | None) -> WriteTicket | None`, `trash_stamp(stamp) -> None`, `preflight() -> AcquireOutcome`
  - `parse_stamp(name: str) -> Stamp | None`
  - Constantes `MUTEX_NAME = "edition"`, `STAMP_PREFIX = "stamp-"`, `LOCK_DIR_NAME = ".nsoft-locks"`

- [ ] **Step 1: Write the failing test**

Ajouter a `smoke_test_core.py` :

```python
from nsoft_project_manager.protonlock import (
    LockResult,
    ProtonLockManager,
    Stamp,
    parse_stamp,
)

LOCK_DIR = "/my-files/Projets/.nsoft-locks"


def _lock_manager(responses):
    runner = _fake_runner(responses)
    cli = ProtonCli("proton-drive.exe", runner=runner)
    manager = ProtonLockManager(cli, LOCK_DIR)
    return manager, runner


def test_acquire_succeeds_on_folder_creation() -> None:
    manager, runner = _lock_manager([(0, "", "")])
    outcome = manager.acquire()
    assert outcome.result is LockResult.ACQUIRED
    assert outcome.may_write is True
    assert runner.calls[0][1:] == [
        "filesystem",
        "create-folder",
        LOCK_DIR,
        "edition",
    ]


def test_acquire_already_locked_is_classified_by_listing() -> None:
    listing = '[{"name":{"ok":true,"value":"edition"},"type":"folder",'
    listing += '"nameAuthor":{"ok":true,"value":"marie@nsoft.fr"},'
    listing += '"creationTime":"2026-09-02T14:02:00.000Z"}]'
    manager, runner = _lock_manager([
        (1, "", "A file or folder with that name already exists"),
        (0, listing, ""),
    ])
    outcome = manager.acquire()
    assert outcome.result is LockResult.ALREADY_LOCKED
    assert outcome.may_write is False
    assert outcome.holder is not None
    assert outcome.holder.email == "marie@nsoft.fr"
    # La creation reste l'unique porte atomique : elle precede la lecture.
    assert runner.calls[0][2] == "create-folder"
    assert runner.calls[1][2] == "list"


def test_acquire_network_error_when_listing_also_fails() -> None:
    manager, _ = _lock_manager([
        (1, "", "peu importe"),
        (1, "", "peu importe"),
    ])
    outcome = manager.acquire()
    assert outcome.result is LockResult.NETWORK_ERROR
    assert outcome.may_write is False


def test_acquire_retries_once_when_lock_absent_after_failure() -> None:
    manager, _ = _lock_manager([
        (1, "", "erreur transitoire"),
        (0, "[]", ""),
        (0, "", ""),
    ])
    outcome = manager.acquire()
    assert outcome.result is LockResult.ACQUIRED


def test_acquire_cli_unavailable() -> None:
    def runner(args, timeout_seconds):
        raise OSError("exe absent")

    cli = ProtonCli("proton-drive.exe", runner=runner)
    outcome = ProtonLockManager(cli, LOCK_DIR).acquire()
    assert outcome.result is LockResult.CLI_UNAVAILABLE
    assert outcome.may_write is False


def test_parse_stamp() -> None:
    assert parse_stamp("stamp-000007-abc123") == Stamp(7, "abc123", "stamp-000007-abc123")
    assert parse_stamp("edition") is None
    assert parse_stamp("stamp-nope-abc") is None


def test_read_stamp_takes_highest_counter() -> None:
    listing = (
        '[{"name":{"ok":true,"value":"stamp-000002-bbb"},"type":"folder"},'
        '{"name":{"ok":true,"value":"stamp-000010-ccc"},"type":"folder"},'
        '{"name":{"ok":true,"value":"edition"},"type":"folder"}]'
    )
    manager, _ = _lock_manager([(0, listing, "")])
    stamp = manager.read_stamp()
    assert stamp is not None
    assert stamp.counter == 10
    assert stamp.write_id == "ccc"


def test_publish_generation_creates_next_counter() -> None:
    manager, runner = _lock_manager([(0, "", "")])
    ticket = manager.publish_generation(Stamp(4, "old", "stamp-000004-old"))
    assert ticket is not None
    assert ticket.generation == 5
    created = runner.calls[0][4]
    assert created.startswith("stamp-000005-")
    assert created.endswith(ticket.write_id)


def test_publish_generation_from_nothing_starts_at_one() -> None:
    manager, runner = _lock_manager([(0, "", "")])
    ticket = manager.publish_generation(None)
    assert ticket is not None
    assert ticket.generation == 1
    assert runner.calls[0][4].startswith("stamp-000001-")


def test_publish_generation_returns_none_on_failure() -> None:
    manager, _ = _lock_manager([(1, "", "echec")])
    assert manager.publish_generation(None) is None
```

Enregistrer les neuf tests dans `run()`.

- [ ] **Step 2: Run test to verify it fails**

Run: `python smoke_test_core.py`
Expected: FAIL avec `ModuleNotFoundError: No module named 'nsoft_project_manager.protonlock'`

- [ ] **Step 3: Write minimal implementation**

Creer `nsoft_project_manager/protonlock.py` :

```python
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python smoke_test_core.py`
Expected: `Core smoke test: OK`

- [ ] **Step 5: Commit**

```bash
git add nsoft_project_manager/protonlock.py smoke_test_core.py
git commit -m "Mutex distant Proton et jalon de generation cote serveur"
```

---

### Task 3: Empreintes des CSV et generation locale dans meta.json

**Files:**
- Modify: `nsoft_project_manager/storage.py`
- Modify: `smoke_test_core.py`

**Interfaces:**
- Consumes: rien des taches precedentes.
- Produces:
  - Constantes `WRITE_ID_KEY = "write_id"`, `FILE_HASHES_KEY = "file_hashes"`, `GENERATION_KEY = "generation"`
  - `file_sha256(path: Path) -> str` (chaine vide si le fichier manque)
  - `CsvRepository.data_file_paths() -> dict[str, Path]`
  - `CsvRepository.compute_file_hashes() -> dict[str, str]`
  - `CsvRepository.stamp_write(write_id: str, generation: int) -> None`
  - `CsvRepository.local_generation() -> tuple[int, str]` rendant `(generation, write_id)`, `(0, "")` si absent
  - `CsvRepository.hashes_match() -> bool`

- [ ] **Step 1: Write the failing test**

Ajouter a `smoke_test_core.py` :

```python
from nsoft_project_manager.storage import file_sha256


def test_stamp_write_records_generation_and_hashes() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_stamp_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()
        assert repository.local_generation() == (0, "")

        repository.stamp_write("abc123", 4)
        assert repository.local_generation() == (4, "abc123")
        assert repository.hashes_match() is True

        # Une modification d'un CSV apres le jalon rend l'empreinte fausse :
        # c'est le cas d'un fichier encore en cours de livraison par Proton.
        tasks = Path(folder) / "tasks.csv"
        tasks.write_text(tasks.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        assert repository.hashes_match() is False


def test_hashes_cover_every_data_file() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_hash_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()
        hashes = repository.compute_file_hashes()
        assert set(hashes) == {
            "projects.csv",
            "tasks.csv",
            "employees.csv",
            "company_events.csv",
            "activity_log.csv",
        }
        assert all(value for value in hashes.values())


def test_file_sha256_missing_file_is_empty() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_sha_") as folder:
        assert file_sha256(Path(folder) / "absent.csv") == ""


def test_stamp_write_preserves_min_app_version() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_keep_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()
        repository.sync_min_app_version("0.4.0")
        repository.stamp_write("zzz", 1)
        payload = json.loads((Path(folder) / "meta.json").read_text(encoding="utf-8"))
        assert payload["min_app_version"] == "0.4.0"
        assert payload["write_id"] == "zzz"
```

Enregistrer les quatre tests dans `run()`.

- [ ] **Step 2: Run test to verify it fails**

Run: `python smoke_test_core.py`
Expected: FAIL avec `ImportError: cannot import name 'file_sha256'`

- [ ] **Step 3: Write minimal implementation**

Dans `nsoft_project_manager/storage.py`, ajouter `import hashlib` en tete, puis les constantes a cote de `MIN_APP_VERSION_KEY` :

```python
WRITE_ID_KEY = "write_id"
FILE_HASHES_KEY = "file_hashes"
GENERATION_KEY = "generation"
```

Ajouter la fonction module apres `now_iso()` :

```python
def file_sha256(path: Path) -> str:
    """Empreinte d'un fichier de donnees. Chaine vide si le fichier manque."""
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(65536), b""):
                digest.update(chunk)
    except OSError:
        return ""
    return digest.hexdigest()
```

Ajouter dans `CsvRepository`, apres `read_updated_at` :

```python
    def data_file_paths(self) -> dict[str, Path]:
        """Les fichiers dont la coherence mutuelle doit etre prouvee."""
        return {
            PROJECTS_FILE: self.projects_path,
            TASKS_FILE: self.tasks_path,
            EMPLOYEES_FILE: self.employees_path,
            EVENTS_FILE: self.events_path,
            ACTIVITY_FILE: self.activity_path,
        }

    def compute_file_hashes(self) -> dict[str, str]:
        return {name: file_sha256(path) for name, path in self.data_file_paths().items()}

    def stamp_write(self, write_id: str, generation: int) -> None:
        """Inscrit la generation et les empreintes, APRES l'ecriture des CSV.

        Les empreintes doivent refleter les fichiers tels qu'ils viennent
        d'etre ecrits : c'est ce qui permettra a un autre poste de prouver
        que sa copie locale est complete, et pas seulement que meta.json est
        arrive avant les CSV.
        """
        with FileLock(self.lock_path):
            payload = self._read_meta()
            payload[WRITE_ID_KEY] = write_id
            payload[GENERATION_KEY] = int(generation)
            payload[FILE_HASHES_KEY] = self.compute_file_hashes()
            self._write_meta(payload)

    def local_generation(self) -> tuple[int, str]:
        payload = self._read_meta()
        try:
            generation = int(payload.get(GENERATION_KEY, 0) or 0)
        except (TypeError, ValueError):
            generation = 0
        return generation, str(payload.get(WRITE_ID_KEY, "") or "")

    def hashes_match(self) -> bool:
        """Vrai si chaque CSV correspond a l'empreinte enregistree.

        Proton Drive synchronise les fichiers independamment : meta.json peut
        arriver avant tasks.csv. Comparer le seul compteur autoriserait une
        ecriture sur un jeu de donnees a moitie arrive.
        """
        recorded = self._read_meta().get(FILE_HASHES_KEY)
        if not isinstance(recorded, dict) or not recorded:
            return False
        return all(
            file_sha256(path) == str(recorded.get(name, ""))
            for name, path in self.data_file_paths().items()
        )
```

Verifier que `_read_meta` et `_write_meta` existent avec ces noms ; sinon, adapter aux noms reels observes autour de la ligne 298 de `storage.py`, sans changer leur comportement.

- [ ] **Step 4: Run test to verify it passes**

Run: `python smoke_test_core.py`
Expected: `Core smoke test: OK`

- [ ] **Step 5: Commit**

```bash
git add nsoft_project_manager/storage.py smoke_test_core.py
git commit -m "Inscrire generation et empreintes sha256 des CSV dans meta.json"
```

---

### Task 4: Controle de fraicheur

**Files:**
- Create: `nsoft_project_manager/freshness.py`
- Modify: `smoke_test_core.py`

**Interfaces:**
- Consumes: `ProtonLockManager`, `Stamp` (tache 2) ; `CsvRepository.local_generation`, `CsvRepository.hashes_match` (tache 3).
- Produces:
  - `FRESHNESS_TIMEOUT_SECONDS = 120.0`, `FRESHNESS_POLL_SECONDS = 2.0`
  - `class FreshnessState(Enum)` : `FRESH`, `STALE`, `UNKNOWN`
  - `evaluate_freshness(repository, remote_stamp: Stamp | None) -> FreshnessState`

- [ ] **Step 1: Write the failing test**

Ajouter a `smoke_test_core.py` :

```python
from nsoft_project_manager.freshness import FreshnessState, evaluate_freshness


def test_freshness_bootstrap_without_remote_stamp_is_fresh() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_fresh_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()
        # Dossier partage jamais ecrit par une version a jour : migration.
        assert evaluate_freshness(repository, None) is FreshnessState.FRESH


def test_freshness_matching_generation_and_hashes_is_fresh() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_fresh2_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()
        repository.stamp_write("aaa", 3)
        assert evaluate_freshness(repository, Stamp(3, "aaa", "stamp-000003-aaa")) is FreshnessState.FRESH


def test_freshness_behind_remote_generation_is_stale() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_fresh3_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()
        repository.stamp_write("aaa", 3)
        # Un autre poste a publie la generation 4 : la notre est en retard.
        assert evaluate_freshness(repository, Stamp(4, "bbb", "stamp-000004-bbb")) is FreshnessState.STALE


def test_freshness_stale_when_csv_not_yet_delivered() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_fresh4_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()
        repository.stamp_write("aaa", 3)
        # meta.json est arrive, tasks.csv pas encore : le compteur concorde
        # mais les empreintes non.
        tasks = Path(folder) / "tasks.csv"
        tasks.write_text("", encoding="utf-8")
        assert evaluate_freshness(repository, Stamp(3, "aaa", "stamp-000003-aaa")) is FreshnessState.STALE


def test_freshness_unknown_when_remote_unreadable() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_fresh5_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()
        repository.stamp_write("aaa", 3)
        # Un poste en avance sur le serveur ne doit jamais etre declare frais.
        assert evaluate_freshness(repository, Stamp(2, "old", "stamp-000002-old")) is FreshnessState.UNKNOWN
```

Enregistrer les cinq tests dans `run()`.

- [ ] **Step 2: Run test to verify it fails**

Run: `python smoke_test_core.py`
Expected: FAIL avec `ModuleNotFoundError: No module named 'nsoft_project_manager.freshness'`

- [ ] **Step 3: Write minimal implementation**

Creer `nsoft_project_manager/freshness.py` :

```python
from __future__ import annotations

from enum import Enum

from .protonlock import Stamp
from .storage import CsvRepository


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
    correspondants sont reellement arrives. Les deux sont necessaires.
    """
    local_generation, local_write_id = repository.local_generation()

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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python smoke_test_core.py`
Expected: `Core smoke test: OK`

- [ ] **Step 5: Commit**

```bash
git add nsoft_project_manager/freshness.py smoke_test_core.py
git commit -m "Controle de fraicheur croisant jalon distant et empreintes locales"
```

---

### Task 5: Configuration et decouverte du CLI

**Files:**
- Modify: `nsoft_project_manager/config.py`
- Modify: `smoke_test_core.py`

**Interfaces:**
- Consumes: `locate_cli` (tache 1).
- Produces: `AppConfig` gagne `proton_cli_path: str = ""`, `proton_remote_lock_dir: str = ""`, `collaboration_enabled: bool = False`. `load_config` et `save_config` les conservent.

- [ ] **Step 1: Write the failing test**

```python
def test_config_roundtrip_keeps_proton_fields() -> None:
    from nsoft_project_manager.config import AppConfig
    config = AppConfig(
        shared_data_folder="C:/partage",
        user_name="Marie",
        proton_cli_path="C:/app/proton-drive.exe",
        proton_remote_lock_dir="/shared-with-me/Projets/.nsoft-locks",
        collaboration_enabled=True,
    )
    assert config.proton_remote_lock_dir.endswith(".nsoft-locks")
    assert config.collaboration_enabled is True
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python smoke_test_core.py`
Expected: FAIL avec `TypeError: AppConfig.__init__() got an unexpected keyword argument 'proton_cli_path'`

- [ ] **Step 3: Write minimal implementation**

Ajouter les trois champs au `@dataclass AppConfig` et les lire dans `load_config` :

```python
        proton_cli_path=payload.get("proton_cli_path", ""),
        proton_remote_lock_dir=payload.get("proton_remote_lock_dir", ""),
        collaboration_enabled=bool(payload.get("collaboration_enabled", False)),
```

`save_config` utilise `asdict`, il n'a pas besoin de changer.

- [ ] **Step 4: Run test to verify it passes**

Run: `python smoke_test_core.py`
Expected: `Core smoke test: OK`

- [ ] **Step 5: Commit**

```bash
git add nsoft_project_manager/config.py smoke_test_core.py
git commit -m "Configurer le chemin du CLI Proton et le dossier de verrous distant"
```

---

### Task 6: Simplification du verrou local en metadonnees d'affichage

**Files:**
- Modify: `nsoft_project_manager/editlock.py`
- Modify: `smoke_test_core.py`

**Interfaces:**
- Consumes: rien.
- Produces: `EditLock` sans `is_stale`, sans `is_unknown`, sans `READ_RETRY_SECONDS`, sans `STALE_AFTER_SECONDS`. `acquire(mode)` perd son parametre `force`. `LockState` perd `is_unknown` et `is_stale`.

- [ ] **Step 1: Write the failing test**

Supprimer `test_lock_takeover_when_stale` et `test_lock_read_state_fails_closed` de `smoke_test_core.py`, les retirer de `run()`, et ajouter :

```python
def test_edit_lock_is_display_metadata_only() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_edit_") as folder:
        lock = EditLock(folder, "Marie", "POSTE-3")
        assert lock.acquire("manuel") is True
        state = lock.read_state()
        assert state.holder_label() == "Marie (POSTE-3)"
        assert not hasattr(state, "is_unknown")
        assert not hasattr(state, "is_stale")
        lock.release()
        assert lock.read_state().is_free is True
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python smoke_test_core.py`
Expected: FAIL sur `assert not hasattr(state, "is_unknown")`

- [ ] **Step 3: Write minimal implementation**

Dans `editlock.py` :

- supprimer les constantes `READ_RETRY_SECONDS` et `STALE_AFTER_SECONDS`, et l'import `time` s'il devient inutilise ;
- retirer le champ `is_unknown` de `LockState`, ainsi que la methode `is_stale` et les branches qui les consultent ;
- `read_state` fait une seule lecture ; toute erreur rend `LockState()` vide, sans relecture ;
- `acquire` perd `force` et la branche `is_unknown` ; il refuse simplement si le verrou est detenu par un autre `claim_id` ;
- remplacer la docstring de classe par :

```python
    """Metadonnees d'affichage du verrou d'edition, partagees par le dossier commun.

    Ce fichier ne garantit aucune exclusion mutuelle : il vit dans un dossier
    synchronise, ou deux postes peuvent l'ecrire avant que la synchronisation
    ne les departage. L'exclusion reelle est assuree par ProtonLockManager,
    adosse au CLI Proton. Ce fichier ne sert plus qu'a afficher qui detient la
    main et a transporter les demandes de reprise.
    """
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python smoke_test_core.py`
Expected: `Core smoke test: OK`

- [ ] **Step 5: Commit**

```bash
git add nsoft_project_manager/editlock.py smoke_test_core.py
git commit -m "Reduire edition.lock a des metadonnees d'affichage"
```

---

### Task 7: Coordinateur d'ecriture

**Files:**
- Create: `nsoft_project_manager/writeguard.py`
- Modify: `smoke_test_core.py`

**Interfaces:**
- Consumes: `ProtonLockManager`, `WriteTicket`, `AcquireOutcome`, `LockResult` (tache 2) ; `evaluate_freshness`, `FreshnessState` (tache 4) ; `CsvRepository.stamp_write` (tache 3).
- Produces:
  - `class WriteGuard` : `__init__(self, repository, lock_manager)`, `begin_write() -> WriteTicket | None`, `complete_write(ticket) -> None`, `check_freshness() -> FreshnessState`, attribut `last_stamp: Stamp | None`.

- [ ] **Step 1: Write the failing test**

```python
from nsoft_project_manager.writeguard import WriteGuard


def test_write_guard_publishes_before_local_write() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_guard_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()
        manager, runner = _lock_manager([
            (0, "[]", ""),   # read_stamp : aucun jalon
            (0, "", ""),     # create-folder du jalon de generation 1
        ])
        guard = WriteGuard(repository, manager)
        assert guard.check_freshness() is FreshnessState.FRESH
        ticket = guard.begin_write()
        assert ticket is not None
        assert ticket.generation == 1
        # Le jalon distant est publie avant que meta.json ne bouge.
        assert repository.local_generation() == (0, "")
        guard.complete_write(ticket)
        assert repository.local_generation() == (1, ticket.write_id)
        assert repository.hashes_match() is True


def test_write_guard_refuses_when_publish_fails() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_guard2_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()
        manager, _ = _lock_manager([
            (0, "[]", ""),
            (1, "", "echec"),
        ])
        guard = WriteGuard(repository, manager)
        assert guard.begin_write() is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python smoke_test_core.py`
Expected: FAIL avec `ModuleNotFoundError: No module named 'nsoft_project_manager.writeguard'`

- [ ] **Step 3: Write minimal implementation**

```python
from __future__ import annotations

from .freshness import FreshnessState, evaluate_freshness
from .protonlock import ProtonLockManager, Stamp, WriteTicket
from .storage import CsvRepository


class WriteGuard:
    """Ordonne la publication distante et l'ecriture locale.

    L'ordre est impose : le jalon de la generation suivante est publie AVANT
    que le moindre octet ne soit ecrit localement. Voir la note de conception
    sur les deux fenetres de panne possibles.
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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python smoke_test_core.py`
Expected: `Core smoke test: OK`

- [ ] **Step 5: Commit**

```bash
git add nsoft_project_manager/writeguard.py smoke_test_core.py
git commit -m "Coordonner publication distante et ecriture locale"
```

---

### Task 8: Integration dans l'interface

**Files:**
- Modify: `nsoft_project_manager/app.py`
- Modify: `smoke_test_ui.py`

**Interfaces:**
- Consumes: tout ce qui precede.
- Produces: `ProjectManagerApp.collaboration_ready: bool`, `ProjectManagerApp._run_cli_async(work, on_done)`, `ProjectManagerApp._acquire_proton_lock(on_ready)`.

- [ ] **Step 1: Write the failing test**

Dans `smoke_test_ui.py`, suivre le style des tests existants (construction de l'application avec un dossier temporaire) et ajouter :

```python
def test_read_only_when_collaboration_unavailable() -> None:
    """Sans verrou distant, aucun chemin d'ecriture ne doit s'ouvrir."""
    app = _build_app_with_temp_folder()
    app.collaboration_ready = False
    app._refresh_lock_banner_safe()
    assert app.version_blocked is True or app.collaboration_ready is False
    # Le bouton de prise de main ne propose pas l'edition.
    assert "Lecture seule" in app.lock_banner_var.get()
```

Adapter le nom de l'aide `_build_app_with_temp_folder` a celle deja presente dans `smoke_test_ui.py`, et `lock_banner_var` au nom reel de la variable du bandeau.

- [ ] **Step 2: Run test to verify it fails**

Run: `python smoke_test_ui.py`
Expected: FAIL avec `AttributeError: 'ProjectManagerApp' object has no attribute 'collaboration_ready'`

- [ ] **Step 3: Write minimal implementation**

Dans `app.py` :

1. Importer `ProtonCli`, `locate_cli`, `ProtonLockManager`, `LockResult`, `WriteGuard`, `FreshnessState`, `FRESHNESS_TIMEOUT_SECONDS`, `FRESHNESS_POLL_SECONDS`.
2. Dans `__init__`, apres le chargement de la configuration, construire `self.proton_cli`, `self.lock_manager`, `self.write_guard`, et poser `self.collaboration_ready = False`.
3. Ajouter un utilitaire de thread :

```python
    def _run_cli_async(self, work, on_done) -> None:
        """Execute un appel CLI hors du thread Tk et revient par root.after.

        Un appel reseau sur le thread Tk fige l'interface : le CLI met
        couramment une a trois secondes.
        """
        def worker() -> None:
            try:
                outcome = work()
            except Exception as error:  # remonte comme un echec, jamais en trace
                outcome = error
            self.root.after(0, lambda: on_done(outcome))

        threading.Thread(target=worker, daemon=True).start()
```

4. Au demarrage, lancer `self.lock_manager.preflight()` par `_run_cli_async` et poser `self.collaboration_ready` selon `outcome.may_write`. Tant que `collaboration_ready` est faux, tout chemin d'edition est refuse et le bandeau affiche `Lecture seule: Proton Drive indisponible.` avec un bouton `Se reconnecter a Proton` qui appelle `self.proton_cli.login()` par `_run_cli_async`.
5. Remplacer la prise de verrou a l'ouverture d'un formulaire par `_acquire_proton_lock(on_ready)` : desactiver le formulaire, afficher `Verrouillage en cours...`, appeler `acquire()` en asynchrone, puis :
   - `ACQUIRED` : appeler `write_guard.check_freshness()`, toujours en asynchrone ;
     - `FRESH` : prendre aussi `EditLock` pour l'affichage, puis `on_ready()` ;
     - `STALE` : afficher `Synchronisation Proton en cours...`, re-verifier toutes les `FRESHNESS_POLL_SECONDS` via `root.after`, jusqu'a `FRESHNESS_TIMEOUT_SECONDS`, puis liberer le verrou et passer en lecture seule ;
     - `UNKNOWN` : liberer le verrou, lecture seule, message invitant a relancer.
   - `ALREADY_LOCKED` : boite `Fichier verrouille` avec `Ouvrir en lecture seule` / `Reessayer` / `Forcer le deverrouillage`, en affichant `outcome.holder.label()`. `Forcer le deverrouillage` appelle `force_release()` puis retente, et demande une confirmation explicite.
   - tout autre resultat : lecture seule, message `outcome.message`.
6. Encadrer chaque enregistrement : `ticket = self.write_guard.begin_write()`, refuser si `None`, appeler le `repository.upsert_*` ou `delete_*`, puis `self.write_guard.complete_write(ticket)`.
7. A la fermeture de l'application et dans un `finally` de chaque chemin d'edition, appeler `self.lock_manager.release()` si `self.lock_manager.holds_lock`.

- [ ] **Step 4: Run test to verify it passes**

Run: `python smoke_test_ui.py` puis `python smoke_test_core.py`
Expected: les deux affichent `OK`

- [ ] **Step 5: Commit**

```bash
git add nsoft_project_manager/app.py smoke_test_ui.py
git commit -m "Prendre le verrou Proton hors du thread Tk et degrader en lecture seule"
```

---

### Task 9: Assistant de premier lancement

**Files:**
- Modify: `nsoft_project_manager/app.py`
- Create: `nsoft_project_manager/protonsetup.py`
- Modify: `smoke_test_core.py`

**Interfaces:**
- Consumes: `ProtonCli`, `node_name` (tache 1) ; `LOCK_DIR_NAME` (tache 2).
- Produces: `discover_lock_dir(cli, shared_folder_name) -> list[str]` rendant les chemins distants candidats, le plus probable en tete.

- [ ] **Step 1: Write the failing test**

```python
from nsoft_project_manager.protonsetup import discover_lock_dir


def test_discover_lock_dir_matches_by_folder_name() -> None:
    roots = '[{"name":{"ok":true,"value":"Projets NSoft"},"type":"folder"},'
    roots += '{"name":{"ok":true,"value":"Photos"},"type":"folder"}]'
    runner = _fake_runner([
        (0, "[]", ""),       # /my-files : rien
        (0, roots, ""),      # /shared-with-me : le dossier partage
    ])
    cli = ProtonCli("proton-drive.exe", runner=runner)
    candidates = discover_lock_dir(cli, "Projets NSoft")
    assert candidates[0] == "/shared-with-me/Projets NSoft/.nsoft-locks"


def test_discover_lock_dir_empty_when_nothing_matches() -> None:
    runner = _fake_runner([(0, "[]", ""), (0, "[]", "")])
    cli = ProtonCli("proton-drive.exe", runner=runner)
    assert discover_lock_dir(cli, "Projets NSoft") == []
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python smoke_test_core.py`
Expected: FAIL avec `ModuleNotFoundError: No module named 'nsoft_project_manager.protonsetup'`

- [ ] **Step 3: Write minimal implementation**

```python
from __future__ import annotations

from .protoncli import ProtonCli, node_name
from .protonlock import LOCK_DIR_NAME


# Le meme dossier partage apparait sous des racines differentes selon que le
# compte en est proprietaire ou invite : le chemin distant ne peut donc pas
# etre deduit du chemin Windows.
PROTON_ROOTS = ("/my-files", "/shared-with-me")


def discover_lock_dir(cli: ProtonCli, shared_folder_name: str) -> list[str]:
    """Chemins distants candidats pour le dossier de verrous, meilleur en tete."""
    target = (shared_folder_name or "").strip().casefold()
    if not target:
        return []
    exact: list[str] = []
    partial: list[str] = []
    for root in PROTON_ROOTS:
        listed = cli.list_nodes(root)
        if not listed.ok:
            continue
        for node in listed.nodes():
            if node.get("type") != "folder":
                continue
            name = node_name(node)
            if not name:
                continue
            path = f"{root}/{name}/{LOCK_DIR_NAME}"
            if name.casefold() == target:
                exact.append(path)
            elif target in name.casefold():
                partial.append(path)
    return exact + partial
```

Dans `app.py`, ajouter un assistant appele quand `config.proton_remote_lock_dir` est vide et que le dossier partage est configure :

1. `locate_cli(config.proton_cli_path)` ; si `None`, expliquer que `proton-drive.exe` doit etre a cote de l'application, et rester en lecture seule.
2. `preflight()` sur un chemin candidat ; en cas de `NETWORK_ERROR`, proposer `Se connecter a Proton` qui lance `cli.login()`.
3. `discover_lock_dir(cli, Path(config.shared_data_folder).name)` ; si un seul candidat, demander une confirmation unique `Dossier partage trouve a <chemin>. Est-ce correct ?` ; si plusieurs, proposer la liste ; si aucun, offrir la saisie manuelle du chemin.
4. Creer le dossier de verrous s'il n'existe pas : `cli.create_folder(parent, LOCK_DIR_NAME)`, en ignorant l'echec de collision, puisque `preflight` tranchera.
5. Enregistrer `proton_cli_path`, `proton_remote_lock_dir` et `collaboration_enabled = True` par `save_config`.

- [ ] **Step 4: Run test to verify it passes**

Run: `python smoke_test_core.py`
Expected: `Core smoke test: OK`

- [ ] **Step 5: Commit**

```bash
git add nsoft_project_manager/protonsetup.py nsoft_project_manager/app.py smoke_test_core.py
git commit -m "Decouvrir automatiquement le dossier de verrous distant au premier lancement"
```

---

### Task 10: Palier de version et empaquetage onedir

**Files:**
- Modify: `nsoft_project_manager/__init__.py`
- Modify: `build_project_manager.cmd`
- Modify: `install_project_manager.cmd`
- Modify: `INSTALLATION_WINDOWS.md`

**Interfaces:**
- Consumes: rien.
- Produces: `APP_VERSION = "0.4.0"`.

- [ ] **Step 1: Write the failing test**

```python
def test_app_version_is_the_new_floor() -> None:
    from nsoft_project_manager import APP_VERSION
    assert APP_VERSION == "0.4.0"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python smoke_test_core.py`
Expected: FAIL, `APP_VERSION` vaut encore `0.3.0`

- [ ] **Step 3: Write minimal implementation**

1. `nsoft_project_manager/__init__.py` : `APP_VERSION = "0.4.0"`. Le mecanisme `sync_min_app_version` existant elevera le palier au premier demarrage, ce qui met en lecture seule tout poste reste en `0.3.0` : c'est voulu, un tel poste ecrirait sans aucun verrou distant.
2. `build_project_manager.cmd` : remplacer la ligne `pyinstaller` par une construction `--onedir`, et copier le CLI a cote de l'executable :

```bat
pyinstaller --noconfirm --onedir --windowed --name NSoftProjectManager "%ROOT%main.py"

if exist "%ROOT%proton-drive.exe" (
  copy /Y "%ROOT%proton-drive.exe" "%ROOT%dist\NSoftProjectManager\proton-drive.exe" >nul
) else (
  echo ATTENTION: proton-drive.exe absent a la racine du projet.
  echo Telechargez-le sur proton.me/drive/download et relancez la construction.
)
```

Mettre a jour les lignes `echo` finales pour pointer `dist\NSoftProjectManager\NSoftProjectManager.exe`.

3. `install_project_manager.cmd` : remplacer la copie du seul `.exe` par la copie du dossier complet :

```bat
if exist "%SOURCE_DIR%dist\NSoftProjectManager\NSoftProjectManager.exe" (
  xcopy /E /I /Y "%SOURCE_DIR%dist\NSoftProjectManager" "%TARGET_DIR%" >nul
  set "TARGET_PATH=%TARGET_DIR%\NSoftProjectManager.exe"
) else (
```

en conservant la branche source existante inchangee.

4. `INSTALLATION_WINDOWS.md` : documenter que `proton-drive.exe` est livre avec l'application, qu'aucune installation separee n'est requise, et que chaque utilisateur doit s'authentifier une fois par navigateur au premier lancement.

- [ ] **Step 4: Run test to verify it passes**

Run: `python smoke_test_core.py`
Expected: `Core smoke test: OK`

- [ ] **Step 5: Commit**

```bash
git add nsoft_project_manager/__init__.py build_project_manager.cmd install_project_manager.cmd INSTALLATION_WINDOWS.md smoke_test_core.py
git commit -m "Livrer le CLI Proton avec l'application et lever le palier de version"
```

---

### Task 11: Test de concurrence manuel et documentation

**Files:**
- Create: `smoke_test_proton_manual.py`
- Modify: `README.md`
- Modify: `docs/superpowers/specs/2026-07-30-dates-collaborateurs-verrou-design.md`

**Interfaces:**
- Consumes: `ProtonCli`, `ProtonLockManager`.
- Produces: script executable `python smoke_test_proton_manual.py <chemin-cli> <dossier-verrous-distant>`.

- [ ] **Step 1: Write the failing test**

Ce test est manuel et exige deux comptes reels : il n'entre pas dans `run()`. Creer `smoke_test_proton_manual.py` qui, lance sur deux postes en meme temps, execute les etapes 1 a 5 du test exige par la conception :

```python
"""Test de concurrence a deux comptes Proton. Manuel.

Lancer simultanement sur les deux postes collaborants:
    python smoke_test_proton_manual.py <chemin-cli> <dossier-verrous-distant>

Exactement une instance doit afficher ACQUIS.
"""

from __future__ import annotations

import sys
import time

from nsoft_project_manager.protoncli import ProtonCli
from nsoft_project_manager.protonlock import LockResult, ProtonLockManager


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 2
    cli = ProtonCli(sys.argv[1])
    manager = ProtonLockManager(cli, sys.argv[2])

    print("Preflight...")
    preflight = manager.preflight()
    if not preflight.may_write:
        print(f"ECHEC preflight: {preflight.result.value} {preflight.message}")
        return 1

    print("Prise du verrou...")
    outcome = manager.acquire()
    print(f"Resultat: {outcome.result.value}")
    if outcome.result is LockResult.ALREADY_LOCKED and outcome.holder:
        print(f"Detenu par: {outcome.holder.label()}")
        print("Attendu si l'autre poste a gagne la course.")
        return 0
    if outcome.result is not LockResult.ACQUIRED:
        print(f"ECHEC inattendu: {outcome.message}")
        return 1

    print("ACQUIS. Verifiez que l'autre poste affiche ALREADY_LOCKED.")
    print("Liberation dans 20 secondes...")
    time.sleep(20)
    print(f"Libere: {manager.release()}")
    print("L'autre poste doit maintenant pouvoir prendre le verrou.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python smoke_test_proton_manual.py`
Expected: affiche la docstring et rend le code `2`, faute d'arguments.

- [ ] **Step 3: Write minimal implementation**

Mettre a jour `README.md` :

- remplacer la section `Verrou d'edition` par une description du verrou distant Proton : exclusion assuree par la creation atomique d'un dossier distant, attente de synchronisation avant toute ecriture, lecture seule stricte quand Proton est indisponible, deverrouillage force explicite ;
- retirer la phrase `Le logiciel utilise un verrou local et des ecritures atomiques pour reduire les conflits.` et la remplacer par une phrase exacte : le verrou local ne protege qu'un seul poste, l'exclusion entre postes vient du verrou distant Proton ;
- retirer la mention d'une reprise automatique apres cinq minutes ;
- ajouter `proton-drive.exe` et le dossier `.nsoft-locks` a la description du stockage.

Dans `docs/superpowers/specs/2026-07-30-dates-collaborateurs-verrou-design.md`, ajouter en tete :

```markdown
> **Obsolete sur le verrou.** Le verrou decrit ici a echoue en production :
> `edition.lock` vit dans un dossier synchronise et n'offre aucune exclusion
> mutuelle, et `expected_updated_at` compare a une copie locale potentiellement
> en retard. Voir `2026-09-02-verrou-proton-cli-design.md`.
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python smoke_test_core.py` puis `python smoke_test_ui.py`
Expected: les deux affichent `OK`

- [ ] **Step 5: Commit**

```bash
git add smoke_test_proton_manual.py README.md docs/superpowers/specs/2026-07-30-dates-collaborateurs-verrou-design.md
git commit -m "Test de concurrence a deux comptes et documentation du verrou distant"
```

---

## Apres le plan

Le test de concurrence de la tache 11 doit etre execute sur les deux postes
reels avant tout deploiement. Les points 6, 7 et 8 du test exige par la
conception (auteur du noeud, recuperation apres panne, attente de fraicheur)
ne peuvent etre verifies que la, et le point 8 est celui qui indique si le
defaut d'origine est reellement corrige.
