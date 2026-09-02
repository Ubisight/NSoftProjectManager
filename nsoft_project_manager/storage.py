import csv
import hashlib
import json
import os
import shutil
import tempfile
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

import msvcrt


PROJECT_FIELDS = [
    "project_id",
    "name",
    "client",
    "owner_id",
    "status",
    "start_date",
    "due_date",
    "commercial_due_date",
    "progress",
    "blockers",
    "proton_path",
    "notes",
    "created_at",
    "updated_at",
]

TASK_FIELDS = [
    "task_id",
    "project_id",
    "task_type",
    "title",
    "assignee_id",
    "status",
    "priority",
    "start_date",
    "due_date",
    "dependency_task_ids",
    "progress",
    "blocker",
    "notes",
    "updated_by",
    "created_at",
    "updated_at",
]

EVENT_FIELDS = [
    "event_id",
    "title",
    "event_type",
    "employee_id",
    "start_date",
    "end_date",
    "location",
    "notes",
    "created_at",
    "updated_at",
]

EMPLOYEE_FIELDS = [
    "employee_id",
    "name",
    "role",
    "email",
    "phone",
    "active",
    "created_at",
    "updated_at",
]

ACTIVITY_FIELDS = [
    "activity_id",
    "timestamp",
    "user_name",
    "action",
    "entity_type",
    "entity_id",
    "details",
]

META_FILE = "meta.json"
PROJECTS_FILE = "projects.csv"
TASKS_FILE = "tasks.csv"
EMPLOYEES_FILE = "employees.csv"
EVENTS_FILE = "company_events.csv"
ACTIVITY_FILE = "activity_log.csv"
LOCK_FILE = ".nsoft.lock"
MIN_APP_VERSION_KEY = "min_app_version"
WRITE_ID_KEY = "write_id"
FILE_HASHES_KEY = "file_hashes"
GENERATION_KEY = "generation"

PROJECT_STATUSES = ["A faire", "En cours", "Bloque", "En validation", "Termine"]
TASK_STATUSES = ["A faire", "En cours", "Bloque", "En validation", "Termine"]
TASK_PRIORITIES = ["Basse", "Normale", "Haute", "Critique"]
TASK_TYPES = ["Tache", "Jalon"]
EVENT_TYPES = ["Indisponibilite", "Rendez-vous entreprise"]


def now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat(sep=" ")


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


def parse_date(raw: str) -> date | None:
    raw = (raw or "").strip()
    if not raw:
        return None
    for pattern in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(raw, pattern).date()
        except ValueError:
            continue
    return None


def normalize_date_input(raw: str) -> str:
    parsed = parse_date(raw)
    if not parsed:
        return ""
    return parsed.strftime("%Y-%m-%d")


def format_date_display(raw: str) -> str:
    parsed = parse_date(raw)
    if not parsed:
        return raw or ""
    return parsed.strftime("%d/%m/%Y")


def format_datetime_display(raw: str) -> str:
    value = (raw or "").strip()
    if not value:
        return ""
    for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d/%m/%Y %H:%M:%S"):
        try:
            parsed = datetime.strptime(value, pattern)
            return parsed.strftime("%d/%m/%Y %H:%M")
        except ValueError:
            continue
    return value


def parse_timestamp(raw: str) -> datetime | None:
    value = (raw or "").strip()
    if not value:
        return None
    for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(value, pattern)
        except ValueError:
            continue
    return None


def split_ids(raw: str) -> list[str]:
    return [item.strip() for item in (raw or "").split(",") if item.strip()]


def join_ids(ids) -> str:
    ordered = []
    for item in ids or []:
        value = (item or "").strip()
        if value and value not in ordered:
            ordered.append(value)
    return ",".join(ordered)


def parse_app_version(raw: str) -> tuple[int, int, int]:
    """Version applicative en triplet comparable numeriquement.

    Une comparaison de chaines classerait `0.10.0` avant `0.3.0`.
    """
    parts = []
    for chunk in (raw or "").strip().split(".")[:3]:
        digits = ""
        for character in chunk:
            if not character.isdigit():
                break
            digits += character
        parts.append(int(digits) if digits else 0)
    while len(parts) < 3:
        parts.append(0)
    return (parts[0], parts[1], parts[2])


class MetaUnavailableError(Exception):
    """meta.json existe mais n'a pas pu etre lu : palier de version inconnu."""


class ConflictError(Exception):
    """Levee quand la fiche a ete modifiee par un autre poste entre-temps."""


