"""Test du bouton CRM de Project Manager sur un registre temporaire."""
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import tkinter as tk
import unittest
from unittest.mock import patch
from uuid import uuid4

from openpyxl import Workbook

from nsoft_project_manager.config import AppConfig
import gestionnaire_crm as integration
from crm_partage import store


class GestionnaireTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.classeur = self.base / "CRM" / integration.CLASSEUR
        self.classeur.parent.mkdir()
        book = Workbook()
        book.remove(book.active)
        for table, (onglet, _, _, _) in store.TABLES.items():
            feuille = book.create_sheet(onglet)
            for index, titre in enumerate(store.HEADERS[table], 1):
                feuille.cell(5, index, titre)
        book["Actions"].append(["ACT-0001", "Action de vérification", "Alex", None, "À faire"])
        book.save(self.classeur)
        book.close()

    def test_refuse_un_registre_absent_ou_different(self):
        with patch.object(integration, "REGISTRE", str(uuid4())):
            with self.assertRaises(ValueError):
                integration.verifier_registre(self.classeur)
            store.initialize_registry(self.classeur)
            with self.assertRaises(ValueError):
                integration.verifier_registre(self.classeur)

    def test_le_profil_reconnait_le_changement_de_registre_sans_variable(self):
        registre = store.initialize_registry(self.classeur)
        with (patch.object(integration, "PROFIL", self.base / "profil.json"),
              patch.object(integration, "REGISTRE", None)):
            integration.enregistrer_profil(self.classeur, "Sam")
            profil = integration.lire_profil()
            self.assertEqual(profil["registry_id"], registre)
            marqueur = self.classeur.parent / store.JOURNAL / store.MARKER
            marqueur.write_text(str(uuid4()), encoding="ascii")
            with self.assertRaises(ValueError):
                integration.verifier_registre(self.classeur, profil["registry_id"])

    def test_bouton_ouvre_le_registre_et_reutilise_la_fenetre(self):
        gantt = self.base / "Projets"
        gantt.mkdir()
        self.assertEqual(integration.proposer_classeur({}, gantt), self.classeur)
        registre = store.initialize_registry(self.classeur)
        config = AppConfig(shared_data_folder=str(gantt), user_name="Sam")
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Affichage Tk indisponible : {exc}")
        root.withdraw()
        self.addCleanup(root.destroy)
        with (patch.object(integration, "PROFIL", self.base / "profil.json"),
              patch.object(integration, "REGISTRE", registre),
              patch.object(integration, "demarrer_publication", return_value=None),
              patch("nsoft_project_manager.app.load_config", return_value=config),
              patch.object(integration.GestionnaireCRM, "activate_repository"),
              patch.object(integration.GestionnaireCRM, "configurer_crm", return_value=False)):
            integration.enregistrer_profil(self.classeur, "Sam")
            app = integration.GestionnaireCRM(root)
            app.bouton_crm.invoke()
            vue = app._fenetre_crm
            self.assertIsNotNone(vue)
            vue.withdraw()
            timeout = time.monotonic() + 10
            while not vue.loaded and time.monotonic() < timeout:
                root.update()
                time.sleep(.02)
            self.assertTrue(vue.loaded, vue.status.get())
            self.assertEqual(vue.author.get(), "Sam")
            self.assertEqual(vue.state_crm["actions"]["ACT-0001"]["Action"], "Action de vérification")
            with patch.object(vue, "deiconify"):
                app.bouton_crm.invoke()
            self.assertIs(app._fenetre_crm, vue)
            vue._close()


if __name__ == "__main__":
    unittest.main()
