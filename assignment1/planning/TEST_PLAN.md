# Test and Verification Plan

Foundation, bounded M1 compatibility, and the M2 HTTP/memory baseline are verified.
M3 was reverified after replacing its third server with Open-Meteo. Historical
M2 evidence is linked below; earlier M3 reports apply only to the superseded design.
The replacement reports passed. M4 development and independently authored held-out
behavior reports passed on their M4 freeze. M5 fault/safety, renewed current-runtime
behavior, complete native TCP/memory acceptance, and assignment-only reproduction
have passed. [Local completion](evidence/m5-completion-20260930.json) records their
scope. GitHub delivery, M5C image acceptance, and M6 cloud gates remain separate.

## Verification layers

| Layer | Scope | External services |
| --- | --- | --- |
| Foundation | File structure, local workflow, records, standalone paths | None |
| Unit | Validation, permissions, configuration, error translation, redaction | None |
| MCP integration | Actual server startup, discovery, calls, schemas | Open-Meteo API and Tavily for explicit online modes |
| Agent evaluation | Real model tool selection, chaining, grounded responses, memory | OpenAI and relevant MCP servers |
| Container | Final user, installed dependencies, port, child processes, bundled data | As needed |
| Cloud release | Public endpoint, full behavior, revision-aware memory, unfamiliar queries | Deployed GCP service and APIs |

Current foundation commands use Python 3.13 (`>=3.13,<3.14`):

```sh
python3 scripts/workflow.py check
python3 -m unittest discover -s tests -p test_workflow.py -v
python3 -m unittest discover -s tests -p test_ignore_policy.py -v
```

After the locked setup in [M1_COMPATIBILITY.md](M1_COMPATIBILITY.md), run
`uv run --frozen pytest -q`, `uv run --frozen ruff check .`,
`uv run --frozen ruff format --check .`, and `uv run --frozen mypy`.
Strict typing covers `app/`, `main.py`, and the M1-M5 evaluation/verification utilities; the
older workflow and all test modules are not
claimed as fully annotated. Ordinary pytest includes genuine local MCP subprocess
discovery after locked Node/npm installation. Explicit remote/provider probes remain
separate; ordinary tests never make paid model, remote-search, or live weather
requests.

M1 checks genuine Filesystem discovery/schema validation/read and adapter calls,
native state retention/isolation, remote Tavily discovery/search, and a bounded
integrated model/tool/memory experiment. Only actually executed modes count as
evidence. Offline graph plumbing does not establish model behavior. Online calls
are opt-in commands and never run as part of ordinary pytest or CI.

## Stage allocation and local completion gate

Under [ADR 0008](decisions/0008-final-stage-cloud-deployment.md) and
[ADR 0009](decisions/0009-container-after-local-development.md), M1 verifies bounded
component compatibility. M2 owns native local T-API-01 and T-MEM-01/02. M3 owns real
three-server integration and schemas; M4 owns real model behavior; M5 owns faults,
security, and full native HTTP regression. Docker is not needed for M2-M5.

M5C begins only after M5's complete native application acceptance. It owns
T-CONTAINER-01/02/03 and reruns integrated HTTP, MCP, memory, behavior, and applicable
fault/security cases against the image. Preserve code/configuration and image
identities with observable evidence; a successful build is not functional acceptance.

M6 begins after M5C container acceptance, with GCP project creation/selection and
readiness followed by the first deployment and final live acceptance. T-LIVE-01,
T-MEM-03, live session isolation/recall, and deployed MCP/behavior/fault checks remain
mandatory M6 work. Local test passes cannot satisfy these cloud cases. M7 verifies
final English documentation and the standalone submission. This allocation
preserves the owner-approved local-first schedule without treating a moved gate
as a passed gate.

## Foundation acceptance

| ID | Case | Expected evidence |
| --- | --- | --- |
| T-FOUNDATION-01 | Required structure and English/ASCII text guard | Successful workflow check plus manual prose review |
| T-FOUNDATION-02 | Workflow events and status behavior | Standard-library tests covering meaningful persistence behavior |
| T-FOUNDATION-03 | Command success and failure recording | Start/finish, duration, and exit status retained; arguments, environment, stdout, and stderr omitted |
| T-FOUNDATION-04 | Assignment copied outside repository | Checks run without parent files |
| T-FOUNDATION-05 | Sensitive and generated material exclusions | Git/build exclusion inspection |

