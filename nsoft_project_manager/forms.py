from __future__ import annotations

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from .storage import format_date_display, normalize_date_input, parse_date


def validate_date(raw: str, label: str) -> None:
    raw = raw.strip()
    if not raw:
        return
    if not parse_date(raw):
        raise ValueError(f"{label}: utilisez le format JJ/MM/YYYY.")


def validate_percent(raw: str, label: str) -> None:
    raw = raw.strip()
    if not raw:
        return
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{label}: entrez un nombre entier.") from exc
    if value < 0 or value > 100:
        raise ValueError(f"{label}: la valeur doit etre comprise entre 0 et 100.")


class RecordDialog:
    def __init__(
        self,
        parent: tk.Misc,
        title: str,
        field_specs: list[dict],
        initial: dict | None = None,
        on_validate=None,
        primary_text: str = "Enregistrer",
        hint_text: str | None = None,
    ):
        self.parent = parent
        self.title = title
        self.field_specs = field_specs
        self.initial = initial or {}
        self.on_validate = on_validate
        self.primary_text = primary_text
        self.hint_text = hint_text
        self.result = None
        self.widgets = {}
        self.window = tk.Toplevel(parent)
        self.window.title(title)
        self.window.transient(parent)
        self.window.grab_set()
        self.window.resizable(True, True)
        self._build()
        self.window.protocol("WM_DELETE_WINDOW", self.cancel)
        self.window.bind("<Control-s>", lambda _event: self.save())
        self.window.bind("<Escape>", lambda _event: self.cancel())
        self.window.wait_window()

    def _build(self):
        container = ttk.Frame(self.window, padding=16)
        container.pack(fill="both", expand=True)

        header = ttk.Label(
            container,
            text=self.title,
            font=("Segoe UI Semibold", 15),
            foreground="#102A43",
        )
        header.grid(row=0, column=0, columnspan=2, sticky="w")

        row_offset = 1
        if self.hint_text:
            hint = tk.Label(
                container,
                text=self.hint_text,
                justify="left",
                wraplength=620,
                bg="#E7F4EF",
                fg="#0F5132",
                padx=12,
                pady=10,
                font=("Segoe UI", 10, "bold"),
            )
            hint.grid(row=1, column=0, columnspan=2, sticky="we", pady=(10, 14))
            row_offset = 2

        form_shell = ttk.Frame(container)
        form_shell.grid(
            row=row_offset,
            column=0,
            columnspan=2,
            sticky="nsew",
        )
        form_canvas = tk.Canvas(
            form_shell,
            bg="#F3EFE7",
            highlightthickness=0,
            borderwidth=0,
        )
        form_scrollbar = ttk.Scrollbar(
            form_shell,
            orient="vertical",
            command=form_canvas.yview,
        )
        fields = ttk.Frame(form_canvas)
        fields_window = form_canvas.create_window((0, 0), window=fields, anchor="nw")
        form_canvas.configure(yscrollcommand=form_scrollbar.set)
        form_canvas.grid(row=0, column=0, sticky="nsew")
        form_scrollbar.grid(row=0, column=1, sticky="ns")
        form_shell.columnconfigure(0, weight=1)
        form_shell.rowconfigure(0, weight=1)

        fields.bind(
            "<Configure>",
            lambda _event: form_canvas.configure(scrollregion=form_canvas.bbox("all")),
        )
        form_canvas.bind(
            "<Configure>",
            lambda event: form_canvas.itemconfigure(fields_window, width=event.width),
        )
        form_canvas.bind(
            "<MouseWheel>",
            lambda event: form_canvas.yview_scroll(-int(event.delta / 120), "units"),
        )

        for row_index, spec in enumerate(self.field_specs):
            label = ttk.Label(fields, text=spec["label"])
            label.grid(row=row_index, column=0, sticky="nw", pady=6)

            widget_frame = ttk.Frame(fields)
            widget_frame.grid(
                row=row_index,
                column=1,
                sticky="we",
                pady=6,
                padx=(12, 0),
            )
            widget_type = spec.get("type", "entry")
            name = spec["name"]

            if widget_type == "textarea":
                widget = tk.Text(
                    widget_frame,
                    width=50,
                    height=spec.get("height", 4),
                    font=("Segoe UI", 10),
                    wrap="word",
                )
                widget.pack(fill="both", expand=True)
                widget.insert("1.0", self.initial.get(name, ""))
            else:
                variable = tk.StringVar()
                initial_value = self.initial.get(name, "")
                if widget_type == "combo":
                    choices = spec.get("choices", [])
                    labels = [label_value for _, label_value in choices]
                    value_map = {label_value: stored_value for stored_value, label_value in choices}
                    reverse_map = {stored_value: label_value for stored_value, label_value in choices}
                    variable.set(reverse_map.get(initial_value, labels[0] if labels else ""))
                    widget = ttk.Combobox(
                        widget_frame,
                        textvariable=variable,
                        values=labels,
                        width=40,
                        state="readonly",
                    )
                    widget.value_map = value_map
                elif widget_type == "path":
                    variable.set(initial_value)
                    entry = ttk.Entry(widget_frame, textvariable=variable, width=48)
                    entry.pack(side="left", fill="x", expand=True)
                    ttk.Button(
                        widget_frame,
                        text="Parcourir",
                        command=lambda var=variable: self._browse_folder(var),
                    ).pack(side="left", padx=(8, 0))
                    widget = entry
                    widget.variable = variable
                elif widget_type == "multiselect":
                    choices = spec.get("choices", [])
                    widget = tk.Listbox(
                        widget_frame,
                        selectmode="multiple",
                        exportselection=False,
                        width=52,
                        height=spec.get("height", 6),
                        font=("Segoe UI", 10),
                        activestyle="dotbox",
                        selectbackground="#0F766E",
                        selectforeground="white",
                    )
                    widget.grid(row=1, column=0, sticky="nsew")
                    scrollbar = ttk.Scrollbar(widget_frame, orient="vertical", command=widget.yview)
                    scrollbar.grid(row=1, column=1, sticky="ns", padx=(8, 0))
                    widget.configure(yscrollcommand=scrollbar.set)
                    widget.choices = choices
                    ttk.Label(
                        widget_frame,
                        text=spec.get(
                            "help",
                            "Cliquez sur chaque ligne a selectionner. Plusieurs choix sont possibles sans utiliser Ctrl.",
                        ),
                        foreground="#475569",
                        wraplength=540,
                    ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
                    ttk.Button(
                        widget_frame,
                        text="Effacer la selection",
                        command=lambda target=widget: target.selection_clear(0, "end"),
                    ).grid(row=2, column=0, sticky="w", pady=(6, 0))
                    widget_frame.columnconfigure(0, weight=1)
                    widget_frame.rowconfigure(1, weight=1)

                    selected_values = {
                        item.strip()
                        for item in str(initial_value).split(",")
                        if item.strip()
                    }
                    for index, (stored_value, label_value) in enumerate(choices):
                        widget.insert("end", label_value)
                        if stored_value in selected_values:
                            widget.selection_set(index)
                else:
                    if spec.get("date"):
                        initial_value = format_date_display(initial_value)
                    variable.set(initial_value)
                    widget = ttk.Entry(widget_frame, textvariable=variable, width=48)

                if widget_type not in ("path", "multiselect"):
                    widget.pack(fill="x", expand=True)
                if widget_type != "multiselect":
                    widget.variable = variable

            self.widgets[name] = widget

        fields.columnconfigure(1, weight=1)

        separator_row = row_offset + 1
        ttk.Separator(container, orient="horizontal").grid(
            row=separator_row,
            column=0,
            columnspan=2,
            sticky="we",
            pady=(10, 0),
        )

        footer_note = ttk.Label(
            container,
            text="Les changements sont pris en compte uniquement apres clic sur le bouton d'enregistrement. Raccourci: Ctrl+S",
            foreground="#475569",
            wraplength=620,
        )
        footer_note.grid(
            row=separator_row + 1,
            column=0,
            columnspan=2,
            sticky="w",
            pady=(14, 4),
        )

        actions = ttk.Frame(container)
        actions.grid(
            row=separator_row + 2,
            column=0,
            columnspan=2,
            sticky="we",
            pady=(6, 0),
        )

        ttk.Button(actions, text="Annuler", command=self.cancel).pack(side="right")
        ttk.Button(
            actions,
            text=self.primary_text,
            command=self.save,
            style="Primary.TButton",
        ).pack(side="right", padx=(0, 10))

        container.columnconfigure(1, weight=1)
        container.rowconfigure(row_offset, weight=1)

        first_field = self.field_specs[0]["name"] if self.field_specs else None
        if first_field:
            first_widget = self.widgets[first_field]
            if hasattr(first_widget, "focus_set"):
                first_widget.focus_set()

        actions.columnconfigure(0, weight=1)

        self.window.update_idletasks()
        desired_width = max(720, min(self.window.winfo_reqwidth(), self.window.winfo_screenwidth() - 100))
        desired_height = min(
            max(560, self.window.winfo_reqheight()),
            self.window.winfo_screenheight() - 120,
        )
        self.window.geometry(f"{desired_width}x{desired_height}")

    def _browse_folder(self, variable: tk.StringVar) -> None:
        folder = filedialog.askdirectory(
            parent=self.window, title="Choisir un dossier"
        )
        if folder:
            variable.set(folder)

    def _collect_data(self) -> dict:
        data = {}
        for spec in self.field_specs:
            name = spec["name"]
            widget = self.widgets[name]
            widget_type = spec.get("type", "entry")

            if widget_type == "textarea":
                value = widget.get("1.0", "end").strip()
            elif widget_type == "multiselect":
                selected_indices = widget.curselection()
                values = [widget.choices[index][0] for index in selected_indices]
                value = ",".join(values)
            else:
                value = widget.variable.get().strip()
                if widget_type == "combo":
                    value = widget.value_map.get(value, value)

            if spec.get("required") and not value:
                raise ValueError(f"Le champ '{spec['label']}' est obligatoire.")

            if spec.get("date"):
                validate_date(value, spec["label"])
                value = normalize_date_input(value)
            if spec.get("percent"):
                validate_percent(value, spec["label"])

            data[name] = value
        return data

    def save(self):
        try:
            payload = self._collect_data()
            if self.on_validate:
                self.on_validate(payload)
        except ValueError as exc:
            messagebox.showerror(self.title, str(exc), parent=self.window)
            return

        self.result = payload
        self.window.destroy()

    def cancel(self):
        self.result = None
        self.window.destroy()
