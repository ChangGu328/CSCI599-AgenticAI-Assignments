# CSCI 599 Assignment 1: Tool-Using Agent with MCP

**Status: M5 local acceptance and cross-audit repairs (ADR 0018-0023) are complete. M5C
local container acceptance (ADR 0024) and M6 Cloud Run deployment and live acceptance
(ADR 0025) passed. The bundled notes are now a fictional Los Angeles trip plan (ADR 0026),
renewed through every acceptance level and redeployed. The MCP TypeScript SDK is pinned to
the patched 1.31.0 (ADR 0027) and the release was renewed again. M7 final submission is
pending.**

**Live service: <https://csci599-a1-ir4mkrsy5a-wl.a.run.app>** (`POST /chat`, `GET /health`;
no authentication).
The native FastAPI service uses LangGraph session memory, OpenAI, and three real
MCP integrations. At M4 completion, four natural development questions passed through
the real application and providers, including a dependent weather task. Four independently
authored held-out questions also passed on their first live execution against the
unchanged frozen runtime and evaluator. See the
[M4 behavior guide](planning/M4_BEHAVIOR_EVALUATION.md),
[M3 local guide](planning/M3_MCP_INTEGRATIONS.md),
[milestone status](planning/STATUS.md), and
[evaluation decision](planning/decisions/0013-m4-behavior-evaluation.md).
GitHub delivery uses feature-branch pull requests after exact-head CI. M5 delivery is tracked in
[PR #9](https://github.com/ChangGu328/CSCI599-AgenticAI-Assignments/pull/9).
M5 adds enforced weather provenance, conservative public-place validation,
descriptor-validated telemetry files, and genuine MCP fault injection. Eight
targeted protocol/HTTP fault tests have passed. The
[complete native TCP run](planning/evidence/m5-native-online-followup-20260930.json)
passed 22 checks across 17 requests, including ten valid chats and memory isolation.
The changed runtime also passed renewed development and fresh independent held-out
behavior suites, four cases each. Historical M4 reports describe their original
frozen inputs. The [assignment-only reproduction](planning/evidence/m5-standalone-followup-20260930.json)
also passed. See the [M5 completion report](planning/evidence/m5-completion-20260930.json),
[M5 safety guide](docs/m5-safety.md) and
[M5 decision](planning/decisions/0014-m5-native-safety-acceptance.md).
M5 verifies native safety acceptance;
M5C verifies containers; M6 sets up and deploys GCP; M7 finalizes submission.

This directory is the complete Assignment 1 project and future submission root.
It must remain independently usable outside the semester repository. All submission
content is English. Read [AGENTS.md](AGENTS.md) for development rules and
[planning/STATUS.md](planning/STATUS.md) for generated milestone status.

## Available now

- Assignment-local requirements, milestones, test plan, and decision records.
- A standard-library workflow utility for checks, evidence recording, and status.
- An English-only documentation foundation and an honest process-log outline.
- Locked Python and Node dependencies, actual local MCP compatibility probes,
  framework-native memory checks, and explicit online preflight commands.
- Automated regression, lint, format, type, dependency, and secret checks.
- A native local `/chat` service with framework-native memory, bounded requests,
  controlled errors, private metadata logs, and a real HTTP verification command.
- Real Filesystem and Tavily integrations plus the pinned Open-Meteo MCP replacement,
  restrictive wrapper schemas, a bounded model/tool loop, and explicit protocol/HTTP
  probes. Offline, online, production HTTP, and standalone replacement evidence passed.
- A bounded behavior evaluator with natural queries, content-grounded assertions,
  independent held-out authoring after a runtime freeze, and metadata-only reports.
  Development and held-out suites have passed; failed development attempts remain preserved.
- Enforced same-turn weather dependencies and conservative location-name checks,
  protected telemetry file creation/rotation, and a real stdio MCP fault fixture
  exercised through the production HTTP application with a deterministic model.
- Complete native TCP acceptance with the real provider, all three MCP servers,
  seven rejected invalid requests, ten valid chats, interleaved session recall,
  fresh-session isolation, and graceful service/child-process cleanup.

Compatibility probes do not establish that the final HTTP agent satisfies a rubric
criterion. M1 completion covers actual model, local/remote MCP, native memory,
locked dependencies, and quality/reproduction evidence. Cloud readiness was verified
separately in M6 (see [Cloud Run deployment](#cloud-run-deployment)). See [M1 setup and commands](planning/M1_COMPATIBILITY.md).

## Foundation setup and checks

Use Python 3.13, matching `pyproject.toml` (`>=3.13,<3.14`). No API keys, cloud account, or third-party packages are
needed for the foundation checks. Run these commands from this directory:

Install Git as well to run the ignore-policy regression tests. The assignment does
not need a Git checkout or semester root files for standalone verification.

```sh
python3 scripts/workflow.py check
python3 -m unittest discover -s tests -p test_workflow.py -v
python3 -m unittest discover -s tests -p test_ignore_policy.py -v
python3 scripts/workflow.py status
```

To record a verification command's start, finish, elapsed time, and exit status:

```sh
python3 scripts/workflow.py run --label foundation-tests -- python3 -m unittest discover -s tests -p test_workflow.py -v
```

The recorder does not persist command arguments, environment variables, stdout, or
stderr. Use a separate reviewed English evidence report when detailed results are
needed, then link its immutable snapshot from an event.

To record a meaningful change or decision:

```sh
python3 scripts/workflow.py record --kind change --summary "Describe the completed change in English"
```

See [planning/README.md](planning/README.md) for evidence handling and limitations.
The GitHub workflow is a convenience layer; the commands above are available without
the parent repository or GitHub.
See [the repository safety workflow](planning/REPOSITORY_SAFETY.md) for the agent
development loop, staged-content checks, secret scanning, and safe CI exports.

## Verified foundation

The initial foundation passed 18 tests both locally and in an isolated copy containing only
this assignment. Ruff 0.16.9 static and formatting checks, local documentation links,
standalone ignore rules, and explicit unimplemented-entry-point guards also passed.
See [the verification report](planning/evidence/foundation-verification.json) for
the exact scope and limitations. These results do not verify an agent runtime.

The subsequent [repository safety audit](planning/evidence/repository-safety-audit.json)
records expanded regression tests, ignore-policy path probes, secret scans,
standalone verification, and repository configuration limits. Historical evidence
is preserved; later results describe the code inspected during that audit.

## Local quick start

Use Python 3.13.15, uv 0.12.18, Node 24.21.0, and npm 11.19.0.
Activate the pinned Node version before installation and every launch; see
[M1 setup](planning/M1_COMPATIBILITY.md#independent-setup). From this directory:

```sh
uv sync --locked --dev
node --version
npm ci --ignore-scripts
```

If `.env` does not exist, copy `.env.example` to `.env`, set `OPENAI_API_KEY`
and `TAVILY_API_KEY` privately, and restrict the file with `chmod 600 .env`.
Preserve an existing `.env`.
The verified model is `gpt-5.6-sol`; model access and provider charges apply.
Default mode `all` starts all three MCP integrations and requires both keys. If
Tavily cannot be reached at startup, the service still starts and reports Tavily
unavailable. An empty setting means its default, so `set -a; source .env` works too.
Open-Meteo itself is keyless. `A1_MCP_MODE=local` omits Tavily while retaining
Filesystem and Open-Meteo; a live weather call still needs outbound network access.
`off` retains the historical M2 no-tool mode. Neither restricted mode proves full
M3 acceptance.
Docker and a GCP project are not required.

```sh
uv run --frozen python main.py
```

The default bind is `127.0.0.1:8080`. In another terminal:

```sh
curl -sS http://127.0.0.1:8080/health
curl -sS http://127.0.0.1:8080/chat \
  -H 'Content-Type: application/json' \
  -d '{"query":"Remember my public project label is Orion.","session_id":"demo-a"}'
curl -sS http://127.0.0.1:8080/chat \
  -H 'Content-Type: application/json' \
  -d '{"query":"What project label did I give you?","session_id":"demo-a"}'
```

`/health` reports `status`, `instance_id`, `tools`, and each MCP integration's
availability without calling any provider. It reports `degraded` when an integration
is unavailable, but returns HTTP 503 only when a local stdio child has failed, because
only a restart repairs that; an unavailable Tavily keeps HTTP 200 (ADR 0021, 0023).
Each valid chat can incur model usage. The same session ID preserves successful turns
in this process until it has been idle for 30 minutes (`A1_SESSION_IDLE_SECONDS`);
restart clears memory. Session IDs provide separation, not authentication.
Keep the development service on loopback. See [the guide](planning/M3_MCP_INTEGRATIONS.md)
for limits, error codes, testing, logs, and recovery.

## Application scope

The native application helps a user plan a fictional four-day Los Angeles trip from
bundled notes, obtain a structured public weather forecast, and search current web
information. It also answers general questions without tools when a tool is
unnecessary.

The implemented HTTP contract is:

```text
POST /chat
Request:  {"query": "A user question", "session_id": "a-conversation-id"}
Response: {"response": "The final answer"}
```

The implemented stack is FastAPI, LangGraph, an OpenAI cloud model, and a native
`InMemorySaver` created once during application startup; a subclass implements
LangGraph's `prune` contract so each session keeps only its latest checkpoint. Each
`session_id` maps to a LangGraph `thread_id`. The model can answer directly or use the M3 gateway
and three servers, then retain the completed tool transcript in native memory.
Final cloud memory is required only while the same instance remains alive.

| Implemented MCP server | Transport | Exposed tools | Restriction |
| --- | --- | --- | --- |
| Filesystem MCP | Local stdio | `filesystem_read_text_file` | Enum of bundled note basenames; temporary read-only snapshot |
| Open-Meteo weather MCP | Local stdio | `weather_geocode_location`, `weather_get_forecast` | Public-place input; exact coordinates from a successful earlier model-round lookup in the same turn; fixed endpoints/fields and bounded output |
| Tavily Search MCP | Remote Streamable HTTP | `tavily_search` | Fixed endpoint; basic search, 1-3 results per call; repeated searches within the turn deadline |

The server manifest is the `specifications` list and Tavily block in `open_gateway`
in [app/mcp_gateway.py](app/mcp_gateway.py). It defines each server's transport,
pinned entry point or endpoint, exposed tool mapping, and restrictive schema.
`A1_MCP_MODE` selects all servers or the local pair.

### Bundled trip notes and example questions

The Filesystem server reads four fictional notes that form one Los Angeles trip plan
([data/README.md](data/README.md),
[ADR 0026](planning/decisions/0026-la-travel-demonstration-notes.md)):

- `la-trip-itinerary.md`: Day 1 Santa Monica, Day 2 Los Angeles, Day 3 Pasadena
  (California, not Texas), and Day 4 Long Beach, each with an outdoor plan and an
  indoor backup;
- `la-trip-packing-guide.md`: packing rules keyed to the forecast fields the weather
  tool returns;
- `la-trip-budget.md`: planned spending per day, a 1000-dollar limit, and a 50-dollar
  reserve;
- `la-trip-open-questions.md`: opening hours, tickets, transit lines, and events that
  need current information.

The trip has no fixed dates, so "Day 1 is today" always falls within the seven-day
forecast. The notes give the model a reason to combine tools. Example questions:

| Question | Typical tool path |
| --- | --- |
| "I start my bundled Los Angeles trip today. Which city is Day 1, and what is today's forecast high there?" | Read the itinerary, geocode Santa Monica, get the forecast |
| "Based on tomorrow's forecast for Day 2, what should I pack according to my packing guide?" | Read the itinerary and packing guide, geocode Los Angeles, get the forecast |
| "Is my planned trip within its budget once the reserve is kept?" | Read the budget, then answer by arithmetic |
| "Answer the first open question in my trip notes with a current source." | Read the open questions, then search |
| "Which city is Day 3?" followed by "And what is its weather today?" | Read the itinerary, then use session memory for the follow-up |

The model chooses tools from the question's meaning; these paths describe typical
behavior, not fixed routing. The live acceptance run exercises the first question
([report](planning/evidence/m6-live-travel-20261007.json)).

Production sets no output-token, answer-length, tool-call, model-call, or per-turn
weather count budget ([ADR 0020](planning/decisions/0020-remove-output-and-call-budgets.md)).
A turn may chain as many tool calls as it needs; its 180-second deadline is the bound
on looping and cost. Read [all runtime limits](docs/runtime-limits.md) before deploying.
[ADR 0015](planning/decisions/0015-tavily-shared-call-budget.md) superseded the
historical one-search policy without rewriting earlier evidence.

Answer-contract repair verification (historical): 455 offline tests and 143 subtests passed, with lint,
formatting and typing passing. Final live development, the exposed Oslo regression,
and the independently authored fresh held-out suite each passed 4/4. The fresh
suite was authored after the recorded runtime/evaluator freeze and passed its first
execution. Earlier failed and diagnostic runs remain unchanged in the
[verification report](planning/evidence/answer-repair-verification-20260930.json).
These small cases do not guarantee every future response.

[ADR 0016](planning/decisions/0016-weather-answer-context.md) establishes grounded
weather answer context. [ADR 0017](planning/decisions/0017-bounded-quotation-correction.md)
adds conservative explicit quotation validation and at most one synthesis correction
within the existing model/deadline budgets. Unsupported wording remains best effort;
an unsuccessful or unavailable correction returned `answer_constraint_failed` (502)
until ADR 0022 replaced that error with a labeled answer.
PR #10 was closed without merging at the owner's earlier request. The owner later
authorized delivery through [PR #11](https://github.com/ChangGu328/CSCI599-AgenticAI-Assignments/pull/11);
[the authorization record](planning/evidence/answer-repair-pr11-authorization-20260930.json)
preserves that change of scope. PR #11 and its exact-head CI retain the final merge
outcome. Historical M5 results
verify their recorded source only. Restart an existing local service yourself to
load this code.

[ADR 0018](planning/decisions/0018-output-budget-and-labeled-truncation.md) addressed
cross-audit finding H1, where a detailed question failed with HTTP 502 at 512 output
tokens. It raised the default budget to 2048 tokens per model call, which ADR 0020
later removed. A text answer stopped at an output maximum returns HTTP 200 with a
fixed truncation notice and stays in session memory for a follow-up; other incomplete
responses still return 502. Its
[targeted live check](planning/evidence/output-budget-online-20260930.json) and the
renewed development suite passed. At 2048 tokens the audit question still reached
the budget and returned a labeled partial answer. Its first fresh held-out execution
[failed](planning/evidence/m4-behavior-output-budget-heldout-20260930.json): its
search case returned 502, and the weather case did not run. See the
[ADR 0018 verification report](planning/evidence/output-budget-verification-20260930.json).

A [diagnostic replay](planning/evidence/heldout-search-diagnostic-20261001.json) traced that
failure to `answer_constraint_failed`. The model quoted the documentation sentence as
the page displays it, while the search snippet wrapped one word in Markdown backticks.
[ADR 0019](planning/decisions/0019-markdown-insensitive-quotation-matching.md) makes the
quotation contract and the evaluator ignore backtick and asterisk delimiters; words
must still match exactly. [ADR 0020](planning/decisions/0020-remove-output-and-call-budgets.md)
removed every production output and call budget. The
[complete verification](planning/evidence/unbounded-verification-20261001.json) passed:
- 502 offline tests, static checks, offline verifiers, and a fresh standalone copy.
- A live check: the long audit question completed untruncated (14,995 characters),
  and the two-city weather comparison succeeded with two geocodes and two forecasts.
- Development and regression 4/4, including the formerly failing case.
- Fresh independently authored held-out cases 4/4 on their first execution.
- M5 native acceptance 22/22.

The medium- and low-priority audit findings were then fixed:
- [ADR 0021](planning/decisions/0021-cloud-run-readiness-and-integration-health.md) adds
  Cloud Run bind and stdout-log defaults, three startup discovery attempts, and
  integration health (`/health` returns 503 when an MCP child fails). It also makes the
  Node pin error explicit and turns the deployment requirements into binding rules.
- [ADR 0022](planning/decisions/0022-deadline-aware-answers-and-quotation-notice.md)
  streams answers with a soft turn deadline, so a long answer is labeled instead of
  timing out. It also compacts earlier turns' tool transcripts and returns an
  unverifiable quotation as a labeled answer instead of HTTP 502.
- The unused `tavily-mcp` package was removed.

The [complete verification](planning/evidence/audit-ml-verification-20261001.json) passed:
- 521 offline tests, static checks, offline verifiers, and a standalone copy.
- The live budget verifier. Its first run's short-deadline prompt drew a short reply and
  is preserved; the follow-up returned a labeled partial answer at a 40-second
  deadline.
- Development and regression 4/4.
- Fresh independently authored held-out cases 4/4 on their first execution.
- M5 native acceptance 22/22.

The pre-M5C audit ([report](planning/evidence/pre-m5c-audit-20261001.json)) then led to
[ADR 0023](planning/decisions/0023-pre-m5c-runtime-hardening.md):
- An empty setting means its default, so an exported `.env` or a container env file
  starts the service.
- Each session keeps only its latest LangGraph checkpoint; 32 turns of 15,000-character
  answers retain about 0.5 MB instead of 8.9 MB.
- A Tavily startup failure no longer stops the service; `/health` reports it with
  HTTP 200 and keeps 503 for failed local stdio children.
- A session idle for 30 minutes is forgotten, freeing its capacity.
- A geocoding lookup with no match is an empty result rather than a malformed response.
- The truncation notice names the output or time limit.
- A failed or unusable quotation correction keeps the labeled draft instead of HTTP 502.

The [verification](planning/evidence/pre-m5c-verification-20261002.json) passed:
- 546 offline tests, static checks, offline verifiers, and a fresh standalone copy.
- The live budget verifier, and development and regression 4/4.
- Held-out acceptance, after one disclosed failure. The first fresh held-out suite
  [failed its search case](planning/evidence/m4-behavior-pre-m5c-heldout-20261002.json):
  the model's first search found unrelated sites, and the evaluator allows one search
  per case. A [diagnostic replay](planning/evidence/heldout-search-diagnostic-20261002.json)
  showed production finds the official page with a second search. A second fresh suite,
  written by an author who was not told that result, passed 4/4 on its first run.
- M5 native acceptance 22/22.
- A [live start with an invalid Tavily key](planning/evidence/tavily-degraded-start-online-20261002.json):
  the service answered, `/health` returned HTTP 200 `degraded`, and search returned
  `integration_unavailable`.

The third server supplies structured geocoding and forecast data. Its dependent
place-to-coordinate-to-forecast flow complements static file content and broad web
search while demonstrating that a live tool result is used. Runtime starts the
installed `open-meteo-mcp-server@2.5.0` entry point directly and exposes only two
validated wrappers from the seventeen discovered upstream tools.

The accepted M4 development weather case requested today's Lisbon temperatures
without naming a tool or prescribing call order. The observed forecast used exact
coordinates from the preceding geocoding result in a later model round, and its
answer matched the returned date, labeled temperatures, units, and attribution.
The original independent Tokyo held-out case passed against its M4 freeze.
After M5 safety changes, [renewed development](planning/evidence/m4-behavior-m5-development-20260930.json)
passed, followed by a [fresh Auckland held-out case](planning/evidence/m4-behavior-m5-heldout-20260930.json)
against the [new freeze](planning/evidence/m4-runtime-freeze-m5-20260930.json).
These cases do not establish arbitrary task accuracy.

The M5 agent now enforces the dependency before forecast transport: direct forecasts,
same-round lookup/forecast pairs, mismatched coordinates, failed lookups, and candidates
from another turn or session are rejected with `invalid_weather_dependency`. The
public-place validator accepts common international name characters and rejects
recognized address, contact, coordinate, URL, control-text, and credential shapes.
It can reject legitimate names and cannot identify every private detail or prove
that a submitted name denotes a public place. See [safety boundaries](docs/m5-safety.md).

## Current system architecture

This diagram describes the current native application; deployment is still planned.
LangGraph runs a single `answer` node between START and END. The whole model and
tool loop runs inside that node, so only completed turns reach the checkpoint.

```mermaid
flowchart LR
    USER[Client] <-->|POST /chat and GET /health| API[FastAPI validation, limits, and health]
    subgraph PROCESS[One native Python process]
        API <--> GRAPH[LangGraph StateGraph: START, answer node with model and tool loop, END]
        GRAPH <--> MEMORY[Native InMemorySaver per session thread: latest checkpoint only, earlier tool transcripts compacted, idle sessions expire]
        GRAPH --> CONTRACT[Quotation check, one correction, labeled notice]
        API --> LOG[Metadata logs: private file or stdout]
        GRAPH <--> GATEWAY[MCP gateway: schema validation, MCPAdapter, integration health]
    end
    GRAPH <-->|Streamed Responses API| MODEL[OpenAI GPT-5.6 Sol]
    GATEWAY <-->|stdio| FS[Filesystem MCP: read-only snapshot of the LA trip-plan notes]
    GATEWAY <-->|stdio| WEATHER[Open-Meteo MCP: geocoding and forecast]
    GATEWAY <-->|Streamable HTTP| TAVILY[Tavily hosted MCP; an outage is reported, not fatal]
    CONFIG[Local .env or environment] --> API
```

## Current tool invocation flow

The model selects tools with automatic tool choice. Production routing has no
keyword lookup. M4 development and held-out checks verify no-tool, file, search, and dependent
weather behavior with the actual model. The system instruction also requires exact
returned source URLs and quotations; it contains no evaluation-specific answer or
query-routing rule. The loop below runs inside the single `answer` node. Only a
completed validated turn enters successful conversation history; failed pending
state can remain in RAM.

```mermaid
flowchart TD
    INPUT[Validated query and session] --> RESTORE[Lock session, restore history, set soft deadline]
    RESTORE --> MODEL[Streamed model call]
    MODEL --> CHOICE{Tool calls returned?}
    MODEL -->|Soft deadline reached| CUT{Only text streamed?}
    CUT -->|Yes| FINAL
    CUT -->|No| ERROR
    CHOICE -->|No| FINAL[Validate final answer; label any truncation]
    CHOICE -->|Yes| REPAIRTOOL{Correction in progress?}
    MODEL -->|Correction unusable or provider error| LABEL
    REPAIRTOOL -->|Yes| LABEL[Keep the draft with a quotation notice]
    REPAIRTOOL -->|No| GUARD[Validate names IDs schemas and current-turn weather dependency]
    GUARD --> CALL[Real MCP tools/call]
    CALL --> RESULT[Bounded result or controlled tool error]
    RESULT --> MORE{Turn deadline remains?}
    MORE -->|Yes| MODEL
    MORE -->|No| ERROR[Controlled HTTP error and safe metadata]
    GUARD -->|Invalid| ERROR
    FINAL --> QUOTE{Quotation contract absent or satisfied?}
    QUOTE -->|Yes| SAVE[Commit turn; compact earlier tool transcripts; keep latest checkpoint]
    QUOTE -->|No| REPAIR{One correction possible?}
    REPAIR -->|Yes| CONTEXT[Transient draft and trusted correction instruction]
    CONTEXT --> MODEL
    REPAIR -->|No: correction already used or answer truncated| LABEL
    LABEL --> SAVE
    SAVE --> RESPONSE[Return response and safe metadata]
```

## Deployment topology

As in the handout, `.env` serves local development and is sourced into the shell for
deployment. `deploy.sh` passes the credentials to Cloud Run with `--set-env-vars`
([ADR 0025](planning/decisions/0025-m6-cloud-run-deployment.md)). The local container
and Cloud Run use the same cloud model.

```mermaid
flowchart LR
    subgraph LOCAL[Local development]
        ENV[Local .env: OPENAI_API_KEY, TAVILY_API_KEY] --> NATIVE[Native service: uv run python main.py]
        ENV -->|-e NAME, values from the shell| DOCKER[Local container: docker build and run, verified in M5C]
        ENV -->|set -a; source .env| SHELL[Shell variables plus GCP_PROJECT_ID]
    end
    SHELL --> SCRIPT[deploy.sh]
    SOURCE[Assignment source at a Git commit] --> SCRIPT
    SCRIPT -->|gcloud builds submit| BUILD[Cloud Build: linux/amd64 image]
    BUILD --> REGISTRY[Artifact Registry us-west2/csci599]
    REGISTRY -->|image by digest| SERVICE[Cloud Run csci599-a1, us-west2 Los Angeles, 1 GiB, max 1 instance]
    SCRIPT -->|--set-env-vars OPENAI_API_KEY, TAVILY_API_KEY, OPENAI_MODEL| SERVICE
    SERVICE --> URL[Public HTTPS URL, unauthenticated]
    NATIVE <--> LLM[OpenAI GPT-5.6 Sol]
    DOCKER <--> LLM
    SERVICE <--> LLM
    SERVICE -->|stdout metadata| LOGS[Cloud Logging]
```

## Local container

The [Dockerfile](Dockerfile) builds a multi-stage, non-root image
([ADR 0024](planning/decisions/0024-m5c-container-image-and-acceptance.md)):
- All base images are pinned by digest.
- Python packages come from `uv.lock`, without development tools.
- The MCP servers come from `package-lock.json`.
- The runtime is `python:3.13.15-slim` plus the official Node v24.21.0 binary and
  `tini` as PID 1.
- It has no npm or `npx`, so startup never downloads packages.
- It runs as user `10001`, logs metadata to stdout, and binds `0.0.0.0` on `PORT`
  (default 8080).

From this directory:

```sh
docker build -t csci599-a1 .
set -a; . ./.env; set +a
docker run --rm -p 127.0.0.1:8080:8080 -e OPENAI_API_KEY -e TAVILY_API_KEY csci599-a1
```

Pass credentials only as named variables (`-e NAME`, value taken from your shell).
Do not use `--env-file .env`: its `HOST=127.0.0.1` would bind loopback inside the
container. The image contains no credentials, `.env`, tests, planning records, or
scripts.

Container acceptance reuses the native M5 checks:

```sh
uv run --frozen python -m scripts.verify_m5 --container-contract --output planning/evidence/m5c-container-contract-<label>-YYYYMMDD.json
uv run --frozen python -m scripts.verify_m5 --container-smoke csci599-a1 --output planning/evidence/m5c-container-smoke-<label>-YYYYMMDD.json
uv run --frozen python -m scripts.verify_m5 --container csci599-a1 --output planning/evidence/m5c-container-online-<label>-YYYYMMDD.json
```

- **Contract mode** needs no Docker and also runs in CI.
- **Smoke mode** makes no paid call. It checks:
  - identity and file contents;
  - an exported-filesystem secret scan;
  - startup with `--network none`;
  - Tavily-outage health;
  - an early `SIGTERM`.
- **Full mode** adds the native 22-check plan, run against a hardened container:
  read-only root filesystem, no capabilities, 1 GiB, one CPU, and `PORT=9090`.

The [M5C completion report](planning/evidence/m5c-completion-20261002.json) records
the passing runs and the three preserved failed attempts.

## Cloud Run deployment

Requirements:
- the gcloud CLI, authenticated to an account that owns the project (the owner's
  project is `csci599-agenticai-510708`, billed to an education billing account);
- `.env` with `OPENAI_API_KEY` and `TAVILY_API_KEY`.

From this directory:

```sh
set -a; . ./.env; set +a
GCP_PROJECT_ID=csci599-agenticai-510708 GCP_REGION=us-west2 ./deploy.sh
```

[deploy.sh](deploy.sh) is idempotent:
- it enables the Cloud Run, Cloud Build, and Artifact Registry APIs;
- it creates the `csci599` Docker repository in `us-west2` and the runtime service
  account `csci599-a1-runtime`, which holds no project roles;
- it builds the M5C Dockerfile with Cloud Build for linux/amd64, tagged with the Git
  commit;
- it deploys service `csci599-a1` by image digest.

The service runs with:
- `--allow-unauthenticated`, `--memory 1Gi`, and `--cpu 1`;
- `--min-instances 0` and `--max-instances 1`, so memory lives with the single
  instance;
- `--concurrency 8` and `--timeout 300` (the turn deadline is 180 seconds);
- `--cpu-boost` and `--execution-environment gen2`;
- a liveness probe on `/health` every 30 seconds.

Credentials reach the service only through `--set-env-vars`. The script never prints
them and contains none. Anyone with view access to the Cloud Run service can read them
in the revision configuration.

Differences from the handout's example:
- an explicit regional Artifact Registry repository instead of a `gcr.io` path;
- 1 GiB of memory instead of 512 MiB;
- a liveness probe;
- a dedicated runtime identity with no project roles.

The region is `us-west2`, which gcloud lists as Los Angeles. The handout pairs
`us-west1` with Los Angeles, but `us-west1` is Oregon, and `deploy.sh` defaults to
`us-west2`. A `.env` copied from an older `.env.example` may still set
`GCP_REGION=us-west1`, so pass `GCP_REGION=us-west2` or update the file.

The current deployment on 2026-10-07 carries the trip notes (ADR 0026) and the patched
MCP TypeScript SDK 1.31.0 (ADR 0027):
- Cloud Build `b577da49` ran for 90 seconds;
- it built image `csci599-a1@sha256:b6db1ab9c4a1...` from commit `39eca92`;
- revision `csci599-a1-00003-zrg` in `us-west2` serves 100 percent of traffic.

See the [redeployment record](planning/evidence/m6-redeploy-sdk-20261007.json) and
[live acceptance](planning/evidence/m6-live-sdk-20261007.json).

Earlier the same day, revision `csci599-a1-00002-g5r` (image `sha256:3642a6cd8333...` from
commit `17920f3`, Cloud Build `7510ac7a`) carried the trip notes with SDK 1.30.1
([record](planning/evidence/m6-redeploy-travel-20261007.json),
[live acceptance](planning/evidence/m6-live-travel-20261007.json)). At the owner's request it
and its image were deleted
([cleanup record](planning/evidence/m6-old-revision-cleanup-sdk-20261007.json)).

The first Los Angeles deployment on 2026-10-05 used Cloud Build `08358be1` (108
seconds), image `sha256:3c5199d5654a...` from commit `a8b23ca`, and revision
`csci599-a1-00001-lb6`. At the owner's request, that revision and its image were deleted
on 2026-10-07 ([cleanup record](planning/evidence/m6-old-revision-cleanup-20261007.json)).
See its
[preflight](planning/evidence/m6-preflight-new-project-20261005.json),
[region decision](planning/evidence/m6-region-decision-20261005.json), and
[live acceptance](planning/evidence/m6-live-acceptance-los-angeles-followup-20261005.json).

Earlier deployments are kept as history:
- The first deployment went to `us-west1` in project `csci599-assignment1-510707`, which
  the owner later deleted. It passed live acceptance.
- A `us-west1` redeployment in the current project finished before the region change
  could stop it ([ADR 0025 revision](planning/decisions/0025-m6-cloud-run-deployment.md)).
  The owner deleted its service, and its repository was then deleted
  ([cleanup record](planning/evidence/m6-cleanup-env-check-20261005.json)).

Smoke test:

```sh
curl -sS https://csci599-a1-ir4mkrsy5a-wl.a.run.app/health
curl -sS https://csci599-a1-ir4mkrsy5a-wl.a.run.app/chat \
  -H 'Content-Type: application/json' \
  -d '{"query":"What is 6 times 7?","session_id":"demo"}'
```

Live acceptance reuses the native and container checks:

```sh
GCP_PROJECT_ID=csci599-agenticai-510708 GCP_REGION=us-west2 uv run --frozen python -m scripts.verify_m5 \
  --live https://csci599-a1-ir4mkrsy5a-wl.a.run.app --output planning/evidence/m6-live-<label>-YYYYMMDD.json
```

The live check repeats the native case plan. Production has no tool budget, so it
accepts consecutive repeats of an expected tool; wrong tools and failed calls still fail.

The first Los Angeles run passed 23 of 24 checks: the FastAPI search case searched twice
successfully and failed the exact one-search route that the rule then required. Both
reports are kept. The follow-up passed all 24 checks without authentication:
- `/health` with all three integrations;
- seven invalid requests, with zero usage confirmed in Cloud Logging;
- ten chats across Filesystem, Tavily, the weather chain, A/B recall, isolation, and
  prior-question recall;
- four unfamiliar questions that used the expected capability with successful tools;
- all 21 requests correlated with the service's own Cloud Logging records.

After ADR 0026 the live run passed all 24 checks again on revision
`csci599-a1-00002-g5r`. Its unfamiliar note question became a trip chain: the model read
the itinerary, geocoded Santa Monica, and fetched its forecast. After ADR 0027, revision
`csci599-a1-00003-zrg` passed all 24 checks again
([report](planning/evidence/m6-live-sdk-20261007.json)).

Troubleshooting:
- `/health` reports `degraded` when an integration is unavailable. It returns 503,
  which triggers a liveness restart, only for a failed local stdio MCP child.
- An unavailable Tavily keeps HTTP 200, and search answers say search is unavailable.
- Memory is instance-lifetime: a session is forgotten after 30 idle minutes or when
  Cloud Run scales the service to zero.
- Read metadata with
  `gcloud logging read 'resource.labels.service_name="csci599-a1"' --project csci599-agenticai-510708`.
  The records hold identifiers and counts only, never prompts or answers.

Native setup is documented above and in the
[integration guide](planning/M3_MCP_INTEGRATIONS.md); the local container is described
in the previous section.

## Verification plan

[planning/REQUIREMENTS.md](planning/REQUIREMENTS.md) maps every rubric criterion to
acceptance evidence. [planning/TEST_PLAN.md](planning/TEST_PLAN.md) defines tests for
real MCP traffic, semantic tool choice, multi-step reasoning, session memory,
failure handling, safe boundaries, and a standalone submission.

Offline tests exercise HTTP validation and errors, native graph memory, concurrency
and failure recovery, provider configuration, private log rotation, gateway schema
and translation controls, and probe cleanup. The original M5 local suite passed
380 tests and 143 subtests; 87 Python files passed formatting and 17 sources
passed strict typing. After ADR 0023 the suite passes 546 tests and 166 subtests,
and strict typing covers 20 sources: the application, launcher, and evaluation and
verification utilities. Python and Node dependency audits found no
known vulnerabilities at verification time. The separate historical M2 HTTP report proves bounded
model-backed recall and isolation. The replacement [offline](planning/evidence/m3-open-meteo-offline-20260930.json),
[online](planning/evidence/m3-open-meteo-online-20260930.json), and
[HTTP](planning/evidence/m3-open-meteo-http-20260930.json) reports verify real
Open-Meteo protocol calls, bounded tool-backed chats, and cleanup. A fresh
[assignment-only reproduction](planning/evidence/m3-open-meteo-standalone-20260930.json)
also passed. The [replacement completion report](planning/evidence/m3-open-meteo-completion-20260930.json)
maps these results to the M3 criteria, and the
[final follow-up](planning/evidence/m3-open-meteo-final-verification-20260930.json)
records the exact-runtime rerun. The Cloud Run checks were completed later, in M6.

The original [accepted M4 development report](planning/evidence/m4-behavior-development-accepted-20260930.json)
passes four natural queries: arithmetic containing an irrelevant weather keyword,
a quotation from an actual bundled note, an exact quotation from a returned
official documentation source, and a dependent public-city weather answer. The
runner exercises the production FastAPI application and lifespan through in-process
ASGI requests with real OpenAI and MCP traffic. It does not test a TCP listener,
the launcher, a container, or Cloud Run. The
[runtime freeze](planning/evidence/m4-runtime-freeze-20260930.json) binds the accepted
report to application, evaluator/helper, dependency, runtime-pin, and note hashes.
The [held-out report](planning/evidence/m4-behavior-heldout-20260930.json) passes four
new cases on their first live execution: different arithmetic, a session-memory
note, official Python task-cancellation documentation, and Tokyo weather. The
[authoring review](planning/evidence/m4-heldout-authoring-reviewed-20260930.json)
records a strengthened search expectation before any held-out execution; frozen
runtime/evaluator inputs were unchanged. These small cases are acceptance evidence,
not a statistical benchmark or a guarantee of correctness for arbitrary questions.

The [M4 standalone reproduction](planning/evidence/m4-standalone-20260930.json)
installed both lockfiles in a fresh assignment-only directory and passed 298 tests,
one expected parent-repository mirror skip, and 99 subtests. Foundation, lint,
formatting, strict typing, genuine offline M3 MCP discovery, and both offline M4
suite/freeze checks passed. The
[scanner review](planning/evidence/m4-scanner-review-20260930.json) found no secrets
in the candidate snapshot and passed four exception-scope controls. These local
checks establish the original M4 baseline, not the changed M5 runtime or cloud release.

M5 adds [real-protocol fault tests](tests/test_m5_faults.py),
[adversarial safety tests](tests/test_m5_security.py), and the
[native TCP verifier](scripts/verify_m5.py). The fault fixture is an owned local
JSON-RPC subprocess, discovered and called through the real MCP client and adapter;
its deterministic model is explicitly an offline test double. The separate M5
online verifier [passed its complete follow-up](planning/evidence/m5-native-online-followup-20260930.json):
`main.py`, the actual provider, and all three real MCP servers handled seven invalid
requests without model/tool usage and ten valid chats over loopback TCP. All 22
checks passed, including unique request identities, tool correlation, interleaved
native memory, actual prior-question recall, and graceful cleanup. The
[first failed attempt](planning/evidence/m5-native-online-local-20260930.json)
remains preserved. Its weather tools succeeded but the final content check failed;
the discarded answer prevents an exact diagnosis. A separately identified date-format
contract mismatch was [corrected without relaxing the grader](planning/evidence/m5-native-contract-correction-20260930.json).
The [M5 guide](docs/m5-safety.md) gives commands, budgets, recovery behavior, and evidence.
Neither path tests a
container or Cloud Run. A terminated MCP child is not reconnected in process. Since
ADR 0021 `/health` reports it as degraded (HTTP 503), so a liveness probe can restart
the instance. ADR 0023 keeps HTTP 200 for an unavailable remote Tavily.

The [renewed development report](planning/evidence/m4-behavior-m5-development-20260930.json)
and [fresh held-out report](planning/evidence/m4-behavior-m5-heldout-20260930.json)
each pass all four grounding cases on the M5 runtime. The
[new freeze](planning/evidence/m4-runtime-freeze-m5-20260930.json) predates
[independent authoring](planning/evidence/m5-heldout-authoring-20260930.json).
The first execution covered fresh arithmetic, the tool-contract note, official Git
ignored-file documentation, and Auckland weather. The original M4 held-out fixture
is preserved byte-for-byte in [evaluation history](evaluation/history/m4-heldout-20260930.json).

The [M5 standalone follow-up](planning/evidence/m5-standalone-followup-20260930.json)
passed all eleven steps after bootstrapping pinned Python in a fresh temporary
directory and reinstalling both dependency locks. The assignment-only copy passed
379 tests, 143 subtests, and one expected parent-mirror skip, plus foundation,
lint, format, typing, genuine offline M3 discovery, both M4 contracts/freeze checks,
and the M5 offline contract. It contained no parent files, Git metadata, `.env`,
installed dependencies, or inherited provider credentials. The
[initial attempt](planning/evidence/m5-standalone-20260930.json) stopped at Python
installation and remains preserved. The [completion report](planning/evidence/m5-completion-20260930.json)
links local acceptance; exact-head CI and GitHub PR delivery are subsequent checks.

ADR 0026 replaced the notes and revised the tool description and system instruction,
so every acceptance level was renewed on 2026-10-07. The suite passes 563 tests and 189
subtests with lint, formatting, and typing; offline M1, M3, M4, M5, M5C-contract, and
output-budget checks pass. Live results, each on its first run:
- the [development](planning/evidence/m4-behavior-travel-development-20261007.json) and
  [regression](planning/evidence/m4-behavior-travel-regression-20261007.json) suites
  passed 4/4;
- after the [freeze](planning/evidence/m4-runtime-freeze-travel-20261007.json), an
  [independently authored](planning/evidence/travel-heldout-authoring-20261007.json)
  [held-out suite](planning/evidence/m4-behavior-travel-heldout-20261007.json) passed
  4/4 on its single execution: arithmetic, the open-questions note, Docker
  documentation, and Bangkok weather;
- [native M5](planning/evidence/m5-native-online-travel-20261007.json) passed 22/22 and
  the [output-budget verifier](planning/evidence/output-budget-online-travel-20261007.json)
  7/7;
- the rebuilt image passed [29/29 container checks](planning/evidence/m5c-container-travel-20261007.json);
- the redeployed service passed [24/24 live checks](planning/evidence/m6-live-travel-20261007.json).

The [completion record](planning/evidence/la-travel-notes-completion-20261007.json) links
every report. The regression suite's file case now quotes a current note, because its
exposed source note was removed; its other three cases are unchanged.

CI's `npm audit` then failed on advisory GHSA-6qxp-vccf-f47h, published on 2026-10-06, for
the transitive `@modelcontextprotocol/sdk` 1.30.1. Our Node servers use it only as stdio
servers, so the deployment was not exposed. Still,
[ADR 0027](planning/decisions/0027-mcp-sdk-advisory-upgrade.md) pins the patched 1.31.0
with an npm override, and the frozen-input chain was rerun:
- [development](planning/evidence/m4-behavior-sdk-development-20261007.json) and
  [regression](planning/evidence/m4-behavior-sdk-regression-20261007.json) passed 4/4;
- the [first independently authored held-out suite](planning/evidence/m4-behavior-sdk-heldout-20261007.json)
  failed its pandas search case. The answer's quote was a near copy, not verbatim; the
  [diagnostic](planning/evidence/sdk-heldout-search-diagnostic-20261007.json) found
  similarity 0.947. Nothing was tuned;
- a [second fresh suite](planning/evidence/m4-behavior-sdk-heldout-second-20261007.json),
  against the same freeze, passed 4/4 on its single run;
- [native M5](planning/evidence/m5-native-online-sdk-20261007.json) passed 22/22;
- the rebuilt image passed [29/29 container checks](planning/evidence/m5c-container-sdk-20261007.json);
- the redeployed revision passed [24/24 live checks](planning/evidence/m6-live-sdk-20261007.json).

See the [ADR 0027 completion record](planning/evidence/sdk-advisory-completion-20261007.json).

Run the contract-only check without credentials or network access:

```sh
uv run --frozen python -m scripts.verify_m4 --offline --suite development \
  --output planning/evidence/m4-behavior-development-local-20260930.json
```

Use a new dated output filename for every invocation; reports cannot be overwritten.
Online runs require explicit `--online` invocation and configured provider keys.
See the [evaluation contract](evaluation/README.md) and
[M4 guide](planning/M4_BEHAVIOR_EVALUATION.md) for budgets, freeze validation,
independent held-out procedure, and content-free diagnostics. CI uses offline checks.

## Cost disclosure

M1 probes keep online usage bounded and record executed modes and model token
counts when available. The configured follow-up used five model calls across one
failed attempt and one successful integration run, totaling 1,126 reported input
and 192 output tokens, plus one credential-backed Tavily search. See the
[configured-provider evidence](planning/evidence/m1-configured-provider-verification-20260925.json). Consult the latest preflight evidence to distinguish calls
actually made from unverified gates. No application build or deployment is claimed.
M2's [local HTTP run](planning/evidence/m2-http-local-20260925.json) used six
successful GPT-5.6 Sol requests, with 744 reported input tokens and 126 output tokens;
no MCP calls occurred. These are observed usage counts, not an account-wide billing
statement. No deployment charges were incurred by these local checks. The keyless
Tavily exploration endpoint is free and rate limited.

The superseded M3 run used six successful model calls with 4,566 input and 172
output tokens plus two Tavily searches. Those immutable reports describe the former
third-server integration and are not replacement acceptance evidence. The replacement
online protocol run made one geocoding call, one forecast call, and one Tavily search
without a model. Its production HTTP run used seven successful model calls with
6,811 input and 264 output tokens across Filesystem, dependent weather, and Tavily
tasks. The weather API is keyless for non-commercial use, but its current terms and
rate limits must be rechecked. See the
[M3 evidence boundary](planning/M3_MCP_INTEGRATIONS.md#repeatable-acceptance).

M4 development used three separately recorded runs. The
[first failed attempt](planning/evidence/m4-behavior-development-20260930.json)
used five model calls, 4,006 input tokens, and 136 output tokens. The
[failed follow-up](planning/evidence/m4-behavior-development-followup-20260930.json)
used five calls, 4,730 input tokens, and 136 output tokens. Both stopped after the
search case failed. The
[accepted run](planning/evidence/m4-behavior-development-accepted-20260930.json)
used eight calls, 7,068 input tokens, and 271 output tokens. Development therefore
totals 18 model calls, 15,804 input tokens, 543 output tokens, three Tavily searches,
one geocoding request, and one forecast request. The verifier performs no automatic
paid-call retries; each follow-up has its own preserved evidence and rationale.
The [held-out run](planning/evidence/m4-behavior-heldout-20260930.json) added eight
model calls, 7,248 input tokens, 266 output tokens, and one call each to Filesystem,
Tavily, geocoding, and forecast. Across all four M4 runs, including both failures,
the total is 26 model calls, 23,052 input tokens, 809 output tokens, four Filesystem
reads, four Tavily searches, two geocoding requests, and two forecast requests.

M5 offline fault and safety tests make no provider or external API calls. Actual
M5 live usage, including the failed native attempt, is:

| M5 run | Model calls | Input tokens | Output tokens | Tool calls |
| --- | --- | --- | --- | --- |
| [Native initial, failed](planning/evidence/m5-native-online-local-20260930.json) | 8 | 7,519 | 313 | 4 |
| [Native corrected, passed](planning/evidence/m5-native-online-followup-20260930.json) | 14 | 12,267 | 433 | 4 |
| [Renewed development, passed](planning/evidence/m4-behavior-m5-development-20260930.json) | 8 | 7,774 | 266 | 4 |
| [Fresh held-out, first execution passed](planning/evidence/m4-behavior-m5-heldout-20260930.json) | 8 | 7,607 | 267 | 4 |
| Total | 38 | 35,167 | 1,279 | 16 |

Each run made one call each to Filesystem, Tavily, geocoding, and forecast: four
calls per capability across these runs. The corrective native attempt had a separate
recorded rationale and fresh report; no verifier automatically retries paid calls.
These are observed counts, not a currency invoice. No Docker or GCP work occurred.

The post-PR-10 acceptance repair retained nine additional bounded runs, including
three failed development attempts and two diagnostic-only search executions.
Together they used 51 model calls, 53,808 input tokens, and
1,687 output tokens; tool counts and every run are recorded in the
[repair report](planning/evidence/answer-repair-verification-20260930.json).
These are additional observed counts, not a currency invoice. Application-level
quotation correction may consume one extra call inside the existing budget; SDK
transport retries and verifier automatic retries remain zero.

The Claude Code cross-audit smoke test made 11 chats with 20 model calls, 27,067
known input and 805 known output tokens (one failed call has unknown usage), and nine
tool calls. The ADR 0018 repair then made three live runs with 21 model calls,
28,688 input and 2,817 output tokens, six Tavily searches, two Filesystem reads, and
one geocode and forecast. It includes the failed held-out attempt; see the
[audit](planning/evidence/cross-audit-20260930.json) and
[repair](planning/evidence/output-budget-verification-20260930.json) reports. Under
ADR 0020, production has no configured output or call ceiling, so per-request usage
is bounded only by the 180-second turn deadline, concurrency, and upstream quotas.
The ADR 0019/0020 work made six live runs, including one diagnostic replay: 53 model
calls, 80,726 input and 4,834 output tokens, eight Tavily searches, four Filesystem
reads, and six geocodes and six forecasts. See the
[verification report](planning/evidence/unbounded-verification-20261001.json).
The medium/low audit repairs made six live runs, including one failed verifier run:
72 model calls, 173,531 known input and 10,055 known output tokens (one deadline-cut
stream has unknown usage), 16 Tavily searches, six Filesystem reads, and eight
geocodes and eight forecasts. See the
[repair report](planning/evidence/audit-ml-verification-20261001.json).
The ADR 0023 repairs made eight live runs, including the failed held-out run and one
diagnostic replay: 72 model calls, 124,203 known input and 5,986 known output tokens
(one deadline-cut stream has unknown usage), 16 Tavily searches, six Filesystem reads,
and six geocodes and six forecasts. See the
[verification report](planning/evidence/pre-m5c-verification-20261002.json).
The [final pre-M5C audit](planning/evidence/final-pre-m5c-audit-20261002.json) smoke test
made 12 model calls (11,543 input and 360 output tokens) across seven chats. The
docstring-only F1 correction then needed a new freeze: a development run and a fresh
held-out run, 16 model calls with 16,297 input and 539 output tokens, both 4/4. See
the [F1/F2 report](planning/evidence/final-audit-docs-verification-20261002.json).
M6 used Google Cloud resources billed to the owner's education billing account.

In the first project, `csci599-assignment1-510707` (deleted by the owner):
- one Cloud Build build of about 101 seconds;
- a 143.5 MB image and a 253 KB source archive;
- Cloud Run requests and logs.

Its live acceptance made 22 model calls, with 21,493 input and 721 output tokens.

In the current project, `csci599-agenticai-510708`:
- two Cloud Build builds of about 102 and 108 seconds, the first for the stopped
  `us-west1` redeployment;
- two 143.5 MB images, in `us-west1` and `us-west2`, and a 772 KB source archive;
- two Cloud Run services, with request-based CPU and scale-to-zero;
- Cloud Logging metadata.

Its two Los Angeles live runs made 45 model calls, with 44,162 input and 1,495 output
tokens, plus four Filesystem reads, five Tavily searches, four geocodes, and four
forecasts.

Cloud billing data is not available through the CLI, and the charge for this usage has
not been confirmed. The owner should check the Billing reports page. This disclosure
makes no claim that the usage fell within free tiers.

M5C container acceptance ran four full container runs. The first two failed before any
paid request. The last two each made 14 model calls: 28 calls in total, with 25,894
input and 878 output tokens, and two Filesystem reads, two Tavily searches, two geocodes,
and two forecasts. The smoke runs used only synthetic credentials and made no paid call;
their outage check sends a deliberately invalid key to Tavily. Image builds used local
Docker only; no Cloud Build or registry was used.

The ADR 0026 trip-notes renewal on 2026-10-07 made seven live runs, all passing on
their first attempt: 90 model calls with at least 150,315 input and 6,537 output tokens
(one deadline-cut stream in the output-budget run has unknown usage), eight Filesystem
reads, ten Tavily searches, ten geocodes, and ten forecasts. Per run:

| Run | Model calls | Input tokens | Output tokens |
| --- | --- | --- | --- |
| Development, regression, held-out suites | 24 | 28,518 | 830 |
| Native M5 | 14 | 15,258 | 447 |
| Output-budget verifier | 14 | 63,442 known | 3,985 known |
| Local container (Docker only) | 14 | 15,243 | 432 |
| Live acceptance on Cloud Run | 24 | 27,854 | 843 |

In GCP it added one Cloud Build build of about 103 seconds, one more image in the
`us-west2` repository, and revision `csci599-a1-00002-g5r`. The earlier revision and
its image were then deleted. See the
[completion record](planning/evidence/la-travel-notes-completion-20261007.json).

The ADR 0027 SDK patch made eight more live runs, including the failed held-out run and one
diagnostic: at least 82 model calls with 93,520 input and 2,695 output tokens. The
diagnostic chat's usage was not captured; it was bounded at four model calls. Tool use was
eight Filesystem reads, nine Tavily searches, eight geocodes, and eight forecasts. GCP
added one Cloud Build build of about 90 seconds, one image, and revision
`csci599-a1-00003-zrg`; the superseded revision and its image were then deleted. See the
[ADR 0027 completion record](planning/evidence/sdk-advisory-completion-20261007.json).

Before release, record the model and usage basis, Tavily usage, Cloud Run resources,
Cloud Build, Artifact Registry, and relevant logging/storage costs. Separate measured
costs from estimates and free-credit assumptions. Limit online evaluations and
per-request resource use. Budget alerts do not by themselves impose a hard spending
cap. No personal cloud server is required by the proposed design.

## Traceability and process log

Foundation evidence stays inside this assignment under `planning/evidence/`, with
the append-only event ledger in `planning/events/`. Each
meaningful work unit should link requirements, changes, test outcomes, and the
relevant Git revision. Generated events are append-only records; significant
corrections should be new events rather than edits that erase prior results.
Milestone definitions in `planning/milestones.json` contain no mutable status
fields. Status is derived from those definitions and milestone transition events.
The `status` command regenerates the Markdown view without changing definitions.

[PROCESS_LOG.md](PROCESS_LOG.md) is the required human-facing account, not a dump of
machine logs. The owner must author its final 200-300-word development narrative and
2-3-sentence personal reflection using actual evidence and their own voice.

## Submission packaging

The final ZIP must open directly to this assignment's canonical filenames and run
without any parent or sibling directory. Include the complete application, required
data, configuration placeholders, lockfiles, tests, documentation, diagrams, and
necessary sanitized evidence. Exclude credentials, `.env`, `.git`, virtual
environments, `node_modules`, caches, and unnecessary raw logs.

Before release, extract the ZIP into an empty directory and reproduce its checks,
build, and documented launch procedure. Record the Git commit, dependency-lock
digests, image digest, Cloud Run revision, test-run references, and ZIP checksum.

Brightspace requires the live Cloud Run URL, source ZIP, `PROCESS_LOG.md`, and
`README.md`. The deadline is defined in Brightspace and has not been recorded here.

## References and attribution

The course handout, *CSCI 599 Assignment 1 - Tool-Using Agent with MCP Integration*,
Fall 2026, is the requirement source. It is retained externally as read-only
reference material and is not redistributed by this scaffold.

The following are dependency and design references. Actual integration results are
recorded separately; a source link is not verification evidence:

- [LangGraph documentation](https://docs.langchain.com/oss/python/langgraph/overview)
- [LangGraph memory](https://docs.langchain.com/oss/python/langgraph/add-memory)
- [LangChain MCP integration](https://docs.langchain.com/oss/python/langchain/mcp)
- [Legacy MCP adapter repository (archived; not selected)](https://github.com/langchain-ai/langchain-mcp-adapters)
- [MCP Python SDK](https://py.sdk.modelcontextprotocol.io/)
- [Filesystem MCP server](https://github.com/modelcontextprotocol/servers/tree/main/src/filesystem)
- [Community Open-Meteo MCP server](https://github.com/cmer81/open-meteo-mcp)
- [Open-Meteo API](https://open-meteo.com/)
- [Tavily MCP documentation](https://docs.tavily.com/documentation/mcp)
- [OpenAI model documentation](https://developers.openai.com/api/docs/models)
- [Cloud Run documentation](https://cloud.google.com/run/docs)

The Open-Meteo MCP server is external community code pinned through the assignment
lockfile; this project does not claim authorship. Open-Meteo provides the weather
and geocoding data and requires attribution for its free non-commercial API. Record
any copied or substantially adapted external code in both source comments and the
process log. Update this list when an implementation or version changes.
