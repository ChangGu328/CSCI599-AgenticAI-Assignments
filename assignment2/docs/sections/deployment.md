# Deployment

This section covers the container image (M7) and the Cloud Run deployment (M8,
from "Cloud Run: what gets created" on). Container design decisions: ADR 0051, with the
review fixes and corrections in ADR 0055; deployment design: ADRs 0081 to 0083. Status: the M7 gate passed on the code
merged with M6 (`35da874`), on linux/arm64 and linux/amd64, and keyed run B
passed all 8 chat turns with real providers
(`planning/evidence/m7-completion-20261028.json`). After the page fixes reached
`main`, the checks that depend on the image content passed again on linux/arm64
at `330c0f7` (`planning/evidence/m7-completion-addendum-20261028.json`). The service is
deployed (M8): revision `csci599-a2-00004-czm` serves the image
`sha256:4bed118e...` at <https://csci599-a2-ir4mkrsy5a-wl.a.run.app> ("Cloud Run: what
gets created" and "Verified live, and what is not", below).

## The image

`Dockerfile` follows handout Section 4.2:

| Property | Value |
| --- | --- |
| Stages | `build` (installs dependencies into `/opt/venv`) and `runtime` |
| Base | `python:3.13-slim`, pinned by the digest of its multi-platform index (linux/amd64 and linux/arm64) |
| Dependencies | `requirements.txt` only (the hashed export of `uv.lock`), installed with `--require-hashes --only-binary=:all:`, then `pip check` |
| User | `app`, uid and gid 10001 (non-root) |
| PID 1 | `tini` (pinned Debian package), `ENTRYPOINT ["/usr/bin/tini", "-e", "143", "--"]` |
| Command | `exec uvicorn main:app --host 0.0.0.0 --port "${PORT:-8080}" --timeout-graceful-shutdown 4` |
| Port | Cloud Run's `PORT` (8080 when unset); `EXPOSE 8080` |

What the image contains under `/app`:

- `main.py`, `src/`, and `static/` (owned by root, so the app cannot change its
  own code or page);
- `chroma_index/`, the baked vector index (D4), owned by the runtime user,
  because Chroma opens every index file for writing even when it only reads;
- `data/generated/peps.sqlite` and `data/generated/index_manifest.json`, the
  metadata database (opened read-only) and the build manifest that the warm-up
  compares with the index;
- `data/corpus/manifest-v2.json`, the tracked chunk plan, so the index can be
  checked inside the image.

It contains no `.env`, keys, tests, planning records, scripts, or
`node_modules`. Credentials reach the container only as environment variables at
run time.

## Build context and Cloud Build upload

- `.dockerignore` is an allowlist: it excludes everything, lets back in only what
  the Dockerfile copies, then excludes again every credential, local-environment,
  raw-output, and cache pattern of `.gitignore` (env, PEM, and key names in any
  letter case), at any depth.
- `.gcloudignore` is an allowlist for `gcloud builds submit`. Without it, gcloud
  would follow `.gitignore` and leave out `chroma_index/` and `data/generated/`,
  and the image built in Cloud Build would have no index. Its rules start with
  `/`, because gcloud, unlike git, matches a pattern without one at any depth.
  The file protects the upload only while gcloudignore is enabled (the default) or
  `--ignore-file=.gcloudignore` is passed, so M8's `deploy.sh` passes that flag.
  Check the upload list locally (no cloud call) with:

  ```sh
  gcloud meta list-files-for-upload .
  ```

## Build and run locally

The image needs the generated index and metadata database in this directory (see
"Build the corpus index" in the README). From this directory:

```sh
docker build -t csci599-a2:local .
docker run --rm -p 127.0.0.1:8080:8080 csci599-a2:local
```

Then open <http://127.0.0.1:8080/>. Without credentials the app still starts and
`/health` reports what is missing. To pass credentials, keep them in `.env` (never
in the image) and add `--env-file .env` to `docker run`.

## Streaming through Cloud Run

The D8 spike (ADR 0052, evidence `planning/evidence/gcp-prep-d8-spike-20261027.json`)
ran a throwaway FastAPI 0.162.0 and uvicorn 0.54.0 service on Cloud Run in
`us-west2`. It used the app's stream headers and keep-alive comment, and the same
`exec uvicorn ... --port ${PORT:-8080}` command shape as this image, but served
with h11 on asyncio, while this image serves with httptools on uvloop (both are
installed as chromadb dependencies). Results:

