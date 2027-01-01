# Shift API for custom callers

Use this page for one authorized writer with an indexed cards-v2 case. Start offline in STOP. Read [SECURITY.md](SECURITY.md), [AGENTS.md](AGENTS.md), local rules and the reviewed skill. Use the public fields below directly. There is no need to read implementation files or run separate checks for this workflow.

For the guided GWAR workflow use [IndexShift](SHIFT.md). The lower-level calls below let an operator manage each interval and confirmation directly. To include registered material with permission, pass `registered=True` to both `Shift` and `index_plan`.

## A saved surname search

From trusted code outside the case, run Python `-IB -X utf8`. Supply absolute paths, authorized intervals and the review functions. Each review must inspect its input and stop on discrepancies. The collector runs separately under the operator's permissions. Kit never contacts a source.

```python
import runpy
from pathlib import Path
api = runpy.run_path(str(Path(KIT) / "tools/shift_client.py"))
Shift, Stopped = api["Shift"], api["Stopped"]
scope = dict(people=["P1"], surname=surname, kind="reports",
             period="1914-1918", edition=edition)
tasks, events, previous_file = [], [], None

with Shift(workspace=CASE) as s:
    visit = s.open(id=shift_id, author="writer", reader="r1", branch="P1",
                   scratch=READER, previous=carry)
    review_visit(visit)
    if resume_reports:
        old = s.review_saved_range("C1", **scope)
        review_saved(old)
        previous_file = old["file"]
        if old["next"] is None:
            intervals = []
        tasks.append(dict(id="prior", reader="r1", claim="C1", events=[],
                          status="reused", reason=why, reuse=old["reuse"]))

    for first, last in intervals:
        p = s.index_plan("C1", **scope, first=first, last=last, access="allowed")
        review_scope(p)
        seen = []
        for page in p["pages"]:
            review_page(page["evidence"])
            seen.append(page["sha256"])
        target = s.index_target(p, seen=seen, previous_file=previous_file)
        code = collect(target["args"])
        batch = s.index_rows(exit_code=code)
        draft = s.index_record(describe(batch))
        review_record(draft)
        s.confirm(draft)
        receipt = s.last_receipt
        save_receipt(receipt)
        previous_file = receipt["file"]
        events.append(receipt["event"])
        if receipt["saved"] == receipt["total"]:
            break

    if events:
        tasks.append(dict(id="new", reader="r1", claim="C1", events=events,
                          status="reported"))
    end = s.close(tasks, export=NEW_EXPORT, strict=True)
    review_handoff(end["handoff"])
    s.confirm(end)
save_private(s.handoff)
```

**First visit.** Use a new private READER folder outside cases, `carry=None`, `resume_reports=False` and e.g. `intervals=[(1,15),(16,30)]`. Use `Shift(profile=PROFILE)` for a private profile. One CLI process checks doctor, live documents, references, index, revisions, scratch and receipts. Check `visit["compatibility"]["mode"]` (compatible, or reviewed data_compatible), `checkpoint_adapter.collector_matches` before using the skill collector, `material_status.complete`, revision, context (text), deltas[].rows[], queue (pending, original_requests, better_copy, inspect_changed), pending_search_exports.

**Next visit.** New shift ID, same reader, folder and `carry=handoff["carry"]`. Check visit.previous, pending exports and unfinished tasks. For the same question use `resume_reports=True`. Kit checks every file, prefix, interval, scope and receipt. Read old.hits and old.parts[] (file, event, reviewed, reuse_sha256). Cite the relevant files. Use all returned reuse references for the full range. old.next is the next unsaved position or None if exhausted. For reuse alone use an empty intervals list. Continue with the same claim, people, period and edition. A filtered search cannot settle a broader question. For a different collection start at 1 with previous_file=None.

## Review checklist

Replies are dicts. Dots below stand for nested keys. Keep the underlying files privately.