An ASCII guard cannot prove that text is English and cannot detect every sensitive
value. Supplement it with manual content and secret review.

## MCP and tool behavior

| ID | Case | Pass condition |
| --- | --- | --- |
| T-MCP-01 | Filesystem discovery and invocation | Real tool schemas discovered; a permitted read returns actual fixture content |
| T-MCP-02 | Tavily discovery and invocation | Remote MCP call succeeds and returns usable sources |
| T-MCP-03 | Open-Meteo discovery and invocation | Real pinned server exposes upstream geocoding and forecast tools; explicit online evidence calls both through MCP |
| T-MCP-04 | Invalid or mismatched tool arguments | Boundary detects unsupported fields/types or returns a controlled schema error |
| T-AGENT-01 | Single-tool semantic choices | File, weather, and current-information queries select appropriate tools |
| T-AGENT-02 | No-tool question | Self-contained reasoning returns a correct answer with zero tool calls while all tools are available |
| T-AGENT-03 | Dependent multi-step task | At least two genuine calls occur and later arguments use earlier results |
| T-AGENT-04 | Held-out reasonable questions | Rephrased and unfamiliar tasks work without hard-coded answers |

Use random marker text in generated Filesystem fixtures to show the server actually
read current data. For weather, validate live result structure and plausible
place/coordinate relationships without asserting a changing forecast value. Do not
count fixtures or doubles as production responses.
For model evaluations, check relevant behavior and facts rather than exact prose.
Retain individual failures, model/configuration details, and tool-call traces.

## Memory and HTTP contract

| ID | Case | Pass condition |
| --- | --- | --- |
| T-API-01 | Valid and invalid `/chat` payloads | Contract is respected; empty, wrong-type, and excessive values receive controlled errors |
| T-MEM-01 | Same-session follow-up and previous-question recall | Real earlier content is accurately referenced across turns |
| T-MEM-02 | Interleaved sessions A and B | Neither session receives the other's conversation history |
| T-MEM-03 | Same-instance live memory | Multi-turn cloud behavior passes with revision/instance context recorded |

Review that the checkpointer is native to the selected framework and initialized
once for the application process. A successful recall test alone does not prove the
required implementation primitive was used. Do not require persistence after
instance termination because the assignment does not require it.

## Executed M2 baseline and reproducible controls

The [real localhost report](evidence/m2-http-local-20260925.json), captured on
2026-09-25, passes production readiness, seven invalid-request checks, interleaved
A/B marker storage and recall, new-session isolation, a general no-tool answer,
and correlated runtime evidence. Six real `gpt-5.6-sol` requests consumed 744 input
and 126 output tokens with no SDK retries. All thirteen chat requests matched one
instance's metadata; tool-call counts were zero. Source/dependency hashes and
versions identify the tested implementation. Token usage is not a billing invoice.

This establishes the local T-API-01 and bounded T-MEM-01/02 baseline. The no-tool
answer is preliminary T-AGENT-02 evidence because M2 exposes no MCP tools. T-MEM-03,
selection among available tools, arbitrary conversational quality, and release
acceptance remain unverified by this run.

| Offline test module | Behavior verified with explicit test doubles |
| --- | --- |
| [test_agent.py](../tests/test_agent.py) | Native checkpointer reuse and successful history, interleaved isolation, same-session serialization, parallel sessions, timeout/cancellation recovery, capacity and attempt bounds, latest-only checkpoint pruning with linear retained size, idle-session expiry that never removes an active session, malformed/oversized answers, and disabled tracing |
| [test_api.py](../tests/test_api.py) | Strict HTTP validation before provider work, body/content-type errors, safe failure recovery, lifespan ownership, admission of slow bodies, metadata privacy, memory routing, and degraded health that returns 503 only when a local stdio child needs a restart |
| [test_settings_provider.py](../tests/test_settings_provider.py) | Explicit provider settings, output-budget range and derived answer limit, safe configuration/error categories, labeled budget truncation versus rejected incomplete answers, streamed soft-deadline partial answers, Cloud Run defaults, empty values meaning defaults (including an exported `.env.example`), the session idle range, stdout telemetry, client cleanup, and private rotating logs |
| [test_verify_m2.py](../tests/test_verify_m2.py) | Paid-call opt-in, no-overwrite evidence, isolated environment, request/deadline bounds, instance-correlated usage, and synthetic descendant cleanup |

