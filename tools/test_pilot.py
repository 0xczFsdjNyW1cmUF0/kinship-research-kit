"""Offline branch handoff through real CLI processes and a fictional archive."""
from hashlib import sha256
import json
import unittest

import test_review


class Pilot(unittest.TestCase):
    setUp = test_review.Review.setUp
    cli = test_review.Review.cli
    copy = test_review.Review.copy
    write = test_review.Review.write
    dispatch_args = test_review.Review.dispatch_args

    def branch(self, edition="v1", span="1-25"):
        search = dict(self.scope, resource_version=edition, range=span)
        target = dict(event="BIRT", search=search, priority=3, cost=2)
        path = self.home/"branch.json"
        path.write_bytes(json.dumps(dict(schema=1, root="P2", depth=1, targets=[target])).encode())
        report = json.loads(self.cli("branch", path, sha256(path.read_bytes()).hexdigest(),
                                     "--json", profile=True))
        self.assertEqual(report["people"], ["P2", "P1"])
        self.assertFalse(report["authorized"] or report["kinship_verified"])
        self.assertEqual(report["total"], 2)
        return report["next"], {row["person"]:row for row in report["rows"]}

    def dispatch(self, person, span):
        tree = self.work/"tree.ged"
        spec = dict(path=tree.name, sha256=sha256(tree.read_bytes()).hexdigest(),
                    person=person, xref="I"+person[1:], event="BIRT")
        plan = dict(schema=1, search=dict(self.scope, people=[person], range=span),
                    tree=spec, media=[])
        args = self.dispatch_args(plan)
        report = json.loads(self.cli(*args, profile=True))
        self.assertFalse(report["authorized"])
        return args, report

    def saved(self, xref="I1"):
        return json.loads(self.cli("catalog", "saved", xref, "BIRT", "--json", profile=True))["items"]

    def fake_archive(self, report, slot):
        # The test harness owns this policy. No CLI command authorizes access.
        if report["decision"] != "review_local" or report["media"]["saved"]:
            return
        self.assertEqual(slot["decision"], "reserved")
        self.assertEqual(slot["owner"], "writer")
        self.calls.append((report["tree"]["xref"], report["ranges"]["gaps"]))
        path = self.home/"synthetic.pdf"
        path.write_bytes(b"%PDF-1.4\n% training fixture pages 21-25, lead on 24\n%%EOF\n")
        return path

    def test_resume_branch(self):
        tree = self.work/"tree.ged"
        tree.write_bytes(b"0 HEAD\n0 @I1@ INDI\n1 NAME One\n1 BIRT\n2 DATE 1900\n"
                         b"0 @I2@ INDI\n1 NAME One\n1 BIRT\n2 DATE 1920\n0 TRLR\n")
        self.calls = []
        self.scope = dict(resource="demo", locator="Volume 1", query="One", variants=["ONE"],
                          period="1900-1920", resource_version="v1", fonds="1", inventory="2",
                          filters="births")
        self.event.update(self.scope, id="old-parent", operator="writer")
        child = dict(self.event, id="old-child", people=["P2"], range="1-25", reviewed="1-25")
        self.write(dict(self.card, searches=[self.event, child], summary="Earlier negative searches"))
        action, rows = self.branch()
        self.assertEqual(action["person"], "P1")
        self.assertEqual(rows["P2"]["state"], "already_reviewed")
        self.assertEqual(rows["P1"]["gaps"], [[21, 25]])
        self.assertEqual(rows["P1"]["negative"], 1)
        _, wide = self.dispatch("P1", "1-25")
        self.assertEqual(wide["decision"], "narrow_range")
        span = "-".join(map(str, rows["P1"]["gaps"][0]))
        args, first = self.dispatch("P1", span)
        self.assertEqual(first["decision"], "review_local")
        self.assertFalse(self.saved())

        def reserve(who, rc):
            return self.cli(*args, "--reserve", who, "--review", first["review_sha256"],
                            "--reason", "Read only new pages", rc=rc)

        slot = json.loads(reserve("writer", 0))
        reserve("second", 1)
        self.assertIn("fresh review", self.stderr)
        self.assertIsNone(self.branch()[0])
        _, busy = self.dispatch("P2", span)
        self.assertEqual(busy["decision"], "in_progress")
        self.assertTrue(busy["active"][0]["overlap"])
        self.assertFalse(busy["active"][0]["same_question"])
        self.fake_archive(busy, None)
        source = self.fake_archive(first, slot)
        receipt = dict(schema=1, tree=tree.name, tree_sha256=sha256(tree.read_bytes()).hexdigest(),
                       xref="I1", event="BIRT", line=4, artifact="A-0024", resource="demo",
                       locator="Volume 1 v1 page 24", captured_at="2026-01-02T18:35:10Z",
                       sha256=sha256(source.read_bytes()).hexdigest())
        path = self.home/"receipt.json"
        path.write_bytes(json.dumps(receipt).encode())
        capture = ("catalog","capture",source,path,sha256(path.read_bytes()).hexdigest(),"--json")
        self.assertEqual(json.loads(self.cli(*capture))["state"], "saved")
        self.assertEqual(json.loads(self.cli(*capture, profile=True))["state"], "existing")
        self.assertEqual(self.calls, [("I1", [[21, 25]])])

        # Simulate interruption before recording coverage. Rediscover the active
        # key, owner, version and receipt through the CLI in new processes.
        self.resume(span)
        self.assertEqual(self.calls, [("I1", [[21, 25]])])

    def resume(self, span):
        action, rows = self.branch()
        self.assertIsNone(action)
        self.assertEqual(rows["P1"]["state"], "in_progress")
        self.assertEqual(rows["P1"]["gaps"], [[21, 25]])
        _, pending = self.dispatch("P1", span)
        self.assertEqual(pending["decision"], "in_progress")
        self.fake_archive(pending, None)
        active, = pending["active"]
        item, = self.saved()
        self.assertEqual(pending["media"]["saved"], [item])
        self.assertEqual(self.saved("I2"), [])
        self.assertTrue(item["event_linked"] and item["tree_current"])
        self.assertEqual(item["locator"], "Volume 1 v1 page 24")
        self.assertEqual(sha256((self.work/item["file"]).read_bytes()).hexdigest(), item["sha256"])

        event = dict(self.event, id="new-pages", range=span, reviewed=span, result="found",
                     operator=active["owner"], shift="shift-2")
        card = dict(self.card, id="new-search", people=["P1"], searches=[event],
                    summary="Synthetic lead on page 24", source=item["artifact"]+" "+item["locator"],
                    next="Review identity and independent evidence")
        key, version = self.write(card).split()
        finish = ("store","finish",active["key"],"--version",str(active["version"]))
        self.cli(*finish,"--author","second","--result",key,version,rc=1)
        self.assertIn("assignment conflict", self.stderr)
        self.cli(*finish,"--author",active["owner"],"--result",key,"0",rc=1)
        self.assertIn("stale result", self.stderr)
        close = (*finish,"--author",active["owner"],"--result",key,version)
        self.assertEqual(json.loads(self.cli(*close, profile=True))["decision"], "reported")
        self.cli(*close, rc=1)

        action, rows = self.branch()
        self.assertIsNone(action)
        for row in rows.values():
            self.assertEqual(row["state"], "already_reviewed")
            self.assertEqual(row["gaps"], [])
        _, repeated = self.dispatch("P1", span)
        self.assertEqual(repeated["decision"], "already_reviewed")
        self.assertEqual(repeated["media"]["saved"], [item])
        self.fake_archive(repeated, None)
        _, updated = self.branch(edition="v2")
        for row in updated.values():
            self.assertEqual(row["state"], "review_new_copy")
            self.assertEqual(row["gaps"], [[1, 25]])
        _, extended = self.branch(span="1-30")
        for row in extended.values():
            self.assertEqual(row["gaps"], [[26, 30]])
        self.cli("store", "verify", "--live", profile=True)
