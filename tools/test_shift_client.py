"""The ready-to-use caller must preserve every human and transactional boundary."""
import io
import json
import os
from pathlib import Path
from unittest.mock import patch
import unittest

import shift_client as client
import test_shift
import test_shift_session


def reviewed(review):
    return [page["page_sha256"] for page in review["packet"]["pages"]]


class Client(test_shift.ShiftCase):
    index=test_shift_session.Stream.index
    note=test_shift_session.Stream.note
    snap=test_shift.Checkpoints.snap

    def setUp(self):
        super().setUp()
        self.cli("index","refresh","--initialize")
        self.card["branch"]="P1"
        self.scratch=self.home/"Черновики r1"
        self.opening=dict(branch="P1",reader="reader",author="writer",id="shift-1",scratch=self.scratch)
        self.identity=dict(source="gwar",query={"last_name":"Учебная"},entities=["chelovek_donesenie"])

    def criteria(self):
        return dict(people=["P1"],surname="Учебная",kind="reports",edition="v1",period="1900")

    def reviewed_index(self,s,first,last,saved,previous=None):
        p=s.index_plan("C1",**self.criteria(),first=first,last=last,access="allowed")
        self.assertEqual(p["previous"],first-1)
        self.assertEqual(p["previous_file"],previous)
        pages=p["pages"]
        self.assertEqual(p["plan"]["range"],f"{first}-{last}")
        self.assertIn("P1",[x for pg in pages for x in pg["evidence"]["subjects"]])
        target=s.index_target(p,seen=[pg["sha256"] for pg in pages],previous_file=previous)
        path=target["path"]
        self.assertEqual(target["args"],["search","--surname","Учебная","--kind","reports",
                                         "--max-records",str(last),"--out",str(path)])
        if previous:
            self.assertNotEqual(path.name,previous[0])
            self.assertEqual(test_shift.digest(path.read_bytes()),previous[1])
        else:
            self.assertFalse(path.exists())
        payload=self.snap(saved,5)
        payload["coverage"]["limit"]=last
        raw=test_shift.canonical(payload)
        path.write_bytes(raw)
        batch=s.index_rows(exit_code=0 if saved==5 else 3)
        self.assertEqual(batch["hits"],payload["hits"][first-1:])
        self.assertEqual(batch["reviewed"],f"{first}-{saved}")
        self.assertEqual((batch["saved"],batch["total"]),(saved,5))
        desc=self.note("ignored","ignored",ident=f"a{first}")
        del desc["file"],desc["reviewed"]
        draft=s.index_record(desc)
        self.assertEqual(draft["written"],False)
        self.assertEqual(draft["event"],f"a{first}")
        self.assertEqual(draft["checkpoint"]["next_offset"],saved)
        s.confirm(draft)
        self.assertEqual(s.last_receipt["reviewed"],batch["reviewed"])
        self.assertEqual(s.last_receipt["file"],[path.name,test_shift.digest(raw)])
        return s.last_receipt["file"]

    def test_short_extension_cannot_change_period(self):
        with self.assertRaisesRegex(client.Stopped,"review_index_history"):
            with client.Shift(workspace=self.work) as s:
                s.open(**self.opening)
                original=self.reviewed_index(s,1,2,2)
                scope=dict(self.criteria(),period="1901")
                p=s.index_plan("C1",**scope,first=3,last=4,access="allowed")
                s.index_target(p,seen=[pg["sha256"] for pg in p["pages"]],previous_file=original)
                self.fail("mixed periods allowed a working copy")
        self.assertFalse(list(self.scratch.glob("extension-*.json")))

    def test_short_flow_rechecks_reader_before_releasing_first_target(self):
        with self.assertRaises(client.Stopped):
            with client.Shift(profile=self.profile) as s:
                s.open(**self.opening)
                p=s.index_plan("C1",**self.criteria(),first=1,last=2,access="allowed")
                next(self.scratch.glob(".krk-scratch-*")).rename(self.scratch/"moved")
                s.index_target(p,seen=[x["sha256"] for x in p["pages"]])
                self.fail("stale collector arguments escaped")
        self.assertFalse(list(self.scratch.glob("*.json")))

    def test_range_rejects_filtered_search_for_general_question(self):
        with client.Shift(workspace=self.work) as s:
            s.open(**self.opening)
            filtered=dict(self.index()["plan"],filters="Officers only")
            review=s.prepare("C1",filtered,gwar={"access":"allowed"})
            original=self.scratch/"first.json"
            raw=test_shift.canonical(self.snap(2,5))
            original.write_bytes(raw)
            s.checkpoint(original.name,exit_code=3)
            note=self.note(test_shift.digest(raw),original.name)
            s.confirm(s.record(review,entry=note,seen=reviewed(review)))
            s.confirm(s.close([dict(id="Q1",reader="reader",claim="C1",events=["a1"],status="reported")]))
        with self.assertRaisesRegex(client.Stopped,"review_index_history"):
            with client.Shift(profile=self.profile) as follow:
                follow.open(**dict(self.opening,id="shift-2"),previous=s.carry)
                self.assertEqual(follow.saved_index("Учебная","chelovek_donesenie","v1")["data"]["next_offset"],2)
                follow.review_saved_range("C1",**self.criteria())
                self.fail("narrow review was reused as a broad one")

    def test_short_index_flow_and_receipts_across_three_visits(self):
        with client.Shift(workspace=self.work) as s:
            s.open(**self.opening)
            original=self.reviewed_index(s,1,2,2)
            copy=self.reviewed_index(s,3,4,4,original)
            t=dict(id="Q1",reader="reader",claim="C1",events=["a1","a3"],status="reported")
            s.confirm(s.close([t],strict=True))
        self.assertEqual(test_shift.digest((self.scratch/original[0]).read_bytes()),original[1])
        with client.Shift(profile=self.profile) as follow:
            follow.open(**dict(self.opening,id="shift-2"),previous=s.carry)
            used=follow.review_saved_range("C1",**self.criteria())
            self.assertEqual((used["next"],used["total"],used["saved"]),(5,5,4))
            self.assertEqual(used["file"],copy)
            self.assertEqual(used["hits"],self.snap(4,5)["hits"])
            self.assertEqual([x["file"] for x in used["parts"]],[original,copy])
            self.assertEqual([x["reviewed"] for x in used["parts"]],["1-2","3-4"])
            self.assertEqual(len(set(used["reuse"])),2)
            self.assertEqual(follow.receipts,[])
            latest=self.reviewed_index(follow,5,8,5,copy)
            reused=dict(t,id="Q2",status="reused",reason="Saved results",events=[],reuse=used["reuse"])
            end=follow.close([reused,dict(t,id="Q3",events=["a5"])],strict=True)
            self.assertEqual(end["handoff"]["tasks"][0]["matched"],["a1","a3"])
            follow.confirm(end)
        with client.Shift(workspace=self.work) as last:
            last.open(**dict(self.opening,id="shift-3"),previous=follow.carry)
            full=last.review_saved_range("C1",**self.criteria())
            self.assertIsNone(full["next"])
            self.assertEqual(full["file"],latest)
            self.assertEqual(len(full["reuse"]),3)
            last.confirm(last.close([dict(reused,id="Q4",reuse=full["reuse"])],strict=True))
            self.assertEqual(last.handoff["tasks"][0]["matched"],["a1","a3","a5"])
            self.assertEqual(last.handoff["pending_search_exports"],3)
            self.assertEqual(last.handoff["verified_ranges"],0)

    def test_short_flow_rejects_missing_page_before_creating_copy(self):
        carry=self.first()
        with self.assertRaisesRegex(client.Stopped,"review_all_pages"):
            with client.Shift(workspace=self.work) as s:
                s.open(**dict(self.opening,id="shift-2"),previous=carry)
                p=s.index_plan("C1",**self.criteria(),first=3,last=4,access="allowed")
                s.index_target(p,seen=[],previous_file=p["previous_file"])
        self.assertFalse(list(self.scratch.glob("extension-*.json")))

    def test_short_flow_requires_verified_source_before_copy(self):
        carry=self.first()
        with self.assertRaisesRegex(client.Stopped,"check_previous_file"):
            with client.Shift(workspace=self.work) as s:
                s.open(**dict(self.opening,id="shift-2"),previous=carry)
                p=s.index_plan("C1",**self.criteria(),first=3,last=4,access="allowed")
                s.index_target(p,seen=[x["sha256"] for x in p["pages"]],previous_file=["first.json","0"*64])
        self.assertFalse(list(self.scratch.glob("extension-*.json")))

    def test_range_rejects_another_claim_even_for_same_index(self):
        carry=self.first()
        with self.assertRaisesRegex(client.Stopped,"review_index_history"):
            with client.Shift(workspace=self.work) as s:
                s.open(**dict(self.opening,id="shift-2"),previous=carry)
                s.review_saved_range("C2",**self.criteria())

    def test_strict_handoff_refuses_unmatched_reuse(self):
        carry=self.first()
        with self.assertRaisesRegex(client.Stopped,"check_task_receipts"):
            with client.Shift(workspace=self.work) as s:
                s.open(**dict(self.opening,id="shift-2"),previous=carry)
                t=dict(id="Q2",reader="reader",claim="C1",events=[],reuse=["f"*64],
                       status="reused",reason="Earlier work")
                s.close([t],strict=True)
        self.assertIsNone(s.handoff)

    def test_receipt_bundle_and_original_queue_need_no_second_scan(self):
        with client.Shift(workspace=self.work) as s:
            initial=s.open(**self.opening)
            self.assertIsNone(s.handoff)
            self.assertEqual(s.receipts,[])
            self.assertIsNone(s.last_receipt)
            packet=s.prepare("C1",self.index()["plan"],gwar={"access":"allowed"})
            name="first.json"
            raw=test_shift.canonical(self.snap(2,5))
            (self.scratch/name).write_bytes(raw)
            batch=s.checkpoint(name,exit_code=3)
            entry=self.note(batch["file"][1],name)
            entry["questions"]=[dict(locator="Collection A",range="frame 7",question=q)
                                for q in ("Read unit","Check spelling")]
            draft=s.record(packet,entry=entry,seen=reviewed(packet))
            self.assertEqual(s.receipts,[])
            self.assertEqual(len(draft["frames"]),1)
            result=s.confirm(draft)
            first=s.last_receipt
            self.assertEqual(first,s.receipts[0])
            self.assertEqual(first["event"],"a1")
            self.assertEqual(first["claim"],"C1")
            self.assertEqual(first["plan"],self.index()["plan"])
            self.assertEqual(first["file"],[name,test_shift.digest(raw)])
            self.assertEqual(first["reviewed"],"1-2")
            self.assertEqual(first["receipt"],result["receipt"])
            self.assertEqual(first["revision"],result["revision"])
            self.assertEqual(first["frames"][0]["questions"],2)
            step=s.step
            first["receipt"].clear()
            result["receipt"].clear()
            draft["request"].clear()
            self.assertTrue(s.receipts[0]["receipt"])
            self.assertEqual(s.step,step)
            task=dict(id="Q1",reader="reader",claim="C1",events=["a1"],status="quota",reason="Limit")
            page=dict(term="demo",reader="reader",offset=1,continuation="0"*64)
            end=s.close([task],pages=[page],export=self.home/"export")
            self.assertIsNone(s.handoff)
            done=s.confirm(end)
            h=s.handoff
            self.assertEqual(h["carry"],s.carry)
            self.assertEqual(h["receipts"],s.receipts)
            self.assertEqual(h["state"],"reconcile_export")
            self.assertEqual(h["export_sha256"],s.export_sha256)
            self.assertEqual(h["tasks"][0]["gap"],task["reason"])
            self.assertEqual(h["pending_search_exports"],done["pending_search_exports"])
            self.assertEqual(h["queues"]["missing_originals"],1)
            self.assertEqual(h["pages"],[dict(page,state="restart")])
            self.assertEqual(h["checkpoints"][0]["next_offset"],2)
            self.assertFalse(h["checkpoints"][0]["verified_now"])
            self.assertFalse(h["coverage_complete"])
            self.assertEqual(h["since"],initial["revision"])
            self.assertNotIn("hits",json.dumps(h))
            self.assertNotIn(str(self.home),json.dumps(h))
            h["carry"].clear()
            h["receipts"].clear()
            self.assertTrue(s.carry and s.receipts)
            self.assertEqual(s.step,step+2)

    def test_reject_swapped_index_description_before_authorizing(self):
        with self.assertRaises(client.Stopped):
            with client.Shift(profile=self.profile) as s:
                s.open(**self.opening)
                packet=s.prepare("C1",self.index()["plan"],gwar={"access":"allowed"})
                name="first.json"
                (self.scratch/name).write_bytes(test_shift.canonical(self.snap(2,5)))
                data=s.checkpoint(name,exit_code=3)
                original=s._ask
                def swapped(*args,**kw):
                    v=original(*args,**kw)
                    card=v["request"]["card"]
                    card["searches"][0]["locator"]="chelovek_gospital"
                    v["receipt"]["card_sha256"]=client._digest(card)
                    v["receipt"]["request_sha256"]=client._digest(v["request"])
                    return v
                with patch.object(s,"_ask",swapped):
                    s.record(packet,seen=reviewed(packet),entry=self.note(data["file"][1],name))
                self.fail("caller accepted a record pointing at a different collection")
        self.assertEqual(self.report()["revision"],self.rev)

    def test_cannot_relabel_verified_empty_index_as_a_positive_total(self):
        with self.assertRaises(client.Stopped):
            with client.Shift(profile=self.profile) as s:
                s.open(**self.opening)
                packet=s.prepare("C1",self.index()["plan"],gwar={"access":"allowed"})
                name="empty.json"
                snap=self.snap(0,0)
                snap["coverage"]["limit"]=2
                (self.scratch/name).write_bytes(test_shift.canonical(snap))
                data=s.checkpoint(name,exit_code=0)
                self.assertIsNone(data["reviewed"])
                original=s._ask
                def swapped(*args,**kw):
                    v=original(*args,**kw)
                    v["checkpoint"]["total"]=1
                    return v
                with patch.object(s,"_ask",swapped):
                    s.record(packet,seen=reviewed(packet),entry=self.note(data["file"][1],name,interval=None))
                self.fail("caller accepted a different total")
        self.assertEqual(self.report()["revision"],self.rev)

    def test_close_rejects_replaced_event_before_returning_preview(self):
        with self.assertRaises(client.Stopped):
            with client.Shift(workspace=self.work) as s:
                s.open(**self.opening)
                packet=s.prepare("C1",self.index()["plan"],gwar={"access":"allowed"})
                name="first.json"
                (self.scratch/name).write_bytes(test_shift.canonical(self.snap(2,5)))
                data=s.checkpoint(name,exit_code=3)
                proposal=s.record(packet,seen=reviewed(packet),entry=self.note(data["file"][1],name))
                s.confirm(proposal)
                original=s._ask
                def swapped(*args,**kw):
                    preview=original(*args,**kw)
                    preview["handoff"]["events"][0]["reviewed"]="5-10"
                    return preview
                with patch.object(s,"_ask",swapped):
                    s.close([dict(id="Q1",reader="reader",claim="C1",events=["a1"],status="reported")])
                self.fail("a changed range must not reach approval")
        self.assertIsNone(s.carry)
        self.assertIsNone(s.handoff)
        self.assertEqual(s.receipts[0]["event"],"a1")

    def test_explicit_record_export_and_resumed_extension(self):
        task=dict(id="Q1",reader="reader",claim="C1",events=["a1"],status="reported")
        saved=test_shift.canonical(self.snap(2,5))
        export=self.home/"separate"
        with client.Shift(workspace=self.work) as s:
            initial=s.open(**self.opening,since=0)
            self.assertTrue(initial["references_valid"])
            self.assertFalse(initial["deltas"][-1]["incomplete"])
            review=s.prepare("C1",self.index()["plan"],gwar={"access":"allowed"})
            original=self.scratch/"first.json"
            original.write_bytes(saved)
            data=s.checkpoint(original.name,exit_code=3)
            self.assertEqual(data["data"]["hits"][0]["_type"],"report")
            self.assertEqual(data["file"],[original.name,test_shift.digest(saved)])
            self.assertEqual(data["reviewed"],"1-2")
            entry=self.note(data["file"][1],original.name)
            preview=s.record(review,seen=reviewed(review),entry=entry)
            self.assertFalse(preview["written"])
            self.assertEqual(self.report()["revision"],self.rev)
            written=s.confirm(preview)
            self.assertTrue(written["backup"]["verified"])
            self.rev=written["revision"]
            end=s.close([task],export=export)
            self.assertFalse(export.exists())
            final=s.confirm(end)
            self.assertEqual(final["state"],"reconcile_export")
            self.assertEqual(final["code"],2)
            self.assertEqual(s.export_sha256,written["export_sha256"])
            self.assertEqual(test_shift.digest((export/"search-log.csv").read_bytes()),written["export_sha256"])
            carry=json.loads(json.dumps(s.carry))
        with client.Shift(profile=self.profile) as s:
            start=s.open(**dict(self.opening,id="shift-2"),previous=carry)
            self.assertEqual(start["project_open_code"],2)
            previous=start["previous"]["events"][0]["reuse_sha256"]
            saved_review=s.saved_index("Учебная","chelovek_donesenie","v1")
            self.assertEqual(saved_review["file"],[original.name,test_shift.digest(saved)])
            self.assertEqual(saved_review["data"]["hits"],self.snap(2,5)["hits"])
            self.assertEqual(start["previous"]["checkpoints"][0]["verified_now"],False)
            review=s.prepare("C1",self.index(3,10)["plan"],gwar={"access":"allowed"})
            self.assertEqual(review["state"],"extend")
            cp=s.confirm(review)["checkpoint"]
            copy=self.scratch/cp["copy"]
            self.assertEqual(copy.read_bytes(),saved)
            extra=self.snap(5,5)
            extra["coverage"]["limit"]=10
            copy.write_bytes(test_shift.canonical(extra))
            result=s.checkpoint(copy.name,exit_code=0)
            self.assertEqual(result["reviewed"],"3-5")
            entry=self.note(result["file"][1],copy.name,"a2",result["reviewed"])
            proposal=s.record(review,entry=entry,seen=reviewed(review))
            self.assertEqual(s.confirm(proposal)["event"],"a2")
            reuse=dict(task,id="local",events=[],reuse=[previous],status="reused",reason="Same source")
            finish=s.close([reuse,dict(task,id="extend",events=["a2"])])
            self.assertEqual(s.confirm(finish)["pending_search_exports"],2)
            saved_carry=s.carry
        self.assertEqual(original.read_bytes(),saved)
        with client.Shift(workspace=self.work) as s:
            third=s.open(**dict(self.opening,id="shift-3"),previous=saved_carry)
            saved_review=s.saved_index("Учебная","chelovek_donesenie","v1")
            self.assertEqual(len(saved_review["data"]["hits"]),5)
            self.assertTrue(saved_review["data"]["coverage"]["complete"])
            prior=third["previous"]["events"][0]["reuse_sha256"]
            end=s.close([dict(reuse,reuse=[prior])],export=self.home/"third")
            s.confirm(end)
            self.assertEqual(s.export_sha256,test_shift.digest((self.home/"third/search-log.csv").read_bytes()))

    def two_indexes(self,n=2):
        keys=[]
        with client.Shift(profile=self.profile) as s:
            s.open(**self.opening)
            tasks=[]
            for i,locator in enumerate(("chelovek_donesenie","chelovek_gospital"),1):
                keys.append(("Учебная",locator,"v1"))
                self.identity["entities"]=[locator]
                plan=dict(self.index(1,n)["plan"],locator=locator)
                p=s.prepare("C1",plan,gwar={"access":"allowed"})
                name=f"part-{i}.json"
                (self.scratch/name).write_bytes(test_shift.canonical(self.snap(n,n+1)))
                data=s.checkpoint(name,exit_code=3)
                note=self.note(data["file"][1],name,f"a{i}",f"1-{n}")
                s.confirm(s.record(p,entry=note,seen=reviewed(p)))
                tasks.append(dict(id=f"Q{i}",reader="reader",claim="C1",events=[f"a{i}"],status="reported"))
            s.confirm(s.close(tasks))
        return keys,s.carry

    def test_batch_reads_independent_indexes_once_and_preserves_input_order(self):
        keys,carry=self.two_indexes()
        with client.Shift(workspace=self.work) as s:
            opened=s.open(**dict(self.opening,id="shift-2"),previous=carry)
            before=s.step
            saved=s.saved_indexes(keys[::-1])
            # One inspection plus one live guard after decoding all files.
            self.assertEqual(s.step,before+2)
            self.assertEqual([x["file"][0] for x in saved],["part-2.json","part-1.json"])
            self.assertEqual(saved,[s.saved_index(*key) for key in keys[::-1]])
            self.assertEqual(s.step,before+6)
            self.assertEqual(s.receipts,[])
            refs=[e["reuse_sha256"] for e in opened["previous"]["events"]]
            task=dict(id="Q3",reader="reader",claim="C1",events=[],reuse=refs,status="reused",reason="Saved")
            s.confirm(s.close([task]))
            self.assertEqual(s.handoff["tasks"][0]["receipt_state"],"reused")

    def test_batch_discards_all_hits_if_first_file_changes_while_loading_second(self):
        keys,carry=self.two_indexes()
        with self.assertRaisesRegex(client.Stopped,"checkpoint_changed"):
            with client.Shift(workspace=self.work) as s:
                s.open(**dict(self.opening,id="shift-2"),previous=carry)
                read=client._reader_file
                def change(folder,stamp,name,**opts):
                    data=read(folder,stamp,name,**opts)
                    if name=="part-2.json" and not opts.get("digest_only"):
                        (self.scratch/"part-1.json").write_bytes(data)
                    return data
                with patch.object(client,"_reader_file",change):
                    s.saved_indexes(keys)
                self.fail("do not yield a stale earlier item")
        self.assertIsNone(s.carry)

    def _batch_changed(self,alter):
        keys,carry=self.two_indexes()
        with self.assertRaises(client.Stopped) as caught:
            with client.Shift(profile=self.profile) as s:
                s.open(**dict(self.opening,id="shift-2"),previous=carry)
                read=client._reader_file
                changed=[]
                def change(folder,stamp,name,**opts):
                    data=read(folder,stamp,name,**opts)
                    if not changed and name=="part-1.json":
                        changed.append(name)
                        alter()
                    return data
                with patch.object(client,"_reader_file",change):
                    s.saved_indexes(keys)
                self.fail("the old selector no longer authorizes this batch")
        self.assertEqual(changed,["part-1.json"])
        self.assertEqual(caught.exception.reply["state"],"stopped")
        self.assertIsNone(s.carry)

    def test_batch_rejects_live_claim_drift_during_decoding(self):
        def alter():
            path=self.work/"registers/claims-register.csv"
            initial=path.read_bytes()
            revised=initial.replace(b"C1,P1;P2,",b"C1,P2,")
            self.assertNotEqual(initial,revised)
            path.write_bytes(revised)
        self._batch_changed(alter)

    def test_batch_checks_live_profile_after_reading(self):
        self._batch_changed(lambda:self.profile.write_text("{}"))

    def test_batch_checks_reader_receipt_after_reading(self):
        def move():
            marker,=self.scratch.glob(".krk-scratch-*")
            marker.rename(self.scratch/"moved")
        self._batch_changed(move)

    def first(self):
        with client.Shift(profile=self.profile) as s:
            s.open(**self.opening)
            review=s.prepare("C1",self.index()["plan"],gwar={"access":"allowed"})
            original=self.scratch/"first.json"
            raw=test_shift.canonical(self.snap(2,5))
            original.write_bytes(raw)
            s.checkpoint(original.name,exit_code=3)
            note=self.note(test_shift.digest(raw),original.name)
            s.confirm(s.record(review,entry=note,seen=reviewed(review)))
            s.confirm(s.close([dict(id="Q1",reader="reader",claim="C1",events=["a1"],status="reported")]))
            return s.carry

    def test_completed_reuse_checks_export_even_without_any_new_events(self):
        carry=self.first()
        target=self.home/"tampered"
        with self.assertRaises(client.Stopped) as caught:
            with client.Shift(workspace=self.work) as s:
                start=s.open(**dict(self.opening,id="shift-2"),previous=carry)
                ref=start["previous"]["events"][0]["reuse_sha256"]
                task=dict(id="Q2",reader="reader",claim="C1",events=[],reuse=[ref],
                          status="reused",reason="Prior source")
                plan=s.close([task],export=target)
                finish=s._finish
                def swap(expected):
                    finish(expected)
                    (target/"search-log.csv").write_bytes(b"changed")
                with patch.object(s,"_finish",swap):
                    s.confirm(plan)
        self.assertTrue(caught.exception.reply["export_created"] and caught.exception.reply["recheck_export"])
        self.assertIsNone(s.carry)

    def test_saved_index_checks_the_current_reader(self):
        carry=self.first()
        with self.assertRaises(client.Stopped) as caught:
            with client.Shift(profile=self.profile) as s:
                start=s.open(**dict(self.opening,id="shift-2"),previous=carry)
                marker,=self.scratch.glob(".krk-scratch-*")
                marker.rename(self.scratch/"moved")
                s.saved_index("Учебная","chelovek_donesenie","v1")
        self.assertEqual(caught.exception.reply["state"],"stopped")

    def test_read_checks_the_profile_before_returning_hits(self):
        with self.assertRaises(client.Stopped) as caught:
            with client.Shift(profile=self.profile) as s:
                s.open(**self.opening)
                s.prepare("C1",self.index()["plan"],gwar={"access":"allowed"})
                (self.scratch/"a.json").write_bytes(test_shift.canonical(self.snap(2,5)))
                self.profile.write_text("{}")
                s.checkpoint("a.json",exit_code=3)
        self.assertEqual(caught.exception.reply["state"],"stopped")

    def swapped_checkpoint(self,*,before_inspection=False,empty=False):
        with self.assertRaisesRegex(client.Stopped,"checkpoint_changed"):
            with client.Shift(profile=self.profile) as s:
                s.open(**self.opening)
                packet=s.prepare("C1",self.index()["plan"],gwar={"access":"allowed"})
                name="input.json"
                path=self.scratch/name
                snapshot=self.snap(0,0) if empty else self.snap(2,5)
                snapshot["coverage"]["limit"]=2
                raw=test_shift.canonical(snapshot)
                path.write_bytes(raw)
                def replace():
                    replacement=self.scratch/"second.json"
                    replacement.write_bytes(raw)
                    os.replace(replacement,path)
                ask=s._ask
                def before(*args,**kwargs):
                    if before_inspection and args[0]=="inspect_index":
                        replace()
                    return ask(*args,**kwargs)
                with patch.object(s,"_ask",before):
                    observed=s.checkpoint(name,exit_code=0 if empty else 3)
                if before_inspection:
                    self.fail("checkpoint changed while the client passed it to the writer")
                replace()
                entry=self.note(observed["file"][1],name,interval=observed["reviewed"])
                s.record(packet,seen=reviewed(packet),entry=entry)
                self.fail("the writer accepted a replacement after inspection")
        self.assertEqual(self.report()["revision"],self.rev)

    def test_same_bytes_replacement_between_read_and_inspect(self):
        self.swapped_checkpoint(before_inspection=True)

    def test_same_bytes_replacement_after_empty_findings(self):
        self.swapped_checkpoint(empty=True)

    def test_checkpoint_rejects_replaced_start_before_interpretation(self):
        carry=self.first()
        with self.assertRaises(client.Stopped) as err:
            with client.Shift(workspace=self.work) as s:
                s.open(**dict(self.opening,id="shift-2"),previous=carry)
                p=s.prepare("C1",self.index(3,5)["plan"],gwar={"access":"allowed"})
                name=s.confirm(p)["checkpoint"]["copy"]
                data=self.snap(5,5)
                data["started_at"]="2000-01-02T03:04:05+03:00"
                (self.scratch/name).write_bytes(test_shift.canonical(data))
                s.checkpoint(name,exit_code=0)
        self.assertEqual(err.exception.reply["error"],"checkpoint_prefix_changed")


    def test_mutated_proposals_cannot_confirm_and_eof_never_writes(self):
        with self.assertRaisesRegex(client.Stopped,"review_exact_preview"):
            with client.Shift(profile=self.profile) as s:
                s.open(**self.opening)
                p=s.prepare("C1",self.plan)
                proposal=s.record(p,seen=reviewed(p),request=self.request)
                proposal["request"]["card"]["summary"]="another meaning"
                s.confirm(proposal)
        self.assertEqual(self.report()["revision"],self.rev)

    def test_no_implicit_acknowledgement(self):
        with self.assertRaisesRegex(client.Stopped,"review_all_pages"):
            with client.Shift(workspace=self.work) as s:
                s.open(**self.opening)
                p=s.prepare("C1",self.plan)
                s.record(p,seen=[],request=self.request)
        self.assertEqual(self.report()["revision"],self.rev)

    def test_bad_predecessor_cannot_be_read_as_a_saved_checkpoint(self):
        with client.Shift(workspace=self.work) as s:
            s.open(**self.opening)
            review=s.prepare("C1",self.index()["plan"],gwar={"access":"allowed"})
            original=self.scratch/"original.json"
            raw=test_shift.canonical(self.snap(2,5))
            original.write_bytes(raw)
            s.checkpoint(original.name,exit_code=3)
            note=self.note(test_shift.digest(raw),original.name)
            s.confirm(s.record(review,entry=note,seen=reviewed(review)))
            s.confirm(s.close([dict(id="Q1",reader="reader",claim="C1",events=["a1"],status="reported")]))
            carry=s.carry
        with self.assertRaises(client.Stopped):
            with client.Shift(workspace=self.work) as s:
                s.open(**dict(self.opening,id="shift-2"),previous=carry)
                guard=original.stat()
                altered=raw.replace(b'"_id":"0"',b'"_id":"7"')
                self.assertNotEqual(altered,raw)
                original.write_bytes(altered)
                os.utime(original,ns=(guard.st_atime_ns,guard.st_mtime_ns))
                s.saved_index("Учебная","chelovek_donesenie","v1")

    def test_collector_exit_and_exact_reviewed_bytes(self):
        for name,mode in [("wrong-exit","exit"),("wrong-file","file")]:
            reason="check_collector_exit" if mode=="exit" else "check_reviewed_file"
            with self.subTest(mode=mode),self.assertRaisesRegex(client.Stopped,reason):
                with client.Shift(workspace=self.work) as s:
                    folder=self.home/name
                    s.open(**dict(self.opening,id=name,scratch=folder))
                    packet=s.prepare("C1",self.index()["plan"],gwar={"access":"allowed"})
                    raw=test_shift.canonical(self.snap(2,5))
                    (folder/"a.json").write_bytes(raw)
                    s.checkpoint("a.json",exit_code=0 if mode=="exit" else 3)
                    self.assertEqual(mode,"file")
                    (folder/"b.json").write_bytes(raw)
                    s.record(packet,seen=reviewed(packet),entry=self.note(test_shift.digest(raw),"b.json"))
            self.assertEqual(self.report()["revision"],self.rev)

    def test_unavailable_source_stops_before_record(self):
        with self.assertRaisesRegex(client.Stopped,"checkpoint_query_changed"):
            with client.Shift(workspace=self.work) as s:
                s.open(**self.opening)
                s.prepare("C1",self.index()["plan"],gwar={"access":"allowed"})
                data=self.snap(2,5)
                data["entities"]=["chelovek_gospital"]
                (self.scratch/"edited.json").write_bytes(test_shift.canonical(data))
                s.checkpoint("edited.json",exit_code=3)
        self.assertEqual(self.report()["revision"],self.rev)


