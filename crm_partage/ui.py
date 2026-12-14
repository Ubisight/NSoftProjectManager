"""Fenêtre de saisie et de consultation du CRM partagé de NSOFT."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path
import re
import tkinter as tk
from tkinter import messagebox, ttk
import unicodedata
import uuid

from . import store


# Ordre des onglets et colonnes utiles dans la vue d'ensemble. Le détail
# d'une fiche conserve toutes les colonnes du registre, y compris sa source.
VUES = {
    "actions": ("Relances", (("Action", 270), ("Échéance", 94), ("Responsable", 120),
                            ("Statut", 105), ("Société liée", 150), ("Contact lié", 140))),
    "contacts": ("Contacts", (("Nom usuel", 180), ("Société liée", 175), ("Fonction", 175),
                             ("Courriel pro", 195), ("Téléphone pro", 125))),
    "societes": ("Sociétés", (("Société", 210), ("Relation", 175), ("Secteur", 180),
                             ("Ville", 150), ("Responsable NSOFT", 150))),
    "interactions": ("Journal", (("Date", 94), ("Objet", 245), ("Canal", 90),
                                ("Société liée", 160), ("Contact lié", 145),
                                ("Interlocuteur NSOFT", 145))),
}
ID = {"actions": "ID action", "contacts": "ID contact", "societes": "ID société",
      "interactions": "ID interaction"}
TITRE = {"actions": "Action", "contacts": "Nom usuel", "societes": "Société",
         "interactions": "Objet"}
RESPONSABLE = {"actions": "Responsable", "contacts": "Responsable NSOFT",
               "societes": "Responsable NSOFT", "interactions": "Interlocuteur NSOFT"}
LIENS = {"ID société": "societes", "ID contact": "contacts", "ID interaction": "interactions"}
DATES = {"Date", "Échéance", "Vérifié le", "Clôturée le", "Date de relance"}
MULTILIGNE = {"Contexte commercial", "Contexte", "Compte rendu", "Décisions", "Engagements",
              "Suite prévue", "Résultat", "Source"}
CHAMPS = {
    "societes": ("Société", "Relation", "Secteur", "Responsable NSOFT", "Site web", "Adresse",
                 "Code postal", "Ville", "Pays", "Contexte commercial"),
    "contacts": ("Nom usuel", "ID société", "Fonction", "Service", "Courriel pro", "Téléphone pro",
                 "Canal préféré", "Responsable NSOFT", "Rôle commercial", "Contexte"),
    "interactions": ("Objet", "Date", "Canal", "Sens", "ID société", "ID contact",
                     "Interlocuteur NSOFT", "Autres participants", "Affaire", "Compte rendu",
                     "Décisions", "Engagements", "Suite prévue"),
    "actions": ("Action", "Échéance", "Responsable", "Statut", "Priorité", "Affaire",
                "ID société", "ID contact", "ID interaction", "Résultat"),
}
LIBELLES = {"ID société": "Société", "ID contact": "Contact", "ID interaction": "Échange associé",
            "Nom usuel": "Nom du contact", "Action": "Action à réaliser"}
CLOTURES = {"Terminée", "Annulée"}


def _texte(value):
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat()
    return str(value)


def _cle(value):
    return "".join(ch for ch in unicodedata.normalize("NFKD", _texte(value).casefold())
                   if not unicodedata.combining(ch))


def _date_iso(value):
    value = _texte(value).strip()
    if not value:
        return ""
    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            pass
    raise ValueError("Saisissez la date au format JJ/MM/AAAA.")


def _date_fr(value):
    value = _texte(value)
    try:
        return date.fromisoformat(value[:10]).strftime("%d/%m/%Y")
    except ValueError:
        return value


def _event_uuid(value):
    try:
        return str(uuid.UUID(value)) == value
    except (TypeError, ValueError, AttributeError):
        return False


def _titre(state, table, identifier):
    return state.get(table, {}).get(identifier, {}).get(TITRE[table], "")


def _descr(state, field, value):
    if not value:
        return ""
    if field in DATES:
        return _date_fr(value)
    if field in LIENS:
        return _texte(_titre(state, LIENS[field], value) or value)
    return _texte(value)


def _liens(state, table, identifier):
    """Références métier, dont les contacts secondaires et les actions liées par échange."""
    contacts = ({identifier} if table == "contacts" else
                {i for i, c in state["contacts"].items() if c.get("ID société") == identifier})
    def concerne(row):
        if table == "societes" and row.get("ID société") == identifier:
            return True
        participants = set(re.findall(r"(?<![\w-])CT-[\w-]+", _texte(row.get("Autres participants"))))
        return row.get("ID contact") in contacts or bool(participants & contacts)
    journal = {i for i, e in state["interactions"].items() if concerne(e)}
    actions = [i for i, e in state["actions"].items() if concerne(e) or e.get("ID interaction") in journal]
    return (sorted(journal, key=lambda i: _texte(state["interactions"][i].get("Date")), reverse=True),
            sorted(actions, key=lambda i: _texte(state["actions"][i].get("Échéance")) or "9999"))


def _lignes(state, table, search="", owner="", action_filter="Toutes"):
    needle = _cle(search).strip()
    today = date.today().isoformat()
    rows = []
    for identifier, row in state[table].items():
        if owner and _cle(row.get(RESPONSABLE[table])) != _cle(owner):
            continue
        due = _texte(row.get("Échéance"))[:10]
        done = row.get("Statut") in CLOTURES
        if table == "actions":
            if action_filter == "Ouvertes" and done:
                continue
            if action_filter == "Clôturées" and not done:
                continue
            if action_filter == "Échues" and (done or not due or due >= today):
                continue
            if action_filter == "Sans échéance" and (done or due):
                continue
        labels = {"Société liée": _titre(state, "societes", row.get("ID société")),
                  "Contact lié": _titre(state, "contacts", row.get("ID contact"))}
        if needle and not any(needle in _cle(v) for v in (*row.values(), *labels.values())):
            continue
        display = tuple(_descr(state, key, labels.get(key, row.get(key))) for key, _ in VUES[table][1])
        if table == "actions":
            order = (done, due or "9999", _cle(row.get("Action")))
        elif table == "interactions":
            order = (_texte(row.get("Date")), identifier)
        else:
            order = (_cle(row.get(TITRE[table])), identifier)
        rows.append((order, identifier, display, table == "actions" and bool(due) and not done and due < today))
    return sorted(rows, key=lambda record: record[0], reverse=table == "interactions")


def _signature(book):
    """Contrôle peu coûteux sur les arrivées Proton avant d'ouvrir à nouveau le XLSX."""
    info = book.stat()
    entries = []
    journal = book.parent / "Journal_CRM"
    if journal.is_dir():
        for path in journal.iterdir():
            if path.suffix.casefold() not in (".json", ".id"):
                continue
            stat = path.stat()
            entries.append((path.name, stat.st_size, stat.st_mtime_ns))
    return info.st_size, info.st_mtime_ns, tuple(sorted(entries))