- Every SSE frame arrived as it was produced, over HTTP/2 and HTTP/1.1, for GET and
  for POST with a JSON body. Arrival gaps matched the server's intervals with a
  constant delay.
- A stream that was silent for 25 seconds, with a keep-alive comment every 10
  seconds, stayed open.
- `Cache-Control: no-cache, no-store, no-transform` and `X-Accel-Buffering: no`
  reached the client unchanged.

So no extra configuration against response buffering was needed for the spike's
server stack. M8's live T-UI-06 check is the proof for this image.

## Shutdown on Cloud Run

Cloud Run sends SIGTERM, then SIGKILL 10 seconds later. `tini` is PID 1 and passes
the signal to uvicorn. During the first seconds after start, before uvicorn has a
handler, the signal ends the process at once. After that, uvicorn gives open
requests 4 seconds, then cancels what remains and runs the app's lifespan cleanup.
A cancelled chat stream's own cleanup is bounded at 5 seconds, so even that case
ends before the SIGKILL. A stream open at SIGTERM should end with an `error` frame
(`server_shutting_down`) and `done`; that is M6's fix (K8), checked by the
`stream-at-sigterm` scenario (at the gate the stream ended 0.26 s after SIGTERM on
linux/arm64). With `tini -e 143`, uvicorn's re-raised SIGTERM exits with code 0.

## Size, memory, and start time (local, M7 gate)

Measured on this Mac with the native linux/arm64 image under `--memory 1g --cpus 1`
at the M7 gate (`planning/evidence/m7-gate-*-20261028.json`), while other work ran
on the same machine. Cloud Run runs linux/amd64 and is measured again in M8; the
amd64 image runs here under emulation, so its timings are not representative.

| Measure | Value |
| --- | --- |
| Image, compressed layers (what a registry stores) | about 542 MB (517 MiB) for linux/arm64; about 550 MB (525 MiB) for linux/amd64 |
| Files in `/app` | 298 MB, of which the index is 267 MB; `/opt/venv` 1.1 GB uncompressed |
| Cold start to the first `/health` 200 (from `docker run`) | 2.3 to 5.2 s; warm-up done 2.5 to 6.4 s after `docker run` |
| Idle memory, index loaded in place | 237 to 250 MiB (95 to 109 MiB with no OpenAI key, when the index is not opened yet) |
| Idle memory, read-only index copied to a tmpfs `/tmp` | 484 MiB |
| Peak during the 8 real turns of keyed run B | 377 MiB (process only) |
| Peak during a turn with no reachable provider (not a real turn) | 235 to 248 MiB; 370 MiB with all three provider keys configured (their SDKs load) |
| Charged memory: process plus the writable layer (index copy-up, 254 MiB) | 489 to 631 MiB (631 MiB in keyed run B); 541 MiB in the read-only case (its copy is in tmpfs) |
| Stop after SIGTERM | 0.13 s during startup; 0.35 to 0.54 s when idle; 0.59 s with an open stream |

Chroma opens every index file for writing, so the first open copies the whole
index (about 254 MiB) into the container's writable layer. On Cloud Run that layer
is in memory, so the run checks add the writable layer to the measured memory and
require the total to stay under 1 GiB.

## Container checks

`scripts/verify_container.py` needs only the Python standard library (plus
Docker, and `uv`, `gcloud`, and `gitleaks` for some checks). Each command prints
a JSON report and can write it to a fresh evidence path with `--report`.

```sh
python3 scripts/verify_container.py contract                      # T-CON-01, no Docker
python3 scripts/verify_container.py context                       # build context and upload
python3 scripts/verify_container.py image --image csci599-a2:local # contents and secret scan
python3 scripts/verify_container.py suite --image csci599-a2:local # tests inside the image
python3 scripts/verify_container.py run --image csci599-a2:local --scenario no-keys
```

- `image`: the configuration, history, and labels; the forbidden-path rules on the
  final filesystem and on every layer; ownership; the code and data identical to
  this directory; the installed packages equal to the pins of `requirements.txt`;
  and a Gitleaks scan with no file left out. Files Gitleaks skips by name or by
  content type (SQLite, executables, archives) are scanned as text, and a
  self-test proves the scan finds fake keys inside such files.