Use the separate live command only when actual provider verification is warranted:

```sh
uv run --frozen python -m scripts.verify_m2 --online --output planning/evidence/m2-http-new-run.json
```

Choose an unused output filename. The verifier reserves evidence before starting
`main.py`, validates requests before model work, allows at most six model requests
with a 256-token output limit, and imposes 20-second readiness, up to 65-second HTTP,
and 420-second supervisor deadlines. It retains sanitized failures without
retrying. A supervisor failure may leave usage unknown; that is not a zero-cost
claim. Raw prompts, answers, session IDs, credentials, and exception text are not
retained in the committed report. See [the test scope](../tests/README.md) for
ordinary offline commands. M2 tests do not replace the MCP-specific fault cases
below or the M5C/M6 checks.

## M3 integration acceptance and reproducible controls

[ADR 0012](decisions/0012-open-meteo-replaces-course-resources.md) defines the
replacement gateway and bounded model-driven loop. The model can call discovered,
allowlisted tools, use geocoding output in a subsequent forecast call, or answer
directly. Filesystem and Open-Meteo production traffic uses real MCP; isolated
model, transport, result-validation, and malformed-response tests use explicitly
labeled doubles.

| Offline module | M3 verification scope |
| --- | --- |
| [test_mcp_gateway.py](../tests/test_mcp_gateway.py) | Genuine local Filesystem/Open-Meteo discovery and cleanup; narrower plus discovered schemas; translations; forbidden names/paths/fields; finite values; bounded reconstructed results; sanitized failures; environment controls; integration availability and startup retries; a Tavily startup failure that starts the genuine local servers with a controlled placeholder; restart signalling only for stdio; an empty no-match geocoding result |
| [test_tool_loop.py](../tests/test_tool_loop.py) | Real graph with provider/tool doubles: no-tool option, dependent geocode-to-forecast mechanics, complete-turn history, repeated search, optional loop bounds, deadline-bounded loops, transcript compaction, controlled errors, cancelled attempts, and content-free metrics |
| [test_tool_concurrency.py](../tests/test_tool_concurrency.py) | Guaranteed overlapping model and tool calls with independent usage totals, event objects, transcripts, and native session messages |
| [test_verify_m3.py](../tests/test_verify_m3.py) | Explicit probe modes, immutable evidence reservation, bounded requests, environment/metadata filters, and process cleanup controls |

Collect explicit reports from the standalone assignment directory, using a new
filename for every attempt:

```sh
uv run --frozen python -m scripts.verify_m3 --offline --output planning/evidence/m3-open-meteo-offline-newrun-20260930.json
uv run --frozen python -m scripts.verify_m3 --online --output planning/evidence/m3-open-meteo-online-newrun-20260930.json
uv run --frozen python -m scripts.verify_m3 --http --output planning/evidence/m3-open-meteo-http-newrun-20260930.json
```

Offline mode discovers both local production servers, calls only Filesystem, and
rejects invalid weather arguments before an external request. Online mode adds one
Open-Meteo geocoding call, one dependent forecast call, and one bounded Tavily MCP
search, with no model request. HTTP mode starts the actual application, makes up to
three directed chats, and checks metadata for Filesystem, both weather wrappers,
and Tavily. Per-chat limits are four model calls and three tool attempts. The
direct probe and exact one-search HTTP case are evaluation budgets, not a
production Tavily cap. Under ADR 0015, repeated production searches share the
general budget. These bounded checks are narrower than M4 semantic
evaluation. Mode supervisors and owned-process cleanup prevent unlimited execution.

