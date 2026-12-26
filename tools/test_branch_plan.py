"""Branch-wide query scopes and access boundaries on a fictional family."""
import json
from hashlib import sha256
import unittest
import test_review


class Branch(unittest.TestCase):
    setUp = test_review.Review.setUp
    cli = test_review.Review.cli
    copy = test_review.Review.copy
    write = test_review.Review.write
    dispatch_args = test_review.Review.dispatch_args
    dispatch_plan = test_review.Review.dispatch_plan

    def plan(self,targets,rc=0):
        p = self.home/"plan.json"
        p.write_text(json.dumps(dict(schema=1,root="P2",depth=1,targets=targets)))
        text = self.cli("branch",p,sha256(p.read_bytes()).hexdigest(),"--json",profile=True,rc=rc)
        if not rc:
            return json.loads(text)

    def test_refuted_relationships_do_not_extend_branch(self):
        from types import SimpleNamespace
        import branch_plan, case_format
        owner = SimpleNamespace(review={"persons":lambda _:{"P1","P2"}},
                                case_format=vars(case_format))
        for status in ("refuted","contradicted","REJECTED","withdrawn","superseded","опровергнута","retracted"):
            row = dict(person_a_id="P2",person_b_id="P1",relationship_type="son-of",status=status)
            data = {"relations":[(None,1,1,row)]}
            self.assertEqual(branch_plan.members(owner,data,"P2",1),({"P2":0},1))
            row["status"] = "corroborated"
            self.assertEqual(branch_plan.members(owner,data,"P2",1),({"P2":0,"P1":1},0))

    def test_branch(self):
        data = self.dispatch_plan()
        search = data["search"].copy()
        search.pop("people")
        self.event.update(search)
        self.write(self.card)
        target = dict(event="BIRT",search=search,priority=3,cost=2)
        report = self.plan([target,dict(target,search=dict(search,resource_version="v2"))])
        self.assertEqual(len(report["rows"]),4)
        self.assertFalse(report["authorized"])
        self.assertEqual(report["people"],["P2","P1"])
        rows = [r for r in report["rows"] if r["person"]=="P1"]
        self.assertEqual({r["state"] for r in rows},{"review_new_copy","already_reviewed"})
        search["range"]="1-25"
        row = next(r for r in self.plan([target])["rows"] if r["person"]=="P1")
        self.assertEqual(row["gaps"],[[21,25]])
        self.assertEqual(row["negative"],1)
        self.assertEqual(row["state"],"narrow")
        self.plan([dict(target,cost=0)],rc=1)
        search["range"]="1r-25v"
        self.assertTrue(all(x["gaps"] is None for x in self.plan([target])["rows"]))

    def test_scope_and_ambiguity(self):
        search = self.dispatch_plan()["search"]
        search.pop("people")
        self.event.update(search)
        self.card["searches"] = [dict(self.event,id="u",link="unconfirmed"),
                                 dict(self.event,id="d",range="31-50",reviewed="31-50"),
                                 dict(self.event,id="x",period="1901",resource_version="old")]
        self.write(self.card)
        target = dict(event="BIRT",search=search,priority=1,cost=1)
        for row in self.plan([target])["rows"]:
            self.assertEqual(row["negative"],0)
            self.assertFalse(row["earlier_editions"])
            self.assertEqual(row["gaps"],[[1,20]])
        self.plan([target,dict(target,event="DEAT")],rc=1)

    def test_sides(self):
        search = self.dispatch_plan()["search"]
        search.pop("people")
        search["range"]="1r-3v"
        self.event.update(search)
        self.event.update(range="1об-3л",reviewed="1v-3r")
        self.write(self.card)
        target = dict(event="BIRT",search=search,priority=1,cost=1)
        row = next(x for x in self.plan([target])["rows"] if x["person"]=="P1")
        self.assertEqual(row["folios"]["gaps"],[["1r","1r"],["3v","3v"]])
        self.assertFalse(row["event_verified"])
        self.plan([target,dict(target,event="DEAT",search=dict(search,range="1л-3об"))],rc=1)

    def test_in_progress(self):
        plan = self.dispatch_plan()
        args = self.dispatch_args(plan)
        report = json.loads(self.cli(*args))
        self.cli(*args,"--reserve","one","--review",report["review_sha256"],"--reason","other evidence")
        search = plan["search"].copy()
        del search["people"]
        result = self.plan([dict(event="BIRT",search=search,priority=2,cost=1)])
        self.assertEqual([x["state"] for x in result["rows"]],["in_progress","in_progress"])
        self.assertIsNone(result["next"])

    def test_scoped_recheck(self):
        search = self.dispatch_plan()["search"]
        search.pop("people")
        self.event.update(search)
        self.write(self.card)
        change = dict(person="P1",cause="corrected_reading",range="11-12",basis="new transcript")
        target = dict(event="BIRT",search=search,priority=4,cost=1,change=change)
        result = self.plan([target])
        row = next(x for x in result["rows"] if x["person"]=="P1")
        self.assertEqual(row["state"],"review_change")
        self.assertEqual(row["gaps"],[])
        self.assertEqual(row["recheck"],change)
        self.assertIsNone(next(x for x in result["rows"] if x["person"]=="P2")["recheck"])
        self.plan([dict(target,change=dict(change,range="17-22"))],rc=1)
