"""Vérification de la consolidation sur un classeur fictif créé pour chaque test."""
from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from hashlib import sha256

from openpyxl import Workbook, load_workbook
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table

from crm_partage import publication, store


class PublicationExcel(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.book = Path(self.scratch.name) / "CRM_NSOFT.xlsx"
        workbook = Workbook()
        workbook.active.title = "Synthèse"
        workbook.active["A1"] = "=COUNTA(Actions!A6:A100)"
        for table, (title, prefix, _, label) in store.TABLES.items():
            sheet = workbook.create_sheet(title)
            headers = store.HEADERS[table]
            for index, name in enumerate(headers, 1):
                sheet.cell(5, index, name)
            sheet.cell(6, 1, f"{prefix}-0001")
            sheet.cell(6, headers.index(label) + 1, "Exemple")
            bounds = f"A5:{get_column_letter(len(headers))}6"
            sheet.add_table(Table(displayName=publication.EXCEL_TABLES[table], ref=bounds))
        workbook.save(self.book)
        workbook.close()
        self.registry = store.initialize_registry(self.book)

    def test_aucune_ecriture_sans_changement_ou_si_classeur_ouvert(self):
        old_hash = sha256(self.book.read_bytes()).digest()
        self.assertEqual(0, publication.publier(self.book, self.registry))
        store.submit(self.book, [{"table": "contacts", "id": store.new_id("contacts"),
                                  "before": {}, "values": {"Nom usuel": "Exemple"}}], "Sam")
        self.book.with_name("~$" + self.book.name).touch()
        with self.assertRaises(PermissionError):
            publication.publier(self.book, self.registry)
        self.assertEqual(old_hash, sha256(self.book.read_bytes()).digest())

    @unittest.skipUnless(os.name == "nt" and os.environ.get("CRM_TEST_EXCEL") == "1",
                         "Nécessite Excel pour Windows et CRM_TEST_EXCEL=1")
    def test_interaction_relance_et_cloture(self):
        contact, meeting, action = (store.new_id(t) for t in ("contacts", "interactions", "actions"))
        changes = [
            {"table": "contacts", "id": contact, "before": {}, "values": {"Nom usuel": "Contact de contrôle",
             "Téléphone pro": "+33 01 02 03 04 05"}},
            {"table": "interactions", "id": meeting, "before": {}, "values": {"Objet": "=libellé littéral",
             "Date": "2026-11-29", "ID contact": contact}},
            {"table": "actions", "id": action, "before": {}, "values": {"Action": "Rappeler", "ID contact": contact,
             "ID interaction": meeting, "Responsable": "Sam", "Échéance": "2026-12-03", "Statut": "À faire"}},
        ]
        first = store.submit(self.book, changes, "Alex")
        self.assertEqual(1, publication.publier(self.book, self.registry))
        data = store.load_state(self.book)
        self.assertIn(first, data["materialized"])
        self.assertEqual("=libellé littéral", data["interactions"][meeting]["Objet"])
        second = store.submit(self.book, [{"table": "actions", "id": action, "before": {"Statut": "À faire", "Clôturée le": ""},
            "values": {"Statut": "Terminée", "Clôturée le": "2026-12-03"}}], "Sam")
        self.assertEqual(1, publication.publier(self.book, self.registry))
        self.assertEqual(0, publication.publier(self.book, self.registry))
        result = store.load_state(self.book)
        self.assertIn(second, result["materialized"])
        self.assertEqual("Terminée", result["actions"][action]["Statut"])
        workbook = load_workbook(self.book)
        self.addCleanup(workbook.close)
        self.assertEqual("veryHidden", workbook[store.CHECKPOINT].sheet_state)
        for table, (sheet, *_) in store.TABLES.items():
            self.assertIn(publication.EXCEL_TABLES[table], workbook[sheet].tables)
        self.assertTrue(any(cell.data_type == "f" for row in workbook["Synthèse"] for cell in row))
        action_row = next(c.row for c in workbook["Actions"]["A"] if c.value == action)
        self.assertIsInstance(workbook["Actions"].cell(action_row, 4).value, datetime)

    @unittest.skipUnless(os.name == "nt", "Nécessite Windows PowerShell")
    def test_modification_externe_preservee(self):
        candidate = self.book.with_name("copie.xlsx")
        shutil.copyfile(self.book, candidate)
        with self.assertRaisesRegex(RuntimeError, "modifi"):
            publication._powershell("-Candidate", candidate, "-Target", self.book, "-ExpectedHash", "obsolete")
        self.assertEqual(candidate.read_bytes(), self.book.read_bytes())
