"""Portable OCR adapters, synthetic responses only."""
import runpy
import unittest
from pathlib import Path
from unittest.mock import patch


class PrintOCR(unittest.TestCase):
    def setUp(self):
        self.ocr = runpy.run_path(str(Path(__file__).with_name("print_ocr.py")))
        self.data = ("level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
                     "1\t1\t0\t0\t0\t0\t0\t0\t200\t100\t-1\t\n"
                     "5\t1\t1\t1\t1\t1\t10\t20\t50\t10\t88.2\tДело\n"
                     "5\t1\t1\t1\t1\t2\t70\t20\t20\t10\t62\t25\n")

    def test_tsv(self):
        line, = self.ocr["parse"](self.data.encode())["lines"]
        self.assertEqual(line["text"], "Дело 25")
        self.assertEqual(line["box"], [0.05, 0.7, 0.4, 0.1])
        self.assertAlmostEqual(line["confidence"], 0.62)

    def test_incomplete(self):
        for text in ("", "bad", self.data.replace("88.2", "nan"),
                     self.data.replace("88.2", "101"), self.data.replace("200", "25"),
                     self.data.replace("5\t1", "5\t2")):
            with self.assertRaises(ValueError):
                self.ocr["parse"](text.encode())

    def test_missing_engine(self):
        with patch.object(Path, "is_file", return_value=False):
            self.assertEqual(self.ocr["probe"]()["status"],"unavailable")

    def test_unavailable_never_means_empty_page(self):
        import contextlib
        import io
        import json
        import sys
        from types import SimpleNamespace
        module = runpy.run_path(str(Path(__file__).with_name("local_index.py")))
        args = SimpleNamespace(manifest="test.tsv", first=1, last=1, word=None)
        result = io.StringIO()
        with patch.object(sys, "platform", "win32"), patch.dict(
                module["batch"].__globals__, read=lambda name: b"1\tpage.png\tprint\n"), patch.dict(
                module["ocr"], setup=lambda: (_ for _ in ()).throw(ValueError())), contextlib.redirect_stdout(result):
            self.assertEqual(module["batch"](args),2)
        final = json.loads(result.getvalue().splitlines()[-1])
        self.assertEqual(final["error"],"ocr_unavailable")
        self.assertFalse(final["finished"])
        self.assertNotIn("lines",final)
