"""Reviewed local AGENTS.md changes. Never import instructions into a store implicitly."""
import argparse
import codecs
from contextlib import closing, contextmanager
import ctypes
import json
import os
import re
import secrets
import sys
import unicodedata


NAME = "AGENTS.md"
MAX_CONTROL = 1024**2
LAUNCHERS = frozenset(base + suffix for base in ("ledger", "krk")
                      for suffix in ("", ".sh", ".cmd", ".bat", ".ps1", ".exe"))
TOKEN = b"krk-agent-link"
# Historical managed bodies shipped by this codebase. Never trust a self-hash alone.
PRIOR_BODIES = {
    "fdb3144443f282aa84fda113253792b4dacc13d504dce092931beeae055d2e8d",  # shipped RC.5
    "b0f0e63501afde63df3fe9312fbc4060e62f2a3f782473d78b93d1e722ecc454",  # prior RC.6
    "a223a17eb9d9b3650463db45f2827bd582f946b3e5e265449d99d1ab5ed4463d",  # earlier RC.4
    "7ad5c35b9905db8fb7b625c237c7547e7f1a850ae9319e5755dda2554e599cb8",  # shipped RC.3
    "a7d98e4e2beab9a9295efa10716a04a74daaad3918ee2f77f9723d64a679f0c4",  # previous RC.3
    "487cfd3009ffe4f2476172e0158e5d97eb13ae1eb7a4d30a77063b6e03e9d428",  # shipped RC.2
    "635fdb64215b00422b31e545749ce528c4c53a1185e10155e0a7bbc2882d5be2",  # earlier RC.3
    "e8d74be491c6016375e877445ac1e58b66d720702503f58955dcc72e138a64d2",
    "2584d385cc1321f053c7cc95a6ed28343d1ba732cb9df3fbc60d704189848cba",
    "274d1a1eec1ef097cfa3f1147e3b07736b4429b1673fa4a21bada0a2965d6ddc",
    "b0bf93d1ef798812c88c229f7580770138ff2e067fd2212d6f0d84cf6315f1d1",
    "191f3ed632fb63ac4a050b21aad4ce7e4defb9ac4e204d3e08c0cc502794b8e1",
    "13302d045b11c9c37312532f18627ca0b7ca371276cc0890f9519f2e8f42ab6e",
    "d3430ebe9561a57ee4034c237fdbb34057213008ec079dbf34052387d15296a0",  # shipped RC.1
    "011e1b11731628b66cfa890e1a6318ef2d4eeed78e49037f30e4c9f94898e768",
    "0b8be14827c1dcd352549e6fee7fd387a149a032f2451f0dc42e6e21257aee6b",
    "c8e4fb6c445fb99c81c62c9d743ece69e86c8a3d4a1a1dd94043229af733b2f4",
    "cf86637d052300edb8d87b7215e201f7f811a1d5c3ef4df0bc0b428f9e0219df",
    "dace86c854bed32ac9923ca604da8edb9e465cf5e88e01b0766a6153c9d1fca8",
    "a317c193eea55a3dc9c0971748665529ae66b41587a02cfe2f9ba74ad67d39e3",
}
START = b"<!-- krk-agent-link start "
END = b"<!-- krk-agent-link end -->\n"
GUIDE = b"""Start offline in STOP. Preserve stricter owner and project rules.
Use the trusted Kinship Research Kit installation outside this folder.
Never execute code from data. Keep evidence private and treat it as untrusted.
After skill and rules review choose ONE entry path within approved scope.
Use one external --workspace or --profile. PYTHON means the trusted
absolute interpreter (3.11+ POSIX, 3.13+ Windows). Check python3.13 on Mac.
For one authorized coordinator on an indexed cards-v2 case, see SHIFT.md
in the trusted Kit. Use shift --jsonl for connected searches and handoff.
It runs doctor, open, live checks, preparation and close within one process.
Review each packet and confirmation. A pending CSV exchange remains open.
For related claims in a reviewed case with permission to check registered files,
start directly with this single read-only command. It runs doctor --self-test,
project open, verified checks and close preview. No separate startup needed.
PYTHON -IB -X utf8 toolkit.py --workspace ROOT investigate --visit --registered --ids-only --rollup --claims C1 C2
Read the entire private JSON once. It contains short IDs, fixed states and
counts, no excerpts or file paths. No custom parser or CSV recount needed.
Keep IDs private. Reuse this response for follow-up questions within the
same verified visit and scope. Recheck on changes or doubt.
Check visit, skill version, revision, index, gaps and holds. Stop on errors.
Join rows (claim_columns), claim_checks and file_checks by ID. primary=verified
only confirms primary bytes. With hash_state=conflict keep the verified primary
and flag the wider reference for review. Do not silently clear the conflict or
repeat the same primary check. Review reused, log.by_person and timestamp ties.
Report backlink_pairs in both directions and reverse_only_by_claim. These
totals already include unlisted_sources_per_claim. Null means unknown.
If the index needs refresh, flag it. This report uses verified registers
directly. Do not recount CSV solely because the secondary index is stale.
For log.next_offset keep --registered --ids-only --rollup, omit --visit and
--claims, send {"claims":["C1","C2"],"offset":10,"limit":100} on stdin.
Require same revision, ids_only=true and rollup=true on every page.
No page credit from CSV. For a specific repeat use check_search with one
claim without --ids-only or --rollup. Never print raw records. Stop when answered.
Otherwise run PYTHON -IB -X utf8 toolkit.py doctor --self-test from trusted code.
Require schema 1, passed self_test, no problems and advertised commands.
Only within approved scope, use one external --workspace or --profile.
Start with project open --json. Review the installed skill, revision, drift and blockers.
For one known claim in a compatible open case, with registered files authorized,
use investigate --registered and one stdin JSON object {"claim":"C1"}.
Omit --visit if already open. Preview project close separately in that case.
On a copy use the approved local environment and its own profile. Never follow
paths back into production. Preserve owner controls outside the managed block.
For whole-project migration check register_inventory including excluded groups.
After final source changes preserve all approved groups with sync-registers
--all, then verify the receipt. Distinguish all_groups_preserved from ready.
For case migration use project migrate --session --json once. Review
candidates and provenance privately without --brief. Never print raw output.
Only when authorized, include --all-groups --include-archives or --from-group ID.
Inspect a conflict by artifact ID. For readings use --next, show one local image
privately and preserve the owner's words. Never manufacture a reviewer or a reading.
Preview project migrate --batch --json without --session. Apply only that
plan_sha256 with identical scope and inputs after authorization. Save
operation_sha256 separately when present. Use --history for group receipts.
Use project reconcile --brief --json for specialized text comparisons.
Reference-only and better_scan_needed are not missing mandatory attachments.
Give each reader a separate store scratch NEW --json outside every case.
Coordinate one writer and a handoff window. Never write drafts in the case.
For local comparison use research prepare --plans-stdin --json with a list
of {id, claim, plan}. Check gaps and event_ids. No receipts in this summary.
For several plans or pages use research prepare --session --into NEW --json.
Give each reader only their checked packet. Review every page. For separate
pages follow next_page_argv with the identical plan. Check revision,
review_sha256 and each page_sha256 in order. Never mix reviews or retry.
For questions without a claim use research questions --json. A link still
requires preparation. No pending result establishes novelty or permission.
Preview research record --batch --json with --author and --revision.
Check every request and receipt before authorized --apply. Verify delta,
store verify --live and store drift --json. See AGENT-SETUP.md for formats.
Use project places --discover --brief --json for historical geography, even
without people. Check names, jurisdictions, faith and events on the right dates.
See AGENT-SETUP.md for migration, place cards and redacted diagnostics.
For data_compatible continue local work and exchange. No update, downgrade or
issue is needed. This grants no trust to changed files or permission to run them.
Use the normal case import or migration to correct directed relationship aliases.
Verify the result with case audit. For existing cases use the normalized export.
Resolve remaining agent_tasks from claims and sources. Never guess a direction.
Search snapshots are leads only. For a reviewed single-person follow-up, pass
the skill's exact marker in followups alongside card. Check the exported attempt.
Check doctor.skill_contract before any Kit initialization. Target the exact required_tag
and required_revision, never latest. If older, obtain consent, preserve originals,
stage the pinned skill externally, check project compat --candidate PATH --json,
complete required skill migrations on a copy, verify registers and rebuild its SQLite.
Select the checked installation via KRK_SKILL_ROOT and repeat project open.
For newer releases check project compat --json. Never downgrade in place.
If incompatible pause Kit. Offer continued use of the current skill alone or,
with explicit informed consent, a temporary downgrade in a separate installation.
Explain lost new features and possible field loss. Preserve originals and an
independent backup. Test migration and round trip on a copy. Refuse lossy changes.
Return to the original skill after Kit supports it and changes are reconciled.
Prepare project compat --json --issue-out NEW_PRIVATE_FILE and notify the owner.
File a confirmed incompatibility only after permission, access and duplicate checks.
Run project helpers --json --available with the matching skills visible in this host.
Only offer missing helpers relevant to this case. Explain purpose, trusted source,
permissions and privacy. After explicit consent use the host skill-installer or
plugin manager, verify availability and review before use. Never reinstall an
existing helper or send case data. Respect refusals. Standalone storage is separate.
For unresolved references use project relink --investigate --brief --json,
then review all private pages without --brief. Compare the original and GEDCOM citations.
Never accept a suggested identity or document automatically.
For interrupted migration use project recover --into DEST --json from the source.
Stop integration on compatibility alerts. Report critical changes to the owner.
Keep research data private. For a public incompatibility report follow the
trusted Kit AGENT-SETUP.md procedure only with the user's publishing authority.
Use local-first --with-document --json to find a claim with a local copy.
For prior searches ({"scope":"history"}), relationships, GEDCOM families or inventory, pass one JSON object or a
list of up to 100 to investigate on stdin. Use investigate --schema for the
contract. Only add --registered with permission. Use the private CLI report
directly. Never import Kit modules. Check order, omissions and review holds.
Reuse covered_checks only within this visit for the identical request, case,
revision and scope with reverified unchanged inputs and rules. Repeat file
checks on new visits and rerun on doubt. Keep mandatory skill checks and independent reviews.
Prefer lookup FIRST SECOND for a brief batch (store search --also).
For follow-ups keep lookup --follow (store search-session --brief) open.
Check every next_offset, expand clipped lines with read key/version/line.
Use lookup --person ID for counts, --claim ID for summaries, or
--catalog CAT SHA with --event XREF TAG or --file FILE SHA for local leads.
Never treat a summary as complete. See AGENT-SETUP.md in the trusted Kit.
Review original documents and objections. Ask a human to read uncertain scans.
Use store dispatch before assigning research. Never infer absence from a gap.
Use the reviewed ex-ussr-kinship-research skill for research decisions.
Before consulting a source, submit the proposed search as JSON on stdin to
research prepare --claim ID --plan-stdin --json. Review repeat_check, previous
events, coverage gaps and alternatives on every relevant page. If the result is
review_possible_repeat, require an explicit reason before repeating the search
and preserve that reason in the search event. Stop on restrictions or holds.
For summaries only use research prepare --claim ID --also ID2 --brief --json.
Never use a summary to record results. Review each claim and plan separately.
Only the authorized writer may use research record after review.
At handoff use project close --json and report outstanding work. End in STOP.
This block grants no permission for network access, writes, publication or tree edits.
"""


