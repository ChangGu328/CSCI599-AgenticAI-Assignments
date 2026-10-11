# CSCI 599 Assignment 1: Tool-Using Agent with MCP

**Live service: <https://csci599-a1-ir4mkrsy5a-wl.a.run.app>** (`POST /chat`,
`GET /health`, no authentication)

## Overview

This project is a conversational agent served over HTTP. It answers directly when no
tool is needed. Otherwise it chooses among three real MCP servers by the meaning of the
question, and it can chain several dependent tool calls in one turn.

- **HTTP:** FastAPI, with `POST /chat` taking `{"query": "...", "session_id": "..."}`
  and returning `{"response": "..."}`.
- **Agent:** a LangGraph `StateGraph`. Its `answer` node runs the model-and-tool loop.
- **Model:** OpenAI `gpt-5.6-sol` through `langchain-openai` (Responses API, streamed).
- **Memory:** LangGraph's native `InMemorySaver` checkpointer. Each `session_id` maps to
  a LangGraph `thread_id`, and the subclass keeps only the latest checkpoint per session.
- **Tools:** three MCP servers, discovered with `tools/list` and invoked with
  `tools/call` through the `langchain.mcp` adapter over `fastmcp` clients:
  - Filesystem: local, stdio;
  - Open-Meteo weather: local, stdio;
  - Tavily search: hosted, Streamable HTTP.
- **Deployment:** a multi-stage, non-root Docker image on Google Cloud Run in `us-west2`
  (Los Angeles), deployed by [deploy.sh](deploy.sh).

The Filesystem server reads four bundled notes: a fictional four-day Los Angeles trip
plan. They give the agent natural reasons to combine tools. For example, "What should I
pack for Day 1?" reads the itinerary and the packing guide, geocodes the day's city,
and fetches its forecast.

Process records: [PROCESS_LOG.md](PROCESS_LOG.md) has the development account, and
[planning/](planning/) has the requirements, decisions, and evidence.

## Live URL

```sh
curl -sS https://csci599-a1-ir4mkrsy5a-wl.a.run.app/health
curl -sS https://csci599-a1-ir4mkrsy5a-wl.a.run.app/chat \
  -H 'Content-Type: application/json' \
  -d '{"query":"I start my bundled Los Angeles trip today. Which city is Day 1, and what is today'\''s forecast high there?","session_id":"grader-1"}'
```

`/health` reports `ok` or `degraded`, plus each integration's availability, without
calling any provider. Reuse a `session_id` for follow-up questions. Memory lasts while
the single Cloud Run instance is alive, and a session is forgotten after 30 idle
minutes.

Example questions and their typical tool paths. The model picks tools from the meaning
of the question; there is no fixed routing.

| Question | Typical tool path |
| --- | --- |
| "What is 19 plus 23?" | No tool |
| "Which city is Day 3 of my trip?", then "And what is its weather today?" | Read the itinerary, then use session memory, geocode Pasadena, California, and get the forecast |
| "Based on today's forecast for Day 1, what should I pack according to my packing guide?" | Read the itinerary and packing guide, geocode Santa Monica, get the forecast |
| "Is my planned trip within its budget once the reserve is kept?" | Read the budget, then answer by arithmetic |
| "Answer the first open question in my trip notes with a current official source." | Read the open questions, then search the web |
| "What is today's forecast high in Kyoto, Japan?" | Geocode, then get the forecast |

## MCP servers

| Server | Transport | Version | Tools exposed to the model | Restrictions |
| --- | --- | --- | --- | --- |
| Filesystem (`@modelcontextprotocol/server-filesystem`) | Local stdio | 2026.8.31 | `filesystem_read_text_file` | Reads only the four bundled note filenames (schema `enum`) from a temporary read-only snapshot; no listing, search, write, or absolute path |
| Open-Meteo (`open-meteo-mcp-server`) | Local stdio | 2.5.0 | `weather_geocode_location`, `weather_get_forecast` | Two of the 17 upstream tools; public place names only; forecast coordinates must come from a geocode in an earlier model round of the same turn; fixed fields; up to 7 days |
| Tavily search (hosted) | Streamable HTTP, `https://mcp.tavily.com/mcp/` | Hosted service | `tavily_search` | Fixed endpoint, bearer credential, 1-3 results per call |

