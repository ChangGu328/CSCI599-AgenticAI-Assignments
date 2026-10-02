# M5 Native Failure Handling and Safety

Status: historical M5 local acceptance complete for its recorded source. The eight targeted
real-protocol fault tests, current-runtime development and fresh held-out behavior,
and complete native TCP acceptance passed. Local regression passed 380 tests and
143 subtests. Assignment-only reproduction also passed. See the
[completion report](../planning/evidence/m5-completion-20260930.json),
[ADR 0014](../planning/decisions/0014-m5-native-safety-acceptance.md),
[requirements](../planning/REQUIREMENTS.md), and
[test plan](../planning/TEST_PLAN.md).

## Post-M5 search policy

[ADR 0015](../planning/decisions/0015-tavily-shared-call-budget.md) removes the
Tavily-specific count cap. [ADR 0020](../planning/decisions/0020-remove-output-and-call-budgets.md)
later removed all production call budgets; the turn deadline now bounds each turn.
The [runtime-limit inventory](runtime-limits.md) lists all remaining call,
conversation, time, and content constraints. Historical M5 results below verify
their recorded source revision. The [correction report](../planning/evidence/tavily-policy-verification-20260930.json)
records 385 passing offline tests, passing 4/4 live development cases, and 3/4 fresh
held-out cases. The weather answer omitted the city name required by the grader. This historical
failure is superseded by the [acceptance repair](../planning/evidence/answer-repair-verification-20260930.json):
455 offline tests/143 subtests and final live development, exposed regression, and
fresh held-out suites passed. The new quotation guard permits one correction within
existing budgets, prevents correction tool execution, and excludes invalid drafts
from checkpoints; [ADR 0017](../planning/decisions/0017-bounded-quotation-correction.md)
defines its limited grammar. PR #10 remains closed without merge; the later
owner-authorized delivery is tracked in [PR #11](https://github.com/ChangGu328/CSCI599-AgenticAI-Assignments/pull/11).
This renewal is ASGI/provider behavior evidence, not a new TCP or cloud run.

## Enforced weather boundaries

The agent permits a forecast only when its exact latitude/longitude pair appeared
in a successful geocoding result from an earlier model round of the current turn.
The model must first observe the result. A lookup and forecast emitted together
in one round cannot establish that dependency. Failed, empty, malformed, changed,
previous-turn, and cross-session candidates cannot authorize forecast transport.
A denied attempt consumes the normal attempt budget and becomes an error-status
tool message with `invalid_weather_dependency`; the model can explain the failure.
This validates provenance, not the accuracy of an upstream weather service.

Before geocoding, the gateway normalizes a location name and checks a conservative
2-100-character public-place shape. Common international letters and combining
marks, spaces, and selected punctuation are permitted. Digits, control characters,
URL/contact forms, recognized address/private-location phrases, and recognizable
credential patterns are rejected before MCP transport. This may reject legitimate
place names. It is not a complete personal-data detector or proof that a name
denotes a public location. Use city/region/country names, never private addresses.

The existing gateway still enforces public and discovered schemas, finite coordinate
bounds, fixed upstream endpoints and weather fields, and reconstructed bounded output.
Unapproved upstream tools and endpoint overrides cannot be selected. Filesystem
access remains restricted to the enumerated bundled Markdown note snapshot; write
tools, traversal, and project/home-directory access are outside the exposed policy.

## Untrusted content and evidence privacy

Tool output remains reference data. Adversarial tests deliberately make a scripted
model follow malicious note instructions and verify that file, tool-inventory, and
coordinate restrictions still deny the attempted access. These tests establish
application boundary behavior; they do not demonstrate immunity of a real language
model to every prompt injection. General answer quality still needs real-model
evaluations, and an allowed public search can still reveal text the model sends.

Runtime logs retain request/instance identifiers, salted session tags, model/tool
counts, usage where known, status/error categories, timings, and result lengths.
They omit conversation text, raw session IDs, arguments, coordinates, tool content,
and model reasoning. Recognized credential-like tool/query content is rejected;
metadata-only logging does not claim to sanitize arbitrary free-text logs.

Telemetry opens files without following final symlinks and validates the opened
descriptor as a regular file with exactly one link before writing or changing its
mode. Current and backup log targets reject FIFOs, directories, symlinks, and
hardlinks. Rotation validates targets again. New/current/rotated logs use mode
0600, with two bounded backups; an unrelated aliased file is not modified.
These controls are local file robustness, not an operating-system sandbox against
a hostile process running as the same user. MCP children remain ordinary local
processes with restricted application capabilities and sanitized environments.

## Fault handling and recovery

[The dedicated fixture](../tests/fixtures/mcp_fault_server.py) is a test-only stdio
JSON-RPC peer. The installed MCP client and adapter perform real negotiation,
`tools/list`, and `tools/call`; no production adapter result is fabricated.
[The integration tests](../tests/test_m5_faults.py) exercise this path through the
production gateway and FastAPI lifespan using a deterministic model double.
The fixture is not one of the three production MCP integrations.

| Injected condition | Implemented outcome | Verified recovery boundary |
| --- | --- | --- |
| Exit before initialization | Bounded discovery failure | Owned child is gone; no serving instance was established |
| Exit during a tool call | `transport_error` | Service remains usable for a no-tool request; `/health` reports the integration unavailable (HTTP 503, ADR 0021) so a liveness probe can restart it |
| Valid MCP `isError: true` | `server_tool_error` | Error-status tool message and a subsequent healthy lookup |
| Invalid JSON payload, schema-invalid envelope, or excessive nesting | `invalid_tool_response` | Sanitized error and a subsequent healthy lookup |
| Tool does not answer | `tool_timeout` | Next lookup succeeds on the surviving fixture connection |
| Whole-request deadline expires during MCP work | HTTP 504 `request_timeout` | Failed turn is excluded from successful history; same session can perform another lookup |

Detailed upstream diagnostics never enter the model-visible failure text or saved
telemetry. A handled tool failure can produce HTTP 200 with an explanation because
the conversational turn completed; request-level failures produce controlled HTTP
errors. Tests verify error status and metadata independently of that final prose.
The offline double's explanation is not evidence that the real model always
describes every future service failure correctly. The application does not
automatically reconnect a terminated MCP child. Since ADR 0021, `/health` reports
the failed integration with HTTP 503 so a liveness probe can restart the instance.
ADR 0023 limits that 503 to local stdio children: an unavailable remote Tavily is
reported as `degraded` with HTTP 200, because a restart cannot repair it.
Locally, restart the service yourself. A restart also clears instance-lifetime
session memory.

## Repeatable native verification

Run commands from the assignment directory after the pinned Python/Node and locked
dependencies are installed. Ordinary pytest and CI must not call OpenAI, Tavily
search, or the weather API. Record important runs with the workflow utility:

```sh
python3 scripts/workflow.py run --label m5-fault-security -- uv run --frozen pytest -q tests/test_m5_faults.py tests/test_m5_security.py tests/test_mcp_gateway.py
```

The new [M5 verifier](../scripts/verify_m5.py) requires an explicit mode and a fresh
dated output path. Offline mode validates public fixtures and execution controls;
it starts neither MCP nor provider clients. These reproduction commands deliberately
use new labels; the executed acceptance reports are linked below:

```sh
uv run --frozen python -m scripts.verify_m5 --offline \
  --output planning/evidence/m5-native-offline-newrun-20260930.json
uv run --frozen python -m scripts.verify_m5 --online \
  --output planning/evidence/m5-native-online-newrun-20260930.json
```

Choose a new label/date for each invocation. Existing reports are never overwritten.
Online mode requires the private OpenAI/Tavily configuration and pinned Node runtime.
It launches the actual `main.py` service in all-server mode on loopback TCP, checks
seven invalid requests before model work, and permits ten valid chats covering
no-tool reasoning, Filesystem, Tavily, dependent weather, interleaved A/B storage
and recall, fresh-session isolation, and actual previous-question recall.
The report correlates distinct requests to one instance and verifies graceful
shutdown and owned-process cleanup. Acceptance requires all 22 named checks, 17
request correlations, ten ordered case rows, exact expected tool paths, and
consistent usage within the configured bounds. Invalid-request metadata must show
zero model/tool usage before valid chats begin. Public markers and raw answers
exist only transiently during grading.

The native suite permits four model calls and three tool attempts per chat,
512 output tokens per model call, a 90-second request deadline, and a 900-second
supervisor. No automatic retry occurs. Its upper bound is 40 model calls and
20,480 configured output tokens; actual input/output usage comes from metadata,
and a failed provider/supervisor can leave usage unknown. Detailed source grounding
is verified separately by the renewed M4 evaluator, whose production ASGI path
does not test a TCP listener.

## Executed acceptance and corrective work

The [first native run](../planning/evidence/m5-native-online-local-20260930.json)
stopped at its fourth valid chat: geocoding and forecast calls succeeded, but the
weather answer content check failed. Raw answers were not saved, so the exact
missing date/unit/source component is unknown. Review independently identified
that the question asked for a date while the checker required ISO formatting.
The [recorded correction](../planning/evidence/m5-native-contract-correction-20260930.json)
made the local YYYY-MM-DD requirement explicit and added three diagnostic booleans.
It did not change production code or weaken the existing grader.

The [new complete native run](../planning/evidence/m5-native-online-followup-20260930.json)
passed all 22 checks: seven invalid requests, ten valid chats, all three real MCP
servers, interleaved marker recall, fresh-session isolation, previous-question
recall, usage correlation, graceful shutdown, and supervisor cleanup. It used 14
model calls, 12,267 input tokens, 433 output tokens, and four tool calls.
The preserved failed attempt used eight calls, 7,519 input tokens, 313 output tokens,
and four tool calls; its known usage remains included in totals.

The [renewed M4 development run](../planning/evidence/m4-behavior-m5-development-20260930.json)
passed all four grounded cases on the changed runtime. A
[new freeze](../planning/evidence/m4-runtime-freeze-m5-20260930.json) then preceded
[independent authoring](../planning/evidence/m5-heldout-authoring-20260930.json).
The [fresh held-out suite](../planning/evidence/m4-behavior-m5-heldout-20260930.json)
passed all four cases on its first execution, including official Git ignored-file
documentation and Auckland weather. The old published suite remains unchanged in
[history](../evaluation/history/m4-heldout-20260930.json). Fresh tasks known after
execution become regression data; these small samples are not a general accuracy estimate.

Across these four M5 runs, actual usage was 38 model calls, 35,167 input tokens,
1,279 output tokens, and 16 tool calls: four each to Filesystem, Tavily, geocoding,
and forecast. These counts are separate from historical M1-M4 usage and are not
a measured currency invoice. No automatic paid retries occurred.

The current full checkout passed 380 tests and 143 subtests, lint, formatting of
87 Python files, and strict typing of 17 sources. Locked Python and Node dependency
audits reported no known vulnerabilities. The
[scanner exception review](../planning/evidence/m5-scanner-review-20260930.json)
preserves the public-checksum classification and four exception-scope controls;
final staged/history/export scans and exact-head CI remain delivery checks.

The [initial standalone attempt](../planning/evidence/m5-standalone-20260930.json)
stopped at locked Python installation. Its failed report is preserved; it does not
establish application reproduction. A separate follow-up explicitly bootstraps
the pinned Python in a fresh temporary location before reinstalling both locks.
That [follow-up](../planning/evidence/m5-standalone-followup-20260930.json) passed
all eleven steps: 379 tests, 143 subtests, one expected parent-mirror skip,
foundation, lint, formatting, strict typing, genuine local MCP discovery, both
offline M4 contracts/freeze checks, and the offline M5 contract. The copy excluded
parent files, Git metadata, `.env`, installed dependencies, and raw artifacts;
its isolated environment omitted provider credentials. Bootstrap and dependency
downloads used the network; application checks made no paid or weather API calls.

Runtime changes require a new applicable freeze; documentation-only changes do
not justify repeating successful paid probes. Container verification belongs to
M5C after M5 passes; GCP setup/deployment remains M6, and the release archive and
owner-authored process narrative remain M7.
