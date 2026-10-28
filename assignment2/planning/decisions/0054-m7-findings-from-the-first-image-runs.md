# ADR 0054: M7 Findings from the First Image Runs, and the Fixes

- Captured at (UTC): 2026-10-27T22:52:17.128087+00:00
- Status: agent decisions within the owner's M7 instruction (ADR 0050, ADR 0051). One
  fix touches a test file outside M7's planned files (decision 3); no `src/` file
  changes.
- Relevant milestone: M7. Requirements DEP-10, SEC-01, DEP-03; checks T-CON-01,
  T-CON-02, T-SEC-02 (image part).
- Evidence (failed runs kept unchanged):
  `../evidence/m7-context-v1-failed-20261027.json`,
  `../evidence/m7-image-v1-failed-20261027.json`,
  `../evidence/m7-image-v2-20261027.json`,
  `../evidence/m7-suite-v1-20261027.json`,
  `../evidence/m7-suite-v2-20261027.json`.

## 1. The Cloud Build upload dropped `src/data/` (fixed)

Recorded as a correction to ADR 0051 decision 5. An unanchored `.gcloudignore` rule
(`data/*`) also matched `src/data/`. The rules are now anchored, and the contract
check rejects unanchored rules.

## 2. Gitleaks' default rules skip files by name (scan extended)

- A probe with a planted fake token showed that Gitleaks 8.30.1's default
  configuration skips some paths and file types by name: everything under
  `site-packages`, and `.bin` files, among others. File content is always scanned
  (**correction:** not so; Gitleaks also skips SQLite, ELF, and archive types by
  content, (Corrected by [ADR 0055](0055-m7-review-fixes-and-corrections.md), K13, K18.)),
  binary or not.
- So the first image scan's "0 findings" did not cover the 41,727 files of
  `/opt/venv` or the four HNSW `.bin` files of the index.
- Decision: the layer scan probes every file path of every layer with a random fake
  token (generated in memory, never stored or printed). Every path that Gitleaks
  does not report is scanned again under a neutral name, and each finding is mapped
  back to its real path.
- Review rule for findings in this build's layers:
  - accepted if the file's bytes equal its wheel's RECORD hash;
  - for a compiled `.pyc` (RECORD lists no hash): accepted if its source matches
    its RECORD hash and the `.pyc` body is byte-identical to compiling that source
    with the image's own interpreter, at the same path (run inside the image,
    without network);
  - anything else fails the check.
- Separately, every installed file with a RECORD hash is checked (22,858 files
  intact in image v2; no file outside RECORD other than `.pyc`).
- Image v2 found 85 findings in the rescanned venv: 66 in RECORD-identical wheel
  files (for example OAuth parameter names and PEM markers in cryptography
  libraries), and 19 in 8 `.pyc` files. All 8 were byte-identical to compiling
  their sources in the image (manual check, recorded in the change event; the next
  image run applies it automatically).
- The base image sets `GPG_KEY` (the public fingerprint that verified the Python
  source). Environment entries set identically by the pinned base are attributed
  to the base. Entries are compared, never printed or stored.

## 3. A test fails on Linux: argument list too long (test fixed)

- `tests/app/test_marker_patterns.py::test_every_adversarial_input_finishes_quickly_on_every_path`
  ran its child process as `python -c <code>` with about 150 KB of adversarial
  inputs inlined. Linux limits a single argument to 128 KiB (`MAX_ARG_STRLEN`), so
  the child never started (`OSError: [Errno 7] Argument list too long`). macOS has
  no such per-argument limit, which is why every native run passed.
- This is a portability defect of the test, not of the application. It would fail
  in any Linux run of the native suite, including a standalone copy on Linux.
- Decision: the child reads the same code from stdin (`python -`). The inputs, time
  limit, and assertions are unchanged. It passes natively (26 of 26 in the file)
  and inside the image.
- The test belongs to M4's audit fixes (ADR 0031). This is the only change outside
  M7's planned files; it changes no `src/` file. The coordinator is told.
- The direct timing inside the image, for comparison: the slowest path took 0.22 s
  (limit 0.5 s), also with `--cpus 1`.

## 4. Without an OpenAI key, the warm-up does not open the index (no change)

- With no OpenAI key, the warm-up's retriever step raises `RetrievalUnavailable`
  (retrieval needs query embeddings), so `/health` shows the index degraded and the
  index is opened only by the first chunk request. This is correct M4/M5 behavior:
  without an embedding key, retrieval cannot work.
- Consequence for the checks: index expectations are judged on `/health` after the
  chunk request. The read-only scenarios set a sentinel OpenAI key aimed at a closed
  local port, so the warm-up opens the index and runs its probe query through the
  read-only copy, with no request to a real provider.

## 5. Measurements so far (local, provisional)

- Native linux/arm64 under `--memory 1g --cpus 1`:
  - idle with the index loaded in place: about 224 MiB;
  - idle with the read-only copy in tmpfs: about 474 MiB;
  - so the copy costs about 250 MiB, as ADR 0039 predicted;
  - cold start to the first `/health` 200: 1.1 to 1.8 s.
- SIGTERM with an open stream: the container stopped in 4.85 s with exit code 0,
  after uvicorn's 4 s graceful timeout cancelled the stream, and the lifespan
  shutdown completed.
- These are trial runs; the evidence runs are recorded separately.

## 6. Addendum (2026-10-27, after the evidence runs): the in-place index is copied up

**Correction:** configured provider SDKs add about 110 MiB on the first turn, so the
charged total is about 600 MiB after one turn, not 490. (Corrected by [ADR 0055](0055-m7-review-fixes-and-corrections.md), K11.)

- After the warm-up opened the index in place (sentinel OpenAI key aimed at a
  closed local port), `/proc/1/fdinfo` showed `chroma.sqlite3` and all four HNSW
  `.bin` files open `O_RDWR`. The container's writable layer was 266 MB
  (`docker ps -s`), the whole index, although `docker diff` lists only
  `chroma.sqlite3` as changed. Opening a file for writing copies it up into the
  writable layer.
- On Cloud Run the writable layer is in memory (container contract). So the
  in-place index is expected to cost about the same memory as the read-only copy,
  about 254 MiB, not nothing. This corrects the assumption, from ADR 0039 and
  carried into ADR 0051 decision 3, that owning the index saves that memory.
  Locally the copy-up goes to disk, which is why `docker stats` shows 222 to 232 MiB
  in place against 470 MiB with the tmpfs copy.
- `COPY --chown` stays: it avoids the startup copy, its time, and its failure modes
  (for example a too-small or missing `/tmp`). Avoiding the memory too would need
  Chroma to open the index without write access, an application change (M6 owns
  `src/`). Not proposed now: the expected total fits the plan's 1 GiB.
- Input for M8: expected Cloud Run memory at idle is about 230 MiB plus about
  254 MiB of index, roughly 490 MiB, before a turn's own use. Memory during a real
  turn is measured only by the paid run (T-CON-02 with named credentials) and again
  on Cloud Run in M8, which then confirms or raises `--memory 1Gi`.
