# Assignment 2: Multi-Agent System with RAG and Orchestration

Status: final. All milestones, M0 to M10, are complete
([planning/STATUS.md](planning/STATUS.md)); the final rubric audit (T-AUDIT-01) and its
exceptions are recorded in `planning/evidence/m10-t-audit-01-result-20261029.json`. Two
acceptance checks failed and are disclosed unchanged, by the owner's decisions: the local held-out suite A passed 9
of 12 cases (M6, `planning/evidence/m6-completion-addendum-20261028.json`), and the
sealed held-out suite B passed 11 of 12 cases on the deployed service (M8,
`planning/evidence/m8-completion-addendum-20261028.json`; see "Known limitations").

Live URL: <https://csci599-a2-ir4mkrsy5a-wl.a.run.app> (Cloud Run, `us-west2`; one
instance is kept warm through grading).

A chat assistant about the Python Enhancement Proposals (PEPs) and the Python
ecosystem, built as a LangGraph multi-agent system:

- a **supervisor** routes each turn through inspectable state fields to three
  specialized agents: the **Research Agent** (hybrid retrieval over the PEP corpus
  plus live web search), the **Summary Agent** (whole PEPs, a web page, pasted text, or
  recent web coverage),
  and the **Data Agent** (read-only SQL over PEP metadata);
- **RAG** over 711 licensed PEP texts in an embedded Chroma index, with citations
  that link each answer sentence to a chunk ID;
- **Tavily Remote MCP** for live knowledge, with the same `tavily_search` and
  `tavily_extract` tools used by the Research and Summary agents;
- **routing across three companies**: Google Gemini (fast tier), OpenAI (reasoning
  tier), and Anthropic (long-context tier), with every decision visible in the trace;
- a **FastAPI** backend that streams Server-Sent Events to a vanilla HTML/CSS/JS chat
  page with per-turn routing, a trace timeline, and citations.

## Documentation

- [docs/architecture.md](docs/architecture.md): the architecture document (diagram,
  state schema, agents and tools, model and provider per agent, routing table and
  rationale, MCP sharing rationale, RAG pipeline, durable state, deployment).
- [docs/evaluation.md](docs/evaluation.md): the evaluation report (RAGAS metrics,
  latency with time to first token, cold and warm, cost per query, and the comparison
  across the routed providers), with [docs/cost_analysis.md](docs/cost_analysis.md)
  for the per-role and infrastructure costs.
- [docs/sections/deployment.md](docs/sections/deployment.md): the container and the
  Cloud Run deployment in full (settings, resources, live checks).
- `PROCESS_LOG.md`: the owner's process log (handout Section 5.5).
- [AGENTS.md](AGENTS.md): the working rules for this assignment.
- `planning/`: the development records (requirements, test plan, decisions, prompts,
  and evidence). They document how the work was done; the architecture document, not
  the planning files, describes the current system.

## Provider requirements

| Variable | Needed for | Without it |
| --- | --- | --- |
| `OPENAI_API_KEY` | the reasoning tier (`gpt-6-sol`), query embeddings, and building the index (`text-embedding-3-small`) | corpus search is unavailable; reasoning calls fall back to the other providers |
| `ANTHROPIC_API_KEY` | the long-context tier (`claude-sonnet-5-5`) | long-context calls fall back to OpenAI, then Gemini |
| `GOOGLE_API_KEY` | the fast tier (`gemini-3.8-flash`) | fast calls fall back to OpenAI, then Anthropic |
| `TAVILY_API_KEY` | live web search through Tavily Remote MCP | answers come from the corpus, with a notice that web search failed |

- Copy `.env.example` to `.env` (never commit `.env`) and fill in the keys. Every
  setting in `src/config.py` is listed there with its default (a test checks this), and
  the exact model IDs are pinned there. `python main.py` also reads `PORT` and `HOST`,
  and Cloud Run sets `PORT` and `K_SERVICE` ([docs/architecture.md](docs/architecture.md),
  Section 8.3).
- For a local run every credential is optional: without one, the app still starts,
  `/health` names what is missing, and answers degrade with a notice.
- For deployment all four keys are required: `deploy.sh` stops unless each of the four
  secrets exists in Secret Manager with an enabled version. `deploy/create_secrets.sh`
  lets a key be skipped, but `deploy.sh` then refuses to deploy until that secret has a
  value.
