# Dates par defaut, collaborateurs multiples et verrou d'edition - Plan d'implementation

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Pre-remplir la date de debut a aujourd'hui, permettre plusieurs responsables par projet et plusieurs assignes par tache, et proteger l'edition concurrente par un verrou partage consultatif double d'un controle optimiste.

**Architecture:** Les identifiants multiples sont stockes dans les colonnes existantes `owner_id` et `assignee_id` sous forme de liste separee par des virgules, comme `dependency_task_ids` deja aujourd'hui, donc sans migration des `CSV`. Le verrou vit dans un nouveau module `editlock.py` qui ecrit un fichier `edition.lock` dans le dossier partage ; `app.py` le prend automatiquement a l'ouverture de chaque formulaire, le libere a la fermeture, et offre un bouton manuel. Un controle `expected_updated_at` dans `CsvRepository` sert de filet de securite contre la latence de synchronisation `Proton Drive`.

**Tech Stack:** Python 3.11+, `tkinter` / `ttk`, `csv`, `json`, `msvcrt` (Windows), pas de dependance externe.

## Global Constraints

- Windows uniquement : `msvcrt` est deja une dependance dure de `storage.py`.
- Aucune dependance externe nouvelle. Bibliotheque standard seulement.
- Tout le texte affiche a l'utilisateur est en francais **sans accents**, comme le reste du code (`Termine`, `Echeance`, `Verrou d'edition`).
- Les dates sont saisies et affichees en `JJ/MM/YYYY`, stockees en `YYYY-MM-DD`.
- Les horodatages utilisent `now_iso()`, format `YYYY-MM-DD HH:MM:SS`.
- Aucune migration de fichier `CSV` : les colonnes existantes sont conservees telles quelles.
- Les tests sont des scripts a assertions lances directement par `python`, comme `smoke_test_ui.py`. Pas de `pytest` dans ce projet.
- Chaque tache se termine par un commit.

## Structure des fichiers

| Fichier | Responsabilite |
| --- | --- |
| `nsoft_project_manager/storage.py` | Persistance `CSV`, helpers d'identifiants multiples, detection de conflit d'ecriture |
| `nsoft_project_manager/editlock.py` | **Nouveau.** Etat et cycle de vie du verrou d'edition partage. Aucune dependance a `tkinter` |
| `nsoft_project_manager/app.py` | Interface : formulaires, affichages, filtres, bandeau et bouton de verrou, point d'entree d'edition |
| `smoke_test_core.py` | **Nouveau.** Tests sans `tkinter` : helpers, conflits, verrou |
| `smoke_test_ui.py` | Tests d'interface existants, etendus |
| `README.md` | Documentation du verrou et de sa limite |

`editlock.py` est volontairement separe : `app.py` fait deja 2772 lignes, et la logique du verrou doit etre testable sans ouvrir de fenetre.

---

### Task 1: Helpers d'identifiants multiples et detection de conflit

**Files:**
- Modify: `nsoft_project_manager/storage.py`
- Test: `smoke_test_core.py` (creation)

**Interfaces:**
- Consumes: rien.
- Produces:
  - `split_ids(raw: str) -> list[str]`
  - `join_ids(ids: Iterable[str]) -> str`
  - `parse_timestamp(raw: str) -> datetime | None`
  - `class ConflictError(Exception)`
  - `CsvRepository.upsert_project(payload, user_name, expected_updated_at: str | None = None) -> dict`
  - `CsvRepository.upsert_task(payload, user_name, expected_updated_at: str | None = None) -> dict`
  - `CsvRepository.upsert_employee(payload, user_name, expected_updated_at: str | None = None) -> dict`
  - `CsvRepository.upsert_event(payload, user_name, expected_updated_at: str | None = None) -> dict`
  - `CsvRepository.read_updated_at(entity_type: str, entity_id: str) -> str | None` avec `entity_type` dans `{"project", "task", "employee", "event"}`

- [ ] **Step 1: Ecrire le test qui echoue**

Creer `smoke_test_core.py` :

```python
from __future__ import annotations

import tempfile
from datetime import datetime

from nsoft_project_manager.storage import (
    ConflictError,
    CsvRepository,
    join_ids,
    parse_timestamp,
    split_ids,
)


def test_split_and_join_ids() -> None:
    assert split_ids("") == []
    assert split_ids("   ") == []
    assert split_ids("EMP-1") == ["EMP-1"]
    assert split_ids(" EMP-1 , EMP-2 ,, ") == ["EMP-1", "EMP-2"]
    assert join_ids([]) == ""
    assert join_ids(["EMP-1", "EMP-2"]) == "EMP-1,EMP-2"
    assert join_ids([" EMP-1 ", "EMP-1", "", "EMP-2"]) == "EMP-1,EMP-2"


def test_parse_timestamp() -> None:
    assert parse_timestamp("") is None
    assert parse_timestamp("pas une date") is None
    assert parse_timestamp("2026-07-30 14:32:10") == datetime(2026, 7, 30, 14, 32, 10)
    assert parse_timestamp("2026-07-30 14:32") == datetime(2026, 7, 30, 14, 32)


def test_conflict_detection() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_core_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()

        project = repository.upsert_project({"name": "Projet A"}, "Marie")
        current_stamp = repository.read_updated_at("project", project["project_id"])
        assert current_stamp == project["updated_at"]

        updated = repository.upsert_project(
            {"project_id": project["project_id"], "name": "Projet A2"},
            "Marie",
            expected_updated_at=current_stamp,
        )
        assert updated["name"] == "Projet A2"

        # Horodatage volontairement perime: now_iso a la seconde pres, comparer deux
        # ecritures consecutives rendrait le test intermittent.
        try:
            repository.upsert_project(
                {"project_id": project["project_id"], "name": "Projet A3"},
                "Luc",
                expected_updated_at="2020-01-01 00:00:00",
            )
        except ConflictError:
            pass
        else:
            raise AssertionError("ConflictError attendue sur un updated_at perime")

        rows = repository.list_projects()
        assert len(rows) == 1
        assert rows[0]["name"] == "Projet A2"

        assert repository.read_updated_at("project", project["project_id"]) == updated["updated_at"]
        assert repository.read_updated_at("project", "PRJ-INCONNU") is None


def test_creation_ignores_expected_updated_at() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_core_") as folder:
        repository = CsvRepository(folder)
        repository.initialize()
        created = repository.upsert_task(
            {"title": "Petit boulot", "project_id": "PRJ-1"},
            "Marie",
            expected_updated_at="2020-01-01 00:00:00",
        )
        assert created["task_id"]


def run() -> None:
    test_split_and_join_ids()
    test_parse_timestamp()
    test_conflict_detection()
    test_creation_ignores_expected_updated_at()


