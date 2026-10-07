# M4: Semantic Tool Choice and Grounded Answers

Status: M4 acceptance complete and renewed after M5 runtime changes. The original
M4 counts below remain historical. The active `evaluation/heldout.json` now points
to the [M5 runtime freeze](evidence/m4-runtime-freeze-m5-20260930.json); its four
fresh cases passed their first execution. See the renewal section below,
[M5 completion evidence](evidence/m5-completion-20260930.json),
[original M4 completion](evidence/m4-completion-20260930.json),
[ADR 0013](decisions/0013-m4-behavior-evaluation.md), and [STATUS.md](STATUS.md).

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
These limits belong to the explicitly invoked evaluation experiment; they do not
reinstate a Tavily-specific cap in production after ADR 0015.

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

## Original M4 development and corrective work

This section describes the original M4 experiment, including its failed attempts,
freeze, Tokyo held-out suite, and usage. Those reports were not changed when M5
renewed acceptance against new runtime inputs.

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

## Current M5 renewal

M5 added weather provenance enforcement, conservative public-place validation,
telemetry protections, and parser error handling. Those runtime changes invalidate
the original freeze for current acceptance; historical passing results are not
silently transferred to the new implementation.

The [renewed development suite](evidence/m4-behavior-m5-development-20260930.json)
passed all four existing development cases. The
[new freeze](evidence/m4-runtime-freeze-m5-20260930.json) binds that accepted report,
runtime, model identity, evaluator/helpers, runtime/dependency inputs, and notes.
An [independent author](evidence/m5-heldout-authoring-20260930.json) then created
fresh questions without live pretesting: division with an incidental weather term,
a tool-contract note quotation, official Git documentation about ignored files,
and Auckland weather. The earlier published suite is preserved byte-for-byte in
[evaluation history](../evaluation/history/m4-heldout-20260930.json).

The [first fresh held-out execution](evidence/m4-behavior-m5-heldout-20260930.json)
passed all four cases against unchanged frozen inputs. No tuning or repeat live
execution followed that result. The author knew the evaluator contract and prior
cases; this is a small independently authored acceptance sample, not a statistically
blinded benchmark. The now-published active set is regression data for later work.

| Renewal run | Model calls | Input tokens | Output tokens | Tool calls |
| --- | --- | --- | --- | --- |
| M5 development, passed | 8 | 7,774 | 266 | One each: file read, search, geocode, forecast |
| Fresh held-out, first execution passed | 8 | 7,607 | 267 | One each: file read, search, geocode, forecast |

The renewed behavior totals are 16 model calls, 15,381 input tokens, 533 output
tokens, and eight tool calls. These are part of the larger M5 totals, not additional
usage beyond them. The [native TCP follow-up](evidence/m5-native-online-followup-20260930.json)
separately passed launcher, socket, three-server, and memory acceptance; M4 ASGI
evaluations still do not claim those transport checks. The
[fresh standalone reproduction](evidence/m5-standalone-followup-20260930.json)
passed both active offline suite/freeze checks, plus full regression and static
checks. [M5 local completion](evidence/m5-completion-20260930.json) leaves GitHub
delivery, M5C containers, M6 GCP, and M7 final owner-authored deliverables outstanding.


## Post-M5 Tavily policy renewal

ADR 0015 removes the production Tavily count cap. Development acceptance passed
4/4 against the changed source, then the runtime was frozen before independent
held-out authoring. The prior M5 suite is preserved in
`evaluation/history/m4-heldout-m5-20260930.json`. The new suite's first run passed
3/4; its weather answer omitted Oslo from final text. Exact expected-location
coordinate provenance passed, so the failed location assertion is an answer-name
omission rather than evidence of a wrong city lookup. At that checkpoint no grader/runtime tuning or
retry had followed. The failure prevented claiming full renewed acceptance then.
See [the full correction record](evidence/tavily-policy-verification-20260930.json).


## Post-PR-10 acceptance repair

