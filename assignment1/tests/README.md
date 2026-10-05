# Test scope

The offline suite covers foundation tooling, M1 probe controls, M2 HTTP/memory,
M3 gateway, weather translation, orchestration, and probe controls, and M4
grounded grading, immutable runtime freezes, and bounded evaluation controls. Complete
the locked Python and Node setup in
[M1_COMPATIBILITY.md](../planning/M1_COMPATIBILITY.md), including
`uv sync --locked --dev` and `npm ci --ignore-scripts`, then run from the assignment
directory:

```sh
uv run --frozen pytest -q
uv run --frozen ruff check .
uv run --frozen ruff format --check .
uv run --frozen mypy
```

Strict typing covers `app/`, `main.py`, and the M1-M4 evaluation/verification utilities. The
older workflow and all test modules are not claimed as fully typed.

| Tests | Offline scope |
| --- | --- |
| [test_workflow.py](test_workflow.py), [test_ignore_policy.py](test_ignore_policy.py) | Evidence integrity, assignment independence, and sensitive/generated path exclusions |
| [test_compatibility.py](test_compatibility.py), [test_preflight.py](test_preflight.py) | M1 probe validation, isolation, bounds, cleanup, and sanitized failures |
| [test_agent.py](test_agent.py) | Native checkpointer with model doubles; history, isolation, serialization, cancellation, capacity, latest-only checkpoint pruning, idle-session expiry, output bounds, and tracing suppression |
| [test_api.py](test_api.py) | Real ASGI application with an injected offline model; request validation, safe errors, admission, lifespan, memory routing, metadata privacy, and the health contract including 503 degraded integrations |
| [test_settings_provider.py](test_settings_provider.py) | Settings/provider configuration, output-budget range, mocked errors, labeled budget truncation versus rejected incomplete responses, streamed soft-deadline partial answers, Cloud Run bind and log defaults, stdout telemetry, cleanup, and private rotating logs |
| [test_mcp_gateway.py](test_mcp_gateway.py) | Genuine local Filesystem/Open-Meteo discovery and cleanup; restrictive/discovered schemas; weather translations and bounded sanitization; invalid names, paths, fields, numbers, results, and controlled failure categories; integration availability thresholds and startup discovery retries |
| [test_tool_loop.py](test_tool_loop.py) | Model/gateway doubles through the real graph; optional and dependent geocode-to-forecast calls, complete-turn history, repeated Tavily searches, optional loop limits, deadline-bounded loops, earlier-turn transcript compaction, multi-city provenance, errors, and content-free metrics |
| [test_tool_concurrency.py](test_tool_concurrency.py) | Guaranteed overlapping model/tool calls with doubles; isolated token totals, events, transcripts, and native session state |
| [test_verify_m2.py](test_verify_m2.py), [test_verify_m3.py](test_verify_m3.py) | Explicit probe modes, immutable reports, process/environment isolation, usage correlation, deadlines, and owned-process cleanup |
| [test_behavior.py](test_behavior.py) | Grounded positive and negative grading controls, immutable suite inputs, public-source quotations, exact weather dependencies/values, and transparent bounded observers |
| [test_verify_m4.py](test_verify_m4.py) | Explicit modes, offline non-invocation, passing-development provenance, complete freeze hashes, model identity, cleanup, fail-fast cases, and genuine app lifespan with offline doubles |
| [test_verify_m5.py](test_verify_m5.py) | M5 native acceptance controls, plus the M5C container contract and its unsafe variants, the archive secret scan across read chunks, credential values only in Docker's environment, process and shutdown parsing, and no paid run after failed image checks; M6 live URL and project validation, credential-free gcloud environment, logged-integer restoration, unfamiliar-question correlation, and production usage bounds |
| [test_verify_output_budget.py](test_verify_output_budget.py) | ADR 0018/0020 verifier: explicit modes, private no-overwrite reports, unbudgeted production child settings, offline non-invocation, completion/truncation/tool-chain grading, and instance-correlated metadata |