if __name__ == "__main__":
    run()
    print("Core smoke test: OK")
```

- [ ] **Step 2: Lancer le test pour verifier qu'il echoue**

Run: `python smoke_test_core.py`
Expected: FAIL avec `ImportError: cannot import name 'ConflictError' from 'nsoft_project_manager.storage'`

- [ ] **Step 3: Ajouter les helpers dans `storage.py`**

Apres `format_datetime_display` (ligne 141), ajouter :

```python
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


class ConflictError(Exception):
    """Levee quand la fiche a ete modifiee par un autre poste entre-temps."""
```

- [ ] **Step 4: Ajouter le controle de conflit aux quatre `upsert_*`**

Dans chaque methode, juste apres la ligne `existing = next(...)` et **avant** `timestamp = now_iso()`, inserer :

```python
            self._ensure_no_conflict(existing, expected_updated_at)
```

et changer les signatures :

```python
    def upsert_project(self, payload: dict, user_name: str, expected_updated_at: str | None = None) -> dict:
    def upsert_task(self, payload: dict, user_name: str, expected_updated_at: str | None = None) -> dict:
    def upsert_employee(self, payload: dict, user_name: str, expected_updated_at: str | None = None) -> dict:
    def upsert_event(self, payload: dict, user_name: str, expected_updated_at: str | None = None) -> dict:
```

Ajouter les deux methodes avant `_log_activity_locked` :

```python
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
```

Le controle est bien place **a l'interieur** du bloc `with self.locked():`, apres la relecture du fichier : c'est le seul endroit ou la comparaison est fiable.

- [ ] **Step 5: Rendre `dashboard_metrics` compatible avec les assignes multiples**

Dans `dashboard_metrics`, remplacer les lignes 545 et 551 :

```python
            assignee_name = employee_lookup.get(task.get("assignee_id", ""), "")
```
par
```python
            assignee_names = [
                employee_lookup.get(item, "")
                for item in split_ids(task.get("assignee_id", ""))
            ]
```
et
```python
            if status != "Termine" and assignee_name and assignee_name == current_user_name:
```
par
```python
            if status != "Termine" and current_user_name in assignee_names:
```

- [ ] **Step 6: Lancer les tests**

Run: `python smoke_test_core.py`
Expected: `Core smoke test: OK`

Run: `python smoke_test_ui.py`
Expected: `UI smoke test: OK` (non-regression, aucun appel existant ne passe `expected_updated_at`)

- [ ] **Step 7: Commit**

```bash
git add nsoft_project_manager/storage.py smoke_test_core.py
git commit -m "Ajouter les helpers d'identifiants multiples et la detection de conflit"
```

---

### Task 2: Date de debut pre-remplie a aujourd'hui

**Files:**
- Modify: `nsoft_project_manager/app.py:2558-2589` (`_show_project_dialog`), `nsoft_project_manager/app.py:2591-2667` (`_show_task_dialog`), `nsoft_project_manager/app.py:1772-1780` (`add_milestone`)
- Test: `smoke_test_ui.py`

**Interfaces:**
- Consumes: rien de la Task 1.
- Produces: `_show_project_dialog(initial: dict | None = None, is_new: bool = False)` et `_show_task_dialog(initial: dict | None = None, is_new: bool = False)`.

- [ ] **Step 1: Ecrire le test qui echoue**

Dans `smoke_test_ui.py`, ajouter cette fonction au niveau module, apres `descendants`.

Elle localise le champ par son libelle : `RecordDialog._build` cree, pour chaque ligne du
formulaire, le `ttk.Label` puis le cadre contenant le widget. `descendants` etant un parcours
en profondeur, le premier `TEntry` rencontre apres le libelle est bien le champ cherche.

```python
def read_dialog_entry(root, opener, label_text):
    """Ouvre un formulaire, lit la valeur de l'Entry portant ce libelle, puis annule."""
    captured = {}

    def inspect():
        dialog_window = next(
            child for child in root.winfo_children() if isinstance(child, tk.Toplevel)
        )
        widgets = list(descendants(dialog_window))
        label_index = next(
            index
            for index, child in enumerate(widgets)
            if child.winfo_class() == "TLabel" and child.cget("text") == label_text
        )
        entry = next(
            child
            for child in widgets[label_index:]
            if child.winfo_class() == "TEntry"
        )
        captured["value"] = entry.get()
        cancel_button = next(
            child
            for child in widgets
            if child.winfo_class() == "TButton" and child.cget("text") == "Annuler"
        )
        cancel_button.invoke()

    root.after(50, inspect)
    opener()
    return captured.get("value")
```

Puis, dans `run()`, juste avant `root.destroy()` :

```python
        today_display = date.today().strftime("%d/%m/%Y")
        assert read_dialog_entry(root, app.add_project, "Date de debut") == today_display
        assert read_dialog_entry(root, app.add_task, "Date de debut") == today_display
        assert read_dialog_entry(root, app.add_milestone, "Date de debut") == today_display

        existing_task = next(item for item in app.tasks if item.get("title") == "Preparation 1")
        app.tasks_tree.tree.selection_set(existing_task["task_id"])
        expected_start = format_date_display(existing_task["start_date"])
        assert read_dialog_entry(root, app.edit_task, "Date de debut") == expected_start
```

Ajouter en tete de `smoke_test_ui.py` :

```python
from nsoft_project_manager.storage import format_date_display
```

- [ ] **Step 2: Lancer le test pour verifier qu'il echoue**

Run: `python smoke_test_ui.py`
Expected: FAIL sur `assert read_dialog_entry(root, app.add_project, "Date de debut") == today_display`, la valeur lue etant la chaine vide.

- [ ] **Step 3: Pre-remplir la date dans les deux formulaires**

Dans `_show_project_dialog`, remplacer :

```python
        initial_values = {
            "status": "A faire",
            "progress": "0",
            **(initial or {}),
        }
```
par
```python
        initial_values = {
            "status": "A faire",
            "progress": "0",
            "start_date": date.today().strftime("%Y-%m-%d"),
            **(initial or {}),
        }
```

Dans `_show_task_dialog`, remplacer :

```python
        initial_values = {
            "project_id": default_project_id or project_choices[0][0],
            "task_type": "Tache",
            "status": "A faire",
            "priority": "Normale",
            "progress": "0",
            **(initial or {}),
        }
```
par
```python
        initial_values = {
            "project_id": default_project_id or project_choices[0][0],
            "task_type": "Tache",
            "status": "A faire",
            "priority": "Normale",
            "progress": "0",
            "start_date": date.today().strftime("%Y-%m-%d"),
            **(initial or {}),
        }