- `suite`: `verify_index` and the application test suite inside the image, as the
  runtime user with no network, on the image's own platform.
- `run`, scenarios: `no-keys`, `read-only` (read-only root filesystem with a tmpfs
  `/tmp`), `read-only-no-tmp`, `tavily-unreachable`, `no-network` (its turn is sent
  from inside the container), `port-9090`, `sigterm-during-startup`,
  `stream-at-sigterm`, and `keys`. Each one runs with `--memory 1g --cpus 1`. Every
  captured text is checked for leaks (Gitleaks, a Tavily-key pattern, the sentinel
  key). For `keys`, the real values of the env file are also compared with the
  captured text, inside a throwaway container, so they never reach the script.
- Only `keys` uses real credentials, passed to Docker with `--env-file`. Its paid
  chat turns (keyed run B) run only with `--paid-turns N`. They come from
  `evaluation/m7/m5-live-set-v1.json` (the M5 8-turn live set), with a spend cap,
  a per-turn power and sleep guard, and a comparison with the native results.
- `--expect-platform linux/amd64` on `image`, `suite`, or `run` asserts the image
  platform Cloud Run needs.

## Cloud Run: what gets created

Status of the Cloud Run part: **deployed** on 2026-10-28 at
<https://csci599-a2-ir4mkrsy5a-wl.a.run.app> (service `csci599-a2`, `us-west2`), built by
Cloud Build for linux/amd64 and deployed by digest
(`sha256:4bed118e3b0bda425fbd921181cbe99100f1482a5ff93bebe5250e24ad804411`). The setup
(ADR 0083), the build and deploy, and the live checks each ran with the owner's
approval; their value-free records are in `planning/evidence/m8-*`. The README's
deploy section repeats the fresh-project commands below.

Every Assignment 2 resource has its own `csci599-a2` name and the label
`app=csci599-a2`. `deploy.sh` refuses the Assignment 1 names (`csci599-a1`, the
repository `csci599`, `csci599-a1-runtime`) (ADR 0010).

| Resource | Name | Why |
| --- | --- | --- |
| APIs | run, cloudbuild, artifactregistry, firestore, secretmanager, iam, cloudresourcemanager, storage | Everything the build, the service, and the setup commands call |
| Artifact Registry repository | `csci599-a2` (Docker, in the region) | Holds the images; the service deploys one by digest |
| Source staging bucket | `gs://<project>-csci599-a2-build` (uniform access, public access prevented) | The build source upload, readable by the build account only |
| Build service account | `csci599-a2-build` | Runs Cloud Build: `roles/logging.logWriter` on the project, `roles/artifactregistry.writer` on the repository, `roles/storage.objectViewer` on the staging bucket |
| Runtime service account | `csci599-a2-runtime` | Runs the service: `roles/datastore.user` on the project and `roles/secretmanager.secretAccessor` on the four Assignment 2 secrets only |
| Deployer | the account running `deploy.sh` | `roles/iam.serviceAccountUser` on both accounts (to act as them) |
| Firestore database | `(default)`, native mode, in the region (location is permanent) | Durable conversation memory (ADR 0003, ADR 0009) |
| Secrets | `csci599-a2-openai-api-key`, `-anthropic-api-key`, `-google-api-key`, `-tavily-api-key` (user-managed replication in the region) | Credentials outside source, image, and logs (D6) |
| Cloud Run service | `csci599-a2` | The app, public (`--allow-unauthenticated`) |

A dedicated build account makes the build independent of how a project's default
build account was set up: since 2024, new projects build as the Compute Engine default
account, which an organization policy may leave without roles. A build that runs as a
user-specified account must log to Cloud Logging only, which `deploy/cloudbuild.yaml`
sets.

## Fresh-project commands (DEP-04)

From the `assignment2/` directory, with the Google Cloud CLI installed and an account
that owns a project with billing enabled:

