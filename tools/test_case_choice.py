"""Synthetic selection tests. No imports or writes to a live store."""
import os
import shutil
import unittest
from types import SimpleNamespace
import runpy

import case_choice
import register_sync
import test_case


class Choice(unittest.TestCase):
    def setUp(self):
        test_case.Exchange.setUp(self)
        self.r = SimpleNamespace(**runpy.run_path(
            str(test_case.CODE / "tools/research.py"), init_globals={"WORKSPACE": self.home}))
        self.second = self.home / "Копия" / "registers"
        shutil.copytree(self.src, self.second)

    def choose(self):
        app = SimpleNamespace(**runpy.run_path(str(test_case.CODE / "toolkit.py")))
        scan, existing, groups = register_sync.discover(self.r, app)
        self.assertFalse(existing)
        return case_choice.choose(self.r, groups, scan)

    def test_exact_copies_and_document_coverage(self):
        report = self.choose()
        self.assertEqual(report["selection_reason"], "identical_copies")
        self.assertEqual(report["selected_group"], "input")
        doc = self.second.parent / "research-state.md"
        doc.write_bytes(b"state")
        report = self.choose()
        self.assertEqual(report["selected_group"], "Копия/registers")
        self.assertEqual(report["candidates"][1]["copies"], ["input"])
        self.assertEqual(report["candidates"][1]["documents"], {doc.name: self.r.sha(b"state")})
        (self.src / doc.name).write_bytes(b"different")
        self.assertIsNone(self.choose()["selected_group"])

    def test_distinct_equal_rows_and_history(self):
        people = self.second / "person-register.csv"
        people.write_bytes(people.read_bytes().replace(b"One", b"Much longer"))
        self.assertIsNone(self.choose()["selected_group"])
        (self.second / "claims-history.csv").write_bytes(b"claim_id,seq,text\nC1,1,draft\n")
        self.assertEqual(self.choose()["selected_group"], "Копия/registers")
        with (self.src / people.name).open("ab") as out:
            out.write(b"P3,Three,A1\r\n")
        self.assertIsNone(self.choose()["selected_group"])

    def test_extra_rows_and_invalid_document(self):
        with (self.second / "person-register.csv").open("ab") as out:
            out.write(b"P3,Three,A1\r\n")
        report = self.choose()
        self.assertEqual(report["selected_group"], "Копия/registers")
        self.assertEqual(report["candidates"][1]["rows"]["person-register.csv"], 3)
        (self.second.parent / "research-state.md").write_bytes(b"\0")
        report = self.choose()
        self.assertFalse(report["candidates"][1]["eligible"])
        self.assertEqual(report["selected_group"], "input")

    def test_bad_reference_and_partial(self):
        people = self.second / "person-register.csv"
        people.write_bytes(people.read_bytes().replace(b"A1", b"A999"))
        report = self.choose()
        self.assertEqual(report["selected_group"], "input")
        self.assertFalse(report["candidates"][1]["references_valid"])
        (self.src / people.name).unlink()
        report = self.choose()
        self.assertIsNone(report["selected_group"])
        self.assertEqual(report["candidates"][0]["missing"], [people.name])

    def test_no_borrowed_documents(self):
        unrelated = self.src / "sources"
        shutil.copytree(self.second, unrelated)
        (unrelated / "notes.md").write_bytes(b"unrelated")
        report = self.choose()
        self.assertTrue(all(not c["documents"] for c in report["candidates"]))

    def test_unsafe_copy_blocks_selection(self):
        people = self.second / "person-register.csv"
        if os.name == "nt":
            from test_platforms import grant_read_attributes
            grant_read_attributes(people)
        else:
            people.chmod(0o644)
        with self.assertRaises((ValueError, PermissionError)):
            self.choose()
        people.unlink()
        if os.name == "nt":
            os.link(self.src / people.name, people)
        else:
            people.symlink_to(self.src / people.name)
        with self.assertRaises((ValueError, OSError)):
            self.choose()
