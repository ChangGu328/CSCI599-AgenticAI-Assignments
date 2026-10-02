# Application boundary

M3 extends the native HTTP service with three real MCP integrations and a bounded
model-driven tool loop. The replacement Open-Meteo integration passed its offline,
online, production HTTP, and standalone gates; superseded third-server reports do
not verify this runtime.
Launch from the assignment directory with `uv run --frozen python main.py` after
the local setup in [the assignment README](../README.md). Docker and a GCP project
are not prerequisites.

| Module | Responsibility |
| --- | --- |
| [api.py](api.py) | FastAPI lifespan, `/health` with integration availability, `POST /chat`, payload validation, body admission, safe errors, and response identifiers |
| [agent.py](agent.py) | One native LangGraph/checkpointer, session locks and idle expiry, model-selected tools, deadline-bounded tool/model loop, and complete-turn history |
| [checkpoints.py](checkpoints.py) | `InMemorySaver` subclass implementing LangGraph's `prune` contract, so each session keeps only its latest checkpoint |
| [mcp_gateway.py](mcp_gateway.py) | Real MCP discovery and calls, allowlisted wrappers, restrictive schema validation, public-note snapshot, weather translation, and bounded results |
| [answer_contracts.py](answer_contracts.py) | Conservative explicit quotation range and current-turn returned-source checks; no tool routing or evaluation data |
| [provider.py](provider.py) | OpenAI Responses integration with automatic tool choice, fixed endpoint, no SDK retries, bounded output/time, and client cleanup |
| [settings.py](settings.py) | Named environment or assignment-local `.env` values (an empty value means the default), no dotenv interpolation, validated limits/modes, and private credentials |
| [run_metrics.py](run_metrics.py) | Request-local model/tool counts and aggregate known token usage, including failed turns |
| [telemetry.py](telemetry.py) | Rotating metadata-only JSON logs with private permissions and process-specific session tags |
| [errors.py](errors.py) | Controlled English service errors with stable codes and HTTP status |

`POST /chat` accepts string `query` and `session_id` fields and returns
`{"response":"..."}`. Queries contain at most 4,096 characters; session IDs match
`[A-Za-z0-9][A-Za-z0-9._-]{0,127}`. Body size is limited to 32,768 bytes. Invalid
payloads return 422, excessive bodies 413, and unsupported content types 415.
Generated `X-Request-ID`, `X-Instance-ID`, and `Cache-Control: no-store` headers
support request correlation without echoing caller content.

## MCP runtime and tool flow

`A1_MCP_MODE=all` is the default and requires the configured Tavily credential plus
the locked local Node/npm dependencies. The lifespan creates the read-only note
snapshot, starts Filesystem and the installed `open-meteo-mcp-server@2.5.0` as
separate stdio processes, connects to Tavily, discovers actual tools, and constructs
the provider once. It releases clients and child processes when the service stops.
Startup discovery does not make a weather API request.

| Server | Model-visible tools | Access boundary |
| --- | --- | --- |
| Filesystem | `filesystem_read_text_file` | Reviewed note basenames from a dedicated temporary read-only snapshot |
| Open-Meteo | `weather_geocode_location`, `weather_get_forecast` | Narrow wrappers over discovered `geocoding` and `weather_forecast`; fixed endpoints and forecast fields, validated inputs, bounded reconstructed output |
| Tavily | `tavily_search` | Fixed remote MCP endpoint, bounded public queries/results, and repeated searches within the turn deadline |

The gateway validates both its narrower public schema and the discovered upstream
schema before each real invocation. The weather child is launched from the locally
installed package entry point with provider keys, proxies, debug settings, and API
endpoint overrides removed from its environment. Callers cannot select another
upstream weather tool or parameter. Unsupported fields, paths, non-finite numbers,
and known credential patterns are rejected. Remote output is untrusted data;
allowlisted bounded content is passed to the model, while raw exception bodies are
replaced by controlled errors.

The model selects tools through schemas and descriptions, can answer without a
tool, and can pass geocoding coordinates to the dependent forecast tool. No keyword
router selects a tool. Weather synthesis instructions require the returned public
place name, available country, relevant local date, labeled values/units, and
source attribution. This general guidance does not embed evaluation cities or
replace model-selected tools. Validated tool calls and results form an in-flight transcript;
only a successful final answer commits the complete turn to native history.
For a recognized explicit quotation range after Tavily, the answer must satisfy
caller-provided bounds and match returned text. One correction can use the remaining
model budget; it cannot invoke tools. Invalid drafts and feedback are never committed.
If the correction still fails, asks for a tool, returns an unusable reply, or cannot
run, the draft is returned with a fixed unverified-quotation notice instead of an
error (ADR 0022, ADR 0023).
See [ADR 0017](../planning/decisions/0017-bounded-quotation-correction.md) for the
conservative supported grammar and limits. A failed
turn leaves prior successful history unchanged. Broader semantic accuracy and
held-out chaining evaluation remain M4 work.

