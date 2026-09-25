# Application boundary

M2 implements a native local HTTP conversation service. Launch it from the
assignment directory with `uv run --frozen python main.py` after the documented
local setup in [the assignment README](../README.md). The production launcher uses
the configured OpenAI model; it does not inject test responses. Docker and a GCP
project are not prerequisites for this milestone.

| Module | Responsibility |
| --- | --- |
| [api.py](api.py) | FastAPI lifespan, `/health`, `POST /chat`, strict payload validation, body admission, safe errors, and response identifiers |
| [agent.py](agent.py) | One reusable LangGraph graph and native `InMemorySaver`, session locks, successful conversation history, and bounded admission |
| [provider.py](provider.py) | OpenAI Responses integration through `ChatOpenAI`, fixed endpoint, no SDK retries, bounded output/time, and client cleanup |
| [settings.py](settings.py) | Named environment or assignment-local `.env` values, no dotenv interpolation, validated limits, and private credentials |
| [telemetry.py](telemetry.py) | Rotating metadata-only JSON logs with private file permissions and process-specific session tags |
| [errors.py](errors.py) | Controlled English service errors with stable codes and HTTP status |

`POST /chat` accepts only string `query` and `session_id` fields and returns
`{"response":"..."}`. Queries must contain text and contain at most 4,096
characters. Session IDs match `[A-Za-z0-9][A-Za-z0-9._-]{0,127}`. The request body is
limited to 32,768 bytes. Invalid payloads return 422, excessive bodies return 413,
and unsupported content types return 415. Response headers include generated
`X-Request-ID`, `X-Instance-ID`, and `Cache-Control: no-store`.

The lifespan creates one agent and checkpointer. Each session ID maps directly to
a LangGraph `thread_id`; application dictionaries contain admission metadata, not
conversation history. Successful turns retain native human and assistant messages.
Failed model requests are not appended to the successful history. Concurrent
requests in one session are serialized; separate sessions can progress within the
global admission limit. Capacity exhaustion produces a controlled error instead
of silently erasing or trimming an existing session.

Default limits are 128 sessions, 32 successful turns per session, 64 invocation
attempts per session, eight concurrent requests, 512 output tokens, a 45-second
model timeout, and a 60-second graph-request deadline. Reading a request body has a
separate ten-second limit. Model answers are limited to 12,000 characters. Supported
configuration ranges are enforced by `settings.py`; the live verification probe
uses a smaller 256-token output limit.

Logs under ignored `.artifacts/runtime-logs/` contain generated identifiers,
process-specific HMAC session tags, status/error codes, model identity, timings,
token counts when available, and zero tool calls for M2. They omit raw session IDs,
queries, answers, credentials, and provider exception text. Provider and graph
tracing are explicitly disabled. These safeguards do not provide identity
authentication: anyone possessing the same session ID routes to the same memory
within that process. Restarting the process discards all memory.

The [real localhost report](../planning/evidence/m2-http-local-20260925.json)
records six successful OpenAI-backed requests, interleaved session recall, fresh
session isolation, and a general no-tool answer. It records 744 input and 126 output
tokens. Offline [graph](../tests/test_agent.py), [HTTP](../tests/test_api.py), and
[settings/provider](../tests/test_settings_provider.py) tests cover deterministic
failure and safety cases separately.

M2 has no production MCP tools. Three-server integration, semantic tool selection,
chained calls, full safety evaluation, containerization, and Cloud Run deployment
remain later milestones. Runtime modules do not import from the semester parent.
