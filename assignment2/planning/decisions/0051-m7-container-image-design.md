# ADR 0051: M7 Container Image Design and Its Checks

- Captured at (UTC): 2026-10-27T22:03:11.363236+00:00
- Status: agent decisions within the owner's M7 instruction
  ([prompt](../prompts/2026-10-27T214516Z-prepare-m7-container-in-parallel.md),
  [ADR 0050](0050-m7-prepared-in-parallel-gate-after-m6.md)). Decision 1 (the base
  image's patch release) was a recommendation; the owner confirmed it on
  2026-10-27 ([ADR 0053](0053-m7-base-image-confirmed-agents-runtime-sentence.md)).
- Relevant milestone: M7. Requirements DEP-03, DEP-10, UI-08, SEC-01; checks
  T-CON-01, T-CON-02, T-SEC-02 (image part).
- Inputs: handout Section 4 (Sections 4.2, 4.3, 4.5); ADR 0036 and ADR 0039 (the
  index ownership and the shutdown timeout); the Cloud Run container runtime
  contract (docs.cloud.google.com/run/docs/container-contract, page dated
  2026-10-22, read 2026-10-27); the Docker build-context documentation
  (docs.docker.com/build/concepts/context); `gcloud topic gcloudignore` and
  `gcloud builds submit --help` from Google Cloud SDK 586.0.0; the uvicorn 0.54.0
  source in the locked environment (`Server.shutdown`).

## Decisions

1. **Base image (needs the owner's choice).** Both stages use
   `python:3.13-slim` pinned by the digest of its multi-platform index
   (`sha256:b3575dcf...c5c3b2`, Python 3.13.18 on Debian trixie, built
   2026-10-26, with linux/amd64 for Cloud Run and linux/arm64 for local checks).
   - Recommended because it is the handout's literal tag and carries the 3.13.16
     and 3.13.17 security releases. python.org's 3.13.16 page (2026-09-30, read
     2026-10-27) lists eight CVE fixes, among them CVE-2026-19553
     (`SSLContext.wrap_bio()` did not validate `server_hostname`; asyncio's TLS,
     which the async provider and Tavily clients use for outgoing calls, goes
     through `wrap_bio`), plus `tarfile`, `zipfile`, and `urllib` fixes. The
     server-side `SSLContext` fix (CVE-2026-19445) does not apply here: Cloud Run
     terminates TLS and uvicorn serves plain HTTP. 3.13 is now security-fixes only.
   - Alternative: `python:3.13.15-slim` (`sha256:7c61056e...cd3b`, built
     2026-09-19), the exact interpreter of ADR 0007, `AGENTS.md`, and every native
     check so far. uv 0.12.18 cannot install a newer 3.13 natively, so native and
     container interpreters can match only on 3.13.15.
   - Risk of the recommendation: the image runs a different patch release from the
     native suites. Mitigation: the application test suite runs inside the image
     (`verify_container.py suite`). `AGENTS.md` says "Python 3.13.15 (the
     handout's python:3.13-slim)"; if the owner keeps 3.13.18, that sentence needs
     an update in this branch.
   - The digest is pinned so the image verified in M7 is the image M8 deploys; it
     is re-resolved and recorded at the post-M6 gate build. **Correction:** the pin
     fixes the base only; each platform's image and M8's Cloud Build image are
     verified for themselves. (Corrected by [ADR 0055](0055-m7-review-fixes-and-corrections.md), K2, K28.)
2. **Dependencies.** The build stage creates `/opt/venv` and installs only
   `requirements.txt` (the hashed export of `uv.lock`) with `--require-hashes` and
   `--only-binary=:all:`, then runs `pip check`. No compiler is installed or
   shipped. `requirements.txt` matched a fresh `uv export` of `uv.lock` when this
   ADR was written (no drift); `verify_container.py contract` repeats that
   comparison every time.
3. **User and ownership.** A fixed system user `app` (uid and gid 10001). The
   code, page, and metadata database stay owned by root, so the app cannot change
   them; the metadata database is opened read-only (`mode=ro`, rollback journal),
   which works in a read-only directory. Only `chroma_index/` is copied
   `--chown=10001:10001`, because Chroma 1.5.9 writes to `chroma.sqlite3` even
   when it only reads (ADR 0036). The read-only copy of ADR 0036 stays a
   fallback; on Cloud Run it would cost about 254 MiB of instance memory, since
   the container filesystem is in memory (container contract). **Correction:**
   opening the index in place copies it into the same in-memory layer, at about
   the same cost; owning it saves start time and the `/tmp` dependency only.
   (Corrected by [ADR 0055](0055-m7-review-fixes-and-corrections.md), K3, K32.)
4. **Content.** `.dockerignore` is an allowlist: `*`, then only `main.py`,
   `requirements.txt`, `src`, `static`, `chroma_index`, the tracked chunk plan
   `data/corpus/manifest-v2.json` (so `python -m src.rag.verify_index` can check
   the baked index inside the image), and the two generated data files; then
   caches, env files, `node_modules`, keys, and SQLite sidecars are excluded again.
   Tests, planning records, scripts, the 6.8 MB corpus archive cache, and `.env`
   never reach the build context. The index and metadata database are baked in
   (D4) and never rebuilt in the image.
5. **`.gcloudignore` is required, not optional.** Without it, `gcloud builds
   submit` uses a generated ignore list that follows `.gitignore`, which excludes
   `chroma_index/` and `data/generated/`, so a Cloud Build image would have no
   index. The file is an allowlist like `.dockerignore`. Observed with
   `gcloud meta list-files-for-upload` (local, no cloud call): once gcloud
   re-includes a directory it keeps that directory's whole content, so each data
   directory is re-included and then emptied again before its files.
   - **Correction (recorded 2026-10-27T22:25:56Z, after the first image build).** The first
     version re-emptied the data directories with unanchored rules (`data/*`),
     which gcloud's matcher also matches at `src/data/` (not gitignore syntax:
     git anchors a pattern with a slash; (Corrected by [ADR 0055](0055-m7-review-fixes-and-corrections.md), K6.)). Its upload was 80 files
     and silently lacked `src/data/` (the metadata database builder and the SQL
     tool), so a Cloud Build image would have failed to import the Data Agent's
     tool. `verify_container.py context` found it by comparing the upload with the
     build context. Every allow rule is now anchored (`!/...`), the data rules too
     (`/data/*`), and the contract check rejects an allow rule without `!/` and an
     exclusion that is neither `/...` nor `**/...`. The upload is now exactly 83
     files: the Dockerfile, `.dockerignore`, and the 81 files of the build context.
