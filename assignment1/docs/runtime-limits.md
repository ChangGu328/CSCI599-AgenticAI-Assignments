# Runtime Call and Conversation Limits

The Tavily-specific one-search-per-turn counter was removed by
[ADR 0015](../planning/decisions/0015-tavily-shared-call-budget.md). A model may
choose another Tavily search in the same `/chat` request. There is no additional
Tavily count ceiling, but every search consumes the shared tool/model/time budgets.
The default allows up to three searches if no other tool consumes that budget.
Reaching a shared budget can still fail the request; no graceful final-synthesis
fallback on budget exhaustion is implemented. Failed turns do not commit partial
transcripts to successful conversation history.

## Long answers and the output budget

[ADR 0018](../planning/decisions/0018-output-budget-and-labeled-truncation.md) raised the
default output budget from 512 to 2048 tokens per model call. When the provider stops a
text-only answer solely at that budget, the service returns HTTP 200 with the partial
text followed by a fixed notice that the answer reached the configured output limit.
The labeled answer is saved like any successful turn, so the user can ask the agent to
continue, and runtime metadata records `output_truncated`. Other incomplete responses,
including any tool call, empty text, or another stop reason, still return HTTP 502
`incomplete_model_response`; a cut-off tool call is never executed. A local `.env` or
deployment value for `A1_MAX_OUTPUT_TOKENS` overrides the default.

## Configurable runtime budgets

Named environment variables override the assignment-local ignored `.env`, which
overrides defaults. Settings are read at startup, so restart the service yourself
after changing code or settings. Do not publish credential values. Defaults below
are code defaults, not a claim about an already-running process's environment.

| Boundary | Default | Accepted configuration |
| --- | --- | --- |
| All tool attempts per request, combined | 3 | `A1_MAX_TOOL_CALLS`: 1-6 |
| Model calls per request | 4 | `A1_MAX_MODEL_CALLS`: 2-7; at least tool limit + 1 |
| Output tokens per model call | 2048 | `A1_MAX_OUTPUT_TOKENS`: 64-2048 |
| Individual model timeout | 45 seconds | `A1_MODEL_TIMEOUT_SECONDS`: 1-60 |
| Whole graph turn, including session-lock wait | 60 seconds | `A1_REQUEST_TIMEOUT_SECONDS`: 1-90; at least model timeout |
| Sessions per process | 128 | `A1_MAX_SESSIONS`: 1-256 |
| Successful turns per session | 32 | `A1_MAX_TURNS`: 1-64 |
| Admitted invocation attempts per session | 64 | Twice `A1_MAX_TURNS`; failed admitted turns consume attempts |
| Concurrent chat requests | 8 | `A1_MAX_CONCURRENT_REQUESTS`: 1-16; includes waiting same-session callers |

For example, tools=6 and model calls=7 increases the shared tool budget; changing
only tools to 6 while leaving model calls at 4 fails configuration validation.
There is no separate per-minute/daily application rate quota or currency-spend
cap. Upstream account quotas, available credit, context capacity, and service
availability are external constraints; this change does not alter them.

## Fixed production boundaries

| Boundary | Current behavior |
| --- | --- |
| Tavily per call | Query 1-400 characters; `max_results` 1-3 (default 3); basic search; images/raw content disabled |
| Tavily result fields | URL up to 2,048 characters; title up to 300; content excerpt up to 1,200 |
| Weather per request | At most one geocode and one forecast; successful geocode coordinates must be observed in an earlier model round |
| Weather input/output | Public-place name 2-100 characters; geocode count 1-5 (default 3); forecast 1-7 days (default 3); allowlisted fields/units and finite coordinates |
| MCP tool execution / discovery | 20 seconds each; HTTP connection and MCP initialization bounds also apply (10 seconds) |
| Request body reading | Separate 10-second timeout |
| HTTP input | Query 1-4,096 characters; body up to 32,768 bytes; exactly `query` and `session_id` |
| Session identifier | 1-128 characters matching `[A-Za-z0-9][A-Za-z0-9._-]{0,127}` |
| Final answer | Up to `max(12000, 8 * A1_MAX_OUTPUT_TOKENS)` characters, 16,384 at the default; includes any truncation notice |
| Tool arguments / result | Arguments up to 8,192 serialized bytes; result envelope text up to 65,536 bytes; accepted result up to 12,000 characters |
| Automatic OpenAI transport retries | Zero; the model may choose another tool call within the shared budget |
| Explicit quotation correction | At most one synthesis correction for a recognized word-range request after successful Tavily; consumes the existing model/deadline budgets and cannot invoke tools |
| Tool concurrency | Provider requests `parallel_tool_calls=False`; returned calls are executed serially |
| File access | Only enumerated bundled note basenames from the read-only snapshot; no arbitrary path or write tool |

Sessions are held in a single process with no automatic eviction or durable store.
Restart clears session memory and admission counts. A new session ID starts a new
conversation while capacity remains; it does not recover old history. Session IDs
are routing keys, not authentication. Same-session requests serialize. A response
can fail with `tool_call_limit`, `model_call_limit`, `request_timeout`, `session_full`,
`session_attempt_limit`, `answer_constraint_failed`, or capacity errors even without
a Tavily-specific cap. The quotation guard checks explicit caller-provided word
ranges and verbatim current-turn source text; unsupported phrasing remains best
effort. Failure or lack of correction budget returns HTTP 502. See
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
claim that every real research query finishes within the shared budgets.

Sources: [settings](../app/settings.py), [agent](../app/agent.py),
[HTTP validation](../app/api.py), [provider](../app/provider.py), and
[MCP gateway](../app/mcp_gateway.py).