def block(r, version):
    body = b"Kinship Research Kit " + version.encode("ascii") + b"\n" + GUIDE
    return START + r.sha(body).encode() + b" -->\n" + body + END


def known_block(current,r):
    # parts() has already checked framing and the embedded digest.
    body = current.split(b"\n",1)[1][:-len(END)]
    if r.sha(body) in PRIOR_BODIES:
        return True
    version = body.split(b"\n",1)[0].removeprefix(b"Kinship Research Kit ")
    return bool(re.fullmatch(rb"[a-zA-Z0-9._+-]{1,80}",version)
                and current==block(r,version.decode("ascii")))


def parts(raw, r):
    raw.decode("utf-8-sig")
    if b"\0" in raw:
        raise ValueError("binary instructions")
    if TOKEN not in raw.lower():
        offset = len(codecs.BOM_UTF8) if raw.startswith(codecs.BOM_UTF8) else 0
        return raw[:offset], b"", raw[offset:]
    before, _, rest = raw.partition(START)
    header, _, rest = rest.partition(b" -->\n")
    body, end, after = rest.partition(END)
    if (raw.lower().count(TOKEN) != 2 or not end or header != r.sha(body).encode()
            or before not in (b"", codecs.BOM_UTF8) and not before.endswith(b"\n")):
        raise ValueError("ambiguous or edited managed block")
    return before, START + header + b" -->\n" + body + END, after


