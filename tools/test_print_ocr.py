"""Portable OCR adapters, synthetic data and opt-in native integration."""
import contextlib
import io
import json
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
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

    def test_isolation_failure_is_private_and_never_cached(self):
        from types import SimpleNamespace
        module=runpy.run_path(str(Path(__file__).with_name("local_index.py")))
        args=SimpleNamespace(manifest="test.tsv",first=1,last=1,word=None)
        deny=b"sandbox-exec: sandbox_apply: Operation not permitted\n"
        def exit_with(code,stderr):
            return subprocess.CalledProcessError(code,["/usr/bin/sandbox-exec"],stderr=stderr)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            cache=root/".local-index"
            cache.mkdir(mode=0o700)
            data={"test.tsv":b"1\tprint.png\tprint\n","print.png":b"\x89PNG\r\n\x1a\ntest"}
            for failure,expected in (
                    (exit_with(71,deny),"ocr_sandbox_denied"),
                    (exit_with(1,deny),"ocr_sandbox_denied"),
                    (PermissionError(1,"private","/usr/bin/sandbox-exec"),"ocr_sandbox_denied"),
                    (exit_with(1,b"private: Operation not permitted"),"ocr_failed"),
                    (exit_with(1,b"private: "+deny),"ocr_failed"),
                    (exit_with(3,b"private"),"ocr_unavailable"),
                    (exit_with(2,b"private"),"ocr_invalid_image"),
                    (None,"ocr_invalid_image")):
                if failure is None:
                    data["print.png"]=b"private"
                output=io.StringIO()
                with self.subTest(expected=expected), patch.object(sys,"platform","darwin"), \
                        patch.object(os,"uname",create=True,return_value=SimpleNamespace(release="test")), \
                        patch.dict(module["batch"].__globals__,ROOT=root,CACHE=cache,read=data.__getitem__,
                                   check_disk=lambda:10**10), \
                        patch.dict(module["ocr"],probe=lambda:dict(status="probe-on-use")), \
                        patch.object(subprocess,"run",side_effect=failure) as spawn, \
                        contextlib.redirect_stdout(output):
                    self.assertEqual(module["batch"](args),2)
                    result=json.loads(output.getvalue().splitlines()[-1])
                    self.assertEqual(result["error"],expected)
                    self.assertFalse(result["finished"])
                    self.assertNotIn("private",output.getvalue())
                    self.assertFalse(list(cache.rglob("*.json")))
                    if failure is not None:
                        self.assertEqual(spawn.call_count,1)
                        self.assertIn("(deny network*)",spawn.call_args.args[0][2])
                        self.assertEqual(spawn.call_args.kwargs["stderr"],subprocess.PIPE)
                    else:
                        spawn.assert_not_called()

    def test_missing_models(self):
        # Exercise real discovery and batch handling without changing system files.
        from types import SimpleNamespace
        self.addCleanup(os.umask, os.umask(0o077))
        platform = "linux" if sys.platform == "darwin" else sys.platform
        module = runpy.run_path(str(Path(__file__).with_name("local_index.py")))
        adapter = module["ocr"]
        args = SimpleNamespace(manifest="test.tsv", first=1, last=1, word=None)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            binary = root/"tesseract"
            binary.touch()
            (root/args.manifest).write_bytes(b"1\tpage.png\tprint\n")
            for missing in ("rus", "eng", "both"):
                folder = root/missing
                folder.mkdir()
                if missing != "both":
                    remaining = "eng" if missing == "rus" else "rus"
                    (folder/(remaining+".traineddata")).touch()
                result = io.StringIO()
                with self.subTest(missing=missing), patch.object(sys, "platform", platform), \
                        patch.dict(module["batch"].__globals__, ROOT=root), \
                        patch.dict(adapter["setup"].__globals__, installation=lambda: (binary, [folder])), \
                        contextlib.redirect_stdout(result):
                    self.assertEqual(adapter["probe"]()["status"], "unavailable")
                    with self.assertRaisesRegex(ValueError, "rus/eng"):
                        adapter["setup"]()
                    self.assertEqual(module["batch"](args), 2)
                    final = json.loads(result.getvalue().splitlines()[-1])
                    self.assertEqual(final, dict(error="ocr_unavailable", engine="tesseract",
                                                required=["rus", "eng"], finished=False, visual="unverified"))