```

La fusion `**(initial or {})` passe apres, donc une fiche existante conserve sa valeur enregistree, y compris une date de debut vide : les lignes `CSV` contiennent toujours la cle `start_date`.

- [ ] **Step 4: Corriger le libelle du bouton pour les creations**

`add_milestone` passe `initial={"task_type": "Jalon"}`, ce qui rend `initial` non vide et fait afficher `Enregistrer les modifications` sur une creation. Ajouter un parametre explicite.

Signature de `_show_project_dialog` :
```python
    def _show_project_dialog(self, initial: dict | None = None, is_new: bool = False) -> dict | None:
```
et son appel a `RecordDialog` :
```python
            primary_text="Enregistrer le projet" if is_new else "Enregistrer les modifications",
```

Signature de `_show_task_dialog` :
```python
    def _show_task_dialog(self, initial: dict | None = None, is_new: bool = False) -> dict | None:
```
et son appel a `RecordDialog` :
```python
            primary_text="Enregistrer la tache" if is_new else "Enregistrer les modifications",
```

Mettre a jour les quatre appelants :

```python
        data = self._show_project_dialog(is_new=True)          # add_project
        data = self._show_project_dialog(project)              # edit_project, inchange
        data = self._show_task_dialog(is_new=True)             # add_task
        data = self._show_task_dialog(initial={"task_type": "Jalon"}, is_new=True)   # add_milestone
        data = self._show_task_dialog(task)                    # edit_task, inchange
```

- [ ] **Step 5: Lancer les tests**

Run: `python smoke_test_ui.py`
Expected: `UI smoke test: OK`

Run: `python smoke_test_core.py`
Expected: `Core smoke test: OK`

- [ ] **Step 6: Commit**

```bash
git add nsoft_project_manager/app.py smoke_test_ui.py
git commit -m "Pre-remplir la date de debut a aujourd'hui a la creation"
```

---

### Task 3: Plusieurs responsables par projet et plusieurs assignes par tache

**Files:**
- Modify: `nsoft_project_manager/app.py` (imports, helpers, formulaires, affichages, filtres)
- Test: `smoke_test_ui.py`

**Interfaces:**
- Consumes: `split_ids`, `join_ids` de la Task 1 ; `is_new` de la Task 2.
- Produces:
  - `ProjectManagerApp._employee_choices(selected_raw: str = "") -> list[tuple[str, str]]`
  - `ProjectManagerApp._people_names(raw: str, limit: int | None = None) -> str`
  - `ProjectManagerApp._person_matches(raw: str, target_name: str) -> bool`

- [ ] **Step 1: Ecrire le test qui echoue**

Dans `smoke_test_ui.py`, ajouter un second collaborateur juste apres la creation de `Camille` :

```python
        second_employee = repository.upsert_employee(
            {"name": "Leo", "role": "Developpeur", "active": "Oui"},
            "Test",
        )
        retired_employee = repository.upsert_employee(
            {"name": "Zoe", "role": "Stagiaire", "active": "Non"},
            "Test",
        )
```

Dans la boucle de creation, remplacer la valeur `assignee_id` de `first_task` par les deux identifiants :

```python
                    "assignee_id": f"{employee['employee_id']},{second_employee['employee_id']}",
```

Et pour le projet :

```python
                    "owner_id": f"{employee['employee_id']},{second_employee['employee_id']}",
```

Puis, apres `app.refresh_all()` et `root.update_idletasks()`, ajouter :

```python
        first_task_row = next(item for item in app.tasks if item.get("title") == "Preparation 1")
        assert app._people_names(first_task_row["assignee_id"]) == "Camille, Leo"
        assert app._people_names(first_task_row["assignee_id"], limit=1) == "Camille +1"
        assert app._person_matches(first_task_row["assignee_id"], "Leo") is True
        assert app._person_matches(first_task_row["assignee_id"], "Zoe") is False

        assignee_column = app.tasks_tree.tree.set(first_task_row["task_id"], "assignee")
        assert assignee_column == "Camille, Leo"

        first_project_row = next(item for item in app.projects if item.get("name") == "Projet 01")
        owner_column = app.projects_tree.tree.set(first_project_row["project_id"], "owner")
        assert owner_column == "Camille, Leo"

        app.task_filter_assignee.set("Leo")
        app.refresh_tasks_tree()
        assert first_task_row["task_id"] in app.tasks_tree.tree.get_children()
        app.task_filter_assignee.set("Tous les collaborateurs")
        app.refresh_tasks_tree()

        choices = app._employee_choices(retired_employee["employee_id"])
        labels = [label for _, label in choices]
        assert "Zoe (inactif)" in labels
        assert "Zoe" not in labels
        assert [label for _, label in app._employee_choices()] == ["Camille", "Leo"]
```

- [ ] **Step 2: Lancer le test pour verifier qu'il echoue**

Run: `python smoke_test_ui.py`
Expected: FAIL avec `AttributeError: 'ProjectManagerApp' object has no attribute '_people_names'`

- [ ] **Step 3: Ajouter les trois helpers**

Dans `app.py`, completer l'import depuis `.storage` (ligne 12) avec `split_ids` :

```python
from .storage import (
    CsvRepository,
    EVENT_TYPES,
    PROJECT_STATUSES,
    TASK_TYPES,
    TASK_PRIORITIES,
    TASK_STATUSES,
    format_date_display,
    format_datetime_display,
    normalize_date_input,
    parse_date,
    split_ids,
)
```

Ajouter les trois methodes juste apres `_task_dependency_ids` (ligne 2234) :

```python
    def _employee_choices(self, selected_raw: str = "") -> list[tuple[str, str]]:
        """Collaborateurs actifs, plus ceux deja selectionnes meme s'ils sont inactifs.

        Sans cela, enregistrer une fiche retirerait silencieusement un collaborateur
        desactive apres coup.
        """
        selected = set(split_ids(selected_raw))
        choices = []
        for employee in sorted(self.employees, key=lambda item: item.get("name", "").lower()):
            employee_id = employee.get("employee_id", "")
            is_active = employee.get("active", "Oui") == "Oui"
            if not is_active and employee_id not in selected:
                continue
            label = employee.get("name", "")
            if not is_active:
                label += " (inactif)"
            choices.append((employee_id, label))
        return choices

    def _people_names(self, raw: str, limit: int | None = None) -> str:
        names = [
            self.employee_lookup.get(employee_id, {}).get("name", "")
            for employee_id in split_ids(raw)
        ]
        names = [name for name in names if name]
        if limit is not None and len(names) > limit:
            return f"{', '.join(names[:limit])} +{len(names) - limit}"
        return ", ".join(names)

    def _person_matches(self, raw: str, target_name: str) -> bool:
        return any(
            self.employee_lookup.get(employee_id, {}).get("name", "") == target_name
            for employee_id in split_ids(raw)
        )
