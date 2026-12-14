"""Registre CRM local et journal immuable synchronisé par Proton Drive.

Chaque lot validé est publié dans son propre fichier. Les identifiants de ses
parents indiquent quelles versions étaient visibles lors de la saisie. Le
classeur reste le point de départ et conserve les événements déjà consolidés.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from heapq import heappop, heappush
from io import BytesIO
import json
import os
from pathlib import Path
import re
import tempfile
from uuid import UUID, uuid4
from zipfile import BadZipFile

from openpyxl import load_workbook


TABLES = {
    "societes": ("Sociétés", "SOC", "ID société", "Société"),
    "contacts": ("Contacts", "CT", "ID contact", "Nom usuel"),
    "interactions": ("Interactions", "INT", "ID interaction", "Objet"),
    "actions": ("Actions", "ACT", "ID action", "Action"),
}
HEADERS = {
    "societes": ("ID société", "Société", "Relation", "Secteur", "Site web", "Adresse",
                 "Code postal", "Ville", "Pays", "Responsable NSOFT", "Contexte commercial",
                 "Source", "Vérifié le"),
    "contacts": ("ID contact", "Nom usuel", "ID société", "Fonction", "Service", "Rôle commercial",
                 "Courriel pro", "Téléphone pro", "Canal préféré", "Responsable NSOFT", "Contexte",
                 "Source", "Vérifié le"),
    "interactions": ("ID interaction", "Date", "Canal", "Sens", "ID société", "ID contact",
                     "Autres participants", "Interlocuteur NSOFT", "Affaire", "Objet", "Compte rendu",
                     "Décisions", "Engagements", "Suite prévue", "Source"),
    "actions": ("ID action", "Action", "Responsable", "Échéance", "Statut", "Priorité", "ID société",
                "ID contact", "ID interaction", "Affaire", "Résultat", "Clôturée le", "Source"),
}
CHANNELS = ("Courriel", "Téléphone", "WhatsApp", "Visioconférence", "Réunion", "Salon", "Courrier", "Autre")
CHOICES = {
    "Relation": ("Interne", "Client confirmé", "Client historique à confirmer", "Prospect", "À qualifier",
                 "Partenaire", "Ancien client", "Autre"),
    "Statut": ("À faire", "En cours", "En attente", "Terminée", "Annulée"),
    "Priorité": ("Haute", "Normale", "Basse"),
    "Canal préféré": CHANNELS,
    "Canal": (*CHANNELS, "Document"),
    "Sens": ("Entrant", "Sortant", "Bilatéral", "Interne", "Émission"),
}
DATES = {"Vérifié le", "Date", "Échéance", "Clôturée le"}
LINKS = {"ID société": "societes", "ID contact": "contacts", "ID interaction": "interactions"}
CHECKPOINT = "_NSOFT_JOURNAL"
JOURNAL = "Journal_CRM"
MARKER = "registre.id"
_FORBIDDEN = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def new_id(table: str) -> str:
    """Un identifiant indépendant de toute séquence locale, compatible avec le CRM Excel."""
    return f"{TABLES[table][1]}-{uuid4().int:039d}"


def _uuid(value: str) -> str:
    if not isinstance(value, str):
        raise ValueError("Identifiant d’événement ou de registre incorrect.")
    try:
        return str(UUID(value))
    except ValueError:
        raise ValueError("Identifiant d’événement ou de registre incorrect.") from None


def _publish(destination: Path, payload: bytes) -> None:
    """Le lecteur ne voit que la version complète. Ne jamais remplacer un événement."""
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, delete=False, prefix=".saisie-", suffix=".tmp") as f:
            tmp = Path(f.name)
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        if os.name == "nt":
            os.rename(tmp, destination)  # FileExistsError si une autre instance a publié en premier.
        else:
            os.link(tmp, destination)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def _base(workbook: Path, snapshot_bytes: bytes | None):
    state = {table: {} for table in TABLES}
    headers = {}
    marked = set()
    checkpoint_registry = None
    try:
        book = load_workbook(BytesIO(snapshot_bytes) if snapshot_bytes is not None else workbook,
                             read_only=True, data_only=True, keep_links=False)
    except BadZipFile:
        raise ValueError("Le classeur est incomplet ou illisible. Attendre sa synchronisation.") from None
    try:
        for table, (sheet, _, key, _) in TABLES.items():
            if sheet not in book.sheetnames:
                raise ValueError(f"Onglet {sheet} manquant dans le classeur CRM.")
            rows = book[sheet].iter_rows(min_row=5, values_only=True)
            names = tuple(next(rows, ()))
            names = names[:max((i+1 for i, v in enumerate(names) if v), default=0)]
            if (not names or names[0] != key or len(set(names)) != len(names)
                    or not all(isinstance(name, str) and name for name in names)
                    or not set(HEADERS[table]).issubset(names)):
                raise ValueError(f"Colonnes de l’onglet {sheet} incompatibles avec le CRM.")
            headers[table] = list(names)
            for n, cells in enumerate(rows, 6):
                row = {}
                for name, value in zip(names, cells):
                    if value is None or value == "":
                        continue
                    if isinstance(value, (date, datetime)):
                        value = value.date() if isinstance(value, datetime) and name in DATES else value
                        value = value.isoformat()
                    row[name] = str(value)
                if not row:
                    continue
                rid = row.get(key, "")
                if not rid.strip() or rid in state[table]:
                    raise ValueError(f"{sheet} ligne {n} : identifiant manquant ou en double.")
                state[table][rid] = row
        if CHECKPOINT in book.sheetnames:
            rows = book[CHECKPOINT].iter_rows(max_col=2, values_only=True)
            first = next(rows, ())
            if not first or first[0] != "event_id":
                raise ValueError("La feuille de consolidation du journal est illisible.")
            for n, (identifier, registry) in enumerate(rows, 2):
                if n == 2 and first[1] == "registry_id" and registry:
                    checkpoint_registry = _uuid(registry)
                if identifier:
                    marked.add(_uuid(identifier))
    finally:
        book.close()
    return state, headers, marked, checkpoint_registry


def initialize_registry(workbook: Path, registry_id: str | None = None) -> str:
    """À exécuter sur le dossier maître lors du déploiement, avant sa synchronisation."""
    workbook = Path(workbook)
    _, _, _, checkpoint_id = _base(workbook, None)
    if registry_id is not None:
        registry_id = _uuid(registry_id)
        if checkpoint_id and registry_id != checkpoint_id:
            raise ValueError("Ce classeur appartient déjà à un autre registre.")
    folder = workbook.parent / JOURNAL
    folder.mkdir(exist_ok=True)
    marker = folder / MARKER
    if not marker.exists():
        if any(folder.glob("*.json")) and not checkpoint_id and not registry_id:
            raise ValueError("Le journal existe déjà. Récupérer son fichier registre.id depuis Proton Drive.")
        reg = _uuid(registry_id) if registry_id else checkpoint_id or str(uuid4())
        try:
            _publish(marker, (reg + "\n").encode("ascii"))
        except FileExistsError:
            pass
    reg = _uuid(marker.read_text(encoding="ascii").strip())
    if (registry_id and reg != _uuid(registry_id)) or (checkpoint_id and reg != checkpoint_id):
        raise ValueError("Ce classeur et ce marqueur appartiennent à deux registres différents.")
    return reg


def _text(value, field: str, *, typed: bool = True) -> str:
    if not isinstance(value, str) or len(value) > 32767 or _FORBIDDEN.search(value):
        raise ValueError(f"Valeur de texte invalide pour « {field} ».")
    if typed and value:
        if field in DATES:
            try:
                ok = len(value) == 10 and date.fromisoformat(value).year >= 1901
            except ValueError:
                ok = False
            if not ok:
                raise ValueError(f"Date attendue au format AAAA-MM-JJ pour « {field} ».")
        if field in CHOICES and value not in CHOICES[field]:
            raise ValueError(f"Valeur inconnue pour « {field} » : {value}.")
    return value


def _validate_changes(changes, headers):
    if not isinstance(changes, list):
        raise ValueError("La saisie doit contenir une liste de modifications.")
    seen = set()
    for change in changes:
        if not isinstance(change, dict) or set(change) != {"table", "id", "values", "before"}:
            raise ValueError("Une modification du journal est mal formée.")
        table = change["table"]
        rid = change["id"]
        if not isinstance(table, str) or table not in TABLES or not isinstance(rid, str):
            raise ValueError("Registre ou identifiant de fiche inconnu.")
        if not re.fullmatch(TABLES[table][1] + r"-[0-9]{4,80}", rid):
            raise ValueError(f"Identifiant de fiche incorrect dans {table} : {rid}.")
        key = table, rid
        if key in seen:
            raise ValueError(f"La fiche {rid} figure plusieurs fois dans le même lot.")
        seen.add(key)
        values, before = change["values"], change["before"]
        if not isinstance(values, dict) or not values or not isinstance(before, dict) or not set(before) <= set(values):
            raise ValueError(f"Champs à enregistrer ou valeurs précédentes invalides pour {rid}.")
        for field, value in values.items():
            if field not in headers[table] or field == TABLES[table][2]:
                raise ValueError(f"Colonne inconnue ou identifiant non modifiable : {rid}, {field}.")
            _text(value, field)
        for field, value in before.items():
            _text(value, field, typed=False)


def _merge(state, changes):
    """Valide les références et les préconditions de tout le lot avant de l’appliquer."""
    staged = {}
    changed_associations = set()
    for change in changes:
        table, rid = change["table"], change["id"]
        values, before = change["values"], change["before"]
        current = state[table].get(rid)
        if current is None and before:
            raise ValueError(f"{rid} : la fiche à modifier est absente.")
        if current is not None:
            for field, new in values.items():
                previous = current.get(field, "")
                if previous != new and (field not in before or previous != before[field]):
                    raise ValueError(f"{rid} · {field} : valeur affichée « {previous} », "
                                     f"valeur demandée « {new} ». Vérifier les deux versions.")
        candidate = dict(current or {TABLES[table][2]: rid})
        for field, value in values.items():
            if value:
                candidate[field] = value
            else:
                candidate.pop(field, None)
            if field in LINKS and current is not None and current.get(field, "") != value:
                changed_associations.add(rid)
        if not candidate.get(TABLES[table][3], "").strip():
            raise ValueError(f"{rid} : le champ « {TABLES[table][3]} » est obligatoire.")
        staged[table, rid] = candidate

    def validate(table, rid, row):
        for field, linked in LINKS.items():
            target = row.get(field)
            if field == TABLES[table][2] or not target:
                continue
            parent = staged.get((linked, target), state[linked].get(target))
            if parent is None:
                raise ValueError(f"{rid} : le lien {field} vers {target} est introuvable.")
            for col in ("ID société", "ID contact"):
                if col != field and parent.get(col) and row.get(col) and parent[col] != row[col]:
                    raise ValueError(f"{rid} : les rattachements {field} et {col} sont incompatibles.")

    for (table, rid), candidate in staged.items():
        validate(table, rid, candidate)
    if changed_associations:
        for table in ("contacts", "interactions", "actions"):
            for rid, row in state[table].items():
                if (table, rid) not in staged and any(row.get(field) in changed_associations for field in LINKS):
                    validate(table, rid, row)
    for (table, rid), candidate in staged.items():
        state[table][rid] = candidate


def _problem(identifier, message, event=None):
    return {"event_id": identifier, "message": message, "author": (event or {}).get("author", ""),
            "changes": (event or {}).get("changes", [])}


def _array_ids(value, label):
    if not isinstance(value, list):
        raise ValueError(f"Champ {label} invalide.")
    items = [_uuid(v) for v in value]
    if items != sorted(set(items)):
        raise ValueError(f"Identifiants non normalisés dans {label}.")
    return items


def _read_event(path, registry, workbook_name, headers):
    if not registry:
        raise ValueError("Le registre est indisponible. Vérifier le marqueur registre.id.")
    event = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(event, dict) or event.get("version") != 1:
        raise ValueError("Format d’événement inconnu.")
    if event.get("registry_id") != registry or event.get("workbook") != workbook_name:
        raise ValueError("Cet événement appartient à un autre registre ou classeur.")
    identifier = _uuid(event.get("id"))
    if identifier != path.stem:
        raise ValueError("Copie de conflit ou fichier renommé : identifiant différent du nom du fichier.")
    if not _text(event.get("author"), "auteur").strip():
        raise ValueError("Auteur de l’événement manquant.")
    datetime.fromisoformat(event.get("created_at", ""))
    parents = _array_ids(event.get("parents"), "parents")
    resolves = _array_ids(event.get("resolves", []), "résolutions")
    if identifier in parents or identifier in resolves:
        raise ValueError("Un événement ne peut dépendre de lui-même.")
    _validate_changes(event.get("changes"), headers)
    if not event["changes"] and not resolves:
        raise ValueError("Événement vide.")
    return event


def load_state(workbook: Path, *, snapshot_bytes: bytes | None = None) -> dict:
    """Lit un instantané métier et y applique les lots valides, sans écriture sur disque."""
    workbook = Path(workbook)
    state, headers, marked, checkpoint_id = _base(workbook, snapshot_bytes)
    folder = workbook.parent / JOURNAL
    marker = folder / MARKER
    conflicts, pending = {}, {}
    try:
        registry = _uuid(marker.read_text(encoding="ascii").strip())
        if checkpoint_id and checkpoint_id != registry:
            raise ValueError("Le classeur consolidé et le dossier du journal appartiennent à deux registres différents.")
    except FileNotFoundError:
        registry = None
    except (OSError, ValueError) as err:
        registry = None
        conflicts[MARKER] = _problem(MARKER, str(err))
    events = {}
    try:
        paths = sorted(folder.iterdir())
    except FileNotFoundError:
        paths = []
    except OSError as err:
        paths = []
        registry = None
        conflicts[JOURNAL] = _problem(JOURNAL, f"Lecture du journal impossible : {err}")
    for path in paths:
        if path.suffix.lower() == ".id" and path.name.casefold() != MARKER:
            conflicts[path.name] = _problem(path.name, "Une copie du marqueur de registre doit être vérifiée.")
        if path.suffix.lower() != ".json":
            continue
        try:
            event = _read_event(path, registry, workbook.name.casefold(), headers)
            events[event["id"]] = event
        except (OSError, ValueError, TypeError) as err:
            conflicts[path.name] = _problem(path.name, f"{path.name} : {err}")

    done = set(marked)
    applied = set(marked)
    heads = set(marked)
    waiting, children = {}, {}
    ready = []
    for identifier, event in events.items():
        if identifier in done:
            continue
        parents = set(event["parents"]) - marked
        waiting[identifier] = len(parents)
        if not parents:
            heappush(ready, identifier)
        for parent in parents:
            children.setdefault(parent, []).append(identifier)
    stored_parents = {p for i in marked if i in events for p in events[i]["parents"]}
    heads.difference_update(stored_parents)
    while ready:
        identifier = heappop(ready)
        event = events[identifier]
        done.add(identifier)
        heads.difference_update(event["parents"])
        heads.add(identifier)
        try:
            resolutions = set(event.get("resolves", []))
            if not resolutions.issubset(set(conflicts) | applied):
                raise ValueError("L’événement à arbitrer est absent de l’état consulté.")
            _merge(state, event["changes"])
            applied.add(identifier)
            for resolved in resolutions:
                conflicts.pop(resolved, None)
                applied.add(resolved)
        except ValueError as err:
            conflicts[identifier] = _problem(identifier, str(err), event)
        for child in children.get(identifier, []):
            waiting[child] -= 1
            if waiting[child] == 0:
                heappush(ready, child)
    for identifier in sorted(set(events) - done):
        event = events[identifier]
        pending[identifier] = _problem(identifier, "En attente d’un événement antérieur ou d’une synchronisation complète.", event)
    state.update(headers=headers, registry_id=registry, heads=sorted(heads), applied=sorted(applied),
                 materialized=sorted(marked), conflicts=list(conflicts.values()), pending=list(pending.values()))
    return state


def submit(workbook: Path, changes: list, author: str, event_id: str | None = None, *,
           resolves=(), expected_registry: str | None = None) -> str:
    """Dépose un lot atomique. Réutiliser event_id pour une nouvelle tentative du même lot."""
    workbook = Path(workbook)
    identifier = _uuid(event_id) if event_id is not None else str(uuid4())
    if not _text(author, "auteur").strip():
        raise ValueError("Indiquer le nom de la personne qui effectue la saisie.")
    acknowledgments = sorted({_uuid(i) for i in resolves})
    state = load_state(workbook)
    if not state["registry_id"]:
        raise ValueError("Le marqueur Journal_CRM/registre.id est absent ou incohérent. "
                         "Vérifier le dossier partagé et la synchronisation Proton Drive.")
    if expected_registry and expected_registry != state["registry_id"]:
        raise ValueError("Le registre partagé a changé depuis l’ouverture de la fiche.")
    _validate_changes(changes, state["headers"])
    if not changes and not acknowledgments:
        raise ValueError("Aucune modification à enregistrer.")
    dest = workbook.parent / JOURNAL / f"{identifier}.json"
    event = {"version": 1, "registry_id": state["registry_id"], "workbook": workbook.name.casefold(),
             "id": identifier, "author": author.strip(), "created_at": datetime.now(timezone.utc).isoformat(),
             "parents": state["heads"], "changes": changes, "resolves": acknowledgments}

    def same_submission():
        other = _read_event(dest, state["registry_id"], workbook.name.casefold(), state["headers"])
        if any(other.get(k) != event[k] for k in ("author", "changes", "resolves")):
            raise ValueError("Cet identifiant de saisie a déjà servi à un autre lot.")
        return identifier

    if dest.exists():
        return same_submission()
    if identifier in state["applied"]:
        raise ValueError("Cette saisie est déjà consolidée. Attendre la synchronisation de son journal détaillé.")
    conflicts = {p["event_id"] for p in state["conflicts"]}
    if not set(acknowledgments).issubset(conflicts):
        raise ValueError("Ce conflit a déjà été traité ou n’est plus visible. Actualiser le CRM.")
    _merge(state, changes)
    try:
        _publish(dest, json.dumps(event, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8"))
    except FileExistsError:
        return same_submission()
    return identifier
