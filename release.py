"""Audit a source-only distribution and optionally create an exclusive local ZIP."""
import argparse
import hashlib
import os
from pathlib import Path
import re
import stat
import zipfile

ROOT = Path(__file__).resolve().parent
ARCHIVE_ROOT = "kinship-research-kit/"
FILES = """
.github/ISSUE_TEMPLATE/compatibility.yml
.github/ISSUE_TEMPLATE/bug.yml
.github/ISSUE_TEMPLATE/feature.yml
.github/ISSUE_TEMPLATE/feedback.yml
.github/workflows/check.yml
.gitattributes .gitignore AGENTS.md AGENT-SETUP.md SHIFT.md SHIFT-API.md LICENSE README.md README.ru.md MANUAL.md MANUAL.ru.md GUIDE.md GUIDE.en.md SECURITY.md
examples/benchmark.json examples/research-benchmark.md examples/card.json examples/sample.txt release.py toolkit.py
examples/place-source.md examples/place-card.json
tools/skill_db.py
tools/test_skill_db.py
tools/case_choice.py
tools/test_case_choice.py
tools/project_flow.py
tools/benchmark_shift.py
tools/test_shift.py
tools/test_shift_session.py
tools/test_shift_client.py
tools/shift_client.py
tools/test_index_shift.py
tools/index_shift.py
tools/shift_session.py
tools/shift_reports.py
tools/shift.py
tools/search_recovery.py
tools/readings.py
tools/append_log.py
tools/shift_handoff.py
tools/checkpoints.py
tools/research_session.py
tools/research_questions.py
tools/test_research_session.py
tools/test_research_questions.py
tools/scratch.py
tools/test_concurrent_work.py
tools/history_review.py
tools/test_history_review.py
tools/migration_catalog.py
tools/material_reading.py
tools/migration_history.py
tools/migration_actions.py
tools/migrate.py
tools/test_migrate.py
tools/test_project_flow.py
tools/agent_link.py
tools/test_agent_link.py
tools/migration_recovery.py
tools/link_sources.py
tools/link_review.py
tools/biography.py
tools/link_origins.py
tools/link_session.py
tools/lookup_session.py tools/investigate.py
tools/link_discovery.py
tools/link_media.py
tools/link_repair.py
tools/reconcile.py tools/test_reconcile.py
tools/places.py tools/place_cards.py tools/place_discovery.py tools/place_report.py tools/test_places.py
tools/link_archive.py
tools/image_compare.swift
tools/helper_skills.py
tools/relink.py
tools/test_relink.py
tools/test_link_semantics.py
tools/test_link_fragments.py
tools/pdf_text.swift
tools/skill_contract.json
tools/skill_changes.py
tools/test_skill_changes.py
tools/intake.py
tools/test_intake.py
tools/local_first.py
tools/test_local_first.py
tools/register_sync.py
tools/register_groups.py
tools/test_register_sync.py
tools/search_once.py
tools/test_search_once.py
tools/catalog_refresh.py
tools/test_catalog_refresh.py
tools/onboard_overlap.py
tools/test_onboard_overlap.py
tools/onboard_union.py
tools/test_onboard_union.py
tools/onboard_trees.py
tools/test_onboard_trees.py
tools/onboard_dedup.py
tools/onboard_people.py
tools/test_onboard_dedup.py
tools/test_onboard_people.py
tools/onboard_ged.py
tools/test_onboard_ged.py
tools/onboard_graph.py
tools/test_onboard_graph.py
tools/onboard_sets.py tools/test_onboard_sets.py tools/onboard_text.py tools/test_onboard_text.py tools/test_mixed_archive.py
tools/onboard.py tools/onboard_check.py tools/test_onboard_check.py tools/onboard_move.py tools/test_onboard.py tools/test_onboard_move.py
tools/benchmark.py tools/local_index.py tools/preflight.py tools/private_sqlite.py tools/research.py
tools/sector_pace.py tools/validate_gedcom.py tools/vision_local.swift
tools/test_fts.py tools/test_gedcom_safety.py tools/test_local_index.py
tools/test_research.py tools/test_sector_pace.py tools/test_workspace.py
tools/test_release.py tools/boundary.py tools/test_migration.py
tools/test_transactions.py tools/test_storage.py tools/test_catalog.py tools/test_integrity.py
tools/print_ocr.py tools/test_print_ocr.py
tools/windows_fs.py tools/test_platforms.py
tools/test_drift.py tools/test_cards.py tools/search_events.py tools/search_review.py tools/test_review.py examples/search-card.json
tools/case_format.py tools/evidence.py tools/dispatch.py tools/catalog.py tools/capture.py
tools/identity.py tools/test_identity.py tools/materials.py tools/test_materials.py tools/decisions.py tools/test_decisions.py tools/branch_plan.py tools/test_branch_plan.py tools/local_mcp.py tools/test_local_mcp.py tools/test_pilot.py examples/pilot.md tools/scan_review.py tools/test_scan_review.py
tools/fact.py tools/test_fact.py tools/duplicates.py tools/test_duplicates.py tools/draft.py tools/test_draft.py
 tools/test_case.py tools/transfer.py tools/disk.py tools/library.py tools/test_features.py
""".split()
SENSITIVE = re.compile(
    r"/(?:Users|home)/[^/\s]+/|[A-Za-z]:[\\/]Users[\\/]|"
    r"(?i:[\w.+-]+@[\w.-]+\.[a-z]{2,})|"
    r"(?i:-{5}BEGIN [^\n]*PRIVATE KEY-----|github_pat_[\w]{12,}|gh[pousr]_[\w]{20,}|"
    r"AKIA[A-Z0-9]{16}|Bearer\s+[\w.-]{16,})|"
    r"\b[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b"
)