def open_crm(parent, workbook: Path, author: str, on_change=None, *, registry_id=None):
    """Ouvre la vraie fenêtre dans la boucle Tk de Project Manager ; une par classeur."""
    path = Path(workbook).resolve()
    windows = getattr(parent, "_nsoft_crm_windows", None)
    if windows is None:
        windows = parent._nsoft_crm_windows = {}
    previous = windows.get(path)
    if previous is not None and previous.winfo_exists():
        previous.deiconify()
        previous.lift()
        previous.focus_set()
        return previous
    window = CrmWindow(parent, path, author, on_change, registry_id)
    windows[path] = window
    return window


class CrmWindow(tk.Toplevel):
    def __init__(self, parent, book, author, on_change, registry_id=None):
        super().__init__(parent)
        self.book = book
        self.registry_id = registry_id
        self.on_change = on_change
        self.state_crm = {table: {} for table in VUES}
        self.signature = None
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="lecture-crm")
        self.operation = None
        self.poll_handle = None
        self.repaint_handle = None
        self.closed = False
        self.write_busy = False
        self.loaded = False
        self.refresh_requested = False
        self.last_applied = None
        self.error_message = ""
        self.notice = ""
        self.author = tk.StringVar(self, value=(author or "").strip())
        self.search = tk.StringVar(self)
        self.owner = tk.StringVar(self, value="Tous")
        self.scope = tk.StringVar(self, value="Ouvertes")
        self.summary = tk.StringVar(self)
        self.status = tk.StringVar(self, value="Ouverture du registre partagé…")
        self.table = "actions"
        self.trees = {}
        self.write_buttons = []
        self.title("CRM partagé · NSOFT Ingénierie")
        self.geometry(f"{min(1140,self.winfo_screenwidth()-30)}x{min(740,self.winfo_screenheight()-90)}")
        self.minsize(750, 430)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Destroy>", self._destroyed, add="+")
        self._widgets()
        self._refresh()

    def _widgets(self):
        root = ttk.Frame(self, padding=(16, 12))
        root.pack(fill="both", expand=True)
        head = ttk.Frame(root)
        head.pack(fill="x")
        ttk.Label(head, text="CRM partagé", font=("Segoe UI", 20, "bold")).pack(side="left")
        self.author_box = ttk.Combobox(head, textvariable=self.author, width=19)
        self.author_box.pack(side="right")
        ttk.Label(head, text="Saisi par").pack(side="right", padx=(8, 5))
        ttk.Label(root, text=str(self.book), anchor="w", wraplength=900).pack(fill="x", pady=(2, 7))
        ttk.Label(root, textvariable=self.summary, font=("Segoe UI", 10, "bold")).pack(anchor="w")
        bar = ttk.Frame(root)
        bar.pack(fill="x", pady=(10, 7))
        for label, table in (("Nouvelle société", "societes"), ("Nouveau contact", "contacts"),
                             ("Consigner un échange", "interactions"), ("Nouvelle relance", "actions")):
            btn = ttk.Button(bar, text=label, command=lambda t=table: self.new_record(t))
            btn.pack(side="left", padx=(0, 5))
            self.write_buttons.append(btn)
        ttk.Button(bar, text="Actualiser", command=lambda: self._refresh(True)).pack(side="right")
        self.alert_btn = ttk.Button(bar, text="Vérifications", command=self.alerts)
        self.alert_btn.pack(side="right", padx=4)
        filters = ttk.Frame(root)
        filters.pack(fill="x", pady=(0, 6))
        ttk.Label(filters, text="Rechercher").pack(side="left")
        ttk.Entry(filters, textvariable=self.search, width=26).pack(side="left", padx=(5, 12))
        ttk.Label(filters, text="Responsable").pack(side="left")
        self.owner_box = ttk.Combobox(filters, state="readonly", textvariable=self.owner, width=17)
        self.owner_box.pack(side="left", padx=(5, 12))
        self.scope_box = ttk.Combobox(filters, state="readonly", textvariable=self.scope, width=15,
                                      values=("Ouvertes", "Échues", "Sans échéance", "Clôturées", "Toutes"))
        self.scope_box.pack(side="left")
        self.tabs = ttk.Notebook(root)
        self.tabs.pack(fill="both", expand=True)
        for table, (title, cols) in VUES.items():
            frame = ttk.Frame(self.tabs, padding=4)
            self.tabs.add(frame, text=title)
            tree = ttk.Treeview(frame, columns=[k for k, _ in cols], show="headings", selectmode="browse")
            tree.grid(row=0, column=0, sticky="nsew")
            for key, width in cols:
                tree.heading(key, text=key)
                tree.column(key, width=width, minwidth=min(width,65), stretch=True)
            ybar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
            xbar = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
            ybar.grid(row=0, column=1, sticky="ns")
            xbar.grid(row=1, column=0, sticky="ew")
            tree.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)
            tree.tag_configure("echue", foreground="#9a3a1b")
            frame.rowconfigure(0, weight=1)
            frame.columnconfigure(0, weight=1)
            tree.bind("<Double-1>", lambda _e: self.show_selected())
            tree.bind("<Return>", lambda _e: self.show_selected())
            self.trees[table] = tree
        self.tabs.bind("<<NotebookTabChanged>>", self._tab_changed)
        line = ttk.Frame(root)
        line.pack(fill="x", pady=(7, 2))
        ttk.Button(line, text="Ouvrir la fiche", command=self.show_selected).pack(side="left")
        modify = ttk.Button(line, text="Modifier", command=self.edit_selected)
        modify.pack(side="left", padx=5)
        self.finish_btn = ttk.Button(line, text="Marquer terminée", command=self.complete_selected)
        self.finish_btn.pack(side="left")
        self.write_buttons += [modify, self.finish_btn]
        ttk.Label(root, textvariable=self.status, anchor="w", wraplength=980).pack(fill="x", pady=(6, 0))
        for var in (self.search, self.owner, self.scope):
            var.trace_add("write", self._schedule_paint)
        self._availability()

    def _destroyed(self, event):
        if event.widget is not self or self.closed:
            return
        self.closed = True
        for key in ("poll_handle", "repaint_handle"):
            handle = getattr(self, key)
            if handle:
                try:
                    self.after_cancel(handle)
                except tk.TclError:
                    pass
        self.worker.shutdown(wait=False, cancel_futures=True)

    def _close(self):
        if self.write_busy:
            self.bell()
            return
        self.destroy()

    def _schedule(self, ms, callback):
        if self.poll_handle:
            self.after_cancel(self.poll_handle)
        self.poll_handle = self.after(ms, callback)

    def _refresh(self, force=False):
        if self.closed:
            return
        if self.operation:
            self.refresh_requested |= force
            return
        signature = self.signature
        def read():
            current = _signature(self.book)
            state = store.load_state(self.book) if force or signature != current else None
            return current, state
        self.operation = self.worker.submit(read)
        self._schedule(70, self._read_result)

    def _read_result(self):
        if not self.operation.done():
            self._schedule(100, self._read_result)
            return
        operation, self.operation = self.operation, None
        try:
            signature, state = operation.result()
            self.signature = signature
            self.error_message = ""
            if state is not None:
                if self.registry_id and state["registry_id"] and state["registry_id"] != self.registry_id:
                    raise ValueError("Le registre a changé. Vérifiez le dossier partagé dans les réglages CRM.")
                self.registry_id = self.registry_id or state["registry_id"]
                self.state_crm = state
                self.loaded = True
                self._owners()
                self._paint()
                applied = tuple(state.get("applied", ()))
                if applied != self.last_applied:
                    self.last_applied = applied
                    self._changed()
        except Exception as exc:
            self.signature = None
            self.error_message = f"Actualisation impossible. {exc}"
        self._availability()
        force, self.refresh_requested = self.refresh_requested, False
        self._schedule(10 if force else 5000, lambda: self._refresh(force))

    def _changed(self):
        if self.on_change:
            try:
                self.on_change()
            except Exception as exc:
                self.notice = f"L’actualisation du classeur reste en attente. {exc}"

    def _owners(self):
        people = {self.author.get().strip()}
        for tab in VUES:
            people.update(_texte(row.get(RESPONSABLE[tab])).strip() for row in self.state_crm[tab].values())
        choices = sorted(people - {""}, key=_cle)
        self.owner_box.configure(values=["Tous", *choices])
        self.author_box.configure(values=choices)

    def _availability(self):
        ready = self.loaded and bool(self.state_crm.get("registry_id")) and not self.error_message
        for b in self.write_buttons:
            b.configure(state="normal" if ready and not self.write_busy else "disabled")
        alerts = len(self.state_crm.get("conflicts", ())) + len(self.state_crm.get("pending", ()))
        self.alert_btn.configure(text=f"Vérifications ({alerts})", state="normal" if alerts else "disabled")
        if self.write_busy:
            msg = "Enregistrement sur ce poste…"
        elif self.error_message:
            msg = self.error_message
        elif not self.loaded:
            msg = "Lecture du registre partagé…"
        elif not self.state_crm.get("registry_id"):
            msg = "Lecture seule. Le fichier d’identification du journal partagé doit encore arriver par Proton Drive."
        else:
            msg = self.notice or "Le CRM affiche les saisies reçues sur ce poste. Proton Drive les transmet aux autres postes."
        if alerts:
            msg += f"  {alerts} vérification(s) disponible(s)."
        publication = getattr(self.on_change, "message", "")
        if publication:
            msg += "  " + str(publication)
        self.status.set(msg)

    def _tab_changed(self, _event=None):
        self.table = tuple(VUES)[self.tabs.index("current")]
        if self.table == "actions":
            self.scope_box.pack(side="left")
            self.finish_btn.pack(side="left")
        else:
            self.scope_box.pack_forget()
            self.finish_btn.pack_forget()
        self._paint()

    def _schedule_paint(self, *_args):
        if self.repaint_handle:
            self.after_cancel(self.repaint_handle)
        self.repaint_handle = self.after(90, self._paint)

    def _paint(self):
        self.repaint_handle = None
        state = self.state_crm
        table = self.table
        tree = self.trees[table]
        selection = tree.selection()
        fraction = tree.yview()[0]
        rows = _lignes(state, table, self.search.get(), "" if self.owner.get()=="Tous" else self.owner.get(), self.scope.get())
        children = tree.get_children()
        if children:
            tree.delete(*children)
        for _order, ident, values, late in rows:
            tree.insert("", "end", iid=ident, values=values, tags=("echue",) if late else ())
        if selection and tree.exists(selection[0]):
            tree.selection_set(selection[0])
        tree.yview_moveto(fraction)
        actions = [x for x in state["actions"].values() if x.get("Statut") not in CLOTURES]
        overdue = sum(1 for x in actions if "" < _texte(x.get("Échéance"))[:10] < date.today().isoformat())
        self.summary.set(f"{len(state['contacts'])} contacts     ·     {len(state['societes'])} sociétés"
                         f"     ·     {len(actions)} relances ouvertes, dont {overdue} échue(s)")

    def _selected(self):
        rows = self.trees[self.table].selection()
        if not rows:
            messagebox.showinfo("CRM partagé", "Sélectionnez une ligne dans la liste.", parent=self)
            return None
        return rows[0]

    def show_selected(self):
        identifier = self._selected()
        if identifier:
            self.detail(self.table, identifier)

    def edit_selected(self):
        identifier = self._selected()
        if identifier:
            self.form(self.table, identifier)

    def new_record(self, table):
        initial = {}
        rows = self.trees[self.table].selection()
        if rows and table in {"interactions", "actions", "contacts"}:
            row = self.state_crm[self.table][rows[0]]
            if self.table == "societes":
                initial["ID société"] = rows[0]
            elif self.table == "contacts":
                initial["ID société"] = row.get("ID société", "")
                if table != "contacts":
                    initial["ID contact"] = rows[0]
            elif self.table == "interactions" and table=="actions":
                initial.update({k: row.get(k, "") for k in ("ID société","ID contact","Affaire")})
                initial["ID interaction"] = rows[0]
        self.form(table, initial=initial)

    def form(self, table, identifier=None, initial=None):
        if self.write_busy or self.error_message or not self.state_crm.get("registry_id"):
            return
        if not self.author.get().strip():
            messagebox.showinfo("Saisi par", "Indiquez votre nom dans « Saisi par » avant la saisie.", parent=self)
            self.author_box.focus_set()
            return
        return RecordForm(self, table, identifier, initial or {})

    def complete_selected(self):
        ident = self._selected()
        if not ident or self.table!="actions":
            return
        row = self.state_crm["actions"][ident]
        if row.get("Statut") in CLOTURES:
            messagebox.showinfo("Relance clôturée", "Cette relance est déjà clôturée.", parent=self)
            return
        if not messagebox.askyesno("Terminer la relance", _texte(row.get("Action"))+"\n\nMarquer cette relance terminée aujourd’hui ?", parent=self):
            return
        values = {"Statut":"Terminée", "Clôturée le":date.today().isoformat()}
        before = {key:_texte(row.get(key)) for key in values}
        self.save([{"table":"actions","id":ident,"values":values,"before":before}], str(uuid.uuid4()), self)

    def save(self, changes, event_id, dialog, resolves=None):
        if self.write_busy:
            return
        author = self.author.get().strip()
        if not author:
            messagebox.showerror("Auteur manquant", "Renseignez votre nom dans « Saisi par ».", parent=dialog)
            return
        # Une lecture en arrière-plan peut être en cours. Le worker séquentiel termine
        # cette lecture avant d'enregistrer en contrôlant les valeurs d'origine.
        self.write_busy = True
        self._availability()
        if dialog is not self:
            dialog.protocol("WM_DELETE_WINDOW", lambda: None)
        self.operation = self.worker.submit(store.submit, self.book, changes, author, event_id,
                                            resolves=resolves or (), expected_registry=self.registry_id)
        def completed():
            if not self.operation.done():
                self._schedule(100, completed)
                return
            op, self.operation = self.operation, None
            self.write_busy = False
            try:
                op.result()
            except Exception as exc:
                if dialog is not self and dialog.winfo_exists():
                    dialog.protocol("WM_DELETE_WINDOW", dialog.destroy)
                messagebox.showerror("Enregistrement à vérifier", str(exc), parent=dialog if dialog.winfo_exists() else self)
            else:
                self.notice = "Saisie enregistrée sur ce poste. Sa réception ailleurs dépend de la synchronisation Proton Drive."
                if dialog is not self and dialog.winfo_exists():
                    dialog.destroy()
            self._availability()
            self._refresh(True)
        self._schedule(70, completed)

    def detail(self, table, identifier):
        row = self.state_crm[table].get(identifier)
        if not row:
            return
        window = tk.Toplevel(self)
        window.title(_texte(row.get(TITRE[table])) or "Fiche CRM")
        window.geometry("760x580")
        container = ttk.Frame(window, padding=12)
        container.pack(fill="both", expand=True)
        text = tk.Text(container, wrap="word", borderwidth=0, padx=10, pady=8, font=("Segoe UI",10))
        bar = ttk.Scrollbar(container, orient="vertical", command=text.yview)
        bar.pack(side="right", fill="y")
        text.configure(yscrollcommand=bar.set)
        text.pack(fill="both", expand=True)
        text.tag_configure("titre", font=("Segoe UI",15,"bold"), spacing3=10)
        text.tag_configure("champ", font=("Segoe UI",10,"bold"))
        text.insert("end", _texte(row.get(TITRE[table]))+"\n","titre")
        for key,value in row.items():
            if value and key != TITRE[table]:
                text.insert("end", key+"    ", "champ")
                text.insert("end", _descr(self.state_crm,key,value)+"\n")
        if table in {"societes", "contacts"}:
            journal, actions = _liens(self.state_crm,table,identifier)
            for group, ids, label in (("actions",actions,"Relances"),("interactions",journal,"Historique")):
                text.insert("end", f"\n{label} ({len(ids)})\n","titre")
                for i in ids:
                    item=self.state_crm[group][i]
                    text.insert("end", _date_fr(item.get("Date") or item.get("Échéance"))+"  "+_texte(item.get(TITRE[group]))+"\n","champ")
                    if group=="actions":
                        text.insert("end", f"{item.get('Responsable') or 'À attribuer'} · {item.get('Statut') or 'À préciser'}\n")
                    else:
                        text.insert("end", _texte(item.get("Compte rendu"))+"\n")
        text.configure(state="disabled")
        footer=ttk.Frame(window,padding=(12,0,12,10))
        footer.pack(fill="x")
        ttk.Button(footer,text="Fermer",command=window.destroy).pack(side="right")
        if self.state_crm.get("registry_id") and not self.error_message:
            def modify():
                window.destroy()
                self.form(table,identifier)
            ttk.Button(footer,text="Modifier la fiche",command=modify).pack(side="right",padx=5)

    def alerts(self):
        alerts=[(True,a) for a in self.state_crm.get("conflicts",())]
        alerts += [(False,a) for a in self.state_crm.get("pending",())]
        if not alerts:
            return
        window = tk.Toplevel(self)
        window.title("Vérifications du CRM")
        window.geometry("850x600")
        frame = ttk.Frame(window,padding=12)
        frame.pack(fill="both",expand=True)
        ttk.Label(frame, text="Saisies à vérifier", font=("Segoe UI",16,"bold")).pack(anchor="w")
        choice=ttk.Combobox(frame,state="readonly",values=[
            f"{i+1}. {'Conflit' if conflict else 'En attente'} · {a.get('author') or 'Auteur inconnu'} · {a.get('message','')}"
            for i,(conflict,a) in enumerate(alerts)])
        choice.pack(fill="x",pady=9)
        memo=tk.Text(frame,wrap="word",height=14)
        memo.pack(fill="both",expand=True)
        buttons=ttk.Frame(frame)
        buttons.pack(fill="x",pady=7)
        def select(_event=None):
            conflict,a=alerts[choice.current()]
            for child in buttons.winfo_children():
                child.destroy()
            memo.configure(state="normal")
            memo.delete("1.0","end")
            memo.insert("end", _texte(a.get("message"))+"\n\n")
            proposals=[]
            for change in a.get("changes",[]):
                table=change.get("table")
                if table not in VUES:
                    continue
                ident=change["id"]
                current=self.state_crm[table].get(ident,{})
                memo.insert("end",f"{VUES[table][0]} · {current.get(TITRE[table]) or ident}\n")
                new_values={k:v for k,v in change["values"].items()
                            if k!=ID[table] and _texte(current.get(k))!=_texte(v)}
                for k,v in new_values.items():
                    memo.insert("end",f"{LIBELLES.get(k,k)}\n  Valeur visible   {_texte(current.get(k)) or '—'}\n  Valeur proposée   {_texte(v) or '—'}\n")
                if new_values:
                    proposals.append({"table":table,"id":ident,"values":new_values,
                                      "before":{k:_texte(current.get(k)) for k in new_values} if current else {}})
            memo.configure(state="disabled")
            ttk.Button(buttons,text="Fermer",command=window.destroy).pack(side="right")
            if conflict and _event_uuid(a.get("event_id")) and self.state_crm.get("registry_id") and not self.error_message:
                def resolve(use_proposal):
                    question=("Appliquer les valeurs proposées affichées ci-dessus ?" if use_proposal
                              else "Conserver les valeurs visibles et clore ce conflit ?")
                    if messagebox.askyesno("Arbitrer la saisie",question,parent=window):
                        self.save(proposals if use_proposal else [],str(uuid.uuid4()),window,[a["event_id"]])
                ttk.Button(buttons,text="Conserver les valeurs visibles",command=lambda:resolve(False)).pack(side="left")
                if proposals:
                    ttk.Button(buttons,text="Appliquer les valeurs proposées",command=lambda:resolve(True)).pack(side="left",padx=5)
        choice.bind("<<ComboboxSelected>>",select)
        choice.current(0)
        select()


