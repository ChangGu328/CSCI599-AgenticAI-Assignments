# Runtime Call and Conversation Limits

[ADR 0020](../planning/decisions/0020-remove-output-and-call-budgets.md) removed the
production output budget and every production call budget at the owner's direction.
By default the service sets no output-token limit, no final-answer length limit, no
tool-call or model-call count, and no per-turn geocode or forecast count. The model may
search, read notes, and geocode or forecast as often as a turn needs. The turn deadline
is the bound on looping and therefore on per-request cost: a turn that has not finished
within 180 seconds returns HTTP 504 `request_timeout`. Failed turns do not commit
partial transcripts to successful conversation history.

[ADR 0022](../planning/decisions/0022-deadline-aware-answers-and-quotation-notice.md)
handles the two consequences first recorded for ADR 0020. Answers stream, so the
model timeout limits only inactivity between chunks. Text still streaming near the
deadline is returned as a labeled partial answer instead of HTTP 504. After a
successful turn, tool transcripts from earlier turns are removed from the
checkpoint. Within one turn, every tool result is still resent on later model
calls, so a very long chain can exceed the model context window (HTTP 502
`model_failure`). Compaction bounds the live state and the model context; it does
not shrink retained memory, because `InMemorySaver` keeps every checkpoint version.
[ADR 0023](../planning/decisions/0023-pre-m5c-runtime-hardening.md) prunes each
session to its latest checkpoint after every turn, so retained memory grows with the
conversation instead of with the square of its turns.

## Optional budgets and labeled truncation

`A1_MAX_OUTPUT_TOKENS`, `A1_MAX_TOOL_CALLS`, and `A1_MAX_MODEL_CALLS` are unset by
default. An empty value also means no limit and overrides a value in `.env`. Explicit
values remain available, mainly for bounded evaluation runs. With an explicit output
budget, the final answer is limited to `max(12000, 8 * A1_MAX_OUTPUT_TOKENS)`
characters. With explicit call budgets, exceeding one returns HTTP 502
`tool_call_limit` or `model_call_limit`.

[ADR 0018](../planning/decisions/0018-output-budget-and-labeled-truncation.md) still
applies whenever a provider stops a text-only answer at an output maximum, whether an
explicit budget or the model's own. The service returns HTTP 200 with the partial text
and a fixed notice. The labeled answer is saved like any successful turn, so the user
can ask the agent to continue, and runtime metadata records `output_truncated`. Other
incomplete responses, including any tool call, empty text, or another stop reason,
return HTTP 502 `incomplete_model_response`; a cut-off tool call is never executed.

## Configurable runtime budgets

Named environment variables override the assignment-local ignored `.env`, which
overrides defaults. An empty or blank value, at whichever level applies, means the
default (ADR 0023). An exported `.env` (`set -a; source .env`) or a container env
file therefore starts the same service as the file itself. Settings are read at startup, so restart the service yourself
after changing code or settings. Do not publish credential values. Defaults below
are code defaults, not a claim about an already-running process's environment.

| Boundary | Default | Accepted configuration |
| --- | --- | --- |
| All tool attempts per request, combined | No limit | Optional `A1_MAX_TOOL_CALLS`: 1-64 |
| Model calls per request | No limit | Optional `A1_MAX_MODEL_CALLS`: 2-65; at least tool limit + 1 when both are set |
| Output tokens per model call | No limit | Optional `A1_MAX_OUTPUT_TOKENS`: 64-32768 |
| Individual model timeout | 120 seconds | `A1_MODEL_TIMEOUT_SECONDS`: 1-300 |
| Whole graph turn, including session-lock wait | 180 seconds | `A1_REQUEST_TIMEOUT_SECONDS`: 1-600; at least model timeout |
| Sessions per process | 128 | `A1_MAX_SESSIONS`: 1-256 |
| Successful turns per session | 32 | `A1_MAX_TURNS`: 1-64 |
| Admitted invocation attempts per session | 64 | Twice `A1_MAX_TURNS`; failed admitted turns consume attempts |
| Concurrent chat requests | 8 | `A1_MAX_CONCURRENT_REQUESTS`: 1-16; includes waiting same-session callers |
| Session idle timeout | 1,800 seconds | `A1_SESSION_IDLE_SECONDS`: 60-86,400; an idle session is forgotten when the next request is admitted |

For example, explicit tools=3 and model calls=3 fails configuration validation
because no model call would remain for synthesis. There is no per-minute or daily
application rate quota and no currency-spend cap; a Cloud Run deployment needs a
request timeout of at least the turn deadline. Upstream account quotas, available credit, context capacity, and service
availability are external constraints; this change does not alter them.

## Fixed production boundaries