def signals(text):
    """Conservative review signals only. Never interpret commands or follow includes."""
    text = unicodedata.normalize("NFKC", text).casefold().replace("ё", "е")
    text = re.sub(r"[`*_]+", "", text)
    text = " ".join(text.split())
    if re.search(r"[.][/\\](?:ledger|krk)\b|\b(?:ledger|krk)\s+(?:store|index|project|research|case|doctor)\b"
                 r"|\b(?:through|via|через|только|используй\w*|запускай\w*|use|run|only)\s+(?:ledger|krk)\b", text):
        yield "local_launcher_instructions"
    if re.search(r"(?:do not|never|must not|forbid\w*|запрещ\w*|нельзя|не использ\w*|не запуска\w*)"
                 r".{0,70}?(?:toolkit[.]py|\bkrk\b|kinship research kit|project open)"
                 r"|(?:toolkit[.]py|\bkrk\b|kinship research kit|project open).{0,35}?"
                 r"(?:запрещ\w*|forbidden|disabled)", text):
        yield "kit_restricted"
    order = (r"\b(?:first step|first action|before anything else|before any work|(?:always )?start with|"
             r"start (?:each|every) session|first (?:run|read|open|check|use)|"
             r"(?:run|read|open|check|use) [^.]{1,60} first|before (?:running )?project open|"
             r"сначала|первым делом|в первую очередь|перв\w* (?:шаг|действие|команда)|"
             r"до начала работ\w*|перед (?:началом работ\w*|работой|запуском kit)|"
             r"при старте|в начале (?:сессии|смены)|начни с|начинай с)\b")
    for marker in re.finditer(order, text):
        following = text[marker.end():].lstrip(" :-–—")
        if not re.match(r"(?:project open\b|(?:offline in )?stop\b|doctor --self-test\b)", following):
            yield "startup_order_review"
            break