6. **Entry point.** `CMD ["sh", "-c", "exec uvicorn main:app --host 0.0.0.0
   --port \"${PORT:-8080}\" --timeout-graceful-shutdown 4"]`.
   - `exec` makes uvicorn PID 1, so it receives SIGTERM itself. **Correction:**
     only once uvicorn's handler exists (about 2 s after start); tini is now PID 1.
     (Corrected by [ADR 0055](0055-m7-review-fixes-and-corrections.md), K1, K9.)
   - It uses `uvicorn main:app` as the handout names it, not `python main.py`
     (which binds `127.0.0.1` unless `HOST` or `K_SERVICE` is set).
   - Shutdown budget: Cloud Run sends SIGKILL 10 seconds after SIGTERM. uvicorn
     0.54.0 closes the listeners, waits 0.1 s, waits up to the graceful timeout
     (4 s) for open requests, cancels what remains, then runs the lifespan
     shutdown (which removes any read-only index copy). A cancelled stream's own
     cleanup waits at most `CANCEL_WAIT_SECONDS` (5 s) and runs alongside the
     lifespan shutdown, so the process ends within about 9.1 s. The contract
     check enforces graceful timeout + cancel wait < 10 s.
7. **Startup cost.** `python -m compileall` runs at build time (the app code;
   pip already compiles the packages), and `PYTHONDONTWRITEBYTECODE=1` stops
   writes at run time. There is no Dockerfile `HEALTHCHECK`; Cloud Run uses its
   own startup probe on `/health`, which M8's `deploy.sh` configures.