def collect(root):
    permitted = set(FILES)
    if len(permitted) != len(FILES):
        raise ValueError("duplicate allowlist entry")
    payload = {}
    for path in root.rglob("*"):
        key = path.relative_to(root).as_posix()
        if path.relative_to(root).parts[0] == ".git":
            continue
        info = path.lstat()
        if os.name == "nt" and info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("unexpected reparse point")
        if stat.S_ISDIR(info.st_mode) and key in ("tools", "examples", ".github", ".github/ISSUE_TEMPLATE", ".github/workflows"):
            continue
        if key not in permitted or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("unexpected file, directory or link")
        flags = os.O_BINARY if os.name == "nt" else os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(path, os.O_RDONLY | flags), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not os.path.samestat(info, opened):
                raise ValueError("source changed")
            data = stream.read()
            # Compare timestamps within each API. Windows path and handle
            # metadata can expose different meanings for ctime.
            def signature(st):
                return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_nlink
            if (signature(os.fstat(stream.fileno())) != signature(opened)
                    or signature(path.lstat()) != signature(info)
                    or len(data) != info.st_size):
                raise ValueError("source edited")
        if not data or b"\x00" in data or SENSITIVE.search(data.decode("utf-8")):
            raise ValueError("review sensitive or binary content in " + key)
        payload[key] = data
    if set(payload) != permitted:
        raise ValueError("incomplete distribution")
    return payload


def check_index(root, payload):
    """Compare every staged blob ID against the exact audited bytes, without reading remotes."""
    import subprocess
    if not (root/".git").is_dir() or (root/".git").is_symlink():
        raise ValueError("use a new standalone repository")
    command=["git","--no-replace-objects","-c","core.fsmonitor=false",
             "-c","core.hooksPath=/dev/null","ls-files","--stage","-z"]
    env={"PATH":os.defpath,"GIT_CONFIG_NOSYSTEM":"1","GIT_CONFIG_GLOBAL":os.devnull,
         "GIT_NO_LAZY_FETCH":"1","GIT_OPTIONAL_LOCKS":"0","GIT_TERMINAL_PROMPT":"0"}
    if os.name == "nt":
        env.update(SystemRoot=os.environ["SystemRoot"], PATH=os.environ["PATH"])
    raw=subprocess.check_output(command,cwd=root,env=env)
    seen=set()
    for entry in raw.split(b"\0"):
        if not entry:
            continue
        header,key=entry.split(b"\t",1)
        mode,oid,stage=header.split()
        name=key.decode("utf-8")
        if name not in payload or name in seen or stage!=b"0" or mode!=b"100644":
            raise ValueError("unexpected staged entry")
        data=payload[name]
        obj=b"blob "+str(len(data)).encode()+b"\0"+data
        digest=hashlib.new({40:"sha1",64:"sha256"}[len(oid)],obj,usedforsecurity=False)
        if digest.hexdigest().encode()!=oid:
            raise ValueError("staged data differs from audited files")
        seen.add(name)
    if seen!=set(payload):
        raise ValueError("incomplete Git index")


def build(dest, payload):
    if dest != dest.resolve() or ROOT in dest.parents or dest.suffix != ".zip":
        raise ValueError("choose a new canonical ZIP path outside the source tree")
    with dest.open("xb") as stream, zipfile.ZipFile(stream, "w") as archive:
        for name in sorted(payload):
            entry = zipfile.ZipInfo(ARCHIVE_ROOT + name)
            entry.create_system = 3  # Fixed Unix metadata for the stored mode on every host.
            entry.external_attr = 0o100600 << 16
            archive.writestr(entry, payload[name], compress_type=zipfile.ZIP_DEFLATED)
    with zipfile.ZipFile(dest) as archive:
        if archive.testzip() is not None or len(archive.namelist()) != len(payload):
            raise ValueError("release verification failed")
        for key, data in payload.items():
            if archive.read(ARCHIVE_ROOT + key) != data:
                raise ValueError("content mismatch")
    print("ZIP SHA-256", hashlib.sha256(dest.read_bytes()).hexdigest())


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["check", "build", "staged"])
    parser.add_argument("destination", nargs="?", type=Path)
    args = parser.parse_args()
    if (args.command == "build") != bool(args.destination):
        parser.error("build requires a new ZIP path, check takes no arguments")
    files = collect(ROOT)
    print("Reviewed file list:", len(files), "UTF-8 files. Manual privacy review still required.")
    if args.command=="staged":
        check_index(ROOT,files)
        print("Staged content matches. Review history, commit and author metadata separately.")
    if args.destination:
        build(args.destination.absolute(), files)