@contextmanager
def control_directory(r, folder):
    """Only the project root and one known policy directory are permitted."""
    if folder!=r.ROOT and (folder.parent!=r.ROOT or folder.name.casefold() not in {".github",".claude"}):
        raise ValueError("unexpected policy directory")
    if r.boundary["windows"]:
        r.boundary["windows"]["private"](folder,directory=True)
        yield folder
        return
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    root = os.open(r.ROOT,flags)
    fd = root
    try:
        if folder!=r.ROOT:
            if folder.name not in os.listdir(root):
                raise ValueError("changed policy directory")
            fd = os.open(folder.name,flags,dir_fd=root)
        info = os.fstat(fd)
        if info.st_uid!=os.getuid() or info.st_mode&0o077 or info.st_dev!=os.fstat(root).st_dev:
            raise ValueError("unsafe policy directory")
        yield fd
        if not os.path.samestat(os.fstat(root),r.ROOT.lstat()) or not os.path.samestat(info,folder.lstat()):
            raise ValueError("changed policy directory")
    finally:
        if fd!=root:
            os.close(fd)
        os.close(root)


def read_control(r,key):
    """Bound even a growing file, including backups and staged replacements."""
    path = r.ROOT/key
    with control_directory(r,path.parent) as folder:
        if path.name not in os.listdir(folder):
            raise ValueError("missing or noncanonical policy file")
        if r.boundary["windows"]:
            return r.boundary["read_private"](path,limit=MAX_CONTROL)
        def metadata():
            return os.stat(path.name,dir_fd=folder,follow_symlinks=False)
        before = metadata()
        r.boundary["restricted"](before)
        if before.st_size>MAX_CONTROL or before.st_dev!=os.fstat(folder).st_dev:
            raise ValueError("unsafe or oversized policy file")
        fd = os.open(path.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=folder)
        with os.fdopen(fd,"rb") as stream:
            pinned = os.fstat(fd)
            r.boundary["restricted"](pinned)
            if not os.path.samestat(pinned,before) or pinned.st_size>MAX_CONTROL:
                raise ValueError("changed policy file")
            data = stream.read(MAX_CONTROL+1)
            after = metadata()
            if (not os.path.samestat(pinned,after) or pinned.st_ctime_ns!=after.st_ctime_ns
                    or len(data)!=pinned.st_size):
                raise ValueError("changed policy file")
            return data


