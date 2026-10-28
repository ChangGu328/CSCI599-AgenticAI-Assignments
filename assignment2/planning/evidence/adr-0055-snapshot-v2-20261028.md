# ADR 0055: M7 Review Fixes (K1 to K38) and Corrections to Earlier M7 Records

- Captured at (UTC): 2026-10-28T02:07:50.629068+00:00
- Status: agent decisions within the coordinator's instruction
  ([prompt record](../prompts/2026-10-28T013303Z-m7-coordinator-review-966e939-fix-instructions.md))
  and the owner's M7 decisions (ADR 0050, ADR 0053,
  [keyed runs](../prompts/2026-10-27T233327Z-m6-m7-budget-r24-firestore-approval.md)).
  This ADR supersedes the statements listed under "Corrections"; the hashed
  evidence files they appear in stay unchanged.
- Relevant milestone: M7. Requirements DEP-03, DEP-10, UI-08, SEC-01; checks T-CON-01,
  T-CON-02, T-SEC-02 (image part).
- Input: the coordinator's independent export check and adversarial review of
  `966e939` (findings K1 to K38, kept outside the repository). Each fix below has a
  test or probe that fails on the code before it, and each fix commit names its K IDs.

## Decisions

1. **An init is PID 1 (K1, K9).** The kernel drops a signal sent to a namespace's
   PID 1 that has no handler, and uvicorn installs its SIGTERM handler only after
   importing the app (about 2 s), so a SIGTERM during startup was lost until SIGKILL.
   The image now installs `tini=0.19.0-3+b8` (the same version on amd64 and arm64)
   and runs `ENTRYPOINT ["/usr/bin/tini", "-e", "143", "--"]`. `-e 143` maps uvicorn's
   re-raised SIGTERM after a graceful shutdown to exit code 0. Probe: a SIGTERM 0.3 s
   after start now stops the container in 0.09 s (exit 0). New scenario:
   `sigterm-during-startup`. Risk: the pinned Debian version can disappear from the
   mirror; the build then fails loudly, and the pin is renewed by a new record.
2. **Gitleaks coverage (K13, K18).** Gitleaks 8.30.1 also skips files by content type
   (SQLite, ELF, PE, and archive types), silently at the default log level. The scan
   now runs at debug level, collects every skipped file, and scans it as text:
   - a SQLite file as its stored values, one value at a time (findings located by
     table, column, and row; a match can no longer span columns);
   - gzip, bzip2, xz, zip, and tar unpacked first;
   - anything else as its printable strings;
   - every text form starts with a neutral header line, so its own first bytes
     cannot look like a magic number.
   A self-test plants a random fake token in a SQLite, an ELF, and a gzip file and
   must find all three. A finding in a stored value counts as reviewed only when the
   whole value is verbatim text of the pinned PEP corpus, with every corpus file
   verified against the tracked manifest's SHA-256. On the real image the two
   databases now scan with 0 findings: the 3 earlier hits came from SQL-dump lines
   that ran from a section heading into the next column.
3. **Leak checks on every run (K14, K20).** Every captured text (logs, `/health`,
   SSE frames, page and chunk bodies, image metadata, and container metadata without
   its run-time `Env`) goes through:
   - Gitleaks, where a scan that cannot run fails the check;
   - a Tavily-key pattern (`tvly-...`, or a `tavilyApiKey=` query value), because
     Gitleaks has no Tavily rule;
   - the sentinel check, recorded as `null` where no sentinel was used;
   - for `--env-file` runs, a real-value check.
   The real-value check runs in a throwaway container started with the same env
   file, which reads the texts on stdin and prints one boolean per credential name.
   The key values never enter the verifier. This replaces the brief's "never compare
   any key's value" rule for this purpose, on the coordinator's instruction. Entries
   that the pinned base image sets identically (`GPG_KEY`, a public signing
   fingerprint) are scrubbed from the metadata before scanning. A repository-wide
   Gitleaks rule for Tavily was not added: tracked tests and records already hold
   fake `tvly-` strings, so it would need new reviewed allowlists for the history
   scans.
4. **Keyed runs must really work (K27).** The `keys` scenario requires all four
   credentials configured, providers, Tavily, the index, and the metadata database
   ok, Tavily tool discovery to have succeeded, and `/health` status ok.
