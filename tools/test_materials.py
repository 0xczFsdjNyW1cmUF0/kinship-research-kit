"""Synthetic, explicitly selected external materials only."""
from hashlib import sha256
import json
import os
import unittest

import test_drift


class Materials(unittest.TestCase):
    cli = test_drift.Drift.cli

    def setUp(self):
        test_drift.Drift.setUp(self)
        self.plan = self.home/"selection.json"
        self.package = self.home/"materials copy"
        self.target = self.home/"restored"
        self.tree = "gedcom-working/tree.ged"
        self.scan = "Архив 1/старый скан.jpg"
        self.items = {self.tree:b"0 HEAD\n0 @I1@ INDI\n1 NAME One\n1 BIRT\n0 TRLR\n",
                      self.scan:b"\xff\xd8\xffsynthetic\0"}
        for path, body in self.items.items():
            (self.work/path).parent.mkdir()
            (self.work/path).write_bytes(body)
        (self.work/"unlisted.pdf").write_bytes(b"not selected")
        self.select(*self.items)

    def select(self, *files):
        self.plan.write_bytes(json.dumps(dict(schema=1, files=files)).encode())

    def call(self, *args, **kw):
        raw = self.cli("materials", *args, "--json", **kw)
        return json.loads(raw) if raw else None

    def preview(self, **kw):
        return self.call("inspect", self.plan, self.package, **kw)

    def pack(self):
        pin = self.preview()["review_sha256"]
        result = self.call("pack", self.plan, pin, self.package, profile=True)
        self.assertNotEqual(pin, result["sha256"])
        return result["sha256"]

    def test_roundtrip(self):
        preview = self.preview(profile=True)
        self.assertEqual(preview["bytes"], sum(map(len, self.items.values())))
        self.assertIn("originals", preview["excluded"])
        self.assertTrue(preview["space_available"])
        self.assertFalse(self.package.exists())
        digest = self.pack()
        raw = (self.package/"manifest.json").read_bytes()
        self.assertEqual(sha256(raw).hexdigest(), digest)
        self.assertNotIn(str(self.home).encode(), raw)
        self.assertEqual({row["path"] for row in json.loads(raw)["files"]}, set(self.items))
        self.assertEqual(self.call("verify", self.package, digest)["sha256"], digest)
        for key, body in self.items.items():
            self.assertEqual((self.work/key).read_bytes(), body)
        self.work = self.home/"another workspace"
        self.profile.write_bytes(json.dumps({"workspace":str(self.work)}).encode())
        self.cli("init", profile=True)
        self.call("restore", self.package, digest, self.target, profile=True)
        self.assertEqual({p.relative_to(self.target).as_posix():p.read_bytes()
                          for p in self.target.rglob("*") if p.is_file()}, self.items)
        self.call("restore", self.package, digest, self.target, rc=1)
        self.assertFalse((self.work/self.tree).exists())

    def test_captures(self):
        raw = b"%PDF-1.4 synthetic"
        source = self.home/"copy.pdf"
        item = self.home/"receipt.json"
        source.write_bytes(raw)
        for number in (1, 2):
            receipt = dict(schema=1, tree=self.tree, tree_sha256=sha256(self.items[self.tree]).hexdigest(),
                           xref="I1", event="BIRT", line=4, artifact=f"A-{number}", resource="demo",
                           locator="Book 1", captured_at="2026-01-02T18:35:10Z", sha256=sha256(raw).hexdigest())
            item.write_bytes(json.dumps(receipt).encode())
            capture = json.loads(self.cli("catalog", "capture", source, item,
                                          sha256(item.read_bytes()).hexdigest(), "--json"))
        key = capture["file"]
        self.select(key)
        self.preview(rc=1)
        self.select(self.tree, key)
        self.assertEqual(self.preview()["historical_tree_refs"], [])
        forged = json.dumps(dict(receipt, line=3)).encode()
        extra = (self.work/key).parent/(sha256(forged).hexdigest()+".json")
        extra.write_bytes(forged)
        self.preview(rc=1)
        extra.unlink()
        (self.work/self.tree).write_bytes(self.items[self.tree].replace(b"One", b"Two"))
        preview = self.preview()
        self.assertEqual(preview["historical_tree_refs"], [self.tree])
        self.assertEqual(len(preview["files"]), 4)
        digest = self.pack()
        self.call("restore", self.package, digest, self.target)
        for entry in preview["files"]:
            path = entry["path"]
            self.assertEqual((self.work/path).read_bytes(), (self.target/path).read_bytes())
        self.package = self.home/"another package"
        next((self.work/key).parent.glob("*.json")).write_bytes(b"{}")
        self.preview(rc=1)

    def test_selection_drift(self):
        pin = self.preview()["review_sha256"]
        for target in (self.home/"changed", self.work/"destination"):
            self.call("pack", self.plan, pin, target, rc=1)
            self.assertFalse(target.exists())
        original = self.work
        self.work = self.home/"different case"
        self.cli("init")
        for key, raw in self.items.items():
            (self.work/key).parent.mkdir()
            (self.work/key).write_bytes(raw)
        self.call("pack", self.plan, pin, self.package, rc=1)
        self.work = original
        (self.work/self.scan).write_bytes(b"changed")
        self.call("pack", self.plan, pin, self.package, rc=1)
        self.select(self.tree)
        self.call("pack", self.plan, pin, self.package, rc=1)
        self.assertFalse(self.package.exists())
        self.package.mkdir()
        self.preview(rc=1)

    def test_exclusions(self):
        for key in ["originals/tree.ged", ".secret.jpg", "registers/tree.ged",
                    "work-tmp/file.jpg", "profiles/a.png", "identity-v1/a.jpg"]:
            (self.work/key).parent.mkdir(exist_ok=True)
            (self.work/key).write_bytes(b"private")
            self.select(key)
            self.preview(rc=1)
        self.select(self.tree, self.tree)
        self.preview(rc=1)
        self.plan.write_bytes(b'{"schema":1,"files":[],"files":["gedcom-working/tree.ged"]}')
        self.preview(rc=1)

    def test_untrusted_manifest(self):
        self.pack()
        path = self.package/"manifest.json"
        obj = json.loads(path.read_bytes())
        for key in ("../escape.jpg", "/tmp/bad.jpg", "C:/bad.jpg", "bad\\a.jpg", "con.jpg",
                    "a./bad.jpg", ".hidden/bad.jpg", "scans/../bad.jpg", "registers/file.pdf",
                    "evidence-v1/bad.jpg", "bad.py", "a\x00.jpg"):
            obj["files"][0]["path"] = key
            self.refuse(path, obj)
        for a,b in (("x.jpg","X.jpg"), ("x.jpg","x.jpg/y.jpg"), ("A/x.jpg","a/y.jpg"),
                    ("café/a.jpg","cafe\u0301/b.jpg")):
            obj["files"][0]["path"],obj["files"][1]["path"] = a,b
            self.refuse(path, obj)
        self.assertFalse((self.home/"escape.jpg").exists())

    def refuse(self, path, obj):
        raw = json.dumps(obj, sort_keys=True, separators=(",",":")).encode()
        path.write_bytes(raw)
        self.call("restore", self.package, sha256(raw).hexdigest(), self.target, rc=1)
        self.assertFalse(self.target.exists())

    def test_damaged_payload(self):
        digest = self.pack()
        self.call("restore", self.package, "0"*64, self.target, rc=1)
        extra = self.package/"files"/".hidden"
        extra.write_bytes(b"extra")
        self.call("verify", self.package, digest, rc=1)
        extra.unlink()
        part = self.package/"files"/"00000000"
        part.write_bytes(b"bad")
        self.call("restore", self.package, digest, self.target, rc=1)
        part.unlink()
        self.call("verify", self.package, digest, rc=1)
        self.assertFalse(self.target.exists())

    def test_unsafe_paths(self):
        digest = self.pack()
        if os.name == "nt":
            from test_platforms import grant_read_attributes
            grant_read_attributes(self.plan)
        else:
            self.plan.chmod(0o644)
        self.package, old = self.home/"other", self.package
        self.preview(rc=1)
        self.package = old
        if os.name == "nt":
            self.target.mkdir()
        else:
            self.target.symlink_to(self.home/"absent")
        self.call("restore", self.package, digest, self.target, rc=1)
        part = self.package/"files"/"00000000"
        other = self.home/"other"
        part.rename(other)
        if os.name != "nt":
            part.symlink_to(other)
            self.call("verify", self.package, digest, rc=1)
            part.unlink()
        os.link(other, part)
        self.call("verify", self.package, digest, rc=1)

    def test_interrupted_publication(self):
        import runpy
        from types import SimpleNamespace
        from unittest.mock import patch
        kit = runpy.run_path(str(test_drift.CODE/"toolkit.py"))
        app = SimpleNamespace(**{key:kit[key] for key in ("load","checked_path","check_folder","write_new")})
        api = app.load("materials", self.work)
        r = app.load("research", self.work)
        preview = self.preview()
        args = ["pack", str(self.plan), preview["review_sha256"], str(self.package)]
        with patch.object(api.shutil, "disk_usage", return_value=SimpleNamespace(free=api.RESERVE)):
            with self.assertRaisesRegex(ValueError, "disk reserve"):
                api.main(args, r, app)
        self.assertFalse(self.package.exists())

        def concurrent_writer(path, data):
            kit["write_new"](path, data)
            self.package.mkdir(exist_ok=True)
            (self.package/"other").write_bytes(b"keep")

        app.write_new = concurrent_writer
        with self.assertRaisesRegex(ValueError, "new destination"):
            api.main(args, r, app)
        self.assertEqual(list(self.package.iterdir()), [self.package/"other"])
        self.assertEqual((self.package/"other").read_bytes(), b"keep")
