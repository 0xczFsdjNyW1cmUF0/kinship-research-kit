# One research shift

Use one `shift --jsonl` process for an authorized coordinator on an existing, indexed cards-v2 case. Read [SECURITY.md](SECURITY.md), [AGENTS.md](AGENTS.md), the reviewed skill and local restrictions first. Stay offline in STOP. Nothing here authorizes source access. Keep replies and originals private. Never execute case code. Use a protected external output directory.

This is the short path. Kit runs doctor with self-test, project open, live status, case references, context, delta, person and repeat checks, full preparation, recording, backup, index verification and handoff internally. Do not duplicate those calls. Check every reply. A failed operation ends the process. A prior confirmed write survives. Inspect the revision before recovery. Never retry automatically.

## One process

Use the trusted Python interpreter and absolute paths. Replace `--workspace` with `--profile` for a profile. No command strings or collector scripts enter the session.

```python
import json, subprocess, sys
p = subprocess.Popen([sys.executable, "-IB", "-X", "utf8", KIT, "--workspace", CASE,
                      "shift", "--jsonl"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                     text=True, encoding="utf-8")
class ShiftStopped(RuntimeError):
    def __init__(self, reply):
        super().__init__(reply.get("error", "incomplete"))
        self.reply = reply  # inspect privately, never upload or retry

def ask(op, **fields):
    p.stdin.write(json.dumps(dict(op=op, **fields), ensure_ascii=False) + "\n")
    p.stdin.flush()
    reply = json.loads(p.stdout.readline())
    if reply["code"] and reply["state"] != "reconcile_export":
        raise ShiftStopped(reply)
    return reply

def confirm(review):  # only after inspecting that exact proposal
    return ask("confirm", plan_sha256=review["plan_sha256"])
```

1. Call `ask("open", id="day1", author="writer", reader="r1", branch="P1", since=0, scratch=NEW)`. NEW is an absolute **new directory** for this reader under private storage outside any case. Keep the returned `scratch` object. Inspect compatibility, context, changes, queue and outstanding exports. While `delta.incomplete`, read `ask("more")`. Keep all replies private. Never upload personal data or send private output to an external model.
2. Before each lookup, call `ask("prepare", claim="C1", plan=plan)`. Inspect the people, `packet.repeat_check`, gaps and **every** page in `packet.pages`. Read relevant originals and distinguish namesakes. Stop for holds, uncertain access or repetitions. For registered attachments, both the startup flag `--registered` and `registered=True` on prepare require prior permission.
3. After the separately authorized work, submit reviewed observations. Check `review_record`, including `request`, expected revision and proposed questions. Only then call `confirm(proposal)`. Require `recorded` and a verified backup. Keep each event ID. Repeat from step 2.

## Saved index results

For a GWAR Heroes surname query include `gwar={"access":"allowed"}` in prepare only after checking permission. Add `fresh_since` with an offset when needed. Use the actual edition, exact entity and one-based positions. For example, with 15 already saved, request positions 16 through 30.

```python
plan = dict(people=["P1"], query=surname, variants=[], period="1914-1918",
            resource="gwar", locator="chelovek_donesenie", resource_version=edition,
            range="16-30")
review = ask("prepare", claim="C1", plan=plan, gwar={"access":"allowed"})
```

For `review`, start a new JSON file inside the reader directory. For `extend`, verify the prior count and query, review the packet, then call `confirm(review)`. Use only the returned `checkpoint.copy` filename under the same directory after checking `copy_ready` and `checkpoint.copy_sha256`. Keep the prior file. Kit never runs the collector. The collector limit is the **cumulative** upper bound. Inspect the saved rows. Report the exact new interval, which can end earlier at the source total.

```python
entry = dict(id=event_id, file=[filename, sha256], timestamp=when_with_offset,
             goal=goal, summary=observation, next=next_step, reviewed="16-30",
             subjects_confirmed=True, gaps=["Index only, original outstanding"])
# If needed, add questions=[dict(locator=shelf_mark, range=frame, question=text)].
proposal = ask("record", packet_sha256=review["packet_sha256"],
               seen=[page["page_sha256"] for page in review["packet"]["pages"]],
               entry=entry)
```

Use a basename and lowercase SHA-256. Confirming subjects identifies the target of the search. It does not identify a person in a hit. Kit records partial index coverage and groups missing-original questions. Have a human read difficult images. With other resources omit `gwar` and replace `entry` by `request` using [the full event format](AGENT-SETUP.md). The card branch, operator, shift and plan must match.

## Finish or resume

- Preview `ask("close", tasks=tasks, export=NEW_EXTERNAL_CASE)`. Export is optional. Its new directory must be outside cases and reader folders. Each task needs `id, reader, claim, status, events` (event IDs). Use `reported` for reported work. For `quota`, `partial`, `interrupted` or `blocked` include a reason. For a local answer use `status="reused", events=[], reason=why, reuse=[...]` with the matching reader's prior `reuse_sha256` values.
- Review `handoff.tasks`, receipts, gaps, unassigned events and pending exports. Confirm only the reviewed preview. Check backup, index and revision. Save `resume`, `scratch` and revision privately. Close stdin and require `p.wait() == final["code"]`. Code 0 means closed. Code 2 with `reconcile_export` means verified backup and index, **CSV exchange still pending**. Review the exported `search-log.csv` separately. Never overwrite live registers. Preserve external files separately.
- To continue an unchanged handoff, open a **new** shift ID with the same reader and scratch path, `receipt=scratch["receipt"]`, the saved `resume` object and `since` set to the last reviewed revision. Inspect `previous.events` and `project_open_code`. Pending CSV stays visible. Never count reuse as a new search. On changed inputs or incomplete preparation use the [recovery procedures](AGENT-SETUP.md).

If a step stops, inspect `ShiftStopped.reply` locally. Save the last revision, `written`, `backup`, `export_created`, `recheck_export` and `unverified_copy` when present. An interrupted write or an existing export needs reconciliation before further work. A lost reply never proves that nothing changed.

One UTF-8 object per line, up to 4 MiB per request. No approval or unattended retry on EOF. End in STOP.