@unittest.skipUnless(os.environ.get("KRK_TEST_TESSERACT") == "1", "native Tesseract tests disabled")
class NativeTesseract(unittest.TestCase):
    def setUp(self):
        from test_platforms import isolate_skill_home
        isolate_skill_home(self)
        self.assertIn(sys.platform, ("linux", "win32"))
        self.addCleanup(os.umask, os.umask(0o077))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        report = json.loads(self.cli("doctor", "--self-test"))
        self.assertEqual((report["schema"], report["problems"], report["self_test"]), (1, [], "passed"))
        self.assertIn("index", report["commands"])
        self.assertEqual(report["ocr"], dict(engine="tesseract", status="probe-on-use",
                                             languages=["rus", "eng"]))

    def cli(self, *args):
        tool = Path(__file__).resolve().parents[1]/"toolkit.py"
        proc = subprocess.run([sys.executable, "-IB", "-X", "utf8", tool, *args],
                              cwd=self.home, capture_output=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 0, proc.stdout+proc.stderr)
        return proc.stdout

    def page(self, width=960):
        from PIL import Image, ImageDraw, ImageFont
        font = (Path(os.environ["WINDIR"])/"Fonts/arial.ttf" if sys.platform == "win32" else
                Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"))
        image = Image.new("L", (width, 260), 255)
        ImageDraw.Draw(image).multiline_text((48, 28), "Русский язык\nEnglish language",
                                             font=ImageFont.truetype(str(font), 72), fill=0, spacing=24)
        output = io.BytesIO()
        image.save(output, "PNG", dpi=(300, 300))
        return output.getvalue()

    def test_bilingual_cache(self):
        workspace = self.home/"Проверка OCR"
        self.cli("--workspace", workspace, "init")
        profile = self.home/"profile.json"
        profile.write_text(json.dumps({"workspace": str(workspace)}))
        (workspace/"Лист 1.png").write_bytes(self.page())
        (workspace/"frames.tsv").write_bytes("1\tЛист 1.png\tprint\r\n".encode("utf-8-sig"))
        caches = []
        for option, path, word, reused in (("--workspace", workspace, "Русский", False),
                                           ("--profile", profile, "English", True)):
            output = self.cli(option, path, "index", "ocr", "frames.tsv", "1", "1", "--word", word)
            _, frame, final = map(json.loads, output.splitlines())
            self.assertTrue(final["finished"])
            self.assertFalse(final["gaps_or_duplicates"])
            self.assertEqual(frame["visual"], "unverified")
            self.assertIs(frame["reused"], reused)
            self.assertTrue(frame["hits"], word)
            caches.append(frame["cache"])
        self.assertEqual(caches[0], caches[1])
        (workspace/"Лист 1.png").write_bytes(self.page(width=1000))
        output = self.cli("--profile", profile, "index", "ocr", "frames.tsv", "1", "1", "--word", "English")
        _, changed, final = map(json.loads, output.splitlines())
        self.assertTrue(final["finished"])
        self.assertTrue(changed["hits"])
        self.assertFalse(changed["reused"])
        self.assertNotEqual(changed["cache"], caches[0])

    def test_language_lost_after_setup(self):
        # A real engine may exit successfully with only one language loaded.
        adapter = runpy.run_path(str(Path(__file__).with_name("print_ocr.py")))
        binary, installed, _ = adapter["setup"]()
        page = self.page()
        for missing in ("rus", "eng"):
            with self.subTest(missing=missing):
                folder = self.home/missing
                folder.mkdir()
                for model in adapter["models"](installed):
                    shutil.copyfile(model, folder/model.name)
                with patch.dict(adapter["setup"].__globals__, installation=lambda: (binary, [folder])):
                    engine = adapter["setup"]()
                    result = adapter["recognize"](page, engine)
                    text = " ".join(line["text"] for line in result["lines"]).casefold()
                    for word in ("русский", "english"):
                        self.assertIn(word, text)
                    (folder/(missing+".traineddata")).unlink()
                    self.assertEqual(adapter["probe"]()["status"], "unavailable")
                    with self.assertRaisesRegex(ValueError, "rus/eng"):
                        adapter["setup"]()
                    with self.assertRaisesRegex(ValueError, "incomplete Tesseract run"):
                        adapter["recognize"](page, engine)


def load_tests(loader, tests, pattern):
    from test_platforms import extend_windows
    return extend_windows("print_ocr", loader, tests, pattern)
