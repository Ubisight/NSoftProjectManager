from __future__ import annotations

import tempfile
import tkinter as tk
from datetime import date, timedelta

import nsoft_project_manager.app as app_module
from nsoft_project_manager.config import AppConfig
from nsoft_project_manager.editlock import EditLock
from nsoft_project_manager.forms import RecordDialog
from nsoft_project_manager.storage import format_date_display


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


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


def run() -> None:
    with tempfile.TemporaryDirectory(prefix="nsoft_ui_") as data_folder:
        app_module.load_config = lambda: AppConfig(
            shared_data_folder=data_folder,
            user_name="Test",
            company_name="NSoft Test",
        )
        root = tk.Tk()
        root.withdraw()
        app = app_module.ProjectManagerApp(root)
        repository = app.repository
        assert repository is not None

        employee = repository.upsert_employee(
            {"name": "Camille", "role": "Cheffe de projet", "active": "Oui"},
            "Test",
        )
        second_employee = repository.upsert_employee(
            {"name": "Leo", "role": "Developpeur", "active": "Oui"},
            "Test",
        )
        retired_employee = repository.upsert_employee(
            {"name": "Zoe", "role": "Stagiaire", "active": "Non"},
            "Test",
        )
        previous_task_id = ""
        for index in range(16):
            start = date.today() + timedelta(days=index * 5)
            project = repository.upsert_project(
                {
                    "name": f"Projet {index + 1:02d}",
                    "owner_id": f"{employee['employee_id']},{second_employee['employee_id']}",
                    "status": "En cours",
                    "start_date": start.strftime("%Y-%m-%d"),
                    "due_date": (start + timedelta(days=30)).strftime("%Y-%m-%d"),
                    "commercial_due_date": (start + timedelta(days=35)).strftime("%Y-%m-%d"),
                },
                "Test",
            )
            first_task = repository.upsert_task(
                {
                    "project_id": project["project_id"],
                    "task_type": "Tache",
                    "title": f"Preparation {index + 1}",
                    "assignee_id": f"{employee['employee_id']},{second_employee['employee_id']}",
                    "status": "En cours",
                    "priority": "Normale",
                    "start_date": start.strftime("%Y-%m-%d"),
                    "due_date": (start + timedelta(days=10)).strftime("%Y-%m-%d"),
                    "progress": "35",
                    "dependency_task_ids": previous_task_id,
                },
                "Test",
            )
            repository.upsert_task(
                {
                    "project_id": project["project_id"],
                    "task_type": "Jalon",
                    "title": f"Validation {index + 1}",
                    "status": "A faire",
                    "priority": "Haute",
                    "start_date": (start + timedelta(days=20)).strftime("%Y-%m-%d"),
                    "due_date": (start + timedelta(days=20)).strftime("%Y-%m-%d"),
                    "progress": "0",
                    "dependency_task_ids": first_task["task_id"],
                },
                "Test",
            )
            previous_task_id = first_task["task_id"]

        repository.upsert_event(
            {
                "event_type": "Rendez-vous entreprise",
                "title": "Revue mensuelle",
                "employee_id": employee["employee_id"],
                "start_date": date.today().strftime("%Y-%m-%d"),
                "end_date": date.today().strftime("%Y-%m-%d"),
                "location": "Bureau",
            },
            "Test",
        )
        app.refresh_all()
        root.update_idletasks()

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

        assert len(app.timeline_canvas.find_all()) > 50
        assert len(app.timeline_labels_canvas.find_all()) > 50
        assert len(app._agenda_hit_cells) == 42
        assert len(app.portfolio_tree.tree.get_children()) == 16
        assert any(task.get("dependency_task_ids") for task in app.tasks)

        scrollregion = [float(value) for value in app.timeline_canvas.cget("scrollregion").split()]
        assert scrollregion[3] > 16 * 44
        dashboard_region = [
            float(value) for value in app.dashboard_canvas.cget("scrollregion").split()
        ]
        assert dashboard_region[3] >= 600
        assert app.portfolio_tree.tree.cget("xscrollcommand")

        def select_dependencies():
            dialog_window = next(
                child for child in root.winfo_children() if isinstance(child, tk.Toplevel)
            )
            listbox = next(
                child for child in descendants(dialog_window) if isinstance(child, tk.Listbox)
            )
            assert listbox.cget("selectmode") == "multiple"
            listbox.selection_set(0)
            listbox.selection_set(1)
            save_button = next(
                child
                for child in descendants(dialog_window)
                if child.winfo_class() == "TButton" and child.cget("text") == "Enregistrer"
            )
            save_button.invoke()

        root.after(50, select_dependencies)
        dependency_dialog = RecordDialog(
            root,
            "Dependances",
            [
                {
                    "name": "dependencies",
                    "label": "Taches precedentes",
                    "type": "multiselect",
                    "choices": [("TSK-1", "Premiere"), ("TSK-2", "Deuxieme")],
                }
            ],
        )
        assert dependency_dialog.result == {"dependencies": "TSK-1,TSK-2"}

        today_display = date.today().strftime("%d/%m/%Y")
        assert read_dialog_entry(root, app.add_project, "Date de debut") == today_display
        assert read_dialog_entry(root, app.add_task, "Date de debut") == today_display
        assert read_dialog_entry(root, app.add_milestone, "Date de debut") == today_display

        existing_task = next(item for item in app.tasks if item.get("title") == "Preparation 1")
        app.tasks_tree.tree.selection_set(existing_task["task_id"])
        expected_start = format_date_display(existing_task["start_date"])
        assert read_dialog_entry(root, app.edit_task, "Date de debut") == expected_start

        askyesno_calls = []
        showinfo_calls = []

        def stub_askyesno(*args, **kwargs):
            message = args[1] if len(args) > 1 else kwargs.get("message", "")
            askyesno_calls.append(message)
            return False

        def stub_showinfo(*args, **kwargs):
            message = args[1] if len(args) > 1 else kwargs.get("message", "")
            showinfo_calls.append(message)

        app_module.messagebox.askyesno = stub_askyesno
        app_module.messagebox.showinfo = stub_showinfo

        assert app.edit_lock is not None
        app.refresh_lock_banner()
        assert app.lock_button.cget("text") == "Prendre la main"
        assert "libre" in app.lock_status_message.get().lower()

        app.toggle_edit_lock()
        assert app.edit_lock.holds_lock() is True
        assert app.lock_button.cget("text") == "Liberer la main"
        assert "vous avez la main" in app.lock_status_message.get().lower()

        # Une prise manuelle doit survivre a l'ouverture puis la fermeture d'un
        # formulaire : _end_edit ne libere que les prises automatiques (Task 5,
        # regle du _auto_lock_stack).
        assert app._begin_edit() is True
        app._end_edit()
        assert app.edit_lock.holds_lock() is True
        assert app.edit_lock.mode == "manuel"

        # Finding 1 : une demande refusee ne doit pas etre "grillee" pour le reste
        # de la session. Marie demande la main : la boite s'affiche et est
        # refusee. Le titulaire relache puis reprend la main (ce qui efface les
        # demandes en attente) ; au battement de coeur suivant, la demande
        # obsolete de Marie doit disparaitre de _notified_requests. Une nouvelle
        # demande de Marie doit alors de nouveau declencher la boite.
        requester = EditLock(data_folder, "Marie", host_name="PC-MARIE")
        requester.request()
        askyesno_calls.clear()
        app._notify_pending_requests(app.edit_lock.read_state())
        assert len(askyesno_calls) == 1

        app.edit_lock.release()
        assert app.edit_lock.acquire("manuel") is True
        # Battement de coeur simule pendant que plus personne n'attend : purge de
        # _notified_requests (la demande de Marie a ete effacee par la reprise).
        app._notify_pending_requests(app.edit_lock.read_state())
        assert len(askyesno_calls) == 1

        requester.request()
        app._notify_pending_requests(app.edit_lock.read_state())
        assert len(askyesno_calls) == 2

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
        askyesno_calls.clear()
        assert app._begin_edit() is False
        assert len(askyesno_calls) == 1  # la demande de main a bien ete proposee

        # Finding 2 : cliquer "Modifier" sans selection ne doit ni prendre la
        # main, ni proposer de demander la main, ni deranger le poste qui la
        # detient deja.
        app.projects_tree.tree.selection_remove(*app.projects_tree.tree.selection())
        askyesno_calls.clear()
        showinfo_calls.clear()
        claim_before = other.read_state().claim_id
        app.edit_project()
        assert showinfo_calls == ["Selectionnez un projet a modifier."]
        assert askyesno_calls == []
        state_after_edit_project = other.read_state()
        assert state_after_edit_project.claim_id == claim_before
        assert state_after_edit_project.requests == []

        other.release()
        app.refresh_lock_banner()
        assert app.lock_button.cget("text") == "Prendre la main"
        assert app._begin_edit() is True
        assert app.edit_lock.holds_lock() is True
        app._end_edit()
        assert app.edit_lock.holds_lock() is False

        root.destroy()


if __name__ == "__main__":
    run()
    print("UI smoke test: OK")