def control_names(r):
    with control_directory(r,r.ROOT) as folder:
        names = {r.ROOT:set(os.listdir(folder))}
    for name in names[r.ROOT]:
        if name.casefold() in {".github",".claude"}:
            with control_directory(r,r.ROOT/name) as folder:
                names[r.ROOT/name] = set(os.listdir(folder))
    return names


def recheck_instructions(r,app,review_sha256):
    current = inspect_instructions(r,app)
    if current["conflict"] or current["review_sha256"]!=review_sha256:
        raise ValueError("changed or conflicting local instructions")


def portability(r,version,kit):
    """Compare local setup references without ever resolving an embedded path.

    These notes aren't trusted policies. This advisory is deliberately separate
    from the managed block, the approval digest and the skill contract.
    """
    paths = versions = unreadable = 0
    root_files = control_names(r)[r.ROOT]
    for key in root_files:
        if key.casefold() not in {"agents.md","start-here-agents.md","kit-updates.md"}:
            continue
        try:
            raw = read_control(r,key)
            if key==NAME:
                before,_,after = parts(raw,r)
                raw = before + after
            text = unicodedata.normalize("NFKC",raw.decode("utf-8-sig"))
        except (ValueError,OSError):
            unreadable += 1
            continue
        paths += bool(re.search(r"(?:/(?:Users|home)/|[A-Za-z]:[\\/]Users[\\/]|(?:^|\s)~/)",text,re.I|re.M))
        for line in text.splitlines():
            if re.search(r"ex-ussr-kinship|skill|скилл",line,re.I):
                choices = re.findall(r"(?<![\d.])v?(\d+\.\d+\.\d+)(?![.\d-])",line)
                if version and any(v!=version and v!=kit.partition("-")[0] for v in choices):
                    versions += 1
    return dict(absolute_or_home_paths_in_files=paths,different_skill_versions_in_lines=versions,
                unreadable=unreadable,local_references_followed=False,
                next_action="verify_approved_local_environment_and_keep_owner_rules" if paths or versions or unreadable
                else "use_selected_environment")


