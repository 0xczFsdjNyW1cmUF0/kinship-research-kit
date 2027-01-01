"""Reject unexpected inputs in the release tree."""
from pathlib import Path
import os
import runpy
import tempfile
import unittest

release=runpy.run_path(str(Path(__file__).resolve().parents[1]/"release.py"))


class Release(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name).resolve()
        for name in release["FILES"]:
            p=self.root/name
            p.parent.mkdir(parents=True,exist_ok=True)
            p.write_text("demo")
        self.collect=release["collect"]
        self.assertEqual(len(self.collect(self.root)),len(release["FILES"]))

    def test_default_readme_and_translation(self):
        root = Path(__file__).resolve().parents[1]
        english = (root/"README.md").read_text(encoding="utf-8")
        russian = (root/"README.ru.md").read_text(encoding="utf-8")
        self.assertIn("[Русский](README.ru.md)", english[:300])
        self.assertIn("[English](README.md)", russian[:300])
        self.assertIn("](GUIDE.en.md)", english[:300])
        self.assertIn("](GUIDE.md)", russian[:300])
        self.assertIn("README.ru.md",release["FILES"])
        self.assertIn("README.md",release["FILES"])

    def test_readme_local_links(self):
        import re
        root = Path(__file__).resolve().parents[1]
        for name in ("README.md", "README.ru.md", "MANUAL.md", "MANUAL.ru.md", "GUIDE.md", "GUIDE.en.md", "SHIFT.md", "SHIFT-API.md"):
            doc = (root/name).read_text(encoding="utf-8")
            links = re.findall(r"\]\(([^)]+)\)", doc)
            for url in links:
                if url.startswith("https://"):
                    continue
                with self.subTest(name=name,link=url):
                    target,separator,anchor = url.partition("#")
                    self.assertIn(target or name,release["FILES"])
                    if separator:
                        text = (root/target).read_text(encoding="utf-8") if target else doc
                        self.assertTrue(anchor)
                        self.assertIn(anchor,[re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-")
                                              for h in re.findall(r"^#+ (.+)$",text,re.M)])

    def test_agent_links_after_guide_split(self):
        import re
        root = Path(__file__).resolve().parents[1]
        setup = (root/"AGENT-SETUP.md").read_text(encoding="utf-8")
        for filename,anchor in re.findall(r"\]\((README[^#)]+)#([^)]+)\)",setup):
            doc = (root/filename).read_text(encoding="utf-8")
            self.assertIn(anchor,[h.lower().replace(" ","-") for h in re.findall(r"^#+ (.+)$",doc,re.M)])

    def test_readme_benchmark_matches_release(self):
        import re
        root = Path(__file__).resolve().parents[1]
        version = re.search(r'^KIT_VERSION = "([^"]+)"',
                            (root/"toolkit.py").read_text(encoding="utf-8"), re.M)[1]
        import json
        benchmark = runpy.run_path(str(root/"tools/benchmark.py"))
        report = json.loads((root/"examples/benchmark.json").read_bytes())
        self.assertEqual(report["version"], version, "rerun tools/benchmark.py --release")
        rows = benchmark["release_rows"](report["results"], version)
        for name in ("README.md", "README.ru.md"):
            doc = (root/name).read_text(encoding="utf-8")
            self.assertEqual(doc.count(rows), 1, "refresh both benchmark tables")

    def test_zip_host_metadata(self):
        import zipfile
        from unittest.mock import patch

        class WindowsEntry(zipfile.ZipInfo):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.create_system = 0

        payload = {"sample.txt": b"synthetic"}
        archive = self.root/"test.zip"
        with patch.object(zipfile, "ZipInfo", WindowsEntry):
            release["build"](archive, payload)
        with zipfile.ZipFile(archive) as built:
            entry, = built.infolist()
            self.assertEqual(entry.create_system, 3)
            self.assertEqual(entry.external_attr >> 16, 0o100600)

    def test_fix7_clean_index(self):
        import subprocess,shutil
        if not shutil.which("git"):self.skipTest("Git unavailable")
        (self.root/'.gitignore').write_bytes((Path(__file__).resolve().parents[1]/'.gitignore').read_bytes())
        payload=self.collect(self.root)
        (self.root/'tools/private.sqlite').write_bytes(b'private')
        env=dict(PATH=os.defpath,GIT_CONFIG_GLOBAL=os.devnull,GIT_CONFIG_NOSYSTEM='1')
        for args in (['init','-q','--template='],['add','.']):
            subprocess.run(['git','-c','core.hooksPath=/dev/null',*args],cwd=self.root,env=env,check=True)
        release['check_index'](self.root,payload)

        for name in ('README.md','tools/disk.py','examples/sample.txt'):
            path=self.root/name
            path.unlink()
            path.mkdir()
            (path/'private.sqlite').write_bytes(b'private')
        subprocess.run(['git','-c','core.hooksPath=/dev/null','add','.'],cwd=self.root,env=env,check=True)
        index=subprocess.check_output(['git','ls-files','-z'],cwd=self.root,env=env)
        self.assertNotIn(b'private.sqlite',index)

    def test_feedback_allowlist(self):
        folder = self.root / ".github/ISSUE_TEMPLATE"
        self.assertEqual({p.name for p in folder.iterdir()},
                         {"bug.yml", "feedback.yml", "feature.yml", "compatibility.yml"})
        for path in (folder / "private.yml", self.root / ".github/notes.md"):
            path.write_text("demo")
            with self.assertRaises(ValueError):
                self.collect(self.root)
            path.unlink()

    def test_license_required(self):
        path = self.root / "LICENSE"
        self.assertIn("LICENSE", self.collect(self.root))
        path.unlink()
        with self.assertRaises(ValueError):
            self.collect(self.root)

    def test_unlisted(self):
        for name in ("extra.ged",".cache","private.sqlite","unexpected.md"):
            path=self.root/name
            path.write_text("sample")
            with self.assertRaises(ValueError):
                self.collect(self.root)
            path.unlink()

    def test_identifier(self):
        p=self.root/"README.md"
        for text in ("name"+"@"+"example.org", "/"+ "Users"+"/"+"example"+"/demo", "ghp_"+"x"*23):
            p.write_text(text)
            with self.assertRaises(ValueError):
                self.collect(self.root)

    def test_link(self):
        p=self.root/"README.md"
        p.unlink()
        target=self.root/"SECURITY.md"
        p.symlink_to(target)
        with self.assertRaises(ValueError):
            self.collect(self.root)
        p.unlink()
        os.link(target,p)
        with self.assertRaises(ValueError):
            self.collect(self.root)

    def test_staged(self):
        import subprocess
        import shutil
        if not shutil.which("git",path=os.defpath):
            self.skipTest("Git unavailable")
        env={"PATH":os.defpath,"GIT_CONFIG_NOSYSTEM":"1","GIT_CONFIG_GLOBAL":os.devnull}
        def git(*args):
            subprocess.run(["git",*args],cwd=self.root,env=env,check=True,capture_output=True)
        git("init","--quiet")
        git("add","-f",".")
        payload=self.collect(self.root)
        release["check_index"](self.root,payload)
        path=self.root/"README.md"
        path.write_text("staged only")
        git("add","-f","README.md")
        path.write_text("demo")
        with self.assertRaises(ValueError):
            release["check_index"](self.root,self.collect(self.root))