## Checks (`scripts/verify_container.py`, standard library only)

| Command | Check | Docker | Spend |
| --- | --- | --- | --- |
| `contract` | T-CON-01: Dockerfile shape, both ignore files, `requirements.txt` against `uv.lock`; unit tests mutate each rule | no | none |
| `context` | What Docker's build context and the Cloud Build upload hold, over a copy of this directory's file names (empty files) plus planted probes (`.env`, tests, caches, keys) | yes | none |
| `image` | T-CON-02 contents and T-SEC-02 image part: config and history, required and forbidden paths, ownership, code and data byte-identical to this directory, Gitleaks on `/app` (no finding allowed) and on every layer (each finding must be in a base-image layer or in a wheel file identical to its RECORD hash) | yes | none |
| `run --scenario` | T-CON-02 behavior under `--memory 1g --cpus 1`: `no-keys`, `read-only` (tmpfs `/tmp`, read-only index), `read-only-no-tmp`, `tavily-unreachable`, `no-network`, `stream-at-sigterm`, and `keys` | yes | none, except `keys` (see below) |
| `suite` | T-CON-02 "repeat the native suites": `verify_index` in the image; the application pytest suite in a throwaway image built FROM the image under test, as uid 10001 with no network | yes | none |

- Every scenario must start and answer `/health` 200 (degraded where expected),
  serve the page and a chunk, stream one chat turn ending with `done`, stop
  within the SIGTERM grace period with exit code 0 and a completed lifespan
  shutdown, and keep a random sentinel key out of logs, `/health`, and frames.
  **Correction:** `no-network` streamed no turn until `f8891ea`, and the probes
  did not test the key rules; the checks are listed in ADR 0055.
  (Corrected by [ADR 0055](0055-m7-review-fixes-and-corrections.md), K5, K10, K35.)
- `stream-at-sigterm` holds a chat stream open with a local stand-in for the
  provider (a socket in a sibling container that accepts and never answers, set
  through `OPENAI_BASE_URL`), then sends SIGTERM. It is a fault injection, not a
  provider test.
- Reports keep statuses, counts, rule IDs, and paths. They never keep raw logs,
  frames, scanner matches, or any credential.
- **Paid boundary.** `keys` passes `--env-file` to `docker run` only; the script
  never reads it. Starting with keys runs Tavily tool discovery (`tools/list`)
  with the real key. Chat turns with real keys run only with `--paid-turns N`,
  after the owner approves a plan with call counts, estimated USD, and a cap.
- `chroma.sqlite3` is compared by content, not bytes: Chroma rewrites it on every
  open (observed: the native pytest run changed the worktree copy). `verify_index`
  inside the image proves its content.

## Alternatives considered

- A single-stage image, or `pip install` without hashes: rejected (handout shape;
  supply-chain pinning).
- The index copied root-owned (relying on the read-only copy): rejected (ADR 0039;
  memory on Cloud Run).
- A denylist `.dockerignore`/`.gcloudignore`: rejected; an allowlist cannot leak
  a new file by default.
- Running the tests inside the deployed image: rejected; tests, dev tools, and
  planning records stay out of the runtime image. A throwaway verification image
  layers them on top instead, and the runtime files under test stay the image's.

## Consequences

- Measurements (image size, idle and per-turn memory, cold start to `/health`) come
  from local runs on this Mac and are proxies for Cloud Run: local Docker runs
  linux/arm64 natively, while Cloud Run runs linux/amd64. An amd64 build is also
  made and smoke-run under emulation; its timings are not representative.
- Results before the M6 merge are provisional (ADR 0050).