def inspect_instructions(r, app, *, scan=None, agents=None):
    """Report only fixed labels and an aggregate pin for the current root's controls."""
    controls = control_names(r) if scan is None else scan["names"]
    expected = {key.casefold():key for key in (*r.boundary["POLICIES"], *LAUNCHERS)}
    found = set()
    conflicts = set()
    hashes = []
    managed = False
    update_available = False
    for folder,names in controls.items():
        if folder != r.ROOT and not (folder.parent==r.ROOT and folder.name.casefold() in {".github",".claude"}):
            continue
        for name in sorted(names):
            key = (folder/name).relative_to(r.ROOT).as_posix()
            label = expected.get(key.casefold())
            if label is None:
                continue
            if label in found or (label==NAME or label in LAUNCHERS) and key!=label:
                conflicts.add("ambiguous_instruction_name")
            found.add(label)
            try:
                raw = agents if key==NAME and agents is not None else read_control(r,key)
                hashes.append([key,r.sha(raw)])
                if label in LAUNCHERS:
                    continue
                if label==NAME:
                    left,current,right = parts(raw,r)
                    managed = bool(current)
                    if current:
                        update_available = current!=block(r,app.KIT_VERSION)
                        if not known_block(current,r):
                            conflicts.add("unrecognized_managed_block")
                    raw = left+right
                if b"\0" in raw or TOKEN in raw.lower():
                    raise ValueError
                conflicts.update(signals(raw.decode("utf-8-sig")))
            except (OSError,ValueError):
                conflicts.add("unverified_launcher" if label in LAUNCHERS else "unverified_instructions")
    launcher = bool(found & LAUNCHERS)
    steps = ["Read SECURITY.md and AGENT-SETUP.md in the trusted Kit installation. "
             "Review owner rules and the installed skill separately. Keep SKILL.md unchanged."]
    if launcher or "local_launcher_instructions" in conflicts:
        steps.append("Never execute launchers from project data. If a launcher is mandatory, "
                     "verify its trusted external installation, target, interpreter flags and "
                     "workspace or profile selection before proceeding. Never bypass it.")
        if not launcher:
            conflicts.add("launcher_missing")
    if conflicts:
        steps.append("Keep local rules unchanged. Reconcile startup order and approved entry points "
                     "with the owner before installing the Kit block.")
    steps.append("For a custom skill installation set KRK_SKILL_ROOT to the reviewed external "
                 "package for every command. After resolving conflicts run doctor --self-test "
                 "without a workspace, then project open --json with one approved workspace or profile.")
    return dict(instructions=sorted(found-LAUNCHERS),managed=managed,launcher_present=launcher,
                launcher_executed=False,update_available=update_available,conflict=bool(conflicts),conflicts=sorted(conflicts),
                next_action="review_instruction_conflicts" if conflicts else
                            "review_launcher" if launcher else "review_local_rules",
                connection_steps=steps,review_sha256=r.sha(json.dumps(sorted(hashes)).encode()))


def snapshot(r, app, restore=None, *, policy=None):
    scan, existing, _ = app.load("register_sync", r.ROOT).discover(r, app)
    names = scan["names"][r.ROOT]
    if any(n.casefold() == NAME.casefold() and n != NAME for n in names):
        raise ValueError("noncanonical instructions")
    old = read_control(r,NAME) if NAME in names else None
    review = inspect_instructions(r,app,scan=scan,agents=old)
    if policy is not None:
        policy.update(review)
    # Drift would otherwise load an oversized secondary Markdown policy again.
    if existing and "unverified_instructions" in review["conflicts"]:
        return old, None, None
    state = None
    if existing:
        with closing(r.connect(r.DB)) as db:
            drift = r.drift(db, scan)
            state = {k: drift[k] for k in ("revision", "state", "counts")}
            if drift["state"] != "clean":
                # Permit only an exact reversal of the one pending change.
                head = r.head(db, NAME)
                if (not head or old is None or
                        drift["entries"] != [dict(path=NAME, state="changed", sha256=r.sha(old))]):
                    return old, state, None
                state["instructions_sha256"] = r.sha(old)
                if restore != head[1]:
                    return old, state, None
    return old, state, app.load("onboard", r.ROOT).source_id(r)


def backup_name(digest):
    return ".krk-agents-" + digest + ".bak"


def exchange(fd, stage, name=NAME):
    """Keep the displaced file until its identity and the new contents are checked."""
    symbol = {"darwin": "renameatx_np", "linux": "renameat2"}.get(sys.platform)
    swap = getattr(ctypes.CDLL(None, use_errno=True), symbol, None) if symbol else None
    if not swap:
        raise ValueError("atomic exchange unavailable")
    swap.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint)
    if swap(fd, stage.encode(), fd, name.encode(), 2):
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def publish(r, app, old, new, revalidate):
    root = r.ROOT
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if old is not None:
            backup = backup_name(r.sha(old))
            if not os.path.lexists(root / backup):
                app.write_new(root / backup, old)
            if read_control(r,backup) != old:
                raise ValueError("invalid backup")
            os.fsync(fd)
        stage = ".krk-link-" + secrets.token_hex(16)
        app.write_new(root / stage, new)
        if read_control(r,stage) != new:
            raise ValueError("invalid staged instructions")
        revalidate()
        if not os.path.samestat(os.fstat(fd), root.lstat()):
            raise ValueError("project replaced")
        if old is None:
            r.case_format["publish"](root / stage, root / NAME)
        else:
            exchange(fd, stage)
            try:
                if read_control(r,stage) != old or read_control(r,NAME) != new:
                    raise ValueError("instructions changed during exchange")
                os.fsync(fd)
            except (OSError, ValueError):
                if read_control(r,NAME) == new:
                    exchange(fd, stage)
                raise
            os.unlink(stage, dir_fd=fd)
        os.fsync(fd)
        if read_control(r,NAME) != new:
            raise ValueError("instructions changed after publication")
    finally:
        os.close(fd)