class Protocol(unittest.TestCase):
    def test_saved_budget_checks_size_before_parsing_another_file(self):
        from types import SimpleNamespace
        import checkpoints,shift
        from hashlib import sha256
        identity=dict(source="gwar",query=dict(last_name="Фамилия"),entities=["chelovek_donesenie"])
        pin=lambda raw:sha256(raw).hexdigest()
        fp=pin(shift.encode(identity).encode())
        owner=dict(schema=1,reader="r",scratch="a"*64,edition="v1",fingerprint=fp,adapter="gwar-v1")
        prior=dict(owner,name="file.json",sha256="b"*64)
        remaining=[]
        def read(name,digest,*,limit=128*1024*1024):
            remaining.append(limit)
            raise shift.Refused("split_saved_queries")
        r=SimpleNamespace(sha=pin)
        v=SimpleNamespace(r=r,a=SimpleNamespace(reader="r",receipt="a"*64,edition="v1",apply=None),
                          report={},db=None,scratch=SimpleNamespace(read=read),remaining_index_bytes=83)
        with patch.object(shift,"current",return_value=(1,prior)), patch.object(checkpoints,"parse") as parse:
            with self.assertRaisesRegex(shift.Refused,"split_saved_queries"):
                checkpoints.review(v,shift,identity,saved_only=True)
            parse.assert_not_called()
        self.assertEqual(remaining,[83])

    def test_mismatched_reading_group_or_count_cannot_reach_confirmation(self):
        entry=dict(id="a1",timestamp="2026-03-01T04:00:00Z",gaps=["scan"],file=["a.json","d"*64],
                   summary="Check",next="Read",goal="Verify",
                   questions=[dict(locator="A",range="frame 7",question=q) for q in ["read","date","read"]])
        plan=dict(people=["P1"],locator="chelovek_donesenie")
        event=dict(plan,link="confirmed",evidence=[],gaps=entry["gaps"],timestamp=entry["timestamp"])
        text=entry["summary"]+" | A frame 7 read | A frame 7 date | A frame 7 read"
        card=dict(searches=[event],people=plan["people"],status="unverified",summary=text,next="Read",
                  source=" SHA-256 ".join(entry["file"]))
        body=dict(card=card,artifact_ids=[],blocker="",research_goal="Verify",language_locale="ru")
        key="@krk-shift-frame-"+test_shift.digest(test_shift.canonical(dict(resource="gwar",locator="A",range="frame 7")))
        frame=dict(frame=key,status="needs_original",questions=2)
        for change in (dict(frame="@krk-shift-frame-"+"f"*64),dict(questions=1),dict(questions=True)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                client._check_description(dict(request=body,frames=[dict(frame,**change)]),plan,entry)
        for n in (2,4):  # A previous shift can already have questions about this frame.
            client._check_description(dict(request=body,frames=[dict(frame,questions=n)]),plan,entry)

    def test_missing_ambiguous_or_false_acknowledgement(self):
        reply=dict(schema=1,step=1,code=0,revision=3,state="open",
                   network_authorized=False,kinship_verified=False,coverage_complete=False)
        line=json.dumps(reply).encode()
        for raw in [b"",line,line[:-1]+b',"code":0}\n',b"{}\n",b"[]\n",b"NaN\n",b"\xff\n",
                    *(json.dumps(dict(reply,**change)).encode()+b"\n" for change in
                        [dict(schema=True),dict(written=True),dict(step=2),dict(network_authorized=True),
                         dict(coverage_complete=True),dict(state="closed"),dict(kinship_verified=True)])]:
            with self.subTest(raw=raw),patch.object(client.subprocess,"Popen") as popen:
                child=popen.return_value
                child.stdin=io.BytesIO()
                child.stdout=io.BytesIO(raw)
                child.wait.return_value=2
                with self.assertRaises(client.Stopped):
                    with client.Shift(workspace=Path.cwd()) as shift:
                        shift.open(branch="P1",reader="r",author="a",id="v",scratch=Path.cwd()/"untouched")
                child.wait.assert_called()
                self.assertTrue(child.stdin.closed and child.stdout.closed)

    def test_failed_confirm_never_reports_preview_as_the_outcome(self):
        for state in ("review_record","review_close","extend"):
            for raw in (b"",b"{bad}\n",b'{"written":false}\n',b"null\n"):
                with self.subTest(state=state,raw=raw),patch.object(client.subprocess,"Popen") as popen:
                    child=popen.return_value
                    child.stdin=io.BytesIO()
                    child.stdout=io.BytesIO(raw)
                    child.wait.return_value=2
                    with self.assertRaises(client.Stopped) as caught:
                        with client.Shift(workspace=Path.cwd()) as shift:
                            prior=dict(state=state,plan_sha256="a"*64,expected_revision=5,
                                       written=False,event="m1")
                            shift.revision=2
                            shift.last=prior
                            shift.confirm(shift._preview(prior))
                    reply=caught.exception.reply
                    self.assertEqual(reply["state"],"outcome_unknown")
                    self.assertEqual(reply["revision_before"],2)
                    self.assertNotIn("written",reply)
                    self.assertFalse(reply["retry"])
                    self.assertTrue(reply["reconcile_required"])
                    if state=="review_record":
                        self.assertEqual((reply["event"],reply["expected_revision"]),("m1",5))

    def test_partial_or_negative_confirmation_preserves_only_known_effects(self):
        def stop(state,body):
            reply=dict(schema=1,step=1,code=0,revision=5,state="recorded",
                       kinship_verified=False,network_authorized=False,coverage_complete=False)
            reply.update(body)
            with patch.object(client.subprocess,"Popen") as popen:
                child=popen.return_value
                child.stdin=io.BytesIO()
                child.stdout=io.BytesIO(json.dumps(reply).encode()+b"\n")
                child.wait.return_value=7
                with self.assertRaises(client.Stopped) as caught:
                    with client.Shift(workspace=Path.cwd()) as shift:
                        shift._export=True
                        prior=dict(state=state,plan_sha256="b"*64,handoff_sha256="a"*64,pending_search_exports=2)
                        if state=="review_record":
                            prior.update(expected_revision=5,event="e",written=False)
                        shift.revision=2 if state=="review_record" else 5
                        shift.last=prior
                        shift.confirm(shift._preview(prior))
                self.assertIsNone(shift.carry)
                return caught.exception.reply
        denied=stop("review_record",dict(written=False))
        self.assertNotIn("written",denied)
        self.assertEqual(denied["state"],"outcome_unknown")
        partial=stop("review_record",dict(written=True))
        self.assertTrue(partial["written"] and partial["reconcile_required"])
        self.assertFalse(partial["retry"])
        actual=stop("review_record",dict(state="stopped",code=2,written=True,error="after_backup"))
        self.assertTrue(actual["written"])
        self.assertEqual(actual["error"],"after_backup")
        result=stop("review_close",dict(state="reconcile_export",code=2,closed=False,
                     handoff_sha256="a"*64,pending_search_exports=2,backup_verified=True,
                     index_verified=True,export_created=True,backup_sha256="b"*64,
                     resume=dict(receipt_sha256="c"*64,backup_sha256="b"*64,backup_name="backup")))
        self.assertTrue(result["recheck_export"] and result["export_created"])
        self.assertFalse(result["retry"])

    def test_page_sequence_and_full_evidence_digest(self):
        revision=4
        seal="b"*64
        parts=[dict(subjects=["P1"]),dict(subjects=["P2"])]
        local=dict(revision=revision,kinship_verified=False,claim_id="C1",counts=dict(subjects=2),
                   evidence_sha256=client._digest(dict(subjects=["P1","P2"]),compact=False))
        pages=[dict(local_evidence=data,page=i,pages=2,revision=revision,review_sha256=seal,
                    page_sha256=client._digest([seal,i,client._digest(data,compact=False)]),
                    network_authorized=False,repeat_check=dict(decision="new"))
               for i,data in enumerate(parts,1)]
        pkt=dict(local_evidence=local,pages=pages,review_sha256=seal,revision=revision,claim="C1")
        client._pages(pkt)
        for incomplete in ([],pages[1:],list(reversed(pages)),[pages[0]]*2,
                           [pages[0],dict(pages[1],page_sha256="b"*64)]):
            with self.assertRaises(ValueError):
                client._pages(dict(pkt,pages=incomplete))
        with self.assertRaises(ValueError):
            client._pages(dict(pkt,local_evidence=dict(local,evidence_sha256="a"*64)))

    def test_one_explicit_selector(self):
        for args in [{},{"workspace":Path.cwd(),"profile":Path.cwd()}]:
            with self.assertRaises(ValueError):
                client.Shift(**args)
