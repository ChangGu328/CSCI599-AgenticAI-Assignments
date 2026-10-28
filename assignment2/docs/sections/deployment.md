# Deployment on Cloud Run

Status: **prepared, not deployed.** M8's tooling (`deploy.sh`, `deploy/`,
`scripts/verify_live.py`) is written and tested offline (ADR 0080, ADR 0081). The
deploy and every live check run after M6 and M7 merge, with the owner's approval for
each cloud action. Nothing here has run against Cloud Run yet; the only cloud steps
so far are the GCP preparation and the throwaway SSE spike (D8), which showed Cloud
Run passing SSE frames through unbuffered for GET and POST over HTTP/2 and HTTP/1.1.
M10 moves the fresh-project commands below into the README.

## What gets created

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
#    Needs an OpenAI key in .env for the paid embeddings.
uv sync --locked
uv run --frozen python -m src.rag.ingest build --report <fresh report path>

# 2. APIs, repository, staging bucket, service accounts, IAM, and Firestore.
./deploy.sh --setup-only --project <project-id>

# 3. The four secrets: the project owner types or reads the values; nothing echoes them.
deploy/create_secrets.sh --project <project-id>
#    (or: deploy/create_secrets.sh --project <project-id> --from-env-file .env)

# 4. Read-only preflight: local build inputs, the upload list, and every cloud prerequisite.
./deploy.sh --check --project <project-id>

# 5. Build with Cloud Build (linux/amd64) and deploy by digest.
./deploy.sh --project <project-id>

# 6. Verify the live URL (bounded; spends at most --max-usd).
uv run --frozen python scripts/verify_live.py --live <service URL> --checks smoke \
  --max-usd 0.25 --report <fresh report path>
```

`./deploy.sh --dry-run --project <project-id>` prints every `gcloud` command of
steps 2 and 5 in order without running any of them, so each step can be read or run
by hand. Creation steps are idempotent: a rerun prints `exists:` for a resource that
is already there and `creating:` for one it creates, so a deploy log shows which
steps changed something (T-DEP-01). If a project's `(default)` Firestore database is
in Datastore mode, set `FIRESTORE_DATABASE=csci599-a2` for steps 2 and 5 to create
and use a named native-mode database instead.

`deploy.sh` also deploys an image that is already in the repository
(`--image sha256:<digest>`) and starts a new revision of the image now serving
(`--redeploy`), which replaces every instance: the durable-state check uses that.

## Service settings (DEP-11)

The values live in `deploy/service.env`; an environment variable of the same name
overrides one for a run. `verify_live.py --checks settings` reads the deployed
revision and compares it with the same file (T-DEP-02).

| Setting | Value | Reason |
| --- | --- | --- |
| Request timeout | 300 s | Covers the longest turn: the 240 s turn deadline, the 20 s stream grace, the 5 s cancel wait, and 30 s for a cold start (295 s). The handout's value. |
| Concurrency | 10 | The handout's starting point. Turns are I/O-bound (provider and Tavily calls), so one CPU serves ten streams; ten concurrent streams are a check (T-REL-02). One turn per session at a time (per instance). |
| Instances | 0 to 3 | Scale to zero when idle; at most 3 instances bound the cost of traffic and of abuse. |
| Memory | 2 GiB (proposed; 1 GiB is the floor) | About 600 MiB idle with the SDKs loaded (M7). The writable filesystem is memory on Cloud Run, and Chroma rewrites its 161 MB `chroma.sqlite3` on read (audit G33), so 1 GiB leaves little room for ten streams. The peak is read from the service's memory metric after the live runs. |
| CPU | 1 | The handout's value. |
| CPU outside requests | allocated (`--no-cpu-throttling`, proposed) | The app's warm-up (index open, Tavily discovery) runs after startup; with request-based CPU it can stall until the first question, which then pays for it (audit G40, G72, G75). |
| Startup CPU boost | on | Extra CPU during startup and 10 s after it. |
| Execution environment | gen2 (proposed) | Full Linux compatibility, closest to the Docker runtime M7 verified; same price as gen1, possibly slower cold starts. |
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

The criteria are in `evaluation/m8/live_checks_v1.json`, a development set (not a
held-out suite). `--heldout PATH` runs the sealed held-out suite once for T-LIVE-03.
The browser part of T-LIVE-02 is a separate browser run.

## Keeping the URL answering through grading (proposals)

Pending the owner (ADR 0081, section 7): a daily `smoke` run (health, a corpus turn, a
web turn, and an Anthropic call) through grade release and the regrade window; a Cloud
Monitoring uptime check on `/health` that matches `"status":"ok"`; a billing budget
alert; a record of the remaining Tavily credits and provider spend limits before
submission; no key rotation during the window; and, optionally, one minimum instance
for the window.

## Not yet verified

Every item above that touches the cloud: the build as the dedicated account, the
deploy, the probe, IAM, the secrets, durable memory on the real database, cold starts,
and the memory peak. The `gcloud` projection that reads the revision without
environment values is checked against the first real read.