[ADR 0016](decisions/0016-weather-answer-context.md) adds generic weather context;
[ADR 0017](decisions/0017-bounded-quotation-correction.md) addresses a subsequently
reproduced short quotation with conservative validation and bounded correction.
Thresholds and expected tool paths remain unchanged. The failed Oslo suite is
archived byte-for-byte and copied to `evaluation/regression.json`; its final-source
rerun passed 4/4 and is explicitly not unseen acceptance.

After final live development passed 4/4, runtime/evaluator/dependency/data hashes
were frozen. A separate author with no runtime inspection or provider pretesting
chose new arithmetic, a health-check note sentence, Kubernetes ConfigMap
documentation, and Helsinki weather. The fresh suite passed its first live run
4/4 on unchanged frozen inputs. The [verification report](evidence/answer-repair-verification-20260930.json)
preserves all nine repair runs, including three failed development runs and two
search-only diagnostics; later passes do not erase model variability. PR #10 was
closed without merging at that checkpoint. A later owner instruction authorized
[PR #11](https://github.com/ChangGu328/CSCI599-AgenticAI-Assignments/pull/11)
and its merge after exact-head checks; the new authorization is preserved without
rewriting prior evidence.

## Held-out repair and budget removal

The fresh held-out run against the ADR 0018 freeze
[failed its search case](evidence/m4-behavior-output-budget-heldout-20260930.json). A
[diagnostic replay](evidence/heldout-search-diagnostic-20261001.json) showed that the
model's faithful quote omitted Markdown backticks present in the search snippet.
[ADR 0019](decisions/0019-markdown-insensitive-quotation-matching.md) makes the grader
and the production contract ignore backtick and asterisk delimiters; the words must
still match. [ADR 0020](decisions/0020-remove-output-and-call-budgets.md) removed the
production output and call budgets; this evaluator keeps its own explicit caps. The
exposed suite now forms `evaluation/regression.json`, and the previous regression
suite is archived. Renewed development and regression passed 4/4. After a new freeze,
[fresh independently authored held-out cases](evidence/m4-behavior-unbounded-heldout-20261001.json)
passed 4/4 on their first execution.

## Trip-notes renewal (ADR 0026)

[ADR 0026](decisions/0026-la-travel-demonstration-notes.md) replaced the bundled notes
with a fictional Los Angeles trip plan and revised the tool description and system
instruction. The evaluator was not changed.
- The development and regression file cases now quote the packing guide and the budget
  note. The regression suite's other three cases remain the exposed ADR 0018 held-out
  cases.
- [Development](evidence/m4-behavior-travel-development-20261007.json) and
  [regression](evidence/m4-behavior-travel-regression-20261007.json) each passed 4/4 on
  the first run.
- After the [freeze](evidence/m4-runtime-freeze-travel-20261007.json), the executed
  final-audit held-out suite was archived. A read-only subagent then
  [authored](evidence/travel-heldout-authoring-20261007.json) new cases: arithmetic,
  the open-questions note, Docker documentation, and Bangkok weather.
- The [held-out run](evidence/m4-behavior-travel-heldout-20261007.json) passed 4/4 on
  its single execution.

## SDK advisory renewal (ADR 0027)

Pinning the patched MCP TypeScript SDK changed the frozen lockfile.
[Development](evidence/m4-behavior-sdk-development-20261007.json) and
[regression](evidence/m4-behavior-sdk-regression-20261007.json) passed 4/4, and a new
[freeze](evidence/m4-runtime-freeze-sdk-20261007.json) followed.

The [first fresh held-out suite](evidence/m4-behavior-sdk-heldout-20261007.json) failed
its pandas search case. The answer's quote was not verbatim, and the weather case did
not run. A [diagnostic replay](evidence/sdk-heldout-search-diagnostic-20261007.json)
found three official results and a near-copy quote, with similarity 0.947. The cause
was the model's quotation fidelity; the SDK is not used by search.

Nothing was tuned, and the suite was archived. A
[second independently authored suite](evidence/m4-behavior-sdk-heldout-second-20261007.json),
against the same freeze, passed 4/4 on its single execution.
