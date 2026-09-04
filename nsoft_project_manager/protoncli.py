from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass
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
    """Extrait le nom d'un noeud.

    Le CLI enveloppe les champs chiffrables dans {"ok": true, "value": ...} :
    un nom non dechiffrable rend une chaine vide.
    """
    raw = node.get("name")
    if isinstance(raw, dict):
        if not raw.get("ok"):
            return ""
        return str(raw.get("value") or "")
    return str(raw or "")


def node_author(node: dict) -> str:
    """Adresse du compte Proton auteur du nom, telle que rendue par le serveur."""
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
    """Appel du CLI Proton Drive. Aucune connaissance de l'application."""

    def __init__(
        self,
        exe_path,
        runner=None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ):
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
