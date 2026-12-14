"""Simulation de trois copies synchronisées sur disques temporaires, sans Proton ni Excel."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from uuid import UUID, uuid4

from openpyxl import Workbook, load_workbook

from crm_partage.store import CHECKPOINT, HEADERS, JOURNAL, MARKER, TABLES, initialize_registry, load_state, new_id, submit


def change(table, rid, values, before=None):
    return {"table": table, "id": rid, "values": values, "before": before or {}}


def event(n):
    return str(UUID(int=n))


def transfer(identifier, sender, receiver):
    filename = identifier + ".json"
    shutil.copyfile(sender.parent / JOURNAL / filename, receiver.parent / JOURNAL / filename)


class StoreTest(unittest.TestCase):
    def setUp(self):
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.a = self.root / "a" / "CRM_NSOFT.xlsx"
        self.a.parent.mkdir()
        book = Workbook()
        book.remove(book.active)
        for table, (tab, _, _, _) in TABLES.items():
            sheet = book.create_sheet(tab)
            for column, title in enumerate(HEADERS[table], 1):
                sheet.cell(5, column, title)
        book["Sociétés"].append(["SOC-0001", "Entreprise exemple", "Prospect"])
        book["Actions"].append(["ACT-0001", "Préparer le rendez-vous", "Alex", None, "À faire"])
        book.save(self.a)
        book.close()
        self.registry = initialize_registry(self.a)
        self.b = self.copy("b")
        self.c = self.copy("c")

    def copy(self, name):
        dest = self.root / name
        shutil.copytree(self.a.parent, dest)
        return dest / self.a.name

    def test_three_copies_linked_transaction_no_duplicates(self):
        original = self.a.read_bytes()
        contact, discussion, action = new_id("contacts"), new_id("interactions"), new_id("actions")
        changes = [
            change("actions", action, {"Action": "Envoyer la synthèse", "Échéance": "2027-01-08",
                                       "ID interaction": discussion, "ID contact": contact, "ID société": "SOC-0001"}),
            change("interactions", discussion, {"Objet": "Premier rendez-vous", "Date": "2026-11-29",
                                               "ID contact": contact, "ID société": "SOC-0001"}),
            change("contacts", contact, {"Nom usuel": "Camille Exemple", "ID société": "SOC-0001"}),
        ]
        one = submit(self.a, changes, "Alex", event(1))
        another = new_id("contacts")
        two = submit(self.b, [change("contacts", another, {"Nom usuel": "Camille Exemple"})], "Sam")
        for identifier, sender in [(two, self.b), (one, self.a)]:
            transfer(identifier, sender, self.c)
        transfer(two, self.b, self.a)
        transfer(one, self.a, self.b)
        states = [load_state(x) for x in (self.a, self.b, self.c)]
        self.assertEqual(states[0], states[1])
        self.assertEqual(states[0], states[2])
        self.assertEqual(set(states[0]["contacts"]), {contact, another})
        self.assertEqual(states[0]["actions"][action]["ID interaction"], discussion)
        self.assertEqual(states[0]["conflicts"], [])
        self.assertEqual(states[0]["pending"], [])
        self.assertEqual(self.a.read_bytes(), original)
        self.assertEqual(submit(self.a, changes, "Alex", one), one)
        with self.assertRaisesRegex(ValueError, "déjà servi"):
            submit(self.a, changes, "Sam", one)

    def test_divergent_edits_descendant_late_delivery_and_resolution(self):
        def edit(person):
            return [change("actions", "ACT-0001", {"Responsable": person}, {"Responsable": "Alex"})]
        a = submit(self.a, edit("Sam"), "Sam", event(1))
        b = submit(self.b, edit("Charlie"), "Alex", event(2))
        c = submit(self.b, [change("societes", "SOC-0001", {"Ville": "Lyon"}, {"Ville": ""})], "Alex", event(3))
        transfer(c, self.b, self.c)
        self.assertEqual(load_state(self.c)["pending"][0]["event_id"], c)
        transfer(a, self.a, self.c)
        transfer(b, self.b, self.c)
        state = load_state(self.c)
        self.assertEqual(state["pending"], [])
        self.assertEqual(state["actions"]["ACT-0001"]["Responsable"], "Sam")
        self.assertEqual(state["societes"]["SOC-0001"]["Ville"], "Lyon")
        self.assertEqual(state["conflicts"][0]["changes"], edit("Charlie"))
        self.assertIn("Sam", state["conflicts"][0]["message"])
        self.assertEqual(set(state["applied"]), {a, c})
        for sender, identifier in ((self.b, b), (self.b, c)):
            transfer(identifier, sender, self.a)
        self.assertEqual(state, load_state(self.a))
        self.assertEqual(
            submit(self.c, [change("actions", "ACT-0001", {"Responsable": "Charlie"}, {"Responsable": "Sam"})],
                   "Alex", event(4), resolves=[b]), event(4))
        transfer(event(4), self.c, self.a)
        resolved = load_state(self.a)
        self.assertEqual(resolved["conflicts"], [])
        self.assertEqual(set(resolved["applied"]), {a, b, c, event(4)})
        self.assertEqual(resolved["actions"]["ACT-0001"]["Responsable"], "Charlie")
        self.assertEqual(resolved, load_state(self.c))

    def test_conflict_with_checkpoint_and_manual_edit(self):
        a = submit(self.a, [change("actions", "ACT-0001", {"Responsable": "Sam"}, {"Responsable": "Alex"})],
                   "Sam", event(2))
        pending = submit(self.b, [change("actions", "ACT-0001", {"Responsable": "Charlie"},
                                         {"Responsable": "Alex"})], "Alex", event(1))
        original = self.a.read_bytes()
        book = load_workbook(self.a)
        book["Actions"]["C6"] = "Pilotage"
        sheet = book.create_sheet(CHECKPOINT)
        sheet.append(["event_id", "registry_id"])
        sheet.append([a, self.registry])
        book.save(self.a)
        book.close()
        transfer(pending, self.b, self.a)
        self.assertEqual(load_state(self.a, snapshot_bytes=original)["materialized"], [])
        before = load_state(self.a)
        self.assertEqual(before["materialized"], [a])
        self.assertEqual(before["actions"]["ACT-0001"]["Responsable"], "Pilotage")
        self.assertEqual(before["conflicts"][0]["event_id"], pending)
        keep = submit(self.a, [], "Charlie", resolves=[pending])
        self.assertEqual(submit(self.a, [], "Charlie", keep, resolves=[pending]), keep)
        state = load_state(self.a)
        self.assertEqual(state["actions"]["ACT-0001"]["Responsable"], "Pilotage")
        self.assertEqual(state["conflicts"], [])
        self.assertEqual(set(state["applied"]), {a, pending, keep})
        with self.assertRaisesRegex(ValueError, "déjà été traité"):
            submit(self.a, [], "Charlie", resolves=[pending])

    def test_invalid_batch_does_not_write(self):
        first = change("societes", "SOC-0001", {"Ville": "Lyon"}, {"Ville": ""})
        bad = [
            change("contacts", "CT-0001", {"Nom usuel": "Test", "ID société": "SOC-9999"}),
            change("actions", "ACT-0001", {"Responsable": "Sam"}, {"Responsable": "Charlie"}),
            change("actions", "ACT-0001", {"Échéance": "2027-02-31"}, {"Échéance": ""}),
            change("actions", "ACT-0001", {"ID action": "ACT-0002"}, {"ID action": "ACT-0001"}),
            change("actions", "ACT-0001", {"Inconnu": "x"}, {}),
            change("contacts", "CT-0001", {"Fonction": "Directrice"}),
        ]
        for invalid in bad:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                submit(self.a, [first, invalid], "Sam")
        self.assertEqual(list((self.a.parent / JOURNAL).glob("*.json")), [])
        self.assertNotIn("Ville", load_state(self.a)["societes"]["SOC-0001"])

    def test_early_checkpoint_then_late_arbitration_file_converges(self):
        # Le poste A consolide l'édition dont l'UUID viendrait en dernier à base identique.
        first = submit(self.a, [change("actions", "ACT-0001", {"Responsable": "Sam"},
                                       {"Responsable": "Alex"})], "Sam", event(9))
        late = submit(self.b, [change("actions", "ACT-0001", {"Responsable": "Charlie"},
                                      {"Responsable": "Alex"})], "Alex", event(1))
        book = load_workbook(self.a)
        book["Actions"]["C6"] = "Sam"
        sheet = book.create_sheet(CHECKPOINT)
        sheet.append(["event_id", "registry_id"])
        sheet.append([first, self.registry])
        book.save(self.a)
        book.close()
        transfer(late, self.b, self.a)
        transfer(first, self.a, self.b)
        shutil.copyfile(self.a, self.b)
        left, right = load_state(self.a), load_state(self.b)
        self.assertEqual(left, right)
        self.assertEqual(left["actions"]["ACT-0001"]["Responsable"], "Sam")
        self.assertEqual(left["conflicts"][0]["event_id"], late)
        decision = submit(self.a, [change("actions", "ACT-0001", {"Responsable": "Charlie"},
                                          {"Responsable": "Sam"})], "Alex", event(10), resolves=[late])
        # Projection du maître après arbitrage, dont les fichiers individuels arriveront après le classeur.
        book = load_workbook(self.a)
        book["Actions"]["C6"] = "Charlie"
        book[CHECKPOINT].append([late])
        book[CHECKPOINT].append([decision])
        book.save(self.a)
        book.close()
        next_event = submit(self.a, [change("actions", "ACT-0001", {"Statut": "En cours"},
                                            {"Statut": "À faire"})], "Charlie", event(11))
        transfer(next_event, self.a, self.c)
        self.assertEqual(load_state(self.c)["pending"][0]["event_id"], next_event)
        shutil.copyfile(self.a, self.c)
        received = load_state(self.c)
        self.assertEqual(received["pending"], [])
        self.assertEqual(received["conflicts"], [])
        self.assertEqual(received["actions"]["ACT-0001"]["Statut"], "En cours")
        self.assertEqual(received["actions"]["ACT-0001"]["Responsable"], "Charlie")
        for identifier in (late, first, decision):
            transfer(identifier, self.a, self.c)
        self.assertEqual(load_state(self.a), load_state(self.c))

    def test_reassignment_does_not_break_existing_links(self):
        submit(self.a, [
            change("societes", "SOC-0002", {"Société": "Deuxième entreprise"}),
            change("contacts", "CT-0002", {"Nom usuel": "Camille", "ID société": "SOC-0001"}),
            change("interactions", "INT-0001", {"Objet": "Visite", "ID contact": "CT-0002", "ID société": "SOC-0001"}),
        ], "Alex")
        move = change("contacts", "CT-0002", {"ID société": "SOC-0002"}, {"ID société": "SOC-0001"})
        with self.assertRaisesRegex(ValueError, "incompatibles"):
            submit(self.a, [move], "Alex")
        submit(self.a, [move, change("interactions", "INT-0001", {"ID société": "SOC-0002"}, {"ID société": "SOC-0001"})], "Alex")
        self.assertEqual(load_state(self.a)["contacts"]["CT-0002"]["ID société"], "SOC-0002")

    def test_malformed_and_foreign_files_keep_visible_rows(self):
        one = submit(self.a, [change("contacts", "CT-0001", {"Nom usuel": "Exemple"})], "Alex")
        folder = self.a.parent / JOURNAL
        (folder / ".saisie-exemple.tmp").write_text("debut", encoding="utf-8")
        (folder / "illisible.json").write_text("{", encoding="utf-8")
        shutil.copyfile(folder / (one + ".json"), folder / (one + " (conflit).json"))
        foreign_id = event(7)
        foreign = json.loads((folder / (one + ".json")).read_text(encoding="utf-8"))
        foreign.update(id=foreign_id, registry_id=str(uuid4()))
        (folder / (foreign_id + ".json")).write_text(json.dumps(foreign), encoding="utf-8")
        state = load_state(self.a)
        self.assertEqual(len(state["conflicts"]), 3)
        self.assertIn("CT-0001", state["contacts"])
        self.assertIn("SOC-0001", state["societes"])
        (folder / MARKER).unlink()
        self.assertIsNone(load_state(self.a)["registry_id"])
        self.assertFalse(load_state(self.a)["contacts"])
        with self.assertRaisesRegex(ValueError, "marqueur"):
            submit(self.a, [change("contacts", "CT-0002", {"Nom usuel": "Exemple"})], "Alex")
        with self.assertRaisesRegex(ValueError, "existe déjà"):
            initialize_registry(self.a)
        self.assertEqual(initialize_registry(self.a, self.registry), self.registry)

    def test_submit_with_replaced_registry_refuses_stale_form(self):
        changes = [change("contacts", "CT-0002", {"Nom usuel": "Camille Exemple"})]
        folder = self.a.parent / JOURNAL
        other_registry = str(uuid4())
        (folder / MARKER).write_text(other_registry, encoding="ascii")
        with self.assertRaisesRegex(ValueError, "registre partagé a changé"):
            submit(self.a, changes, "Alex", expected_registry=self.registry)
        self.assertEqual(list(folder.glob("*.json")), [])
        submit(self.a, changes, "Alex", expected_registry=other_registry)
        self.assertIn("CT-0002", load_state(self.a)["contacts"])

    def test_concurrent_retries_expose_only_full_commits(self):
        changes = [change("actions", "ACT-0001", {"Statut": "En cours"}, {"Statut": "À faire"})]
        with ThreadPoolExecutor(4) as pool:
            ids = list(pool.map(lambda _: submit(self.a, changes, "Alex", event(9)), range(8)))
        self.assertEqual(set(ids), {event(9)})
        self.assertEqual(len(list((self.a.parent / JOURNAL).glob("*.json"))), 1)
        self.assertEqual(load_state(self.a)["actions"]["ACT-0001"]["Statut"], "En cours")


if __name__ == "__main__":
    unittest.main()