```

- [ ] **Step 4: Passer les deux champs en `multiselect`**

Dans `_show_project_dialog`, remplacer la construction de `employee_choices` et la specification `owner_id` :

```python
        employee_choices = self._employee_choices((initial or {}).get("owner_id", ""))
```
```python
            {
                "name": "owner_id",
                "label": "Responsables",
                "type": "multiselect",
                "choices": employee_choices,
                "height": 5,
                "help": "Cliquez sur chaque responsable du projet. Plusieurs choix sont possibles sans utiliser Ctrl.",
            },
```

Dans `_show_task_dialog`, remplacer de meme :

```python
        employee_choices = self._employee_choices((initial or {}).get("assignee_id", ""))
```
```python
            {
                "name": "assignee_id",
                "label": "Assignes",
                "type": "multiselect",
                "choices": employee_choices,
                "height": 5,
                "help": "Cliquez sur chaque collaborateur affecte. Plusieurs choix sont possibles sans utiliser Ctrl.",
            },
```

Le widget `multiselect` de `forms.py` lit deja une valeur initiale separee par des virgules et renvoie une chaine separee par des virgules : aucun changement dans `forms.py`. Le choix `("", "Non assigne")` disparait : une selection vide signifie desormais non assigne.

`_show_event_dialog` garde son `combo` `employee_id` a un seul collaborateur : une indisponibilite concerne une personne, et `_validate_event_payload` en depend.

- [ ] **Step 5: Mettre a jour les affichages**

`app.py:928` dans `refresh_dashboard_tables`, supprimer la ligne `assignee = ...` et remplacer la valeur `assignee.get("name", "")` de `urgent_tree.insert` par :
```python
                    self._people_names(task.get("assignee_id", ""), limit=2),
```

`app.py:1035` dans `refresh_dashboard_tables`, supprimer la ligne `owner = ...` et remplacer `owner.get("name", "")` de `portfolio_tree.insert` par :
```python
                    self._people_names(project.get("owner_id", ""), limit=2),
```

`app.py:1058` dans `refresh_projects_tree`, supprimer la ligne `owner = ...` et remplacer `owner.get("name", "")` par :
```python
                    self._people_names(project.get("owner_id", "")),
```

`app.py:1135` dans `refresh_tasks_tree`, supprimer la ligne `assignee = ...` et remplacer `assignee.get("name", "")` par :
```python
                    self._people_names(task.get("assignee_id", "")),
```

`app.py:1252` dans `render_dashboard_gantt`, remplacer :
```python
                    "owner_name": self.employee_lookup.get(project.get("owner_id", ""), {}).get("name", ""),
```
par
```python
                    "owner_name": self._people_names(project.get("owner_id", ""), limit=2),
```

`app.py:1534` dans `render_timeline`, remplacer :
```python
                    f"{self.employee_lookup.get(project.get('owner_id', ''), {}).get('name', 'Sans responsable')}  |  "
```
par
```python
                    f"{self._people_names(project.get('owner_id', ''), limit=2) or 'Sans responsable'}  |  "
```

`app.py:1612` dans `render_timeline`, remplacer :
```python
                assignee = self.employee_lookup.get(task.get("assignee_id", ""), {}).get("name", "")
```
par
```python
                assignee = self._people_names(task.get("assignee_id", ""), limit=2)
```

- [ ] **Step 6: Mettre a jour les filtres et les en-tetes de colonnes**

`app.py:1111-1118` dans `refresh_tasks_tree`, remplacer le bloc de filtrage par collaborateur par :

```python
        if self.task_filter_assignee.get() != "Tous les collaborateurs":
            target_assignee = self.task_filter_assignee.get()
            filtered = [
                item
                for item in filtered
                if self._person_matches(item.get("assignee_id", ""), target_assignee)
            ]
```

`app.py:2448-2451` dans `_matches_timeline_filters`, remplacer par :

```python
        if self.timeline_assignee_filter.get() != "Tous les collaborateurs":
            if not self._person_matches(
                task.get("assignee_id", ""), self.timeline_assignee_filter.get()
            ):
                return False
```

En-tetes de colonnes, quatre definitions a modifier. Les identifiants de colonne (`owner`, `assignee`) ne changent pas, seuls le libelle et la largeur changent :

| Ligne | Avant | Apres |
| --- | --- | --- |
| 362, `_build_dashboard_tab`, table des taches urgentes | `("assignee", "Responsable", 130)` | `("assignee", "Responsables", 170)` |
| 395, `_build_dashboard_tab`, table du portefeuille | `("owner", "Responsable", 150)` | `("owner", "Responsables", 190)` |
| 428, `_build_projects_tab` | `("owner", "Responsable", 140)` | `("owner", "Responsables", 180)` |
| 484, `_build_tasks_tab` | `("assignee", "Assigne", 130)` | `("assignee", "Assignes", 170)` |

Le libelle du filtre de `_build_tasks_tab` (ligne 452) passe de `Assigne` a `Collaborateur`, car il filtre desormais sur l'appartenance a la liste et non sur une assignation unique :

```python
        ttk.Label(filters, text="Collaborateur").pack(side="left")
```

- [ ] **Step 7: Lancer les tests**

Run: `python smoke_test_ui.py`
Expected: `UI smoke test: OK`

Run: `python smoke_test_core.py`
Expected: `Core smoke test: OK`

- [ ] **Step 8: Verification manuelle**

Run: `python main.py`
Verifier : creer un projet avec deux responsables, creer une tache avec deux assignes, filtrer l'onglet `Taches` sur l'un des deux, ouvrir l'onglet `Planning` et verifier les libelles.

- [ ] **Step 9: Commit**

```bash
git add nsoft_project_manager/app.py smoke_test_ui.py
git commit -m "Permettre plusieurs responsables par projet et plusieurs assignes par tache"
```

---

### Task 4: Module `editlock.py`

**Files:**
- Create: `nsoft_project_manager/editlock.py`
- Test: `smoke_test_core.py`

**Interfaces:**
- Consumes: `FileLock`, `now_iso`, `parse_timestamp` de `storage.py`.
- Produces:
  - `LOCK_FILE_NAME = "edition.lock"`, `HEARTBEAT_SECONDS = 20`, `STALE_AFTER_SECONDS = 300`
  - `class LockState` avec les attributs `holder_user`, `holder_host`, `claim_id`, `mode`, `acquired_at`, `heartbeat`, `requests`, la propriete `is_free`, et les methodes `is_stale(now: datetime | None = None) -> bool`, `holder_label() -> str`, `pending_requests(user_name: str, host_name: str) -> list[str]`
  - `class EditLock` avec `__init__(base_folder: str, user_name: str, host_name: str | None = None)`, attributs `claim_id` et `mode`, methodes `read_state() -> LockState`, `holds_lock() -> bool`, `acquire(mode: str = "auto", force: bool = False) -> bool`, `release() -> None`, `beat() -> LockState`, `request() -> None`

- [ ] **Step 1: Ecrire le test qui echoue**

Ajouter dans `smoke_test_core.py`, apres les imports existants :

```python
from datetime import timedelta