```sh
gcloud auth login
gcloud config set project <project-id>          # or pass --project to each command

# 1. The generated index and metadata database (they are not in Git or the ZIP).
#    Needs an OpenAI key in .env for the paid embeddings; then check the index (free).
uv sync --locked
uv run --frozen python -m src.rag.ingest build --report <fresh report path>
uv run --frozen python -m src.rag.verify_index

# 2. The four secrets, before any other setup: deploy.sh --setup-only stops when one
#    is missing. The project owner types or reads the values; nothing echoes them.
gcloud services enable secretmanager.googleapis.com --project <project-id>
deploy/create_secrets.sh --project <project-id>
#    (or: deploy/create_secrets.sh --project <project-id> --from-env-file .env)

# 3. APIs, repository, staging bucket, service accounts, IAM (including access to the
#    four secrets), and Firestore.
./deploy.sh --setup-only --project <project-id>

# 4. Read-only preflight: local build inputs, the upload list, and every cloud prerequisite.
./deploy.sh --check --project <project-id>

# 5. Build with Cloud Build (linux/amd64) and deploy by digest.
./deploy.sh --project <project-id>

# 6. Verify the live URL (bounded; spends at most --max-usd).
uv run --frozen python scripts/verify_live.py --live <service URL> --checks smoke \
  --max-usd 0.25 --report <fresh report path>
```

`./deploy.sh --dry-run --project <project-id>` prints every `gcloud` command of
steps 3 and 5 in order without running any of them, so each step can be read or run
by hand. Creation steps are idempotent: a rerun prints `exists:` for a resource that
is already there and `created:` for one it creates, so a deploy log shows which
steps changed something (T-DEP-01). If a project's `(default)` Firestore database is
in Datastore mode, set `FIRESTORE_DATABASE=csci599-a2` for steps 3 and 5 to create
and use a named native-mode database instead.

