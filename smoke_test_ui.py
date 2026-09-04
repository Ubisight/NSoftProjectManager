from __future__ import annotations

import json
import tempfile
import tkinter as tk
from datetime import date, datetime, timedelta
from pathlib import Path

import nsoft_project_manager.app as app_module
from nsoft_project_manager.config import AppConfig
from nsoft_project_manager.editlock import EditLock
from nsoft_project_manager.forms import RecordDialog
from nsoft_project_manager.protoncli import ProtonCli
from nsoft_project_manager.protonlock import ProtonLockManager
from nsoft_project_manager.storage import format_date_display
from nsoft_project_manager.writeguard import WriteGuard


LOCK_DIR = "/shared-with-me/Projets/.nsoft-locks"


class FakeProtonRemote:
    """Faux serveur Proton, avec la seule garantie qui compte.

    La creation d'un dossier echoue si le nom existe deja : c'est exactement
    le comportement verifie sur le vrai CLI, et le seul sur lequel repose
    l'exclusion. Les erreurs sortent en texte libre avec le code 1, comme le
    vrai CLI, pour qu'aucun code ne prenne l'habitude de les analyser.
    """

    def __init__(self, author: str = "test@nsoft.fr"):
        self.author = author
        self.folders: dict[str, dict] = {LOCK_DIR: {}}
        self.offline = False

    def __call__(self, args, timeout_seconds):
        if self.offline:
            return (1, "", "network unreachable")
        command = args[1:]
        if command[:2] == ["filesystem", "create-folder"]:
            parent, name = command[2], command[3]
            names = self.folders.setdefault(parent, {})
            if name in names:
                return (1, "", "A file or folder with that name already exists")
            names[name] = self.author
            self.folders.setdefault(f"{parent}/{name}", {})
            return (0, "", "")
        if command[:2] == ["filesystem", "list"]:
            path = command[2]
            if path not in self.folders:
                return (1, "", f"Node not found: {path}")
            nodes = [
                {
                    "name": {"ok": True, "value": name},
                    "type": "folder",
                    "nameAuthor": {"ok": True, "value": author},
                    "creationTime": "2026-09-02T10:00:00.000Z",
                }
                for name, author in self.folders[path].items()
            ]
            return (0, json.dumps(nodes), "")
        if command[:2] == ["filesystem", "trash"]:
            path = command[2]
            parent, _, name = path.rpartition("/")
            self.folders.get(parent, {}).pop(name, None)
            self.folders.pop(path, None)
            return (0, "", "")
        return (1, "", "commande inconnue")


def install_fake_proton(app, remote=None):
    """Branche le faux serveur Proton sur une application deja construite."""
    remote = remote or FakeProtonRemote()
    app.proton_cli = ProtonCli("proton-drive.exe", runner=remote)
    app.lock_manager = ProtonLockManager(app.proton_cli, LOCK_DIR)
    app.write_guard = WriteGuard(app.repository, app.lock_manager)
    app.collaboration_ready = True
    # La fenetre d'attente fait tourner une boucle d'evenements imbriquee, qui
    # perturberait les tests d'ouverture de formulaire. Le travail lui-meme est
    # identique.
    app._run_with_progress = lambda message, work: work()
    return remote


def sync_generation(app) -> None:
    """Aligne jalon distant et empreintes locales apres une ecriture directe.

    Les tests remplissent le depot sans passer par WriteGuard : sans ce
    recalage, la copie locale paraitrait a juste titre incoherente.
    """
    ticket = app.write_guard.begin_write()
    assert ticket is not None
    app.write_guard.complete_write(ticket)


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


def read_dialog_entry(root, opener, label_text):
    """Ouvre un formulaire, lit la valeur de l'Entry portant ce libelle, puis annule."""
    captured = {}

    def inspect():
        dialog_window = next(
            (child for child in root.winfo_children() if isinstance(child, tk.Toplevel)),
            None,
        )
        if dialog_window is None:
            captured["error"] = "aucun formulaire ouvert (edition refusee ?)"
            return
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
    if "error" in captured:
        raise AssertionError(captured["error"])
    return captured.get("value")


