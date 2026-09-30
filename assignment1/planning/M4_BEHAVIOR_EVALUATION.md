# M4: Semantic Tool Choice and Grounded Answers

Status: M4 local acceptance complete. Development, first-execution held-out, and
standalone checks passed. See the [completion evidence](evidence/m4-completion-20260930.json),
[ADR 0013](decisions/0013-m4-behavior-evaluation.md) and [STATUS.md](STATUS.md).

## Scope and architecture

M4 verifies AGENT-01/02/03 and T-AGENT-01/02/03/04 against the existing production
agent. Four natural development questions exercise direct reasoning, a bundled
file, current official documentation, and a public-city forecast. The queries do
not name a tool implementation or prescribe its call sequence. Their expected
paths and quality assertions are evaluation data, never production routing.

The verifier opens the actual three-server gateway and OpenAI provider, forwards
their output unchanged through evaluation-only observers, and uses the production
FastAPI app's lifespan and POST /chat contract through in-process ASGI requests.
The graph, native checkpointer, schemas, model prompt, and error handling are the
application implementation. No MCP output or model answer is simulated online.
This is not a main.py launcher or socket test; M3 provides a separate real HTTP
baseline and M5 repeats complete native acceptance. M5C and M6 verify the image
and deployed endpoint later.

| Case | Required observable evidence |
| --- | --- |
| No tool | Tools available, no tool invocation, correct answer to a self-contained reasoning question |
| Filesystem | Real permitted file read and requested quotation present in the actual returned note |
| Search | Real Tavily search, relevant official source, exact short quotation from its returned content, and matching citation |
| Weather | Geocode then forecast from a later model round; exact selected result coordinates; answer date, labeled temperatures, units, place, and attribution match the live output |

The offline grader tests include wrong answers, unrelated citations, incorrect
coordinates, same-round pseudo-dependencies, failed calls, and incorrectly labeled
weather values. Passing cases cannot be inferred from tool names or nonempty text.
Assertions cover these concrete tasks and do not prove universal answer quality.

## Reproduction

Run from this directory's parent (the Assignment 1 root), after the locked setup
in [M1_COMPATIBILITY.md](M1_COMPATIBILITY.md). Select Node 24.21.0 on PATH.
The existing ignored `.env` supplies OpenAI and Tavily credentials for explicit
online mode. Open-Meteo needs no key for the selected coursework use.

```sh
uv run --frozen python -m scripts.verify_m4 --offline --suite development --output planning/evidence/m4-behavior-offline-newrun-20260930.json
uv run --frozen python -m scripts.verify_m4 --online --suite development --output planning/evidence/m4-behavior-development-newrun-20260930.json
```

Always choose a new filename. Offline mode validates evaluation inputs without
starting servers or providers; it cannot count as behavioral acceptance. Online
mode is an explicit authorization for its bounded real calls. Each suite has four
chats; each chat permits four model calls, three tool attempts, 512 output tokens
per model call, and a 90-second request deadline. The whole run has a 480-second
supervisor deadline. Cumulative per-suite transport limits are one Filesystem read,
one Tavily search, one geocode, and one forecast. A wrong or excessive choice fails
the case and cannot silently route through a substitute tool. No paid retries.

## Development and held-out separation

After the development set passes, freeze application/main.py, dependency and
runtime-pin inputs, evaluator and imported helper code, bundled notes, model
identity, and the accepted development report hash in
an immutable report. An independent agent then authors `evaluation/heldout.json`
with fresh wording and facts. Its `runtime_freeze` field references that evidence.
The verifier checks complete expected hash sets and a fully passing online
development report whose evaluation inputs match the freeze. It also binds the
selected model before opening live providers.

```sh
uv run --frozen python -m scripts.verify_m4 --offline --suite heldout --output planning/evidence/m4-behavior-heldout-offline-newrun-20260930.json
uv run --frozen python -m scripts.verify_m4 --online --suite heldout --output planning/evidence/m4-behavior-heldout-newrun-20260930.json
```

