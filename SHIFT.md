# One research shift

For one authorized writer with an indexed cards-v2 case. Start offline in STOP. Read [SECURITY.md](SECURITY.md), [AGENTS.md](AGENTS.md), local rules and the reviewed skill. Use the example directly for GWAR surname searches. [Other callers and sources](SHIFT-API.md) and [setup or recovery](AGENT-SETUP.md) are separate.

**First shift.** Use a new private READER path outside the case, `carry=None` and an ordered task list. For example, `tasks=[dict(id="T1",claim="C1",kind="reports",through=15), dict(id="T2",claim="C1",kind="reports",through=30)]` returns positions 1–15 then 16–30, subject to availability.

**Next shift.** Use a fresh shift ID, the same reader and folder, and `carry=handoff["carry"]`. For example, `tasks=[dict(id="T3",claim="C1",kind="reports",reuse=True), dict(id="T4",claim="C1",kind="reports",through=50)]` rechecks and returns the previous hits before requesting any more. Put reuse tasks first. Omit T4 for a local answer.

Each task gets a unique ID. Use one claim per collection (`reports`, `hospitals`, `awards`, `pows`), one exact surname, edition, period and set of people. Keep filtered searches separate. For work that cannot proceed use `dict(id="T5",claim="C2",blocked="Read the original first")`. Give the reason in your own words. An exhausted index cancels later extensions.

## Run once

Use trusted Python `-IB -X utf8` outside the case. Supply absolute paths, review functions and the assigned scope. Substitute `profile=PROFILE` for `workspace=CASE` as needed. NEW_EXPORT is a new external directory or None. Set registered=True only with permission to check registered materials. Use access="allowed" only for an authorized collection, None for local reuse or blocked tasks alone.

```python
import runpy
from pathlib import Path
api = runpy.run_path(str(Path(KIT) / "tools/index_shift.py"))
IndexShift = api["IndexShift"]
work = IndexShift(
    workspace=CASE, id=shift_id, reader="r1", author="writer", branch="P1",
    scratch=READER, previous=carry, export=NEW_EXPORT, tasks=tasks,
    people=["P1"], surname=surname, period="1914-1918", edition=edition,
    access=access, registered=registered)
with work:
    for step in work:
        k, d = step.kind, step.data
        if k == "collect":
            step.reply(collect(d["args"]))
        elif k == "findings":
            step.reply(interpret(d))
        elif k == "reuse":
            step.reply(explain_reuse(d))
        elif k in ("visit", "plan", "page", "record", "receipt", "close"):
            if review_and_save(k, d) is not True:
                raise RuntimeError("Review needed")
            step.approve()
        else:
            raise RuntimeError("Unexpected step")
save_private(work.handoff)
```

## Decisions

Each step has a read-only dict. Respond once to the exact data. Kit checks the process, doctor, files, index, revisions, all pages, saved intervals, receipts, copies, backup and export. Use those checks directly. Do not repeat them or open implementation files unless a discrepancy arises.

- **visit** — read context, changes, queue, material_status, pending_search_exports, previous if present. Check compatibility and restrictions. Stop on a hold.
- **plan** — check task, plan, people, repeat, local.gaps and registered. **page** — inspect evidence including subjects, support, against, search leads and scan holds. An unconfirmed CSV lead needs review. Approving the last page permits preparation of a fresh output or a verified copy.
- **collect** — only the operator runs the separately authorized skill collector. Pass args unchanged and return the actual exit code (0 complete, 3 limited). Kit never contacts a source.
- **findings** — read task, hits (new positions), file [name, SHA-256], reviewed, saved and total. **reuse** — read hits (prior positions) and parts (file, event, reviewed, reuse_sha256), cite the originals and return a nonempty reason. Deduplicate by (_index, _type, _id). Keep namesakes separate. Index results alone cannot prove absence or kinship.
- **interpret** returns a dict with goal, summary, next, a nonempty list of gaps and subjects_confirmed=True after checking the target. For unread originals include `questions=[dict(locator=shelf,range=frame,question=text)]` for human review. Otherwise omit questions or use `[]`. Kit supplies the event ID and time with offset.
- **Empty index** — when saved and total are both 0, `hits=[]` and `reviewed=None` in findings. On reuse, check `parts[0]["reviewed"] is None`. Explain the scope and remaining gaps. Submit no frame questions. Kit saves a partial result with unknown coverage. It can reuse that exact response without treating any page as read.
- **record** — inspect request.card, expected_revision and frames. On both record and receipt, frames is a list of frame summaries (status, questions count). It is empty if you submitted no questions. Only approval writes the proposal. **receipt** — save the full dict privately now. **close** — review tasks, task_gaps, queues, pending_search_exports and planned continuation before approval.

Keep handoff (carry, tasks, receipts, queues, state, export_sha256) privately. `reconcile_export` leaves CSV exchange pending. Keep the live CSV unchanged. On interruption preserve work.receipts and any `api["Stopped"]` exception's reply. Reconcile uncertain effects before continuing. Never retry confirmation.
