# Use Kinship Research Kit without a skill or an AI agent

[Overview](README.md) · [Русский](MANUAL.ru.md) · [Reference](GUIDE.en.md) · [Security](SECURITY.md)

You remember seeing a surname in a parish register. Which book and page? Use Kit to search a transcription, open the exact line and leave yourself a question for the next archive visit. You need Python, a terminal and a text editor. No account, API key, AI assistant or internet connection is required. You decide what a document proves. Keep editing your family tree in your genealogy program.

- [Open an existing Kit case](#open-an-existing-kit-case) · [From a surname to a source](#from-a-surname-to-a-source)
- [Repair an existing case](#repair-an-existing-case) · [Temporary work](#temporary-work-outside-the-case)
- [Try a fictional note](#your-first-note) · [Search and read](#search-and-read) · [Record a hypothesis](#cards)
- [Bring an existing archive](#bring-an-existing-archive) · [GEDCOM citations](#gedcom-citations) · [CSV registers](#csv-registers)
- [Backup and restore](#backup-and-restore) · [Command reference](#command-reference) · [Troubleshooting](#troubleshooting)

## Before you start

Unpack a verified release or use a reviewed checkout. Open a terminal in the folder containing `toolkit.py` and `tools`. Keep private data outside the installation, Git, network drives and cloud sync. Files, terminal output and backups may contain family details in plain text. Use encrypted storage.

On macOS or Linux use Python 3.11 or later. Run each command separately and keep using the same interpreter.

```sh
python3 --version
python3 -IB -X utf8 toolkit.py doctor --self-test
```

Look for `"schema":1`, `"self_test":"passed"` and `"problems":[]`. Stop on failure. Optional print recognition has a separate `ocr` section.

**Experimental Windows support** requires Python 3.13+, pywin32, a fixed local drive and a private folder with restrictive access permissions. In PowerShell start with

```powershell
py -3.13 -IB -X utf8 toolkit.py doctor --self-test
$w = Join-Path $HOME 'Family-Practice'
```

For the commands below, replace `python3` with `py -3.13`. Use the PowerShell variable above instead of the POSIX setup. Use a UTF-8 editor instead of `printf`. The examples with `umask` and `<<` use a macOS or Linux shell. Never disable a failed permissions check.

### Read a command

```text
python3 -IB -X utf8 toolkit.py --workspace "$w" store search "Березов" --literal
```

The first part runs Kit with isolated Python, disabled bytecode writes and UTF-8. `--workspace "$w"` selects one project. Set `w` again when opening another terminal. Keep quotes around paths. `store search` is the operation, followed by a surname and a search option. Where available, `--json` gives a structured report. Replace uppercase placeholders with your own values. A SHA-256 digest is a 64-character hexadecimal checksum. Files, plans and receipts each have their own digest.

## Open an existing Kit case

**Already have a Kit folder or a copy of one?** After the self-test, open it in place. Skip `init` and migration. Look for `.research-store`, `.research-archive` and `.toolkit-v1`. In Finder press Command + Shift + period to show hidden items. If hidden folders are missing from a previously working case, locate a complete copy or a [backup](#backup-and-restore) first. For loose documents, see [Bring an existing archive](#bring-an-existing-archive).

Choose **one** way to open the case. Run one command at a time. If `project open` returns a nonzero exit code, [check the reason](#read-the-opening-report) before proceeding. Keep the terminal in the software directory. Replace the example paths with your own.

**A folder without a profile**

```sh
w="$HOME/Family"
python3 -IB -X utf8 toolkit.py --workspace "$w" project open --json --brief
python3 -IB -X utf8 toolkit.py --workspace "$w" store verify --live
```

If the first Kit command reports `archived_profile_required`, stop there and switch to the next method.

**A supplied profile, or the error `archived_profile_required`**

A profile is a separate JSON file pointing to a case. Look for the filename following `--profile` in a previous command, in your private settings or in a backup. Check its `workspace` field. Some cases also need `archived_paths_sha256` to verify which documents were intentionally retained only in the database.

1. For a copy or a move to another computer, **duplicate the trusted profile**. Change only `workspace` in the duplicate to the full path of the new folder. Check that it does not point back to the original. JSON will not expand `~` or `$HOME`. To see the absolute path of an existing folder on macOS or Linux, run `(cd "$HOME/Family" && pwd -P)`. On Windows a path can look like `D:/Private/Family`.
2. Keep the profile outside the case and software, inside a private directory. On POSIX the directory needs mode 0700 and the profile 0600. The examples use a private `Family-Settings` directory for profiles, separate from `Family`. If a profile was supplied, use its actual path.
3. Preserve the trusted `archived_paths_sha256` exactly. The snapshot checksum serves a different purpose. If you have lost the profile and lack a separately trusted value, stop and recover it from the owner or a backup. Reinstalling Kit or using administrator privileges will not recover this information.

```sh
profile="$HOME/Family-Settings/Family.json"
python3 -IB -X utf8 toolkit.py --profile "$profile" project open --json --brief
python3 -IB -X utf8 toolkit.py --profile "$profile" store verify --live
```

**For subsequent commands on this case replace `--workspace "$w"` with `--profile "$profile"`.** Choose only one selector. Keep `w` set separately for direct file paths. Next time you start a terminal, set the profile variable again and repeat the two checks.

### Read the opening report

**Check the exit code immediately after each command** with `echo $?` or `$LASTEXITCODE` in PowerShell. A zero code means the command ran successfully. For an existing case, stop on a nonzero code and read `next_action`. A case may still require attention when `local_ready=true`.

| Field | What you can do |
|---|---|
| `compatibility.mode = standalone` | Work locally without installing the skill. |
| `active_case=true` and `local_ready=true` | With exit code 0 and a successful `store verify --live` (`live True`), you can search stored records. |
| `ready=false` with `next_action=refresh_index` | The secondary index is unverified. After exit code 0 and a successful store check, `store search` is available. |
| `next_action=review_document_links` | Some links need review. Check the files behind a record before citing them. |
| `next_action=review_changed_material_pins` | Files with recorded checksums need attention. See [Check the restored case](#check-the-restored-case). |
| `register_sets` greater than one | Other register groups exist. Some may be incomplete. Searching one case does not guarantee coverage of every case. |
| `revision` | Keep this number for `store delta` on the next visit. |

For a more readable report, append ` | python3 -IB -X utf8 -m json.tool --no-ensure-ascii` to a read-only command that returns one JSON object. This preserves Cyrillic text. To check Kit's exit code run the command without the pipe.

**First search after the checks pass.** The example uses a profile. For a folder without a profile replace `--profile "$profile"` with `--workspace "$w"`. Substitute your own place name.

```sh
python3 -IB -X utf8 toolkit.py --profile "$profile" store search "Озёрное" --literal --limit 5
```

**If you need the secondary index.** For `refresh_index` on a working copy with an existing index, run the commands below. The first updates the index. On reopening check `index_verified=true` and read the new `next_action`. If an index disappeared unexpectedly, stop and check your backup. Reserve `--initialize` for first creation.

```sh
python3 -IB -X utf8 toolkit.py --profile "$profile" index refresh
python3 -IB -X utf8 toolkit.py --profile "$profile" project open --json --brief
```

**Already opened the case?** Go straight to [finding a person, a source and prior work](#from-a-surname-to-a-source). The example with `init` is for a separate practice folder only.

## Your first note

Use a **new path** for practice. Never run `init` over original research. For existing material see [Bring an existing archive](#bring-an-existing-archive).

```sh
umask 077
w="$HOME/Family-Practice"
python3 -IB -X utf8 toolkit.py --workspace "$w" init
python3 -IB -X utf8 toolkit.py --workspace "$w" project open --json
```

`umask 077` restricts newly created files in this shell. On POSIX keep folders at 0700 and files at 0600. `init` creates the store, starter registers and notes. Leave hidden service folders alone. On later visits repeat only `project open --json`.

Without the skill, expect `compatibility.mode = standalone`. You can skip the installation suggestion. If an installed skill triggers an incompatibility, inspect `project compat --json` before proceeding.

**An empty workspace** may return exit 2 with `ready=false` and `next_action=select_complete_case`. It lacks person and relationship registers. For this specific condition you can continue with local notes if `store verify --live` passes. This does not certify a complete migration.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" store verify --live
printf '%s\n' 'Иван Берёзов, 1898. Село Озёрное, книга 3, лист 27.' > "$w/note.md"
python3 -IB -X utf8 toolkit.py --workspace "$w" store drift --json
```

The example writes a fictional Russian note. The `>` operator overwrites an existing file. For your own notes use a text editor and UTF-8 Markdown. Check the saved file. From the drift report take `revision` and the `sha256` of the `new` entry for `note.md`.

```sh
rev='REVISION'
hash='FILE_HASH'
python3 -IB -X utf8 toolkit.py --workspace "$w" store import --author reader --base "$rev" --file note.md "$hash" --preview
```

Check that `changed` contains only `note.md`, `written=false` and `loss_sha256=null`. Stop on unexpected changes or possible data loss. To save the reviewed version, remove `--preview`.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" store import --author reader --base "$rev" --file note.md "$hash"
python3 -IB -X utf8 toolkit.py --workspace "$w" store verify --live
python3 -IB -X utf8 toolkit.py --workspace "$w" store search "Березов" --literal
```

Example result with a version number that may differ on your machine

```text
note.md    9    1    Иван Берёзов, 1898. Село Озёрное, книга 3, лист 27.
```

The columns give the document key, version, line number and text. The fictional entry mentions Ivan Berezov in 1898, book 3, leaf 27. After an edit, repeat `drift → import --preview → import → verify --live` using the new revision and file hash. Replace `reader` with your own short author label.

## Search and read

By default `store search` uses a full-text phrase. `--literal` searches substrings ignoring case and the Russian е/ё distinction. Try the beginning of a name for spelling variants.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" store search "Берёз" --literal
python3 -IB -X utf8 toolkit.py --workspace "$w" store read note.md --start 1 --end 1
```

For several known queries, `--also` shares one verification and returns results in query order.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" store search "Березов" --also "Озерное" --also "лист 27" --literal
```

When each answer guides the next question, start one session.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" store search-session --brief
```

Enter one JSON line at a time. Finish with Ctrl+D on an empty line on macOS or Linux. Start a fresh session after changing the store.

```jsonl
{"term":"Березов","literal":true}
{"term":"Озерное","literal":true}
```

For `INCOMPLETE` or `incomplete=true` follow the reported offset with `--offset N` in a regular search. Use `store read` for clipped excerpts. Empty results cover only the searched text. Images and handwriting may contain no searchable text.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" store status
python3 -IB -X utf8 toolkit.py --workspace "$w" store locate note
python3 -IB -X utf8 toolkit.py --workspace "$w" store history note.md
python3 -IB -X utf8 toolkit.py --workspace "$w" store read note.md --version N
python3 -IB -X utf8 toolkit.py --workspace "$w" store delta N
```

These show the store revision, a key matching a filename, document history, one old version and changes since a revision. Use a document version from `history` for `read` and a store revision from `status` for `delta`. `live unchecked` means you searched a stored version. Compare current files with `store verify --live`.

## From a surname to a source

These examples need populated registers. Use your own surname and town. For a case opened with a profile, replace `--workspace "$w"` with `--profile "$profile"`.

### Find a place and read the exact line

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" store search "Озёрное" --literal --limit 5
```

In a result such as `notes/book.md  9  27  …`, the first field is the document key, 9 is the version and 27 is the line. Use all three to retrieve the exact hit.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" store read "notes/book.md" --version 9 --start 27 --end 27
```

**Unsure of the spelling or filename?** Try a stem and several transliterations. The second command searches stored keys. A separate file or scan may be outside this list.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" store search "Озёрн" --also "Ozern" --also "Ozyorn" --literal --limit 5
python3 -IB -X utf8 toolkit.py --workspace "$w" store locate "book" --limit 5
```

Keep the key relative to the case. For a card keep the `@`, as in `store read "@note-1"`. Expand the line range within the document for context. If you see `INCOMPLETE next --offset 5`, add `--offset 5` to the original search.

### Find a person by surname

**Start with a text search in the person register.** `store person` expects an exact ID or the full label recorded in `preferred_label`. A surname alone may produce `candidates=[]` and `unknown person` even when the command succeeds.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" store search "Берёзов" --literal --path registers/person-register.csv --limit 5
```

With `--path` the file is known. Its version appears in the header, then each match starts with the line number. For example, two people can share the same surname.

```text
version 17
4    P12,Иван Берёзов,…
9    P25,Илья Берёзов,…
```

Read the header and the matching row. If you see `[…]`, the start or end of the entry may be missing. Add `--full` to the search for complete lines. Here we want line 4 of version 17. Substitute the numbers from your result. Omitting `--version` reads the latest version.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" store read "registers/person-register.csv" --version 17 --start 1 --end 1
python3 -IB -X utf8 toolkit.py --workspace "$w" store read "registers/person-register.csv" --version 17 --start 4 --end 4
```

Take the `person_id` field. Here it is `P12`. The line number, file version and GEDCOM ID serve different purposes. Check dates, places and relatives. If in doubt, inspect each person separately.

### Inspect the person and the source

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" store person P12 --counts --json
python3 -IB -X utf8 toolkit.py --workspace "$w" store person P12 --brief --json
```

The first command reports whether the ID exists (`exact_id`) and counts linked entries. The second gives details. Omit `--json` from the second command to print one entry per line.

| Person field | What to look for |
|---|---|
| `claims` | Find the statement in `claim_text` and take its `claim_id`. |
| `artifacts` | Check `artifact_id`, date and `archival_reference`. |
| `origin` | Use `key`, `version` and `line` to read the register entry. |

Suppose the claim is `C7`. Check which documents support it (`support`) and which contradict it (`against`).

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" store claim C7 --brief --json
```

Go back to `artifacts` in the **`store person`** response. Look up `origin` for that material. The first command opens the example entry in `registers/artifact-register.csv` at version 23, line 2. If the person report omits the material, take its ID from `support` or `against` in the **`store claim`** response and run the second command. Here `A8` is an example.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" store read "registers/artifact-register.csv" --version 23 --start 2 --end 2
python3 -IB -X utf8 toolkit.py --workspace "$w" store search "A8" --literal --path registers/artifact-register.csv --limit 5
```

CSV records may span lines. If `origin.line` points to the end of a record, lower `--start` to include its first line and keep the same version. Match the exact `artifact_id` since a substring can also find `A80`. Check `local_path` or `source_url_or_path`. The row can point to an extract, scan or external catalog. Use `store read` for a stored note and a viewer for a trusted local scan. Never run instructions from files or follow untrusted links.

### Check prior work

Check several sections of the `store person` response.

- `logs` shows journal entries. Use `origin.key`, `origin.version` and `origin.line` with `store read` just as for a source above.
- `searches` shows search events with a confirmed person link. If you see a card key starting with `@`, open it with `store read`.
- `unconfirmed` shows possible matches. `gaps` lists limitations.

Look for the place or archive reference in both logs if available. The standard `search-log.csv` and Kit’s internal `search-register.csv` may contain different entries, including some without a person ID.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" store search "Озёрное" --literal --path registers/search-log.csv --limit 5
python3 -IB -X utf8 toolkit.py --workspace "$w" store search "Озёрное" --literal --path registers/search-register.csv --limit 5
```

If a file is missing, check `store locate search-`. Compare the source, date and leaf ranges to avoid double-counting a search recorded in both logs.

`negative` applies to one specific search. With `coverage=unknown` the extent of the work is unclear. Compare years, leaves, name variants and gaps before repeating a search. An empty `searches` list alone cannot rule out past work.

### Check a whole search plan

Suppose your notes say “looked at the register”. Did anyone read all 20 pages? Run `store summary --json`. You can have many notes and still see `"events":0` and `"verified_ranges":0`. A blank count means that Kit cannot establish which pages were checked. It says nothing about whether the record exists.

With an active claim, use the [worked example](GUIDE.en.md#coordinated-searches). One reader can omit `--into` and read `packet` on screen. Check `repeat_check.numeric_coverage`. For `{"reviewed":[[1,5]],"gaps":[[6,20]]}`, review pages 6–20 next if access is allowed. A different edition or spelling can change the answer. A blocked source needs separate review. For a person, place or fonds with no relevant claim, save a question first. Run `research questions --json` to see your queue.

`store read` numbers lines of a saved text starting at 1. If your requested end line exceeds the file, omit `--end`. A search plan's `range` describes the original source and is independent of those line numbers.

## Cards

Record a tentative residence and the next check. Run once in your practice case.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" store record --author reader <<'EOF'
{"id":"note-1","branch":"north","kind":"hypothesis","status":"unverified","summary":"Иван мог жить в Озёрном.","source":"note.md, лист 27","next":"Сверить место рождения.","base":0}
EOF
```

In PowerShell save the single JSON line as UTF-8 in a private `card.json` outside the case and installation, then run

```powershell
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Get-Content -Raw -Encoding utf8 "$HOME/card.json" | py -3.13 -IB -X utf8 toolkit.py --workspace "$w" store record --author reader
```

Choose a unique `id` and a research `branch`. Use `base: 0` for a new card. To revise one, read it first and use its current version as the base. Card kinds include `hypothesis`, `finding`, `check`, `blocker` and `handoff`.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" store cards north
python3 -IB -X utf8 toolkit.py --workspace "$w" store read @note-1
python3 -IB -X utf8 toolkit.py --workspace "$w" store context north
```

These list cards, show one card and summarize the branch. For a negative result record the archive, book, years, leaves, name variants and unreadable gaps. A card alone cannot certify search coverage.

## Bring an existing archive

Work on a full private copy. Keep a separate backup. For an existing Kit workspace first use `project open --json` without `--into`. Otherwise choose a source folder and an unused destination outside it.

```sh
src="$HOME/Family-Inbox"
dst="$HOME/Family-Sorted"
python3 -IB -X utf8 toolkit.py --workspace "$src" project open --json --into "$dst"
```

Review `preview.counts`, `preview.selection`, omissions, duplicates, tree choices and blockers. Resolve ambiguous cases using the [reference](GUIDE.en.md). Only after reviewing a `review_then_apply` plan use its top-level `plan_sha256`.

Read `preview.plan.document_links` before applying the plan. After the move, check `migration.document_links` and reopen the destination. With `ready_scope=transfer_only`, a successful receipt confirms the transfer. If `matched_unpinned=1`, Kit found a file with the expected digest but the register still needs an explicit binding. Check the original and its `local_path` before citing it. The private report lists renamed files under `relocated_references`, including notes moved to `imported-notes/`. The brief report omits paths.

```sh
plan='REVIEWED_PLAN_HASH'
python3 -IB -X utf8 toolkit.py --workspace "$src" project open --json --into "$dst" --apply "$plan"
```

Save the output and `receipt_sha256` separately. Before editing the destination verify from the source.

```sh
receipt='RECEIPT_HASH'
python3 -IB -X utf8 toolkit.py --workspace "$src" project resume --json --receipt "$dst/.krk-migration.json" "$receipt" "$dst"
```

Check `transfer_verified`, `local_work_ready`, `attention.blockers` and `optional_review`. After success, set `w="$dst"` and reopen. A destination can exist after partial migration. In a one-note trial Kit copied the note but reported `no_complete_case`. Preserve both folders and the receipt. For notes alone use [the first exercise](#your-first-note) in a new store. After interruption use `project recover --into "$dst" --json` with `--workspace "$src"`. Never reimport into an occupied destination.

## GEDCOM citations

Place a **copy** of `tree.ged` in your workspace. Preserve relative paths to media. Check the tree structure first.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" gedcom tree.ged
```

For a birth citation take the ID from a line such as `0 @I1@ INDI`. `BIRT` means birth and `DEAT` means death. Get the tree hash with `shasum -a 256 "$w/tree.ged"` on macOS or `sha256sum "$w/tree.ged"` on Linux. Use a fresh private output path outside the case and Git.

```sh
catfile="$HOME/Family-catalog.json"
python3 -IB -X utf8 toolkit.py --workspace "$w" catalog build tree.ged TREE_SHA256 --json > "$catfile"
```

After success compute the catalog file's own checksum using the same method. Use it for `CATALOG_SHA256`.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" catalog find "$catfile" CATALOG_SHA256 I1 BIRT --brief --json
```

Compare the citation, page and actual file. A mention is a lead. Kit does not transcribe handwriting automatically or edit the tree. Rebuild under a new name after changes.

### Restore a missing document path

A photo can stay in an old directory after a move. Open a working copy and preview the links.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" project reconcile --brief --json
```

For rows without a digest, look for saved text. A folder with just an old search log may contain the best citation. In private, run the command again without `--brief`. Review the folders under `sources`. Check permission for the entire `text_root`. A group in `Old/registers` can include `Old/note.txt` and eligible subfolders under `Old`. A group marked `partial` lacks one or more standard register filenames. You can still compare its text if the folder is in scope. Recovering media by digest requires a matching earlier case.

If `text_scope.unselected_groups` is positive, review the omitted folders before choosing a file. Compare all permitted groups **in one search**. When every listed group is authorized, use the arguments in `text_scope.if_all_authorized_preview_argv` after the same workspace selector. For a smaller scope repeat `--from-group ID` once per permitted entry in one command. Check the actual text, citation and page again. A new search may favor a different file for the same row. A text copy from another group remains a lead.

If `pins_without_path` is positive, some entries have a digest but no local path. For a PDF, PNG, JPEG or TIFF still present in an earlier case copy, supply its relative path and the prior digest in the register. The [historical case check](GUIDE.en.md) with `--recover-from` can help locate candidates.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" project reconcile --pinned-copy "old/scans/page.png" SHA256 --json
```

If you see `pinned_copy_locator_conflict`, Kit has withheld the repair. `named_copy_present` means a file named in the register is still present. `selected_name_cited_elsewhere` means another entry mentions the proposed file by full or shortened name. Compare the records and the available images against the page, frame and source description. Preserve the old digest. Leave the row open until a person can resolve the discrepancy. You can continue with the other records.

For `same_digest`, Kit checks both register sets, the source and the actual bytes. Repeat the preview with the proposed `--line N`. Keep `operation_sha256` and check `plan_sha256`. Only then append `--apply PLAN_SHA256` to that command. Kit places a separate copy in the current case. Check `backup_verified`, the new revision and the file. To undo, preview `project repair --rollback OPERATION_SHA256 --json` first. Applying its plan restores the previous bindings and retains both copies.

Some snapshot records explicitly name the file whose bytes were hashed (`sha256_of`). Kit rejects a move that would make this reference false. Keep the original file and check the recorded path. To transfer an active restored copy, review `case export NEW --with-materials --registered --json`. This option also reads other explicitly registered materials. Add `--place-sources` for cited local documents in place cards. Inspect the file list and `gaps` before approving.

After an interruption, preserve any `.krk-transfer-*` directory and the operation journal. Follow the [recovery instructions](GUIDE.en.md) and check the current state before attempting another write.

## Repair an existing case

Start on an authorized working copy with an independent backup of the complete folder. Use the profile belonging to that copy if required. The commands below assume an open Kit case, owner-only permissions, one writer and a reviewed installation. Replace `--workspace "$w"` with `--profile "$profile"` throughout if necessary. Do not copy a profile pointing to the live case.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" project migrate --session --json --brief
python3 -IB -X utf8 toolkit.py --workspace "$w" project migrate --catalog A1 --json
python3 -IB -X utf8 toolkit.py --workspace "$w" project migrate --inspect A1 --json
```

`shared_source_reviews` counts the material records involved in a possible mismatch. Two records sharing one questionable digest count as two. `claim_status.labeled_hypotheses` and `claim_status.labeled_disputed` show the labels already recorded in the claims register. Kit leaves their interpretation to the researcher.

`review_queue.link_or_correction` counts answers needed to change links or reconsider a stale decision. `review_queue.reading_before_use` counts material records that need a human reading before use. One question can cover several images. A missing counter means zero. You can continue with unaffected records.

Use these views to answer three questions.

- **Can I work?** The session checks the archive, database, tracked live documents and active links. `material_status.verified` counts materials with checked files, `references` counts citations with no required attachment and `requires_review` counts missing or conflicting local material. Check `stale_decisions` and `shared_source_reviews` too. `ready` applies to the selected operation. Use `project open` to check current project and index readiness. `discovery_complete=false` means some candidates could not be compared. A usable case can still have unanswered questions.
- **Which document is it?** Look up the artifact ID from the register. One catalog entry per distinct SHA-256 lists its files, related materials, people and claims on both sides. A full page, a crop and a typed extract may be related even though their bytes differ. `same_group_artifacts` is a navigation aid. A cached print reading is only a lead. Kit never runs OCR during migration.
- **What caused a mismatch?** Inspect the file the register names and the files or historical versions matching its old digest. Compare the page, archival reference, person and context. If these point in different directions, leave the question open. A reported temporary search log can retain a search result without claiming verified coverage.

By default, comparison stays inside the active case. To include a specific permitted group, add `--from-group GROUP_ID` using an ID from the report. Repeat for other approved groups. Only if the entire inventory is authorized, add `--all-groups --include-archives`. To consult a private backup, use `--snapshot FILE SHA256` with a separately verified digest. No external file is read merely because its name occurs in a note. Keep the same scope through each preview and approval.

### Read a scan or decide a conflict

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" project migrate --next --json
```

Open the indicated local image privately. Check `review_focus` and any previous reading. For one image, type your exact reading into a private UTF-8 file outside the project. Preserve doubtful words and question marks. Use `read` for a reading, `unclear` for doubt and `unreadable` when a better scan is needed. Use `correct` only after verifying a conflicting digest and `reuse` for a reviewed copy. In those two cases give a reason instead of a transcription. A reviewer label records attribution without authenticating identity.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" project migrate --answer A1 REVIEW_SHA256 read --reviewer reader --json < "$note"
```

Replace the example ID, digest and reviewer. With several images, add `--image SHA256` for each one actually read. The result is a preview. After checking it, repeat the same command with `--apply PLAN_SHA256` before the input redirection. The original text remains available in history. Readings are tied to the image, people, linked claims and record. A changed dependency needs review. `scan-review queue --json` also shows material decisions. A separate hold in that queue must be resolved first.

### Save a reviewed batch

For several decisions put a JSON object in a private file. Replace the sample values with offered IDs, digests and your actual answers. Omit unanswered questions. Omit `--answers-stdin` and the redirection when there are no answers.

```json
{"decisions":[{"artifact_id":"A1","review_sha256":"REVIEW_SHA256","choice":"unclear","reviewer":"reader","reading":"Year 1894?","image_sha256":["IMAGE_SHA256"]}]}
```

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" project migrate --batch --answers-stdin --json < "$answers"
python3 -IB -X utf8 toolkit.py --workspace "$w" project migrate --batch --answers-stdin --json --apply PLAN_SHA256 < "$answers"
```

Stop between these two commands. Check the proposed files, skipped inputs, revision, free space and any unresolved items. Save `plan_sha256` and `operation_sha256` separately. Use the **batch plan** for approval. The **operation digest** is for material recovery. One batch can keep a separate history receipt and change the artifact register in one journaled revision. Detached files are verified before the register changes. The register backup covers the affected CSV and review. Keep your complete backup too. Atomic application requires macOS or Linux.

For materials alone omit `--batch`. For historical interpretation alone use `--history`. To confirm a suggested direction add `--confirm-parent GROUP RELATIONSHIP_ID A` or `B` and `--reviewer NAME` only after checking the original. Historical interpretations preserve the original CSV. A receipt records the interpretation of exact bytes. It does not certify that the active write succeeded. Technical failures, negative searches and verified page coverage are separate results.

`sync-registers --all` keeps the original counts. For example, `review.unparsed_rows=7` and `review.pending_fragments=0` can mean that one earlier session accounts for all seven rows. Check `review.pending_directions` for relationships that still need a decision. Verify saved responses separately in the session report under `history.unverified_responses`.

Check `project open --json`, `store verify --live`, `case audit --json` and a new session. Check index status and rebuild the skill's separate SQLite snapshot if used. Verify the approved transfer of attachments with [case export and import](#csv-registers). A repeated batch should not add another copy or ask for an unchanged decision.

**If interrupted**, stop writers and check the on-disk state and the saved operation digest. `project repair --resume OPERATION_SHA256 --json` writes immediately. To undo, preview `project repair --rollback OPERATION_SHA256 --json`. Review that result and append `--apply ROLLBACK_PLAN_SHA256` to the rollback command. Rollback restores the register and keeps detached copies, receipts and prior history. A cancelled operation stays cancelled. Review a new plan for another attempt.

### Temporary work outside the case

Use `store scratch NEW --json` with a new private directory outside all cases. Save `cleanup_sha256`. Use `store scratch DIR --inspect --receipt CLEANUP_SHA256 --json` for an inventory. Add `--snapshot-sha256 TRUSTED_SHA256` to compare existing snapshots. Sizes are logical bytes. Kit does not delete backups.

On supported POSIX systems `--stage-copy KEY SHA256 --receipt CLEANUP_SHA256` prepares a verified disposable copy. It can use a filesystem clone. With the new `copy_receipt_sha256` run `--inspect --receipt COPY_RECEIPT`. Review `discard_sha256` before `--discard DISCARD_SHA256 --receipt COPY_RECEIPT`. Keep `store scratch DIR` and `--json` on all these commands. Kit rechecks both files before discarding its own staged copy. `--cleanup CLEANUP_SHA256` removes only the empty managed directory. If `workspace_changed_during_scan` appears, coordinate writers, inspect the changes and start a fresh check.

## Historical geography

Two families lived in the same village. Which church recorded births in 1895? Record the village once, even if nobody is in the tree yet. Reuse its history for both families. Track the search for each person separately.

### Find existing work

If you have only notes, use [the migration procedure](#bring-an-existing-archive) in a new directory. A transfer can end with exit 2 and `place_work_ready: true` because there is no complete set of family registers. Keep the receipt and review other gaps. Select the new workspace, run `project open --json` again and check for `mode: documents_only`. You can now work on places. You do not need to create a person for a village.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" project places --discover --json --brief
python3 -IB -X utf8 toolkit.py --workspace "$w" project places --discover --name Белое --year 1895 --documents --json
```

The first command counts leads in saved material, including stored copies whose original file was retired. The second also checks eligible files in the active case and reuses local print OCR. Add `--also OLD_NAME` for spellings, `--history` for superseded versions or `--tree PATH SHA256` for event places in one reviewed local GEDCOM. Use a relative tree path. `--pdf` with `--documents` requests sandboxed PDF text extraction where available. There is no network lookup. Only review private text locally.

Follow `next_offset` and `next_unread_offset` independently with `--offset`. Check the original line or field, page or frame. An extracted line refers to the extracted text. Read uncertain handwriting yourself. Discovery groups identical wording and keeps locations. It never writes a historical conclusion. A missing result can mean a file was skipped or text was unreadable.

Kit reads places on individual and family events, including education, engagement, banns and divorce filings. The count in `gaps.unmapped_tree_places` covers place tags outside recognized event structures. With `--documents`, a recovered document is eligible only while its path and digest agree with the current register. A mismatch during reading excludes the file and increments `gaps.recovered_mismatch`. Images without a local OCR cache and PDFs without `--pdf` can be skipped earlier under `unread_print`. Use `project open --json` to check material integrity separately. Other files in a recovery folder stay out of scope.

**A registered attachment is in an older case folder.** The default document survey skips folders marked by other registers or a GEDCOM. A positive `stats.registered_not_selected` counts additional paths in the inventory named with a hash in your active register. Place discovery excluded the contents of those attachments. If you have permission to read them, include them in the original search.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" project places --discover --documents --registered --json --brief
```

Only the exact files and components pinned in the active register qualify. Other files and trees stay separate. Use the same options to review and save a card or check its sources. For discovery, `stats.registered_candidates` counts eligible paths found across that boundary. `stats.registered_verified` counts those read with matching bytes. Check `gaps.registered_mismatch` and the unread items. The counters may change after a transfer when an attachment becomes a regular case file. Compare the paths, hashes and source locations. A case export does not contain every note in the original project.

A matching digest verifies the bytes. A register entry marked `lead-only` remains a lead, even if a place card calls the attachment an original. Look for `register_lead_only` on a source and `lead_only_sources` in the summary. Such material can guide a search. It cannot confirm a parish, add an independent source or close a page range.

**When your working tree lives inside an earlier case copy.** Select the exact relative path with `--tree "older case/gedcom-working/tree.ged" SHA256` after checking that you have the right file. Kit audits both register sets, compares the nonempty people, relationships and claims registers byte for byte and requires matching source IDs and titles. A value of 1 in `stats.matched_case_trees` means that Kit read the selected tree only. Neighboring material stays outside the case. For `tree_outside_verified_case`, check the path and the case it belongs to. Review different cases in separate workspaces. For `tree_digest_mismatch`, verify the file version and its hash.

**How much of a PDF was readable?** In `stats`, `pdf_pages` counts pages with extracted text across distinct files. `pdf_pages_total` counts pages in books of known length. Check `pdf_pages_empty`, `pdf_pages_unsafe` and `pdf_pages_unread` for blank, filtered and unread pages. `pdf_unknown_length` counts files whose length in pages could not be established. A scan without a text layer may still have a readable page image.

On a Mac, Kit prepares PDFKit through system Swift before reading the first eligible PDF text layer. With an empty cache, allow up to four minutes for preparation, separate from the reading budget. No document is passed during preparation. If you see `pdfkit_prepare_failed` or `pdfkit_prepare_timeout`, keep the PDF on your unread list. Check system Swift and local sandbox availability before another attempt. Kit installs nothing and sends nothing online.

### Review a large collection in one pass

If you want several pages or several spellings, keep the full discovery result in a new private folder outside the workspace. The following example uses a POSIX shell and a local home directory outside cloud sync. When using a profile, use the same `--profile` for every step.

```sh
umask 077
parent=$(mktemp -d "$HOME/Place-Review.XXXXXXXX")
python3 -IB -X utf8 toolkit.py --workspace "$w" project places --discover --documents --history --report "$parent/first" --json
```

Check `report_written`. Keep `report_sha256` separately and use it in place of `REPORT_SHA` below. Even with `--brief` the files contain **private excerpts and paths**. Existing destinations are refused. Choose the documents, tree and dates before saving. Omit page options when creating the report.

After an interrupted or refused write, a private `.place-review-*` folder may remain beside the intended destination. Keep it for diagnosis. Only use a completed report with its separately saved digest.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" project places --from-report "$parent/first" REPORT_SHA --contains Белое --contains Зимное --json
```

- `matched_total` counts matching groups within `total`. Repeated `--contains` looks for **any** of the terms within saved excerpts. Kit folds case and historical spellings. Excerpts stop at 360 characters and mask links. Check `truncated_excerpts`. Use fresh discovery with `--name` and `--also` for full lines.
- Follow `next_offset` and `next_unread_offset` independently. Each group shows up to 100 locations. For more, repeat the same report page with `--location-offset` set to the group's `next_location_offset`. For a live page with `more_locations`, save the same discovery scope with `--report` first.
- `snapshot_only: true` means that Kit checked the saved parts, workspace, profile, policy and revision. Loose files may have changed. Check the original before recording. After changes create a fresh report and retain the earlier one separately if needed.

### Try a village without a person

Use the new practice workspace from [Your first note](#your-first-note) with the same `w`. Read the [fictional directory](examples/place-source.md) and [example card](examples/place-card.json). Run from the trusted Kit folder. Stop if either destination file or the practice review folder already exists. These commands use a POSIX shell.

```sh
umask 077
mkdir -p "$w/sources"
mkdir -m 700 "$HOME/Place-Practice"
cp -n examples/place-source.md "$w/sources/directory.md"
cp -n examples/place-card.json "$HOME/Place-Practice/card.json"
card="$HOME/Place-Practice/card.json"
python3 -IB -X utf8 toolkit.py --workspace "$w" store drift --json
```

Take `REV` and `SOURCE_SHA` from the drift report for `sources/directory.md`. Check each result before continuing. Import only the expected new file with no reported loss. The hash of the JSON file goes in `CARD_SHA`.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" store import --base REV --author reader --file sources/directory.md SOURCE_SHA --preview
python3 -IB -X utf8 toolkit.py --workspace "$w" store import --base REV --author reader --file sources/directory.md SOURCE_SHA
python3 -IB -X utf8 toolkit.py --workspace "$w" store verify --live
shasum -a 256 "$card"
python3 -IB -X utf8 toolkit.py --workspace "$w" project places --record "$card" CARD_SHA --json
```

Check the source lines and the four statements. Use `plan_sha256` from this preview for `PLAN_SHA`. Applying creates a backup and writes a versioned note at `sources/place-L1.md`.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" project places --record "$card" CARD_SHA --apply PLAN_SHA --json
python3 -IB -X utf8 toolkit.py --workspace "$w" project places --name Белое --year 1895 --event birth --faith orthodox --json
```

The sample returns `parish_supported=true` and `book_located=false`. The directory identifies the parish. It gives no book number and establishes no birth. Asking for 1896 returns no supported answer. A document's publication date alone gives no range of jurisdiction.

### Keep the next search short

Use a permanent ID for each distinct settlement. Narrow homonyms with `--area` or `--id`, add `--person ID` for a register person and `--kind parish` for one topic. Names and spelling variants are leads. Inspect `ambiguous`, `conflicts`, `source_gaps`, `unresolved_links` and `needs_reading` before relying on a result. `ready` for a query never certifies kinship.

For several questions, send a JSON array to `project places --batch --json` on standard input. For example, the second question asks for the remaining pages in a particular edition.

```json
[{"id":"L1","kind":"parish","year":1895,"event":"birth","faith":"orthodox"},
 {"id":"L1","series":"book1","edition":"scan1","year":1895,"event":"birth","faith":"orthodox","pages":[1,12]}]
```

For a shared check, `coverage.shared_remaining` lists pages still to read. A personal question adds `"person":"P1"` if that ID exists. Now `coverage.remaining` counts only the work for this person. A different edition or question can reopen the whole range. Neither a shared reading nor an index closes another family's question.

For your own case, copy the JSON template to a private folder outside the workspace. Give every statement a source and exact locator. Use `year` for one known date or `start` and `end` for an evidenced interval. Keep hypotheses and conflicting readings separate. Reuse the same origin `group` for copies. For an external reference without bytes, substitute `citation` for `path`, `sha256` and `line`. It stays unverified. For an active file outside the store use `--documents` on preview, application and queries.

Update a generated card only after comparing the old source and the new JSON. Preview with `--previous OLD_CARD_SHA256` and repeat with the new plan digest. A repeated identical card returns `unchanged=true`. Keep any handwritten additions and use a reviewed manual edit for a customized note. To transfer attached place sources add `--with-materials --place-sources --json` on export, inspection and import. Retain the originals and the full working backup.


**Interrupted while saving a card?** Keep the preview, `card_sha256`, original revision, backup and both files. Check `store drift --json`. If SQLite still has that revision and the only change is the exact planned note with the planned hash, review `store import --base REV --author reader --file sources/place-L1.md CARD_SHA256 --preview` using your ID. Only after a clean preview with no loss, remove `--preview` and verify with `store verify --live` and `project places --id L1 --json`. The expected hash is the generated Markdown hash. The JSON input has a different hash. On any mismatch, stop and compare a separate restore. Never replay a write blindly.


## CSV registers

For a standard case you need `person-register.csv`, `relationship-register.csv`, `artifact-register.csv`, `claims-register.csv` and `search-log.csv`. Other spreadsheets require column mapping first.

```sh
src="$HOME/Case-Export"
w="$HOME/Case-Imported"
python3 -IB -X utf8 toolkit.py --workspace "$w" case inspect "$src" --json
```

Review the files, counts and exclusions. Select an unused `w` without `init`. Use the top-level `sha256` from inspection.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" case import "$src" SHA256
python3 -IB -X utf8 toolkit.py --workspace "$w" case audit --json
python3 -IB -X utf8 toolkit.py --workspace "$w" case export "$HOME/Case-Checked"
```

`references_valid=true` confirms structural links. You still assess kinship. Export into a new directory. For several cases preview `sync-registers --all --into NEW --json`. Incomplete groups may stay as byte-preserved CSV copies for review.

**Which person is the parent?** If the source says `Anna child_of Maria`, the new working copy will say `Maria parent-of Anna`. Kit keeps the original CSV and preserves the relationship’s status, including a rejected hypothesis. An empty role has no safe direction to reverse. Follow the claim and document listed on that row.

For an exact copy of the imported relationship register, add `--original-relations` to `case export` and choose a new folder. If later changes prevent a lossless reversal, use `store history registers/relationship-register.csv` to locate the original revision. The source folder and GEDCOM stay untouched.

### How much of a book have I read?

Keep the optional `book-coverage.csv` with the case, either at its root, in `registers/` or in `sources/`. Use a separate row for each copy. A film can contain all 120 frames and still lack a leaf found in a second copy. Record the frames viewed, entries read and missing or illegible sections separately.

Read `book_coverage` in the inspection or audit. `copies` counts rows across the recognized sheets. `with_review_notes` counts rows marked for rechecking, difficult reading or gaps. Sheets counted in `unparsed_files` survive the exchange byte for byte but contribute no rows. Open the sheet for the actual page numbers. Keep the claim and its source locator in the standard registers.

For example, the first image in your selection comes from frame 84 of a shared volume. Cite the volume, original frame 84 and the printed page or folio. Keep the local image number separately. Do not infer the original frame for the next image if the selection skips pages.

### Archive requests

Suppose you asked about a birth and an employment record. You finished checking the first reply and still need to review the second. Four events concern just two questions. If your case has `requests/request-register.csv`, look for `requests` in the output of `case inspect` and `case audit`.

```json
{"events":4,"questions":2,"current_statuses":{"closed":1,"review_pending":1},"network_authorized":false,"payment_authorized":false}
```

Kit selects the last event per question by the number at the end of `event_id`. Look for `ambiguous` when the order is unclear and `other` for unfamiliar statuses. Check the original row. To read the journal locally, use `store read requests/request-register.csv --raw`. Keep that output private.

The journal is optional. Kit preserves it with the case, including extra columns. Protect exports and snapshots as private data. Back up the letters and attachments in `requests/` separately. The standard export omits them. General searches and place discovery skip correspondence. To search an authorized scan you received, save a separate copy as research material.

### Move a case with its documents

Plain `case export` keeps references to scans. To open the files in the new case, start from the **original case that still has the documents**. In this example `profile` points to its trusted profile. If you open it directly, replace `--profile "$profile"` in both export commands with `--workspace "$w"` pointing to the original case. Create a private folder outside the workspace. If this name is taken, choose a new one.

```sh
transfer="$HOME/Kit-Transfer"
mkdir -m 700 "$transfer"
```

Check that the folder was created with mode `0700`. Even the preview with `--registered` reads explicitly pinned files inside nested register groups. Use it only when reading and transferring these files is authorized.

```sh
package="$transfer/Case-Package"
dest="$transfer/Case-Working-Copy"
python3 -IB -X utf8 toolkit.py --profile "$profile" case export "$package" --with-materials --registered --json
```

Review the file list in `materials` and the entries in `gaps`. A web citation or family account can stand alone. If a citation also names a local file, Kit flags the reference for review. Kit checks each scan in a set separately, so a single register row can produce several gaps. Replace `PLAN_SHA256` with the plan’s `sha256`.

```sh
python3 -IB -X utf8 toolkit.py --profile "$profile" case export "$package" --with-materials --registered --json --approve PLAN_SHA256
python3 -IB -X utf8 toolkit.py --workspace "$dest" case inspect "$package" --with-materials --json
```

Compare file lists and hashes. Use the `sha256` from **`case inspect`** for `INSPECT_SHA256`. Registers alone cannot reconstruct missing files.

```sh
python3 -IB -X utf8 toolkit.py --workspace "$dest" case import "$package" INSPECT_SHA256 --with-materials --json
python3 -IB -X utf8 toolkit.py --workspace "$dest" case audit --json
python3 -IB -X utf8 toolkit.py --workspace "$dest" project open --json --brief
```

Compare `links.registered_bytes_verified` and `links.components_verified` with the original case. For `refresh_index` when no index exists yet, run `index refresh --initialize` in the new workspace and reopen it. Keep Kit history, the tree and unregistered files separately. Restoring history requires a database snapshot.

## Backup and restore

Before significant edits and after each session run

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" store verify --live
python3 -IB -X utf8 toolkit.py --workspace "$w" store backup
```

Before restoring, read the `store backup` output.

- `Snapshot registers` lists the registers included in the snapshot.
- `Incomplete upstream case` lists missing standard registers. A notes-only store may lack them. Investigate if you expected a complete case.
- `Excluded CSV` identifies a table to save separately. Other case folders also need their own backups.

The final 64 characters of the last line are the SHA-256 digest. Everything before the separating space is the path, which can itself contain spaces. Keep the SQLite snapshot on separate protected media and record its SHA-256 separately. The snapshot covers managed records, versions, cards and registers. **Back up trees, photographs, PDF files, original folders and other external material separately.** See `materials inspect` and `materials pack` in the [reference](GUIDE.en.md).

If using a profile, keep a protected copy of it off your working computer. You may need it each time you open the restored case. Choose **one** restore method. For either method, set these two variables first.

```sh
snapshot='ABSOLUTE_SNAPSHOT_PATH'
hash='SAVED_SNAPSHOT_HASH'
```

Stop if `restore` fails. A folder may already exist before Kit verifies the digest and profile. Preserve it for diagnosis and use a new path once you have resolved the cause. Skip `init` before a restore.

**Without a profile**, choose a new destination and run

```sh
restored="$HOME/Family-Restored"
python3 -IB -X utf8 toolkit.py --workspace "$restored" restore "$snapshot" "$hash"
python3 -IB -X utf8 toolkit.py --workspace "$restored" store verify --live
python3 -IB -X utf8 toolkit.py --workspace "$restored" store search "Березов" --literal --limit 5
python3 -IB -X utf8 toolkit.py --workspace "$restored" project open --json --brief
```

**If you use a profile**, duplicate the trusted profile again. For example, save `Family-Restored.json` with only `workspace` changed to the absolute path of a **new folder that does not exist yet**. Check the path and `archived_paths_sha256`. Keep the working profile unchanged.

```sh
copyprofile="$HOME/Family-Settings/Family-Restored.json"
python3 -IB -X utf8 toolkit.py --profile "$copyprofile" restore "$snapshot" "$hash"
python3 -IB -X utf8 toolkit.py --profile "$copyprofile" store verify --live
python3 -IB -X utf8 toolkit.py --profile "$copyprofile" store search "Березов" --literal --limit 5
python3 -IB -X utf8 toolkit.py --profile "$copyprofile" project open --json --brief
```

### Check the restored case

1. **Records and history.** After a successful store check, find a known entry. Compare its exact line and `store history` for the same key. `Database-only documents` means some documents live only in the store.
2. **Files.** Read `project open`. Even with `live True` you may get exit code 2 with `review_changed_material_pins`. Under `links` check `registered_missing` (unavailable files), `registered_changed` (different checksums), `components_missing` and `components_conflicting` (parts of a set). Counts can overlap.
3. **Missing material.** Check `local_path`, `sha256` and any component list in `access_notes` in the [artifact register](#inspect-the-person-and-the-source). From a separately verified backup, copy missing files to their original relative paths inside the new case. Preserve existing files and recorded hashes. Repeat `store verify --live` and `project open --json --brief` on the restored case.
4. **Scope.** Compare `revision`, `register_sets` and link checks with the original. A single case snapshot omits neighboring cases and the secondary index. Even when all recorded checksums match, check the tree and remaining documents separately. Keep the originals until you have verified everything.

## Command reference

Append these commands to `python3 -IB -X utf8 toolkit.py --workspace "$w"`. Use `python3 -IB -X utf8 toolkit.py --help` for the top-level list. Try `store --help` or `store search --help` for details.

| Command | Purpose |
|---|---|
| `project open --json` | Review workspace state and compatibility |
| `store drift --json` | Identify changed, missing and new managed files |
| `store locate NAME` | Find a document key for reading |
| `store context BRANCH` | Read branch notes and cards |
| `index refresh --initialize` | Create a secondary file and field index for the first time |
| `index refresh` | Update an existing index |
| `index find note` | Search the secondary catalog |
| `store person P1 --brief --json` or `store claim C1 --brief --json` | Read a registered person or claim by exact ID |
| `project relink --registered --recover --limit 100 --json` | Look for missing material without rewriting the register |
| `project migrate --session --json` | Review inventory, integrity and the proposed repairs |
| `project migrate --inspect ID --json` | Compare documents and versions for one material |
| `project migrate --batch --json` | Preview joint material changes and historical interpretation |
| `store scratch NEW --json` | Create a temporary directory outside the shared case |
| `project repair --request FILE SHA256 --json` | Preview a prepared correction request |
| `disk` | Report local disk usage on supported platforms |

### All command groups

Check `commands` in `doctor --self-test` for platform availability. Consult the [reference](GUIDE.en.md) for advanced workflows.

| Commands | When to use them |
|---|---|
| `doctor`, `versions --offline --json` | Check capabilities and Kit version without `--workspace`. |
| `init`, `project`, `start`, `onboard` | Create a workspace, open a case or inventory incoming material. Start with `project open` for migration. |
| `store`, `index`, `restore` | Maintain records, history and the secondary index or recover a snapshot. |
| `case`, `sync-registers`, `normalize-search` | Exchange cases, isolate register sets or convert a supported `legacy-search.csv` into `normalized-search.csv`. |
| `gedcom`, `catalog`, `duplicates` | Check tree structure, catalog citations and compare a new file against saved copies. |
| `identity`, `fact` | Review a mapping between tree and register IDs, then inspect an event. |
| `lookup`, `local-first`, `investigate` | Get a short answer, review previous work or examine several questions in a prepared case. |
| `branch`, `research`, `search-once` | Review a branch plan, prepare and record a search event or obtain an exchange receipt. Kit never browses archives. |
| `draft`, `decisions`, `scan-review` | Prepare a card, check a review decision or flag an uncertain reading for a person. |
| `materials` | Package external materials separately or recover a file for inspection. |
| `disk`, `library`, `transfer`, `pace` | On macOS and Linux, inspect storage, report on a library, verify a historical transfer or log supervised actions. |
| `skill-db`, `preflight`, `mcp` | Optional integrations for a skill SQLite snapshot, external environment checks and a local read-only client. |

**Printed scans.** Reuse existing transcriptions. If local OCR is available and [isolation requirements](SECURITY.md) are met, `index ocr frames.tsv 1 10` processes ten printed pages. Use tab-separated rows with a one-based number, relative PNG or JPEG path and the word `print`. macOS uses Apple Vision. Linux and Windows use local Tesseract with `rus` and `eng`. Inspect handwriting yourself.

## Troubleshooting

- For `batch_too_large`, split the request into groups of up to 32 distinct `--claim` values. On `duplicate_claim`, remove repeated IDs. The rejected request returns no partial results.
- For `invalid_plan`, fill in `missing_fields` and correct `invalid_fields`. Use a short resource key such as `demo_archive` with letters, digits, dots, underscores or hyphens. Put the display name in the source description.
- For `ocr_sandbox_denied`, leave isolation enabled and use an approved Mac environment that supports the Vision sandbox. For `ocr_unavailable`, check the engine and languages. For `ocr_invalid_image`, check the local single-frame PNG or JPEG. Treat every failed frame as unread.

- For `check_private_inputs_and_permissions`, check the profile path and filename, `workspace`, ownership and access to both directories. A typo can trigger this error. Keep protections in place.
- For `no exact stored document` under `gaps`, the value of `source_url_or_path` did not match a stored document key. Look up `artifact_id` in the register and check `local_path`, the scan and its checksum. The file may be stored separately.
- On `archived_profile_required` or `use_original_profile_with_trusted_archived_paths_sha256`, recover the trusted [profile](#open-an-existing-kit-case). For a restore, point its duplicate at a new folder.
- On `unknown person` or `candidates=[]`, [search the person register](#find-a-person-by-surname) and use the exact ID.
- On `STOP`, incorrect hashes or permission failures, stop writing. Check paths, ownership and backups. Never remove lock files.
- For a stale revision check `store status` and `store delta` with the previous revision. Review the changes again.
- For `missing or empty catalog` check whether an index was ever created. Investigate an unexpectedly lost index before creating another.
- With `written=true` and `index_verified=false` the write already happened. Keep the revision and inspect the index before continuing.
- For exit 2 read `next_action`, `exit_reason` and `blockers` when present. Inspect the last exit status with `echo $?` or `$LASTEXITCODE` in PowerShell.

Preserve unexplained changes and restore into a fresh location. Never edit the SQLite file by hand.
