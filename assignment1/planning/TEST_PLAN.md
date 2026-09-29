# Test and Verification Plan

Foundation, bounded M1 compatibility, the M2 HTTP/memory baseline, and the M3
three-server integration mechanisms are implemented. Historical M2 evidence is
linked below; the three reviewed M3 integration reports passed. Broader behavior,
full native safety, image, and cloud gates require their own executed evidence.

## Verification layers

| Layer | Scope | External services |
| --- | --- | --- |
| Foundation | File structure, local workflow, records, standalone paths | None |
| Unit | Validation, permissions, configuration, error translation, redaction | None |
| MCP integration | Actual server startup, discovery, calls, schemas | Tavily for remote server |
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
Strict typing covers `app/`, `mcp_servers/`, `main.py`, the catalog builder, and
the M1-M3 verification utilities; the older workflow and all test modules are not
claimed as fully annotated. Ordinary pytest includes genuine local MCP subprocess
checks after locked Node/npm installation. Explicit remote/provider probes remain
separate; tests never make paid model or remote-search requests.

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
| T-MCP-03 | Course Resources discovery and invocation | Real original server queries the prepared public SQLite catalog through MCP |
| T-MCP-04 | Invalid or mismatched tool arguments | Boundary detects unsupported fields/types or returns a controlled schema error |
| T-AGENT-01 | Single-tool semantic choices | File, catalog, and current-information queries select appropriate tools |
| T-AGENT-02 | No-tool question | General explanation returns a suitable answer with zero tool calls |
| T-AGENT-03 | Dependent multi-step task | At least two genuine calls occur and later arguments use earlier results |
| T-AGENT-04 | Held-out reasonable questions | Rephrased and unfamiliar tasks work without hard-coded answers |

Use random marker text in generated test fixtures to show the server actually read
the current data. Do not count these fixtures as fabricated production responses.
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
| [test_agent.py](../tests/test_agent.py) | Native checkpointer reuse and successful history, interleaved isolation, same-session serialization, parallel sessions, timeout/cancellation recovery, capacity and attempt bounds, malformed/oversized answers, and disabled tracing |
| [test_api.py](../tests/test_api.py) | Strict HTTP validation before provider work, body/content-type errors, safe failure recovery, lifespan ownership, admission of slow bodies, metadata privacy, and memory routing |
| [test_settings_provider.py](../tests/test_settings_provider.py) | Explicit provider settings, safe configuration/error categories, rejection of incomplete answers, client cleanup, and private rotating logs |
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

[ADR 0011](decisions/0011-three-mcp-runtime-integrations.md) implements the gateway,
original catalog, and bounded model-driven loop. The model can call discovered,
allowlisted tools, use results in subsequent calls, or answer directly. Catalog
and Filesystem production traffic is real MCP; isolated model, transport, and
malformed-response tests use explicitly labeled doubles.

| Offline module | M3 verification scope |
| --- | --- |
| [test_catalog.py](../tests/test_catalog.py) | Genuine in-process and separate stdio discovery/calls, typed schemas, deterministic cache creation, unknown/stale cache refusal, read-only queries, literal injection strings, and linked-path rejection |
| [test_mcp_gateway.py](../tests/test_mcp_gateway.py) | Genuine local Filesystem/catalog calls and cleanup; narrower plus discovered argument schemas; forbidden names/paths; bounded content; sanitized failure categories; tracing/proxy/redirect controls |
| [test_tool_loop.py](../tests/test_tool_loop.py) | Real graph with provider/tool doubles: no-tool option, observed tool-result chaining, complete-turn history, loop/search bounds, controlled errors, cancelled attempts, and content-free metrics |
| [test_tool_concurrency.py](../tests/test_tool_concurrency.py) | Guaranteed overlapping model and tool calls with independent usage totals, event objects, transcripts, and native session messages |
| [test_verify_m3.py](../tests/test_verify_m3.py) | Explicit probe modes, immutable evidence reservation, bounded requests, environment/metadata filters, and process cleanup controls |

Collect explicit reports from the standalone assignment directory, using a new
filename for every attempt:

```sh
uv run --frozen python -m scripts.verify_m3 --offline --output planning/evidence/m3-offline-new-run.json
uv run --frozen python -m scripts.verify_m3 --online --output planning/evidence/m3-online-new-run.json
uv run --frozen python -m scripts.verify_m3 --http --output planning/evidence/m3-http-new-run.json
```

The offline mode calls both local production servers without external APIs. The
online mode adds one bounded Tavily MCP search and makes no model request. HTTP
mode starts the actual application, makes up to three directed chats, and checks
metadata for the expected Filesystem, catalog, and Tavily tool names. Its per-chat
limits are four model calls and three tool attempts, including at most one Tavily
attempt. These bounded integration checks are narrower than M4 semantic evaluation.
Mode supervisors and owned-process cleanup prevent unlimited probe execution.

Executed M3 reports and reviewed outcomes:

| Report | Acceptance scope | Status |
| --- | --- | --- |
| [Offline report](evidence/m3-offline-20260929.json) | T-MCP-01/03/04, local schema/access checks, and cleanup | Passed |
| [Online report](evidence/m3-online-20260929.json) | T-MCP-01/02/03/04 across all three configured servers | Passed |
| [HTTP report](evidence/m3-http-20260929.json) | Integrated T-API-01 smoke traffic and real model/tool-call correlation | Passed |

All reports verified owned-process cleanup. The HTTP report records three
successful chats, each with two model calls and one expected tool call. Six model
calls consumed 4,566 input and 172 output tokens. The direct online and HTTP probes
made two Tavily searches in total. This is observed integration usage, not a billing
invoice or comprehensive behavior score.

Reports retain source/dependency identities, configured runtime limits, observed
server/tool inventories, schema digests, pass/fail checks, and usage where known.
Raw prompts, tool arguments/results, provider exception bodies, credentials, and
private reasoning are not committed. Unknown usage stays unknown. Do not rerun a
successful paid probe merely because documentation changed. Preserve failed runs
and explain any corrective rerun separately.

M3 test doubles do not complete T-AGENT-01/02/03/04 or the full T-ERR/T-SEC matrix.
M4 still requires real model no-tool and correct-tool behavior, genuine dependent
chains, and held-out questions. M5 still requires the complete native HTTP fault
and safety acceptance suite. Containerization remains M5C and GCP remains M6.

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
| T-SEC-03 | Catalog query abuse | Arbitrary SQL and mutation are unavailable; parameterized reads work |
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