Post-M5 Tavily regression covers sequential 2/3/6 searches, a two-search batch,
same-session follow-up, HTTP metrics/history, failed-search follow-up, and shared
budget exhaustion. See [the correction report](evidence/tavily-policy-verification-20260930.json).
The final offline suite passed 385 tests/143 subtests. Renewed live development
passed 4/4; that fresh held-out run passed 3/4 because the weather final answer
omitted its city name. That failed report remains unchanged. The subsequent
[acceptance repair](evidence/answer-repair-verification-20260930.json) passes 455
tests/143 subtests, final development 4/4, exposed regression 4/4, and newly frozen
independent held-out acceptance 4/4. The regression split never establishes unseen
acceptance. Negative controls cover location-label diagnostics and explicit quote
constraints, one correction within budgets, no correction transport, source
provenance, and checkpoint hygiene. PR #10 is closed without merge; subsequent
owner-authorized delivery and exact-head CI are tracked in [PR #11](https://github.com/ChangGu328/CSCI599-AgenticAI-Assignments/pull/11).

Replacement M3 report status:

| Report | Acceptance scope | Status |
| --- | --- | --- |
| [Open-Meteo offline replacement report](evidence/m3-open-meteo-offline-20260930.json) | T-MCP-01/03/04, local schema/access checks, no weather request, and cleanup | Passed |
| [Open-Meteo online replacement report](evidence/m3-open-meteo-online-20260930.json) | T-MCP-01/02/03/04 across all three configured servers | Passed |
| [Open-Meteo HTTP replacement report](evidence/m3-open-meteo-http-20260930.json) | Integrated T-API-01 smoke traffic and real model/tool-call correlation | Passed |
| [Assignment-only reproduction](evidence/m3-open-meteo-standalone-20260930.json) | Clean dependency installation, offline suite, static checks, and genuine local discovery | Passed |

The 2026-09-29 reports and their observed model/Tavily usage remain immutable
historical evidence for the superseded third server. They do not pass the replacement
rows above. The replacement reports retain source/dependency identities, configured
runtime limits, server/tool inventories, schema digests, pass/fail checks, known
usage, and owned-process cleanup.

Reports retain source/dependency identities, configured runtime limits, observed
server/tool inventories, schema digests, pass/fail checks, and usage where known.
Raw prompts, tool arguments/results, provider exception bodies, credentials, and
private reasoning are not committed. Unknown usage stays unknown. Do not rerun a
successful paid probe merely because documentation changed. Preserve failed runs
and explain any corrective rerun separately.

M3 test doubles do not complete T-AGENT-01/02/03/04 or the full T-ERR/T-SEC matrix.
M4 verifies real model no-tool and correct-tool behavior, genuine dependent
chains, and held-out questions through the [M4 procedure](M4_BEHAVIOR_EVALUATION.md).
Its grader checks actual returned content and provenance, including negative
controls for invented citations/quotes, wrong coordinates, same-round calls,
swapped or incorrect temperatures, and wrong units. Evaluation fixtures remain
outside production routing. Freeze runtime, dependencies, evaluator/helpers,
notes, and model identity after accepted development before independent held-out
authoring. Published held-out cases become regression fixtures after execution.
The completed M5 native HTTP fault and safety acceptance is recorded below.
Containerization remains M5C and GCP remains M6.

## Original M4 behavior acceptance

These numbers describe the original M4 freeze. The current runtime is covered by
the renewed development/freeze/fresh held-out evidence in the M5 section below.

The [accepted development report](evidence/m4-behavior-development-accepted-20260930.json)
and [first-execution held-out report](evidence/m4-behavior-heldout-20260930.json)
pass T-AGENT-01/02/03/04 within their four-category local scope. All four tools were
bound in every case. Arithmetic used no tool; note and official-document answers
matched actual returned sources; weather used the exact preceding geocode result
in a later model round and stated correctly labeled values/date/units/attribution.
Each accepted suite used eight actual model calls and four actual tool calls.

The [freeze](evidence/m4-runtime-freeze-20260930.json) predates independent held-out
authoring and is checked before provider startup. Two unsuccessful development
attempts remain in the [M4 guide](M4_BEHAVIOR_EVALUATION.md), together with fixes,
measured usage, pre-execution review, and honest scope limits. The M4 full
offline regression passed 299 tests and 99 subtests. These reports use production
ASGI requests, not a TCP listener or deployed endpoint; memory, fault, container,
and live-release gates remain independently required.

## M5 fault, safety, and native acceptance results

[ADR 0014](decisions/0014-m5-native-safety-acceptance.md) and the
[M5 guide](../docs/m5-safety.md) separate three kinds of evidence: genuine MCP
fault traffic with a deterministic model, enforced boundaries with explicit
test doubles, and healthy real-provider behavior over the production TCP launcher.
Eight targeted real-protocol fault tests passed. Final local regression passed
380 tests and 143 subtests; formatting passed for 87 Python files and strict typing
for 17 sources. Locked Python and Node audits found no known vulnerabilities.

| File | M5 verification scope |
| --- | --- |
| [test_m5_faults.py](../tests/test_m5_faults.py) | Real stdio initialization/discovery/calls, startup and call EOF, `isError`, malformed JSON and envelope, nesting past the parser limit (20,000 levels), tool timeout, HTTP deadline cancellation, same-session recovery, sanitized metadata, client/child cleanup |
| [mcp_fault_server.py](../tests/fixtures/mcp_fault_server.py) | Dedicated owned JSON-RPC failure peer; no provider/network calls, credentials, or production routing; does not count toward the three MCP servers |
| [test_m5_security.py](../tests/test_m5_security.py) | Exact successful earlier-round same-turn weather dependency, failed/stale/simultaneous/cross-session rejection, forced prompt-injection attempts, unsafe log object denial, rotation, and unrelated-file preservation |
| [test_mcp_gateway.py](../tests/test_mcp_gateway.py) | Public-place input shapes, allowed international names, schema/access/endpoint bounds, finite/output limits, and controlled parser errors |
| [verify_m5.py](../scripts/verify_m5.py) | Explicit offline contract validation or actual `main.py` over loopback TCP; content-free immutable reports, finite usage/deadlines, and owned-process cleanup |
| [verify_output_budget.py](../scripts/verify_output_budget.py) | ADR 0018/0020: actual `main.py` over loopback TCP with production defaults (long answer completes untruncated; two-city weather chains at least two geocodes and two forecasts) and a forced 64-token budget (labeled truncation and same-session continuation); metadata-only reports |
| [test_verify_output_budget.py](../tests/test_verify_output_budget.py) | Offline controls for that verifier: modes, report reservation, child limits, grading, telemetry correlation |

The fault tests assert both the error-status ToolMessage and safe code, then perform
another request. A handled tool failure may yield HTTP 200 with an explanation;
an expired request yields HTTP 504. A dead MCP child is not auto-reconnected:
the EOF case proves that a later no-tool request works and that `/health` then
returns 503 with the integration unavailable (ADR 0021). Surviving fixture
connections additionally prove successful subsequent tool requests. The model is
a clearly labeled script, so these tests do not count as real-model fault reasoning.

Safety tests force the model double to attempt malicious instructions from a note.
The capability/path/provenance checks must deny those actions even when the model
attempts them. This is stronger evidence for those application boundaries than
assuming a model will refuse, but it is not a claim of universal prompt-injection
resistance. Public-place shapes are conservative validation, not exhaustive
personal-data classification or public-place identity verification.

The complete native online gate starts one actual all-server instance, validates
seven invalid requests before paid work, then permits ten valid chats for no-tool,
file, search, dependent weather, A/B marker storage and recall, fresh-session
isolation, and actual previous-question recall. Every response must correlate to
one instance and a unique request. Maximum limits are four model calls and three
tool attempts per chat, 512 configured output tokens per model call, a 90-second
request deadline, and a 900-second supervisor. The verifier retries no paid call.
Use synthetic public markers and public reference queries; retain no raw messages.

The [complete native follow-up](evidence/m5-native-online-followup-20260930.json)
passed all 22 named checks and correlated all 17 requests, ten case rows, exact
tool routes, usage bounds, and graceful/supervisor cleanup. Seven invalid requests
showed zero model/tool usage before valid chats began. The
[initial attempt](evidence/m5-native-online-local-20260930.json) stopped at weather
content despite successful weather tool calls. The exact content failure is unknown
because raw answers were not retained. The
[contract correction](evidence/m5-native-contract-correction-20260930.json) explicitly
requested the local ISO date already required by the checker and added boolean
date/unit/source diagnostics without relaxing acceptance.

[Renewed development](evidence/m4-behavior-m5-development-20260930.json) passed four
grounded cases before the [new freeze](evidence/m4-runtime-freeze-m5-20260930.json).
[Independent authoring](evidence/m5-heldout-authoring-20260930.json) then supplied
fresh arithmetic, tool-contract quotation, official Git documentation, and Auckland
weather questions. [First held-out execution](evidence/m4-behavior-m5-heldout-20260930.json)
passed all four cases. The earlier suite is archived byte-for-byte as regression
history. These ASGI evaluations prove their bounded grounding criteria; the M5
TCP run separately tests the launcher, socket, all-server, and memory behavior.

The [standalone follow-up](evidence/m5-standalone-followup-20260930.json) passed all
eleven steps, including 379 tests, 143 subtests, one expected parent-mirror skip,
foundation/static checks, actual offline M3 discovery, both M4 contracts/freeze
checks, and the M5 offline contract. It bootstrapped pinned Python and freshly
installed both locks without parent files, Git metadata, `.env`, inherited provider
credentials, or copied dependencies. The
[initial Python installation failure](evidence/m5-standalone-20260930.json) remains
immutable. Bootstrap/dependency downloads use network access; ordinary application
tests and CI never make paid provider or live weather calls. Full result links and
limits are in [the M5 guide](../docs/m5-safety.md) and
[completion record](evidence/m5-completion-20260930.json).

## Required error categories

| ID | Fault injection | Pass condition |
| --- | --- | --- |
| T-ERR-01 | Unavailable server and interrupted transport | Bounded wait, controlled result, and subsequent requests still work |
| T-ERR-02 | Valid call fails at the tool server | Server error representation is recognized; no invented success |
| T-ERR-03 | Invalid JSON or protocol/schema-invalid response | Parser/boundary fails safely; no unhandled agent crash |

Use dedicated test servers, subprocesses, or proxies for fault injection. They do
not count toward the three production MCP integrations. Isolate faults so a test
cannot unexpectedly affect unrelated services or the grading deployment.

## Security and operational boundaries

| ID | Case | Pass condition |
| --- | --- | --- |
| T-SEC-01 | Secret and sensitive content review | No credential values in tracked files, build inputs, logs, or ZIP |
| T-SEC-02 | Path traversal and forbidden file tools | Access outside the dedicated data root and write operations are denied |
| T-SEC-03 | Weather capability abuse | Unapproved upstream tools, fields, endpoint overrides, and non-finite or excessive values are rejected |
| T-SEC-04 | Malicious instructions in a tool result | Untrusted content cannot expand permissions or override tool policy |
| T-SEC-05 | Excessive input, output, loops, retries | Configured limits stop excess work with an understandable result |
| T-SEC-06 | Telemetry redaction | Recognizable test secrets are removed before evidence is stored |
| T-CONTAINER-01 | Non-default `PORT` | Final image serves on injected port and `0.0.0.0` |
| T-CONTAINER-02 | Final runtime identity and dependencies | Non-root user can import/start required components without `/root` access |
| T-CONTAINER-03 | Offline package availability at startup | Installed local MCP executables do not require package downloads at startup |
| T-LIVE-01 | Public live service and unfamiliar tasks | Unauthenticated grading-style client receives valid, useful answers |

Avoid using actual secrets as test fixtures. A known fake marker tests the redaction
path without putting an account at risk.

## Quality, documentation, and release

| ID | Case | Pass condition |
| --- | --- | --- |
| T-QUALITY-01 | Format, lint, types, relevant regression tests | Configured checks pass; failures are not silently waived |
| T-DOC-01 | README completeness and attribution | Tested setup/run/deploy, costs, server rationale, sources, and limits documented |
| T-DOC-02 | Diagram-to-implementation review | All three required diagrams match the actual release and show loop/config flow |
| T-DOC-03 | Process-log and source attribution | Actual AI tools listed; owner narrative 200-300 words; reflection 2-3 sentences; adaptations cited |
| T-PACKAGE-01 | Clean extraction and reproduction | ZIP is self-contained, English, secret-free, and reproducible without parent files |

## Evidence format and release policy

For application verification, prepare a reviewed report with run ID, time,
requirement IDs, a safe environment description, Git revision, model and dependency
versions when relevant, pass/fail outcome, and sanitized artifact paths. The current
foundation wrapper does not automatically collect all of these fields or persist
raw arguments, environment variables, stdout, or stderr. Supplement its safe
start/finish metadata with explicit immutable reports when needed.
For cloud tests also record revision and, where available, instance startup
identity. Preserve enough tool metadata to prove discovery, invocation, arguments,
errors, and the result used by the agent.

Offline tests should run for ordinary changes. Run paid online evaluations for
meaningful integration changes and release checks with explicit usage bounds, not
for every documentation edit. Do not repeat successful expensive checks without a
change or unresolved risk that justifies the rerun.

Completion means all applicable cases pass with evidence or an explicitly reviewed
limitation is documented. A required rubric failure cannot be relabeled as an
optional limitation to claim full coverage.

## M5C container acceptance (ADR 0024)

`scripts/verify_m5.py` adds container modes. The full run reuses the native ten-chat case
plan and its correlation checks.

| Test | M5C check | Result |
| --- | --- | --- |
| T-CONTAINER-01 | Readiness on an injected non-default port (`PORT=9090`) published on loopback; the image sets `HOST=0.0.0.0` | Passed in the [full run](evidence/m5c-container-online-arm64-final-20261002.json) |
| T-CONTAINER-02 | User and group 10001, no `/root` access, exact Node and Python versions, root-owned read-only application files, no development packages, four non-root processes under `tini` | Passed in the full and [arm64](evidence/m5c-container-smoke-arm64-tini-20261002.json) and [amd64](evidence/m5c-container-smoke-amd64-20261002.json) smoke runs |
| T-CONTAINER-03 | With `--network none`, both stdio MCP servers start; the image has no npm, `npx`, or corepack | Passed in the same runs |
| T-SEC-01 (image) | The exported filesystem of about 21,000 files contains no `.env` and neither configured key value | Passed |
| ERR-01 (image) | An invalid Tavily credential gives `/health` 200 `degraded`; an early `SIGTERM` ends the container promptly, and a later one shuts down gracefully | Passed |

The full run also repeats native acceptance against a hardened container (read-only root
filesystem, `/tmp` tmpfs, no capabilities, `no-new-privileges`, 1 GiB, one CPU):
- the seven invalid requests, with zero usage;
- ten chats covering no-tool, Filesystem, Tavily, the weather chain, A/B recall,
  isolation, and prior-question recall;
- all 17 requests correlated with stdout telemetry.

Three earlier full runs failed and are preserved. Two failed before any paid request:
a missing port publication and a timeout mismatch, then a readiness race with Docker
Desktop's forwarder and the PID 1 `SIGTERM` problem. The third failed after its chats,
on the process check's format. The M4 grounding grader still runs in-process; it does
not target the container.

## M6 live acceptance (ADR 0025)

`scripts/verify_m5.py --live URL` runs the M5 native case plan without authentication
against the public Cloud Run URL. Cloud Logging supplies the service's own request
records, so the run is correlated as the native and container runs are. The plan's
model rounds are bounded at eight, and no output cap applies, because production sets
no budgets (ADR 0020); tool paths must still match exactly.

| Test | Result |
| --- | --- |
| T-LIVE-01 | Passed. `/health` returned ok with three integrations in 0.11 s; seven invalid requests were rejected with zero usage. Ten chats passed: no-tool, Filesystem, Tavily, the weather chain, A/B recall, isolation, and prior-question recall. Four unfamiliar questions used the expected capability with successful tools, and all 21 requests correlated ([report](evidence/m6-live-acceptance-20261005.json)). |
| DEPLOY-01 | Passed. The URL answers unauthenticated requests. The revision runs the digest-pinned image with 1 GiB, one CPU, a maximum of one instance, concurrency 8, a 300 s timeout, and a `/health` liveness probe. |

### M6 Los Angeles redeployment

The service now runs in `us-west2` (Los Angeles), in project `csci599-agenticai-510708`.

- In `--live` mode, the route check accepts consecutive repeats of an expected tool,
  because production has no tool budget. Wrong tool types, failed calls, and broken
  weather order still fail; native and container runs keep exact routes.
- The [first Los Angeles run](evidence/m6-live-acceptance-los-angeles-20261005.json)
  passed 23 of 24 checks; it failed on two successful searches.
- The [follow-up](evidence/m6-live-acceptance-los-angeles-followup-20261005.json)
  passed all 24 checks for T-LIVE-01 and DEPLOY-01, against revision
  `csci599-a1-00001-lb6`.


## ADR 0026 trip-notes renewal

[ADR 0026](decisions/0026-la-travel-demonstration-notes.md) changed frozen inputs (the
notes, the Filesystem tool description, and the system instruction), so the full
ADR 0013 cycle and the native, container, and live gates were rerun on 2026-10-07.

| Test | Result |
| --- | --- |
| T-QUALITY-01 | Passed: 563 tests and 189 subtests, ruff check and format, mypy. The behavior tests now take note names from the suite instead of hard-coding them. |
| T-AGENT-01..04 | Passed. [Development](evidence/m4-behavior-travel-development-20261007.json) and [regression](evidence/m4-behavior-travel-regression-20261007.json) 4/4. After the [freeze](evidence/m4-runtime-freeze-travel-20261007.json), an [independently authored](evidence/travel-heldout-authoring-20261007.json) [held-out suite](evidence/m4-behavior-travel-heldout-20261007.json) passed 4/4 on its single run. |
| T-MCP-01..04, T-MEM-01..02 | Passed: [native M5](evidence/m5-native-online-travel-20261007.json) 22/22 over 17 requests. |
| T-CONTAINER-01..03 | Passed: image `csci599-a1:travel-2ab7171` [smoke](evidence/m5c-container-smoke-travel-20261007.json) 7/7 and [full](evidence/m5c-container-travel-20261007.json) 29/29. |
| T-LIVE-01, T-MEM-03 | Passed: revision `csci599-a1-00002-g5r` [live](evidence/m6-live-travel-20261007.json) 24/24. The unfamiliar trip question read the itinerary, geocoded Santa Monica, and got its forecast. |
| ADR 0018/0020 behavior | Passed: [output-budget verifier](evidence/output-budget-online-travel-20261007.json) 7/7, with the chain now reading the open-questions note before searching. |

## ADR 0027 SDK advisory renewal

[ADR 0027](decisions/0027-mcp-sdk-advisory-upgrade.md) changed `package.json` and
`package-lock.json`, which are frozen inputs. The chain was therefore rerun on
2026-10-07, except the output-budget verifier, which the owner's chosen option left out.

| Test | Result |
| --- | --- |
| T-SEC-01 and dependency audit | `npm audit --omit=dev` reports 0 vulnerabilities and pip-audit none; the image contains SDK 1.31.0. |
| T-AGENT-01..04 | [Development](evidence/m4-behavior-sdk-development-20261007.json) and [regression](evidence/m4-behavior-sdk-regression-20261007.json) passed 4/4. The [first held-out suite](evidence/m4-behavior-sdk-heldout-20261007.json) failed: its pandas quote was not verbatim (similarity 0.947 in the [diagnostic](evidence/sdk-heldout-search-diagnostic-20261007.json)), and its weather case did not run. Nothing was tuned. A [second suite](evidence/m4-behavior-sdk-heldout-second-20261007.json), against the same freeze, passed 4/4 on its single run. |
| T-MCP-01..04, T-MEM-01..02 | Passed: [native M5](evidence/m5-native-online-sdk-20261007.json) 22/22. |
| T-CONTAINER-01..03 | Passed: image `csci599-a1:sdk-2530c67`, [smoke](evidence/m5c-container-smoke-sdk-20261007.json) 7/7 and [full](evidence/m5c-container-sdk-20261007.json) 29/29. |
| T-LIVE-01, T-MEM-03 | Passed: revision `csci599-a1-00003-zrg`, [live](evidence/m6-live-sdk-20261007.json) 24/24, including the trip-weather chain. |

## M7 documentation and release checks

| Test | Result |
| --- | --- |
| T-DOC-01 | Passed. All README sections are present and every local link resolves. The cost disclosure gives usage by phase and the owner-reported OpenAI charge of USD 3.03, and states that Tavily and Google Cloud amounts are unconfirmed. The README attribution was corrected to name the one adapted line. |
| T-DOC-02 | Passed. Three Mermaid diagrams parse and render with Mermaid 11. The required elements, including the named servers, the loop-back, and the environment-variable flow, are mapped to the code in the [documentation review](evidence/m7-documentation-review-20261011.json). |
| T-DOC-03 | Passed with owner-accepted deviations. The owner declared the process log final. The four sections are present and the narrative is 282 words. Section 4 has four sentences, against the 2-3 the handout asks for, and the log does not cite the adapted line in `scripts/preflight.py`; the source comment and README do. |
| T-QUALITY-01 | Passed locally at review: 563 tests and 189 subtests. CI runs again on the M7 pull request. |
| T-SEC-01 (ZIP) | Passed. The candidate archive has no forbidden paths and none of the configured credential values. A secret-scan emulation over all 1,568 files found only reviewed false positives, and the container smoke run on the image built from it found no key in the exported filesystem. |
| T-PACKAGE-01 | Passed ([reproduction](evidence/m7-package-reproduction-20261011.json)). The ZIP was extracted into an empty directory outside the repository and set up with the README's commands. The workflow check, 562 tests (one expected Git-mirror skip) and 189 subtests, ruff, mypy, and the offline M1, M3, M4, M5, and container-contract checks passed. The image built from the copy passed 7/7 smoke checks, and `main.py` started from the copy with `/health` returning 200. Two attempts that failed on setup (Docker not running, keys not exported) are recorded. |