5. **What repeats the native acceptance checks (K29).** T-CON-02's "repeat the native
   suites" is met by two parts:
   - the application pytest suite and `verify_index` inside the image (offline, no
     network, uid 10001);
   - keyed run B: the M5 8-turn live set
     (`evaluation/m7/m5-live-set-v1.json`, tied to the native evidence by
     SHA-256) against the container, with real providers.
   Each turn must answer for real (`done` completed, no error frame, token frames,
   an answered or partial answer). Each turn must also meet the native run's
   capability-level criteria for that turn: the expected tools, citation kinds,
   agents, and memory. Across the set, the companies that answered must include the
   native run's three. Each turn runs only while spend so far plus twice its native
   cost (at least USD 0.05) stays within the USD 0.60 cap, and only while the owner's
   power and sleep guard holds; the run stops at the first failure. The report puts
   container and native values side by side. By the owner's decision of
   2026-10-28T03:00:29Z
   ([record](../prompts/2026-10-28T030029Z-m9a-m7-battery-approval.md)), the guard
   accepts battery power, but no turn starts below 20 percent. Before turn 1 the run
   also checks macOS's estimate of the time left, which must be at least twice a
   conservative run length (2 minutes per turn). Otherwise it stops and asks the owner. Run B waits for the M6 merge. The
   foundation unittest suite tests repository scaffolding, not the image, and runs
   natively.
6. **The amd64 image is verified too (K2, K26, K28, K37).** The base digest pins the
   base only: each platform installs its own wheels, and M8's Cloud Build image is
   another build again. The gate runs `image` and `suite` on the linux/amd64 build
   (emulated here) as well as on arm64; `suite` builds and runs on the image's own
   platform; and `--expect-platform linux/amd64` asserts the platform. M8 rescans the
   Cloud Build image by digest before deploying it (an M8 input). The first amd64
   image check (`m7-image-v4-amd64-20261028.json`, kept as it failed) matched no base
   layer: the multi-platform base tag resolved to this Mac's arm64 base, so a Debian
   file (`usr/bin/openssl`) was judged as this build's. The base is now inspected for
   the image's own platform. Reports also take their commit and dirty flag when the
   check starts and record the dirty flag at the end as well; both v4 reports show
   `dirty: true` only because files were edited while they ran.
7. **Smaller fixes.**
   - K4, K15, K5: never-lists that mirror the `.gitignore` credential, local-environment,
     raw-output, and cache patterns, with env, PEM, and key names in any letter case;
     every never rule is required by the contract; 37 probes now sit inside allowed
     directories.
   - K21: the contract rejects `${...}` in a plain exec-form CMD, a repeated `--port`,
     `--host`, or `--timeout-graceful-shutdown`, and any ENTRYPOINT but tini; a
     `port-9090` scenario proves the PORT binding (and that 8080 is closed).
   - K22: every pip install segment is checked, and the installed packages must equal
     the platform's pins (157 pins and pip on both platforms).
   - K23: tar member names keep the dot of root entries (`.env`), and env files are
     matched through links too.
   - K24: a contract or context part that cannot run (no `uv`, no `gcloud`) fails
     unless `--allow-skip` is given and recorded; the `.gcloudignore` allowlist is
     checked exactly.
   - K25: secret findings in ENV, ARG, and LABEL lines name the variable, never the
     value.
   - K16, K19: the in-image suite copies only tracked files (`git ls-files`, or an
     allowlist without Git), never a credential-like or raw-output name.
   - K17: labels are checked, the path rules run on every layer, and a whiteout may
     not hide a forbidden path.
   - K10, K35: the `no-network` scenario streams its turn from inside the container.
   - K11, K38: the container's writable layer is counted with its memory, and the
     charged total must stay under 1 GiB.
   - K34: every report records its label and base revision, and the dirty flag
     ignores the recorder's own event and evidence files.
8. **Not this session's (K8, K12).** K8 (a stream open at SIGTERM ends with no `error`
   and no `done`) and K12 (`mkdtemp` outside the copy's `try` in `store.py`) are
   application changes and go to M6. The `stream-at-sigterm` scenario now requires
   `error` then `done`, so it fails until M6's fix lands.

9. **The graceful-shutdown timeout stays at 4 s.** M6's K8 fix (its ADR 0046,
   relayed by the coordinator) cancels an open turn within
   `SHUTDOWN_CANCEL_SECONDS` (3 s) at SIGTERM, then sends `error`
   (`server_shutting_down`) and `done` (`error`). A new chat request during shutdown
   gets HTTP 503 with `Retry-After: 5`. M6 assumed `--timeout-graceful-shutdown 8`.
   The value must satisfy three conditions inside Cloud Run's 10 s before SIGKILL:
   - uvicorn's graceful wait must cover the 3 s cancel and the final frames: 4 s
     leaves about 1 s, and a2-m6 confirms its cancel fits;
   - the lifespan cleanup (which removes any index copy) must start before
     SIGKILL: at about 4.1 s;
   - if the window still expires, uvicorn cancels the stream and its own cleanup
     waits at most `CANCEL_WAIT_SECONDS` (5 s): 4 + 5 = 9 s keeps even that worst
     case inside 10 s.
   6 s would give the cancel 3 s of margin, but breaks the third condition (11 s).
   The contract check keeps graceful + cancel wait below 10 s.
   `stream-at-sigterm` checks M6's contract exactly: the error code, the `done`
   status, and the stream ending inside the 4 s window. After the M6 merge, it is
   measured with a stream open and without one: `error` then `done` must reach the
   client, and "Application shutdown complete" must be logged before 10 s. With tini's
   `-e 143`, uvicorn's re-raised SIGTERM exits with code 0.

