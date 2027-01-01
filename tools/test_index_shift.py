"""One checked caller for both shifts. All inputs are fictional and offline."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch

import index_shift as flow
import test_shift
import test_shift_client


def search(task,end):
    return dict(id=task,claim="C1",kind="reports",through=end)


def reuse(task):
    return dict(id=task,claim="C1",kind="reports",reuse=True)


class Scenario(unittest.TestCase):
    def setUp(self):
        self.case=test_shift_client.Client()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        c=self.case
        self.options=dict(c.opening,**{k:v for k,v in c.criteria().items() if k!="kind"},
                          workspace=c.work,access="allowed")

    def execute(self,tasks,*,follow=None,**changes):
        options={**self.options,**changes}
        if follow:
            options.pop("workspace")
            options.update(profile=self.case.profile,previous=follow)
        return flow.IndexShift(tasks=tasks,**options)

    def fake_collection(self,step,total=5):
        d=step.data
        path=Path(d["path"])
        args=d["args"]
        self.assertEqual(args,["search","--surname","Учебная","--kind","reports",
                               "--max-records",str(d["task"]["through"]),"--out",str(path)])
        limit=int(args[-3])
        size=min(limit,total)
        data=self.case.snap(size,total)
        data["coverage"]["limit"]=limit
        if d["first"]==1:
            self.assertFalse(path.exists())
        else:
            self.assertEqual(len(json.loads(path.read_bytes())["hits"]),d["first"]-1)
        path.write_bytes(test_shift.canonical(data))
        step.reply(0 if total<=limit else 3)

    def describe(self,step):
        note=self.case.note("ignored","ignored")
        for key in ("file","reviewed","id","timestamp"):
            del note[key]
        step.reply(note)

    def visit(self,job):
        traces=[]
        with job as work:
            for step in work:
                name,d=step.kind,step.data
                traces.append((name,d))
                if name=="collect":
                    self.fake_collection(step)
                elif name=="findings":
                    self.assertEqual(len(d["hits"]),d["saved"]-int(d["reviewed"].split("-")[0])+1)
                    self.describe(step)
                elif name=="reuse":
                    self.assertEqual([p["reviewed"] for p in d["parts"]],["1-2","3-4"])
                    self.assertEqual(len(d["hits"]),4)
                    step.reply("Same edition, same question")
                else:
                    self.assertIn(name,("visit","plan","page","record","receipt","close"))
                    if name=="receipt":
                        self.assertEqual(job.last_receipt,d)
                    step.approve()
        return traces

    def test_two_visits_reuse_then_extend_only_new_rows(self):
        c=self.case
        work=self.execute([search("Q1",2),search("Q2",4),
                           dict(id="Q3",claim="C1",blocked="Ask a person to read the original")])
        log=self.visit(work)
        h=work.handoff
        self.assertEqual([k for k,d in log],["visit"]+["plan","page","collect","findings","record","receipt"]*2+["close"])
        self.assertEqual([row["reviewed"] for row in h["receipts"]],["1-2","3-4"])
        self.assertTrue(h["tasks"][-1]["gap"])
        self.assertEqual(h["tasks"][-1]["events"],[])
        self.assertFalse(h["coverage_complete"])
        self.assertEqual(h["state"],"reconcile_export")
        for row in h["receipts"]:
            self.assertEqual(test_shift.digest((c.scratch/row["file"][0]).read_bytes()),row["file"][1])
        more=self.execute([reuse("Q4"),search("Q5",8),search("Q6",10)],id="shift-2",follow=h["carry"],
                          export=c.home/"exchange")
        log=self.visit(more)
        self.assertEqual([k for k,d in log],["visit","reuse","plan","page","collect","findings","record","receipt","close"])
        self.assertEqual([d["reviewed"] for k,d in log if k=="findings"],["5-5"])
        t=more.handoff["tasks"]
        self.assertEqual(t[0]["matched"],[r["event"] for r in h["receipts"]])
        self.assertEqual(t[2]["status"],"cancelled")
        self.assertTrue(t[2]["gap"])
        self.assertEqual(test_shift.digest((c.home/"exchange/search-log.csv").read_bytes()),
                         more.handoff["export_sha256"])
        self.assertEqual(len(more.handoff["receipts"]),1)

    def test_frame_list_matches_each_receipt_even_without_questions(self):
        work=self.execute([search("Q1",2),search("Q2",4)])
        original=self.case.note
        def describe(*args):
            note=original(*args)
            note["questions"]=[]
            if work.last_receipt:
                note["questions"]=[dict(locator="Collection A",range="frame 7",question="Read unit")]
            return note
        with patch.object(self.case,"note",side_effect=describe):
            log=self.visit(work)
        staged=[d["frames"] for k,d in log if k=="record"]
        self.assertEqual(staged,[d["frames"] for k,d in log if k=="receipt"])
        self.assertEqual(staged[0],[])
        frame,=staged[1]
        self.assertEqual((frame["status"],frame["questions"]),("needs_original",1))

    def test_empty_index_keeps_one_receipt_and_never_awards_page_coverage(self):
        work=self.execute([search("Q1",2),search("Q2",4)],export=self.case.home/"exchange")
        with work:
            for step in work:
                name,d=step.kind,step.data
                if name=="collect":
                    self.assertEqual(d["task"]["id"],"Q1")
                    self.fake_collection(step,total=0)
                elif name=="findings":
                    self.assertEqual((d["hits"],d["saved"],d["total"],d["reviewed"]),([],0,0,None))
                    step.reply(dict(goal="Locate the report",summary="This edition returned no hits",
                                    gaps=["Originals and other spellings remain unchecked"],
                                    subjects_confirmed=True,next="Check spelling"))
                else:
                    if name=="record":
                        event,=d["request"]["card"]["searches"]
                        self.assertEqual((event["coverage"],event["reviewed"],event["result"]),("unknown",None,"partial"))
                        self.assertEqual(d["frames"],[])
                    step.approve()
        receipt,=work.receipts
        self.assertEqual((receipt["saved"],receipt["total"],receipt["reviewed"]),(0,0,None))
        self.assertEqual(work.handoff["tasks"][1]["status"],"cancelled")
        self.assertFalse(work.handoff["coverage_complete"])
        import csv
        with (self.case.home/"exchange"/"search-log.csv").open(encoding="utf-8-sig",newline="") as stream:
            row=list(csv.DictReader(stream))[-1]
        self.assertEqual(row["result_status"],"partial")
        self.assertNotIn("1-0",row["filters"])
        self.assertEqual(json.loads(row["filters"])["coverage"],"unknown")
        job=self.execute([reuse("Q3")],id="second",follow=work.handoff["carry"],access=None)
        with job:
            for step in job:
                if step.kind=="reuse":
                    d=step.data
                    self.assertEqual((d["hits"],d["parts"][0]["reviewed"],d["next"]),([],None,None))
                    self.assertEqual(d["file"],receipt["file"])
                    step.reply("Same verified zero-hit file. No pages inspected.")
                else:
                    self.assertIn(step.kind,("visit","close"))
                    step.approve()
        self.assertEqual(job.receipts,[])
        self.assertEqual(job.handoff["tasks"][0]["matched"],[receipt["event"]])
        saved=self.case.scratch/receipt["file"][0]
        saved.write_bytes(saved.read_bytes()+b" ")
        with self.assertRaises(flow.Stopped):
            with self.execute([reuse("Q4")],id="third",follow=job.handoff["carry"],access=None) as changed:
                for step in changed:
                    self.assertEqual(step.kind,"visit")
                    step.approve()

    def test_false_does_not_count_as_an_empty_list_of_questions(self):
        work=self.execute([search("Q1",2)])
        with self.assertRaisesRegex(flow.Stopped,"check_reading_batch"):
            with work:
                for step in work:
                    if step.kind=="collect":
                        self.fake_collection(step)
                    elif step.kind=="findings":
                        step.reply(dict(goal="Locate the report",summary="Only the index was read",
                                        gaps=["Check originals"],subjects_confirmed=True,
                                        next="Read original",questions=False))
                    else:
                        self.assertNotEqual(step.kind,"record")
                        step.approve()
        self.assertEqual(work.receipts,[])

    def test_registered_mode_includes_the_reviewed_material(self):
        from test_research_session import Sessions
        Sessions.pin_document(self.case,"image.jpg")
        self.case.cli("index","refresh")
        with self.assertRaisesRegex(flow.Stopped,"incomplete_shift"):
            with self.execute([search("one",2)],registered=True) as job:
                for step in job:
                    if step.kind=="plan":
                        self.assertTrue(step.data["registered"])
                        self.assertIn("registered",step.data["local"])
                    if step.kind=="page":
                        self.assertEqual(step.data["evidence"]["support"][0]["registered"]["primary"],"verified")
                        break
                    step.approve()
        self.assertEqual(job.receipts,[])

    def test_refusal_alone_needs_no_collector_permission(self):
        job=self.execute([dict(id="denied",claim="C1",blocked="No authorized search")],access=None)
        self.assertEqual([k for k,d in self.visit(job)],["visit","close"])
        self.assertEqual(job.handoff["tasks"][0]["status"],"blocked")
        self.assertEqual(job.receipts,[])
        with self.assertRaises(flow.Stopped):
            self.execute([search("outside",1)],access=None)

    def test_saved_only_needs_no_collector_permission(self):
        first=self.execute([search("Q1",2),search("Q2",4)])
        self.visit(first)
        job=self.execute([reuse("Q3")],id="second",follow=first.handoff["carry"],access=None)
        self.assertEqual([k for k,d in self.visit(job)],["visit","reuse","close"])
        self.assertEqual(job.handoff["tasks"][0]["status"],"reused")
        self.assertEqual(job.receipts,[])

    def test_failed_collector_keeps_copy_and_prior_receipt(self):
        self.check_saved_copy("collector","check_collector_exit")

    def test_invalid_confirmation_also_reports_existing_copy(self):
        self.check_saved_copy("operator","check_step_response")

    def check_saved_copy(self,action,reason):
        with self.assertRaisesRegex(flow.Stopped,reason) as err:
            with self.execute([search("one",2),search("two",4)]) as job:
                for step in job:
                    if step.kind=="collect":
                        if step.data["first"]==1:
                            self.fake_collection(step)
                        else:
                            copy=Path(step.data["path"])
                            step.reply(1) if action=="collector" else step.approve()
                    elif step.kind=="findings":
                        self.describe(step)
                    else:
                        step.approve()
        self.assertEqual(err.exception.reply["state"],"copy_ready")
        self.assertEqual(err.exception.reply["checkpoint"]["copy"],copy.name)
        self.assertEqual(test_shift.digest(copy.read_bytes()),job.last_receipt["file"][1])
        self.assertEqual(len(job.receipts),1)
        self.assertIsNone(job.handoff)

    def test_non_json_step_change_is_a_terminal_review_failure(self):
        steps=flow._ask("page",{"x":1})
        step=next(steps)
        step.data["x"]=Path("not-json")
        with self.assertRaisesRegex(flow.Stopped,"step_changed"):
            step.approve()
        step.data["x"]=1
        with self.assertRaises(flow.Stopped):
            step.approve()
        steps.close()

    def test_transient_mutation_at_review_and_between_steps(self):
        for kind in ("record","findings"):
            with self.subTest(kind=kind):
                data={"row":{"summary":"Original"}}
                steps=flow._ask(kind,data)
                step=next(steps)
                step.data["row"]["summary"]="Other"
                with self.assertRaises(flow.Stopped):
                    step.approve() if kind=="record" else step.reply({"summary":"Other"})
                step.data["row"]["summary"]="Original"
                with self.assertRaises(flow.Stopped):
                    next(steps)
        steps=flow._ask("visit",data)
        step=next(steps)
        step.approve()
        step.data["row"].clear()
        with self.assertRaises(flow.Stopped):
            next(steps)
        steps=flow._ask("visit",data)
        step=next(steps)
        step.approve()
        with self.assertRaises(StopIteration):
            next(steps)
        step.data["row"]["summary"]="late edit"
        self.assertEqual(data["row"]["summary"],"Original")

    def test_bad_schedule_rejected_before_open(self):
        first=search("Q1",2)
        for group in ([],[first,first],[reuse("Q1")],[first,search("Q2",2)],
                      [first,search("Q2",True)],[first,dict(first,id="Q2",kind="unknown")],
                      [first,dict(first,id="Q2",filters="ignored")],[first,dict(first,id="space invalid")],
                      [first,dict(search("Q2",4),claim="C2")],
                      [first,dict(first,id="Q2",blocked="unused")],[dict(first,claim="")]):
            with self.subTest(group=group),self.assertRaises(flow.Stopped):
                with self.execute(group):
                    self.fail("opened")
        self.assertFalse(self.case.scratch.exists())

    def test_unexamined_or_mutated_step_cannot_release_an_output(self):
        for action in ("forgot","edit","wrong","twice"):
            with self.subTest(action=action),self.assertRaises(flow.Stopped):
                with self.execute([search("one",2)],scratch=self.case.home/action) as run:
                    for step in run:
                        if step.kind=="page":
                            if action=="forgot":
                                continue
                            if action=="edit":
                                step.data["evidence"].clear()
                            if action=="wrong":
                                step.reply(0)
                            step.approve()
                            if action=="twice":
                                step.approve()
                        elif step.kind in ("visit","plan"):
                            step.approve()
                        else:
                            self.fail("released action without review")
            self.assertEqual(run.receipts,[])

    def test_forgotten_record_and_early_break_keep_ledger_accurate(self):
        for stop in ("record","receipt"):
            with self.subTest(stop=stop),self.assertRaises(flow.Stopped):
                with self.execute([search("first",2)],scratch=self.case.home/stop) as run:
                    for step in run:
                        if step.kind==stop:
                            break
                        if step.kind=="collect":
                            self.fake_collection(step)
                        elif step.kind=="findings":
                            self.describe(step)
                        else:
                            step.approve()
            self.assertEqual(len(run.receipts),int(stop=="receipt"))
            self.assertIsNone(run.handoff)
            with self.assertRaises(flow.Stopped):
                step.approve()

    def test_skill_hold_never_exposes_a_collector_action(self):
        with patch.object(flow.Shift,"open",autospec=True,
                          return_value={"compatibility":{"mode":"review"},
                                        "checkpoint_adapter":{"collector_matches":False}}):
            with self.assertRaises(flow.Stopped):
                with self.execute([search("first",2)]) as run:
                    for step in run:
                        self.fail(step.kind)
