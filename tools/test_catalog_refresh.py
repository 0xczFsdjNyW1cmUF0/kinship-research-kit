"""Private snapshots follow approved GEDCOM and document changes."""
import json
import unittest
import test_identity


class Refresh(unittest.TestCase):
    setUp = test_identity.Identity.setUp
    cli = test_identity.Identity.cli
    copy = test_identity.Identity.copy
    dispatch_plan = test_identity.Identity.dispatch_plan
    build = test_identity.Identity.build

    def refresh(self,path,rc=0):
        out = self.cli("catalog","refresh",*self.args,path,"--json",profile=True,rc=rc)
        if not rc:
            return json.loads(out)

    def test_follow_tree_and_documents(self):
        target = self.home/"fresh.json"
        old = self.catalog.read_bytes()
        self.assertEqual(self.refresh(target)["state"],"current")
        self.assertFalse(target.exists())
        self.tree.write_bytes(self.tree.read_bytes().replace(b"1 BIRT",b"1 NOTE New\n1 BIRT"))
        (self.work/"new.txt").write_text("I1")
        result = self.refresh(target)
        self.assertTrue(result["tree_changed"])
        self.assertEqual(result["added"],1)
        self.assertEqual(result["sha256"],test_identity.digest(target))
        self.assertEqual(old,self.catalog.read_bytes())
        self.refresh(target,1)
        self.args = (target,result["sha256"])
        new = self.home/"next.json"
        (self.work/"new.txt").unlink()
        self.assertEqual(self.refresh(new)["removed"],1)

    def test_stale(self):
        self.catalog.write_bytes(self.catalog.read_bytes()+b" ")
        target = self.home/"fresh.json"
        self.refresh(target,1)
        self.assertFalse(target.exists())
