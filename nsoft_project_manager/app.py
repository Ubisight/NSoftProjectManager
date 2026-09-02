from __future__ import annotations

import calendar
import os
import threading
import time
import tkinter as tk
from datetime import date, datetime, timedelta
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from .config import APP_NAME, AppConfig, load_config, save_config
from .editlock import HEARTBEAT_LOCK_TIMEOUT_SECONDS, HEARTBEAT_SECONDS, EditLock
from .forms import RecordDialog
from .freshness import (
    FRESHNESS_POLL_SECONDS,
    FRESHNESS_TIMEOUT_SECONDS,
    FreshnessState,
)
from .protoncli import ProtonCli, locate_cli
from .protonlock import LOCK_DIR_NAME, LockResult, ProtonLockManager
from .protonsetup import discover_lock_dir
from .writeguard import WriteGuard
from .storage import (
    ConflictError,
    CsvRepository,
    EVENT_TYPES,
    MetaUnavailableError,
    PROJECT_STATUSES,
    TASK_TYPES,
    TASK_PRIORITIES,
    TASK_STATUSES,
    format_date_display,
    format_datetime_display,
    normalize_date_input,
    parse_app_version,
    parse_date,
    split_ids,
)
from . import APP_VERSION


CARD_COLORS = ["#0B3C49", "#8A5B2D", "#92400E", "#3F3F46", "#1E4D3C"]
STATUS_COLORS = {
    "A faire": "#94A3B8",
    "En cours": "#0F766E",
    "Bloque": "#B91C1C",
    "En validation": "#B45309",
    "Termine": "#166534",
}
TIMELINE_BG = "#FFFDF8"
TIMELINE_ALT = "#F8F1E7"
TIMELINE_GROUP = "#E8E0D5"
GRID_MINOR = "#E7E5E4"
GRID_MAJOR = "#CBD5E1"
WEEKEND_FILL = "#F7F4EE"
COMMERCIAL_MARKER = "#C2410C"
TEXT_MUTED = "#64748B"
EVENT_COLORS = {
    "Indisponibilite": "#7C3AED",
    "Rendez-vous entreprise": "#2563EB",
}
MONTH_NAMES = [
    "",
    "Janvier",
    "Fevrier",
    "Mars",
    "Avril",
    "Mai",
    "Juin",
    "Juillet",
    "Aout",
    "Septembre",
    "Octobre",
    "Novembre",
    "Decembre",
]
WEEKDAY_NAMES = ["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"]


class SetupDialog:
    def __init__(self, parent: tk.Misc, config: AppConfig):
        self.parent = parent
        self.result = None
        initial = {
            "company_name": config.company_name or "NSoft",
            "user_name": config.user_name or os.environ.get("USERNAME", ""),
            "shared_data_folder": config.shared_data_folder or "",
        }
        field_specs = [
            {
                "name": "company_name",
                "label": "Nom de l'entreprise",
                "type": "entry",
                "required": True,
            },
            {
                "name": "user_name",
                "label": "Nom de l'utilisateur sur ce poste",
                "type": "entry",
                "required": True,
            },
            {
                "name": "shared_data_folder",
                "label": "Dossier de donnees partage",
                "type": "path",
                "required": True,
            },
        ]
        dialog = RecordDialog(
            parent=parent,
            title="Configuration initiale",
            field_specs=field_specs,
            initial=initial,
            on_validate=self._validate,
            primary_text="Enregistrer la configuration",
            hint_text="Choisissez ici le dossier partage de l'entreprise. Cette configuration sera memorisee sur ce poste.",
        )
        self.result = dialog.result

    def _validate(self, payload: dict) -> None:
        folder = Path(payload["shared_data_folder"])
        if folder.exists() and folder.is_file():
            raise ValueError("Le dossier de donnees doit etre un dossier, pas un fichier.")


class ProjectManagerApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title(f"{APP_NAME} {APP_VERSION}")
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        window_width = max(760, min(1480, screen_width - 80))
        window_height = max(600, min(900, screen_height - 100))
        self.root.geometry(f"{window_width}x{window_height}")
        self.root.minsize(min(900, window_width), min(620, window_height))

        self.config = load_config()
        self.repository = None
        self.projects = []
        self.tasks = []
        self.employees = []
        self.events = []
        self.activity = []
        self.project_lookup = {}
        self.employee_lookup = {}
        self.tasks_by_project = {}
        self.selected_project_id = tk.StringVar()
        self.task_filter_project = tk.StringVar(value="Tous les projets")
        self.task_filter_assignee = tk.StringVar(value="Tous les collaborateurs")
        self.task_filter_status = tk.StringVar(value="Tous les statuts")
        self.timeline_horizon = tk.StringVar(value="Toutes les dates")
        self.timeline_assignee_filter = tk.StringVar(value="Tous les collaborateurs")
        self.timeline_status_filter = tk.StringVar(value="Tous les statuts")
        self.timeline_summary = tk.StringVar(value="")
        self.agenda_month = date.today().replace(day=1)
        self.agenda_selected_date = date.today()
        self.agenda_month_label = tk.StringVar(value="")
        self.agenda_day_summary = tk.StringVar(value="")
        self._agenda_hit_cells = []
        self.status_message = tk.StringVar(value="Configuration requise")
        self.edit_lock = None
        self.lock_status_message = tk.StringVar(value="Verrou d'edition indisponible.")
        self._auto_lock_stack = []
        self._notified_requests = set()
        self.version_blocked = False
        self.required_app_version = APP_VERSION

        # Verrou distant Proton : sans lui, aucune ecriture n'est permise.
        self.proton_cli = None
        self.lock_manager = None
        self.write_guard = None
        self.collaboration_ready = False
        self.collaboration_message = "Verification de Proton Drive en cours..."
        # _run_with_progress fait tourner une boucle d'evenements imbriquee :
        # sans ce drapeau, le rafraichissement periodique et le battement de
        # coeur se declencheraient au milieu d'une prise de verrou.
        self._cli_busy = False

        self._apply_style()
        self._build_shell()

        if not self.config.shared_data_folder:
            self.configure_application(first_run=True)
        else:
            self.activate_repository()

        self.root.after(30000, self._periodic_refresh)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(HEARTBEAT_SECONDS * 1000, self._heartbeat_tick)

    def _apply_style(self):
        self.root.configure(bg="#F3EFE7")
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("TFrame", background="#F3EFE7")
        style.configure("TLabel", background="#F3EFE7", font=("Segoe UI", 10))
        style.configure("Header.TLabel", font=("Segoe UI Semibold", 20), foreground="#102A43")
        style.configure("SectionTitle.TLabel", font=("Segoe UI Semibold", 14), foreground="#102A43")
        style.configure("SubHeader.TLabel", font=("Segoe UI", 10), foreground="#334E68")
        style.configure("TButton", font=("Segoe UI Semibold", 10), padding=(10, 6))
        style.configure(
            "Primary.TButton",
            font=("Segoe UI Semibold", 11),
            padding=(16, 9),
            foreground="white",
            background="#0F766E",
            borderwidth=0,
        )
        style.map(
            "Primary.TButton",
            background=[("active", "#0B5F58"), ("pressed", "#084C45")],
            foreground=[("disabled", "#E5E7EB"), ("!disabled", "white")],
        )
        style.configure("Treeview", rowheight=28, font=("Segoe UI", 10))
        style.configure("Treeview.Heading", font=("Segoe UI Semibold", 10))
        style.configure("TNotebook", background="#F3EFE7", borderwidth=0)
        style.configure("TNotebook.Tab", font=("Segoe UI Semibold", 10), padding=(14, 10))

    def _build_shell(self):
        self.header_frame = tk.Frame(self.root, bg="#E6D7C3", padx=20, pady=16)
        self.header_frame.pack(fill="x")

        title = ttk.Label(self.header_frame, text="NSoft Project Manager", style="Header.TLabel")
        title.grid(row=0, column=0, sticky="w")

        self.subtitle_label = ttk.Label(
            self.header_frame,
            text="Pilotage des projets, taches, equipes et echeances commerciales.",
            style="SubHeader.TLabel",
        )
        self.subtitle_label.grid(row=1, column=0, sticky="w", pady=(4, 0))

        button_bar = ttk.Frame(self.header_frame)
        button_bar.grid(row=0, column=1, rowspan=2, sticky="e")
        ttk.Button(button_bar, text="Configurer", command=self.configure_application).pack(
            side="right", padx=(8, 0)
        )
        ttk.Button(button_bar, text="Enregistrer", command=self.save_snapshot_to_memory_link).pack(
            side="right", padx=(8, 0)
        )
        ttk.Button(button_bar, text="Actualiser", command=self.refresh_all).pack(side="right")
        self.lock_button = ttk.Button(
            button_bar, text="Prendre la main", command=self.toggle_edit_lock
        )
        self.lock_button.pack(side="right", padx=(8, 0))

        self.header_frame.columnconfigure(0, weight=1)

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

        content = ttk.Frame(self.root, padding=(16, 16, 16, 8))
        content.pack(fill="both", expand=True)

        self.notebook = ttk.Notebook(content)
        self.notebook.pack(fill="both", expand=True)

        self.dashboard_tab = ttk.Frame(self.notebook, padding=12)
        self.projects_tab = ttk.Frame(self.notebook, padding=12)
        self.tasks_tab = ttk.Frame(self.notebook, padding=12)
        self.team_tab = ttk.Frame(self.notebook, padding=12)
        self.agenda_tab = ttk.Frame(self.notebook, padding=12)
        self.timeline_tab = ttk.Frame(self.notebook, padding=12)

        self.notebook.add(self.dashboard_tab, text="Tableau de bord")
        self.notebook.add(self.projects_tab, text="Projets")
        self.notebook.add(self.tasks_tab, text="Taches")
        self.notebook.add(self.team_tab, text="Equipe")
        self.notebook.add(self.agenda_tab, text="Agenda")
        self.notebook.add(self.timeline_tab, text="Planning")

        self._build_dashboard_tab()
        self._build_projects_tab()
        self._build_tasks_tab()
        self._build_team_tab()
        self._build_agenda_tab()
        self._build_timeline_tab()

        footer = tk.Frame(self.root, bg="#E6D7C3", padx=18, pady=8)
        footer.pack(fill="x")
        ttk.Label(footer, textvariable=self.status_message).pack(side="left")
        self.last_refresh_label = ttk.Label(footer, text="Derniere actualisation: -")
        self.last_refresh_label.pack(side="right")

    def _build_metric_card(self, parent, bg: str, title: str, value: str):
        frame = tk.Frame(parent, bg=bg, padx=16, pady=12, height=96)
        frame.pack_propagate(False)
        title_label = tk.Label(
            frame,
            text=title,
            bg=bg,
            fg="#F8FAFC",
            font=("Segoe UI", 10, "bold"),
            anchor="w",
        )
        title_label.pack(fill="x")
        value_label = tk.Label(
            frame,
            text=value,
            bg=bg,
            fg="white",
            font=("Segoe UI", 26, "bold"),
            anchor="w",
        )
        value_label.pack(fill="both", expand=True, pady=(8, 0))
        frame.title_label = title_label
        frame.value_label = value_label
        return frame

    def _build_dashboard_tab(self):
        dashboard_shell = ttk.Frame(self.dashboard_tab)
        dashboard_shell.grid(row=0, column=0, sticky="nsew")
        self.dashboard_canvas = tk.Canvas(
            dashboard_shell,
            bg="#F3EFE7",
            highlightthickness=0,
            borderwidth=0,
        )
        dashboard_scroll_y = ttk.Scrollbar(
            dashboard_shell,
            orient="vertical",
            command=self.dashboard_canvas.yview,
        )
        dashboard_page = ttk.Frame(self.dashboard_canvas, padding=(0, 0, 10, 8))
        self.dashboard_page_window = self.dashboard_canvas.create_window(
            (0, 0),
            window=dashboard_page,
            anchor="nw",
        )
        self.dashboard_canvas.configure(yscrollcommand=dashboard_scroll_y.set)
        self.dashboard_canvas.grid(row=0, column=0, sticky="nsew")
        dashboard_scroll_y.grid(row=0, column=1, sticky="ns")
        dashboard_shell.columnconfigure(0, weight=1)
        dashboard_shell.rowconfigure(0, weight=1)
        dashboard_page.bind("<Configure>", self._refresh_dashboard_scrollregion)
        self.dashboard_canvas.bind("<Configure>", self._resize_dashboard_page)

        header = ttk.Frame(dashboard_page)
        header.grid(row=0, column=0, sticky="ew")
        title_block = ttk.Frame(header)
        title_block.pack(side="left", fill="x", expand=True)
        ttk.Label(title_block, text="Pilotage de l'activite", style="SectionTitle.TLabel").pack(
            anchor="w"
        )
        ttk.Label(
            title_block,
            text="Les alertes qui demandent une action, les prochaines echeances et l'etat du portefeuille.",
            style="SubHeader.TLabel",
            wraplength=560,
        ).pack(anchor="w", pady=(3, 0))
        ttk.Button(
            header,
            text="Voir le planning complet",
            command=lambda: self.notebook.select(self.timeline_tab),
        ).pack(side="right")

        self.metrics_frame = ttk.Frame(dashboard_page)
        self.metrics_frame.grid(row=1, column=0, sticky="ew", pady=(14, 12))
        self.metric_cards = []
        for index in range(5):
            card = self._build_metric_card(
                self.metrics_frame,
                bg=CARD_COLORS[index % len(CARD_COLORS)],
                title="...",
                value="0",
            )
            card.grid(row=0, column=index, sticky="nsew", padx=(0, 10) if index < 4 else 0)
            self.metrics_frame.columnconfigure(index, weight=1)
            self.metric_cards.append(card)

        actions = ttk.Frame(dashboard_page)
        actions.grid(row=2, column=0, sticky="ew", pady=(0, 12))
        ttk.Label(actions, text="Acces rapides :").pack(side="left")
        ttk.Button(actions, text="Taches bloquees", command=self._show_blocked_tasks).pack(
            side="left", padx=(8, 0)
        )
        ttk.Button(actions, text="Agenda du jour", command=self._show_agenda_today).pack(
            side="left", padx=(8, 0)
        )
        ttk.Button(actions, text="Tous les projets", command=self._show_all_projects).pack(
            side="left", padx=(8, 0)
        )

        work_area = ttk.Panedwindow(dashboard_page, orient="vertical", height=520)
        work_area.grid(row=3, column=0, sticky="nsew")
        alerts_area = ttk.Panedwindow(work_area, orient="horizontal")
        portfolio_area = ttk.Frame(work_area)
        work_area.add(alerts_area, weight=3)
        work_area.add(portfolio_area, weight=2)

        left = ttk.Frame(alerts_area)
        right = ttk.Frame(alerts_area)
        alerts_area.add(left, weight=3)
        alerts_area.add(right, weight=2)

        ttk.Label(left, text="A traiter en priorite", style="SectionTitle.TLabel").pack(anchor="w")
        self.urgent_tasks_tree = self._create_tree(
            left,
            columns=[
                ("alert", "Alerte", 100),
                ("project", "Projet", 160),
                ("title", "Tache", 230),
                ("assignee", "Responsables", 170),
                ("due", "Echeance", 115),
                ("progress", "Avancement", 90),
            ],
            height=8,
        )
        self.urgent_tasks_tree.pack(fill="both", expand=True, pady=(10, 0))
        self.urgent_tasks_tree.tree.bind(
            "<Double-1>", lambda _event: self._open_task_from_dashboard()
        )

        ttk.Label(right, text="Prochaines echeances", style="SectionTitle.TLabel").pack(anchor="w")
        self.dashboard_deadlines_tree = self._create_tree(
            right,
            columns=[
                ("date", "Date", 105),
                ("type", "Type", 125),
                ("item", "Objet", 210),
                ("context", "Projet / personne", 150),
            ],
            height=8,
        )
        self.dashboard_deadlines_tree.pack(fill="both", expand=True, pady=(10, 0))

        ttk.Label(
            portfolio_area,
            text="Portefeuille des projets actifs",
            style="SectionTitle.TLabel",
        ).pack(anchor="w")
        self.portfolio_tree = self._create_tree(
            portfolio_area,
            columns=[
                ("project", "Projet", 220),
                ("owner", "Responsables", 190),
                ("status", "Statut", 110),
                ("progress", "Avancement", 95),
                ("open_tasks", "Taches ouvertes", 105),
                ("blocked", "Bloquees", 80),
                ("next_milestone", "Prochain jalon", 210),
                ("commercial", "Echeance commerciale", 140),
            ],
            height=7,
        )
        self.portfolio_tree.pack(fill="both", expand=True, pady=(10, 0))
        self.portfolio_tree.tree.bind(
            "<Double-1>", lambda _event: self._open_project_from_dashboard()
        )

        dashboard_page.columnconfigure(0, weight=1)
        self.dashboard_tab.columnconfigure(0, weight=1)
        self.dashboard_tab.rowconfigure(0, weight=1)
        self._bind_dashboard_mousewheel(dashboard_page)

    def _build_projects_tab(self):
        toolbar = ttk.Frame(self.projects_tab)
        toolbar.pack(fill="x")
        ttk.Button(toolbar, text="Nouveau projet", command=self.add_project).pack(side="left")
        ttk.Button(toolbar, text="Modifier", command=self.edit_project).pack(side="left", padx=(8, 0))
        ttk.Button(toolbar, text="Supprimer", command=self.delete_project).pack(side="left", padx=(8, 0))
        ttk.Button(toolbar, text="Ouvrir dossier", command=self.open_selected_project_folder).pack(side="left", padx=(8, 0))

        self.projects_tree = self._create_tree(
            self.projects_tab,
            columns=[
                ("name", "Projet", 220),
                ("client", "Client", 160),
                ("owner", "Responsables", 180),
                ("status", "Statut", 110),
                ("start", "Debut", 115),
                ("due", "Echeance", 115),
                ("commercial", "Echeance commerciale", 135),
                ("progress", "Avancement", 90),
                ("blockers", "Blocages", 260),
            ],
            height=20,
        )
        self.projects_tree.pack(fill="both", expand=True, pady=(12, 0))
        self.projects_tree.bind("<<TreeviewSelect>>", lambda _event: self.on_project_selected())

    def _build_tasks_tab(self):
        filters = ttk.Frame(self.tasks_tab)
        filters.pack(fill="x")
        ttk.Label(filters, text="Projet").pack(side="left")
        self.task_project_combo = ttk.Combobox(
            filters,
            textvariable=self.task_filter_project,
            state="readonly",
            width=24,
        )
        self.task_project_combo.pack(side="left", padx=(8, 18))
        ttk.Label(filters, text="Collaborateur").pack(side="left")
        self.task_assignee_combo = ttk.Combobox(
            filters,
            textvariable=self.task_filter_assignee,
            state="readonly",
            width=24,
        )
        self.task_assignee_combo.pack(side="left", padx=(8, 18))
        ttk.Label(filters, text="Statut").pack(side="left")
        self.task_status_combo = ttk.Combobox(
            filters,
            textvariable=self.task_filter_status,
            state="readonly",
            width=18,
        )
        self.task_status_combo.pack(side="left", padx=(8, 18))
        ttk.Button(filters, text="Filtrer", command=self.refresh_tasks_tree).pack(side="left")
        ttk.Button(filters, text="Tout voir", command=self.reset_task_filters).pack(side="left", padx=(8, 0))

        toolbar = ttk.Frame(self.tasks_tab)
        toolbar.pack(fill="x", pady=(12, 0))
        ttk.Button(toolbar, text="Nouvelle tache", command=self.add_task).pack(side="left")
        ttk.Button(toolbar, text="Nouveau jalon", command=self.add_milestone).pack(side="left", padx=(8, 0))
        ttk.Button(toolbar, text="Modifier", command=self.edit_task).pack(side="left", padx=(8, 0))
        ttk.Button(toolbar, text="Supprimer", command=self.delete_task).pack(side="left", padx=(8, 0))

        self.tasks_tree = self._create_tree(
            self.tasks_tab,
            columns=[
                ("project", "Projet", 180),
                ("task_type", "Type", 90),
                ("title", "Tache", 260),
                ("assignee", "Assignes", 170),
                ("status", "Statut", 100),
                ("priority", "Priorite", 90),
                ("start", "Debut", 115),
                ("due", "Echeance", 115),
                ("dependencies", "Depend de", 180),
                ("progress", "Avancement", 90),
                ("blocker", "Blocage", 220),
                ("updated", "Maj", 150),
            ],
            height=20,
        )
        self.tasks_tree.pack(fill="both", expand=True, pady=(12, 0))

    def _build_team_tab(self):
        toolbar = ttk.Frame(self.team_tab)
        toolbar.pack(fill="x")
        ttk.Button(toolbar, text="Nouveau collaborateur", command=self.add_employee).pack(side="left")
        ttk.Button(toolbar, text="Modifier", command=self.edit_employee).pack(side="left", padx=(8, 0))
        ttk.Button(toolbar, text="Supprimer", command=self.delete_employee).pack(side="left", padx=(8, 0))

        self.employees_tree = self._create_tree(
            self.team_tab,
            columns=[
                ("name", "Nom", 180),
                ("role", "Role", 170),
                ("email", "Email", 220),
                ("phone", "Telephone", 140),
                ("active", "Actif", 80),
                ("updated", "Maj", 140),
            ],
            height=20,
        )
        self.employees_tree.pack(fill="both", expand=True, pady=(12, 0))

    def _build_agenda_tab(self):
        toolbar = ttk.Frame(self.agenda_tab)
        toolbar.grid(row=0, column=0, sticky="ew")
        ttk.Button(toolbar, text="Nouvelle indisponibilite", command=self.add_unavailability).pack(side="left")
        ttk.Button(toolbar, text="Nouveau RDV entreprise", command=self.add_company_meeting).pack(side="left", padx=(8, 0))
        ttk.Button(toolbar, text="Modifier", command=self.edit_event).pack(side="left", padx=(8, 0))
        ttk.Button(toolbar, text="Supprimer", command=self.delete_event).pack(side="left", padx=(8, 0))

        navigator = ttk.Frame(self.agenda_tab)
        navigator.grid(row=1, column=0, sticky="ew", pady=(12, 10))
        ttk.Button(navigator, text="< Mois precedent", command=self._agenda_previous_month).pack(
            side="left"
        )
        ttk.Button(navigator, text="Aujourd'hui", command=self._show_agenda_today).pack(
            side="left", padx=8
        )
        ttk.Button(navigator, text="Mois suivant >", command=self._agenda_next_month).pack(
            side="left"
        )
        ttk.Label(
            navigator,
            textvariable=self.agenda_month_label,
            style="SectionTitle.TLabel",
        ).pack(side="left", padx=(24, 0))

        agenda_content = ttk.Panedwindow(self.agenda_tab, orient="horizontal")
        agenda_content.grid(row=2, column=0, sticky="nsew")

        calendar_panel = tk.Frame(agenda_content, bg=TIMELINE_BG, bd=1, relief="solid")
        details_panel = ttk.Frame(agenda_content, padding=(12, 0, 0, 0))
        agenda_content.add(calendar_panel, weight=4)
        agenda_content.add(details_panel, weight=2)

        self.agenda_canvas = tk.Canvas(
            calendar_panel,
            bg=TIMELINE_BG,
            highlightthickness=0,
            width=850,
            height=560,
        )
        self.agenda_canvas.pack(fill="both", expand=True)
        self.agenda_canvas.bind("<Configure>", lambda _event: self.render_agenda_calendar())
        self.agenda_canvas.bind("<Button-1>", self._on_agenda_calendar_click)

        ttk.Label(
            details_panel,
            text="Evenements du jour",
            style="SectionTitle.TLabel",
        ).pack(anchor="w")
        ttk.Label(
            details_panel,
            textvariable=self.agenda_day_summary,
            style="SubHeader.TLabel",
            wraplength=360,
        ).pack(anchor="w", pady=(4, 10))
        self.events_tree = self._create_tree(
            details_panel,
            columns=[
                ("event_type", "Type", 120),
                ("title", "Intitule", 190),
                ("employee", "Collaborateur", 140),
                ("dates", "Periode", 170),
            ],
            height=15,
        )
        self.events_tree.pack(fill="both", expand=True)
        self.events_tree.tree.bind("<Double-1>", lambda _event: self.edit_event())
        ttk.Label(
            details_panel,
            text="Cliquez sur un jour du calendrier. Double-cliquez sur un evenement pour le modifier.",
            foreground=TEXT_MUTED,
            wraplength=360,
        ).pack(anchor="w", pady=(10, 0))

        self.agenda_tab.columnconfigure(0, weight=1)
        self.agenda_tab.rowconfigure(2, weight=1)

    def _build_timeline_tab(self):
        header = ttk.Frame(self.timeline_tab)
        header.grid(row=0, column=0, sticky="ew")
        ttk.Label(header, text="Planning detaille / Gantt", style="SectionTitle.TLabel").pack(
            side="left"
        )
        ttk.Button(
            header,
            text="Revenir a la vue societe",
            command=self.reset_timeline_filters,
        ).pack(side="right")

        selector = ttk.Frame(self.timeline_tab)
        selector.grid(row=1, column=0, sticky="ew", pady=(10, 0))
        ttk.Label(selector, text="Vue").grid(row=0, column=0, sticky="w")
        self.timeline_project_combo = ttk.Combobox(
            selector,
            textvariable=self.selected_project_id,
            state="readonly",
            width=28,
        )
        self.timeline_project_combo.grid(row=0, column=1, sticky="ew", padx=(8, 18))
        ttk.Label(selector, text="Horizon").grid(row=0, column=2, sticky="w")
        self.timeline_horizon_combo = ttk.Combobox(
            selector,
            textvariable=self.timeline_horizon,
            state="readonly",
            width=16,
        )
        self.timeline_horizon_combo.grid(row=0, column=3, sticky="w", padx=(8, 18))
        ttk.Button(selector, text="Actualiser la vue", command=self.render_timeline).grid(
            row=0, column=4, sticky="w"
        )

        ttk.Label(selector, text="Collaborateur").grid(row=1, column=0, sticky="w", pady=(8, 0))
        self.timeline_assignee_combo = ttk.Combobox(
            selector,
            textvariable=self.timeline_assignee_filter,
            state="readonly",
            width=24,
        )
        self.timeline_assignee_combo.grid(
            row=1, column=1, sticky="ew", padx=(8, 18), pady=(8, 0)
        )
        ttk.Label(selector, text="Statut").grid(row=1, column=2, sticky="w", pady=(8, 0))
        self.timeline_status_combo = ttk.Combobox(
            selector,
            textvariable=self.timeline_status_filter,
            state="readonly",
            width=18,
        )
        self.timeline_status_combo.grid(
            row=1, column=3, sticky="w", padx=(8, 18), pady=(8, 0)
        )
        selector.columnconfigure(1, weight=1)

        ttk.Label(
            self.timeline_tab,
            textvariable=self.timeline_summary,
            style="SubHeader.TLabel",
            wraplength=1240,
        ).grid(row=2, column=0, sticky="w", pady=(8, 8))

        planning_legend = self._build_status_legend(self.timeline_tab, columns=4)
        planning_legend.grid(row=3, column=0, sticky="w", pady=(0, 10))

        canvas_frame = ttk.Frame(self.timeline_tab)
        canvas_frame.grid(row=4, column=0, sticky="nsew")

        self.timeline_labels_canvas = tk.Canvas(
            canvas_frame,
            bg=TIMELINE_BG,
            highlightthickness=0,
            width=410,
        )
        self.timeline_canvas = tk.Canvas(
            canvas_frame, bg=TIMELINE_BG, highlightthickness=0
        )
        self.timeline_scroll_x = ttk.Scrollbar(
            canvas_frame, orient="horizontal", command=self.timeline_canvas.xview
        )
        self.timeline_scroll_y = ttk.Scrollbar(
            canvas_frame, orient="vertical", command=self._scroll_timeline_vertical
        )
        self.timeline_labels_canvas.configure(
            yscrollcommand=self.timeline_scroll_y.set,
        )
        self.timeline_canvas.configure(
            xscrollcommand=self.timeline_scroll_x.set,
            yscrollcommand=self.timeline_scroll_y.set,
        )
        self.timeline_labels_canvas.grid(row=0, column=0, sticky="nsew")
        ttk.Separator(canvas_frame, orient="vertical").grid(row=0, column=1, sticky="ns")
        self.timeline_canvas.grid(row=0, column=2, sticky="nsew")
        self.timeline_scroll_y.grid(row=0, column=3, sticky="ns")
        self.timeline_scroll_x.grid(row=1, column=2, sticky="ew")
        canvas_frame.columnconfigure(2, weight=1)
        canvas_frame.rowconfigure(0, weight=1)
        self._bind_timeline_mousewheel(self.timeline_labels_canvas)
        self._bind_timeline_mousewheel(self.timeline_canvas)

        self.timeline_tab.columnconfigure(0, weight=1)
        self.timeline_tab.rowconfigure(4, weight=1)

    def _build_status_legend(self, parent, columns: int | None = None):
        legend = ttk.Frame(parent)
        items = []
        for status in ["A faire", "En cours", "Bloque", "En validation", "Termine"]:
            item = ttk.Frame(legend)
            swatch = tk.Canvas(item, width=18, height=12, highlightthickness=0, bg="#F3EFE7")
            swatch.create_rectangle(
                0,
                1,
                18,
                11,
                fill=STATUS_COLORS.get(status, "#64748B"),
                outline="",
            )
            swatch.pack(side="left")
            ttk.Label(item, text=status).pack(side="left", padx=(6, 0))
            items.append(item)

        marker_item = ttk.Frame(legend)
        marker = tk.Canvas(marker_item, width=18, height=12, highlightthickness=0, bg="#F3EFE7")
        marker.create_polygon(9, 0, 18, 6, 9, 12, 0, 6, fill=COMMERCIAL_MARKER, outline="")
        marker.pack(side="left")
        ttk.Label(marker_item, text="Echeance commerciale").pack(side="left", padx=(6, 0))
        items.append(marker_item)

        milestone_item = ttk.Frame(legend)
        milestone = tk.Canvas(milestone_item, width=18, height=12, highlightthickness=0, bg="#F3EFE7")
        milestone.create_polygon(9, 0, 18, 6, 9, 12, 0, 6, fill="#1D4ED8", outline="")
        milestone.pack(side="left")
        ttk.Label(milestone_item, text="Jalon").pack(side="left", padx=(6, 0))
        items.append(milestone_item)

        for label, color in EVENT_COLORS.items():
            event_item = ttk.Frame(legend)
            swatch = tk.Canvas(event_item, width=18, height=12, highlightthickness=0, bg="#F3EFE7")
            swatch.create_rectangle(0, 1, 18, 11, fill=color, outline="")
            swatch.pack(side="left")
            ttk.Label(event_item, text=label).pack(side="left", padx=(6, 0))
            items.append(event_item)

        for index, item in enumerate(items):
            if columns:
                item.grid(
                    row=index // columns,
                    column=index % columns,
                    sticky="w",
                    padx=(0, 18),
                    pady=(0, 5),
                )
            else:
                item.pack(side="left", padx=(0, 14))
        return legend

    def _create_tree(self, parent, columns: list[tuple[str, str, int]], height: int = 14):
        wrapper = ttk.Frame(parent)
        tree = ttk.Treeview(
            wrapper,
            columns=[key for key, _label, _width in columns],
            show="headings",
            height=height,
        )
        for key, label, width in columns:
            tree.heading(key, text=label)
            tree.column(key, width=width, anchor="w")

        scroll_y = ttk.Scrollbar(wrapper, orient="vertical", command=tree.yview)
        scroll_x = ttk.Scrollbar(wrapper, orient="horizontal", command=tree.xview)
        tree.configure(
            yscrollcommand=scroll_y.set,
            xscrollcommand=scroll_x.set,
        )

        tree.grid(row=0, column=0, sticky="nsew")
        scroll_y.grid(row=0, column=1, sticky="ns")
        scroll_x.grid(row=1, column=0, sticky="ew")
        wrapper.columnconfigure(0, weight=1)
        wrapper.rowconfigure(0, weight=1)
        wrapper.tree = tree
        return wrapper

    def _refresh_dashboard_scrollregion(self, _event=None):
        if hasattr(self, "dashboard_canvas"):
            self.dashboard_canvas.configure(
                scrollregion=self.dashboard_canvas.bbox("all")
            )

    def _resize_dashboard_page(self, event):
        self.dashboard_canvas.itemconfigure(
            self.dashboard_page_window,
            width=max(event.width, 720),
        )
        self._refresh_dashboard_scrollregion()

    def _bind_dashboard_mousewheel(self, parent):
        def scroll_dashboard(event):
            direction = -1 if event.delta > 0 else 1
            self.dashboard_canvas.yview_scroll(direction * 3, "units")
            return "break"

        self.dashboard_canvas.bind("<MouseWheel>", scroll_dashboard)
        for widget in self._widget_descendants(parent):
            if isinstance(widget, (ttk.Treeview, tk.Listbox, tk.Text, tk.Canvas)):
                continue
            widget.bind("<MouseWheel>", scroll_dashboard)

    def _widget_descendants(self, parent):
        for child in parent.winfo_children():
            yield child
            yield from self._widget_descendants(child)

    def configure_application(self, first_run: bool = False):
        dialog = SetupDialog(self.root, self.config)
        if dialog.result is None:
            if first_run:
                self.root.destroy()
            return

        self.config.company_name = dialog.result["company_name"]
        self.config.user_name = dialog.result["user_name"]
        self.config.shared_data_folder = dialog.result["shared_data_folder"]
        save_config(self.config)
        self.activate_repository()

    def activate_repository(self):
        try:
            self.repository = CsvRepository(self.config.shared_data_folder)
            self.repository.initialize()
        except Exception as exc:
            # Sans depot utilisable, il ne doit rester aucun depot pointant sur le
            # nouveau dossier alors que le verrou pointe encore sur l'ancien.
            self.repository = None
            messagebox.showerror(APP_NAME, f"Impossible d'initialiser le dossier partage.\n\n{exc}")
            return

        if self.edit_lock is not None:
            self.edit_lock.release()
        self.edit_lock = EditLock(self.config.shared_data_folder, self.config.user_name)
        # Les prises automatiques en cours concernaient l'ancien verrou.
        self._auto_lock_stack = []
        self._notified_requests = set()

        self.subtitle_label.configure(
            text=(
                f"{self.config.company_name} - dossier partage: "
                f"{self.config.shared_data_folder}"
            )
        )
        self._check_app_version()

        # Le verrou distant depend du depot : il se reconstruit avec lui. La
        # verification part en arriere-plan pour que la fenetre s'affiche tout
        # de suite ; l'assistant de configuration ne s'ouvre jamais tout seul.
        self._build_proton()
        self.root.after(200, self._check_collaboration_async)

        self.status_message.set("Configuration chargee.")
        self.refresh_all()

    def refresh_all(self):
        if not self.repository:
            return
        try:
            self.projects = self.repository.list_projects()
            self.tasks = self.repository.list_tasks()
            self.employees = self.repository.list_employees()
            self.events = self.repository.list_events()
            self.activity = self.repository.list_activity()
        except Exception as exc:
            messagebox.showerror(APP_NAME, f"Lecture impossible du dossier partage.\n\n{exc}")
            return

        self.project_lookup = {item["project_id"]: item for item in self.projects}
        self.employee_lookup = {item["employee_id"]: item for item in self.employees}
        self.tasks_by_project = {}
        for task in self.tasks:
            self.tasks_by_project.setdefault(task.get("project_id", ""), []).append(task)

        self.refresh_metrics()
        self.refresh_dashboard_tables()
        self.refresh_projects_tree()
        self.refresh_tasks_filters()
        self.refresh_tasks_tree()
        self.refresh_employees_tree()
        self.refresh_events_tree()
        self.refresh_timeline_selector()
        self.render_timeline()
        self.last_refresh_label.configure(
            text=f"Derniere actualisation: {datetime.now().strftime('%d/%m/%Y %H:%M:%S')}"
        )
        self.status_message.set("Donnees rechargees avec succes.")
        self.refresh_lock_banner()

    def refresh_metrics(self):
        today = date.today()
        active_projects = sum(
            1 for project in self.projects if project.get("status") != "Termine"
        )
        open_tasks = [task for task in self.tasks if task.get("status") != "Termine"]
        overdue_tasks = sum(
            1
            for task in open_tasks
            if (parse_date(task.get("due_date", "")) or date.max) < today
        )
        blocked_tasks = sum(1 for task in open_tasks if self._task_is_blocked(task))
        due_soon = sum(
            1
            for task in open_tasks
            if today
            <= (parse_date(task.get("due_date", "")) or date.max)
            <= today + timedelta(days=7)
        )
        agenda_today = len(self._agenda_events_for_day(today))
        labels = [
            ("Projets actifs", active_projects),
            ("Taches en retard", overdue_tasks),
            ("Taches bloquees", blocked_tasks),
            ("Echeances a 7 jours", due_soon),
            ("Agenda aujourd'hui", agenda_today),
        ]
        for card, (title, value) in zip(self.metric_cards, labels):
            card.title_label.configure(text=title)
            card.value_label.configure(text=str(value))

    def refresh_dashboard_tables(self):
        urgent_tree = self.urgent_tasks_tree.tree
        self._clear_tree(urgent_tree)

        today = date.today()
        urgent_rows = []
        for task in self.tasks:
            due_date = parse_date(task.get("due_date", ""))
            if not due_date:
                continue
            if task.get("status") == "Termine":
                continue
            if due_date <= today + timedelta(days=10) or task.get("status") == "Bloque":
                urgent_rows.append(task)

        urgent_rows.sort(
            key=lambda item: (
                0 if self._task_is_blocked(item) else 1,
                parse_date(item.get("due_date", "")) or date.max,
            )
        )

        for task in urgent_rows[:25]:
            project = self.project_lookup.get(task.get("project_id", ""), {})
            due_date = parse_date(task.get("due_date", ""))
            if self._task_is_blocked(task):
                alert = "BLOQUEE"
            elif due_date and due_date < today:
                alert = "EN RETARD"
            else:
                alert = "A ECHEANCE"
            urgent_tree.insert(
                "",
                "end",
                iid=task["task_id"],
                values=(
                    alert,
                    project.get("name", ""),
                    task.get("title", ""),
                    self._people_names(task.get("assignee_id", ""), limit=2),
                    format_date_display(task.get("due_date", "")),
                    f"{task.get('progress', '0')}%",
                ),
                tags=(alert,),
            )

        urgent_tree.tag_configure("BLOQUEE", background="#FEE2E2")
        urgent_tree.tag_configure("EN RETARD", background="#FFF1F2")
        urgent_tree.tag_configure("A ECHEANCE", background="#FFFBEB")

        deadline_rows = []
        horizon = today + timedelta(days=30)
        for task in self.tasks:
            if task.get("status") == "Termine":
                continue
            due_date = parse_date(task.get("due_date", ""))
            if due_date and today <= due_date <= horizon:
                project = self.project_lookup.get(task.get("project_id", ""), {})
                deadline_rows.append(
                    (
                        due_date,
                        "Jalon" if task.get("task_type") == "Jalon" else "Tache",
                        task.get("title", ""),
                        project.get("name", ""),
                    )
                )
        for project in self.projects:
            commercial_due = parse_date(project.get("commercial_due_date", ""))
            if commercial_due and today <= commercial_due <= horizon:
                deadline_rows.append(
                    (
                        commercial_due,
                        "Commercial",
                        project.get("name", ""),
                        project.get("client", ""),
                    )
                )
        for event in self.events:
            start_date = parse_date(event.get("start_date", ""))
            if start_date and today <= start_date <= horizon:
                employee = self.employee_lookup.get(event.get("employee_id", ""), {})
                deadline_rows.append(
                    (
                        start_date,
                        "RDV" if event.get("event_type") == "Rendez-vous entreprise" else "Indispo",
                        event.get("title", ""),
                        employee.get("name", "") or event.get("location", ""),
                    )
                )

        deadlines_tree = self.dashboard_deadlines_tree.tree
        self._clear_tree(deadlines_tree)
        for due_date, item_type, item, context in sorted(deadline_rows)[:30]:
            deadlines_tree.insert(
                "",
                "end",
                values=(
                    format_date_display(due_date.strftime("%Y-%m-%d")),
                    item_type,
                    item,
                    context,
                ),
            )

        portfolio_tree = self.portfolio_tree.tree
        self._clear_tree(portfolio_tree)
        for project in sorted(self.projects, key=self._project_sort_key):
            if project.get("status") == "Termine":
                continue
            project_tasks = self.tasks_by_project.get(project.get("project_id", ""), [])
            open_tasks = [task for task in project_tasks if task.get("status") != "Termine"]
            blocked_count = sum(1 for task in open_tasks if self._task_is_blocked(task))
            milestones = [
                task
                for task in open_tasks
                if task.get("task_type") == "Jalon"
                and parse_date(task.get("due_date", ""))
                and parse_date(task.get("due_date", "")) >= today
            ]
            next_milestone = min(
                milestones,
                key=lambda item: parse_date(item.get("due_date", "")) or date.max,
                default=None,
            )
            milestone_label = ""
            if next_milestone:
                milestone_label = (
                    f"{next_milestone.get('title', '')} - "
                    f"{format_date_display(next_milestone.get('due_date', ''))}"
                )
            portfolio_tree.insert(
                "",
                "end",
                iid=project["project_id"],
                values=(
                    project.get("name", ""),
                    self._people_names(project.get("owner_id", ""), limit=2),
                    project.get("status", ""),
                    f"{project.get('progress', '0')}%",
                    len(open_tasks),
                    blocked_count,
                    milestone_label,
                    format_date_display(project.get("commercial_due_date", "")),
                ),
                tags=("blocked",) if blocked_count else (),
            )
        portfolio_tree.tag_configure("blocked", background="#FFF1F2")

    def refresh_projects_tree(self):
        tree = self.projects_tree.tree
        self._clear_tree(tree)
        for project in sorted(self.projects, key=lambda item: item.get("name", "").lower()):
            tree.insert(
                "",
                "end",
                iid=project["project_id"],
                values=(
                    project.get("name", ""),
                    project.get("client", ""),
                    self._people_names(project.get("owner_id", "")),
                    project.get("status", ""),
                    format_date_display(project.get("start_date", "")),
                    format_date_display(project.get("due_date", "")),
                    format_date_display(project.get("commercial_due_date", "")),
                    f"{project.get('progress', '0')}%",
                    project.get("blockers", ""),
                ),
                tags=(project.get("status", ""),),
            )

        for status, color in STATUS_COLORS.items():
            tree.tag_configure(status, background=self._soften_color(color))

    def refresh_tasks_filters(self):
        project_labels = ["Tous les projets"] + [item.get("name", "") for item in self.projects]
        employee_labels = ["Tous les collaborateurs"] + [
            item.get("name", "") for item in self.employees if item.get("active", "Oui") == "Oui"
        ]
        status_labels = ["Tous les statuts"] + TASK_STATUSES

        self.task_project_combo.configure(values=project_labels)
        self.task_assignee_combo.configure(values=employee_labels)
        self.task_status_combo.configure(values=status_labels)

        if self.task_filter_project.get() not in project_labels:
            self.task_filter_project.set("Tous les projets")
        if self.task_filter_assignee.get() not in employee_labels:
            self.task_filter_assignee.set("Tous les collaborateurs")
        if self.task_filter_status.get() not in status_labels:
            self.task_filter_status.set("Tous les statuts")

    def refresh_tasks_tree(self):
        tree = self.tasks_tree.tree
        self._clear_tree(tree)

        filtered = list(self.tasks)
        if self.task_filter_project.get() != "Tous les projets":
            target_project = self.task_filter_project.get()
            filtered = [
                item
                for item in filtered
                if self.project_lookup.get(item.get("project_id", ""), {}).get("name", "")
                == target_project
            ]
        if self.task_filter_assignee.get() != "Tous les collaborateurs":
            target_assignee = self.task_filter_assignee.get()
            filtered = [
                item
                for item in filtered
                if self._person_matches(item.get("assignee_id", ""), target_assignee)
            ]
        if self.task_filter_status.get() != "Tous les statuts":
            filtered = [
                item
                for item in filtered
                if item.get("status", "") == self.task_filter_status.get()
            ]

        filtered.sort(
            key=lambda item: (
                parse_date(item.get("due_date", "")) or date.max,
                item.get("title", "").lower(),
            )
        )

        for task in filtered:
            project = self.project_lookup.get(task.get("project_id", ""), {})
            tree.insert(
                "",
                "end",
                iid=task["task_id"],
                values=(
                    project.get("name", ""),
                    task.get("task_type", "Tache"),
                    task.get("title", ""),
                    self._people_names(task.get("assignee_id", "")),
                    task.get("status", ""),
                    task.get("priority", ""),
                    format_date_display(task.get("start_date", "")),
                    format_date_display(task.get("due_date", "")),
                    self._dependency_summary(task),
                    f"{task.get('progress', '0')}%",
                    task.get("blocker", ""),
                    format_datetime_display(task.get("updated_at", "")),
                ),
                tags=(task.get("status", ""),),
            )

        for status, color in STATUS_COLORS.items():
            tree.tag_configure(status, background=self._soften_color(color))

    def refresh_employees_tree(self):
        tree = self.employees_tree.tree
        self._clear_tree(tree)
        for employee in sorted(self.employees, key=lambda item: item.get("name", "").lower()):
            tree.insert(
                "",
                "end",
                iid=employee["employee_id"],
                values=(
                    employee.get("name", ""),
                    employee.get("role", ""),
                    employee.get("email", ""),
                    employee.get("phone", ""),
                    employee.get("active", "Oui"),
                    format_datetime_display(employee.get("updated_at", "")),
                ),
            )

    def refresh_events_tree(self):
        tree = self.events_tree.tree
        self._clear_tree(tree)
        selected_date = self.agenda_selected_date
        day_events = self._agenda_events_for_day(selected_date)
        self.agenda_day_summary.set(
            f"{format_date_display(selected_date.strftime('%Y-%m-%d'))} - "
            f"{len(day_events)} evenement(s)"
        )
        for event in day_events:
            employee = self.employee_lookup.get(event.get("employee_id", ""), {})
            tree.insert(
                "",
                "end",
                iid=event["event_id"],
                values=(
                    event.get("event_type", ""),
                    event.get("title", ""),
                    employee.get("name", ""),
                    (
                        f"{format_date_display(event.get('start_date', ''))} -> "
                        f"{format_date_display(event.get('end_date', ''))}"
                    ),
                ),
            )
        self.render_agenda_calendar()

    def refresh_timeline_selector(self):
        choices = ["Activite societe"] + [project.get("name", "") for project in self.projects]
        self.timeline_project_combo.configure(values=choices)
        if self.selected_project_id.get() not in choices:
            self.selected_project_id.set(choices[0] if choices else "")

        horizon_values = ["30 jours", "60 jours", "90 jours", "180 jours", "Toutes les dates"]
        self.timeline_horizon_combo.configure(values=horizon_values)
        if self.timeline_horizon.get() not in horizon_values:
            self.timeline_horizon.set("Toutes les dates")

        assignee_values = ["Tous les collaborateurs"] + [
            item.get("name", "") for item in self.employees if item.get("active", "Oui") == "Oui"
        ]
        self.timeline_assignee_combo.configure(values=assignee_values)
        if self.timeline_assignee_filter.get() not in assignee_values:
            self.timeline_assignee_filter.set("Tous les collaborateurs")

        status_values = ["Tous les statuts"] + TASK_STATUSES
        self.timeline_status_combo.configure(values=status_values)
        if self.timeline_status_filter.get() not in status_values:
            self.timeline_status_filter.set("Tous les statuts")

    def render_dashboard_gantt(self):
        canvas = self.dashboard_gantt_canvas
        canvas.delete("all")

        rows = []
        for project in sorted(self.projects, key=self._project_sort_key):
            bounds = self._project_schedule_window(project)
            related_tasks = self.tasks_by_project.get(project.get("project_id", ""), [])
            open_tasks = [task for task in related_tasks if task.get("status") != "Termine"]
            blocked_count = sum(1 for task in related_tasks if self._task_is_blocked(task))

            if not bounds and not related_tasks:
                continue
            if project.get("status") == "Termine" and not open_tasks:
                continue

            start_date, end_date = bounds or (date.today(), date.today())
            rows.append(
                {
                    "project": project,
                    "start_date": start_date,
                    "end_date": end_date,
                    "task_count": len(open_tasks),
                    "blocked_count": blocked_count,
                    "owner_name": self._people_names(project.get("owner_id", ""), limit=2),
                    "commercial_due": parse_date(project.get("commercial_due_date", "")),
                    "progress": self._safe_int(project.get("progress", "0")),
                }
            )

        if not rows:
            self.dashboard_gantt_summary.set(
                "Ajoutez des dates de debut ou d'echeance aux projets pour visualiser l'activite de l'entreprise."
            )
            canvas.create_text(
                24,
                28,
                anchor="nw",
                text="Aucun planning global a afficher pour l'instant.",
                fill="#334155",
                font=("Segoe UI", 12),
            )
            canvas.configure(scrollregion=(0, 0, 900, 280))
            return

        today = date.today()
        start_date = min(item["start_date"] for item in rows) - timedelta(days=4)
        latest_marker = []
        for item in rows:
            latest_marker.append(item["end_date"])
            if item["commercial_due"]:
                latest_marker.append(item["commercial_due"])
        end_date = max(latest_marker) + timedelta(days=10)
        total_days = max((end_date - start_date).days + 1, 30)
        day_width = 24 if total_days <= 45 else 16 if total_days <= 100 else 12
        left_margin = 300
        right_margin = 210
        row_height = 52
        top_margin = 52
        width = left_margin + total_days * day_width + right_margin
        height = top_margin + len(rows) * row_height + 40
        canvas.configure(scrollregion=(0, 0, width, height))

        total_open_tasks = sum(item["task_count"] for item in rows)
        total_blocked = sum(item["blocked_count"] for item in rows)
        self.dashboard_gantt_summary.set(
            f"{len(rows)} projets visibles, {total_open_tasks} taches ouvertes, {total_blocked} blocages. "
            "La barre coloree represente la plage projet et le losange orange l'echeance commerciale."
        )

        self._draw_timeline_grid(canvas, start_date, end_date, left_margin, top_margin, height, day_width)

        for index, row in enumerate(rows):
            y = top_margin + index * row_height
            if index % 2 == 0:
                canvas.create_rectangle(0, y, width, y + row_height, fill=TIMELINE_ALT, outline="")

            project = row["project"]
            fill = STATUS_COLORS.get(project.get("status", ""), "#64748B")
            bar_top = y + 10
            bar_bottom = y + 32
            x1 = self._date_to_x(row["start_date"], start_date, left_margin, day_width)
            x2 = self._date_to_x(row["end_date"] + timedelta(days=1), start_date, left_margin, day_width)

            canvas.create_text(
                18,
                y + 8,
                anchor="nw",
                text=project.get("name", ""),
                fill="#102A43",
                font=("Segoe UI Semibold", 11),
            )
            meta = f"{row['owner_name'] or 'Sans responsable'}  |  {row['task_count']} taches ouvertes"
            if row["blocked_count"]:
                meta += f"  |  {row['blocked_count']} bloquees"
            canvas.create_text(
                18,
                y + 28,
                anchor="nw",
                text=meta,
                fill=TEXT_MUTED,
                font=("Segoe UI", 9),
            )

            self._draw_progress_bar(
                canvas,
                x1,
                bar_top,
                x2,
                bar_bottom,
                row["progress"],
                fill,
            )
            if x2 - x1 > 90:
                canvas.create_text(
                    x1 + 10,
                    y + 21,
                    anchor="w",
                    text=f"{row['progress']}%",
                    fill="white",
                    font=("Segoe UI", 9, "bold"),
                )
            else:
                canvas.create_text(
                    x2 + 8,
                    y + 21,
                    anchor="w",
                    text=f"{row['progress']}%",
                    fill=fill,
                    font=("Segoe UI", 9, "bold"),
                )

            if row["commercial_due"]:
                marker_x = self._date_to_x(row["commercial_due"], start_date, left_margin, day_width) + day_width // 2
                canvas.create_polygon(
                    marker_x,
                    y + 2,
                    marker_x + 8,
                    y + 10,
                    marker_x,
                    y + 18,
                    marker_x - 8,
                    y + 10,
                    fill=COMMERCIAL_MARKER,
                    outline="",
                )

            right_text = project.get("status", "")
            if row["blocked_count"]:
                right_text += "  |  Blocage"
            canvas.create_text(
                width - right_margin + 16,
                y + 18,
                anchor="nw",
                text=right_text,
                fill="#334155",
                font=("Segoe UI", 10, "bold"),
            )

        if start_date <= today <= end_date:
            x_today = self._date_to_x(today, start_date, left_margin, day_width)
            canvas.create_line(x_today, top_margin - 18, x_today, height - 24, fill="#DC2626", width=2)
            canvas.create_text(
                x_today + 5,
                18,
                anchor="nw",
                text="Aujourd'hui",
                fill="#B91C1C",
                font=("Segoe UI", 9, "bold"),
            )

    def render_timeline(self):
        canvas = self.timeline_canvas
        labels_canvas = self.timeline_labels_canvas
        previous_y = canvas.yview()[0] if canvas.yview() else 0
        previous_x = canvas.xview()[0] if canvas.xview() else 0
        canvas.delete("all")
        labels_canvas.delete("all")

        selected_view = self.selected_project_id.get()
        if not selected_view:
            labels_canvas.create_text(
                30,
                30,
                anchor="nw",
                text="Choisissez une vue pour afficher le planning detaille.",
                fill="#334155",
                font=("Segoe UI", 12),
            )
            labels_canvas.configure(scrollregion=(0, 0, 410, 300))
            canvas.configure(scrollregion=(0, 0, 800, 300))
            return

        selected_project = None
        if selected_view != "Activite societe":
            selected_project = next(
                (item for item in self.projects if item.get("name") == selected_view),
                None,
            )

        view_start, view_end, horizon_text = self._timeline_view_window(selected_project)
        rows = self._collect_timeline_rows(selected_project, view_start, view_end)
        if not rows:
            self.timeline_summary.set(
                "Aucune ligne visible pour les filtres choisis. Essayez un horizon plus large ou supprimez un filtre."
            )
            labels_canvas.create_text(
                30,
                30,
                anchor="nw",
                text="Aucune activite visible pour les filtres choisis.",
                fill="#334155",
                font=("Segoe UI", 12),
            )
            labels_canvas.configure(scrollregion=(0, 0, 410, 300))
            canvas.configure(scrollregion=(0, 0, 800, 300))
            return

        total_days = max((view_end - view_start).days + 1, 30)
        if total_days <= 45:
            day_width = 26
        elif total_days <= 100:
            day_width = 18
        elif total_days <= 220:
            day_width = 12
        elif total_days <= 400:
            day_width = 8
        else:
            day_width = 5
        left_margin = 20
        labels_width = 410
        top_margin = 64
        row_height = 44
        width = left_margin + total_days * day_width + 120
        height = top_margin + len(rows) * row_height + 60
        canvas.configure(scrollregion=(0, 0, width, height))
        labels_canvas.configure(scrollregion=(0, 0, labels_width, height))

        mode_text = selected_view if selected_view != "Activite societe" else "Vue societe"
        self.timeline_summary.set(
            f"{mode_text}  |  {horizon_text}  |  {len(rows)} lignes. "
            "Molette : defilement vertical. Maj + molette : defilement horizontal."
        )

        labels_canvas.create_rectangle(
            0,
            0,
            labels_width,
            top_margin,
            fill="#EFE8DD",
            outline="",
        )
        labels_canvas.create_text(
            16,
            18,
            anchor="nw",
            text="Projets, taches et agenda",
            fill="#102A43",
            font=("Segoe UI", 12, "bold"),
        )
        self._draw_timeline_grid(canvas, view_start, view_end, left_margin, top_margin, height, day_width)

        today = date.today()
        if view_start <= today <= view_end:
            x_today = self._date_to_x(today, view_start, left_margin, day_width)
            canvas.create_line(x_today, top_margin - 18, x_today, height - 20, fill="#DC2626", width=2)
            canvas.create_text(
                x_today + 5,
                8,
                anchor="nw",
                text="Aujourd'hui",
                fill="#B91C1C",
                font=("Segoe UI", 9, "bold"),
            )

        task_row_positions = {}
        for index, row in enumerate(rows):
            y = top_margin + index * row_height
            if row["kind"] == "section":
                canvas.create_rectangle(0, y, width, y + row_height, fill="#DDD6C8", outline="")
                labels_canvas.create_rectangle(
                    0, y, labels_width, y + row_height, fill="#DDD6C8", outline=""
                )
                labels_canvas.create_text(
                    16,
                    y + 13,
                    anchor="nw",
                    text=row["label"],
                    fill="#102A43",
                    font=("Segoe UI Semibold", 12),
                )
            elif row["kind"] == "project":
                canvas.create_rectangle(0, y, width, y + row_height, fill=TIMELINE_GROUP, outline="")
                labels_canvas.create_rectangle(
                    0, y, labels_width, y + row_height, fill=TIMELINE_GROUP, outline=""
                )
                project = row["project"]
                labels_canvas.create_text(
                    16,
                    y + 6,
                    anchor="nw",
                    text=project.get("name", ""),
                    fill="#102A43",
                    font=("Segoe UI Semibold", 11),
                )
                secondary = (
                    f"{self._people_names(project.get('owner_id', ''), limit=2) or 'Sans responsable'}  |  "
                    f"{project.get('status', '')}  |  {row['task_count']} taches  |  "
                    f"{format_date_display(project.get('start_date', ''))} -> {format_date_display(project.get('due_date', ''))}"
                )
                labels_canvas.create_text(
                    16,
                    y + 25,
                    anchor="nw",
                    text=secondary,
                    fill=TEXT_MUTED,
                    font=("Segoe UI", 9),
                )
                fill = STATUS_COLORS.get(project.get("status", ""), "#64748B")
                x1 = self._date_to_x(row["start_date"], view_start, left_margin, day_width)
                x2 = self._date_to_x(row["end_date"] + timedelta(days=1), view_start, left_margin, day_width)
                self._draw_progress_bar(
                    canvas,
                    x1,
                    y + 8,
                    x2,
                    y + 28,
                    row["progress"],
                    fill,
                )
                if row["commercial_due"]:
                    marker_x = self._date_to_x(row["commercial_due"], view_start, left_margin, day_width) + day_width // 2
                    canvas.create_polygon(
                        marker_x,
                        y + 2,
                        marker_x + 7,
                        y + 9,
                        marker_x,
                        y + 16,
                        marker_x - 7,
                        y + 9,
                        fill=COMMERCIAL_MARKER,
                        outline="",
                    )
            elif row["kind"] == "event":
                event = row["event"]
                event_color = EVENT_COLORS.get(event.get("event_type", ""), "#475569")
                employee_name = self.employee_lookup.get(event.get("employee_id", ""), {}).get("name", "")
                canvas.create_rectangle(0, y, width, y + row_height, fill="#FBF8F2", outline="")
                labels_canvas.create_rectangle(
                    0, y, labels_width, y + row_height, fill="#FBF8F2", outline=""
                )
                labels_canvas.create_rectangle(
                    0, y, 6, y + row_height, fill=event_color, outline=""
                )
                labels_canvas.create_text(
                    20,
                    y + 6,
                    anchor="nw",
                    text=event.get("title", ""),
                    fill="#102A43",
                    font=("Segoe UI Semibold", 10),
                )
                meta = event.get("event_type", "")
                if employee_name:
                    meta += f"  |  {employee_name}"
                if event.get("location", ""):
                    meta += f"  |  {event.get('location', '')}"
                labels_canvas.create_text(
                    20,
                    y + 25,
                    anchor="nw",
                    text=meta,
                    fill=TEXT_MUTED,
                    font=("Segoe UI", 9),
                )
                x1 = self._date_to_x(row["start_date"], view_start, left_margin, day_width)
                x2 = self._date_to_x(row["end_date"] + timedelta(days=1), view_start, left_margin, day_width)
                canvas.create_rectangle(x1, y + 10, x2, y + 28, fill=self._soften_color(event_color), outline="")
                canvas.create_rectangle(x1, y + 10, x2, y + 28, outline=event_color, width=2)
            else:
                task = row["task"]
                fill = STATUS_COLORS.get(task.get("status", ""), "#64748B")
                project = row["project"]
                assignee = self._people_names(task.get("assignee_id", ""), limit=2)
                row_fill = TIMELINE_ALT if index % 2 == 0 else TIMELINE_BG
                canvas.create_rectangle(0, y, width, y + row_height, fill=row_fill, outline="")
                labels_canvas.create_rectangle(
                    0, y, labels_width, y + row_height, fill=row_fill, outline=""
                )
                labels_canvas.create_text(
                    34,
                    y + 6,
                    anchor="nw",
                    text=task.get("title", ""),
                    fill="#1F2937",
                    font=("Segoe UI", 10),
                )
                meta = f"{task.get('task_type', 'Tache')}  |  {project.get('name', '')}  |  {assignee or 'Non assigne'}  |  {task.get('status', '')}"
                if task.get("blocker"):
                    meta += "  |  Blocage"
                if self._task_dependency_ids(task):
                    meta += f"  |  {len(self._task_dependency_ids(task))} dependance(s)"
                labels_canvas.create_text(
                    34,
                    y + 25,
                    anchor="nw",
                    text=meta,
                    fill=TEXT_MUTED,
                    font=("Segoe UI", 9),
                )

                x1 = self._date_to_x(row["start_date"], view_start, left_margin, day_width)
                x2 = self._date_to_x(row["end_date"] + timedelta(days=1), view_start, left_margin, day_width)
                if task.get("task_type", "Tache") == "Jalon":
                    milestone_x = self._date_to_x(row["start_date"], view_start, left_margin, day_width) + day_width // 2
                    canvas.create_polygon(
                        milestone_x,
                        y + 8,
                        milestone_x + 10,
                        y + 18,
                        milestone_x,
                        y + 28,
                        milestone_x - 10,
                        y + 18,
                        fill="#1D4ED8",
                        outline="",
                    )
                    canvas.create_text(
                        milestone_x + 14,
                        y + 18,
                        anchor="w",
                        text="Jalon",
                        fill="#1D4ED8",
                        font=("Segoe UI", 9, "bold"),
                    )
                else:
                    self._draw_progress_bar(
                        canvas,
                        x1,
                        y + 10,
                        x2,
                        y + 28,
                        self._safe_int(task.get("progress", "0")),
                        fill,
                    )
                    canvas.create_text(
                        x2 + 8,
                        y + 18,
                        anchor="w",
                        text=f"{self._safe_int(task.get('progress', '0'))}%",
                        fill=fill,
                        font=("Segoe UI", 9, "bold"),
                    )
                task_row_positions[task["task_id"]] = {
                    "y": y,
                    "start_x": x1,
                    "end_x": x2,
                    "is_milestone": task.get("task_type", "Tache") == "Jalon",
                }

        for row in rows:
            if row.get("kind") != "task":
                continue
            task = row["task"]
            current_position = task_row_positions.get(task["task_id"])
            if not current_position:
                continue
            for dependency_id in self._task_dependency_ids(task):
                dependency_position = task_row_positions.get(dependency_id)
                if not dependency_position:
                    continue
                from_x = dependency_position["start_x"] if dependency_position["is_milestone"] else dependency_position["end_x"]
                from_y = dependency_position["y"] + 18
                to_x = current_position["start_x"]
                to_y = current_position["y"] + 18
                bend_x = from_x + 16
                canvas.create_line(from_x, from_y, bend_x, from_y, bend_x, to_y, to_x - 8, to_y, fill="#6B7280", width=2, smooth=False)
                canvas.create_polygon(
                    to_x - 8,
                    to_y,
                    to_x - 16,
                    to_y - 5,
                    to_x - 16,
                    to_y + 5,
                    fill="#6B7280",
                    outline="",
                )

        canvas.yview_moveto(previous_y)
        labels_canvas.yview_moveto(previous_y)
        canvas.xview_moveto(previous_x)

    def add_project(self):
        if not self._begin_edit():
            return
        try:
            data = self._show_project_dialog(is_new=True)
            if not data:
                return
            self._guarded_write("upsert_project", data, self.config.user_name)
            self.status_message.set("Projet enregistre.")
            self.refresh_all()
        except ConflictError as exc:
            messagebox.showwarning(APP_NAME, str(exc))
            self.refresh_all()
        finally:
            self._end_edit()

    def edit_project(self):
        project = self._get_selected_project()
        if not project:
            messagebox.showinfo(APP_NAME, "Selectionnez un projet a modifier.")
            return
        if not self._begin_edit():
            return
        try:
            data = self._show_project_dialog(project)
            if not data:
                return
            data["project_id"] = project["project_id"]
            self._guarded_write("upsert_project",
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

    def delete_project(self):
        project = self._get_selected_project()
        if not project:
            messagebox.showinfo(APP_NAME, "Selectionnez un projet a supprimer.")
            return
        if not messagebox.askyesno(
            APP_NAME,
            f"Supprimer le projet '{project.get('name', '')}' et toutes ses taches ?",
        ):
            return
        if not self._begin_edit():
            return
        try:
            self._guarded_write("delete_project",
                project["project_id"],
                self.config.user_name,
                expected_updated_at=project.get("updated_at", ""),
            )
            self.status_message.set("Projet supprime.")
            self.refresh_all()
        except ConflictError as exc:
            messagebox.showwarning(APP_NAME, str(exc))
            self.refresh_all()
        finally:
            self._end_edit()

    def add_task(self):
        if not self._begin_edit():
            return
        try:
            data = self._show_task_dialog(is_new=True)
            if not data:
                return
            self._guarded_write("upsert_task", data, self.config.user_name)
            self.status_message.set("Tache enregistree.")
            self.refresh_all()
        except ConflictError as exc:
            messagebox.showwarning(APP_NAME, str(exc))
            self.refresh_all()
        finally:
            self._end_edit()

    def add_milestone(self):
        if not self._begin_edit():
            return
        try:
            data = self._show_task_dialog(initial={"task_type": "Jalon"}, is_new=True)
            if not data:
                return
            self._guarded_write("upsert_task", data, self.config.user_name)
            self.status_message.set("Jalon enregistre.")
            self.refresh_all()
        except ConflictError as exc:
            messagebox.showwarning(APP_NAME, str(exc))
            self.refresh_all()
        finally:
            self._end_edit()

    def edit_task(self):
        task = self._get_selected_task()
        if not task:
            messagebox.showinfo(APP_NAME, "Selectionnez une tache a modifier.")
            return
        if not self._begin_edit():
            return
        try:
            data = self._show_task_dialog(task)
            if not data:
                return
            data["task_id"] = task["task_id"]
            self._guarded_write("upsert_task",
                data,
                self.config.user_name,
                expected_updated_at=task.get("updated_at", ""),
            )
            self.status_message.set("Modifications de la tache enregistrees.")
            self.refresh_all()
        except ConflictError as exc:
            messagebox.showwarning(APP_NAME, str(exc))
            self.refresh_all()
        finally:
            self._end_edit()

    def delete_task(self):
        task = self._get_selected_task()
        if not task:
            messagebox.showinfo(APP_NAME, "Selectionnez une tache a supprimer.")
            return
        if not messagebox.askyesno(APP_NAME, f"Supprimer la tache '{task.get('title', '')}' ?"):
            return
        if not self._begin_edit():
            return
        try:
            self._guarded_write("delete_task",
                task["task_id"],
                self.config.user_name,
                expected_updated_at=task.get("updated_at", ""),
            )
            self.status_message.set("Tache supprimee.")
            self.refresh_all()
        except ConflictError as exc:
            messagebox.showwarning(APP_NAME, str(exc))
            self.refresh_all()
        finally:
            self._end_edit()

    def add_employee(self):
        if not self._begin_edit():
            return
        try:
            data = self._show_employee_dialog()
            if not data:
                return
            self._guarded_write("upsert_employee", data, self.config.user_name)
            self.status_message.set("Collaborateur enregistre.")
            self.refresh_all()
        except ConflictError as exc:
            messagebox.showwarning(APP_NAME, str(exc))
            self.refresh_all()
        finally:
            self._end_edit()

    def edit_employee(self):
        employee = self._get_selected_employee()
        if not employee:
            messagebox.showinfo(APP_NAME, "Selectionnez un collaborateur a modifier.")
            return
        if not self._begin_edit():
            return
        try:
            data = self._show_employee_dialog(employee)
            if not data:
                return
            data["employee_id"] = employee["employee_id"]
            self._guarded_write("upsert_employee",
                data,
                self.config.user_name,
                expected_updated_at=employee.get("updated_at", ""),
            )
            self.status_message.set("Modifications du collaborateur enregistrees.")
            self.refresh_all()
        except ConflictError as exc:
            messagebox.showwarning(APP_NAME, str(exc))
            self.refresh_all()
        finally:
            self._end_edit()

    def delete_employee(self):
        employee = self._get_selected_employee()
        if not employee:
            messagebox.showinfo(APP_NAME, "Selectionnez un collaborateur a supprimer.")
            return
        if not messagebox.askyesno(APP_NAME, f"Supprimer '{employee.get('name', '')}' ?"):
            return
        if not self._begin_edit():
            return
        try:
            self._guarded_write("delete_employee",
                employee["employee_id"],
                self.config.user_name,
                expected_updated_at=employee.get("updated_at", ""),
            )
            self.status_message.set("Collaborateur supprime.")
            self.refresh_all()
        except ConflictError as exc:
            messagebox.showwarning(APP_NAME, str(exc))
            self.refresh_all()
        finally:
            self._end_edit()

    def add_unavailability(self):
        if not self._begin_edit():
            return
        try:
            selected_date = self.agenda_selected_date.strftime("%Y-%m-%d")
            data = self._show_event_dialog(
                initial={
                    "event_type": "Indisponibilite",
                    "start_date": selected_date,
                    "end_date": selected_date,
                },
                is_new=True,
            )
            if not data:
                return
            self._guarded_write("upsert_event", data, self.config.user_name)
            self.status_message.set("Indisponibilite enregistree.")
            self.refresh_all()
        except ConflictError as exc:
            messagebox.showwarning(APP_NAME, str(exc))
            self.refresh_all()
        finally:
            self._end_edit()

    def add_company_meeting(self):
        if not self._begin_edit():
            return
        try:
            selected_date = self.agenda_selected_date.strftime("%Y-%m-%d")
            data = self._show_event_dialog(
                initial={
                    "event_type": "Rendez-vous entreprise",
                    "start_date": selected_date,
                    "end_date": selected_date,
                },
                is_new=True,
            )
            if not data:
                return
            self._guarded_write("upsert_event", data, self.config.user_name)
            self.status_message.set("Rendez-vous entreprise enregistre.")
            self.refresh_all()
        except ConflictError as exc:
            messagebox.showwarning(APP_NAME, str(exc))
            self.refresh_all()
        finally:
            self._end_edit()

    def edit_event(self):
        event = self._get_selected_event()
        if not event:
            messagebox.showinfo(APP_NAME, "Selectionnez un evenement a modifier.")
            return
        if not self._begin_edit():
            return
        try:
            data = self._show_event_dialog(event)
            if not data:
                return
            data["event_id"] = event["event_id"]
            self._guarded_write("upsert_event",
                data,
                self.config.user_name,
                expected_updated_at=event.get("updated_at", ""),
            )
            self.status_message.set("Modifications de l'evenement enregistrees.")
            self.refresh_all()
        except ConflictError as exc:
            messagebox.showwarning(APP_NAME, str(exc))
            self.refresh_all()
        finally:
            self._end_edit()

    def delete_event(self):
        event = self._get_selected_event()
        if not event:
            messagebox.showinfo(APP_NAME, "Selectionnez un evenement a supprimer.")
            return
        if not messagebox.askyesno(APP_NAME, f"Supprimer l'evenement '{event.get('title', '')}' ?"):
            return
        if not self._begin_edit():
            return
        try:
            self._guarded_write("delete_event",
                event["event_id"],
                self.config.user_name,
                expected_updated_at=event.get("updated_at", ""),
            )
            self.status_message.set("Evenement supprime.")
            self.refresh_all()
        except ConflictError as exc:
            messagebox.showwarning(APP_NAME, str(exc))
            self.refresh_all()
        finally:
            self._end_edit()

    def save_snapshot_to_memory_link(self):
        if not self.repository:
            return
        if not self.config.shared_data_folder:
            messagebox.showwarning(
                APP_NAME,
                "Aucun dossier partage n'est memorise. Configurez d'abord le logiciel.",
            )
            return

        backup_root = Path(self.config.shared_data_folder) / "sauvegardes_nsoft"
        export_folder = self.repository.export_snapshot(str(backup_root))
        self.status_message.set(f"Enregistrement realise dans: {export_folder}")
        messagebox.showinfo(
            APP_NAME,
            "Les donnees ont ete enregistrees sans redemander le chemin.\n\n"
            f"Dossier utilise:\n{export_folder}",
        )

    def open_selected_project_folder(self):
        project = self._get_selected_project()
        if not project:
            messagebox.showinfo(APP_NAME, "Selectionnez un projet.")
            return
        target = project.get("proton_path", "").strip() or self.config.shared_data_folder
        if not Path(target).exists():
            messagebox.showwarning(APP_NAME, "Le dossier du projet est introuvable.")
            return
        os.startfile(target)  # type: ignore[attr-defined]

    def on_project_selected(self):
        project = self._get_selected_project()
        if not project:
            return
        self.selected_project_id.set(project.get("name", ""))
        self.render_timeline()

    def reset_task_filters(self):
        self.task_filter_project.set("Tous les projets")
        self.task_filter_assignee.set("Tous les collaborateurs")
        self.task_filter_status.set("Tous les statuts")
        self.refresh_tasks_tree()

    def reset_timeline_filters(self):
        self.selected_project_id.set("Activite societe")
        self.timeline_horizon.set("Toutes les dates")
        self.timeline_assignee_filter.set("Tous les collaborateurs")
        self.timeline_status_filter.set("Tous les statuts")
        self.render_timeline()

    def _show_blocked_tasks(self):
        self.task_filter_project.set("Tous les projets")
        self.task_filter_assignee.set("Tous les collaborateurs")
        self.task_filter_status.set("Bloque")
        self.refresh_tasks_tree()
        self.notebook.select(self.tasks_tab)

    def _show_agenda_today(self):
        self.agenda_month = date.today().replace(day=1)
        self.agenda_selected_date = date.today()
        self.notebook.select(self.agenda_tab)
        self.refresh_events_tree()

    def _show_all_projects(self):
        self.notebook.select(self.projects_tab)

    def _open_task_from_dashboard(self):
        selection = self.urgent_tasks_tree.tree.selection()
        if not selection:
            return
        task_id = selection[0]
        self.reset_task_filters()
        self.notebook.select(self.tasks_tab)
        if self.tasks_tree.tree.exists(task_id):
            self.tasks_tree.tree.selection_set(task_id)
            self.tasks_tree.tree.focus(task_id)
            self.tasks_tree.tree.see(task_id)

    def _open_project_from_dashboard(self):
        selection = self.portfolio_tree.tree.selection()
        if not selection:
            return
        project_id = selection[0]
        self.notebook.select(self.projects_tab)
        if self.projects_tree.tree.exists(project_id):
            self.projects_tree.tree.selection_set(project_id)
            self.projects_tree.tree.focus(project_id)
            self.projects_tree.tree.see(project_id)

    def _agenda_previous_month(self):
        self.agenda_month = (self.agenda_month - timedelta(days=1)).replace(day=1)
        self.agenda_selected_date = self.agenda_month
        self.refresh_events_tree()

    def _agenda_next_month(self):
        self.agenda_month = (
            self.agenda_month.replace(day=28) + timedelta(days=4)
        ).replace(day=1)
        self.agenda_selected_date = self.agenda_month
        self.refresh_events_tree()

    def _agenda_events_for_day(self, target_date: date) -> list[dict]:
        matching = []
        for event in self.events:
            start_date = parse_date(event.get("start_date", ""))
            end_date = parse_date(event.get("end_date", "")) or start_date
            if start_date and end_date and start_date <= target_date <= end_date:
                matching.append(event)
        return sorted(
            matching,
            key=lambda item: (
                item.get("event_type", ""),
                item.get("title", "").lower(),
            ),
        )

    def render_agenda_calendar(self):
        if not hasattr(self, "agenda_canvas"):
            return
        canvas = self.agenda_canvas
        canvas.delete("all")
        self.agenda_month_label.set(
            f"{MONTH_NAMES[self.agenda_month.month]} {self.agenda_month.year}"
        )

        width = max(canvas.winfo_width(), 700)
        height = max(canvas.winfo_height(), 470)
        header_height = 36
        cell_width = width / 7
        cell_height = (height - header_height) / 6
        weeks = calendar.Calendar(firstweekday=0).monthdatescalendar(
            self.agenda_month.year,
            self.agenda_month.month,
        )
        while len(weeks) < 6:
            next_day = weeks[-1][-1] + timedelta(days=1)
            weeks.append([next_day + timedelta(days=offset) for offset in range(7)])

        for column, weekday in enumerate(WEEKDAY_NAMES):
            x1 = column * cell_width
            canvas.create_rectangle(
                x1,
                0,
                x1 + cell_width,
                header_height,
                fill="#E8E0D5",
                outline="#D6CFC5",
            )
            canvas.create_text(
                x1 + 10,
                header_height / 2,
                anchor="w",
                text=weekday,
                fill="#334155",
                font=("Segoe UI Semibold", 10),
            )

        self._agenda_hit_cells = []
        today = date.today()
        for row, week in enumerate(weeks[:6]):
            for column, day_value in enumerate(week):
                x1 = column * cell_width
                y1 = header_height + row * cell_height
                x2 = x1 + cell_width
                y2 = y1 + cell_height
                in_month = day_value.month == self.agenda_month.month
                fill = "#FFFDF8" if in_month else "#F4F1EB"
                if day_value == self.agenda_selected_date:
                    fill = "#DFF3EC"
                canvas.create_rectangle(
                    x1,
                    y1,
                    x2,
                    y2,
                    fill=fill,
                    outline="#DED8CF",
                )
                if day_value == today:
                    canvas.create_rectangle(
                        x1 + 2,
                        y1 + 2,
                        x2 - 2,
                        y2 - 2,
                        outline="#DC2626",
                        width=2,
                    )
                canvas.create_text(
                    x1 + 9,
                    y1 + 8,
                    anchor="nw",
                    text=str(day_value.day),
                    fill="#102A43" if in_month else "#94A3B8",
                    font=("Segoe UI Semibold", 10),
                )

                day_events = self._agenda_events_for_day(day_value)
                max_events = max(1, min(3, int((cell_height - 35) / 20)))
                for event_index, event in enumerate(day_events[:max_events]):
                    event_y = y1 + 31 + event_index * 20
                    color = EVENT_COLORS.get(event.get("event_type", ""), "#475569")
                    canvas.create_rectangle(
                        x1 + 7,
                        event_y,
                        x2 - 7,
                        event_y + 17,
                        fill=self._soften_color(color),
                        outline=color,
                    )
                    employee_name = self.employee_lookup.get(
                        event.get("employee_id", ""), {}
                    ).get("name", "")
                    event_text = event.get("title", "")
                    if employee_name:
                        event_text = f"{employee_name}: {event_text}"
                    if len(event_text) > 22:
                        event_text = event_text[:20] + "..."
                    canvas.create_text(
                        x1 + 12,
                        event_y + 8,
                        anchor="w",
                        text=event_text,
                        fill="#1F2937",
                        font=("Segoe UI", 8),
                    )
                if len(day_events) > max_events:
                    canvas.create_text(
                        x2 - 9,
                        y2 - 7,
                        anchor="se",
                        text=f"+{len(day_events) - max_events}",
                        fill="#475569",
                        font=("Segoe UI", 8, "bold"),
                    )
                self._agenda_hit_cells.append((x1, y1, x2, y2, day_value))

    def _on_agenda_calendar_click(self, event):
        for x1, y1, x2, y2, day_value in self._agenda_hit_cells:
            if x1 <= event.x <= x2 and y1 <= event.y <= y2:
                self.agenda_selected_date = day_value
                if day_value.month != self.agenda_month.month:
                    self.agenda_month = day_value.replace(day=1)
                self.refresh_events_tree()
                return

    def _scroll_timeline_vertical(self, *args):
        self.timeline_labels_canvas.yview(*args)
        self.timeline_canvas.yview(*args)

    def _bind_timeline_mousewheel(self, widget):
        widget.bind("<Enter>", lambda _event, target=widget: target.focus_set())
        widget.bind(
            "<MouseWheel>",
            lambda event: self._on_timeline_mousewheel(event, horizontal=False),
        )
        widget.bind(
            "<Shift-MouseWheel>",
            lambda event: self._on_timeline_mousewheel(event, horizontal=True),
        )

    def _on_timeline_mousewheel(self, event, horizontal: bool):
        direction = -1 if event.delta > 0 else 1
        if horizontal:
            self.timeline_canvas.xview_scroll(direction * 3, "units")
        else:
            self.timeline_labels_canvas.yview_scroll(direction * 3, "units")
            self.timeline_canvas.yview_scroll(direction * 3, "units")
        return "break"

    def _timeline_view_window(
        self,
        selected_project: dict | None,
    ) -> tuple[date, date, str]:
        if self.timeline_horizon.get() != "Toutes les dates":
            horizon_days = self._parse_horizon_days(self.timeline_horizon.get())
            return (
                date.today() - timedelta(days=7),
                date.today() + timedelta(days=horizon_days),
                f"horizon {horizon_days} jours",
            )

        relevant_project_ids = None
        if selected_project:
            relevant_project_ids = {selected_project.get("project_id", "")}

        dates = [date.today()]
        projects = [selected_project] if selected_project else self.projects
        for project in projects:
            if not project:
                continue
            for field_name in ("start_date", "due_date", "commercial_due_date"):
                parsed = parse_date(project.get(field_name, ""))
                if parsed:
                    dates.append(parsed)
        for task in self.tasks:
            if relevant_project_ids and task.get("project_id", "") not in relevant_project_ids:
                continue
            for field_name in ("start_date", "due_date"):
                parsed = parse_date(task.get(field_name, ""))
                if parsed:
                    dates.append(parsed)
        if not selected_project:
            for event in self.events:
                for field_name in ("start_date", "end_date"):
                    parsed = parse_date(event.get(field_name, ""))
                    if parsed:
                        dates.append(parsed)

        view_start = min(dates) - timedelta(days=7)
        view_end = max(dates) + timedelta(days=14)
        if (view_end - view_start).days < 30:
            view_end = view_start + timedelta(days=30)
        return view_start, view_end, "toutes les dates"

    def _safe_int(self, value, default: int = 0) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    def _task_is_blocked(self, task: dict) -> bool:
        return task.get("status") == "Bloque" or bool((task.get("blocker") or "").strip())

    def _task_dependency_ids(self, task: dict) -> list[str]:
        raw = task.get("dependency_task_ids", "") or ""
        return [item.strip() for item in raw.split(",") if item.strip()]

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

    def _dependency_summary(self, task: dict) -> str:
        labels = []
        for dependency_id in self._task_dependency_ids(task):
            dependency = next((item for item in self.tasks if item.get("task_id") == dependency_id), None)
            if dependency:
                labels.append(dependency.get("title", dependency_id))
        return ", ".join(labels[:3]) + (" ..." if len(labels) > 3 else "")

    def _prepare_dates_for_dialog(self, payload: dict, fields: list[str]) -> dict:
        prepared = dict(payload)
        for field_name in fields:
            prepared[field_name] = format_date_display(prepared.get(field_name, ""))
        return prepared

    def _validate_task_payload(self, payload: dict) -> None:
        start_date = parse_date(payload.get("start_date", ""))
        due_date = parse_date(payload.get("due_date", ""))
        if not start_date and not due_date:
            raise ValueError("La tache doit avoir au moins une date de debut ou d'echeance.")

        if payload.get("task_type") == "Jalon":
            milestone_date = due_date or start_date
            if not milestone_date:
                raise ValueError("Le jalon doit avoir une date.")
            payload["start_date"] = milestone_date.strftime("%Y-%m-%d")
            payload["due_date"] = milestone_date.strftime("%Y-%m-%d")

        if start_date and due_date and start_date > due_date:
            raise ValueError("La date de debut ne peut pas etre apres la date d'echeance.")

        dependency_ids = []
        for dependency_id in (payload.get("dependency_task_ids", "") or "").split(","):
            dependency_id = dependency_id.strip()
            if dependency_id and dependency_id != payload.get("task_id", ""):
                dependency_ids.append(dependency_id)
        payload["dependency_task_ids"] = ",".join(dict.fromkeys(dependency_ids))

    def _validate_event_payload(self, payload: dict) -> None:
        start_date = parse_date(payload.get("start_date", ""))
        end_date = parse_date(payload.get("end_date", ""))
        if not start_date or not end_date:
            raise ValueError("L'evenement doit avoir une date de debut et une date de fin.")
        if start_date > end_date:
            raise ValueError("La date de debut ne peut pas etre apres la date de fin.")
        if payload.get("event_type") == "Indisponibilite" and not payload.get("employee_id"):
            raise ValueError("Une indisponibilite doit etre affectee a un collaborateur.")

    def _project_sort_key(self, project: dict):
        due_date = parse_date(project.get("due_date", "")) or date.max
        start_date = parse_date(project.get("start_date", "")) or due_date
        return (start_date, due_date, project.get("name", "").lower())

    def _project_schedule_window(self, project: dict) -> tuple[date, date] | None:
        related_tasks = self.tasks_by_project.get(project.get("project_id", ""), [])
        starts = [parse_date(project.get("start_date", ""))]
        ends = [parse_date(project.get("due_date", "")), parse_date(project.get("commercial_due_date", ""))]

        for task in related_tasks:
            starts.append(parse_date(task.get("start_date", "")))
            task_due = parse_date(task.get("due_date", ""))
            ends.append(task_due)
            if task_due is None:
                ends.append(parse_date(task.get("start_date", "")))

        valid_starts = [item for item in starts if item]
        valid_ends = [item for item in ends if item]
        if not valid_starts and not valid_ends:
            return None
        if not valid_starts:
            valid_starts = [min(valid_ends)]
        if not valid_ends:
            valid_ends = [max(valid_starts)]
        return min(valid_starts), max(valid_ends)

    def _date_to_x(self, value: date, origin: date, left_margin: int, day_width: int) -> int:
        return left_margin + max((value - origin).days, 0) * day_width

    def _draw_timeline_grid(
        self,
        canvas: tk.Canvas,
        start_date: date,
        end_date: date,
        left_margin: int,
        top_margin: int,
        height: int,
        day_width: int,
    ) -> None:
        total_days = (end_date - start_date).days + 1
        width = left_margin + total_days * day_width + 80
        header_top = max(8, top_margin - 54)
        month_band_bottom = top_margin - 34
        label_y = top_margin - 30
        label_step = max(7, (94 + day_width - 1) // day_width)
        last_label_x = -9999

        month_cursor = start_date.replace(day=1)
        while month_cursor <= end_date:
            if month_cursor < start_date:
                month_start = start_date
            else:
                month_start = month_cursor
            next_month = (month_cursor.replace(day=28) + timedelta(days=4)).replace(day=1)
            month_end = min(end_date, next_month - timedelta(days=1))
            x1 = self._date_to_x(month_start, start_date, left_margin, day_width)
            x2 = self._date_to_x(month_end + timedelta(days=1), start_date, left_margin, day_width)
            canvas.create_rectangle(
                x1,
                header_top,
                x2,
                month_band_bottom,
                fill="#F1EBE1",
                outline="",
            )
            canvas.create_text(
                x1 + 8,
                header_top + 6,
                anchor="nw",
                text=month_start.strftime("%m/%Y"),
                fill="#334155",
                font=("Segoe UI", 9, "bold"),
            )
            month_cursor = next_month

        for offset in range(total_days):
            current = start_date + timedelta(days=offset)
            x = left_margin + offset * day_width
            if current.weekday() >= 5:
                canvas.create_rectangle(
                    x,
                    top_margin - 20,
                    x + day_width,
                    height - 20,
                    fill=WEEKEND_FILL,
                    outline="",
                )
            canvas.create_line(
                x,
                top_margin - 18,
                x,
                height - 20,
                fill=GRID_MAJOR if current.weekday() == 0 else GRID_MINOR,
            )
            if current.day == 1:
                canvas.create_line(
                    x,
                    header_top,
                    x,
                    height - 20,
                    fill="#94A3B8",
                    width=2,
                )
            if (offset == 0 or current.day == 1 or offset % label_step == 0) and x - last_label_x >= 88:
                canvas.create_text(
                    x + 3,
                    label_y,
                    anchor="nw",
                    text=format_date_display(current.strftime("%Y-%m-%d")),
                    fill="#475569",
                    font=("Segoe UI", 9, "bold"),
                )
                last_label_x = x

        canvas.create_line(
            width - 80,
            header_top,
            width - 80,
            height - 20,
            fill=GRID_MINOR,
        )

    def _draw_progress_bar(
        self,
        canvas: tk.Canvas,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        progress: int,
        fill: str,
    ) -> None:
        if x2 <= x1:
            x2 = x1 + 10
        canvas.create_rectangle(
            x1,
            y1,
            x2,
            y2,
            fill=self._soften_color(fill),
            outline="",
        )
        if progress > 0:
            progress_width = max(int((x2 - x1) * min(progress, 100) / 100), 6)
            canvas.create_rectangle(
                x1,
                y1,
                min(x1 + progress_width, x2),
                y2,
                fill=fill,
                outline="",
            )

    def _parse_horizon_days(self, value: str) -> int:
        try:
            return int(value.split()[0])
        except (IndexError, ValueError):
            return 90

    def _matches_timeline_filters(self, task: dict) -> bool:
        if self.timeline_status_filter.get() != "Tous les statuts":
            if task.get("status", "") != self.timeline_status_filter.get():
                return False

        if self.timeline_assignee_filter.get() != "Tous les collaborateurs":
            if not self._person_matches(
                task.get("assignee_id", ""), self.timeline_assignee_filter.get()
            ):
                return False

        return True

    def _collect_timeline_rows(
        self,
        selected_project: dict | None,
        view_start: date,
        view_end: date,
    ) -> list[dict]:
        rows = []
        if selected_project is None:
            visible_events = []
            for event in self.events:
                start_date = parse_date(event.get("start_date", "")) or date.today()
                end_date = parse_date(event.get("end_date", "")) or start_date
                if end_date < view_start or start_date > view_end:
                    continue
                visible_events.append(
                    {
                        "kind": "event",
                        "event": event,
                        "start_date": start_date,
                        "end_date": end_date,
                    }
                )

            if visible_events:
                rows.append({"kind": "section", "label": "Agenda entreprise"})
                rows.extend(
                    sorted(
                        visible_events,
                        key=lambda item: (
                            item["start_date"],
                            item["event"].get("event_type", ""),
                            item["event"].get("title", "").lower(),
                        ),
                    )
                )

        if selected_project:
            projects = [selected_project]
        else:
            projects = sorted(self.projects, key=self._project_sort_key)

        if projects:
            rows.append(
                {
                    "kind": "section",
                    "label": selected_project.get("name", "Portefeuille projets")
                    if selected_project
                    else "Portefeuille projets",
                }
            )

        for project in projects:
            project_window = self._project_schedule_window(project)
            related_tasks = [
                task
                for task in self.tasks_by_project.get(project.get("project_id", ""), [])
                if self._matches_timeline_filters(task)
            ]
            visible_tasks = []
            for task in sorted(
                related_tasks,
                key=lambda item: (
                    parse_date(item.get("start_date", "")) or parse_date(item.get("due_date", "")) or date.max,
                    item.get("title", "").lower(),
                ),
            ):
                start_date = parse_date(task.get("start_date", "")) or parse_date(task.get("due_date", "")) or date.today()
                end_date = parse_date(task.get("due_date", "")) or start_date
                if end_date < view_start or start_date > view_end:
                    if not self._task_is_blocked(task):
                        continue
                visible_tasks.append(
                    {
                        "kind": "task",
                        "task": task,
                        "project": project,
                        "start_date": start_date,
                        "end_date": end_date,
                    }
                )

            project_is_visible = False
            if project_window:
                project_is_visible = not (
                    project_window[1] < view_start and not visible_tasks
                    or project_window[0] > view_end and not visible_tasks
                )
            if visible_tasks or project_is_visible:
                rows.append(
                    {
                        "kind": "project",
                        "project": project,
                        "start_date": (project_window or (view_start, view_start))[0],
                        "end_date": (project_window or (view_start, view_start))[1],
                        "commercial_due": parse_date(project.get("commercial_due_date", "")),
                        "progress": self._safe_int(project.get("progress", "0")),
                        "task_count": len(visible_tasks),
                    }
                )
                rows.extend(visible_tasks)

        return rows

    def _show_project_dialog(self, initial: dict | None = None, is_new: bool = False) -> dict | None:
        employee_choices = self._employee_choices((initial or {}).get("owner_id", ""))
        field_specs = [
            {"name": "name", "label": "Nom du projet", "type": "entry", "required": True},
            {"name": "client", "label": "Client", "type": "entry"},
            {
                "name": "owner_id",
                "label": "Responsables",
                "type": "multiselect",
                "choices": employee_choices,
                "height": 5,
                "help": "Cliquez sur chaque responsable du projet. Plusieurs choix sont possibles sans utiliser Ctrl.",
            },
            {"name": "status", "label": "Statut", "type": "combo", "choices": [(item, item) for item in PROJECT_STATUSES]},
            {"name": "start_date", "label": "Date de debut", "type": "entry", "date": True},
            {"name": "due_date", "label": "Date d'echeance", "type": "entry", "date": True},
            {"name": "commercial_due_date", "label": "Echeance commerciale", "type": "entry", "date": True},
            {"name": "progress", "label": "Avancement global (%)", "type": "entry", "percent": True},
            {"name": "proton_path", "label": "Dossier projet / Proton", "type": "path"},
            {"name": "blockers", "label": "Points bloquants", "type": "textarea", "height": 4},
            {"name": "notes", "label": "Notes", "type": "textarea", "height": 5},
        ]

        initial_values = {
            "status": "A faire",
            "progress": "0",
            "start_date": date.today().strftime("%Y-%m-%d"),
            **(initial or {}),
        }
        dialog = RecordDialog(
            self.root,
            "Projet",
            field_specs,
            self._prepare_dates_for_dialog(initial_values, ["start_date", "due_date", "commercial_due_date"]),
            on_validate=self._lock_guarded_validator(
                "project",
                (initial or {}).get("project_id", ""),
                (initial or {}).get("updated_at") if initial else None,
            ),
            primary_text="Enregistrer le projet" if is_new else "Enregistrer les modifications",
            hint_text="Validez ce formulaire pour enregistrer clairement les modifications du projet dans le dossier partage. Les dates se saisissent au format JJ/MM/YYYY.",
        )
        return dialog.result

    def _show_task_dialog(self, initial: dict | None = None, is_new: bool = False) -> dict | None:
        project_choices = [(item["project_id"], item["name"]) for item in self.projects]
        employee_choices = self._employee_choices((initial or {}).get("assignee_id", ""))
        if not project_choices:
            messagebox.showinfo(APP_NAME, "Creez d'abord un projet avant d'ajouter une tache.")
            return None

        current_task_id = (initial or {}).get("task_id", "")
        dependency_choices = []
        dependency_candidates = sorted(
            self.tasks,
            key=lambda item: (
                self.project_lookup.get(item.get("project_id", ""), {}).get("name", "").lower(),
                parse_date(item.get("due_date", "")) or date.max,
                item.get("title", "").lower(),
            ),
        )
        for task in dependency_candidates:
            if task.get("task_id") == current_task_id:
                continue
            project_name = self.project_lookup.get(task.get("project_id", ""), {}).get("name", "")
            due_label = format_date_display(task.get("due_date", ""))
            label = f"{project_name} - {task.get('title', '')}"
            if due_label:
                label += f" ({due_label})"
            dependency_choices.append((task["task_id"], label))

        field_specs = [
            {"name": "project_id", "label": "Projet", "type": "combo", "choices": project_choices},
            {"name": "task_type", "label": "Type", "type": "combo", "choices": [(item, item) for item in TASK_TYPES]},
            {"name": "title", "label": "Titre de la tache", "type": "entry", "required": True},
            {
                "name": "assignee_id",
                "label": "Assignes",
                "type": "multiselect",
                "choices": employee_choices,
                "height": 5,
                "help": "Cliquez sur chaque collaborateur affecte. Plusieurs choix sont possibles sans utiliser Ctrl.",
            },
            {"name": "status", "label": "Statut", "type": "combo", "choices": [(item, item) for item in TASK_STATUSES]},
            {"name": "priority", "label": "Priorite", "type": "combo", "choices": [(item, item) for item in TASK_PRIORITIES]},
            {"name": "start_date", "label": "Date de debut", "type": "entry", "date": True},
            {"name": "due_date", "label": "Date d'echeance", "type": "entry", "date": True},
            {
                "name": "dependency_task_ids",
                "label": "Taches precedentes",
                "type": "multiselect",
                "choices": dependency_choices,
                "height": 7,
                "help": (
                    "Selectionnez une ou plusieurs taches dont celle-ci depend. "
                    "Cliquez simplement sur chaque ligne, sans maintenir Ctrl."
                ),
            },
            {"name": "progress", "label": "Avancement (%)", "type": "entry", "percent": True},
            {"name": "blocker", "label": "Blocage", "type": "textarea", "height": 3},
            {"name": "notes", "label": "Commentaire d'avancement", "type": "textarea", "height": 5},
        ]

        default_project_id = ""
        selected_project = self._get_selected_project()
        if selected_project:
            default_project_id = selected_project["project_id"]

        initial_values = {
            "project_id": default_project_id or project_choices[0][0],
            "task_type": "Tache",
            "status": "A faire",
            "priority": "Normale",
            "progress": "0",
            "start_date": date.today().strftime("%Y-%m-%d"),
            **(initial or {}),
        }
        dialog = RecordDialog(
            self.root,
            "Tache",
            field_specs,
            self._prepare_dates_for_dialog(initial_values, ["start_date", "due_date"]),
            on_validate=self._lock_guarded_validator(
                "task",
                (initial or {}).get("task_id", ""),
                (initial or {}).get("updated_at") if initial else None,
                extra=self._validate_task_payload,
            ),
            primary_text="Enregistrer la tache" if is_new else "Enregistrer les modifications",
            hint_text="Dates au format JJ/MM/YYYY. Dans 'Taches precedentes', cliquez sur chaque dependance a ajouter : plusieurs choix sont possibles sans utiliser Ctrl.",
        )
        return dialog.result

    def _show_employee_dialog(self, initial: dict | None = None) -> dict | None:
        field_specs = [
            {"name": "name", "label": "Nom", "type": "entry", "required": True},
            {"name": "role", "label": "Role / fonction", "type": "entry"},
            {"name": "email", "label": "Email", "type": "entry"},
            {"name": "phone", "label": "Telephone", "type": "entry"},
            {"name": "active", "label": "Actif", "type": "combo", "choices": [("Oui", "Oui"), ("Non", "Non")]},
        ]
        initial_values = {"active": "Oui", **(initial or {})}
        dialog = RecordDialog(
            self.root,
            "Collaborateur",
            field_specs,
            initial_values,
            on_validate=self._lock_guarded_validator(
                "employee",
                (initial or {}).get("employee_id", ""),
                (initial or {}).get("updated_at") if initial else None,
            ),
            primary_text="Enregistrer les modifications" if initial else "Enregistrer le collaborateur",
            hint_text="Confirmez avec le bouton d'enregistrement pour appliquer la fiche collaborateur a toute l'equipe.",
        )
        return dialog.result

    def _show_event_dialog(self, initial: dict | None = None, is_new: bool = False) -> dict | None:
        employee_choices = [("", "Aucun collaborateur")] + [
            (item["employee_id"], item["name"]) for item in self.employees if item.get("active", "Oui") == "Oui"
        ]
        field_specs = [
            {"name": "event_type", "label": "Type", "type": "combo", "choices": [(item, item) for item in EVENT_TYPES]},
            {"name": "title", "label": "Intitule", "type": "entry", "required": True},
            {"name": "employee_id", "label": "Collaborateur", "type": "combo", "choices": employee_choices},
            {"name": "start_date", "label": "Date de debut", "type": "entry", "date": True, "required": True},
            {"name": "end_date", "label": "Date de fin", "type": "entry", "date": True, "required": True},
            {"name": "location", "label": "Lieu", "type": "entry"},
            {"name": "notes", "label": "Notes", "type": "textarea", "height": 4},
        ]
        initial_values = {
            "event_type": "Indisponibilite",
            **(initial or {}),
        }
        dialog = RecordDialog(
            self.root,
            "Agenda entreprise",
            field_specs,
            self._prepare_dates_for_dialog(initial_values, ["start_date", "end_date"]),
            on_validate=self._lock_guarded_validator(
                "event",
                (initial or {}).get("event_id", ""),
                (initial or {}).get("updated_at") if initial else None,
                extra=self._validate_event_payload,
            ),
            primary_text="Enregistrer l'evenement" if is_new else "Enregistrer les modifications",
            hint_text="Utilisez cette fiche pour alimenter le planning general de l'entreprise. Dates au format JJ/MM/YYYY.",
        )
        return dialog.result

    def _get_selected_project(self) -> dict | None:
        tree = self.projects_tree.tree
        selection = tree.selection()
        if not selection:
            return None
        return self.project_lookup.get(selection[0])

    def _get_selected_task(self) -> dict | None:
        tree = self.tasks_tree.tree
        selection = tree.selection()
        if not selection:
            return None
        task_id = selection[0]
        return next((item for item in self.tasks if item["task_id"] == task_id), None)

    def _get_selected_employee(self) -> dict | None:
        tree = self.employees_tree.tree
        selection = tree.selection()
        if not selection:
            return None
        employee_id = selection[0]
        return self.employee_lookup.get(employee_id)

    def _get_selected_event(self) -> dict | None:
        tree = self.events_tree.tree
        selection = tree.selection()
        if not selection:
            return None
        event_id = selection[0]
        return next((item for item in self.events if item["event_id"] == event_id), None)

    def _clear_tree(self, tree: ttk.Treeview):
        for item in tree.get_children():
            tree.delete(item)

    def _soften_color(self, color: str) -> str:
        color = color.lstrip("#")
        red = int(color[0:2], 16)
        green = int(color[2:4], 16)
        blue = int(color[4:6], 16)
        red = min(255, int(red + (255 - red) * 0.88))
        green = min(255, int(green + (255 - green) * 0.88))
        blue = min(255, int(blue + (255 - blue) * 0.88))
        return f"#{red:02x}{green:02x}{blue:02x}"

    def refresh_lock_banner(self):
        if not self.edit_lock:
            self.lock_status_message.set(
                "Verrou d'edition indisponible: dossier partage non configure."
            )
            self.lock_button.configure(text="Prendre la main", state="disabled")
            self._set_lock_banner_colors("#E2E8F0", "#334155")
            return

        self.lock_button.configure(state="normal")

        # Le palier de version prime sur l'etat du verrou : inutile d'annoncer une
        # edition possible a un poste qui n'a plus le droit d'ecrire.
        if self.version_blocked:
            self.lock_status_message.set(self._version_block_message())
            self.lock_button.configure(text="Verifier la version")
            self._set_lock_banner_colors("#FEE2E2", "#991B1B")
            return

        # Une seule lecture du fichier partage par rafraichissement : deux lectures
        # coutent deux allers-retours et peuvent se contredire.
        state = self.edit_lock.read_state()

        # Sans verrou distant Proton, aucune ecriture n'est permise : l'etat du
        # fichier partage n'a alors plus aucune importance.
        if not self.collaboration_ready:
            self.lock_status_message.set(f"Lecture seule. {self.collaboration_message}")
            self.lock_button.configure(text="Se reconnecter a Proton")
            self._set_lock_banner_colors("#FEE2E2", "#991B1B")
            return

        if self._state_is_mine(state):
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
        else:
            message = (
                f"Lecture seule. Edition en cours par {state.holder_label()} depuis "
                f"{format_datetime_display(state.acquired_at)}."
            )
            self.lock_button.configure(text="Demander la main")
            self._set_lock_banner_colors("#FEE2E2", "#991B1B")

        self.lock_status_message.set(message)

    def _check_app_version(self, notify: bool = True) -> None:
        """Compare cette version au palier memorise dans le dossier partage.

        Le dossier retient la version la plus recente qui l'a ouvert : des qu'un
        poste est mis a jour, les postes restes en arriere passent en lecture
        seule au lieu d'ecrire dans un format qu'ils ne savent plus produire.
        """
        was_blocked = self.version_blocked
        self.version_blocked = False
        self.required_app_version = APP_VERSION
        if not self.repository:
            return

        try:
            required = self.repository.sync_min_app_version(APP_VERSION)
        except (MetaUnavailableError, OSError, TimeoutError):
            # Palier inconnu : on refuse d'ecrire plutot que de supposer.
            self.version_blocked = True
            self.required_app_version = ""
        else:
            self.required_app_version = required
            self.version_blocked = parse_app_version(APP_VERSION) < parse_app_version(required)

        if self.version_blocked and notify and not was_blocked:
            messagebox.showwarning(APP_NAME, self._version_block_message())

    def _version_block_message(self) -> str:
        if not self.required_app_version:
            return (
                "Lecture seule: la version requise par l'equipe n'a pas pu etre lue. "
                "meta.json est en cours de synchronisation ou le dossier partage est "
                "injoignable. Reessayez dans quelques instants."
            )
        return (
            f"Lecture seule: cette version ({APP_VERSION}) est plus ancienne que celle "
            f"utilisee par l'equipe ({self.required_app_version}). Installez la derniere "
            "version pour pouvoir modifier les donnees."
        )

    def _set_lock_banner_colors(self, background: str, foreground: str) -> None:
        self.lock_banner.configure(bg=background)
        self.lock_banner_label.configure(bg=background, fg=foreground)

    def _state_is_mine(self, state) -> bool:
        """Le verrou decrit par cet etat est-il le notre ? (sans relire le fichier)"""
        if not self.edit_lock or not self.edit_lock.claim_id:
            return False
        return state.claim_id == self.edit_lock.claim_id

    def _refresh_lock_banner_safe(self) -> None:
        """Rafraichissement d'affichage qui ne doit jamais faire echouer un appelant."""
        try:
            self.refresh_lock_banner()
        except Exception:
            pass

    def toggle_edit_lock(self):
        if not self.edit_lock:
            return

        # Bloque par la version, le bouton relit le palier au lieu de prendre le
        # verrou : "Verifier la version" ne doit pas signifier "prendre la main".
        if self.version_blocked:
            self._check_app_version()
            self.refresh_lock_banner()
            if not self.version_blocked:
                self.status_message.set("Version a jour, edition de nouveau possible.")
            return

        # Proton indisponible : le bouton sert a se reconnecter, pas a editer.
        if not self.collaboration_ready:
            self._reconnect_proton()
            return

        state = self.edit_lock.read_state()
        if self._state_is_mine(state):
            self._release_proton_lock()
            self.edit_lock.release()
            self.status_message.set("Verrou libere.")
            self.refresh_lock_banner()
            return

        # La prise passe par le mutex distant ; edition.lock ne fait que
        # transcrire le resultat pour la banniere.
        if self._take_proton_lock("manuel"):
            self.edit_lock.acquire("manuel")
            self.status_message.set("Vous avez la main sur l'edition.")

        self.refresh_lock_banner()

    def _heartbeat_tick(self):
        try:
            if self._cli_busy:
                return
            if self.edit_lock and self.edit_lock.holds_lock():
                # Delai d'attente court : ce code tourne sur le thread Tk, un
                # dossier Proton fige ne doit pas geler l'interface.
                state = self.edit_lock.beat(
                    timeout_seconds=HEARTBEAT_LOCK_TIMEOUT_SECONDS
                )
                self._notify_pending_requests(state)
            self.refresh_lock_banner()
        except (TimeoutError, OSError):
            self.lock_status_message.set(
                "Dossier partage injoignable: l'etat du verrou n'a pas pu etre "
                "rafraichi. Ne modifiez rien tant que ce message reste affiche."
            )
            self._set_lock_banner_colors("#FEE2E2", "#991B1B")
        finally:
            self.root.after(HEARTBEAT_SECONDS * 1000, self._heartbeat_tick)

    def _notify_pending_requests(self, state) -> None:
        if self.root.grab_current() is not None:
            return
        pending = state.pending_requests(self.edit_lock.user_name, self.edit_lock.host_name)
        self._notified_requests &= set(pending)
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
            try:
                # Un arret normal ne doit jamais laisser un verrou distant en
                # place : le poste suivant devrait sinon forcer la reprise.
                self._release_proton_lock()
            finally:
                self.root.destroy()

    # ------------------------------------------------------------------
    # Verrou distant Proton
    # ------------------------------------------------------------------

    def _build_proton(self) -> None:
        """Construit le client CLI et le gestionnaire de verrou depuis la config."""
        self.proton_cli = None
        self.lock_manager = None
        self.write_guard = None
        self.collaboration_ready = False

        exe = locate_cli(self.config.proton_cli_path)
        if exe is None:
            self.collaboration_message = (
                "proton-drive.exe est introuvable. Il doit se trouver a cote de "
                "NSoftProjectManager.exe."
            )
            return
        self.proton_cli = ProtonCli(exe)

        if not self.config.proton_remote_lock_dir:
            self.collaboration_message = (
                "Le dossier de verrous Proton n'est pas encore configure."
            )
            return

        self.lock_manager = ProtonLockManager(
            self.proton_cli, self.config.proton_remote_lock_dir
        )
        if self.repository:
            self.write_guard = WriteGuard(self.repository, self.lock_manager)

    def _run_with_progress(self, message: str, work):
        """Execute un appel CLI hors du thread Tk, derriere une fenetre d'attente.

        Le CLI met couramment une a trois secondes : l'appeler directement sur
        le thread Tk figerait l'interface. La fenetre modale rend l'attente
        visible et garde la boucle d'evenements vivante.
        """
        window = tk.Toplevel(self.root)
        window.title(APP_NAME)
        window.transient(self._dialog_parent())
        window.resizable(False, False)
        ttk.Label(window, text=message, padding=20).pack()
        progress = ttk.Progressbar(window, mode="indeterminate", length=260)
        progress.pack(padx=20, pady=(0, 20))
        progress.start(12)
        window.update_idletasks()
        window.grab_set()

        was_busy = self._cli_busy
        self._cli_busy = True
        box = {}

        def worker() -> None:
            try:
                box["value"] = work()
            except Exception as error:  # remonte comme un echec, jamais en trace
                box["error"] = error

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        try:
            while thread.is_alive():
                self.root.update()
                thread.join(0.05)
        finally:
            self._cli_busy = was_busy
            progress.stop()
            window.grab_release()
            window.destroy()
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def _run_cli_async(self, work, on_done) -> None:
        """Execute un appel CLI hors du thread Tk, sans rien bloquer.

        Sert aux verifications de fond : la fenetre reste utilisable et aucune
        boite ne s'ouvre. Les actions declenchees par l'utilisateur passent au
        contraire par _run_with_progress, qui montre l'attente.
        """

        def worker() -> None:
            try:
                value = work()
            except Exception as error:
                value = error
            try:
                self.root.after(0, lambda: on_done(value))
            except (tk.TclError, RuntimeError):
                # Fenetre fermee pendant la verification : il n'y a plus
                # personne a prevenir, et surtout rien a signaler a l'utilisateur.
                pass

        threading.Thread(target=worker, daemon=True).start()

    def _check_collaboration_async(self) -> None:
        """Preflight de fond : executable, session Proton et chemin distant."""
        if self.lock_manager is None:
            self.collaboration_ready = False
            self._refresh_lock_banner_safe()
            return

        def done(outcome) -> None:
            if isinstance(outcome, Exception):
                self.collaboration_ready = False
                self.collaboration_message = f"Proton Drive injoignable ({outcome})."
            else:
                self.collaboration_ready = outcome.may_write
                if not outcome.may_write:
                    self.collaboration_message = outcome.message
            self._refresh_lock_banner_safe()

        self._run_cli_async(self.lock_manager.preflight, done)

    def _check_collaboration(self) -> None:
        """Preflight visible, apres une action de l'utilisateur."""
        if self.lock_manager is None:
            self.collaboration_ready = False
            self._refresh_lock_banner_safe()
            return
        try:
            outcome = self._run_with_progress(
                "Verification de Proton Drive...", self.lock_manager.preflight
            )
        except Exception as error:
            self.collaboration_ready = False
            self.collaboration_message = f"Proton Drive injoignable ({error})."
            self._refresh_lock_banner_safe()
            return
        self.collaboration_ready = bool(outcome and outcome.may_write)
        if not self.collaboration_ready:
            self.collaboration_message = outcome.message if outcome else ""
        self._refresh_lock_banner_safe()

    def _reconnect_proton(self) -> None:
        """Relance l'authentification Proton, puis reverifie."""
        if self.proton_cli is None:
            messagebox.showwarning(APP_NAME, self.collaboration_message)
            return
        if not self.config.proton_remote_lock_dir:
            self._configure_proton_lock_dir()
            return
        if not messagebox.askyesno(
            APP_NAME,
            "La connexion a Proton Drive va s'ouvrir dans votre navigateur.\n\n"
            "Continuer ?",
        ):
            return
        self._run_with_progress(
            "Connexion a Proton Drive dans le navigateur...", self.proton_cli.login
        )
        self._check_collaboration()
        if self.collaboration_ready:
            self.status_message.set("Proton Drive connecte.")

    def _take_proton_lock(self, mode: str = "auto") -> bool:
        """Prend le mutex distant puis verifie la fraicheur de la copie locale.

        Les deux sont necessaires : le mutex empeche deux postes d'ecrire en
        meme temps, la fraicheur empeche d'ecrire par-dessus des modifications
        qui n'ont pas encore ete livrees par Proton Drive.
        """
        if self.lock_manager is None or self.write_guard is None:
            return False

        outcome = self._run_with_progress(
            "Verrouillage en cours...", self.lock_manager.acquire
        )

        if outcome.result is LockResult.ALREADY_LOCKED:
            return self._offer_forced_unlock(outcome)
        if not outcome.may_write:
            messagebox.showwarning(
                APP_NAME,
                f"Modification impossible: {outcome.message}",
                parent=self._dialog_parent(),
            )
            return False

        if self._wait_for_freshness():
            return True

        # Fraicheur non prouvee : on rend le verrou plutot que de le garder.
        self._release_proton_lock()
        return False

    def _wait_for_freshness(self) -> bool:
        """Attend que la copie locale corresponde au jalon distant."""
        deadline = datetime.now() + timedelta(seconds=FRESHNESS_TIMEOUT_SECONDS)
        message = "Verification des donnees..."
        while True:
            state = self._run_with_progress(
                message, self.write_guard.check_freshness
            )
            if state is FreshnessState.FRESH:
                return True
            if state is FreshnessState.UNKNOWN:
                messagebox.showwarning(
                    APP_NAME,
                    "L'etat des donnees partagees n'est pas coherent: la copie "
                    "locale ne correspond a aucune version connue du serveur.\n\n"
                    "Modification impossible. Relancez l'application, et si le "
                    "message persiste, prevenez l'equipe avant d'ecrire.",
                    parent=self._dialog_parent(),
                )
                return False
            if datetime.now() >= deadline:
                messagebox.showwarning(
                    APP_NAME,
                    "Les dernieres modifications d'un autre poste ne sont pas "
                    "encore arrivees sur cet ordinateur.\n\n"
                    "Modification impossible pour l'instant: ecrire maintenant "
                    "effacerait leur travail. Reessayez dans quelques minutes.",
                    parent=self._dialog_parent(),
                )
                return False
            message = "Synchronisation Proton en cours..."
            # Attente courte, boucle d'evenements gardee vivante : root.after
            # sans rappel bloquerait entierement l'interface pendant ce delai.
            until = time.monotonic() + FRESHNESS_POLL_SECONDS
            while time.monotonic() < until:
                self.root.update()
                time.sleep(0.05)

    def _offer_forced_unlock(self, outcome) -> bool:
        """Verrou distant tenu par un autre poste.

        La demande de main reste la voie normale : elle previent le detenteur,
        qui libere d'un clic. Le deverrouillage force n'est propose qu'ensuite,
        pour le seul cas ou le poste detenteur ne repond plus.
        """
        holder = outcome.holder.label() if outcome.holder else "un autre poste"

        if messagebox.askyesno(
            APP_NAME,
            f"L'edition est verrouillee par {holder}.\n\nDemander la main ?",
            parent=self._dialog_parent(),
        ):
            if self.edit_lock:
                self.edit_lock.request()
            self.status_message.set("Demande de verrou envoyee.")
            return False

        if not messagebox.askyesno(
            APP_NAME,
            f"Forcer le deverrouillage du verrou de {holder} ?\n\n"
            "A ne faire que si ce poste a ete arrete brutalement et que personne "
            "n'edite. Les modifications en cours de ce poste seraient perdues.",
            parent=self._dialog_parent(),
        ):
            return False

        self._run_with_progress(
            "Deverrouillage force...", self.lock_manager.force_release
        )
        retaken = self._run_with_progress(
            "Verrouillage en cours...", self.lock_manager.acquire
        )
        if not retaken.may_write:
            messagebox.showwarning(
                APP_NAME,
                f"Le verrou n'a pas pu etre repris: {retaken.message}",
                parent=self._dialog_parent(),
            )
            return False
        if self._wait_for_freshness():
            return True
        self._release_proton_lock()
        return False

    def _release_proton_lock(self) -> None:
        if self.lock_manager is None or not self.lock_manager.holds_lock:
            return
        try:
            self._run_with_progress(
                "Liberation du verrou...", self.lock_manager.release
            )
        except Exception:
            # La liberation est un menage : son echec ne doit jamais remonter
            # dans un chemin d'edition qui, lui, s est bien termine.
            pass

    def _configure_proton_lock_dir(self) -> None:
        """Decouvre le dossier de verrous distant et le confirme en une question."""
        if self.proton_cli is None or not self.config.shared_data_folder:
            return
        folder_name = Path(self.config.shared_data_folder).name
        candidates = self._run_with_progress(
            "Recherche du dossier partage sur Proton Drive...",
            lambda: discover_lock_dir(self.proton_cli, folder_name),
        )

        chosen = ""
        if candidates and messagebox.askyesno(
            APP_NAME,
            f"Dossier partage trouve sur Proton Drive:\n\n{candidates[0]}\n\n"
            "Est-ce correct ?",
        ):
            chosen = candidates[0]

        if not chosen:
            chosen = simpledialog.askstring(
                APP_NAME,
                "Chemin Proton du dossier partage, termine par "
                f"/{LOCK_DIR_NAME}\n\n"
                "Exemple: /shared-with-me/Projets NSoft/" + LOCK_DIR_NAME,
                parent=self.root,
            ) or ""
            chosen = chosen.strip()
        if not chosen:
            return

        parent, _, name = chosen.rpartition("/")
        if parent and name:
            # Echec ignore : le dossier existe peut-etre deja, le preflight tranche.
            self._run_with_progress(
                "Preparation du dossier de verrous...",
                lambda: self.proton_cli.create_folder(parent, name),
            )

        self.config.proton_cli_path = str(self.proton_cli.exe_path)
        self.config.proton_remote_lock_dir = chosen
        self.config.collaboration_enabled = True
        save_config(self.config)
        self._build_proton()
        self._check_collaboration()

    def _guarded_write(self, method_name: str, *args, **kwargs):
        """Publie la generation distante, ecrit, puis jalonne la copie locale.

        L'ordre compte : le jalon part avant l'ecriture. Publier apres
        laisserait une fenetre de panne ou une ecriture terminee ne serait
        jamais annoncee, et les autres postes se croiraient a jour.
        """
        if self.write_guard is None:
            raise ConflictError(
                "Le verrou Proton n'est pas disponible: enregistrement refuse "
                "pour ne pas creer de doublon."
            )
        ticket = self._run_with_progress(
            "Publication de la version...", self.write_guard.begin_write
        )
        if ticket is None:
            raise ConflictError(
                "La nouvelle version n'a pas pu etre annoncee a Proton Drive: "
                "enregistrement refuse pour ne pas creer de doublon."
            )
        result = getattr(self.repository, method_name)(*args, **kwargs)
        self.write_guard.complete_write(ticket)
        return result

    def _begin_edit(self) -> bool:
        """Prend le verrou distant si necessaire. False si l'edition est impossible."""
        if not self.repository or not self.edit_lock:
            return False

        # Avant toute prise de verrou : un poste en retard ne doit rien ecrire.
        if self.version_blocked:
            messagebox.showwarning(APP_NAME, self._version_block_message())
            return False

        if not self.collaboration_ready:
            messagebox.showwarning(
                APP_NAME,
                f"Modification impossible: {self.collaboration_message}\n\n"
                "Sans le verrou Proton, deux postes pourraient ecrire en meme "
                "temps et Proton Drive creerait des doublons.",
            )
            return False

        # Verrou distant deja tenu par ce poste (bouton Prendre la main) : le
        # formulaire s'ouvre sans nouvel appel reseau.
        if self.lock_manager and self.lock_manager.holds_lock and self._state_is_mine(
            self.edit_lock.read_state()
        ):
            self._auto_lock_stack.append(False)
            return True

        if not self._take_proton_lock("auto"):
            self.refresh_lock_banner()
            return False

        self.edit_lock.acquire("auto")
        self._auto_lock_stack.append(True)
        # Une erreur d'affichage ne doit pas sortir d'ici : l'appelant n'aurait
        # jamais atteint son try/finally et le verrou resterait pris.
        self._refresh_lock_banner_safe()
        return True

    def _end_edit(self) -> None:
        if not self._auto_lock_stack:
            return
        acquired_here = self._auto_lock_stack.pop()
        if acquired_here and self.edit_lock and self.edit_lock.mode == "auto":
            self.edit_lock.release()
            self._release_proton_lock()
        self.refresh_lock_banner()

    def _dialog_parent(self):
        """Fenetre modale active, pour empiler les boites au-dessus du formulaire."""
        try:
            current = self.root.grab_current()
        except tk.TclError:
            current = None
        return current or self.root

    def _offer_inline_lock_retake(self) -> bool:
        """Propose de reprendre la main sans fermer le formulaire ouvert.

        Delegue a _take_proton_lock : c'est lui qui nomme le detenteur d'apres
        le serveur, propose la demande de main puis, seulement ensuite, le
        deverrouillage force.
        """
        if not self.edit_lock or not self.collaboration_ready:
            return False
        mode = self.edit_lock.mode or "auto"
        if not self._take_proton_lock(mode):
            return False
        # On conserve le mode courant : une prise "auto" reste liberee par
        # _end_edit a la fermeture du formulaire, une prise "manuel" reste tenue.
        self.edit_lock.acquire(mode)
        self._refresh_lock_banner_safe()
        return True

    def _lock_guarded_validator(
        self,
        entity_type: str,
        entity_id: str,
        expected_updated_at: str | None,
        extra=None,
    ):
        """Valide le verrou et la fraicheur de la fiche sans fermer le formulaire.

        RecordDialog garde la boite ouverte et la saisie affichee quand une ValueError
        est levee. La boite etant modale (grab_set), la barre du haut est inaccessible
        tant qu'elle est ouverte : la reprise de main est donc proposee ici meme.
        """

        def validator(payload: dict) -> None:
            if self.edit_lock and not self.edit_lock.holds_lock():
                if not self._offer_inline_lock_retake():
                    raise ValueError(
                        "La main sur l'edition n'est plus a ce poste et n'a pas pu "
                        "etre reprise. Rien n'a ete enregistre. Le formulaire reste "
                        "ouvert: copiez votre texte avant de le fermer, puis reprenez "
                        "la main et ressaisissez."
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

    def _periodic_refresh(self):
        try:
            # Pendant un appel CLI, la boucle imbriquee declencherait ce rappel
            # au milieu d'une prise de verrou : on saute ce tour.
            if self.repository and not self._cli_busy:
                # Un collegue peut installer une version plus recente en cours de
                # session : sans cette relecture, ce poste continuerait d'ecrire
                # jusqu'a son prochain demarrage.
                self._check_app_version()
                self.refresh_all()
        finally:
            self.root.after(30000, self._periodic_refresh)


def launch():
    root = tk.Tk()
    ProjectManagerApp(root)
    root.mainloop()