The secrets come first (step 2) because `deploy.sh --setup-only` checks that all four
exist and exits with status 2 when one is missing, after creating the other resources;
a rerun once they exist completes the setup. `deploy.sh` needs all four secrets with an
enabled version: `deploy/create_secrets.sh` lets a key be skipped, but the deploy then
stops until that secret has a value. (The app itself still starts locally without a
key; see the README's provider requirements.) Two hints that `deploy.sh` prints do not
run as printed: after a deploy it suggests `verify_live.py --live <url> ... --plan`
(`--live` and `--plan` cannot be combined; use step 6), and `--check` suggests
`verify_live.py ... --only T-DEP-02` (use `--checks settings --project <project-id>`).

`deploy.sh` also deploys an image that is already in the repository
(`--image sha256:<digest>`) and starts a new revision of the image now serving
(`--redeploy`), which replaces every instance: the durable-state check uses that.

## One-off setup outside `deploy.sh`: TTL policy and uptime check

Two steps run once per project, by hand, after step 5. They are not in `deploy.sh`:
`deploy.sh` is in the release-linkage production set (ADR 0071), so a change to it
after the accepted commit would break T-PKG-04's equality (ADR 0074).

```sh
# 7. Firestore TTL policy: Firestore deletes a conversation's documents after their
#    expire_at (30 days after the last turn). One policy per collection group the
#    saver writes.
for group in langgraph_threads checkpoints blobs writes; do
  gcloud firestore fields ttls update expire_at --collection-group="$group" \
    --enable-ttl --database='(default)' --project <project-id> --async --quiet
done
gcloud firestore fields ttls list --database='(default)' --project <project-id>

# 8. Cloud Monitoring uptime check on /health that requires "status":"ok".
gcloud monitoring uptime create "csci599-a2 health" --project <project-id> \
  --resource-type=uptime-url \
  --resource-labels=host=<service host>,project_id=<project-id> \
  --protocol=https --path=/health --validate-ssl=true \
  --matcher-type=matches-json-path --json-path='$.status' \
  --json-path-matcher-type=exact-match --matcher-content='"ok"'
```

- **TTL policy.** A policy names one timestamp field for one collection group, so the
  saver's four groups each get one. Firestore deletes expired documents in the
  background, typically within 24 hours after `expire_at`, and the deletes are billed
  as document deletes. With a named database (`FIRESTORE_DATABASE`), pass that name
  instead of `(default)`.
- **Uptime check.** `/health` answers HTTP 200 even when degraded, so the check matches
  the top-level `status` field, not only the status code. It takes the `gcloud`
  defaults: every minute from all six checker regions, with a 60-second timeout. That
  is about 259,200 executions in a 30-day month, within the free allotment of 1 million
  uptime-check executions per project per month. `/health` contacts no model and no
  store, so the check adds no model or Tavily spend. The command creates no alerting
  policy and no notification channel; the owner adds those in the console.
- **In this project** (M10, owner decision of 2026-10-28T21:53:05Z,
  `planning/prompts/2026-10-28T215305Z-m10-release-ttl-monitoring-processlog.md`):
  both were created on 2026-10-28 and read back value-free
  (`planning/evidence/m10-ttl-and-uptime-setup-20261028.json`). The `(default)`
  database holds only the `langgraph_threads` root collection, so the four TTL policies
  apply to Assignment 2's documents only.

## Service settings (DEP-11)

The values live in `deploy/service.env`; an environment variable of the same name
overrides one for a run. `verify_live.py --checks settings` reads the deployed
revision and compares it with the same file (T-DEP-02).

| Setting | Value | Reason |
| --- | --- | --- |
| Request timeout | 300 s | Covers the longest turn: the 240 s turn deadline, the 20 s stream grace, the 5 s cancel wait, and 30 s for a cold start (295 s). The handout's value. |
| Concurrency | 10 | The handout's starting point. Turns are I/O-bound (provider and Tavily calls), so one CPU serves ten streams; ten concurrent streams are a check (T-REL-02). One turn per session at a time (per instance). |
| Instances | 1 to 3 through grading; 0 to 3 otherwise | The acceptance checks, including the cold-start figures, ran at minimum 0 (scale to zero when idle). Through grading one instance stays warm (owner, 2026-10-28T11:09:56Z; about USD 1.90 to 2.70 a day); the owner sets it back to 0 afterwards with `MIN_INSTANCES=0 ./deploy.sh --redeploy --yes`. At most 3 instances bound the cost of traffic and of abuse. |
| Memory | 2 GiB (approved, ADR 0083) | The writable filesystem is memory on Cloud Run, and Chroma opens every index file for writing, so the index (about 254 MiB) is copied into it (audit G33). M7 measured 489 to 631 MiB charged (process plus that copy) on one stream; 1 GiB would leave little room for ten. On Cloud Run the peak was 29% of 2 GiB (about 594 MiB, about 71% headroom; audit G33 asks for at least 30%). That figure is an owner-read console value (Container memory utilization; the owner was asked for the maximum over 2026-10-28, a day that included the run with ten concurrent streams); the percentile line, the window, and the revision were not stated (`planning/prompts/2026-10-28T114644Z-m8-memory-peak-owner-reading.md`). |
| CPU | 1 | The handout's value. |
| CPU outside requests | allocated (`--no-cpu-throttling`, approved) | The app's warm-up (index open, Tavily discovery) runs after startup; with request-based CPU it can stall until the first question, which then pays for it (audit G40, G72, G75). |
| Startup CPU boost | on | Extra CPU during startup and 10 s after it. |
| Execution environment | gen2 (approved) | Full Linux compatibility, closest to the Docker runtime M7 verified; same price as gen1, possibly slower cold starts. |
| Startup probe | HTTP GET `/health`, every 5 s, 24 failures (120 s window) | The deploy waits for one instance to pass it. `/health` answers 200 even when a dependency is degraded, so the probe never fails startup on an outage (REL-01). |
| Ingress, access | all; public (`allUsers` has `roles/run.invoker`) | The graded URL is public. |
| Environment | `STATE_BACKEND=firestore`, `FIRESTORE_DATABASE`, project, region, service name, `SOURCE_COMMIT`, and the usage limits | Set explicitly on every deploy; a revision without `STATE_BACKEND` would quietly use in-process memory (audit G74). Local `.env` values are never deployed. |
| Credentials | Secret Manager references pinned to the newest enabled version | A pinned version keeps a revision reproducible; a rotation is a new deploy. |
| Labels | `app=csci599-a2`, `source_commit=<12 hex>` (and `source_dirty=true` for a build from uncommitted changes) | Cost separation and release linkage. |

## Credentials (D6)

The project owner creates the secrets with `deploy/create_secrets.sh`; an agent never
runs it or sees a value. Values are read from a hidden prompt or a `.env` file, trimmed,
checked (no spaces, quotes, or placeholders), and written with `printf '%s'` so no
trailing newline is stored (audit G36). `deploy.sh` never reads a value: it resolves
each secret's newest enabled version number and passes `NAME=secret:version`
references. The runtime account can read only these four secrets. Configuration is
always read with value-free output formats.

Without the script, one secret at a time (the key is pasted at a hidden prompt, so it
is never on screen or part of a command line, and so never in the shell history):

```sh
gcloud secrets create csci599-a2-openai-api-key --project <project-id> \
  --replication-policy=user-managed --locations=us-west2 --labels=app=csci599-a2
read -rs KEY && printf '%s' "$KEY" | gcloud secrets versions add csci599-a2-openai-api-key \
  --project <project-id> --data-file=- && unset KEY
```

The same for `anthropic`, `google`, and `tavily`. Never use `echo`, which adds a
newline to the stored value.

## Live verification (`scripts/verify_live.py`)

Each run sends bounded HTTP requests to the URL, needs `--max-usd` (at most 5.00) and a
new `--report` path, and records timings, frames, routes, tool calls, citations, costs,
and answers as ASCII evidence. It never holds a credential; every received byte is
scanned for key-shaped strings (only the count is kept).

| Group | Checks | Turns, estimated USD |
| --- | --- | --- |
| (every run, free) | `/health` 200 and ok, durable Firestore memory, three providers configured; page and assets with relative URLs; input validation (GT-12) | 0 |
| `smoke` | T-LIVE-01 (corpus answer with chunk citations, one call per provider), T-LIVE-09 (live web), GT-07 | 3, about 0.19 |
| `full` | GT-02 to GT-11, T-LIVE-04, T-LIVE-05, T-LIVE-08 (three web-summary paraphrases and a two-agent web turn), T-UI-06, T-REL-02 and GT-14 (ten concurrent streams), GT-15 | 22, about 1.6 |
| `durable` | T-LIVE-07, GT-05, GT-13: a turn, a new instance (idle wait or a redeploy between two phases), the follow-up, then a reset | 3, about 0.06 |
| `cold` | T-LIVE-06, GT-01: page first, a pause, then the page's web example; or a chat request first; each after an idle wait | 1 per sample, about 0.08 each |
| `settings` | T-DEP-02 and the configuration part of T-SEC-02 (read-only `gcloud`) | 0 |
| `spoof` | The per-client limit follows the real address whatever `X-Forwarded-For` is sent (ADR 0045; two field lines, ADR 0090 B11); runs only against a probe revision with a limit of at most 5 turns per hour | 2, about 0.02 |

The criteria are in `evaluation/m8/live_checks_v1.json`, a development set (not a
held-out suite). The sealed held-out suite (T-LIVE-03) runs once through the M6 runner
with its frozen judge, against the deployed URL (ADR 0085):

```sh
uv run --frozen python -m src.eval.heldout --suite <sealed suite> --expect-sha256 <hex> \
  --live <service URL> --env-file <.env with the judge's key> --max-usd 1.60 \
  --report <fresh report path>
```

A live turn's cost there is its `llm_call` sum, because the `/health` spend meter counts
one instance. The browser part of T-LIVE-02 is a separate browser run.

## Keeping the URL answering through grading

One instance stays warm through grading (owner, 2026-10-28T11:09:56Z; the Instances row
above). A Cloud Monitoring uptime check on `/health` requires `"status":"ok"` every
minute (owner, 2026-10-28T21:53:05Z; step 8 above); the owner adds an email
notification channel and an alerting policy on it in the console, so no agent handles
the owner's address. After grading, the owner deletes the check together with the
`MIN_INSTANCES=0` redeploy: six requests a minute keep an instance running, and with CPU
allocated outside requests it costs about as much as the warm one. Still proposals, not
decided (ADR 0081, section 7): a daily
`smoke` run (health, a corpus turn, a web turn, and an Anthropic call) through grade
release and the regrade window; a billing budget alert; a record of the remaining
Tavily credits and provider spend limits before submission; and no key rotation during
the window.

## Verified live, and what is not

The service runs revision `csci599-a2-00004-czm` with one instance kept warm through
grading (`planning/evidence/m8-settled-service-20261028.json`). Every M8 revision
serves the same image, `sha256:4bed118e...`, built once by Cloud Build.

Passed on the deployed service (reports in `planning/evidence/m8-live-*`): the settings
read (T-DEP-02), the smoke and full groups (T-LIVE-01, -04, -05, -08, -09, T-REL-02 with
ten concurrent streams, T-UI-06, T-SEC-02, and the grader tasks GT-02 to GT-15 except
GT-01), durable memory across a redeploy (T-LIVE-07, GT-05, GT-13), the cold-start
group (T-LIVE-06, GT-01; one sample per path, below), and the browser part of T-LIVE-02
(`planning/evidence/m8-live-browser-t-live-02-20261028.json`). The live spoof probe
also passed: behind Google's front end, spoofed `X-Forwarded-For` headers (one hop,
two hops on one line, two field lines) did not escape the per-client limit
(`planning/evidence/m8-live-spoof-20261028.json`).