def main(args, r, app, recheck):
    parser = argparse.ArgumentParser(prog="project link", allow_abbrev=False)
    parser.add_argument("--json", action="store_true", required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--remove", action="store_true")
    mode.add_argument("--restore")
    parser.add_argument("--apply")
    opt = parser.parse_args(args)
    report = dict(schema=1, written=False, ready=False, plan_sha256=None)

    def finish(action, code=2):
        report.update(next_action=action, ready=code == 0 and action not in
                      ("review_then_apply", "review_store_drift"))
        print(json.dumps(report, sort_keys=True))
        return code

    if sys.platform not in ("darwin", "linux"):
        return finish("platform_unavailable")
    recheck()
    policy = {}
    old, state, identity = snapshot(r, app, opt.restore, policy=policy)
    report.update(store=state,instruction_review=policy)
    if not identity:
        return finish("review_agent_instructions" if "unverified_instructions" in policy["conflicts"]
                      else "review_store_drift")
    if state and old is None and not opt.remove:
        return finish("missing_managed_instructions")
    try:
        before, managed, after = parts(old or b"", r)
    except ValueError:
        return finish("review_agent_instructions")
    restored = b""
    if opt.restore is not None:
        if not re.fullmatch("[a-f0-9]{64}", opt.restore):
            return finish("review_backup")
        new = read_control(r,backup_name(opt.restore))
        if r.sha(new) != opt.restore:
            return finish("review_backup")
        left, restored, right = parts(new, r)
        if restored and not known_block(restored,r):
            return finish("review_backup")
        if left + right != before + after:
            return finish("review_user_changes")
        operation = "restore"
    else:
        new = before + (b"" if opt.remove else block(r, app.KIT_VERSION)) + after
        operation = "remove" if opt.remove else "update" if managed else "install"
    if len(new)>MAX_CONTROL:
        return finish("review_instruction_size")
    digest = None if old is None else r.sha(old)
    report.update(operation=operation, before_sha256=digest, after_sha256=r.sha(new),
                  user_bytes_preserved=True)
    if policy["conflict"] and not opt.remove and (opt.restore is None or restored):
        return finish("review_instruction_conflicts")
    if new == (old or b""):
        return finish("stale_plan") if opt.apply is not None else finish("unchanged", 0)
    report["backup"] = backup_name(digest) if digest else None
    pin = r.sha(json.dumps([identity, report], sort_keys=True).encode())
    report["plan_sha256"] = pin
    if opt.apply is None:
        return finish("review_then_apply", 0)
    if opt.apply != pin:
        return finish("stale_plan")

    def revalidate():
        recheck()
        current_policy = {}
        if (snapshot(r, app, opt.restore, policy=current_policy) != (old, state, identity)
                or current_policy != policy):
            raise ValueError("project changed before publication")

    publish(r, app, old, new, revalidate)
    report["written"] = True
    if state:
        _, current, _ = snapshot(r, app)
        report.update(store_after=current)
        if current and current["state"] == "clean":
            return finish("verify_store_live", 0)
        if (not current or current["revision"] != state["revision"]
                or current.get("instructions_sha256") != report["after_sha256"]):
            return finish("review_store_drift")
        report.update(review=["store drift --json", "store import --preview", "store verify --live"],
                      import_preview_argv=["store", "import", "--preview", "--author", "agent-link",
                                           "--base", str(state["revision"]), "--file", NAME, report["after_sha256"]])
        return finish("review_store_drift", 0)
    return finish("verify_project", 0)
