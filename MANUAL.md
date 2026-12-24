# Use Kinship Research Kit without a skill or an AI agent

[Overview](README.md) · [Русский](MANUAL.ru.md) · [Reference](GUIDE.en.md) · [Security](SECURITY.md)

You remember seeing a surname in a parish register. Which book and page? Use Kit to search a transcription, open the exact line and leave yourself a question for the next archive visit. You need Python, a terminal and a text editor. No account, API key, AI assistant or internet connection is required. You decide what a document proves. Keep editing your family tree in your genealogy program.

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

**An empty workspace in RC.3** may return exit 2 with `ready=false` and `next_action=select_complete_case`. It lacks person and relationship registers. For this specific condition you can continue with local notes if `store verify --live` passes. This does not certify a complete migration.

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

## Backup and restore

Before significant edits and after each session run

```sh
python3 -IB -X utf8 toolkit.py --workspace "$w" store verify --live
python3 -IB -X utf8 toolkit.py --workspace "$w" store backup
```

Keep the SQLite snapshot on separate protected media and record its SHA-256 separately. The snapshot covers managed records, versions, cards and registers. **Back up trees, photographs, PDF files, original folders and other external material separately.** See `materials inspect` and `materials pack` in the [reference](GUIDE.en.md).

Test a restore into an unused directory with the previously saved digest.

```sh
restored="$HOME/Family-Restored"
snapshot='ABSOLUTE_SNAPSHOT_PATH'
hash='SAVED_SNAPSHOT_HASH'
python3 -IB -X utf8 toolkit.py --workspace "$restored" restore "$snapshot" "$hash"
python3 -IB -X utf8 toolkit.py --workspace "$restored" store verify --live
python3 -IB -X utf8 toolkit.py --workspace "$restored" store search "Березов" --literal
```

Check a known entry, its history and the external material before switching. Keep the original folder.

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

- On `STOP`, incorrect hashes or permission failures, stop writing. Check paths, ownership and backups. Never remove lock files.
- For a stale revision check `store status` and `store delta` with the previous revision. Review the changes again.
- For `missing or empty catalog` check whether an index was ever created. Investigate an unexpectedly lost index before creating another.
- With `written=true` and `index_verified=false` the write already happened. Keep the revision and inspect the index before continuing.
- For exit 2 read `next_action`, `exit_reason` and `blockers` when present. Inspect the last exit status with `echo $?` or `$LASTEXITCODE` in PowerShell.

Preserve unexplained changes and restore into a fresh location. Never edit the SQLite file by hand.
