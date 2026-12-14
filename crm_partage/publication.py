"""Consolidation Excel sur le poste désigné, après enregistrement dans le journal partagé."""
from __future__ import annotations

from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading

from . import store


EXCEL_TABLES = {"societes": "TSocietes", "contacts": "TContacts",
                "interactions": "TInteractions", "actions": "TActions"}


def _settings():
    return Path(os.environ["LOCALAPPDATA"]) / "NSoftProjectManager" / "publication-crm.json"


def _path(workbook):
    return os.path.normcase(os.path.realpath(workbook))


def activer_publication(workbook):
    """Configuration explicite du seul poste qui écrit la projection au format Excel."""
    workbook = Path(workbook).resolve(strict=True)
    registry = store.initialize_registry(workbook)
    target = _settings()
    target.parent.mkdir(exist_ok=True, parents=True)
    payload = {"workbook": _path(workbook), "registry_id": registry}
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False, mode="w", encoding="utf-8") as temp:
        name = Path(temp.name)
        json.dump(payload, temp)
    try:
        os.replace(name, target)
    finally:
        name.unlink(missing_ok=True)
    return registry


def _plan(workbook, snapshot, state):
    base, headers, marked, _ = store._base(workbook, snapshot)
    events = sorted(set(state["applied"]) - marked)
    if not events:
        return None
    updates = []
    for table, (sheet, _, key, _) in store.TABLES.items():
        for rid, updated in state[table].items():
            previous = base[table].get(rid, {})
            fields = [{"column": i, "value": updated.get(field, ""), "dateField": field in store.DATES}
                      for i, field in enumerate(headers[table], 1)
                      if updated.get(field, "") != previous.get(field, "")]
            if fields:
                updates.append({"sheet": sheet, "tableName": EXCEL_TABLES[table], "id": rid,
                                "newRow": not previous, "fields": fields})
    return {"events": events, "updates": updates, "registry": state["registry_id"]}


def _powershell(*args):
    engine = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    script = Path(__file__).with_name("materialiser.ps1")
    r = subprocess.run([str(engine), "-NoProfile", "-NonInteractive", "-STA", "-ExecutionPolicy", "Bypass",
                        "-File", str(script), *map(str, args)], capture_output=True, timeout=120,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode:
        detail = r.stderr.decode("utf-8", errors="replace").strip() or r.stdout.decode("utf-8", errors="replace").strip()
        raise RuntimeError(detail[:550] or "La mise à jour du classeur Excel sera réessayée.")


def publier(workbook, registry):
    """Vérifie l'image de départ, les valeurs de l'image Excel candidate et la mise en place atomique."""
    workbook = Path(workbook)
    snapshot = workbook.read_bytes()
    state = store.load_state(workbook, snapshot_bytes=snapshot)
    if state["registry_id"] != registry or not registry:
        raise ValueError("Le classeur et le journal doivent appartenir au CRM configuré sur ce poste.")
    if set(state["applied"]) == set(state["materialized"]):
        return 0
    if (workbook.parent / ("~$" + workbook.name)).exists():
        raise PermissionError("Le classeur attend la fermeture d’Excel.")
    plan = _plan(workbook, snapshot, state)
    with tempfile.TemporaryDirectory(prefix="nsoft-crm-") as tmp:
        candidate = Path(tmp) / "candidat.xlsx"
        payload = Path(tmp) / "edition.json"
        candidate.write_bytes(snapshot)
        payload.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        _powershell("-Candidate", candidate, "-Payload", payload)
        rebuilt, _, marked, marker = store._base(candidate, None)
        if marker != registry or marked != set(state["applied"]) or any(
                rebuilt[table] != state[table] for table in store.TABLES):
            raise ValueError("Le contrôle de la copie Excel a échoué. Les saisies restent dans le journal.")
        _powershell("-Candidate", candidate, "-Target", workbook, "-ExpectedHash", sha256(snapshot).hexdigest())
    return len(plan["events"])


def demarrer_publication(parent, workbook):
    """Renvoie un rappel non bloquant pour Tk. Le journal reste utilisable sans Excel sur les autres postes."""
    root = parent._root()
    path = _path(workbook)
    callbacks = root.__dict__.setdefault("_crm_publications", {})
    if path in callbacks:
        return callbacks[path]
    try:
        config = json.loads(_settings().read_text(encoding="utf-8-sig"))
        enabled = config["workbook"] == path and bool(config["registry_id"])
    except (OSError, ValueError, KeyError, TypeError):
        enabled = False
    lock = threading.Lock()

    def run():
        try:
            publier(workbook, config["registry_id"])
            pulse.message = "Classeur vérifié à " + datetime.now().strftime("%H:%M")
        except Exception as exc:
            pulse.message = "Consolidation Excel en attente · " + str(exc).splitlines()[0][:180]
        finally:
            lock.release()

    def pulse():
        if enabled and lock.acquire(blocking=False):
            threading.Thread(target=run, name="crm-publication", daemon=True).start()

    def tick():
        pulse()
        root.after(60000, tick)

    pulse.message = ""
    callbacks[path] = pulse
    if enabled:
        root.after(750, tick)
    return pulse