Failed: the sealed held-out suite B (T-LIVE-03), run once on revision
`csci599-a2-00002-ngw` (the same image). 12 cases ran: 11 passed, 1 failed, 0
inconclusive, 0 system errors; 42 of 43 criteria passed; USD 0.959. The suite passes
only when every case passes, so its result is `passed: false`
(`planning/evidence/m8-suite-b-summary-20261028.json`).

- The failure: case B05 (compound), criterion B05-c1, needs two or more specialized
  agents in turn 1. The judge found that the supervisor routed the question to the
  Research Agent and then finished.
- The owner's decision (2026-10-28T11:34:56Z,
  `planning/prompts/2026-10-28T113456Z-m8-suite-b-b05-record-and-disclose.md`): the
  result is disclosed unchanged, with no routing fix, no rerun, and no re-acceptance.
  Under the held-out protocol a fix would turn suite B into regression evidence and
  need a fresh suite.
- Compound routing worked live elsewhere. The full run's two multi-agent turns
  (T-LIVE-04, `planning/evidence/m8-live-full-20261028.json`) were
  `web-compound-two-agents` (Research Agent, then Summary Agent) and
  `compound-data-research` (Data Agent, then Research Agent). The page's compound
  example ("How many Standards Track PEPs are currently Accepted, and what problem
  does PEP 701 solve?") went to the Data Agent, then the Research Agent, in M4's live
  run (`planning/evidence/m4-live-20261027T080108Z.json`, native, not on Cloud Run).
- The risk that remains: other compound questions may reach one agent only (audit
  G2, G24).

Cold-start figures (T-LIVE-06, GT-01), measured at minimum 0 instances, one sample per
entry path (`planning/evidence/m8-live-cold-20261028.json`). Each sample started a new
instance.

| Entry path | Page | First byte | First token | Done |
| --- | --- | --- | --- | --- |
| Page first, then the page's web example | 5.8 s | 0.16 s | 46.4 s | 48.5 s |
| Chat request first | | 10.3 s | 27.4 s | 28.5 s |

The turn times include the turn's own work (the web example made five Tavily
searches). Grading runs at minimum 1, so a grader normally reaches the warm
instance. A cold start still happens when traffic adds a second or third instance or
when Cloud Run replaces the warm one.