- Durable conversation memory uses Cloud Firestore: set `STATE_BACKEND=firestore` and
  `FIRESTORE_PROJECT_ID`, with Application Default Credentials that may read and write
  that project's Firestore database. Without it, memory is in process only and not
  durable ([docs/architecture.md](docs/architecture.md), Section 10).
- Deployment needs a Google Cloud project with billing enabled (Section "Deploy to
  Cloud Run (fresh Google Cloud project)").

## Setup

Requirements: Python 3.13 (the handout's `python:3.13-slim`; `.python-version` pins
3.13.15) and either uv 0.12.18 or pip. Run every command from this directory.

With uv (the locked environment, including the test tools):

```sh
uv sync --locked --dev
```

With pip (runtime packages only, from the pinned and hashed `requirements.txt`):

```sh
python3.13 -m venv .venv
.venv/bin/python -m pip install --require-hashes -r requirements.txt
```

`requirements.txt` is exported from `uv.lock` (`uv export --frozen --no-dev --format
requirements.txt`), so both paths install the same versions. The test tools (pytest,
ruff, mypy) are in the uv `dev` group only. Both paths were checked from an extracted
source ZIP on macOS: uv with Python 3.13.15 (from `.python-version`), pip with Python
3.13.7. Each installed and started the app; the pip install downloaded from PyPI
(`planning/evidence/m10-prep-t-pkg-03-uv-pip-58c568e-20261028.json`).

## Build the corpus index

The source ZIP and Git do not contain the generated index (`chroma_index/`) or the
Data Agent's metadata database (`data/generated/`). One command builds both from the
pinned PEP corpus:

```sh
uv run --frozen python -m src.rag.ingest build      # paid: OpenAI embeddings, about USD 0.07; refuses above USD 1
uv run --frozen python -m src.rag.verify_index      # free: checks the index against the tracked manifests
```

- `ingest build` downloads the `python/peps` archive from GitHub at the pinned commit,
  checks every file against `data/corpus/manifest-v2.json`, chunks the 711 admitted
  PEPs into 16,591 chunks, embeds them (3,471,132 tokens billed, USD 0.0694, on
  2026-10-25), and writes `chroma_index/` and `data/generated/peps.sqlite`. It needs
  network access to GitHub and `OPENAI_API_KEY`.
- Free helpers: `ingest estimate` verifies the corpus and prints the chunk plan and
  cost estimate without embedding; `ingest build-db` rebuilds only the metadata
  database when a matching index exists.
- With the pip environment, run the same modules with `.venv/bin/python -m ...`.
- Details: [docs/architecture.md](docs/architecture.md), Section 7.

## Run locally

```sh
uv run --frozen uvicorn main:app --host 127.0.0.1 --port 8080
```

With the pip environment: `.venv/bin/python -m uvicorn main:app --host 127.0.0.1
--port 8080`. Then open <http://127.0.0.1:8080/>.

- `POST /api/chat` streams the answer as Server-Sent Events (`trace`, `token`,
  `citation`, `error`, `done`); `GET /health` reports each dependency and returns
  HTTP 200 also when degraded; `GET /api/chunks/{chunk_id}` returns one cited chunk.
- Conversation memory: the deployed service keeps it durably in Firestore
  (`STATE_BACKEND=firestore`). A local run keeps it in process unless you set
  `STATE_BACKEND=firestore` and `FIRESTORE_PROJECT_ID` (see "Provider requirements"),
  so a local conversation then lasts only while the process runs. A reloaded page
  continues its session from memory (`GET /api/sessions/{session_id}/messages`).
- Usage limits: one client address may start 60 turns per hour by default (the deployed
  service allows 120), and new turns stop for the day once the estimated model cost
  reaches USD 5.00 per instance; a refused request gets HTTP 429 with a plain message.
  `.env.example` sets both, and 0 turns a limit off.
- Try a corpus question ("What does PEP 8 say about indentation?"), a current-events
  question ("What is new in the latest Python release?"), a summary ("Summarize PEP
  572"), a page to summarize ("Summarize this page: <URL>"), and a counting question
  ("How many PEPs are Final?"). The page shows which
  agents ran, which provider and model answered each call and why, the trace, and the
  citations.

To try the page without credentials, a labeled test-double server runs the same app
over scripted models and a fake Tavily server. Its answers are scripted, not real:

```sh
uv run --frozen python tests/app/serve_ui_doubles.py --port 8765
```

Its `/health` and health badge describe the harness's labeled doubles, not a real
deployment.

## Run the container locally

The `Dockerfile` builds the image Cloud Run runs: `python:3.13-slim` pinned by
digest, a non-root user, `tini` as PID 1, and uvicorn on the injected `PORT`. The
build copies the generated index, so build the index first (see above). From this
directory:

```sh
docker build -t csci599-a2:local .
docker run --rm -p 127.0.0.1:8080:8080 --env-file .env csci599-a2:local
```

Without `--env-file` the container still starts and `/health` names what is
missing. Keys stay in `.env` and never enter the image. The image design, the
ignore files, the container checks (`scripts/verify_container.py`), and the
measurements are in [docs/sections/deployment.md](docs/sections/deployment.md).

## Tests and checks

```sh
python3 -m unittest discover -s tests -p "test_*.py"     # foundation tests, standard library only
python3 scripts/workflow.py check                         # foundation and ledger check (writes a record)
uv run --frozen pytest -q                                 # application tests, offline, no paid call
uv run --frozen ruff check . && uv run --frozen ruff format --check . && uv run --frozen mypy
uv run --frozen python scripts/dependency_audit.py        # needs network: queries the PyPI advisory API
uv run --frozen python scripts/compatibility.py --offline
uv run --frozen python scripts/verify_firestore_saver.py  # needs the gcloud Firestore emulator
python3 scripts/verify_container.py contract              # Dockerfile contract, no Docker needed
```

The container checks (`scripts/verify_container.py`, needs Docker) and the live checks
(`scripts/verify_live.py --live <URL>`, bounded paid turns with `--max-usd`) are
described in [docs/sections/deployment.md](docs/sections/deployment.md).

Ordinary tests never call a paid provider or the network. Live probes and
evaluations need an explicit `--online` or `--live URL` flag and the keys in `.env`.

## Package the source ZIP

```sh
python3 scripts/package_source.py build --commit HEAD --output .artifacts/release
python3 scripts/package_source.py verify --zip <zip> --manifest <zip>.manifest.json --gitleaks both
python3 scripts/package_source.py reproduce --zip <zip> --report <fresh path>
python3 scripts/package_source.py compare --accepted git:<accepted commit> --release <zip>
python3 scripts/package_source.py release --zip <zip> --manifest <zip>.manifest.json --accepted <commit> \
  --image-digest <digest> --revision <revision> --label <source_commit label> --report <fresh path>
```

`build` packages the assignment as committed, leaves out `.env`, keys, the generated
index, virtualenvs, and caches (whatever their letter case), and refuses a commit that
contains a secret file or key-like content, such as a Tavily, OpenAI, or Google key. The
ZIP is deterministic for a commit and contains `SOURCE_MANIFEST.json` with the commit
and every file's SHA-256; the release manifest beside it adds the ZIP's digest and
both secret-scan results (next section). `verify` checks a ZIP against its manifest
and rescans it; `reproduce` extracts it into an empty directory, installs, rebuilds
what it can of the index without paid calls, runs the tests, and starts the app;
`compare` checks that the ZIP has exactly the production files of the build that was
deployed and accepted (ADR 0071), or, with `--set application`, that evaluation evidence
ran on the same application files (ADR 0073); `release` writes the release manifest
that records every such comparison, the image digest, and the revision (T-PKG-04).

## Secret scanning

No credential is in the source or the ZIP: keys live only in `.env` (never committed,
never packaged) and, for the deployed service, in Secret Manager. To scan an extracted source ZIP with Gitleaks
and the shipped configuration, run this from the extracted `assignment2/` folder:

```sh
gitleaks dir . --config .gitleaks.toml --redact=100
```

It reports no findings. `.gitleaks.toml` keeps every default rule and adds exact
allowlist entries only.

A scan with Gitleaks' default rules only, or of the folder above this one (where
Gitleaks does not load `.gitleaks.toml`), reports 246 `generic-api-key` findings, all in
`planning/events/`. They are not secrets:

- Each is the SHA-256 digest of a public test file in this repository, which the
  development recorder wrote next to the file's name in 46 event files before
  ADR 0037 changed its format.
- All 246 are listed and verified in
  `planning/evidence/m5-scanner-review-20261027.json`.
- ADR 0037 records that review and the exact allowlist entries, and ADR 0038 the
  reviewed baseline for scanning the Git history.
- The event files are immutable development records, so they stay in the ZIP (owner
  decision, ADR 0072).

The release manifest beside the ZIP records both results: no findings with the shipped
configuration, and the 246 default-rule findings with their rule and folder.

## Deploy to Cloud Run (fresh Google Cloud project)

From this directory, with the Google Cloud CLI installed and an account that owns a
project with billing enabled. `deploy.sh` creates and names every resource
(`csci599-a2`, label `app=csci599-a2`); the resources, IAM roles, and service
settings are listed in [docs/sections/deployment.md](docs/sections/deployment.md).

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

- `./deploy.sh --dry-run --project <project-id>` prints every `gcloud` command of steps
  3 and 5 in order without running any of them, so each step can be read or run by
  hand. A rerun prints `exists:` for a resource that is already there and `created:`
  for one it creates.
- Step 2 must come before step 3: `deploy.sh --setup-only` checks that all four secrets
  exist and exits with status 2 if one is missing, after creating the other resources;
  rerunning it once the secrets exist completes the setup.
- Two hints that `deploy.sh` prints do not run as printed: after a deploy it suggests
  `verify_live.py --live <url> ... --plan` (`--live` and `--plan` cannot be combined;
  use step 6), and `--check` suggests `verify_live.py ... --only T-DEP-02` (use
  `--checks settings --project <project-id>`).
- If the project's `(default)` Firestore database is in Datastore mode, set
  `FIRESTORE_DATABASE=csci599-a2` for steps 3 and 5 to create and use a named
  native-mode database.
- The service settings live in `deploy/service.env` (memory 2 GiB, 1 CPU, concurrency
  10, request timeout 300 s, 1 to 3 instances, a startup probe on `/health`,
  `STATE_BACKEND=firestore`, 120 turns per hour per client, USD 5.00 per instance and
  day); an environment variable of the same name overrides one for a run.

Two one-off setup steps follow step 5. They run by hand, not in `deploy.sh`, because
`deploy.sh` is part of the release linkage (ADR 0071, ADR 0074):

```sh
# 7. Firestore TTL policy: Firestore deletes conversation documents after their
#    expire_at (30 days after the last turn), one policy per collection group.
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

- Firestore deletes expired documents in the background, typically within 24 hours
  after `expire_at`. With a named database, pass its name instead of `(default)`.
- The uptime check uses the `gcloud` defaults: every minute from six regions, about
  259,200 executions a month, within the free allotment of 1 million per project.
  `/health` answers HTTP 200 even when degraded, so the check matches its `status`
  field. Add an email notification channel and an alerting policy on the check in the
  console.
- Both exist in this project, created on 2026-10-28
  (`planning/evidence/m10-ttl-and-uptime-setup-20261028.json`).

### Grading window

One instance is kept warm through grading (minimum 1, owner decision of
2026-10-28T11:09:56Z), and the uptime check of step 8 reads `/health` every minute
(owner decision of 2026-10-28T21:53:05Z). After grading, the owner runs:

```sh
MIN_INSTANCES=0 ./deploy.sh --redeploy --yes
```

which starts a new revision of the same image with a minimum of 0, so an idle service
runs no instance. Delete the uptime check at the same time:

```sh
gcloud monitoring uptime delete \
  projects/csci599-agenticai-510708/uptimeCheckConfigs/csci599-a2-health-hJ93WZgWae0
```

Its six requests a minute would otherwise keep an instance running, and with CPU
allocated outside requests that instance costs about as much as the warm one.

## Known limitations

- **Compound routing.** The sealed held-out suite B passed 11 of 12 cases (42 of 43
  criteria) on the deployed service. Case B05 was a compound question that the
  supervisor routed to the Research Agent alone, where two agents were required. The
  owner chose to disclose it without a fix (2026-10-28T11:34:56Z). Other compound
  questions reached two agents live (T-LIVE-04), but a compound question may stay with
  one agent (audit G2, G24).
- **J9.** The first turn on a fresh instance waits 1.4 to 2.2 s while the provider SDKs
  import (ADR 0086). Not fixed.
- **Cold start.** The cold-start figures were measured at minimum 0 instances, one
  sample per entry path: page first, the page's web example gave its first token at
  46.4 s; a chat request first gave its first token at 27.4 s
  ([docs/evaluation.md](docs/evaluation.md), Section 4.2). Grading runs at minimum 1, so
  a grader normally reaches a warm instance.
- **Two tests inside the image.** Two held-out runner tests fail inside the container
  image, which has no `git`; the app does not use it, and the runner runs on the
  development machine. Not fixed, because the fix changes the frozen evaluator.
- **Fresh-project proof.** The deployment commands above ran on the project shared with
  Assignment 1, where the APIs, the repository, and the Firestore database already existed
  (T-DEP-01, ADR 0083), so the run proves those steps are safe to rerun, not that they
  create everything from nothing.
- **TTL deletion not observed.** Stored conversations carry an `expire_at` timestamp 30
  days after their last turn, and the TTL policy of step 7 is active, but no document
  has expired yet, so the deletion itself has not been seen
  ([docs/architecture.md](docs/architecture.md), Section 10).

## Cost and access

As of 2026-10-28:

- **Access.** The service is public and unauthenticated (handout Section 5.1), with
  lenient usage limits: 120 turns per hour per client address, and USD 5.00 of
  estimated model cost per instance and day (so the daily ceiling is the instance count,
  at most 3, times that).
- **Model prices** (USD per million tokens, re-verified 2026-10-28 and unchanged from
  the 2026-10-25 check that the page's route reasons cite): `gemini-3.8-flash`
  $0.75 input and $3.75 output through 2026-12-31 (doubling on 2027-01-01); `gpt-6-sol`
  $2.00 and $10.00 (higher above 272,000 input tokens); `claude-sonnet-5-5` $2.00 and
  $10.00. The full table is in [docs/architecture.md](docs/architecture.md), Section
  5.7, and [docs/cost_analysis.md](docs/cost_analysis.md).
- **Per query** (provider-priced token usage in live traces,
  [docs/evaluation.md](docs/evaluation.md), Section 5): corpus questions cost USD 0.0263
  on average (median 0.0215, highest 0.0589); the mixed held-out suite B USD 0.0277 on
  average; web and summary requests more (highest USD 0.4194, a compound web question
  with eleven Tavily calls). These are token-count estimates, not reconciled with
  provider bills.
- **Per turn, calls.** A turn makes one supervisor call on Gemini per routing hop plus
  one that decides to finish, one call per agent round (an agent that searches and then
  answers uses two), and one final-answer call, usually on OpenAI: a one-hop corpus
  question makes five LLM calls.
- **Index build.** USD 0.0694 of OpenAI embeddings for the whole corpus (3,471,132
  tokens, 2026-10-25).
- **Cloud Run.** One warm instance costs about USD 2.28 a day
  ([docs/cost_analysis.md](docs/cost_analysis.md)); after grading the minimum goes back
  to 0, so an idle service costs nothing for compute. Firestore is billed per use; its
  free daily quota alone covers more than 600 turns a day.

## External projects and data

- Corpus: the Python Enhancement Proposals from <https://github.com/python/peps> at
  commit `018ddd7eb73daef5b31ccc557cafdda97bf387ba`. Only PEPs whose own Copyright
  section places them in the public domain or under CC0 are embedded; the other 34
  contribute only header metadata.
- Frameworks and libraries, pinned in `requirements.txt`: LangGraph and LangChain
  (graph, LCEL, provider integrations, text splitting), Chroma (vector store),
  `langchain-mcp-adapters` and the MCP Python SDK (Tavily Remote MCP client), FastAPI
  and uvicorn (API and SSE), RAGAS (evaluation), the OpenAI, Anthropic, and Google
  Gen AI SDKs, and `google-cloud-firestore`.
- Services: OpenAI, Anthropic, and Google Gemini APIs; Tavily Remote MCP
  (`https://mcp.tavily.com/mcp/`); Google Cloud Run, Cloud Build, Artifact Registry,
  Firestore, and Secret Manager.
- Adapted code is marked in place with `# Adapted from <source URL> - <rationale>`
  (for example the checkpoint version scheme in `src/state/firestore_saver.py`, from
  LangGraph's reference in-memory saver).
