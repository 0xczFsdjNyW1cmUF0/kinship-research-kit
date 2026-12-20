"""Synthetic review lifecycle and dependency changes."""
import unittest
import json
from hashlib import sha256
import test_case


class Decisions(unittest.TestCase):
    setUp = test_case.Exchange.setUp
    cli = test_case.Exchange.cli
    create = test_case.Exchange.create
    inspect = test_case.Exchange.inspect

    def report(self):
        return json.loads(self.cli("decisions","inspect","C1","--json",profile=True))

    def test_scoped_approval(self):
        people = self.src/"person-register.csv"
        people.write_bytes(people.read_bytes()+b"P3,Other,A1\r\n")
        (self.src/"claims-history.csv").write_bytes(b"claim_id,seq,text\nC1,1,prior\n")
        self.create()
        def record(report,reviewer="peer",ok=True):
            return self.cli("decisions","record","C1","--review",report["review_sha256"],
                            "--reviewer",reviewer,"--author","writer","--verdict","approve",
                            "--reason","Compared the original","--independent","--json",ok=ok)
        first = self.report()
        record(first,"writer",False)
        record(first)
        record(first,ok=False)
        def change(path,old,new):
            key = "registers/"+path
            f = self.w/key
            f.write_bytes(f.read_bytes().replace(old,new))
            self.cli("store","import","--author","writer","--base",str(self.cli("store","status").split()[1]),
                     "--file",key,sha256(f.read_bytes()).hexdigest())
        change(people.name,b"Other",b"Third")
        self.assertEqual(self.report()["current"]["independent"]["verdict"],"approve")
        change("artifact-register.csv",b"Doc",b"Book")
        updated = self.report()
        self.assertFalse(updated["current"])
        self.assertTrue(updated["history"][0]["stale"])
        self.assertEqual(updated["history"][0]["changed"],[["artifact","A1"]])
        self.assertFalse(updated["kinship_verified"])
        change("artifact-register.csv",b"Book",b"Doc")
        self.assertFalse(self.report()["current"])
        record(self.report())
        self.assertEqual(len(self.report()["history"]),2)
        self.assertEqual(json.loads(self.cli("decisions","queue","--json"))["pending"],[])

        change("claims-history.csv",b"prior",b"correction")
        stale = self.report()
        self.assertEqual(stale["history"][0]["changed"],[["history",["C1",1]]])
        self.assertTrue(stale["history"][0]["stale"])

    def test_old_prefix_is_not_a_review(self):
        import runpy
        api = runpy.run_path(str(test_case.CODE/"tools/decisions.py"))
        legacy = dict(branch="test",kind="handoff",source="not a decision")
        old = lambda db,history: [("@krk-decision-old",1,legacy,True)]
        class Fake:
            review = {"cards":old}
        self.assertEqual(api["history"](None,Fake())[1],{"@krk-decision-old"})


import test_identity


class ReviewMapping(unittest.TestCase):
    setUp = test_identity.Identity.setUp
    cli = test_identity.Identity.cli
    copy = test_identity.Identity.copy
    dispatch_plan = test_identity.Identity.dispatch_plan
    identity = test_identity.Identity.identity
    decide = test_identity.Identity.decide
    build = test_identity.Identity.build

    def test_map_change(self):
        def report():
            return json.loads(self.cli("decisions","inspect","C1","--json"))
        self.cli("decisions","record","C1","--review",report()["review_sha256"],
                 "--reviewer","peer","--author","writer","--verdict","approve",
                 "--reason","Compared the original","--independent","--json")
        self.decide(self.identity("queue")["head"])
        self.assertEqual(report()["history"][0]["changed"],[["identity","P1"]])
        self.assertFalse(report()["current"])

    def test_restored_or_changed_identity(self):
        def report():
            return json.loads(self.cli("decisions","inspect","C1","--json"))
        self.decide(self.identity("queue")["head"])
        self.cli("decisions","record","C1","--review",report()["review_sha256"],
                 "--reviewer","peer","--author","writer","--verdict","approve",
                 "--reason","Compared the original","--independent","--json")
        self.assertTrue(report()["current"])
        self.tree.write_bytes(self.tree.read_bytes().replace(b"NAME One",b"NAME Changed"))
        self.assertFalse(report()["current"])
        self.assertEqual(report()["history"][0]["changed"],[["identity","P1"]])

    def test_restore_before_mapping(self):
        self.test_map_change()
        self.copy(False)
        report = json.loads(self.cli("decisions","inspect","C1","--json"))
        self.assertFalse(report["current"])
        self.assertTrue(report["history"][0]["stale"])

    def test_rejected_dispatch(self):
        self.decide(self.identity("queue")["head"],"reject")
        import test_review
        search = {k:self.event[k] for k in ("people","resource","locator","query","variants","period","range")}
        search.update(resource_version="v1",fonds="1",inventory="2",filters="birth")
        plan = dict(schema=1,search=search,tree=dict(path="tree.ged",sha256=test_identity.digest(self.tree),
                    person="P1",xref="I1",event="BIRT"),media=[])
        self.cli(*test_review.Review.dispatch_args(self,plan),rc=1)

    def test_remapped_dispatch(self):
        import test_review
        self.decide(self.identity("queue")["head"])
        self.tree.write_bytes(self.tree.read_bytes().replace(b"@I1@",b"@I2@"))
        self.build()
        self.identity("decide","I2","P1","confirm","--head",self.identity("queue")["head"],
                      "--reviewer","operator","--manual",data="Verified remapping")
        search = {k:self.event[k] for k in ("people","resource","locator","query","variants","period","range")}
        search.update(resource_version="v1",fonds="1",inventory="2",filters="birth")
        plan = dict(schema=1,search=search,tree=dict(path="tree.ged",sha256=test_identity.digest(self.tree),
                    person="P1",xref="I2",event="BIRT"),media=[])
        report = json.loads(self.cli(*test_review.Review.dispatch_args(self,plan)))
        self.assertEqual(report["tree"]["mapping"],"confirm")

    def test_second_correction(self):
        self.test_restored_or_changed_identity()
        def report():
            return json.loads(self.cli("decisions","inspect","C1","--json"))
        self.cli("decisions","record","C1","--review",report()["review_sha256"],
                 "--reviewer","peer","--author","writer","--verdict","approve",
                 "--reason","Compared the revised original","--independent","--json")
        self.tree.write_bytes(self.tree.read_bytes().replace(b"NAME Changed",b"NAME Updated"))
        self.assertFalse(report()["current"])