Both Node servers run on the MCP TypeScript SDK 1.31.0, pinned by an npm override
([ADR 0027](planning/decisions/0027-mcp-sdk-advisory-upgrade.md)).

The MCP client wrapper is `MCPGateway` in [app/mcp_gateway.py](app/mcp_gateway.py):
- At startup it discovers each server's tools with `tools/list`.
- It binds each allowed tool to a restrictive JSON Schema and checks every model
  request against that schema.
- It translates the validated arguments, sends `tools/call`, and bounds and sanitizes
  the result.

Transport failures, server tool errors, and malformed responses become controlled tool
errors that the model sees, never crashes. A Tavily outage at startup leaves the
service running; `/health` reports `degraded`.

**Why Open-Meteo is the third server.** Filesystem gives static local content and
Tavily gives broad, unstructured web results. Open-Meteo adds keyless, structured, live
data and a genuinely dependent two-step chain: a geocode result supplies the
coordinates for the forecast, so the answer must use what a tool actually returned.
With the trip notes, the three servers combine in one question: read a note, geocode
the city it names, fetch the forecast, and look up current details on the web.

The four notes are described in [data/README.md](data/README.md):
- `la-trip-itinerary.md`: Day 1 Santa Monica, Day 2 Los Angeles, Day 3 Pasadena, Day 4
  Long Beach;
- `la-trip-packing-guide.md`: packing rules keyed to the forecast fields;
- `la-trip-budget.md`;
- `la-trip-open-questions.md`.

Trip days are relative, so "Day 1 is today" always falls within the forecast range.

## Architecture diagrams

### Diagram 1: System architecture

```mermaid
flowchart TB
    CLIENT["HTTP client"] -->|"POST /chat: query, session_id"| API["FastAPI endpoint: app/api.py<br/>validation, size limits, concurrency, GET /health"]
    API -->|"JSON response"| CLIENT
    API -->|"invoke with thread_id = session_id"| S
    subgraph GRAPH["LangGraph StateGraph: app/agent.py"]
        S(("START")) --> NODE["answer node:<br/>model and tool loop"] --> E(("END"))
    end
    E -->|"final answer"| API
    NODE <-->|"restore history / save completed turn"| MEM[("Checkpointer: PruningInMemorySaver<br/>LangGraph InMemorySaver, latest checkpoint per thread")]
    NODE <-->|"messages and tool schemas / streamed text or tool calls"| LLM["LLM backend: OpenAI GPT-5.6 Sol<br/>Responses API via langchain-openai"]
    NODE <-->|"tool name and arguments / bounded result or tool error"| GW["MCP client wrapper: MCPGateway<br/>langchain.mcp MCPAdapter + fastmcp clients<br/>schema validation and translation"]
    GW <-->|"stdio JSON-RPC<br/>tools/list, tools/call"| FS["Filesystem MCP server<br/>read-only LA trip notes"]
    GW <-->|"stdio JSON-RPC<br/>tools/list, tools/call"| OM["Open-Meteo MCP server<br/>geocoding and forecast"]
    GW <-->|"Streamable HTTP<br/>tools/list, tools/call"| TV["Tavily search MCP server<br/>hosted"]
    OM <-->|"HTTPS"| OMAPI["Open-Meteo public API"]
    API -->|"request metadata only"| LOG["Metadata logs: private file locally, stdout on Cloud Run"]
```

The whole loop runs inside the single `answer` node. Only a completed turn is written
to the checkpointer, and tool transcripts from earlier turns are compacted away after
each successful turn.

