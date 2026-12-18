# Security boundary

This is offline software for one trusted OS account on a private local filesystem. Use POSIX permissions on macOS and Linux. Experimental native Windows requires Python 3.13+, pywin32, a fixed local drive and restrictive ACLs. Reject links and reparse points. Stop if a required guard is unavailable. Keep source code, private data and independent backup media separate. No built-in network client, telemetry, browser automation, upload, auto-update or external tree writer. Python audit hooks reduce accidental socket use. They cannot sandbox hostile code. The optional Apple Vision subprocess requires the network-denying macOS sandbox. Do not weaken it. On Windows and Linux the optional Tesseract process receives image bytes on stdin and uses local language files. It runs outside Python audit hooks without a built-in network sandbox. Use only a trusted installation. If policy requires sandbox isolation, skip this adapter unless the host enforces it. Review code and optional skills before use.

## Source and session policy

Default deny. No network research without explicit owner authorization. Owner exclusions are permanent until lifted, including all subdomains, DNS, redirects, mirrors, intermediaries and alternate addresses. Apply private restrictions before any access. Never open suspected matches for excluded sources. Owner-only archives remain manual on every platform. Keep private restrictions outside Git and releases. Missing, changed or unverifiable required rules mean STOP. Offline owner-provided copies are permitted within scope.

Classify the operator and section before any navigation. Public login services, regional state archives, federal archives and federal libraries hosting their own digital collections require active owner supervision. Unknowns require the same controls. Open third-party platforms displaying state scans remain open sources unless exclusions apply. Check terms, earlier work and current blocks first. No payments, account creation, private chats, impersonation, guessed routes, enumeration, bulk sweeps, hidden requests or unattended retries. One stream. Only the owner signs in. Never send family files to third parties.

For supervised actions require one lead, one visible built-in browser tab and the owner present and able to stop. Safari only after technical failure with the same supervision. No subagents, concurrent owner navigation, scripts, APIs, developer tools, direct links via external services, cookie transfers or automation. Stop when the owner leaves, the channel fails or the result is uncertain. No resubmission. Check and record one fully loaded result at a time. Never use an open service to bypass a restriction.

Zero CAPTCHA attempts. At a challenge, unexpected protection page, 403, 429, provider notice or warning, immediately stop affected access for everyone. Block before ending the action, notify the owner and coordinator and keep it blocked pending manual review. On provider notice or uncertain coordination stop all network work. Never refresh, switch channels or delegate a challenge. No automated unblock. Log only local and UTC times, anonymous task ID, source class and reason in a private incident log. Do not save challenge content.

## Shared guard

The optional pace tool tracks manual decisions. It cannot police a browser, authenticate approvals or prevent off-tool actions. It uses one persistent journal per OS owner, independent of workspaces. Never split the journal between accounts or machines. Never replace, reset or delete it to clear a block. At first installation only, run `python3 -IB toolkit.py pace init` to create a STOP journal. A missing or malformed journal after setup requires manual investigation. No hidden recovery.

1. Check `pace status`. Only the coordinator after explicit session approval may run `pace supervise SESSION --owner-approved`. The flag records an assertion.
2. Before one authorized action run `pace begin SESSION browser-use open`. Channels are browser-use and Safari. Actions are open, search, next, document, download and other. Use pseudonymous IDs. Refusal means no action and no polling.
3. After review or cancellation run `pace end SESSION`. On restriction first run `pace block SESSION`. Run `pace stop` when done or interrupted. STOP preserves outstanding actions and blocks. Explicitly end any cancelled action. Never resume automatically.
4. At least 15 seconds after the last completed action, at most 20 starts per rolling 10 minutes. Apply stricter service limits. These ceilings are not goals. Never use timers to restart.

## Storage and recovery

Data is plaintext, including WAL, indexes, caches, stdout, logs and snapshots. Use encrypted storage, private terminal sessions and restricted backups. Deny untrusted writers, shared temporary paths, network mounts and sync tools. Store only local references in cards. Credential detection is partial. Keep secrets out of documents, paths, command arguments and evidence. Treat terminal output and exports as sensitive.

SHA-256 detects drift when compared against trusted values. It cannot authenticate a maliciously rewritten installation or protect against an attacker with the same account. Keep snapshot digests separately. Restore only trusted snapshots. Reject links and changed permissions. Stop on failed verification, interrupted creation or unexplained drift. Preserve failed directories privately for diagnosis. Recover into a fresh path. Never remove lock or journal files to force access.

Report possible issues privately to the maintainer using synthetic reproductions. Do not include live records, local paths, access details or screenshots.

On POSIX keep managed files and profiles owner-only (0600). Restrict their enclosing directories to 0700. Resolve unexpected permission changes manually before resuming. Normal terminal output escapes control sequences. Raw exports are sensitive and must use private redirection. The journal requires the OS account home. Only the exact approved session identifier can begin a supervised action. For an older session without an identifier, stop and close pending actions before obtaining a new approval. Keep all existing blocks and history.