Ordinary pytest makes no paid model, remote-search, or live weather API call. Some
tests launch the real installed Filesystem and Open-Meteo MCP subprocesses for
discovery, so locked Node/npm dependencies are required. They reject invalid
weather arguments before invocation. Test doubles are explicitly identified and
do not establish real provider behavior. The foundation-only tests also run without
those runtime services:

```sh
python3 -m unittest discover -s tests -p 'test_workflow.py' -v
python3 -m unittest discover -s tests -p 'test_ignore_policy.py' -v
```

## Explicit integration probes

Use a new output filename on every run. The commands reserve reports without
overwriting historical evidence. Online modes require configured credentials and
network access; they remain separate from ordinary pytest and CI.

```sh
uv run --frozen python -m scripts.verify_m3 --offline --output planning/evidence/m3-open-meteo-offline-newrun-20260930.json
uv run --frozen python -m scripts.verify_m3 --online --output planning/evidence/m3-open-meteo-online-newrun-20260930.json
uv run --frozen python -m scripts.verify_m3 --http --output planning/evidence/m3-open-meteo-http-newrun-20260930.json
```

`--offline` starts the two production local MCP servers, uses genuine `tools/list`,
performs a permitted Filesystem call, checks schema/access restrictions, and makes
no weather API call. `--online` additionally makes one bounded public-city geocoding
call, one dependent forecast call, and one Tavily search without a model call.
`--http` starts `main.py` and permits at most three model-backed chats: Filesystem,
dependent weather geocoding/forecast, and Tavily. Each chat allows four model calls
and three tool attempts. The verifier correlates request metadata with expected tool
names. Supervisors bound every mode and clean up owned processes; a timeout or
incomplete usage report must not be treated as zero external usage.

The Open-Meteo [offline](../planning/evidence/m3-open-meteo-offline-20260930.json),
[online](../planning/evidence/m3-open-meteo-online-20260930.json),
[HTTP](../planning/evidence/m3-open-meteo-http-20260930.json), and
[standalone](../planning/evidence/m3-open-meteo-standalone-20260930.json) reports
passed. Earlier 2026-09-29 M3 reports remain immutable evidence for the superseded
third server and do not verify this runtime. Do not relabel or overwrite them.

The retained M2 probe runs with the historical no-tool mode:

```sh
uv run --frozen python -m scripts.verify_m2 --online --output planning/evidence/m2-http-new-run.json
```

It allows six real model requests, checks interleaved recall and fresh-session
isolation, and uses a 420-second supervisor deadline. The historical
[2026-09-25 report](../planning/evidence/m2-http-local-20260925.json) passed; it is
not reclassified as M3 evidence. Reports omit raw prompts, answers, session IDs,
credentials, locations, coordinates, tool results, and exception bodies while
retaining source/dependency identities, sanitized outcomes, and observable usage.

M4 uses separate explicit `scripts.verify_m4 --offline` and `--online` modes with
`--suite development`, `--suite regression`, or `--suite heldout`. See the
[M4 guide](../planning/M4_BEHAVIOR_EVALUATION.md) for commands, evidence, and the
freeze-before-authoring policy. Offline contract checks make no provider or MCP
connection; CI runs these checks only. Live evaluation invokes the production
FastAPI app through in-process ASGI with real model and MCP clients, four chats,
at most sixteen model calls, and one actual call per public tool per suite.

M5 full native fault/security acceptance, M5C image behavior,
and M6 live Cloud Run verification remain separate gates in
[TEST_PLAN.md](../planning/TEST_PLAN.md).

The regression split repeats the archived exposed Oslo suite without a frozen
unseen claim. Weather negative controls independently test wrong candidate/country
and omitted final-answer location; the diagnostic fields retain only booleans.


Explicit quotation contracts use synthetic sources and deterministic model doubles
to check supported/ignored grammar, caller-provided bounds, verbatim grounding that
ignores only Markdown backtick and asterisk delimiters,
current-turn provenance, one bounded synthesis correction, transport prohibition
during correction, counted usage, and exclusion of invalid drafts from history.
These offline checks do not establish unrestricted natural-language understanding.
