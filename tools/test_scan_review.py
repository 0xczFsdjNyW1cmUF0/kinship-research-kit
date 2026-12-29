"""Synthetic readings only. Exercise the human review gate through the CLI."""
from hashlib import sha256
import json
import unittest

import test_review


class ScanReview(unittest.TestCase):
    cli = test_review.Review.cli
    copy = test_review.Review.copy
    write = test_review.Review.write
    batch = test_review.Review.batch
    report = test_review.Review.report
    dispatch_plan = test_review.Review.dispatch_plan
    dispatch_args = test_review.Review.dispatch_args
    get = test_review.Review.get

    def check(self, code, **changes):
        request = dict(self.plan["search"], **changes)
        return self.get("check-search", data=json.dumps(request), rc=code)

    reason = "Клякса в фамилии. Варианты чтения — Иванов или Иваков."
    answer = "В оригинале читаю Иваков. После а отчётливо видно к."
    image = "images/test.png"
    raw = b"\x89PNG\r\n\x1a\nsynthetic only"

    def setUp(self):
        test_review.Review.setUp(self)
        self.plan = self.dispatch_plan()
        self.event.update(self.plan["search"])
        (self.work/self.image).write_bytes(self.raw)

    def flag(self, digest=None, reason=None, rc=0, span="11", resource="demo", locator="Volume 1"):
        out = self.cli("scan-review", "flag", self.image, digest or sha256(self.raw).hexdigest(),
                       "--resource", resource, "--locator", locator, "--range", span,
                       "--author", "writer", "--json", data=self.reason if reason is None else reason, rc=rc)
        if not rc:
            return json.loads(out)

    def queue(self):
        return json.loads(self.cli("scan-review", "queue", "--json", profile=True))["pending"]

    def resolve(self, item, verdict="excluded", author="reader", text=None, omit=None, rc=0):
        flags = [f for f in ("--human","--original-read") if f != omit]
        self.cli("scan-review", "resolve", item["key"], "--version", str(item["version"]),
                 "--reviewer", author, *flags, "--verdict", verdict, "--json",
                 data=self.answer if text is None else text, profile=True, rc=rc)

    def test_require_original_and_independent_reader(self):
        self.flag(digest="0"*64, rc=1)
        self.flag(reason="  \n", rc=1)
        self.assertEqual(self.queue(), [])
        item = self.flag()
        row, = self.queue()
        self.assertEqual((row["key"], row["version"], row["reason"]),
                         (item["key"], item["version"], self.reason))
        self.assertTrue(item["key"].startswith("@krk-scan-"))
        self.resolve(item, author="writer", rc=1)
        self.resolve(dict(item, version=item["version"]+1), rc=1)
        self.resolve(item, text="   \n", rc=1)
        for flag in ("--human", "--original-read"):
            self.resolve(item, omit=flag, rc=2)
        (self.work/self.image).write_bytes(self.raw+b"changed")
        self.resolve(item, rc=1)
        (self.work/self.image).write_bytes(self.raw)
        self.assertEqual(self.queue(), [row])
        self.resolve(item)
        self.assertEqual(self.queue(), [])
        self.assertEqual((self.work/self.image).read_bytes(), self.raw)

    def test_unclear_and_possible(self):
        item = self.flag()
        self.resolve(item, "unclear", text="Обе фамилии возможны. Нужна проверка соседних записей.")
        current, = self.queue()
        self.assertGreater(current["version"], item["version"])
        self.assertEqual(current["key"], item["key"])
        self.resolve(item, rc=1)
        self.write(self.card, 1)
        self.resolve(current, "possible", text="Возможно, Иванов. Отбрасывать запись рано.")
        self.write(self.card, 1)
        revision = self.report()["revision"]
        self.batch([self.card], 1, revision)
        self.assertEqual(self.report()["revision"], revision)
        possible, = json.loads(self.cli("scan-review", "queue", "--json"))["possible"]
        self.assertEqual(possible["reading"], "Возможно, Иванов. Отбрасывать запись рано.")
        self.resolve(possible)
        self.write(self.card)

    def test_overlapping_search_and_atomic_batch(self):
        item = self.flag()
        for span in ("11", "1-11", "11-20", "1-20"):
            result = self.check(11, range=span)
            self.assertEqual(result["decision"], "unavailable")
            self.assertTrue(result["restrictions"])
            self.assertIsNone(result["ranges"])
        for span in ("1-10", "12-20"):
            self.assertEqual(self.check(0, range=span)["restrictions"], [])
        args = self.dispatch_args(self.plan)
        self.assertEqual(json.loads(self.cli(*args))["decision"], "blocked")
        revision = self.report()["revision"]
        neighbor = dict(self.card, id="neighbor", searches=[
            dict(self.event, id="other-search", range="1-10", reviewed="1-10")])
        self.write(self.card, 1)
        self.batch([neighbor, self.card], 1, revision)
        self.assertEqual(self.report()["revision"], revision)
        self.write(neighbor)
        self.resolve(item)
        self.assertEqual(self.check(11)["restrictions"], [])
        self.batch([self.card])
        self.assertEqual(self.check(10)["decision"], "repeat_not_found")
        self.cli("store", "verify", "--live")

    def test_restore_pending_and_reserved_prefix(self):
        fake = dict(id="krk-scan-forged", branch="sample", kind="handoff", status="excluded",
                    source="demo", summary="Synthetic reading", next="Review", base=0)
        self.write(fake, 1)
        self.batch([fake], 1)
        item = self.flag()
        forged = dict(fake, id=item["key"][1:], base=item["version"])
        self.write(forged, 1)
        self.batch([forged], 1)
        self.copy(False)
        self.assertFalse((self.work/self.image).exists())
        row, = self.queue()
        self.assertEqual(row["key"], item["key"])
        self.assertEqual(row["version"], item["version"])
        self.assertEqual(row["reason"], self.reason)
        self.resolve(row, rc=1)
        self.write(self.card, 1)
        (self.work/"images").mkdir()
        (self.work/self.image).write_bytes(self.raw)
        self.resolve(row)
        self.assertEqual(self.queue(), [])
        self.write(self.card)

    def test_late_doubt_blocks_finish(self):
        args = self.dispatch_args(self.plan)
        report = json.loads(self.cli(*args))
        slot = json.loads(self.cli(*args, "--reserve", "writer", "--review", report["review_sha256"],
                                   "--reason", "Read original scans"))
        self.event.update(operator="writer")
        key, version = self.write(self.card).split()
        finish = ("store", "finish", slot["key"], "--version", str(slot["revision"]),
                  "--author", "writer", "--result", key, version)
        item = self.flag()
        self.cli(*finish, rc=1)
        self.assertIn("human reading", self.stderr)
        self.assertEqual(self.check(11)["decision"], "unavailable")
        self.resolve(item)
        self.assertEqual(json.loads(self.cli(*finish, profile=True))["decision"], "reported")

    def test_short_locator_and_alias_hold(self):
        item = self.flag(locator="д.3",resource="Sample",span="11r")
        self.event.update(locator="ф.1 оп.2 д.3",range="11r",reviewed="11r")
        del self.event["fonds"], self.event["inventory"]
        # The alias is declared for the first time by the proposed write.
        self.write(self.card,1)
        self.assertIn("human_reading_required",self.stderr)
        self.write(dict(self.card,id="declaration",searches=[
            dict(self.event,id="prior",range="12r",reviewed="12r")]))
        plan = self.plan["search"]
        del plan["fonds"], plan["inventory"]
        for span in ("11л","11","unknown"):
            result = self.check(11,locator="ф.1 оп.2 д.3",range=span,query="Another")
            self.assertEqual(result["decision"],"unavailable")
            self.assertEqual(result["restrictions"][0]["key"],item["key"])
        self.assertFalse(self.check(0,locator="дело 3",range="11v",query="Another")["restrictions"])

    def test_alias_hold_after_reservation(self):
        args = self.dispatch_args(self.plan)
        report = json.loads(self.cli(*args))
        slot = json.loads(self.cli(*args,"--reserve","writer","--review",report["review_sha256"],
                                   "--reason","Read original scans"))
        self.event.update(operator="writer")
        key,version = self.write(self.card).split()
        self.flag(resource="Sample")
        self.cli("store","finish",slot["key"],"--author","writer","--version",str(slot["revision"]),
                 "--result",key,version,rc=1)
        self.assertIn("human reading",self.stderr)

    def test_folio_intersection(self):
        item = self.flag(span="1r-2v")
        for span in ("2v-3r", "2об", "1r", "unknown"):
            result = self.check(11, range=span)
            self.assertEqual(result["decision"], "unavailable")
            self.assertEqual(result["restrictions"][0]["key"], item["key"])
        self.assertEqual(self.check(0, range="3r-3v")["restrictions"], [])
        self.event.update(range="2v-3r", reviewed="2v-3r")
        self.write(self.card, 1)
        self.event.update(range="3r-3v", reviewed="3r-3v")
        self.write(self.card)

    def test_missing_original_reopens_review(self):
        item = self.flag()
        self.resolve(item)
        self.write(self.card)
        (self.work/self.image).write_bytes(self.raw+b"replacement")
        self.assertEqual(self.queue()[0]["status"],"stale")
        self.assertEqual(self.check(11)["decision"],"unavailable")
        person = self.get("person","P1","--brief")
        row = person["searches"][0]
        self.assertEqual(row["coverage"],"unknown")
        self.assertEqual(row["recorded_coverage"],"complete")
        self.assertEqual(row["scan_reviews"][0]["status"],"stale")
        self.assertEqual(self.get("summary")["open_scan_reviews_total"],1)
        self.copy(False)
        self.assertEqual(self.queue()[0]["status"],"stale")

    def test_mcp_continuation_rechecks_excluded_scan_without_revision_change(self):
        from test_local_mcp import mcp_client
        self.resolve(self.flag())
        self.write(self.card)
        with mcp_client(self,self.profile) as ask:
            def person(**kw):
                return ask("tools/call",dict(name="person",arguments=dict(id="P1",budget=320,**kw)))
            def page(reply):
                return json.loads(reply["result"]["content"][0]["text"])
            start=page(person())
            self.assertTrue(start["next_cursor"])
            (self.work/self.image).write_bytes(self.raw+b"replacement")
            self.assertIn("error",person(cursor=start["next_cursor"]))
            current=page(person())
            self.assertEqual(start["revision"],current["revision"])
            text=current["content"]
            while current["next_cursor"]:
                current=page(person(cursor=current["next_cursor"]))
                text+=current["content"]
            row=json.loads(text)["searches"][0]
            self.assertEqual((row["coverage"],row["scan_reviews"][0]["status"]),("unknown","stale"))
            start=page(person())
            (self.work/self.image).write_bytes(self.raw)
            self.assertIn("error",person(cursor=start["next_cursor"]))

    def test_legacy_prefix(self):
        import runpy
        from pathlib import Path
        api = runpy.run_path(str(Path(__file__).with_name("search_review.py")))
        key = "@krk-scan-old"
        def cards(db):
            yield key,2,dict(source="old note"),True
        api["scan_rows"].__globals__["cards"] = cards
        collisions = []
        self.assertEqual(list(api["scan_rows"](None,collisions)),[])
        self.assertEqual(collisions,[dict(key=key,version=2)])

    def test_range_cannot_hide_held_side(self):
        self.flag(span="11r")
        self.event.update(range="1r-10v",reviewed="1r-11v")
        self.write(self.card,1)