Known limitations:

- J9: the first turn on a fresh instance waits 1.4 to 2.2 s while the provider SDKs
  import (ADR 0086). Not fixed.
- Inside the image, two held-out runner tests fail because the image has no `git`;
  the app does not use it, and the runner runs on the development machine
  (`planning/evidence/m8-container-amd64-20261028/summary.json`). Not fixed: the fix
  changes the frozen evaluator.
- The fresh-project proof uses the shared project (option B, ADR 0083): the already
  enabled APIs, the existing repository, and the existing Firestore database prove only
  that rerunning those steps is safe.
- Shortened or skipped under the owner's instruction to deploy quickly
  (2026-10-28T09:54:46Z):
  - the cold-start check ran one sample per entry path, not three (audit G37 asked
    for three);
  - the container keys scenario (real credentials passed to `docker run`) was not run
    on the amd64 rebuild; M7's keyed run covered it, and the live checks use the real
    keys;
  - the in-image suite was not rerun with the two `git` tests deselected; its one run
    had 1126 passed and those 2 failed.
- The memory peak (29% of 2 GiB) is an owner-read console value, not a measurement
  exported by the checks; the percentile line and the revision were not stated.
- TTL deletion has not been observed. The policies are active, but no stored document
  has reached its `expire_at` yet (the first expire 30 days after their last turn),
  and the emulator does not enforce TTL.
