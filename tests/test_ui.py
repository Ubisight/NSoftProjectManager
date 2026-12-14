"""Parcours de saisie dans les widgets Tk, sur un registre temporaire."""

from datetime import date
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import time
import tkinter as tk
import unittest
from unittest.mock import patch

from openpyxl import Workbook

from crm_partage import store, ui


class FormTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.book = Path(tmp.name) / "a" / "CRM.xlsx"
        self.book.parent.mkdir()
        book = Workbook()
        book.remove(book.active)
        for table, (sheet_name, _, _, _) in store.TABLES.items():
            sheet = book.create_sheet(sheet_name)
            for col, header in enumerate(store.HEADERS[table], 1):
                sheet.cell(5, col, header)
        book.save(self.book)
        book.close()
        store.initialize_registry(self.book)
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Affichage Tk indisponible : {exc}")
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.errors = []
        self.root.report_callback_exception = lambda typ, exc, trace: self.errors.append(exc)
        self.addCleanup(lambda: self.assertEqual(self.errors, []))
        self.app = ui.open_crm(self.root, self.book, "Alex")
        self.app.withdraw()
        self.wait(lambda: self.app.loaded)
        with patch.object(self.app, "deiconify"):
            self.assertIs(self.app, ui.open_crm(self.root, self.book, "Alex"))

    def wait(self, condition):
        end = time.monotonic() + 7
        while not condition() and time.monotonic() < end:
            self.root.update()
            time.sleep(.01)
        self.assertTrue(condition(), self.app.status.get())

    def create(self, table, fields, links=None):
        form = self.app.form(table, initial=links)
        form.withdraw()
        for field, value in fields.items():
            widget = form.inputs[field]
            if isinstance(widget, tk.Text):
                widget.delete("1.0", "end")
                widget.insert("1.0", value)
            elif hasattr(widget, "set"):
                widget.set(value)
            else:
                widget.delete(0, "end")
                widget.insert(0, value)
        form.commit()
        self.wait(lambda: form.entity_id in self.app.state_crm[table])
        return form

    @patch("crm_partage.ui.messagebox.showerror", side_effect=AssertionError)
    def test_contact_exchange_and_follow_up_across_two_windows(self, _error):
        other = self.book.parent.parent / "b" / self.book.name
        shutil.copytree(self.book.parent, other.parent)
        soc = self.create("societes", {"Société": "Cabinet exemple"})
        contact = self.create("contacts", {"Nom usuel": "Camille Test"}, {"ID société": soc.entity_id})
        discussion = self.create("interactions",
                                 {"Objet": "Réunion administrative", "Compte rendu": "Budget validé.",
                                  "Objet de la relance": "Transmettre le compte rendu",
                                  "Date de relance": "21/12/2026", "Responsable de relance": "Sam"},
                                 {"ID contact": contact.entity_id})
        action = self.app.state_crm["actions"][discussion.follow_id]
        self.assertEqual(action["Échéance"], "2026-12-21")
        self.assertEqual(action["ID société"], soc.entity_id)
        self.assertEqual(action["ID interaction"], discussion.entity_id)
        self.assertEqual(ui._liens(self.app.state_crm, "contacts", contact.entity_id),
                         ([discussion.entity_id], [discussion.follow_id]))
        self.assertEqual(len(list((self.book.parent / store.JOURNAL).glob("*.json"))), 3)
        second = ui.open_crm(self.root, other, "Sam")
        second.withdraw()
        self.wait(lambda: second.loaded)
        for event in (self.book.parent / store.JOURNAL).glob("*.json"):
            shutil.copyfile(event, other.parent / store.JOURNAL / event.name)
        second._refresh(True)
        self.wait(lambda: discussion.follow_id in second.state_crm["actions"])
        second.trees["actions"].selection_set(discussion.follow_id)
        with patch("crm_partage.ui.messagebox.askyesno", return_value=True):
            second.complete_selected()
        self.wait(lambda: second.state_crm["actions"][discussion.follow_id]["Statut"] == "Terminée")
        for event in (other.parent / store.JOURNAL).glob("*.json"):
            if not (self.book.parent / store.JOURNAL / event.name).exists():
                shutil.copyfile(event, self.book.parent / store.JOURNAL / event.name)
        self.app._refresh(True)
        self.wait(lambda: self.app.state_crm["actions"][discussion.follow_id]["Statut"] == "Terminée")
        self.assertEqual(self.app.state_crm["actions"][discussion.follow_id]["Clôturée le"], date.today().isoformat())
        self.assertEqual(ui._lignes(self.app.state_crm, "actions", owner="Sam", action_filter="Ouvertes"), [])
        self.assertEqual(len(ui._lignes(self.app.state_crm, "actions", "camille", "Sam", "Clôturées")), 1)

    def test_edit_unchanged_or_invalid(self):
        form = self.create("contacts", {"Nom usuel": "Zoé Exemple"})
        edit = self.app.form("contacts", form.entity_id)
        edit.withdraw()
        self.assertEqual(edit.changes(), [])
        edit.inputs["Fonction"].insert(0, "Comptabilité")
        self.assertEqual(edit.changes()[0]["before"], {"Fonction": ""})
        edit.cancel()
        meeting = self.app.form("interactions")
        meeting.withdraw()
        meeting.inputs["Objet"].insert(0, "Appel")
        meeting.inputs["Date de relance"].insert(0, "31/02/2026")
        with self.assertRaisesRegex(ValueError, "Date de relance"):
            meeting.changes()
        meeting.inputs["Date de relance"].delete(0, "end")
        meeting.inputs["Date de relance"].insert(0, "12/12/2026")
        with self.assertRaisesRegex(ValueError, "objet de la relance"):
            meeting.changes()
        meeting.cancel()


if __name__ == "__main__":
    unittest.main()