class FileLock:
    def __init__(self, path: Path, timeout_seconds: float = 12.0):
        self.path = path
        self.timeout_seconds = timeout_seconds
        self.handle = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = open(self.path, "a+b")
        if self.handle.tell() == 0:
            self.handle.write(b"0")
            self.handle.flush()

        deadline = time.time() + self.timeout_seconds
        while True:
            try:
                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
                return self
            except OSError:
                if time.time() >= deadline:
                    raise TimeoutError(
                        "Le dossier partage est verrouille par un autre poste."
                    )
                time.sleep(0.25)

    def __exit__(self, exc_type, exc, tb):
        if self.handle is not None:
            try:
                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
            finally:
                self.handle.close()
        return False


@dataclass
class DashboardMetrics:
    active_projects: int
    blocked_tasks: int
    tasks_due_soon: int
    commercial_deadlines_soon: int
    my_open_tasks: int


class CsvRepository:
    def __init__(self, base_folder: str):
        self.base_folder = Path(base_folder)
        self.projects_path = self.base_folder / PROJECTS_FILE
        self.tasks_path = self.base_folder / TASKS_FILE
        self.employees_path = self.base_folder / EMPLOYEES_FILE
        self.events_path = self.base_folder / EVENTS_FILE
        self.activity_path = self.base_folder / ACTIVITY_FILE
        self.meta_path = self.base_folder / META_FILE
        self.lock_path = self.base_folder / LOCK_FILE

    def initialize(self) -> None:
        self.base_folder.mkdir(parents=True, exist_ok=True)
        self._ensure_csv(self.projects_path, PROJECT_FIELDS)
        self._ensure_csv(self.tasks_path, TASK_FIELDS)
        self._ensure_csv(self.employees_path, EMPLOYEE_FIELDS)
        self._ensure_csv(self.events_path, EVENT_FIELDS)
        self._ensure_csv(self.activity_path, ACTIVITY_FIELDS)
        if not self.meta_path.exists():
            payload = {
                "created_at": now_iso(),
                "storage_type": "csv",
                "version": 1,
            }
            self.meta_path.write_text(
                json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
            )

    def _read_meta(self) -> dict:
        """meta.json, ou {} s'il n'existe pas encore.

        Un fichier present mais illisible leve : le confondre avec un fichier
        absent ferait reecrire le palier de version a la baisse.
        """
        if not self.meta_path.exists():
            return {}
        try:
            payload = json.loads(self.meta_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise MetaUnavailableError(str(exc)) from exc
        if not isinstance(payload, dict):
            raise MetaUnavailableError("contenu inattendu dans meta.json")
        return payload

    def _write_meta(self, payload: dict) -> None:
        self.base_folder.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            prefix="meta_", suffix=".tmp", dir=str(self.base_folder)
        )
        os.close(fd)
        temp_path = Path(temp_name)
        try:
            temp_path.write_text(
                json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
            )
            os.replace(temp_path, self.meta_path)
        finally:
            if temp_path.exists():
                temp_path.unlink(missing_ok=True)

    def sync_min_app_version(self, current_version: str) -> str:
        """Aligne le palier de version du dossier partage et retourne le palier requis.

        Le dossier retient la version la plus recente qui l'a ouvert. Un poste mis
        a jour releve le palier pour toute l'equipe ; un poste reste en arriere le
        lit sans jamais l'abaisser, et l'appelant le passe en lecture seule.
        """
        recorded = str(self._read_meta().get(MIN_APP_VERSION_KEY, "") or "")
        if parse_app_version(current_version) <= parse_app_version(recorded):
            return recorded

        # Relecture sous verrou : deux postes peuvent relever le palier ensemble.
        with self.locked():
            payload = self._read_meta()
            recorded = str(payload.get(MIN_APP_VERSION_KEY, "") or "")
            if parse_app_version(current_version) <= parse_app_version(recorded):
                return recorded
            payload[MIN_APP_VERSION_KEY] = current_version
            self._write_meta(payload)
            return current_version

    def _ensure_csv(self, path: Path, fieldnames: list[str]) -> None:
        if path.exists():
            return
        with path.open("w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames)
            writer.writeheader()

    @contextmanager
    def locked(self):
        with FileLock(self.lock_path):
            yield

    def _read_csv(self, path: Path) -> list[dict]:
        if not path.exists():
            return []
        with path.open("r", newline="", encoding="utf-8-sig") as handle:
            reader = csv.DictReader(handle)
            return [dict(row) for row in reader]

    def _write_csv(self, path: Path, fieldnames: list[str], rows: list[dict]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            prefix=f"{path.stem}_", suffix=".tmp", dir=str(path.parent)
        )
        os.close(fd)
        temp_path = Path(temp_name)

        try:
            with temp_path.open("w", newline="", encoding="utf-8-sig") as handle:
                writer = csv.DictWriter(handle, fieldnames=fieldnames)
                writer.writeheader()
                for row in rows:
                    writer.writerow({key: row.get(key, "") for key in fieldnames})
            os.replace(temp_path, path)
        finally:
            if temp_path.exists():
                temp_path.unlink(missing_ok=True)

    def list_projects(self) -> list[dict]:
        projects = self._read_csv(self.projects_path)
        tasks = self._read_csv(self.tasks_path)
        task_map: dict[str, list[dict]] = {}
        for task in tasks:
            task_map.setdefault(task.get("project_id", ""), []).append(task)

        for project in projects:
            related = task_map.get(project["project_id"], [])
            if related:
                progress_values = []
                for task in related:
                    try:
                        progress_values.append(int(task.get("progress") or 0))
                    except ValueError:
                        progress_values.append(0)
                project["progress"] = str(int(sum(progress_values) / len(progress_values)))
        return projects

    def list_tasks(self) -> list[dict]:
        return self._read_csv(self.tasks_path)

    def list_employees(self) -> list[dict]:
        return self._read_csv(self.employees_path)

    def list_events(self) -> list[dict]:
        rows = self._read_csv(self.events_path)
        rows.sort(
            key=lambda item: (
                parse_date(item.get("start_date", "")) or date.max,
                parse_date(item.get("end_date", "")) or date.max,
                item.get("title", "").lower(),
            )
        )
        return rows

    def list_activity(self, limit: int = 30) -> list[dict]:
        rows = self._read_csv(self.activity_path)
        rows.sort(key=lambda item: item.get("timestamp", ""), reverse=True)
        return rows[:limit]

    def upsert_project(self, payload: dict, user_name: str, expected_updated_at: str | None = None) -> dict:
        with self.locked():
            rows = self._read_csv(self.projects_path)
            existing = next(
                (row for row in rows if row["project_id"] == payload.get("project_id")),
                None,
            )
            self._ensure_no_conflict(existing, expected_updated_at)

            timestamp = now_iso()
            if existing:
                existing.update(payload)
                existing["updated_at"] = timestamp
                row = existing
                action = "Projet modifie"
            else:
                row = {key: payload.get(key, "") for key in PROJECT_FIELDS}
                row["project_id"] = payload.get("project_id") or self._new_id("PRJ")
                row["created_at"] = timestamp
                row["updated_at"] = timestamp
                rows.append(row)
                action = "Projet cree"

            self._write_csv(self.projects_path, PROJECT_FIELDS, rows)
            self._log_activity_locked(
                rows_path=self.activity_path,
                user_name=user_name,
                action=action,
                entity_type="project",
                entity_id=row["project_id"],
                details=row.get("name", ""),
            )
            return row

    def delete_project(
        self, project_id: str, user_name: str, expected_updated_at: str | None = None
    ) -> None:
        with self.locked():
            projects = self._read_csv(self.projects_path)
            tasks = self._read_csv(self.tasks_path)
            selected = next(
                (row for row in projects if row["project_id"] == project_id), None
            )
            self._ensure_no_conflict(selected, expected_updated_at)
            projects = [row for row in projects if row["project_id"] != project_id]
            tasks = [row for row in tasks if row["project_id"] != project_id]
            self._write_csv(self.projects_path, PROJECT_FIELDS, projects)
            self._write_csv(self.tasks_path, TASK_FIELDS, tasks)
            self._log_activity_locked(
                rows_path=self.activity_path,
                user_name=user_name,
                action="Projet supprime",
                entity_type="project",
                entity_id=project_id,
                details=(selected or {}).get("name", ""),
            )

    def upsert_task(self, payload: dict, user_name: str, expected_updated_at: str | None = None) -> dict:
        with self.locked():
            rows = self._read_csv(self.tasks_path)
            existing = next(
                (row for row in rows if row["task_id"] == payload.get("task_id")), None
            )
            self._ensure_no_conflict(existing, expected_updated_at)

            timestamp = now_iso()
            if existing:
                existing.update(payload)
                existing["updated_at"] = timestamp
                existing["updated_by"] = user_name
                row = existing
                action = "Tache modifiee"
            else:
                row = {key: payload.get(key, "") for key in TASK_FIELDS}
                row["task_id"] = payload.get("task_id") or self._new_id("TSK")
                row["task_type"] = payload.get("task_type", "Tache") or "Tache"
                row["created_at"] = timestamp
                row["updated_at"] = timestamp
                row["updated_by"] = user_name
                rows.append(row)
                action = "Tache creee"

            self._write_csv(self.tasks_path, TASK_FIELDS, rows)
            self._log_activity_locked(
                rows_path=self.activity_path,
                user_name=user_name,
                action=action,
                entity_type="task",
                entity_id=row["task_id"],
                details=row.get("title", ""),
            )
            return row

    def upsert_event(self, payload: dict, user_name: str, expected_updated_at: str | None = None) -> dict:
        with self.locked():
            rows = self._read_csv(self.events_path)
            existing = next(
                (row for row in rows if row["event_id"] == payload.get("event_id")),
                None,
            )
            self._ensure_no_conflict(existing, expected_updated_at)

            timestamp = now_iso()
            if existing:
                existing.update(payload)
                existing["updated_at"] = timestamp
                row = existing
                action = "Evenement modifie"
            else:
                row = {key: payload.get(key, "") for key in EVENT_FIELDS}
                row["event_id"] = payload.get("event_id") or self._new_id("EVT")
                row["created_at"] = timestamp
                row["updated_at"] = timestamp
                rows.append(row)
                action = "Evenement cree"

            self._write_csv(self.events_path, EVENT_FIELDS, rows)
            self._log_activity_locked(
                rows_path=self.activity_path,
                user_name=user_name,
                action=action,
                entity_type="event",
                entity_id=row["event_id"],
                details=row.get("title", ""),
            )
            return row

    def delete_task(
        self, task_id: str, user_name: str, expected_updated_at: str | None = None
    ) -> None:
        with self.locked():
            tasks = self._read_csv(self.tasks_path)
            selected = next((row for row in tasks if row["task_id"] == task_id), None)
            self._ensure_no_conflict(selected, expected_updated_at)
            tasks = [row for row in tasks if row["task_id"] != task_id]
            self._write_csv(self.tasks_path, TASK_FIELDS, tasks)
            self._log_activity_locked(
                rows_path=self.activity_path,
                user_name=user_name,
                action="Tache supprimee",
                entity_type="task",
                entity_id=task_id,
                details=(selected or {}).get("title", ""),
            )

    def upsert_employee(self, payload: dict, user_name: str, expected_updated_at: str | None = None) -> dict:
        with self.locked():
            rows = self._read_csv(self.employees_path)
            existing = next(
                (
                    row
                    for row in rows
                    if row["employee_id"] == payload.get("employee_id")
                ),
                None,
            )
            self._ensure_no_conflict(existing, expected_updated_at)

            timestamp = now_iso()
            if existing:
                existing.update(payload)
                existing["updated_at"] = timestamp
                row = existing
                action = "Collaborateur modifie"
            else:
                row = {key: payload.get(key, "") for key in EMPLOYEE_FIELDS}
                row["employee_id"] = payload.get("employee_id") or self._new_id("EMP")
                row["created_at"] = timestamp
                row["updated_at"] = timestamp
                row["active"] = payload.get("active", "Oui") or "Oui"
                rows.append(row)
                action = "Collaborateur cree"

            self._write_csv(self.employees_path, EMPLOYEE_FIELDS, rows)
            self._log_activity_locked(
                rows_path=self.activity_path,
                user_name=user_name,
                action=action,
                entity_type="employee",
                entity_id=row["employee_id"],
                details=row.get("name", ""),
            )
            return row

    def delete_employee(
        self, employee_id: str, user_name: str, expected_updated_at: str | None = None
    ) -> None:
        with self.locked():
            rows = self._read_csv(self.employees_path)
            selected = next(
                (row for row in rows if row["employee_id"] == employee_id), None
            )
            self._ensure_no_conflict(selected, expected_updated_at)
            rows = [row for row in rows if row["employee_id"] != employee_id]
            self._write_csv(self.employees_path, EMPLOYEE_FIELDS, rows)
            self._log_activity_locked(
                rows_path=self.activity_path,
                user_name=user_name,
                action="Collaborateur supprime",
                entity_type="employee",
                entity_id=employee_id,
                details=(selected or {}).get("name", ""),
            )

    def delete_event(
        self, event_id: str, user_name: str, expected_updated_at: str | None = None
    ) -> None:
        with self.locked():
            rows = self._read_csv(self.events_path)
            selected = next((row for row in rows if row["event_id"] == event_id), None)
            self._ensure_no_conflict(selected, expected_updated_at)
            rows = [row for row in rows if row["event_id"] != event_id]
            self._write_csv(self.events_path, EVENT_FIELDS, rows)
            self._log_activity_locked(
                rows_path=self.activity_path,
                user_name=user_name,
                action="Evenement supprime",
                entity_type="event",
                entity_id=event_id,
                details=(selected or {}).get("title", ""),
            )

    def export_snapshot(self, destination_folder: str) -> str:
        destination = Path(destination_folder)
        destination.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        export_folder = destination / f"nsoft_export_{stamp}"
        export_folder.mkdir(parents=True, exist_ok=True)

        for path in [
            self.projects_path,
            self.tasks_path,
            self.employees_path,
            self.events_path,
            self.activity_path,
            self.meta_path,
        ]:
            if path.exists():
                shutil.copy2(path, export_folder / path.name)
        return str(export_folder)

    def dashboard_metrics(self, current_user_name: str) -> DashboardMetrics:
        projects = self.list_projects()
        tasks = self.list_tasks()
        employees = self.list_employees()
        employee_lookup = {item["employee_id"]: item["name"] for item in employees}

        today = date.today()
        soon_tasks = 0
        blocked_tasks = 0
        commercial_soon = 0
        my_open_tasks = 0

        active_projects = 0
        for project in projects:
            if project.get("status") != "Termine":
                active_projects += 1
            commercial_due = parse_date(project.get("commercial_due_date", ""))
            if commercial_due and today <= commercial_due <= today + timedelta(days=14):
                commercial_soon += 1

        for task in tasks:
            status = task.get("status", "")
            due_date = parse_date(task.get("due_date", ""))
            blocker = (task.get("blocker") or "").strip()
            assignee_names = [
                employee_lookup.get(item, "")
                for item in split_ids(task.get("assignee_id", ""))
            ]

            if status != "Termine" and due_date and today <= due_date <= today + timedelta(days=7):
                soon_tasks += 1
            if status == "Bloque" or blocker:
                blocked_tasks += 1
            if status != "Termine" and current_user_name in assignee_names:
                my_open_tasks += 1

        return DashboardMetrics(
            active_projects=active_projects,
            blocked_tasks=blocked_tasks,
            tasks_due_soon=soon_tasks,
            commercial_deadlines_soon=commercial_soon,
            my_open_tasks=my_open_tasks,
        )

    def _ensure_no_conflict(self, existing: dict | None, expected_updated_at: str | None) -> None:
        if existing is None or expected_updated_at is None:
            return
        current = (existing.get("updated_at") or "").strip()
        if current == (expected_updated_at or "").strip():
            return
        author = (existing.get("updated_by") or "").strip()
        detail = f" par {author}" if author else ""
        raise ConflictError(
            f"Cette fiche a ete modifiee{detail} le "
            f"{format_datetime_display(current)} depuis le chargement de votre formulaire. "
            "Actualisez avant d'enregistrer."
        )

    def read_updated_at(self, entity_type: str, entity_id: str) -> str | None:
        targets = {
            "project": (self.projects_path, "project_id"),
            "task": (self.tasks_path, "task_id"),
            "employee": (self.employees_path, "employee_id"),
            "event": (self.events_path, "event_id"),
        }
        if entity_type not in targets or not entity_id:
            return None
        path, id_field = targets[entity_type]
        for row in self._read_csv(path):
            if row.get(id_field) == entity_id:
                return (row.get("updated_at") or "").strip()
        return None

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
        d'etre ecrits : c'est ce qui permettra a un autre poste de prouver que
        sa copie locale est complete, et pas seulement que meta.json est
        arrive avant les CSV.
        """
        with self.locked():
            payload = self._read_meta()
            payload[WRITE_ID_KEY] = write_id
            payload[GENERATION_KEY] = int(generation)
            payload[FILE_HASHES_KEY] = self.compute_file_hashes()
            self._write_meta(payload)

    def local_generation(self) -> tuple[int, str]:
        """Generation locale et write_id. (0, "") quand rien n'a ete jalonne.

        Leve MetaUnavailableError si meta.json existe mais est illisible :
        confondre ce cas avec l'absence ferait passer une copie inconnue pour
        une installation neuve, donc pour une copie fraiche.
        """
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

    def _log_activity_locked(
        self,
        rows_path: Path,
        user_name: str,
        action: str,
        entity_type: str,
        entity_id: str,
        details: str,
    ) -> None:
        rows = self._read_csv(rows_path)
        rows.append(
            {
                "activity_id": self._new_id("ACT"),
                "timestamp": now_iso(),
                "user_name": user_name,
                "action": action,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "details": details,
            }
        )
        rows.sort(key=lambda item: item.get("timestamp", ""), reverse=True)
        self._write_csv(rows_path, ACTIVITY_FIELDS, rows[:4000])

    def _new_id(self, prefix: str) -> str:
        return f"{prefix}-{uuid.uuid4().hex[:8].upper()}"
