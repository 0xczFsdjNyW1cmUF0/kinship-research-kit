"""Synthetic identity review, stale links and read-only event proposals."""
from hashlib import sha256
import json
import unittest

import test_review


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


class Identity(unittest.TestCase):
    cli = test_review.Review.cli
    copy = test_review.Review.copy
    dispatch_plan = test_review.Review.dispatch_plan

    def setUp(self):
        test_review.Review.setUp(self)
        self.dispatch_plan()
        self.tree = self.work/"tree.ged"
        self.catalog = self.home/"catalog.json"
        self.people = self.work/"registers/person-register.csv"
        self.build()

    def build(self):
        self.catalog.write_text(self.cli("catalog","build","tree.ged",digest(self.tree),"--json"),newline="")
        self.args = (self.catalog,digest(self.catalog))

    def identity(self,action,*args,rc=0,profile=False,data=""):
        raw = self.cli("identity",action,*self.args,*args,"--json",profile=profile,rc=rc,data=data)
        if not rc:
            return json.loads(raw)

    def decide(self,head,decision="confirm",pid="P1",rc=0):
        return self.identity("decide","I1",pid,decision,"--head",head,"--reviewer","operator",
                             "--manual",profile=True,data="Reviewed original",rc=rc)

    def receipt(self,xref="I1",event="BIRT",line=4):
        source = self.home/"download.pdf"
        source.write_bytes(b"%PDF-1.4\n% synthetic only\n%%EOF\n")
        plan = self.home/"receipt.json"
        plan.write_text(json.dumps(dict(schema=1,tree="tree.ged",tree_sha256=digest(self.tree),
            xref=xref,event=event,line=line,artifact="A-0001",resource="demo",locator="Book 1 p25",
            captured_at="2026-01-02T18:35:10+02:00",sha256=digest(source))))
        return json.loads(self.cli("catalog","capture",source,plan,digest(plan),"--json"))

    def test_queue(self):
        note = self.work/"Дело.md"
        note.write_bytes("One, one.\n".encode("utf-8-sig"))
        self.build()
        csv = self.home/"Лист.csv"
        csv.write_bytes("name,role,locator,xref,person_id\r\nИной,свидетель,Л. 3,I1,P2\r\n".encode("utf-8-sig"))
        args = ("--csv",csv,digest(csv))
        first = self.identity("queue",*args,"--limit","1")
        self.assertEqual(first["next_offset"],1)
        self.assertTrue(first["mentions"][0]["ambiguous"])
        self.assertEqual(first["mentions"][0]["person_ids"],["P1","P2"])
        other = self.identity("queue",*args,"--offset","1",profile=True)["mentions"]
        self.assertEqual([x["name"] for x in other],["One","one","Иной"])
        self.assertEqual(other[-1]["role"],"свидетель")
        self.assertEqual(other[-1]["locator"],"Л. 3")
        self.decide(first["head"],rc=1)
        self.identity("decide","I1","P1","confirm",*args,"--head",first["head"],
                      "--reviewer","operator","--manual",data="Checked source")
        csv.write_bytes(b"edited")
        self.identity("queue",*args,rc=1)
        note.write_bytes(b"edited")
        self.identity("queue",rc=1)

    def test_control_files_are_checked_but_never_cited_as_people(self):
        policy = self.work/"CLAUDE.local.md"
        policy.write_bytes(b"One, One. I1 A-0001 record.png\n")
        (self.work/"NETWORK-CONTROL.md").write_bytes(b"One I1\n")
        (self.work/"AUTONOMOUS-RESEARCH.md").write_bytes(b"One I1\n")
        (self.work/"notes.md").write_bytes(b"One.\n")
        self.build()
        result = self.identity("queue")
        self.assertGreaterEqual(result["excluded_instruction_files"],4)
        cat = json.loads(self.catalog.read_bytes())
        self.assertIn(policy.name,cat["documents"])
        self.assertFalse(any(key==policy.name for key,line in cat["mentions"].get("I1",[])))
        self.assertNotIn(policy.name,cat["origins"].get("I1",{}).get("images/record.png",[]))
        self.assertEqual([x["document"] for x in result["mentions"]],["tree.ged","notes.md"])
        policy.write_bytes(b"Changed")
        self.identity("queue",rc=1)

    def test_legacy_instruction_mentions_require_refresh(self):
        old = json.loads(self.catalog.read_bytes())
        old["mentions"].setdefault("I1",[]).append(["AGENTS.md",8])
        self.catalog.write_text(json.dumps(old))
        self.cli("catalog","find",self.catalog,digest(self.catalog),"I1","BIRT","--json",rc=1)
        self.build()
        self.cli("catalog","find",*self.args,"I1","BIRT","--json")

    def test_decisions(self):
        head = self.identity("queue")["head"]
        no = self.decide(head,"reject")
        self.decide(head,"revoke",rc=1)
        self.decide(no["head"],rc=1)
        undo = self.decide(no["head"],"revoke")
        yes = self.decide(undo["head"])
        self.decide(yes["head"],pid="P2",rc=1)
        self.people.write_bytes(self.people.read_bytes().replace(b"P2,One",b"P2,Other"))
        self.assertEqual(self.identity("queue")["states"][0]["state"],"confirm")
        self.people.write_bytes(self.people.read_bytes().replace(b"P1,One",b"P1,Other"))
        queue = self.identity("queue")
        self.assertEqual(queue["states"][0]["state"],"stale")
        self.assertEqual([x["decision"] for x in queue["history"]],["reject","revoke","confirm"])
        next((self.work/"identity-v1").glob("*.json")).write_bytes(b"{}")
        self.identity("queue",rc=1)

    def test_tree_scoped_history(self):
        self.decide(self.identity("queue")["head"])
        other = self.work/"other.ged"
        other.write_bytes(self.tree.read_bytes())
        self.catalog.write_text(self.cli("catalog","build","other.ged",digest(other),"--json"),newline="")
        self.args = (self.catalog,digest(self.catalog))
        queue = self.identity("queue")
        self.assertEqual(queue["states"],[])
        self.assertEqual(queue["history"],[])
        self.assertEqual(queue["history_count"],0)
        self.decide(queue["head"],"reject")
        self.build()
        first = self.identity("queue")
        self.assertEqual(first["states"][0]["state"],"confirm")
        self.assertEqual([x["decision"] for x in first["history"]],["confirm"])
        self.decide(first["head"],pid="P2",rc=1)

    def test_history_paging(self):
        no = self.decide(self.identity("queue")["head"],"reject")
        undo = self.decide(no["head"],"revoke")
        self.decide(undo["head"],pid="P2")
        first = self.identity("queue","--limit","1")
        self.assertEqual((first["history_count"],first["states_count"]),(3,2))
        self.assertEqual((first["next_history_offset"],first["next_states_offset"]),(1,1))
        self.assertEqual([x["decision"] for x in first["history"]],["reject"])
        other = self.identity("queue","--limit","2","--history-offset","1","--states-offset","1",profile=True)
        self.assertEqual([x["decision"] for x in other["history"]],["revoke","confirm"])
        self.assertEqual([x["person_id"] for x in other["states"]],["P2"])
        self.assertIsNone(other["next_history_offset"])
        self.assertIsNone(other["next_states_offset"])
        self.assertEqual(first["head"],other["head"])
        self.identity("queue","--history-offset","-1",rc=1)

    def test_refn(self):
        self.tree.write_bytes(self.tree.read_bytes().replace(b"1 NAME One",b"1 NAME One\n1 REFN P2"))
        self.build()
        head = self.identity("queue")["head"]
        self.decide(head,rc=1)
        self.decide(head,pid="P2")
        self.tree.write_bytes(self.tree.read_bytes().replace(b"0 TRLR",b"0 @I2@ INDI\n1 NAME One\n1 REFN P2\n0 TRLR"))
        self.identity("queue",rc=1)
        self.build()
        queue = self.identity("queue")
        self.assertEqual(queue["states"][0]["state"],"stale")
        self.decide(queue["head"],pid="P2",rc=1)

    def test_diff(self):
        saved = self.receipt()
        before = digest(self.tree)
        args = ("diff","I1","P1","BIRT",saved["receipt"])
        self.identity(*args,rc=1)
        self.decide(self.identity("queue")["head"])
        result = self.identity(*args,profile=True)
        self.assertIn(dict(owner="I1",line=8,parent=7,tag="PAGE",value="Book 1 page 25"),result["existing"])
        self.assertFalse(result["pointers_resolved"])
        self.assertEqual([k for k,v in result["proposed"]],["SOUR","PAGE","OBJE","FILE"])
        self.assertEqual(before,digest(self.tree))
        self.identity("diff","I1","P1","BIRT",self.receipt(line=0)["receipt"],rc=1)
        (self.work/saved["file"]).write_bytes(b"%PDF-edited")
        self.identity(*args,rc=1)

    def test_family(self):
        self.tree.write_bytes(b"0 HEAD\n0 @I1@ INDI\n1 NAME One\n1 FAMS @F1@\n"
                              b"0 @F1@ FAM\n1 HUSB @I1@\n1 MARR\n0 TRLR\n")
        self.build()
        saved = self.receipt("F1","MARR",7)
        self.decide(self.identity("queue")["head"])
        args = ("diff","I1","P1","MARR",saved["receipt"])
        self.identity(*args,rc=1)
        result = self.identity(*args,"--family","F1")
        self.assertEqual((result["owner"],result["role"]),("F1","HUSB"))

    def test_scoped_dependencies(self):
        tree = (b"0 HEAD\n0 @I9@ INDI\n1 NAME Else\n0 @I1@ INDI\n1 NAME One\n1 FAMC @F1@\n"
                b"0 @I2@ INDI\n1 NAME Parent\n1 FAMS @F1@\n0 @F1@ FAM\n1 HUSB @I2@\n"
                b"1 CHIL @I1@\n1 MARR\n2 DATE 1900\n0 TRLR\n")
        self.tree.write_bytes(tree)
        self.build()
        self.decide(self.identity("queue")["head"])
        for old,new,state in [(b"Else",b"Other\n1 BIRT","confirm"),(b"Else",b"One","stale"),
                              (b"Parent",b"Changed","stale"),(b"1900",b"1901","stale"),
                              (b"One",b"Changed","stale"),(b"Else",b"Other\n1 REFN P1","stale")]:
            with self.subTest(change=(old,new)):
                self.tree.write_bytes(tree.replace(old,new))
                self.identity("queue",rc=1)
                self.build()
                self.assertEqual(self.identity("queue",profile=True)["states"][0]["state"],state)

    def test_legacy_and_source(self):
        self.decide(self.identity("queue")["head"])
        original = self.tree.read_bytes()
        self.tree.write_bytes(original.replace(b"TITL Book 1",b"TITL Book 2"))
        self.build()
        self.assertEqual(self.identity("queue")["states"][0]["state"],"stale")
        old = next((self.work/"identity-v1").glob("*.json"))
        item = json.loads(old.read_bytes())
        item.pop("dependencies_sha256")
        item["schema"] = 1
        old.write_bytes(json.dumps(item).encode())
        old.rename(old.with_name(f"00000001-{digest(old)}.json"))
        self.tree.write_bytes(original)
        self.build()
        self.assertEqual(self.identity("queue")["states"][0]["state"],"confirm")
        self.tree.write_bytes(original.replace(b"0 TRLR",b"0 @I9@ INDI\n1 NAME Else\n0 TRLR"))
        self.build()
        self.assertEqual(self.identity("queue")["states"][0]["state"],"stale")

    def test_portable_review_after_restore(self):
        rejected = self.decide(self.identity("queue")["head"],"reject",pid="P2")
        self.decide(rejected["head"])
        export = self.home/"Перенос решений.json"
        export.write_text(self.cli("identity","export",*self.args,"--json",profile=True),newline="")
        transfer = (export,digest(export))
        history = json.loads(export.read_bytes())
        self.assertEqual(len(history["events"]),2)
        original = self.tree.read_bytes()
        self.copy(upgrade=False)
        self.tree = self.work/"restored.ged"
        self.tree.write_bytes(original)
        self.catalog.write_text(self.cli("catalog","build",self.tree.name,digest(self.tree),"--json"),newline="")
        self.args = (self.catalog,digest(self.catalog))
        first = self.identity("review",*transfer,"--limit","1")
        self.assertEqual(first["next_offset"],1)
        self.assertEqual(first["pairs"][0]["decision"],"reject")
        page = self.identity("review",*transfer,"--offset","1",profile=True)
        self.assertEqual(page["pairs"][0]["status"],"manual_review")
        self.assertEqual(page["pairs"][0]["decision"],"confirm")
        self.assertFalse(page["applied"])
        self.assertEqual(self.identity("queue")["states"],[])
        self.assertFalse((self.work/"identity-v1").exists())
        self.tree.write_bytes(original.replace(b"NAME One",b"NAME Changed"))
        self.identity("review",*transfer,rc=1)
        self.catalog.write_text(self.cli("catalog","build",self.tree.name,digest(self.tree),"--json"),newline="")
        self.args = (self.catalog,digest(self.catalog))
        changed = self.identity("review",*transfer)
        self.assertTrue(all(x["status"]=="stale" for x in changed["pairs"]))
        history["events"][0]["reason"] = "edited"
        export.write_text(json.dumps(history))
        self.identity("review",*transfer,rc=1)
        self.identity("review",export,digest(export),rc=1)

    def test_missing_people_guidance(self):
        self.people.rename(self.home/"unavailable.csv")
        self.identity("queue",rc=1)
        self.assertIn("case readiness --json",self.stderr)

    def test_portable_stale_source_never_revives(self):
        rejected = self.decide(self.identity("queue")["head"],"reject",pid="P2")
        revoked = self.decide(rejected["head"],"revoke",pid="P2")
        self.decide(revoked["head"])
        original = self.tree.read_bytes()
        self.tree.write_bytes(original.replace(b"NAME One",b"NAME Changed"))
        self.build()
        bundle = self.home/"history.json"
        bundle.write_text(self.cli("identity","export",*self.args,"--json"),newline="")
        self.tree.write_bytes(original)
        self.build()
        checked = self.identity("review",bundle,digest(bundle))
        self.assertEqual([x["status"] for x in checked["pairs"]],["revoked","stale"])
        self.assertEqual(checked["pairs"][1]["reasons"],["stale_at_export"])
        self.assertFalse(checked["applied"])