The held-out set is unavailable for tuning before the freeze; after its one-time
execution it becomes a published regression set. A later rerun is regression
evidence, not a claim of newly unseen tasks. If a failure guides a runtime or grader
change, preserve the failure, freeze the corrected system, and author new held-out
questions. Cloud release still requires new unfamiliar tasks on the actual URL.

## Evidence and privacy

Public suite questions and expected answers are reviewed English fixtures. Runtime
answers, model messages, tool arguments, and tool results remain transient and do
not enter reports or production logs. Reports preserve suite and implementation
identities, bounded per-case criteria, response hashes and sizes, model rounds,
tool names, usage, safe error categories, and supervisor cleanup. Failed reports
are immutable and missing usage remains unknown.

The chosen provider and dependency versions are captured at execution. Known
token counts and call caps are not a measured dollar invoice.

## Executed development and corrective work

The [first development attempt](evidence/m4-behavior-development-20260930.json)
passed arithmetic and the file quotation, then failed search-source assertions.
Its metadata alone cannot establish why. An offline review found that quoted or
backtick-delimited URLs could confuse citation parsing; format controls now cover
these cases without normalizing URLs or relaxing source matching.

The [diagnostic follow-up](evidence/m4-behavior-development-followup-20260930.json)
also failed search. Three official results and one matching quotation were present;
the sole cited URL differed from a returned URL only by a trailing slash. A generic
production instruction now requires verbatim source URLs and direct quotations.
It contains no evaluation facts, domain routing, or canned answers.

The [accepted development run](evidence/m4-behavior-development-accepted-20260930.json)
passed all four cases with real model and MCP responses. The application, evaluator,
helpers, runtime/dependency inputs, notes, and selected model were then
[frozen](evidence/m4-runtime-freeze-20260930.json). A separate agent authored fresh
acceptance questions afterwards. The [pre-execution authorship review](evidence/m4-heldout-authoring-reviewed-20260930.json)
preserves the earlier draft and strengthens the cancellation quotation criterion
before any held-out execution. This independent author knew the evaluator contract
and development cases; the experiment is not a statistically blinded benchmark.

| Development run | Model calls | Input tokens | Output tokens | Actual tool calls |
| --- | --- | --- | --- | --- |
| First, failed | 5 | 4,006 | 136 | One file read and one search |
| Diagnostic follow-up, failed | 5 | 4,730 | 136 | One file read and one search |
| Accepted | 8 | 7,068 | 271 | One each: file read, search, geocode, forecast |
| Held-out, passed on first execution | 8 | 7,248 | 266 | One each: file read, search, geocode, forecast |

The [held-out report](evidence/m4-behavior-heldout-20260930.json) passes all four
cases on the unchanged freeze: a different arithmetic question, session-memory
note, Python Task cancellation documentation, and Tokyo forecast. The weather
calls occur in model rounds one and two, with exact returned coordinates and a
correct dated temperature pair. No code or grader tuning followed these results.
The now-published set is suitable for regression, not another claim of unseen data.

All four runs together used 26 model calls, 23,052 input and 809 output tokens,
four Tavily searches, four file reads, two geocodes, and two forecasts. There was
no automatic retry. Ordinary tests and CI remain offline.

Every attempt passed resource cleanup. Failed runs remain immutable and count in
usage disclosure. No raw model answers or tool output were persisted. Future
modifications invalidate the active freeze; renew development and unseen acceptance
evidence before claiming the changed runtime meets this gate.

The [assignment-only reproduction](evidence/m4-standalone-20260930.json) freshly
installed both lockfiles without `.env`, parent files, Git metadata, or inherited
provider credentials. It passed 298 tests, 99 subtests, one expected parent-mirror
skip, lint, formatting, strict typing, genuine local MCP discovery, and both M4
offline suite contracts. The main checkout passed 299 tests and 99 subtests.
The [scanner review](evidence/m4-scanner-review-20260930.json) documents exact
public-checksum exceptions and negative controls; final staged/history scans and
GitHub exact-head CI are separate delivery checks.

M4 completion leaves M5 faults/security/full local acceptance, M5C containers,
M6 GCP, and M7 final deliverables and owner-written narrative outstanding.