def check_lock_guarded_validator(app, data_folder, project, remote) -> None:
    """Couvre le filet du moment de l'enregistrement (on_validate du RecordDialog).

    La boite de dialogue etant modale, ce validateur est le seul endroit ou la
    main peut etre reprise sans perdre la saisie : il doit la proposer, et
    refuser honnetement quand la reprise est impossible ou refusee.
    """
    askyesno_calls = []
    answers = []
    previous_askyesno = app_module.messagebox.askyesno

    def recording_askyesno(*args, **kwargs):
        message = args[1] if len(args) > 1 else kwargs.get("message", "")
        askyesno_calls.append({"message": message, "parent": kwargs.get("parent")})
        return answers.pop(0) if answers else False

    app_module.messagebox.askyesno = recording_askyesno
    try:
        project_id = project["project_id"]
        fresh_stamp = app.repository.read_updated_at("project", project_id)

        # 1. Un autre poste detient le mutex distant et la reprise est refusee :
        #    le validateur doit avoir propose la reprise, puis refuser
        #    d'enregistrer sans promettre que la saisie est conservee ailleurs.
        if app.edit_lock.holds_lock():
            app.edit_lock.release()
        app._release_proton_lock()
        foreign = EditLock(data_folder, "Marie", host_name="PC-MARIE")
        assert foreign.acquire("manuel") is True
        remote.folders[LOCK_DIR]["edition"] = "marie@nsoft.fr"

        validator = app._lock_guarded_validator("project", project_id, fresh_stamp)
        askyesno_calls.clear()
        answers.extend([False, False])
        try:
            validator({})
        except ValueError as exc:
            refusal = str(exc)
        else:
            raise AssertionError("ValueError attendue quand la main est ailleurs")

        # Le detenteur est nomme d'apres le serveur, pas d'apres edition.lock.
        assert len(askyesno_calls) == 2
        assert "marie@nsoft.fr" in askyesno_calls[0]["message"]
        assert "conservee" not in refusal
        assert "n'a pas pu etre reprise" in refusal
        assert "reste ouvert" in refusal

        # 2. Meme situation, mais le deverrouillage force est accepte :
        #    l'enregistrement doit pouvoir continuer.
        askyesno_calls.clear()
        answers.extend([False, True])
        validator({})  # ne doit pas lever
        assert len(askyesno_calls) == 2
        assert app.edit_lock.holds_lock() is True
        assert app.lock_manager.holds_lock is True

        # 3. Verrou en main mais fiche modifiee entre-temps : refus, sans
        #    proposer de reprise (la logique de fraicheur reste inchangee).
        askyesno_calls.clear()
        stale_validator = app._lock_guarded_validator(
            "project", project_id, "2020-01-01 00:00:00"
        )
        try:
            stale_validator({})
        except ValueError as exc:
            conflict_message = str(exc)
        else:
            raise AssertionError("ValueError attendue sur un updated_at perime")
        assert askyesno_calls == []
        assert "modifiee" in conflict_message

        # 4. Fiche supprimee par un autre poste : message dedie.
        missing_validator = app._lock_guarded_validator(
            "project", "PRJ-INCONNU", "2020-01-01 00:00:00"
        )
        try:
            missing_validator({})
        except ValueError as exc:
            assert "supprimee" in str(exc)
        else:
            raise AssertionError("ValueError attendue sur une fiche supprimee")

        app.edit_lock.release()
        app._release_proton_lock()
    finally:
        app_module.messagebox.askyesno = previous_askyesno


def check_read_only_without_proton(app) -> None:
    """Sans verrou distant Proton, aucun chemin d'ecriture ne doit s'ouvrir."""
    previous_showwarning = app_module.messagebox.showwarning
    warnings = []

    def recording_showwarning(*args, **kwargs):
        warnings.append(args[1] if len(args) > 1 else kwargs.get("message", ""))

    app_module.messagebox.showwarning = recording_showwarning
    app.collaboration_ready = False
    app.collaboration_message = "Proton Drive est injoignable."
    try:
        app.refresh_lock_banner()
        assert "Lecture seule" in app.lock_status_message.get()
        assert app.lock_button.cget("text") == "Se reconnecter a Proton"

        # Le refus est la garantie : ecrire sans verrou distant recreerait
        # exactement les doublons que ce mecanisme doit supprimer.
        assert app._begin_edit() is False
        assert len(warnings) == 1
        assert "doublon" in warnings[0]
        assert app._auto_lock_stack == []
    finally:
        app_module.messagebox.showwarning = previous_showwarning
        app.collaboration_ready = True
        app.refresh_lock_banner()


def check_stale_copy_blocks_editing(app) -> None:
    """Une copie locale en retard doit bloquer l'ecriture, pas la laisser passer."""
    previous_showwarning = app_module.messagebox.showwarning
    previous_timeout = app_module.FRESHNESS_TIMEOUT_SECONDS
    warnings = []

    def recording_showwarning(*args, **kwargs):
        warnings.append(args[1] if len(args) > 1 else kwargs.get("message", ""))

    app_module.messagebox.showwarning = recording_showwarning
    # Sans cela, le test attendrait reellement deux minutes.
    app_module.FRESHNESS_TIMEOUT_SECONDS = 0.0
    try:
        # Un autre poste publie une generation que ce poste n'a pas encore recue.
        stamp = app.lock_manager.read_stamp()
        app.lock_manager.publish_generation(stamp)

        assert app._begin_edit() is False
        assert warnings and "pas encore arrivees" in warnings[-1]
        assert app._auto_lock_stack == []
        # Le verrou distant ne doit pas rester pris apres un refus.
        assert app.lock_manager.holds_lock is False
    finally:
        app_module.messagebox.showwarning = previous_showwarning
        app_module.FRESHNESS_TIMEOUT_SECONDS = previous_timeout
        sync_generation(app)