## Corrections (superseded statements)

| Record | Statement | Correction |
| --- | --- | --- |
| Dockerfile (before `ec936e4`), ADR 0051 decision 1 | The digest pin makes the image verified in M7 the image M8 deploys. | The pin fixes the base only; every image is verified for itself (decision 6). |
| ADR 0051 decision 3, its alternatives, Dockerfile comment | Owning the index avoids the read-only copy's ~254 MiB of Cloud Run memory. | Opening the index in place copies it into the in-memory writable layer, which costs about the same (ADR 0054 section 6); owning it saves start time and the `/tmp` dependency only. |
| ADR 0051 decision 5 correction note | `data/*` matched `src/data/` because of gitignore syntax. | It was gcloud's own matcher: unlike git, it matches a pattern without a leading `/` at any depth (K6). |
| ADR 0051 decision 6, deployment docs | `exec` makes uvicorn PID 1, so it receives SIGTERM itself; shutdown always ends before SIGKILL. | Only after uvicorn's handler exists (about 2 s); tini is now PID 1 (decision 1). |
| ADR 0051 "Checks" | Every scenario streams one chat turn ending with `done`. | `no-network` streamed none (K10, K35); `stream-at-sigterm` holds a turn open instead; `sigterm-during-startup` has none; `keys` streams only with paid turns. |
| ADR 0051 "Checks", context row | The context probes test `.env`, tests, caches, keys. | The only key probe sat where the allowlist already excluded it (K5); fixed by decision 7. |
| ADR 0050 risks | Every provisional evidence file says "provisional" and names its base revision. | Before `f8891ea` only the image, run, and suite reports had a label, none named the base, and all recorded `dirty: true` (K34); every report now has both. |
| ADR 0052 "M7 use", deployment docs | The image runs the same server stack as the D8 spike, so nothing else is needed against buffering. | The spike ran uvicorn with h11 on asyncio; the image runs httptools on uvloop (pulled in by chromadb). The D8 result holds for the spike's stack; M8's live T-UI-06 check is the proof for the image (K31). |
| ADR 0054 section 2 | File content is always scanned, binary or not. | Gitleaks skips content types too (decision 2). |
| ADR 0054 section 6, deployment docs | About 490 MiB at idle on Cloud Run is the M8 input. | Configured provider SDKs add about 110 MiB on the first turn; with the copied-up index the charged total reaches about 600 MiB after one turn (K11). |
| `m7-provisional-checks-20261027.json` | T-CON-01 passed at 3e5f7ec; build inputs unchanged since a348d2f. | Its contract evidence ran at 0ec322e, on the superseded Dockerfile and the defective `.gcloudignore`, and the input list left out `.gcloudignore` (K30). A new summary replaces it. |
| Ledger | The ADR 0051 v2 snapshot had no event (K36). | An event now cites it. |
| `.gcloudignore`, deployment docs | `.env` and everything else stay local. | Only while gcloudignore is enabled (the default) or `--ignore-file=.gcloudignore` is passed; M8's `deploy.sh` passes the flag (K7, an M8 input). |

## Alternatives considered

- An early SIGTERM handler in `main.py` instead of tini: rejected, because it is an
  application change (M6 owns the app) and leaves uvicorn's own import time
  uncovered.
- Allowlisting the three SQL-dump hits in `.gitleaks.toml`: unnecessary, because
  scanning values one at a time removes them, and the corpus rule reviews any real
  hit in public text.
- Narrowing T-CON-02 to the offline suite by record: rejected (ADR 0004); run B is
  the owner-approved repeat with real providers.

## Consequences

- The provisional set is rerun on the fixed code, on both platforms. A new summary
  replaces `m7-provisional-checks-20261027.json`. `stream-at-sigterm` is expected to
  fail there until M6's K8 fix.
- The gate after the M6 merge runs every check in this ADR on arm64 and amd64, then
  run B.
- The README's status line and a link to `docs/sections/deployment.md` are updated at
  the gate, when M7 completes (K33: the reviewers refuted it as a defect at this head,
  because ADR 0050 keeps shared documents for the gate).