### Diagram 2: Tool invocation flow

```mermaid
flowchart TD
    Q["User query: POST /chat"] --> ENTRY["Agent entry: validate the request, lock the session,<br/>restore history from the checkpointer, start the 180 s turn deadline"]
    ENTRY --> REASON["LLM reasoning step: a GPT-5.6 Sol call with the system instruction,<br/>history, query, tool schemas, and any tool results so far"]
    REASON --> DECIDE{"Does the response request tool calls?"}
    DECIDE -->|"yes"| SELECT["Tool selection: check the tool name, call ID, and JSON Schema;<br/>a forecast needs coordinates from an earlier geocode"]
    SELECT --> CALL["MCP tools/call request through MCPGateway"]
    CALL --> SERVER["MCP server response: Filesystem, Open-Meteo, or Tavily"]
    SERVER --> RESULT["Bounded result, or a controlled tool error, appended to the turn"]
    RESULT -->|"loop back: another reasoning step decides whether more tools are needed"| REASON
    DECIDE -->|"no"| SYNTH["LLM synthesis step: final text grounded in the tool results"]
    SYNTH --> CHECK{"Explicit quotation request satisfied?"}
    CHECK -->|"yes"| SAVE["Save the turn to the checkpointer;<br/>compact earlier tool transcripts"]
    CHECK -->|"no"| FIX["One correction round, otherwise a labeled answer"]
    FIX --> SAVE
    SAVE --> RESP["Final response: JSON with the answer"]
    REASON -. "deadline reached" .-> LATE["Labeled partial answer, or a controlled error"]
```

Production sets no tool-call or model-call budget
([ADR 0020](planning/decisions/0020-remove-output-and-call-budgets.md)). A turn may
loop as often as it needs, and the 180-second deadline bounds looping and cost. The
reasoning and synthesis steps are the same streamed model call: its output decides
whether the loop continues or the answer is final.

### Diagram 3: Deployment topology

```mermaid
flowchart TB
    subgraph LOCAL["Local development: macOS with Docker Desktop"]
        ENV[".env, git-ignored:<br/>OPENAI_API_KEY, TAVILY_API_KEY,<br/>OPENAI_MODEL, A1_* settings"]
        ENV -->|"read at startup by app/settings.py"| NATIVE["Native service: uv run python main.py<br/>127.0.0.1:8080"]
        ENV -->|"set -a; . ./.env; set +a"| SHELL["Shell environment variables"]
        SHELL -->|"docker run -e OPENAI_API_KEY -e TAVILY_API_KEY"| DOCKER["Local Docker container<br/>same Dockerfile, user 10001"]
        SHELL -->|"plus GCP_PROJECT_ID, GCP_REGION"| SCRIPT["deploy.sh"]
    end
    SRC["Assignment source and Dockerfile"] --> SCRIPT
    SCRIPT -->|"gcloud builds submit"| IMAGE["Docker image<br/>built by Cloud Build for linux/amd64"]
    IMAGE -->|"push, tagged with the Git commit"| AR["Artifact Registry<br/>us-west2-docker.pkg.dev/csci599-agenticai-510708/csci599"]
    AR -->|"gcloud run deploy --image by digest"| RUN["Cloud Run service csci599-a1<br/>us-west2, 1 GiB, 1 vCPU, 0-1 instances"]
    SCRIPT -->|"--set-env-vars OPENAI_API_KEY, TAVILY_API_KEY, OPENAI_MODEL<br/>values from the shell variables"| RUN
    RUN --> URL["Live URL<br/>https://csci599-a1-ir4mkrsy5a-wl.a.run.app"]
    NATIVE <-->|"same cloud model"| LLM["OpenAI GPT-5.6 Sol API"]
    DOCKER <-->|"same cloud model"| LLM
    RUN <-->|"same cloud model"| LLM
    RUN -->|"stdout metadata"| LOGS["Cloud Logging"]
```

