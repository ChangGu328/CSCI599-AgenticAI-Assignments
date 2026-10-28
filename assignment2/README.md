# Assignment 2: Multi-Agent System with RAG and Orchestration

Status: M0 to M8 complete (see [planning/STATUS.md](planning/STATUS.md)):
dependencies locked, the RAG pipeline with chunk-level citations, the
multi-provider router, the supervisor graph with three agents and the shared
Tavily MCP tool, the FastAPI SSE API with the vanilla chat page, which runs
locally, and durable state with resilience (M6). M6 has one disclosed failed
check: the local held-out suite A passed 9 of 12 cases. The owner chose to
record it unchanged and fix it in a follow-up before M8, whose sealed suite B is
the final acceptance (planning/evidence/m6-completion-addendum-20261028.json).
All grader tasks and live fault cases pass. The container image (M7) is built and
verified locally on linux/arm64 and linux/amd64, including 8 chat turns with real
providers against the container
(planning/evidence/m7-completion-20261028.json). The service runs on Cloud Run (M8)
at <https://csci599-a2-ir4mkrsy5a-wl.a.run.app> with durable Firestore memory, and
the live checks and grader tasks pass there. M8 has one disclosed failed check: the
sealed held-out suite B passed 11 of 12 cases on the deployed service. Case B05
sent a compound question to one agent where two were required. The owner chose to
record and disclose it without a fix
(planning/evidence/m8-completion-addendum-20261028.json and
[docs/sections/deployment.md](docs/sections/deployment.md)).
M9 (evaluation) is complete; M10 (documentation and packaging) is in progress.

Live URL: not deployed yet (Cloud Run deployment is milestone M8).

A chat assistant about the Python Enhancement Proposals (PEPs) and the Python
ecosystem, built as a LangGraph multi-agent system:

- a **supervisor** routes each turn through inspectable state fields to three
  specialized agents: the **Research Agent** (hybrid retrieval over the PEP corpus
  plus live web search), the **Summary Agent** (whole PEPs or recent web coverage),
  and the **Data Agent** (read-only SQL over PEP metadata);
- **RAG** over 711 licensed PEP texts in an embedded Chroma index, with citations
  that link each answer sentence to a chunk ID;
- **Tavily Remote MCP** for live knowledge, with the same `tavily_search` tool used
  by the Research and Summary agents;
- **routing across three companies**: Google Gemini (fast tier), OpenAI (reasoning
  tier), and Anthropic (long-context tier), with every decision visible in the trace;
- a **FastAPI** backend that streams Server-Sent Events to a vanilla HTML/CSS/JS chat
  page with per-turn routing, a trace timeline, and citations.

## Documentation

- [docs/architecture.md](docs/architecture.md): the architecture document (diagram,
  state schema, agents and tools, model and provider per agent, routing table and
  rationale, MCP sharing rationale, RAG pipeline, durable state, deployment). Parts
  that later milestones still have to build are marked "Pending".
- `docs/evaluation.md`: the evaluation report (RAGAS, latency, cost, provider
  comparison). Pending (M9); not written yet.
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
- Every credential is optional for startup: without one, the app still starts,
  `/health` names what is missing, and answers degrade with a notice.
- Durable conversation memory uses Cloud Firestore: set `STATE_BACKEND=firestore` and
  `FIRESTORE_PROJECT_ID`, with Application Default Credentials that may read and write
  that project's Firestore database. Without it, memory is in process only and not
  durable ([docs/architecture.md](docs/architecture.md), Section 10).
