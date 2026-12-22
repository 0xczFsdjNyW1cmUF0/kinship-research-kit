"""Plan a new isolated migration without opening an interrupted case as data."""
import argparse
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import stat


RECEIPT = ".krk-migration.json"


def inspect_destination(path, r, app):
    """Check only directory identity and receipt metadata. Never inventory this case."""
    if (not path.name or ".." in path.parts or path.is_relative_to(r.ROOT)
            or r.ROOT.is_relative_to(path)):
        raise ValueError("use a separate destination")
    windows = r.boundary["windows"]
    if windows:
        windows["local_path"](path)
    else:
        for folder in reversed(path.parents):
            if not stat.S_ISDIR(folder.lstat().st_mode):
                raise ValueError("unsafe destination parent")
    app.check_folder(path.parent)
    parent = path.parent.lstat()
    identity = [str(path), parent.st_dev, parent.st_ino]
    try:
        info = path.lstat()
    except FileNotFoundError:
        app.load("onboard", r.ROOT).checked_output(str(path), r, app)
        return "missing", identity
    if not stat.S_ISDIR(info.st_mode) or info.st_dev != parent.st_dev:
        raise ValueError("unsafe destination")
    app.load("materials", r.ROOT).external(str(path), r, app)
    app.check_folder(path)
    identity.extend([info.st_dev, info.st_ino, info.st_ctime_ns, info.st_mtime_ns])
    if windows:
        windows["local_path"](path / RECEIPT)
        try:
            receipt = (path / RECEIPT).lstat()
        except FileNotFoundError:
            receipt = None
    else:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            if not os.path.samestat(info, os.fstat(fd)):
                raise ValueError("destination replaced")
            try:
                receipt = os.stat(RECEIPT, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                receipt = None
        finally:
            os.close(fd)
    if receipt is None:
        return "incomplete", identity
    if not stat.S_ISREG(receipt.st_mode) or receipt.st_nlink != 1:
        raise ValueError("unsafe receipt")
    return "receipt_present", identity + [receipt.st_dev, receipt.st_ino, receipt.st_ctime_ns]


def new_destination(path):
    number = 1
    while True:
        suffix = ".recovered" if number == 1 else ".recovered-" + str(number)
        candidate = path.with_name(path.name + suffix)
        for output in (candidate, candidate.with_name(candidate.name + ".catalog.json")):
            try:
                output.lstat()
            except FileNotFoundError:
                continue
            break
        else:
            return candidate
        number += 1


def main(args, r, app, recheck):
    parser = argparse.ArgumentParser(prog="project recover", allow_abbrev=False)
    parser.add_argument("--json", action="store_true", required=True)
    parser.add_argument("--into", required=True)
    parser.add_argument("--brief", action="store_true")
    parser.add_argument("--skill-root")
    parser.add_argument("--group")
    parser.add_argument("--tree")
    parser.add_argument("--registered", action="store_true")
    parser.add_argument("--defer-excluded-tree", action="store_true")
    parser.add_argument("--apply")
    a = parser.parse_args(args)
    recheck()
    original = Path(a.into).absolute()
    state, identity = inspect_destination(original, r, app)
    target = None if state == "receipt_present" else new_destination(original)
    compat = app.load("skill_changes", r.ROOT)

    def compatibility():
        root = a.skill_root if a.skill_root is not None else os.environ.get(
            "KRK_SKILL_ROOT", Path.home() / ".codex" / "skills" / app.RESEARCH_SKILL)
        skill = Path(root).absolute()
        for folder in (original, target):
            if folder and (skill.is_relative_to(folder) or folder.is_relative_to(skill)):
                raise ValueError("keep the skill installation separate from migration destinations")
        return compat.inspect(a.skill_root, r, app)

    info = compatibility()
    link = app.load("agent_link",r.ROOT)
    policy = link.inspect_instructions(r,app)
    report = dict(schema=1, ready=False, local_ready=False, network_authorized=False,
                  coverage_complete=False, kinship_verified=False, destination_state=state,
                  compatibility=info if not a.brief else {"mode": info["mode"], "next_action": info["next_action"]},
                  plan_sha256=None)

    def guard():
        recheck()
        if not policy["conflict"]:
            link.recheck_instructions(r,app,policy["review_sha256"])
        if (inspect_destination(original, r, app) != (state, identity)
                or compatibility() != info):
            raise ValueError("destination or skill changed during recovery")

    def finish(action, code=2):
        guard()
        report["next_action"] = action
        print(json.dumps(report, sort_keys=True))
        return code

    if state == "receipt_present":
        report.update(receipt_verified=False, external_pin_required=True,
                      without_external_pin="repeat_project_open_with_same_selectors_in_new_directory")
        if not a.brief:
            retry = ["project","open","--into","NEW_DIRECTORY","--json"]
            if a.registered:
                retry.append("--registered")
            if a.defer_excluded_tree:
                retry.append("--defer-excluded-tree")
            for flag,value in (("--group",a.group),("--tree",a.tree),("--skill-root",a.skill_root)):
                if value is not None:
                    retry.extend([flag,value])
            report["retry_argv"] = retry
        if not a.brief:
            argv = ["project", "resume", "--json", "--receipt",
                    str(original / RECEIPT), "EXTERNAL_SHA256", str(original)]
            if a.skill_root is not None:
                argv += ["--skill-root", a.skill_root]
            report["next_argv"] = argv
        return finish("resume_with_external_pin")
    if info["mode"] not in ("compatible", "standalone"):
        return finish(info["next_action"])

    if policy["conflict"]:
        return finish("review_instruction_conflicts")
    if not a.brief:
        report["recovery_destination"] = str(target)
    options = ["--json", "--into", str(target)]
    if a.registered:
        options.append("--registered")
    if a.defer_excluded_tree:
        options.append("--defer-excluded-tree")
    if a.brief:
        options.append("--brief")
    for option in ("group", "tree"):
        value = getattr(a, option)
        if value is not None:
            options += ["--" + option, value]
    intake = app.load("intake", r.ROOT)

    def guarded_preview(argv):
        if not argv or argv[0] != "start":
            return argv
        follow = list(argv[1:])
        if "--into" in follow:
            follow[follow.index("--into")+1] = str(original)
        else:
            follow += ["--into", str(original)]
        if a.skill_root is not None:
            follow += ["--skill-root", a.skill_root]
        return ["project", "recover", *follow]

    def invoke(extra):
        guard()
        with redirect_stdout(io.StringIO()) as out:
            code = intake.main(options + extra, r, app, guard, policy["review_sha256"])
        result = json.loads(out.getvalue())
        # An intake approval alone is never the recovery approval.
        result.pop("append_argv", None)
        if result["next_action"] == "review_then_apply":
            result.pop("next_argv", None)
        elif result.get("next_argv"):
            result["next_argv"] = guarded_preview(result["next_argv"])
        if result.get("tree_options"):
            result["tree_options"] = [guarded_preview(argv) for argv in result["tree_options"]]
        inner = result.pop("plan_sha256", None)
        report.update(result)
        return code, inner

    code, inner = invoke([])
    if code or report["next_action"] != "review_then_apply" or not inner:
        return finish(report["next_action"], code or 2)
    binding = ["project recover", state, identity, str(target), info, a.skill_root, inner]
    pin = r.sha(json.dumps(binding, sort_keys=True).encode())
    report["plan_sha256"] = pin
    if a.apply is None:
        report["append_argv"] = ["--apply", pin]
        return finish("review_then_apply", 0)
    if a.apply != pin or new_destination(original) != target:
        return finish("stale_plan")
    code, applied = invoke(["--apply", inner])
    if applied != inner:
        return finish("stale_plan")
    return finish(report["next_action"], code)