| Boundary | Current behavior |
| --- | --- |
| Tavily per call | Query 1-400 characters; `max_results` 1-3 (default 3); basic search; images/raw content disabled |
| Tavily result fields | URL up to 2,048 characters; title up to 300; content excerpt up to 1,200 |
| Weather per request | No count limit; each forecast must use coordinates returned by a successful geocode in an earlier model round of the same turn |
| Weather input/output | Public-place name 2-100 characters; geocode count 1-5 (default 3); forecast 1-7 days (default 3); allowlisted fields/units and finite coordinates; a lookup with no matching place is an empty successful result (ADR 0023) |
| MCP tool execution / discovery | 20 seconds each; HTTP connection and MCP initialization bounds also apply (10 seconds) |
| Request body reading | Separate 10-second timeout |
| HTTP input | Query 1-4,096 characters; body up to 32,768 bytes; exactly `query` and `session_id` |
| Session identifier | 1-128 characters matching `[A-Za-z0-9][A-Za-z0-9._-]{0,127}` |
| Final answer | No limit by default; with an explicit output budget, up to `max(12000, 8 * A1_MAX_OUTPUT_TOKENS)` characters including any truncation notice |
| Tool arguments / result | Arguments up to 8,192 serialized bytes; result envelope text up to 65,536 bytes; accepted result up to 12,000 characters |
| Automatic OpenAI transport retries | Zero; the model may choose another tool call before the deadline |
| Explicit quotation correction | At most one synthesis correction for a recognized word-range request after successful Tavily; cannot invoke tools; only a verifiable text answer replaces the draft, and any other outcome returns the draft with an unverified-quotation notice (ADR 0022, 0023) |
| Streaming and soft deadline | The model timeout bounds inactivity between streamed chunks; text still streaming at the turn deadline minus min(5 s, 10 percent) is returned with a notice that the answer reached the output or time limit; a tool call at that point returns HTTP 504 |
| Session history | After each successful turn, earlier turns' tool calls and results are removed from the checkpoint; questions, answers, and the latest turn's transcript stay. After every invocation the session keeps only its latest checkpoint (ADR 0023) |
| MCP startup and health | Three discovery attempts per server at startup. A local server that still fails stops startup; a Tavily failure starts the service with `tavily_search` returning `integration_unavailable`. `/health` reports `degraded` whenever an integration is unavailable, including Tavily after three consecutive transport failures, but returns 503 only for a failed local stdio child (ADR 0023) |
| Tool concurrency | Provider requests `parallel_tool_calls=False`; returned calls are executed serially |
| File access | Only enumerated bundled note basenames from the read-only snapshot; no arbitrary path or write tool |

Sessions are held in a single process with no durable store. A session with no
request for `A1_SESSION_IDLE_SECONDS` (30 minutes by default) is removed, with its
LangGraph thread, when the next request is admitted; a session with a request in
progress is never removed. Its ID then starts a new conversation (ADR 0023).
Restart clears session memory and admission counts. A new session ID starts a new
conversation while capacity remains; it does not recover old history. Session IDs
are routing keys, not authentication. Same-session requests serialize. A response
can fail with `request_timeout`, `session_full`, explicitly configured `tool_call_limit` or `model_call_limit`,
`session_attempt_limit`, or capacity errors even without
a Tavily-specific cap. The quotation guard checks explicit caller-provided word
ranges and verbatim current-turn source text, ignoring only Markdown backtick and
asterisk delimiters (ADR 0019); unsupported phrasing remains best effort. A failed
or unusable correction returns the draft, and no remaining explicit model-call budget
returns the answer, each with an unverified-quotation notice (ADR 0022, 0023). See
[ADR 0017](../planning/decisions/0017-bounded-quotation-correction.md) for the exact
recognized grammar. This application-level correction is distinct from SDK retries.

Schemas, allowed endpoints, credential-pattern checks, and weather provenance
remain enforced. The gateway additionally bounds discovery inventory to 64 tools,
schemas to 65,536 bytes, and bundled notes to 32 files / 131,072 total bytes with
32,768 bytes per file. These are data/access guards, not search frequency quotas.

## Evaluation and historical evidence

Explicit M1/M3/M4/M5 probes retain their documented cost budgets and exact expected
tool paths. In particular, M4's observing gateway allows one transport call per
capability for its four-case experiment. That observer is absent from production.
Do not interpret a probe's one-search allowance as an application rule.

Historical ADR 0011, prompts, events, evidence JSON, hashes, and actual call counts
describe the earlier implementation and remain unchanged. ADR 0015 supersedes only
the production Tavily count policy. Current README, integration plan, test plan,
requirements, agent instructions, and application/test docs describe the new rule.
Tests use deterministic model/gateway doubles for repeated search; they do not
claim that every real research query finishes before the turn deadline.

Sources: [settings](../app/settings.py), [agent](../app/agent.py),
[HTTP validation](../app/api.py), [provider](../app/provider.py), and
[MCP gateway](../app/mcp_gateway.py).
