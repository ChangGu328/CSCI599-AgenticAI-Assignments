# Test scope

The offline suite covers foundation tooling, M1 probe controls, M2 HTTP/memory,
and M3 catalog, gateway, orchestration, and probe controls. Complete the locked
Python and Node setup in [M1_COMPATIBILITY.md](../planning/M1_COMPATIBILITY.md),
including `uv sync --locked --dev` and `npm ci --ignore-scripts`, then run from the
assignment directory:

```sh
uv run --frozen pytest -q
uv run --frozen ruff check .
uv run --frozen ruff format --check .
uv run --frozen mypy
```

Strict typing covers `app/`, `mcp_servers/`, `main.py`, the catalog builder, and the
M1-M3 verification utilities. The older workflow and all test modules are not
claimed as fully typed.

| Tests | Offline scope |
| --- | --- |
| [test_workflow.py](test_workflow.py), [test_ignore_policy.py](test_ignore_policy.py) | Evidence integrity, assignment independence, and sensitive/generated path exclusions |
| [test_compatibility.py](test_compatibility.py), [test_preflight.py](test_preflight.py) | M1 probe validation, isolation, bounds, cleanup, and sanitized failures |
| [test_agent.py](test_agent.py) | Native checkpointer with model doubles; history, isolation, serialization, cancellation, capacity, output bounds, and tracing suppression |
| [test_api.py](test_api.py) | Real ASGI application with an injected offline model; request validation, safe errors, admission, lifespan, memory routing, and metadata privacy |
| [test_settings_provider.py](test_settings_provider.py) | Settings/provider configuration, mocked errors, incomplete response rejection, cleanup, and private rotating logs |
| [test_catalog.py](test_catalog.py) | Genuine in-process and separate stdio MCP calls, typed schemas, deterministic public catalog builds, read-only SQL, injection strings, source integrity, and path restrictions |
| [test_mcp_gateway.py](test_mcp_gateway.py) | Genuine local Filesystem/catalog discovery and calls; separate doubles for transport/server/malformed-response errors, schemas, bounded results, secrets, and cleanup |
| [test_tool_loop.py](test_tool_loop.py) | Model/gateway doubles through the real graph; optional and dependent tool calls, complete-turn history, loop/search limits, errors, and content-free metrics |
| [test_tool_concurrency.py](test_tool_concurrency.py) | Guaranteed overlapping model/tool calls with doubles; isolated token totals, events, transcripts, and native session state |
| [test_verify_m2.py](test_verify_m2.py), [test_verify_m3.py](test_verify_m3.py) | Explicit probe modes, immutable reports, process/environment isolation, usage correlation, deadlines, and owned-process cleanup |

Ordinary pytest makes no paid model or remote-search calls. Some tests launch real
local MCP subprocesses, so installed Node/npm dependencies are required. Test
doubles are explicitly identified and do not establish real provider behavior.
The original foundation-only tests also run without those runtime services:

```sh
python3 -m unittest discover -s tests -p 'test_workflow.py' -v
python3 -m unittest discover -s tests -p 'test_ignore_policy.py' -v
```

## Explicit integration probes

Use a new output filename on every run. The commands reserve reports without
overwriting historical evidence. Online modes require the configured credentials
and remain separate from ordinary pytest and CI.

```sh
uv run --frozen python -m scripts.verify_m3 --offline --output planning/evidence/m3-offline-new-run.json
uv run --frozen python -m scripts.verify_m3 --online --output planning/evidence/m3-online-new-run.json
uv run --frozen python -m scripts.verify_m3 --http --output planning/evidence/m3-http-new-run.json
```

`--offline` discovers and invokes the two production local servers and checks
schema/access restrictions. `--online` adds genuine Tavily discovery and one
bounded search without a model call. `--http` starts `main.py` and permits at most
three model-backed chats, one per integration, with four model calls and three
tool attempts per chat. It correlates generated request IDs with metadata and
expected tool names. These directed smoke queries do not establish held-out
semantic selection or answer quality. Supervisors bound each mode and clean up
owned processes; a timeout or incomplete usage report must not be treated as zero
external usage.

The reviewed M3 reports all passed, including owned-process cleanup:

| Report | Scope | Reviewed status |
| --- | --- | --- |
| [Offline report](../planning/evidence/m3-offline-20260929.json) | Two genuine local MCP integrations and schemas | Passed |
| [Online report](../planning/evidence/m3-online-20260929.json) | Three-server protocol acceptance, including remote search | Passed |
| [HTTP report](../planning/evidence/m3-http-20260929.json) | Real model and tool traffic through production localhost HTTP | Passed |

The HTTP run completed three chats, each with two model calls and one expected
tool call. Aggregate usage was 4,566 input and 172 output tokens. Two Tavily
searches were observed across the direct online and HTTP runs; no model calls were
made by the direct protocol modes. These results do not complete M4 evaluation.

The retained M2 probe runs with the historical no-tool mode:

```sh
uv run --frozen python -m scripts.verify_m2 --online --output planning/evidence/m2-http-new-run.json
```

It allows six real model requests, checks interleaved recall and fresh-session
isolation, and uses a 420-second supervisor deadline. The historical
[2026-09-25 report](../planning/evidence/m2-http-local-20260925.json) passed; it is not
reclassified as M3 evidence. Reports omit raw prompts, answers, session IDs,
credentials, and exception bodies while retaining source/dependency identities,
sanitized outcomes, and observable usage.

M4 held-out behavior, M5 full native fault/security acceptance, M5C image behavior,
and M6 live Cloud Run verification remain the separate gates in
[TEST_PLAN.md](../planning/TEST_PLAN.md).