def check_version_lock(app, data_folder) -> None:
    """Un poste en retard sur le palier du dossier partage passe en lecture seule."""
    meta_path = Path(data_folder) / "meta.json"
    original_meta = meta_path.read_text(encoding="utf-8")
    previous_showwarning = app_module.messagebox.showwarning
    warnings = []

    def recording_showwarning(*args, **kwargs):
        warnings.append(args[1] if len(args) > 1 else kwargs.get("message", ""))

    app_module.messagebox.showwarning = recording_showwarning
    try:
        # Au demarrage sur un dossier neuf, le palier vaut notre propre version.
        assert app.version_blocked is False
        assert app.required_app_version == app_module.APP_VERSION
        payload = json.loads(meta_path.read_text(encoding="utf-8"))
        assert payload["min_app_version"] == app_module.APP_VERSION

        # Un collegue installe une version plus recente : le palier monte.
        payload["min_app_version"] = "99.0.0"
        meta_path.write_text(json.dumps(payload), encoding="utf-8")

        app._check_app_version()
        assert app.version_blocked is True
        assert app.required_app_version == "99.0.0"
        assert len(warnings) == 1
        assert "99.0.0" in warnings[0]

        app.refresh_lock_banner()
        assert "99.0.0" in app.lock_status_message.get()
        assert app.lock_button.cget("text") == "Verifier la version"

        # Plus aucune edition n'est possible, et surtout aucun verrou n'est pris.
        warnings.clear()
        lock_claim_before = app.edit_lock.read_state().claim_id
        assert app._begin_edit() is False
        assert len(warnings) == 1
        assert app._auto_lock_stack == []
        assert app.edit_lock.read_state().claim_id == lock_claim_before

        # Le poste en retard ne doit pas non plus rabaisser le palier.
        assert json.loads(meta_path.read_text(encoding="utf-8"))["min_app_version"] == "99.0.0"

        # Le bouton relit le palier au lieu de prendre le verrou.
        meta_path.write_text(original_meta, encoding="utf-8")
        app.toggle_edit_lock()
        assert app.version_blocked is False
        assert app.edit_lock.holds_lock() is False
        assert app.lock_button.cget("text") == "Prendre la main"
    finally:
        app_module.messagebox.showwarning = previous_showwarning
        meta_path.write_text(original_meta, encoding="utf-8")
        app._check_app_version()
        app.refresh_lock_banner()


def check_empty_start_date_stays_empty(root, app) -> None:
    """Le pre-remplissage a la date du jour ne doit jamais ecraser une valeur vide."""
    project = app.repository.upsert_project(
        {"name": "Projet sans date de debut", "status": "A faire", "start_date": ""},
        "Test",
    )
    # Ecriture directe, hors WriteGuard : sans recalage la copie locale
    # paraitrait a juste titre incoherente et l'edition serait refusee.
    sync_generation(app)
    app.refresh_all()
    root.update_idletasks()
    app.projects_tree.tree.selection_set(project["project_id"])
    assert read_dialog_entry(root, app.edit_project, "Date de debut") == ""
    app.projects_tree.tree.selection_remove(*app.projects_tree.tree.selection())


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
        remote = install_fake_proton(app)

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
        sync_generation(app)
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

        # Un autre poste prend la main. La contention se joue desormais sur le
        # mutex distant : edition.lock ne fait plus qu'afficher le detenteur.
        other = EditLock(data_folder, "Marie", host_name="PC-MARIE")
        assert other.acquire("manuel") is True
        remote.folders[LOCK_DIR]["edition"] = "marie@nsoft.fr"
        app.refresh_lock_banner()
        assert app.lock_button.cget("text") == "Demander la main"
        assert "Marie (PC-MARIE)" in app.lock_status_message.get()
        askyesno_calls.clear()
        assert app._begin_edit() is False
        # La demande de main est proposee d'abord ; le deverrouillage force
        # n'arrive qu'en second, et refuser les deux ne doit rien casser.
        assert len(askyesno_calls) == 2
        assert "Demander la main" in askyesno_calls[0]
        assert "Forcer le deverrouillage" in askyesno_calls[1]
        assert app.lock_manager.holds_lock is False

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
        del remote.folders[LOCK_DIR]["edition"]
        app.refresh_lock_banner()
        assert app.lock_button.cget("text") == "Prendre la main"
        assert app._begin_edit() is True
        assert app.edit_lock.holds_lock() is True
        app._end_edit()
        assert app.edit_lock.holds_lock() is False

        check_lock_guarded_validator(app, data_folder, first_project_row, remote)
        check_read_only_without_proton(app)
        check_stale_copy_blocks_editing(app)
        check_version_lock(app, data_folder)
        check_empty_start_date_stays_empty(root, app)

        root.destroy()


if __name__ == "__main__":
    run()
    print("UI smoke test: OK")