from nsoft_project_manager.editlock import EditLock, LockState
```

et les fonctions de test suivantes :

```python
def test_lock_acquire_and_release() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_lock_") as folder:
        marie = EditLock(folder, "Marie", host_name="PC-MARIE")
        luc = EditLock(folder, "Luc", host_name="PC-LUC")

        assert marie.read_state().is_free is True
        assert marie.holds_lock() is False

        assert marie.acquire("auto") is True
        assert marie.holds_lock() is True

        state = luc.read_state()
        assert state.is_free is False
        assert state.holder_user == "Marie"
        assert state.holder_host == "PC-MARIE"
        assert state.holder_label() == "Marie (PC-MARIE)"
        assert luc.acquire("auto") is False
        assert luc.holds_lock() is False

        marie.release()
        assert marie.holds_lock() is False
        assert luc.read_state().is_free is True
        assert luc.acquire("manuel") is True
        assert luc.read_state().mode == "manuel"


def test_lock_takeover_when_stale() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_lock_") as folder:
        marie = EditLock(folder, "Marie", host_name="PC-MARIE")
        luc = EditLock(folder, "Luc", host_name="PC-LUC")

        marie.acquire("manuel")
        state = luc.read_state()
        assert state.is_stale() is False
        assert state.is_stale(datetime.now() + timedelta(seconds=400)) is True

        assert luc.acquire("auto") is False
        assert luc.acquire("auto", force=True) is True
        assert luc.holds_lock() is True
        # Marie a perdu la main sans le savoir : son claim_id ne correspond plus.
        assert marie.holds_lock() is False


def test_lock_requests() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_lock_") as folder:
        marie = EditLock(folder, "Marie", host_name="PC-MARIE")
        luc = EditLock(folder, "Luc", host_name="PC-LUC")

        marie.acquire("manuel")
        luc.request()
        luc.request()

        state = marie.beat()
        assert state.pending_requests("Marie", "PC-MARIE") == ["Luc (PC-LUC)"]
        assert state.holder_user == "Marie"

        marie.release()
        assert marie.read_state().is_free is True


def test_lock_heartbeat_refreshes() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_lock_") as folder:
        marie = EditLock(folder, "Marie", host_name="PC-MARIE")
        marie.acquire("manuel")
        first = marie.read_state().heartbeat
        assert first
        state = marie.beat()
        assert state.heartbeat >= first


def test_lock_state_defaults() -> None:
    empty = LockState()
    assert empty.is_free is True
    assert empty.is_stale() is False
    assert empty.holder_label() == ""
```

Completer `run()` :

```python
def run() -> None:
    test_split_and_join_ids()
    test_parse_timestamp()
    test_conflict_detection()
    test_creation_ignores_expected_updated_at()
    test_lock_acquire_and_release()
    test_lock_takeover_when_stale()
    test_lock_requests()
    test_lock_heartbeat_refreshes()
    test_lock_state_defaults()
```

- [ ] **Step 2: Lancer le test pour verifier qu'il echoue**

Run: `python smoke_test_core.py`
Expected: FAIL avec `ModuleNotFoundError: No module named 'nsoft_project_manager.editlock'`

- [ ] **Step 3: Ecrire le module**

Creer `nsoft_project_manager/editlock.py` :

```python
from __future__ import annotations

import json
import os
import socket
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .storage import FileLock, now_iso, parse_timestamp


LOCK_FILE_NAME = "edition.lock"
LOCK_MUTEX_NAME = ".nsoft_editlock.lock"
HEARTBEAT_SECONDS = 20
STALE_AFTER_SECONDS = 300