Local development and Cloud Run use the same cloud model; no local model is used.
Cloud Run also injects `PORT` and `K_SERVICE`. With `K_SERVICE` set, the service binds
`0.0.0.0` and logs to stdout.

## Setup and local run

Prerequisites:
- uv 0.12.18, which installs Python 3.13.15 from `.python-version`;
- exactly Node 24.21.0 with npm 11.19.0 on `PATH`. The service refuses to start with
  another Node version; use a version manager or the
  [official distribution](https://nodejs.org/dist/v24.21.0/);
- an OpenAI API key with access to `gpt-5.6-sol`, and a Tavily API key;
- Git, only for the ignore-policy tests.

From this directory:

```sh
uv sync --locked --dev
npm ci --ignore-scripts
cp .env.example .env    # then set OPENAI_API_KEY and TAVILY_API_KEY
chmod 600 .env
uv run --frozen python main.py
```

The service listens on `127.0.0.1:8080`. In another terminal:

```sh
curl -sS http://127.0.0.1:8080/health
curl -sS http://127.0.0.1:8080/chat -H 'Content-Type: application/json' \
  -d '{"query":"Remember my public project label is Orion.","session_id":"demo-a"}'
curl -sS http://127.0.0.1:8080/chat -H 'Content-Type: application/json' \
  -d '{"query":"What project label did I give you?","session_id":"demo-a"}'
```

Settings come from the environment, then `.env`; an empty value means the default.
[.env.example](.env.example) lists all of them. The main defaults:

| Setting | Default |
| --- | --- |
| `OPENAI_MODEL` | `gpt-5.6-sol` |
| `A1_MCP_MODE` | `all`. `local` omits Tavily; `off` disables tools. |
| `A1_REQUEST_TIMEOUT_SECONDS` | 180, the turn deadline |
| `A1_MODEL_TIMEOUT_SECONDS` | 120, the inactivity limit for each model call |
| `A1_MAX_SESSIONS`, `A1_MAX_TURNS`, `A1_MAX_CONCURRENT_REQUESTS` | 128, 32, 8 |
| `A1_SESSION_IDLE_SECONDS` | 1800 |
| `A1_MAX_TOOL_CALLS`, `A1_MAX_MODEL_CALLS`, `A1_MAX_OUTPUT_TOKENS` | No limit; optional, for evaluation runs |

Requests are limited to a 32 KiB body and a 4,096-character query. Locally, metadata
logs go to `.artifacts/runtime-logs/`. Logs record identifiers, counts, tool names, and
timings, never prompts or answers. [docs/runtime-limits.md](docs/runtime-limits.md) has
every limit.

Checks that need no keys:

```sh
uv run --frozen pytest -q
uv run --frozen ruff check . && uv run --frozen ruff format --check . && uv run --frozen mypy
python3 scripts/workflow.py check
uv run --frozen python -m scripts.verify_m5 --offline --output planning/evidence/m5-native-offline-local-YYYYMMDD.json
uv run --frozen python -m scripts.verify_m4 --offline --suite heldout --output planning/evidence/m4-behavior-heldout-offline-local-YYYYMMDD.json
```

Each report path must be new; reports are never overwritten. The live verifiers make
paid calls and run only when you invoke `--online`, `--container IMAGE`, or
`--live URL` explicitly.

## Container

The [Dockerfile](Dockerfile) builds a multi-stage image
([ADR 0024](planning/decisions/0024-m5c-container-image-and-acceptance.md)):
- every base image is pinned by digest;
- Python packages come from `uv.lock`, and the MCP servers from `package-lock.json`;
- the runtime is `python:3.13.15-slim` plus the official Node 24.21.0 binary and `tini`;
- it has no npm or `npx`, so startup never downloads packages;
- it runs as user `10001`, binds `0.0.0.0` on `PORT` (default 8080), and logs to
  stdout.

```sh
docker build -t csci599-a1 .
set -a; . ./.env; set +a
docker run --rm -p 127.0.0.1:8080:8080 -e OPENAI_API_KEY -e TAVILY_API_KEY csci599-a1
```

Pass credentials only as named variables (`-e NAME`). Do not use `--env-file .env`: its
`HOST=127.0.0.1` would bind loopback inside the container. The image contains no
credentials, `.env`, tests, or planning records.

Container checks:
- `scripts/verify_m5.py --container-contract` needs no Docker and runs in CI;
- `--container-smoke IMAGE` makes no paid call. It checks the identity and contents,
  scans the exported filesystem for secrets, starts with `--network none`, checks
  Tavily-outage health, and sends an early `SIGTERM`;
- `--container IMAGE` runs the full native case plan against a hardened container:
  read-only root filesystem, no capabilities, 1 GiB, and `PORT=9090`.

## Cloud Run deployment

Requirements:
- the gcloud CLI, signed in to an account that owns the project;
- `.env` with both API keys.

From this directory:

```sh
set -a; . ./.env; set +a
GCP_PROJECT_ID=csci599-agenticai-510708 GCP_REGION=us-west2 sh deploy.sh
```

[deploy.sh](deploy.sh) is idempotent
([ADR 0025](planning/decisions/0025-m6-cloud-run-deployment.md)):
1. It enables the Cloud Run, Cloud Build, and Artifact Registry APIs.
2. It creates the Artifact Registry repository `csci599` in `us-west2` and the runtime
   service account `csci599-a1-runtime`, which holds no project roles.
3. It builds the Dockerfile with Cloud Build and pushes the image, tagged with the Git
   commit.
4. It deploys service `csci599-a1` by image digest, with these settings:
   - `--allow-unauthenticated`, `--memory 1Gi`, `--cpu 1`;
   - `--min-instances 0`, `--max-instances 1`, `--concurrency 8`;
   - `--timeout 300`, `--cpu-boost`, `--execution-environment gen2`;
   - a liveness probe on `/health`.
5. It passes the keys and model with `--set-env-vars` from the sourced shell variables.

The script never prints the keys. Anyone with view access to the Cloud Run service can
still read them in the revision configuration.

`us-west2` is Los Angeles. The handout pairs `us-west1` with Los Angeles, but gcloud
lists `us-west1` as Oregon.

The current release:

| Item | Value |
| --- | --- |
| URL | <https://csci599-a1-ir4mkrsy5a-wl.a.run.app> |
| Project / region | `csci599-agenticai-510708` / `us-west2` |
| Revision | `csci599-a1-00003-zrg`, serving 100 percent of traffic |
| Image | `us-west2-docker.pkg.dev/csci599-agenticai-510708/csci599/csci599-a1@sha256:b6db1ab9c4a1c69bae45b58f2f2484d556bdd20ec783c0e17cc20c2bac5b64e8` |
| Built from | commit `39eca92` with Cloud Build `b577da49` ([record](planning/evidence/m6-redeploy-sdk-20261007.json)) |

Verify a deployment with the live checker. It makes paid calls:

```sh
GCP_PROJECT_ID=csci599-agenticai-510708 uv run --frozen python -m scripts.verify_m5 \
  --live https://csci599-a1-ir4mkrsy5a-wl.a.run.app --output planning/evidence/m6-live-<label>-YYYYMMDD.json
```

Troubleshooting:
- `/health` returns 503 only when a local stdio MCP child has failed, which triggers a
  liveness restart. An unavailable Tavily keeps HTTP 200 with `degraded`.
- Read request metadata with
  `gcloud logging read 'resource.labels.service_name="csci599-a1"' --project csci599-agenticai-510708`.

## Verification summary

Every live result below comes from an explicit, bounded run that keeps only metadata.
The reports are in [planning/evidence/](planning/evidence/).
[planning/REQUIREMENTS.md](planning/REQUIREMENTS.md) maps each rubric criterion to its
evidence.

| Area | What was verified | Evidence for the current release |
| --- | --- | --- |
| MCP protocol and schemas | Real `tools/list` and `tools/call` on all three servers; each call validated against its schema | [Native acceptance](planning/evidence/m5-native-online-sdk-20261007.json), with all three servers used and correlated; [gateway tests](tests/test_mcp_gateway.py) |
| Error handling | Transport failure, server tool error, and malformed or schema-invalid responses, using a real stdio fault server | [Fault tests](tests/test_m5_faults.py), [safety guide](docs/m5-safety.md) |
| Agent reasoning | No-tool answers, file quotation, official-source search, and a dependent geocode-to-forecast chain, graded against what the tools actually returned | Development 4/4, regression 4/4, held-out 4/4 ([report](planning/evidence/m4-behavior-sdk-heldout-second-20261007.json)) |
| Memory | Two-turn recall, interleaved sessions, isolation of a new session, and recall of the previous question | Native 22/22 and live 24/24 |
| Container | Injected port, non-root user, no package downloads at startup, and the full case plan | [29/29](planning/evidence/m5c-container-sdk-20261007.json) |
| Live service | 22 unauthenticated requests, including four unfamiliar questions; one chains a note read, a geocode, and a forecast. The service's own Cloud Logging records confirm each request's tool use and token counts. | [24/24](planning/evidence/m6-live-sdk-20261007.json) |
| Quality | 563 tests and 189 subtests; ruff, strict mypy; GitHub CI with Gitleaks history scan, pip-audit, npm audit, offline verifiers, and a standalone-copy check | CI on every pull request |

Held-out cases are written by an independent agent after the runtime is frozen, and
each suite runs only once. One such suite failed after the last change: a search quote
was a near copy, not verbatim. It is preserved with a
[diagnostic](planning/evidence/sdk-heldout-search-diagnostic-20261007.json), nothing was
tuned, and a second fresh suite passed. The
[evaluation contract](evaluation/README.md) describes the grading rules.

## Cost disclosure

Observed OpenAI usage across all development and verification runs is listed below,
taken from the run reports. It covers `gpt-5.6-sol` only. A few runs could not report
one chat's usage, so the totals are lower bounds. The
[cost ledger](planning/COST_LEDGER.md) lists every run with its report.

| Phase | Model calls | Input tokens | Output tokens |
| --- | --- | --- | --- |
| Compatibility and first integrations (M1-M3) | 24 | 13,247 | 754 |
| Evaluation, safety, and answer repairs (M4-M5) | 131 | 127,334 | 4,309 |
| Audits and runtime repairs (ADR 0018-0023) | 266 | 462,055 | 25,396 |
| Container acceptance (M5C) | 28 | 25,894 | 878 |
| Cloud Run deployments in two projects (M6) | 67 | 65,655 | 2,216 |
| Trip notes and SDK patch (ADR 0026-0027) | 172 | 243,835 | 9,232 |
| **Total** | **688** | **938,020** | **42,785** |

Tavily searches ran in these tests and in normal service use. Open-Meteo is keyless
and free for non-commercial use.

Google Cloud usage, billed to the owner's education billing account:
- five Cloud Build builds of about 1.5 to 2 minutes each;
- one retained image of about 143 MB in Artifact Registry, after superseded images were
  deleted;
- Cloud Run with request-based billing and scale to zero (minimum 0 and maximum 1
  instance, 1 vCPU, 1 GiB);
- Cloud Logging metadata and small Cloud Build source archives.

An earlier project used for the first deployment was deleted by the owner.

**Billed amount:** the OpenAI API charge for this usage was **USD 3.03**, as read by the
owner from the OpenAI billing page on 2026-10-11. That figure excludes Tavily and Google
Cloud, whose billed amounts were not confirmed here; check them in the Tavily dashboard
and the GCP Billing reports page. This disclosure does not claim that any usage stayed
within free tiers.

How costs are bounded:
- at most one instance, with eight concurrent requests and a 180-second turn deadline;
- scale to zero when idle;
- no paid call in CI or in ordinary tests.

The public URL is unauthenticated, so anyone who has it can create model and search
usage.

## Limitations

- **Memory** lives only as long as the instance. It is lost on scale to zero, after 30
  idle minutes, or on restart. A `session_id` separates conversations but does not
  authenticate anyone.
- **No per-request call budget** in production. A very long tool chain can exceed the
  model context and return HTTP 502.
- **A failed stdio MCP child** is not reconnected in process. `/health` then returns
  503, so Cloud Run's liveness probe restarts the instance.
- **The place-name check** rejects common address and contact patterns but is not a
  complete personal-data detector. The MCP subprocesses run as ordinary processes, not
  in an operating-system sandbox.
- **The evaluation suites** are small (four cases each), not a statistical benchmark.
  Answers that depend on search results and live weather vary with those providers.
- **Credentials** are passed with `--set-env-vars`, as the handout shows, rather than
  through Secret Manager. Project viewers can read them.
- **The trip notes** are fictional demonstration data.
- **Cold-start latency** was not measured.

## Repository layout

| Path | Contents |
| --- | --- |
| `main.py`, `app/` | Launcher and application: HTTP API, graph, provider, MCP gateway, settings, telemetry |
| `data/notes/` | The four bundled trip notes served by the Filesystem server |
| `Dockerfile`, `deploy.sh`, `.env.example` | Container build, Cloud Run deployment, configuration template |
| `tests/` | Offline tests, including the real stdio fault-server fixture |
| `scripts/`, `evaluation/` | Verifiers, the behavior evaluator, and its suites |
| `planning/`, `docs/` | Requirements, test plan, decisions, prompt records, evidence, runtime limits, and safety notes |
| `PROCESS_LOG.md` | Development process account |

## References and attribution

The requirement source is the *CSCI 599 Assignment 1 - Tool-Using Agent with MCP
Integration* handout (Fall 2026). It is not redistributed here.

External MCP servers, used as pinned dependencies. Their code is not copied or modified:
- [Filesystem MCP server](https://github.com/modelcontextprotocol/servers/tree/main/src/filesystem)
  (`@modelcontextprotocol/server-filesystem` 2026.8.31);
- [Open-Meteo MCP server](https://github.com/cmer81/open-meteo-mcp) by cmer81
  (`open-meteo-mcp-server` 2.5.0, community project). Weather and geocoding data come
  from [Open-Meteo](https://open-meteo.com/), which requires attribution;
- [Tavily MCP](https://docs.tavily.com/documentation/mcp), the hosted service.

Frameworks and documentation:
- FastAPI 0.141.1;
- [LangGraph](https://docs.langchain.com/oss/python/langgraph/overview) 1.2.12 and its
  [memory guide](https://docs.langchain.com/oss/python/langgraph/add-memory);
- [LangChain MCP integration](https://docs.langchain.com/oss/python/langchain/mcp)
  (`langchain` 1.4.2);
- fastmcp 4.0.9;
- the [MCP Python SDK](https://py.sdk.modelcontextprotocol.io/) 2.2.0;
- `langchain-openai` 1.6.6 and the
  [OpenAI model documentation](https://developers.openai.com/api/docs/models);
- [Cloud Run documentation](https://cloud.google.com/run/docs).

One line was adapted: the keyless Tavily request header in
[scripts/preflight.py](scripts/preflight.py), an M1 probe, follows the
[Tavily keyless documentation](https://docs.tavily.com/documentation/keyless) and is cited
in a source comment. No other external source code was copied or adapted. AI tool use is
recorded in [PROCESS_LOG.md](PROCESS_LOG.md).