- **Scope.** Check p.plan, p.repeat, p.local.gaps, p.people in requested order. Each person has candidates[] (id, name), claims[] (claim_id, status), searches[] (id, coverage, reviewed when present), logs[] (id, result), records, unconfirmed and gaps. Pages contain subjects (IDs), support and against (artifact_id, locator, group), confirmed_searches and unconfirmed_searches (id), scan_holds. CSV leads may be unconfirmed even with a person ID. Review their content and scope before deciding. Never skip a hold.
- **Collection.** Review p.previous (count), p.total (None initially), p.limit and p.previous_file. Calling index_target explicitly approves only the reviewed copy or new path. The copy hash is available only after approval. Kit checks all page hashes and verifies the copy against the previous [basename, SHA-256]. The fields copy and copy_sha256 belong only to the raw confirmed extension. Use target.path in the reader folder. Pass target.args unchanged to the authorized GWAR collector. Supported kinds are reports, hospitals, awards and pows. Pass its actual exit code (0 complete, 3 limited). Never overwrite the original.
- **Findings.** batch.hits contains just the new positions. For a requested 31–50 ending at 35, batch.reviewed is "31-35" and batch.saved equals batch.total (35). Read the relevant originals. Deduplicate by (_index, _type, _id). Keep namesakes separate. Have describe return a description dict with unique id, ISO timestamp with offset, goal, summary, next, nonempty gaps list and subjects_confirmed=True after checking the target. For unread originals include `questions=[dict(locator=shelf, range=frame, question=text)]`. Require human reading of unclear scans. Never infer absence or kinship from the index.
- **Empty index.** A verified zero total gives `hits=[]`, `reviewed=None` and no next interval. Describe the query and remaining gaps. Omit questions. Keep the receipt and file. A partial event with unknown coverage can document this result without claiming absence. During reuse, the single part has `reviewed=None`. An early empty page with a positive total still stops the shift.
- **Record.** Review draft.request.card.searches[0], expected_revision and optional frames[] (status needs_original, questions count). Only confirm writes. The caller verifies the exact proposal, file, actual interval, receipt and backup. Save each receipt privately with event, file, plan, reviewed, saved, total, gaps and revision.
- **Close.** Assign each new event once. Use separate task IDs with the correct claim and reader. Use partial, quota, blocked or interrupted with a reason for gaps. Strict mode checks matching receipts including multiple reused events. Inspect tasks[] (receipt_state, matched, gap), queues.missing_originals, pages and pending_search_exports. Omit export or choose a new external directory. After verified exit save s.handoff with carry, receipts, tasks, queues, checkpoints, pages, state and export_sha256. Code 0 means closed. Code 2 with reconcile_export leaves CSV exchange pending. Keep the live CSV unchanged.

Catch Stopped outside the context. Preserve exc.reply, last receipts and file effects privately. Never retry confirmation. Reconcile outcome_unknown and follow [recovery procedures](AGENT-SETUP.md). End in STOP.

## Other callers

For exact file access without asserting the earlier review scope use `s.saved_index(surname, locator, edition)` or `s.saved_indexes([(surname, locator, edition), ...])` immediately after resuming. Each result contains data and file. Limit groups to 32 files and 128 MiB. For a longer chain retain all originals and review the earlier receipts separately.

For other sources use `s.prepare(claim, plan)`, review all packet.pages and call `s.record(preview, seen=hashes, request=event_request)` with the [full request](AGENT-SETUP.md). Registered materials require permission and registered=True on both Shift and prepare.

For non-Python clients use `toolkit.py --workspace CASE shift --jsonl`. Send one UTF-8 object per line up to 4 MiB. Require schema 1, consecutive steps, a constant revision except after verified writes, and network_authorized, coverage_complete and kinship_verified all false. Read all delta pages. Confirm only a reviewed plan_sha256. Check exit and stop on any inconsistency. See the [reference caller](tools/shift_client.py) for the full wire protocol.
