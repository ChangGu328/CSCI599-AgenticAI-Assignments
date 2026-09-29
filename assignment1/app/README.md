# Application boundary

M3 extends the native HTTP service with three real MCP integrations and a bounded
model-driven tool loop. Launch from the assignment directory with
`uv run --frozen python main.py` after the local setup in
[the assignment README](../README.md). The production launcher uses the configured
OpenAI model and genuine MCP clients. Docker and a GCP project are not prerequisites.

| Module | Responsibility |
| --- | --- |
| [api.py](api.py) | FastAPI lifespan, `/health`, `POST /chat`, payload validation, body admission, safe errors, and response identifiers |
| [agent.py](agent.py) | One native LangGraph/checkpointer, session locks, model-selected tools, bounded tool/model loop, and complete-turn history |
| [mcp_gateway.py](mcp_gateway.py) | Real MCP discovery and calls through the maintained adapter, allowlisted tools, discovered and restrictive schema validation, public note snapshot, and bounded results |
| [provider.py](provider.py) | OpenAI Responses integration with automatic tool choice, fixed endpoint, no SDK retries, bounded output/time, and client cleanup |
| [settings.py](settings.py) | Named environment or assignment-local `.env` values, no dotenv interpolation, validated limits/modes, and private credentials |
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
the locked local Node/npm dependencies. The lifespan prepares the public catalog,
starts the two local stdio servers, connects to the remote Tavily MCP endpoint,
discovers tools, and constructs the provider once. It releases owned clients and
child processes when the service stops. `/health` reports `stage=M3` when a gateway
is active; this is readiness metadata, not a paid external-provider health test.

| Server | Model-visible tools | Access boundary |
| --- | --- | --- |
| Filesystem | `filesystem_read_text_file` | Basenames from a dedicated, temporary read-only snapshot of bundled public notes |
| Course Resources | `resources_search_resources`, `resources_get_resource` | Original read-only SQLite catalog, fixed queries, bounded public metadata, and relative note filenames |
| Tavily | `tavily_search` | Fixed remote MCP endpoint, bounded public queries/results, and one attempted search per turn |

The gateway validates both its narrower public argument schema and the discovered
server schema before a real invocation. Unsupported tool names, fields, paths, or
known credential patterns are rejected. Remote output is untrusted data; bounded
content is passed to the model, while raw transport/server exception bodies are
replaced by controlled errors. These controls do not constitute an operating-system
sandbox or comprehensive prevention of sensitive natural-language disclosure.

The model selects tools through their schemas and descriptions, can answer without
a tool, and can use one result to choose subsequent arguments. No keyword router
selects a tool. Validated tool calls and results form an in-flight transcript; only
a successful final answer commits the complete human/tool/assistant turn to native
history. A failed turn leaves prior successful history unchanged. The implemented
loop is a mechanism; broader semantic accuracy and held-out chaining evaluation
remain M4 acceptance work.

Use `A1_MCP_MODE=local` to exclude Tavily while retaining the two local MCP servers,
or `A1_MCP_MODE=off` for the historical M2 no-tool configuration. Local mode does
not count as verification of three servers. See the
[catalog server guide](../mcp_servers/README.md) for its original public data and
explicit cache preparation/rebuild policy.

## Memory, limits, and observability

Each session ID maps to a LangGraph `thread_id`. Application dictionaries hold
admission metadata, not conversation history. Requests in one session serialize;
different sessions can overlap within the global limit. Default limits are 128
sessions, 32 successful turns and 64 invocation attempts per session, eight
concurrent requests, 512 output tokens per model call, three attempted tool calls,
four model calls, and one attempted Tavily call per turn. Provider timeout is 45
seconds; the entire graph turn has a 60-second deadline. Body reading has its own
ten-second limit. Model answers and accepted tool results are each limited to
12,000 characters. Configuration ranges are enforced by `settings.py`.

Logs under ignored `.artifacts/runtime-logs/` contain generated identifiers,
HMAC session tags, status/error codes, model identity, timings, tool names/server
names, result sizes, attempt outcomes, and aggregate token counts when known.
They omit raw session IDs, prompts, arguments, results, answers, credentials, and
provider exception text. An interrupted or otherwise unaccounted model call makes
total token usage unknown; it is not recorded as zero cost. Tracing is disabled.
Native in-memory history retains actual conversation/tool content and disappears
on restart. Caller-selected session IDs provide routing, not authentication.

## Verification boundary

Offline checks cover genuine local MCP protocol traffic, catalog integrity,
argument restrictions, error categories, complete-turn commits, available-tools
no-tool answers with model doubles, and concurrent metrics/history isolation.
See [the test scope](../tests/README.md) for the distinction between real protocol
checks and synthetic provider behavior.

The reviewed M3 reports all passed, with owned-process cleanup verified:

- [Offline protocol report](../planning/evidence/m3-offline-20260929.json): genuine local discovery, calls, and argument/access checks.
- [Online protocol report](../planning/evidence/m3-online-20260929.json): all three servers, including one real Tavily search.
- [Production HTTP report](../planning/evidence/m3-http-20260929.json): three successful chats, one each using Filesystem, catalog, and Tavily.

Each HTTP chat made two model calls and one tool call. The six model calls used
4,566 input and 172 output tokens. The direct online probe and HTTP probe together
made two Tavily searches. This is observed usage, not a provider billing invoice.

The prior [M2 HTTP report](../planning/evidence/m2-http-local-20260925.json) remains
historical evidence for its no-tool implementation. M4 behavior evaluation, M5
full native safety acceptance, M5C containerization, M6 Cloud Run deployment, and
M7 release documentation remain separate gates. Runtime modules use only files
within the standalone assignment directory.