class RecordForm(tk.Toplevel):
    """La saisie conserve son état d'origine pendant l'arrivée de nouvelles versions."""

    def __init__(self, app, table, identifier, initial):
        super().__init__(app)
        self.app = app
        self.table = table
        self.editing = identifier is not None
        self.entity_id = identifier or store.new_id(table)
        self.event_id = str(uuid.uuid4())
        self.follow_id = store.new_id("actions") if table == "interactions" and not self.editing else None
        self.old = dict(app.state_crm[table].get(identifier, {}))
        self.inputs = {}
        self.link_ids = {}
        self.transient(app)
        self.title(("Modifier" if self.editing else "Créer") + " · " + {
            "contacts": "Contact", "societes": "Société", "interactions": "Échange", "actions": "Relance"
        }[table])
        self.geometry(f"{min(710,self.winfo_screenwidth()-45)}x{min(700,self.winfo_screenheight()-120)}")
        self.minsize(450, 330)
        shell = ttk.Frame(self, padding=12)
        shell.pack(fill="both", expand=True)
        ttk.Label(shell, text=self.title(), font=("Segoe UI", 15, "bold")).pack(anchor="w", pady=(0, 6))
        footer = ttk.Frame(shell)
        footer.pack(side="bottom", fill="x", pady=(9, 0))
        ttk.Button(footer, text="Enregistrer", command=self.commit).pack(side="right")
        ttk.Button(footer, text="Annuler", command=self.cancel).pack(side="right", padx=(0, 6))
        ttk.Label(footer, text="* Champ obligatoire").pack(side="left")
        canvas = tk.Canvas(shell, highlightthickness=0, borderwidth=0)
        ybar = ttk.Scrollbar(shell, orient="vertical", command=canvas.yview)
        ybar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        canvas.configure(yscrollcommand=ybar.set)
        body = ttk.Frame(canvas, padding=(3, 4, 9, 7))
        body.columnconfigure(1, weight=1)
        inner = canvas.create_window(0, 0, anchor="nw", window=body)
        body.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(inner, width=e.width))
        self.bind("<MouseWheel>", lambda e: canvas.yview_scroll(-int(e.delta / 120), "units"), add="+")
        def reveal(event):
            field = event.widget
            if field not in self.inputs.values():
                return
            top = field.winfo_rooty() - body.winfo_rooty()
            bottom = top + field.winfo_height()
            view = canvas.canvasy(0)
            if top < view or bottom > view + canvas.winfo_height():
                canvas.yview_moveto(max(0, top-8) / max(1, body.winfo_height()))
        self.bind("<FocusIn>", reveal, add="+")
        author = app.author.get().strip()
        today = date.today().isoformat()
        if self.editing:
            defaults = self.old
        else:
            defaults = {"Relation": "À qualifier", "Date": today, "Interlocuteur NSOFT": author,
                        "Statut": "À faire", "Priorité": "Normale", "Vérifié le": today,
                        "Source": f"Saisie CRM de {author} du {_date_fr(today)}", **initial}
        fields = list(CHAMPS[table])
        if table in {"contacts", "societes"}:
            fields.append("Vérifié le")
        fields.append("Source")
        self.record_fields = fields
        for index, field in enumerate(fields):
            self.add_field(body, index, field, _texte(defaults.get(field)), field == TITRE[table] or field=="Date")
        if self.follow_id:
            start = len(fields)
            ttk.Label(body, text="Relance associée (facultative)", font=("Segoe UI",11,"bold")).grid(
                row=start, column=0, columnspan=2, sticky="w", pady=(16, 5))
            for offset, field in enumerate(("Objet de la relance", "Date de relance", "Responsable de relance"), 1):
                self.add_field(body, start+offset, field, "", False)
        self.bind("<Control-Return>", lambda _event: self.commit())
        self.bind("<Escape>", lambda _event: self.cancel())
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        self.grab_set()
        self.inputs[TITRE[table]].focus_set()

    def add_field(self, body, row, field, value, required):
        label = LIBELLES.get(field, field) + (" *" if required else "")
        if field in DATES:
            label += "\nJJ/MM/AAAA"
            value = _date_fr(value)
        ttk.Label(body, text=label).grid(row=row, column=0, sticky="nw", padx=(0, 12), pady=5)
        if field in LIENS:
            table = LIENS[field]
            records = self.app.state_crm[table]
            labels = {"": ""}
            names = {}
            for record in records.values():
                name = _cle(record.get(TITRE[table]))
                names[name] = names.get(name, 0) + 1
            for ident, record in sorted(records.items(), key=lambda pair: _cle(pair[1].get(TITRE[table]))):
                name = _texte(record.get(TITRE[table])) or ident
                if names.get(_cle(name), 0) > 1:
                    company = _titre(self.app.state_crm, "societes", record.get("ID société"))
                    name = f"{name} · {company}  [{ident}]" if company else f"{name}  [{ident}]"
                if name in labels:
                    name += f"  [{ident}]"
                labels[name] = ident
            if value and value not in labels.values():
                labels[value] = value
            self.link_ids[field] = labels
            widget = ttk.Combobox(body, state="readonly", values=list(labels))
            widget.set(next(label for label, ident in labels.items() if ident == value))
        elif field in store.CHOICES:
            choices = ["", *store.CHOICES[field]]
            if value not in choices:
                choices.append(value)
            widget = ttk.Combobox(body, state="readonly", values=choices)
            widget.set(value)
        elif field in RESPONSABLE.values() or field == "Responsable de relance":
            widget = ttk.Combobox(body, values=self.app.author_box.cget("values"))
            widget.set(value)
        elif field in MULTILIGNE:
            widget = tk.Text(body, height=3 if field != "Source" else 2, width=28,
                             wrap="word", font=("Segoe UI", 9), relief="solid", borderwidth=1)
            widget.insert("1.0", value)
        else:
            widget = ttk.Entry(body)
            widget.insert(0, value)
        widget.grid(row=row, column=1, sticky="ew", pady=4)
        self.inputs[field] = widget

    def value(self, field):
        widget = self.inputs[field]
        value = widget.get("1.0", "end-1c") if isinstance(widget, tk.Text) else widget.get()
        if field in LIENS:
            return self.link_ids[field][value]
        if field in DATES:
            try:
                return _date_iso(value)
            except ValueError as exc:
                raise ValueError(f"{field} — {exc}") from None
        return value if self.editing and value == _texte(self.old.get(field)) else value.strip()

    def changes(self):
        data = {field: self.value(field) for field in self.record_fields}
        if not data[TITRE[self.table]]:
            raise ValueError(f"Renseignez le champ « {LIBELLES.get(TITRE[self.table], TITRE[self.table])} ».")
        if self.table == "interactions" and not data["Date"]:
            raise ValueError("Indiquez la date de l’échange.")
        links_changed = any(data[key] != _texte(self.old.get(key)) for key in LIENS if key in data)
        if self.table in {"interactions", "actions"} and (not self.editing or links_changed):
            parent = self.app.state_crm["interactions"].get(data.get("ID interaction"), {})
            for key in ("ID contact", "ID société"):
                if not data[key] and parent.get(key):
                    data[key] = parent[key]
            contact = self.app.state_crm["contacts"].get(data["ID contact"], {})
            if contact.get("ID société"):
                if not data["ID société"]:
                    data["ID société"] = contact["ID société"]
                elif contact["ID société"] != data["ID société"]:
                    raise ValueError("Le contact sélectionné appartient à une autre société.")
        if self.table == "actions" and data["Statut"] != self.old.get("Statut"):
            data["Clôturée le"] = (
                _texte(self.old.get("Clôturée le")) or date.today().isoformat()
                if data["Statut"] in CLOTURES else ""
            )
        values = {key: value for key, value in data.items() if _texte(self.old.get(key)) != value}
        changes = []
        if values:
            changes.append({"table": self.table, "id": self.entity_id, "values": values,
                            "before": {key: _texte(self.old.get(key)) for key in values} if self.editing else {}})
        if self.follow_id:
            action = self.value("Objet de la relance")
            due = self.value("Date de relance")
            owner = self.value("Responsable de relance")
            if not action and (due or owner):
                raise ValueError("Précisez l’objet de la relance, ou effacez sa date et son responsable.")
            if action:
                follow = {"Action": action, "Échéance": due, "Responsable": owner, "Statut": "À faire",
                          "Priorité": "Normale", "ID interaction": self.entity_id,
                          **{key: data[key] for key in ("ID société", "ID contact", "Affaire", "Source")}}
                changes.append({"table": "actions", "id": self.follow_id, "before": {},
                                "values": {key: value for key, value in follow.items() if value}})
        return changes

    def cancel(self):
        if not self.app.write_busy:
            self.destroy()

    def commit(self):
        if self.app.write_busy:
            return
        try:
            changes = self.changes()
        except ValueError as exc:
            messagebox.showerror("Saisie à compléter", str(exc), parent=self)
            return
        if changes:
            self.app.save(changes, self.event_id, self)
        else:
            messagebox.showinfo("Fiche CRM", "Aucun champ modifié.", parent=self)
