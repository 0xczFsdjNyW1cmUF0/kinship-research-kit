# One research shift

Use this protocol for one authorized coordinator on an existing, indexed cards-v2 case. Read [SECURITY.md](SECURITY.md), [AGENTS.md](AGENTS.md), the reviewed skill and local restrictions first. Stay offline in STOP. Nothing here authorizes source access. Never execute case code or upload private output.

**One process per shift.** Use this page as the command and reply reference. Kit runs doctor with self-test, project open, live status, case references, context, delta, person and repeat checks, preparation, recording, backup, index checks and handoff. No separate calls or reimplementation of these checks are needed. You still review the evidence, scope, every proposal and the results.

## Open

Use a trusted caller outside the case. KIT is the absolute path to `toolkit.py`. Use `--profile` instead of `--workspace` for a profile. No command strings or collector scripts enter the session.

```python
import json, subprocess, sys
p = subprocess.Popen([sys.executable, "-IB", "-X", "utf8", KIT, "--workspace", CASE,
                      "shift", "--jsonl"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                     text=True, encoding="utf-8")
step = 0

class ShiftStopped(RuntimeError):
    def __init__(self, reply):
        super().__init__(reply.get("error", "incomplete"))
        self.reply = reply  # inspect privately, never upload or retry

def ask(op, **fields):
    global step
    p.stdin.write(json.dumps(dict(op=op, **fields), allow_nan=False) + "\n")
    p.stdin.flush()
    step += 1
    line = p.stdout.readline()
    if not line.endswith("\n"):
        raise ShiftStopped({"error": "lost_reply"})
    reply = json.loads(line)
    code = 2 if reply["state"] == "reconcile_export" else 0
    if (reply["schema"] != 1 or reply["step"] != step or reply["code"] != code
            or reply["network_authorized"] or reply["kinship_verified"]
            or reply["coverage_complete"] or reply["state"] == "stopped"):
        raise ShiftStopped(reply)
    return reply

def confirm(review):  # only after inspecting that exact proposal
    return ask("confirm", plan_sha256=review["plan_sha256"])
```

Check the expected `state` at each step. Require a constant `revision` except after `recorded`. Stop on missing fields, unexpected results or incomplete input.

- `ask("open", id="day1", author="writer", reader="r1", branch="P1", since=0, scratch=NEW)` → `open`. Use a new private absolute directory outside any case. Keep `scratch` (reader, path, receipt). Check `doctor_passed`, `live_verified`, `references_valid`, `cards_v2` and `index_verified`. Review `compatibility`, `checkpoint_adapter`, `context`, `queue` and `pending_search_exports`.
- While `delta.incomplete`, read `ask("more")` → `changes`.

## Prepare and record each search

For a GWAR Heroes surname query include `gwar` only after checking permission. Add `fresh_since` with an offset when needed. Use the actual edition, exact entity and one-based positions. For example, with 15 entries already saved, request positions 16 through 30.

```python
plan = dict(people=["P1"], query=surname, variants=[], period="1914-1918",
            resource="gwar", locator="chelovek_donesenie", resource_version=edition,
            range="16-30")
review = ask("prepare", claim="C1", plan=plan, gwar={"access":"allowed"})
```

1. Inspect `people`, `packet.plan`, `packet.repeat_check`, gaps and **every** page in `packet.pages`. Read relevant originals and distinguish namesakes. Stop for holds, uncertain access or repetitions. Registered attachments require permission, startup flag `--registered` and `registered=True` on prepare.
2. For a new GWAR search (`review`), start a new JSON file in the reader directory. For `extend`, check the previous count and query, then `confirm(review)` → `copy_ready`. Verify `checkpoint.copy_sha256` and use only `checkpoint.copy` under that directory. Preserve the prior file. Kit never runs the collector. The collector limit is the **cumulative** upper bound. Review the collector exit and its coverage, including partial results.
3. **Check the query separately from each hit.** Match `source`, `query` and `entities` to `review["checkpoint"]["identity"]`, and `fingerprint` to `review["checkpoint"]["fingerprint"]`. For example, `entities=["chelovek_donesenie"]` can return `_type="report"`. The skill uses `(_index, _type, _id)` as the key for each hit. Treat `_type` as source data even when it differs from the entity. Keep the query, index, edition and duplicate checks. Inspect coverage, the unchanged prefix and each new hit. Report the exact new interval, which can end earlier at the source total.

```python
entry = dict(id=event_id, file=[filename, sha256], timestamp=when_with_offset,
             goal=goal, summary=observation, next=next_step, reviewed="16-30",
             subjects_confirmed=True, gaps=["Index only, original outstanding"])
# If needed, add questions=[dict(locator=shelf_mark, range=frame, question=text)].
proposal = ask("record", packet_sha256=review["packet_sha256"],
               seen=[page["page_sha256"] for page in review["packet"]["pages"]],
               entry=entry)
```

Use a basename and lowercase SHA-256. Confirming subjects identifies the search target only. Kit records partial index coverage and groups missing-original questions. Have a human read difficult images. With other resources omit `gwar` and replace `entry` by `request` using [the full event format](AGENT-SETUP.md). The branch, operator, shift and plan must match.

- `review_record` has `written=false`. Review `request.card.searches`, `event`, `receipt`, `expected_revision` and any `frames`. Only then call `confirm(proposal)` → `recorded`. Require `written`, `backup.verified` and the proposed revision. Save event IDs, receipts and `export_sha256` for the projected search log.
- For independent digest checks use sorted compact JSON in UTF-8 with separators `(",", ":")`. Use `ensure_ascii=False` for the collector fingerprint, `True` for packet and request digests. Pass confirmation tokens back unchanged.

## Finish or resume

- `ask("close", tasks=tasks, export=NEW_EXTERNAL_CASE)` → `review_close`. Optional export needs a new directory outside cases and reader folders. Tasks need `id, reader, claim, status, events` (event IDs). Use `reported` for reported work. For `quota`, `partial`, `interrupted` or `blocked` include a reason. For a local answer use `status="reused", events=[], reason=why, reuse=[...]` with the matching reader’s prior `reuse_sha256` values.
- Review `handoff.tasks`, receipts, gaps, unassigned events and pending exports. Confirm only that preview. Require `backup_verified`, `index_verified` and the current revision. Save `resume`, `scratch` and revision privately. Close stdin and require `p.wait() == final["code"]`. Code 0 means `closed`. Code 2 with `reconcile_export` means **CSV exchange still pending**. Check any `export_created` and the exported `search-log.csv` separately. Never overwrite live registers. Preserve external files separately.
- To continue an unchanged handoff, open a **new** shift ID with the same reader and scratch path, `receipt=scratch["receipt"]`, the saved `resume` object and `since` set to the last reviewed revision. Inspect `previous.events` and their bindings. With pending CSV a verified resume can return `state=open`, `code=0`, `project_open_code=2` and `next_action=reconcile_export`. Never count reuse as a new search.

On failure inspect `ShiftStopped.reply` locally. Keep the last revision, `written`, `backup`, `export_created`, `recheck_export` and `unverified_copy` when present. A prior confirmed write survives. A lost reply never proves that nothing changed. Reconcile via [recovery procedures](AGENT-SETUP.md).

One UTF-8 object per line, up to 4 MiB per request. No approval or unattended retry on EOF. End in STOP.
