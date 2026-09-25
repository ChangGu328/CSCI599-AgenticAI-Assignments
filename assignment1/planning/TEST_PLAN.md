# Test and Verification Plan

Foundation and bounded M1 compatibility checks are implemented. Application and
cloud cases below remain planned until evidence records show actual execution.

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
Strict typing covers M1 probes and `app/`; the older workflow is not yet fully
annotated. Explicit protocol probes run separately from ordinary unit tests.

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
final English documentation and the standalone submission. No provider or cloud
calls are needed to validate this documentation-only schedule change.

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
| T-MCP-03 | Course Resources discovery and invocation | Real custom server queries the SQLite fixture through MCP |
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