Use `A1_MCP_MODE=local` to exclude Tavily while retaining Filesystem and Open-Meteo,
or `A1_MCP_MODE=off` for the historical M2 no-tool configuration. A local-mode live
weather call still uses the public internet. Local mode does not verify all three
servers. See [the M3 guide](../planning/M3_MCP_INTEGRATIONS.md) for package
attribution, exact schemas, network behavior, and repeatable probes.

## Memory, limits, and observability

Each session ID maps to a LangGraph `thread_id`. Application dictionaries hold
admission metadata, not conversation history. Requests in one session serialize;
different sessions can overlap within the global limit. Default limits are 128
sessions, 32 successful turns and 64 invocation attempts per session, and eight
concurrent requests. Production sets no output-token, answer-length, tool-call,
or model-call budget (ADR 0020). Provider timeout is 120 seconds, and the entire graph
turn has a 180-second deadline that bounds the loop. Body reading has a separate
ten-second limit. Accepted tool results are limited to 12,000 characters. A text
answer stopped at an output maximum is returned with a truncation notice (ADR 0018).
Configuration ranges, including optional evaluation budgets, are enforced by
`settings.py`. See the complete
[runtime-limit inventory](../docs/runtime-limits.md), including per-search bounds
and the distinction between production and evaluation budgets.

Answers stream from the model. The model timeout bounds inactivity between chunks,
and text still streaming at the soft turn deadline is returned with a notice that it
reached the output or time limit (ADR 0022). After each successful turn, tool calls
and results from earlier turns are removed from the checkpoint; the latest turn's
transcript stays. The checkpointer, an `InMemorySaver` subclass in
[checkpoints.py](checkpoints.py), keeps only each session's latest checkpoint, and a
session idle longer than `A1_SESSION_IDLE_SECONDS` is forgotten (ADR 0023).
`/health` reports each MCP integration and status `degraded` when one is
unavailable; it returns 503 only for a failed local stdio child. MCP discovery gets
three startup attempts (ADR 0021); a Tavily failure leaves the service running with
`tavily_search` returning `integration_unavailable` (ADR 0023). The server manifest is the
specification list in `open_gateway` in [mcp_gateway.py](mcp_gateway.py).

Logs under ignored `.artifacts/runtime-logs/` (or stdout with
`A1_LOG_DESTINATION=stdout`, the Cloud Run default) contain generated identifiers, HMAC
session tags, status/error codes, model identity, timings, tool/server names, result
sizes, outcomes, and aggregate token counts when known. They omit raw session IDs,
prompts, arguments, results, answers, credentials, coordinates, and provider
exception text. An interrupted or otherwise unaccounted model call makes usage
unknown; it is not recorded as zero cost. Tracing is disabled. Native in-memory
history disappears on restart. Caller-selected session IDs provide routing, not
authentication.

## Verification boundary

Ordinary offline checks cover genuine local MCP discovery, a permitted Filesystem
call, weather schema translation without an external request, argument restrictions,
error categories, complete-turn commits, no-tool answers with model doubles, and
concurrent metrics/history isolation. They make no model, Tavily, or weather API
call. See [the test scope](../tests/README.md).

Replacement M3 acceptance is recorded by immutable evidence for:

- Offline discovery and schema/access checks for Filesystem and Open-Meteo.
- Online protocol calls to Open-Meteo geocoding and forecast plus Tavily search.
- Production HTTP chats using Filesystem, dependent weather tools, and Tavily.
- Bounded usage, source/dependency identity, and owned-process cleanup.

The [offline](../planning/evidence/m3-open-meteo-offline-20260930.json),
[online](../planning/evidence/m3-open-meteo-online-20260930.json),
[HTTP](../planning/evidence/m3-open-meteo-http-20260930.json), and
[standalone](../planning/evidence/m3-open-meteo-standalone-20260930.json) reports
all passed. The HTTP report correlates the exact one-tool Filesystem path,
two-tool weather chain, and one-tool Tavily path with seven bounded model calls.

The prior [M2 HTTP report](../planning/evidence/m2-http-local-20260925.json) remains
historical evidence for its no-tool implementation. Earlier third-server M3
reports also remain immutable but do not verify Open-Meteo. M4 behavior evaluation,
M5 full native safety acceptance, M5C containerization, M6 Cloud Run deployment,
and M7 release documentation remain separate gates. Runtime modules use only files
within the standalone assignment directory.