- Deployment needs a Google Cloud project with billing enabled (Section "Deploy to
  Cloud Run").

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
(`planning/evidence/m10-prep-t-pkg-03-uv-pip-9c119e4-20261028.json`).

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
- Conversation memory is in process by default: a conversation lasts while the process
  runs. With `STATE_BACKEND=firestore` it is durable in Firestore. A reloaded page
  continues its session from memory (`GET /api/sessions/{session_id}/messages`).
- Usage limits: one client address may start 60 turns per hour, and new turns stop for
  the day once the estimated model cost reaches USD 5.00 per instance; a refused
  request gets HTTP 429 with a plain message. `.env.example` sets both, and 0 turns a
  limit off.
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

The `Dockerfile` builds the image Cloud Run will run: `python:3.13-slim` pinned by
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
```

Ordinary tests never call a paid provider or the network. Live probes and
evaluations need an explicit `--online` or `--live URL` flag and the keys in `.env`.

## Package the source ZIP

```sh
python3 scripts/package_source.py build --commit HEAD --output .artifacts/release
python3 scripts/package_source.py verify --zip <zip> --manifest <zip>.manifest.json --gitleaks both
python3 scripts/package_source.py reproduce --zip <zip> --report <fresh path>
python3 scripts/package_source.py compare --accepted git:<accepted commit> --release <zip>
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
ran on the same application files (ADR 0073).

## Secret scanning

No credential is in the source or the ZIP: keys live only in `.env` (never committed,
never packaged), and, once deployed (planned for M8), in Secret Manager. To scan an extracted source ZIP with Gitleaks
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

> **Draft; verified in M8.** M7 adds the `Dockerfile`, `.dockerignore`, and
> `.gcloudignore`, and M8 adds `deploy.sh`, runs these steps in order on the real
> project, and replaces this draft with the verified commands (T-DEP-01). Until then,
> none of these commands has been run for Assignment 2.

```sh
export GCP_PROJECT_ID=<your-project-id>
export GCP_REGION=us-west2
export SERVICE=csci599-a2
gcloud config set project "$GCP_PROJECT_ID"

# 1. APIs
gcloud services enable run.googleapis.com cloudbuild.googleapis.com \
  artifactregistry.googleapis.com secretmanager.googleapis.com firestore.googleapis.com

# 2. Image repository and durable state store
gcloud artifacts repositories create "$SERVICE" --repository-format=docker \
  --location="$GCP_REGION" --labels=app=csci599-a2
gcloud firestore databases create --database="(default)" --location="$GCP_REGION" \
  --type=firestore-native
# Delete idle conversations: a TTL policy on expire_at (written 30 days after a turn)
for group in langgraph_threads checkpoints blobs writes; do
  gcloud firestore fields ttls update expire_at --collection-group="$group" --enable-ttl
done

# 3. Runtime service account and its roles
gcloud iam service-accounts create "$SERVICE-runtime" --display-name="$SERVICE runtime"
RUNTIME_SA="$SERVICE-runtime@$GCP_PROJECT_ID.iam.gserviceaccount.com"
gcloud projects add-iam-policy-binding "$GCP_PROJECT_ID" \
  --member="serviceAccount:$RUNTIME_SA" --role=roles/datastore.user

# 4. Secrets, read from .env without printing them; printf '%s' adds no trailing
#    newline, which would break every provider call
for pair in openai:OPENAI_API_KEY anthropic:ANTHROPIC_API_KEY google:GOOGLE_API_KEY tavily:TAVILY_API_KEY; do
  name="$SERVICE-${pair%%:*}-api-key"; var="${pair#*:}"
  printf '%s' "$(grep -E "^$var=" .env | cut -d= -f2-)" | gcloud secrets create "$name" \
    --data-file=- --replication-policy=automatic --labels=app=csci599-a2
  gcloud secrets add-iam-policy-binding "$name" \
    --member="serviceAccount:$RUNTIME_SA" --role=roles/secretmanager.secretAccessor
done

# 5. Build the index first: the image contains it, the source ZIP does not
uv run --frozen python -m src.rag.ingest build
uv run --frozen python -m src.rag.verify_index

# 6. Build the image with Cloud Build (the upload must include chroma_index/ and data/generated/)
IMAGE="$GCP_REGION-docker.pkg.dev/$GCP_PROJECT_ID/$SERVICE/$SERVICE:$(git rev-parse --short HEAD)"
gcloud builds submit --tag "$IMAGE"

# 7. Deploy
gcloud run deploy "$SERVICE" --image "$IMAGE" --region "$GCP_REGION" \
  --service-account "$RUNTIME_SA" --allow-unauthenticated \
  --memory "${MEMORY:-1Gi}" --cpu 1 --concurrency 10 --timeout 300 \
  --min-instances 0 --max-instances 3 --labels app=csci599-a2 \
  --set-env-vars "STATE_BACKEND=firestore,FIRESTORE_PROJECT_ID=$GCP_PROJECT_ID" \
  --set-secrets "OPENAI_API_KEY=$SERVICE-openai-api-key:latest,ANTHROPIC_API_KEY=$SERVICE-anthropic-api-key:latest,GOOGLE_API_KEY=$SERVICE-google-api-key:latest,TAVILY_API_KEY=$SERVICE-tavily-api-key:latest"

# 8. Verify
URL=$(gcloud run services describe "$SERVICE" --region "$GCP_REGION" --format='value(status.url)')
curl -fsS "$URL/health"
```

M8 confirms these on the real project, so they are not guessed here: the roles the
Cloud Build service account needs on a fresh project, the memory size from the measured
index (at least 1 GiB), and the plan's startup probe on `/health` and deploy by image
digest ([docs/architecture.md](docs/architecture.md), Section 11). The service is public (`--allow-unauthenticated`), as the
handout's live URL requires.

## Cost and access

As of 2026-10-28:

- **Access.** Nothing is deployed, so there is no public endpoint yet. The planned
  service is public and unauthenticated (handout Section 5.1), with lenient usage
  limits: 60 turns per hour per client address, and USD 5.00 of estimated model cost
  per instance and day (so the daily ceiling is the instance count times that).
- **Model prices** (USD per million tokens, read 2026-10-25): `gemini-3.8-flash` $0.75
  input and $3.75 output through 2026-12-31 (doubling on 2027-01-01); `gpt-6-sol` $2.00
  and $10.00 (higher above 272,000 input tokens); `claude-sonnet-5-5` $2.00 and $10.00.
  The full table, with cached-input rates and sources, is in
  [docs/architecture.md](docs/architecture.md), Section 5.7.
- **Index build.** USD 0.0694 of OpenAI embeddings for the whole corpus (2026-10-25).
- **Per turn.** A turn makes one supervisor call on Gemini per routing hop plus one
  that decides to finish, one call per agent round (an agent that searches and then
  answers uses two), and one final-answer call, usually on OpenAI, plus its Tavily
  searches and query embeddings: a one-hop corpus question makes five LLM calls. In the M5 live browser run of 2026-10-27 (8 turns with real providers,
  `planning/evidence/m5-live-browser-run3-20261027.json`), the LLM calls cost USD
  0.325 in total, from USD 0.0014 to USD 0.114 per turn (USD 0.041 on average); Tavily
  credits are not included. The evaluation's cost and latency per query:
  Pending (M9), in `docs/evaluation.md`.
- **Cloud Run (planned for M8).** Minimum 0 instances, so an idle service would run no
  instance; maximum 3 instances caps scale-out. Firestore and Secret Manager would be
  billed per use.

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
  (`https://mcp.tavily.com/mcp/`); planned for the deployment (M8): Google Cloud Run,
  Cloud Build, Artifact Registry, Firestore, and Secret Manager.
- Adapted code is marked in place with `# Adapted from <source URL> - <rationale>`
  (for example the checkpoint version scheme in `src/state/firestore_saver.py`, from
  LangGraph's reference in-memory saver).