@dataclass
class LockState:
    holder_user: str = ""
    holder_host: str = ""
    claim_id: str = ""
    mode: str = ""
    acquired_at: str = ""
    heartbeat: str = ""
    requests: list = field(default_factory=list)

    @property
    def is_free(self) -> bool:
        return not self.claim_id

    def is_stale(self, now: datetime | None = None) -> bool:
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
        if not self.path.exists():
            return LockState()
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            return LockState()
        if not isinstance(payload, dict):
            return LockState()
        return LockState.from_payload(payload)

    def holds_lock(self) -> bool:
        if not self.claim_id:
            return False
        return self.read_state().claim_id == self.claim_id

    def acquire(self, mode: str = "auto", force: bool = False) -> bool:
        with FileLock(self.mutex_path):
            state = self.read_state()
            if not state.is_free and state.claim_id != self.claim_id:
                if not force and not state.is_stale():
                    return False
            claim_id = uuid.uuid4().hex
            timestamp = now_iso()
            self._write(
                LockState(
                    holder_user=self.user_name,
                    holder_host=self.host_name,
                    claim_id=claim_id,
                    mode=mode,
                    acquired_at=timestamp,
                    heartbeat=timestamp,
                    requests=[],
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

    def beat(self) -> LockState:
        with FileLock(self.mutex_path):
            state = self.read_state()
            if state.claim_id != self.claim_id:
                return state
            state.heartbeat = now_iso()
            self._write(state)
            return state

    def request(self) -> None:
        with FileLock(self.mutex_path):
            state = self.read_state()
            if state.is_free:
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
```

Note sur `beat()` et `request()` : ces methodes relisent l'etat sous le `FileLock` avant d'ecrire, donc une demande deposee par un autre poste n'est jamais ecrasee par un battement de coeur.

- [ ] **Step 4: Lancer les tests**

Run: `python smoke_test_core.py`
Expected: `Core smoke test: OK`

- [ ] **Step 5: Commit**

```bash
git add nsoft_project_manager/editlock.py smoke_test_core.py
git commit -m "Ajouter le module de verrou d'edition partage"
```

---

### Task 5: Integration du verrou dans l'interface

**Files:**
- Modify: `nsoft_project_manager/app.py`
- Test: `smoke_test_ui.py`

**Interfaces:**
- Consumes: `EditLock`, `LockState`, `HEARTBEAT_SECONDS` de la Task 4 ; `ConflictError`, `read_updated_at`, `expected_updated_at` de la Task 1.
- Produces:
  - `ProjectManagerApp.edit_lock: EditLock | None`
  - `ProjectManagerApp._begin_edit() -> bool`
  - `ProjectManagerApp._end_edit() -> None`
  - `ProjectManagerApp.toggle_edit_lock() -> None`
  - `ProjectManagerApp.refresh_lock_banner() -> None`
  - `ProjectManagerApp._lock_guarded_validator(entity_type, entity_id, expected_updated_at, extra=None) -> Callable[[dict], None]`

- [ ] **Step 1: Ecrire le test qui echoue**

Dans `smoke_test_ui.py`, ajouter en tete :

```python
from nsoft_project_manager.editlock import EditLock
```

et, avant `root.destroy()` :

```python
        assert app.edit_lock is not None
        app.refresh_lock_banner()
        assert app.lock_button.cget("text") == "Prendre la main"
        assert "libre" in app.lock_status_message.get().lower()

        app.toggle_edit_lock()
        assert app.edit_lock.holds_lock() is True
        assert app.lock_button.cget("text") == "Liberer la main"
        assert "vous avez la main" in app.lock_status_message.get().lower()

        app.toggle_edit_lock()
        assert app.edit_lock.holds_lock() is False
        assert app.lock_button.cget("text") == "Prendre la main"

        # Un autre poste prend la main : l'application passe en lecture seule et
        # add_project doit rendre la main sans ouvrir de formulaire.
        other = EditLock(data_folder, "Marie", host_name="PC-MARIE")
        assert other.acquire("manuel") is True
        app.refresh_lock_banner()
        assert app.lock_button.cget("text") == "Demander la main"
        assert "Marie (PC-MARIE)" in app.lock_status_message.get()
        assert app._begin_edit() is False

        other.release()
        app.refresh_lock_banner()
        assert app.lock_button.cget("text") == "Prendre la main"
        assert app._begin_edit() is True
        assert app.edit_lock.holds_lock() is True
        app._end_edit()
        assert app.edit_lock.holds_lock() is False
```

`_begin_edit` ouvre une boite modale quand le verrou est detenu par un autre poste, ce qui bloquerait le test. Neutraliser les boites en placant ces deux lignes **juste avant** le bloc de test du verrou :

```python
        app_module.messagebox.askyesno = lambda *args, **kwargs: False
        app_module.messagebox.showinfo = lambda *args, **kwargs: None
```

`app.py` importe `messagebox` depuis `tkinter`, donc remplacer les attributs sur `app_module.messagebox` suffit. `_begin_edit` n'a besoin d'aucun parametre supplementaire.

- [ ] **Step 2: Lancer le test pour verifier qu'il echoue**

Run: `python smoke_test_ui.py`
Expected: FAIL avec `AttributeError: 'ProjectManagerApp' object has no attribute 'edit_lock'`

- [ ] **Step 3: Initialiser le verrou et le bandeau**

Dans les imports de `app.py`, ajouter :

```python
from .editlock import HEARTBEAT_SECONDS, EditLock
```
et completer l'import de `.storage` avec `ConflictError`.

Dans `__init__`, apres `self.status_message = tk.StringVar(value="Configuration requise")` :

```python
        self.edit_lock = None
        self.lock_status_message = tk.StringVar(value="Verrou d'edition indisponible.")
        self._auto_lock_stack = []
        self._notified_requests = set()
```

Toujours dans `__init__`, apres `self.root.after(30000, self._periodic_refresh)` :

```python
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(HEARTBEAT_SECONDS * 1000, self._heartbeat_tick)
```

Dans `_build_shell`, ajouter le bouton dans `button_bar`, apres le bouton `Actualiser` :

```python
        self.lock_button = ttk.Button(
            button_bar, text="Prendre la main", command=self.toggle_edit_lock
        )
        self.lock_button.pack(side="right", padx=(8, 0))
```

Creer ensuite la banniere. Elle doit etre empilee apres l'en-tete et avant le contenu, donc inseree entre `self.header_frame.columnconfigure(0, weight=1)` et la creation de `content` :

```python
        self.lock_banner = tk.Frame(self.root, bg="#FEF3C7", padx=20, pady=6)
        self.lock_banner.pack(fill="x")
        self.lock_banner_label = tk.Label(
            self.lock_banner,
            textvariable=self.lock_status_message,
            bg="#FEF3C7",
            fg="#92400E",
            anchor="w",
            justify="left",
            font=("Segoe UI", 10, "bold"),
        )
        self.lock_banner_label.pack(fill="x")
```

Dans `activate_repository`, apres `self.repository.initialize()` et avant `self.subtitle_label.configure(...)` :

```python
        if self.edit_lock is not None:
            self.edit_lock.release()
        self.edit_lock = EditLock(self.config.shared_data_folder, self.config.user_name)
        self._notified_requests = set()
```

Ajouter `self.refresh_lock_banner()` a la fin de `refresh_all`, apres `self.status_message.set(...)`.

- [ ] **Step 4: Ecrire le bandeau, le bouton et le battement de coeur**

Ajouter ces methodes juste avant `_periodic_refresh` :

```python
    def refresh_lock_banner(self):
        if not self.edit_lock:
            self.lock_status_message.set(
                "Verrou d'edition indisponible: dossier partage non configure."
            )
            self.lock_button.configure(text="Prendre la main", state="disabled")
            self._set_lock_banner_colors("#E2E8F0", "#334155")
            return

        self.lock_button.configure(state="normal")
        state = self.edit_lock.read_state()

        if self.edit_lock.holds_lock():
            message = "Vous avez la main sur l'edition."
            pending = state.pending_requests(self.edit_lock.user_name, self.edit_lock.host_name)
            if pending:
                message += f" Demande(s) en attente: {', '.join(pending)}."
            self.lock_button.configure(text="Liberer la main")
            self._set_lock_banner_colors("#E7F4EF", "#0F5132")
        elif state.is_free:
            message = (
                "Edition libre. Les formulaires prennent la main automatiquement "
                "et la rendent a la fermeture."
            )
            self.lock_button.configure(text="Prendre la main")
            self._set_lock_banner_colors("#FEF3C7", "#92400E")
        elif state.is_stale():
            message = (
                f"Verrou inactif detenu par {state.holder_label()} depuis "
                f"{format_datetime_display(state.acquired_at)}. Vous pouvez reprendre la main."
            )
            self.lock_button.configure(text="Reprendre la main")
            self._set_lock_banner_colors("#FEF3C7", "#92400E")
        else:
            message = (
                f"Lecture seule. Edition en cours par {state.holder_label()} depuis "
                f"{format_datetime_display(state.acquired_at)}."
            )
            self.lock_button.configure(text="Demander la main")
            self._set_lock_banner_colors("#FEE2E2", "#991B1B")

        self.lock_status_message.set(message)

    def _set_lock_banner_colors(self, background: str, foreground: str) -> None:
        self.lock_banner.configure(bg=background)
        self.lock_banner_label.configure(bg=background, fg=foreground)

    def toggle_edit_lock(self):
        if not self.edit_lock:
            return
        if self.edit_lock.holds_lock():
            self.edit_lock.release()
            self.status_message.set("Verrou libere.")
            self.refresh_lock_banner()
            return

        state = self.edit_lock.read_state()
        if state.is_free:
            if self.edit_lock.acquire("manuel"):
                self.status_message.set("Vous avez la main sur l'edition.")
            else:
                messagebox.showinfo(
                    APP_NAME,
                    "Un autre poste vient de prendre la main. Reessayez dans quelques instants.",
                )
        elif state.is_stale():
            if messagebox.askyesno(
                APP_NAME,
                f"Le verrou est detenu par {state.holder_label()} mais inactif depuis "
                f"{format_datetime_display(state.heartbeat or state.acquired_at)}.\n\n"
                "Reprendre la main ?",
            ):
                if self.edit_lock.acquire("manuel", force=True):
                    self.status_message.set("Vous avez repris la main sur l'edition.")
        else:
            self._offer_lock_request(state)

        self.refresh_lock_banner()

    def _offer_lock_request(self, state) -> None:
        if messagebox.askyesno(
            APP_NAME,
            f"Edition en cours par {state.holder_label()} depuis "
            f"{format_datetime_display(state.acquired_at)}.\n\nDemander la main ?",
        ):
            self.edit_lock.request()
            self.status_message.set("Demande de verrou envoyee.")

    def _heartbeat_tick(self):
        try:
            if self.edit_lock and self.edit_lock.holds_lock():
                state = self.edit_lock.beat()
                self._notify_pending_requests(state)
            self.refresh_lock_banner()
        finally:
            self.root.after(HEARTBEAT_SECONDS * 1000, self._heartbeat_tick)

    def _notify_pending_requests(self, state) -> None:
        if self.root.grab_current() is not None:
            return
        pending = state.pending_requests(self.edit_lock.user_name, self.edit_lock.host_name)
        fresh = [label for label in pending if label not in self._notified_requests]
        if not fresh:
            return
        self._notified_requests.update(fresh)
        if messagebox.askyesno(
            APP_NAME,
            f"{', '.join(fresh)} demande la main sur l'edition.\n\nLiberer maintenant ?",
        ):
            self.edit_lock.release()
            self.status_message.set("Verrou libere a la demande d'un collegue.")
            self.refresh_lock_banner()

    def _on_close(self):
        try:
            if self.edit_lock and self.edit_lock.holds_lock():
                self.edit_lock.release()
        finally:
            self.root.destroy()
```

`_notify_pending_requests` ne s'affiche pas quand une boite modale est ouverte (`grab_current`), sinon la demande interromprait une saisie en cours.

- [ ] **Step 5: Ecrire le point d'entree d'edition**

Ajouter juste apres `_on_close` :

```python
    def _begin_edit(self) -> bool:
        """Prend le verrou si necessaire. Retourne False si l'edition est impossible."""
        if not self.repository or not self.edit_lock:
            return False

        if self.edit_lock.holds_lock():
            self._auto_lock_stack.append(False)
            return True

        state = self.edit_lock.read_state()
        force = False
        if not state.is_free:
            if not state.is_stale():
                self._offer_lock_request(state)
                self.refresh_lock_banner()
                return False
            if not messagebox.askyesno(
                APP_NAME,
                f"Le verrou est detenu par {state.holder_label()} mais inactif depuis "
                f"{format_datetime_display(state.heartbeat or state.acquired_at)}.\n\n"
                "Reprendre la main ?",
            ):
                return False
            force = True

        if not self.edit_lock.acquire("auto", force=force):
            messagebox.showinfo(
                APP_NAME,
                "Un autre poste vient de prendre la main. Reessayez dans quelques instants.",
            )
            self.refresh_lock_banner()
            return False

        self._auto_lock_stack.append(True)
        self.refresh_lock_banner()
        return True

    def _end_edit(self) -> None:
        if not self._auto_lock_stack:
            return
        acquired_here = self._auto_lock_stack.pop()
        if acquired_here and self.edit_lock and self.edit_lock.mode == "auto":
            self.edit_lock.release()
        self.refresh_lock_banner()

    def _lock_guarded_validator(
        self,
        entity_type: str,
        entity_id: str,
        expected_updated_at: str | None,
        extra=None,
    ):
        """Valide le verrou et la fraicheur de la fiche sans fermer le formulaire.

        RecordDialog garde la boite ouverte et la saisie intacte quand une ValueError
        est levee : c'est le seul endroit ou l'utilisateur ne perd pas son travail.
        """

        def validator(payload: dict) -> None:
            if self.edit_lock and not self.edit_lock.holds_lock():
                state = self.edit_lock.read_state()
                holder = state.holder_label() or "un autre poste"
                raise ValueError(
                    f"{holder} a pris la main sur l'edition. Votre saisie est conservee: "
                    "reprenez la main puis enregistrez de nouveau."
                )
            if self.repository and entity_id and expected_updated_at is not None:
                current = self.repository.read_updated_at(entity_type, entity_id)
                if current is None:
                    raise ValueError("Cette fiche a ete supprimee par un autre poste.")
                if current != expected_updated_at:
                    raise ValueError(
                        f"Cette fiche a ete modifiee le {format_datetime_display(current)} "
                        "depuis l'ouverture du formulaire. Annulez, actualisez, puis recommencez."
                    )
            if extra:
                extra(payload)

        return validator
```

- [ ] **Step 6: Brancher les quatorze actions d'edition**

Chaque handler suit desormais ce patron : `_begin_edit` remplace le garde `if not self.repository`, et `_end_edit` est appele dans un `finally`.

Exemple complet pour `add_project` :

```python
    def add_project(self):
        if not self._begin_edit():
            return
        try:
            data = self._show_project_dialog(is_new=True)
            if not data:
                return
            self.repository.upsert_project(data, self.config.user_name)
            self.status_message.set("Projet enregistre.")
            self.refresh_all()
        except ConflictError as exc:
            messagebox.showwarning(APP_NAME, str(exc))
            self.refresh_all()
        finally:
            self._end_edit()
```

Exemple complet pour `edit_project`, qui transmet en plus `expected_updated_at` :

```python
    def edit_project(self):
        if not self._begin_edit():
            return
        try:
            project = self._get_selected_project()
            if not project:
                messagebox.showinfo(APP_NAME, "Selectionnez un projet a modifier.")
                return
            data = self._show_project_dialog(project)
            if not data:
                return
            data["project_id"] = project["project_id"]
            self.repository.upsert_project(
                data,
                self.config.user_name,
                expected_updated_at=project.get("updated_at", ""),
            )
            self.status_message.set("Modifications du projet enregistrees.")
            self.refresh_all()
        except ConflictError as exc:
            messagebox.showwarning(APP_NAME, str(exc))
            self.refresh_all()
        finally:
            self._end_edit()
```

Appliquer exactement le meme patron aux douze autres :

| Methode | `expected_updated_at` | Note |
| --- | --- | --- |
| `add_project` | aucun | creation |
| `edit_project` | `project.get("updated_at", "")` | |
| `delete_project` | aucun | pas de `ConflictError` sur les suppressions |
| `add_task` | aucun | |
| `add_milestone` | aucun | |
| `edit_task` | `task.get("updated_at", "")` | |
| `delete_task` | aucun | |
| `add_employee` | aucun | |
| `edit_employee` | `employee.get("updated_at", "")` | |
| `delete_employee` | aucun | |
| `add_unavailability` | aucun | |
| `add_company_meeting` | aucun | |
| `edit_event` | `event.get("updated_at", "")` | |
| `delete_event` | aucun | |

Les trois methodes `delete_*` gardent leur `messagebox.askyesno` de confirmation et n'ont pas besoin du `except ConflictError`, mais conservent `_begin_edit` / `finally: _end_edit`.

- [ ] **Step 7: Brancher le validateur sur les quatre formulaires**

Dans `_show_project_dialog`, remplacer l'appel a `RecordDialog` pour y ajouter :

```python
            on_validate=self._lock_guarded_validator(
                "project",
                (initial or {}).get("project_id", ""),
                (initial or {}).get("updated_at") if initial else None,
            ),
```

Dans `_show_task_dialog`, remplacer `on_validate=self._validate_task_payload` par :

```python
            on_validate=self._lock_guarded_validator(
                "task",
                (initial or {}).get("task_id", ""),
                (initial or {}).get("updated_at") if initial else None,
                extra=self._validate_task_payload,
            ),
```

Dans `_show_employee_dialog`, ajouter :

```python
            on_validate=self._lock_guarded_validator(
                "employee",
                (initial or {}).get("employee_id", ""),
                (initial or {}).get("updated_at") if initial else None,
            ),
```

Dans `_show_event_dialog`, remplacer `on_validate=self._validate_event_payload` par :

```python
            on_validate=self._lock_guarded_validator(
                "event",
                (initial or {}).get("event_id", ""),
                (initial or {}).get("updated_at") if initial else None,
                extra=self._validate_event_payload,
            ),
```

`_validate_task_payload` modifie `payload` en place pour les jalons ; l'appeler via `extra` preserve ce comportement, `RecordDialog` utilisant le meme dictionnaire.

- [ ] **Step 8: Lancer les tests**

Run: `python smoke_test_core.py`
Expected: `Core smoke test: OK`

Run: `python smoke_test_ui.py`
Expected: `UI smoke test: OK`

- [ ] **Step 9: Verification manuelle a deux instances**

Run: `python main.py` dans deux terminaux, tous deux pointes sur le meme dossier partage, avec deux noms d'utilisateur differents dans `Configurer`.

Verifier :
1. Instance A clique `Prendre la main` : le bandeau de B passe au rouge et affiche le nom de A.
2. B clique `Nouvelle tache` : message d'edition en cours, proposition de demander la main, aucun formulaire.
3. B accepte de demander la main : dans les 20 secondes, A voit la boite de demande.
4. A accepte : le verrou est libere, le bandeau de B repasse au jaune.
5. B ouvre un formulaire : le bandeau passe au vert pendant l'edition, et redevient jaune apres enregistrement.
6. Fermer A avec la croix pendant qu'il detient le verrou : le bandeau de B se libere au battement suivant.

- [ ] **Step 10: Commit**

```bash
git add nsoft_project_manager/app.py smoke_test_ui.py
git commit -m "Integrer le verrou d'edition dans l'interface"
```

---

### Task 6: Documentation

**Files:**
- Modify: `README.md`

**Interfaces:**
- Consumes: le comportement livre par les taches 1 a 5.
- Produces: rien de logiciel.

- [ ] **Step 1: Mettre a jour la liste des fonctionnalites**

Dans la section `Ce que fait ce logiciel`, remplacer la ligne :

```markdown
- affecter des taches aux collaborateurs
```
par
```markdown
- affecter une tache a un ou plusieurs collaborateurs, et un projet a un ou plusieurs responsables
- pre-remplir la date de debut a la date du jour lors d'une creation
- reserver l'edition a un seul poste a la fois grace a un verrou partage
```

- [ ] **Step 2: Documenter le verrou et sa limite**

Dans la section `Stockage`, ajouter `edition.lock` a la liste des fichiers, puis ajouter cette section juste avant `## Limite importante` :

```markdown
## Verrou d'edition

Un fichier `edition.lock` place dans le dossier partage indique quel poste detient
le droit de modifier les donnees. Les autres postes restent en lecture seule.

- L'ouverture d'un formulaire prend le verrou automatiquement et le rend a la fermeture.
- Le bouton `Prendre la main` de la barre du haut conserve le verrou pour une session
  d'edition plus longue. Il devient `Liberer la main` une fois le verrou detenu.
- Quand un collegue detient le verrou, le bouton devient `Demander la main`. Le detenteur
  recoit la demande dans les vingt secondes et peut liberer d'un clic.
- Un verrou dont le poste ne donne plus signe de vie pendant cinq minutes peut etre repris,
  apres confirmation.
- Le verrou est libere a la fermeture de l'application.
```

- [ ] **Step 3: Completer la limite importante**

Dans la section `## Limite importante`, ajouter :

```markdown
Le verrou d'edition est consultatif. `Proton Drive` synchronise un dossier avec un delai
et n'offre aucune primitive d'exclusion mutuelle : deux postes peuvent theoriquement prendre
le verrou dans la meme fenetre de synchronisation. Le logiciel verifie donc aussi, au moment
d'enregistrer, que la fiche n'a pas ete modifiee entre-temps, et refuse l'ecriture le cas
echeant. Ces deux mecanismes reduisent fortement le risque, sans le supprimer.
```

- [ ] **Step 4: Verification finale**

Run: `python smoke_test_core.py`
Expected: `Core smoke test: OK`

Run: `python smoke_test_ui.py`
Expected: `UI smoke test: OK`

- [ ] **Step 5: Commit**

```bash
git add README.md
git commit -m "Documenter le verrou d'edition et les collaborateurs multiples"
```
