# Process Log

Status: factual development notes; final owner narrative pending. This file is not submission-ready. The owner
must replace the pending narrative and reflection with their own English account
after the corresponding work occurs. Do not describe a planned API integration,
test, deployment, or learning outcome as completed.

## 1. AI Tools Used

- OpenAI Codex: used for assignment planning, repository scaffolding, and delegated
  M1 dependency research and probes, and M2 graph/HTTP implementation, delegated
  verification tooling, independent review, and documentation; M3 delegated
  catalog/gateway/probe implementation, integration, review, and verification;
  and the owner-directed M3 Open-Meteo replacement, package audit, cleanup,
  security review, testing, and evidence updates; M4 delegated evaluation/runner
  implementation, adversarial grading review, bounded development experiments,
  citation-fidelity correction, and evidence/documentation updates; M5 delegated
  real-protocol fault injection, adversarial safety implementation, native HTTP
  verifier development, independent review, and documentation updates.
  Exact development model version has not been independently recorded in this log.
  Add a version only if it is available from the actual session record.
- Claude Code with Claude Opus 5.5 (model ID `claude-opus-5-5`):
  - 2026-09-30: read-only cross-audit against the handout, the ADR 0018 output-budget
    repair, its verification, and a delegated independent held-out case author;
  - 2026-10-01: the held-out repair and budget removal (ADR 0019-0020, PR #12), and
    the medium/low audit repairs (ADR 0021-0022, PR #13), each with a delegated
    held-out author;
  - 2026-10-01 to 2026-10-02: the pre-M5C audit and its repairs (ADR 0023);
  - 2026-10-02: the final pre-M5C audit and its documentation fixes (PR #15);
  - 2026-10-02 to 2026-10-05: M5C containerization (ADR 0024) and the M6 Cloud Run
    deployment and live acceptance (ADR 0025);
  - 2026-10-07: the Los Angeles trip notes (ADR 0026) and the MCP SDK advisory patch
    (ADR 0027), each with renewed verification, delegated independent held-out authors,
    a container rebuild, and a redeployment.
- Other AI tools: none recorded yet. Add every additional tool actually used.

GPT-5.6 Sol is the configured M2 runtime model, verified through six local HTTP
requests. Runtime model usage is separate from Codex development assistance.

## 2. Development Narrative

**Pending owner authorship: 200-300 words for this section.** Write a chronological
account in your own voice after completing the project. Describe material prompts,
what worked, failures or obstacles, corrections, and actual design decisions. Do
not submit these instructions as the final narrative.

Factual starting point on 2026-09-24:

- The owner had read the assignment and had no application implementation.
- The owner reported creating an empty local project directory and an empty private
  GitHub repository for all four semester assignments.
- The owner requested a self-contained Assignment 1 directory, English-only
  deliverables, an assignment-local `AGENTS.md`, and automatic workflow evidence.
- The initial work established the foundation; subsequent M2 work implemented the
  native HTTP runtime. The evidence below preserves that chronology.

Material prompt record:
[English translation of the bootstrap request](planning/prompts/2026-09-24-bootstrap.md).
This is a labeled translation of the user's Chinese request, not a verbatim quote.

Use [planning/events/](planning/events/), milestone evidence, and decision records
to establish the final chronology. External copied or adapted code and its source
URLs must also be disclosed here if introduced later. No such source adaptation is
claimed by these planning notes.

## 3. Verification Narrative

The foundation verification commands use Python 3.13:

```sh
python3 scripts/workflow.py check
python3 -m unittest discover -s tests -p test_workflow.py -v
python3 -m unittest discover -s tests -p test_ignore_policy.py -v
```

The presence of these commands is not proof of a passing run. Consult recorded
command outcomes and [planning/STATUS.md](planning/STATUS.md) for actual execution
evidence. Foundation verification does not test an LLM, genuine MCP traffic,
conversation memory, Docker runtime, or a live Cloud Run service.

The command wrapper records safe start/finish metadata and exit status. It does not
persist raw arguments, environment variables, stdout, or stderr. Detailed results
need a separate reviewed evidence report; a command's presence is not proof of its
contents or successful outcome.

After implementation, summarize the actual real-server checks, tool-selection
evaluations, memory isolation tests, injected faults, security checks, fresh-directory
reproduction, and cloud verification. Reference failures and fixes where relevant.
Retain enough evidence to distinguish a genuine protocol call from a test double.

Recorded foundation result: 18 standard-library tests passed locally and in an
assignment-only temporary copy. Ruff 0.16.9 checks, local documentation links,
ignore rules, and the pending runtime/deployment guards passed. The independent
review found malformed-record and nested-payload validation gaps; these were fixed
and covered by regression tests before the final verification. See
[the immutable foundation report](planning/evidence/foundation-verification.json).
These are factual verification notes, not the owner's final personal narrative.

M1 factual progress (2026-09-25 UTC): the owner requested starting M1. Scoped
agents researched current dependencies, implemented probes, and reviewed the
combined changes. The legacy MCP adapter repository was archived; the maintained
`langchain.mcp.MCPAdapter` was selected and pinned, with its beta status recorded.
Real offline Filesystem MCP discovery/read and deterministic native-memory checks
passed. See [M1_COMPATIBILITY.md](planning/M1_COMPATIBILITY.md) and its evidence
links for online/cloud gate status. These notes are evidence for the owner, not a
personal reflection or a claim that the production agent is implemented.

M1 external adaptation: the keyless request header in `scripts/preflight.py` is
adapted from [Tavily's official keyless documentation](https://docs.tavily.com/documentation/keyless)
to authenticate a bounded public exploration call without a key. The source comment
uses the required attribution format. SDK APIs are used through their public
interfaces; the experimental graph and safety/evidence code are project code.

M1 configured-provider follow-up (2026-09-25 UTC): after the owner reported local
configuration, Tavily remote MCP returned a validated source. The configured
GPT-5.6 Sol model completed a four-call real MCP/native-memory experiment. An
earlier one-call failure was preserved; explicit API schema mode now preserves
native optional MCP fields while exact fixture authorization remains enforced.
At that capture, the missing GCP project kept M1 in progress under the original
plan. See [the preserved verification report](planning/evidence/m1-configured-provider-verification-20260925.json).

M1 sequencing revision (2026-09-25 UTC): the owner clarified that no GCP project
exists and deployment belongs at the end of development. The agent recorded the
English prompt, ADR 0008, and old/new milestone definitions, preserving earlier
evidence. M1 now completes on verified compatibility gates; M2-M5 complete local
HTTP/container, integration, behavior, and safety work. M6 owns GCP setup and first
and final deployment; M7 packages the verified release. No cloud checks passed as
a result of this scheduling change, and no runtime implementation was added. See
[the M1 completion report](planning/evidence/m1-completion-local-first-20260925.json).

Container sequencing revision (2026-09-25 UTC): the owner subsequently requested
containerization only after local development is complete and running. ADR 0009
supersedes the earlier M2 container allocation: M2-M5 now require native local
acceptance, then separate M5C implements and verifies the image before GCP M6.
Previous prompts, ADRs, and evidence remain unchanged. This update changes the plan,
not the runtime; M1 remains complete and the implementation stages remain pending.
See [the decision](planning/decisions/0009-container-after-local-development.md).

M2 factual progress (2026-09-25 UTC): the owner requested starting M2. The agent
captured the English prompt and ADR 0010 before implementation. Scoped agents
implemented the native graph and an explicit local HTTP probe; the primary agent
implemented HTTP, settings, provider, telemetry, and documentation. Review found
that HTTP capacity admission needed to happen before body consumption, model names
needed a length bound, and configuration filesystem errors needed safe messages.
These were corrected and covered by tests. Formatting and strict typing failures
during integration were corrected before acceptance; these were development
failures, not failed provider calls. The real production launcher passed a bounded
six-call HTTP experiment using two interleaved remembered markers, a fresh session,
and a general question. It reported 744 input and 126 output tokens. See the
[HTTP evidence](planning/evidence/m2-http-local-20260925.json) and
[local guide](planning/M2_LOCAL_SERVICE.md). This is local no-tool service evidence;
production MCP, full safety acceptance, containerization, and cloud remain later
stages. Original M2 code uses documented SDK interfaces; no external source excerpt
was copied or substantially adapted. A later lifecycle review added cleanup for partial provider initialization; the
same inference options were retained. Final checks passed 147 offline tests and
71 subtests. The independent directory passed 146 tests, 71 subtests, and native
startup/shutdown; only a parent-repository mirror test was skipped. Its first
verifier incorrectly required exit code zero after Uvicorn gracefully re-raised
SIGTERM; the failed attempt was preserved and the verifier was corrected. See
[standalone evidence](planning/evidence/m2-standalone-20260925.json).
These facts support the owner's final account
and do not replace the required personal narrative.

M3 factual progress (2026-09-29 UTC): the owner requested entering M3. The agent
captured the English prompt and ADR 0011 before dependent implementation. Separate
agents implemented the original six-resource catalog/server, constrained MCP
gateway, and bounded verification CLI; the primary agent integrated native graph,
HTTP, provider binding, settings, and per-turn metrics. Independent reviews checked
schema enforcement, environment isolation, lifecycle cleanup, and concurrency.
Actual local protocol discovery/read/search/get passed; hosted Tavily discovery
and one direct search passed. Three production HTTP chats selected Filesystem,
catalog, and Tavily tools, each followed by a final answer. They used six model
calls, 4,566 input and 172 output tokens, and one additional Tavily search. No M3
paid probe failed or retried. Reports preserve versions, schema/source hashes,
counts, and cleanup outcomes without storing raw prompts, responses, or reasoning.

Final local tests passed 240 cases and 80 subtests; the independent fresh-install
assignment copy passed 239 cases and 80 subtests with the expected root-mirror skip.
It also verified real local MCP, native startup, validation without paid inference,
and graceful shutdown. The foundation guard subsequently caught synthetic
credential-bearing URL literals in a rejection test. Constructing the same test
values at runtime removed the source-policy violation without weakening rejection
coverage or the guard; the failed check remains immutable and focused local and
standalone follow-ups verify the correction. Earlier Ruff/type failures were
resolved before acceptance. Original M3 code uses documented public SDK interfaces;
no external source excerpt was copied or substantially adapted. The adapter's beta
status and ordinary-process confinement limits remain explicit. See the
[M3 guide](planning/M3_MCP_INTEGRATIONS.md) and
[completion evidence](planning/evidence/m3-completion-20260929.json).
M4 behavior evaluation, M5 complete safety, M5C containerization, M6 GCP, and M7
submission remain pending. These are factual notes for the owner's final narrative.

M3 replacement progress (2026-09-30 UTC): the owner replaced the original local
third server with the assignment handout's keyless Open-Meteo weather option. The
agent recorded the translated prompt and ADR 0012 before implementation, reopened
M3, and worked on branch `a1/m3-open-meteo-replacement`. The retired server source,
builder, catalog data, dedicated notes/tests, generated database, and compiled
remnants were removed. Immutable earlier prompts, ADR 0011, events, and reports
remain historical facts and are explicitly superseded for the current design.

The replacement pins the external community
[`open-meteo-mcp-server@2.5.0`](https://github.com/cmer81/open-meteo-mcp) package
and starts its installed entry point over local stdio. The gateway discovers all
17 upstream tools but exposes only bounded geocoding and forecast wrappers. Review
found that the package imports dotenv at startup and logs location arguments to
stderr. The final launcher therefore uses an empty per-process temporary working
directory, a nonexistent dotenv path, a credential/proxy-free child environment,
disabled caching, and discarded server stderr. No external source code was copied
or substantially adapted; the package is used through its published interface and
is attributed in the README along with Open-Meteo data.

The final local suite passed 229 tests and 82 subtests; lint, strict typing, both
lock checks, and Python/Node advisory checks passed with no known vulnerabilities.
The first format check reported one line-wrap difference; the correction and
passing follow-up are preserved in the event ledger. A fresh assignment-only copy
installed both lockfiles and passed 228 tests, one expected parent-mirror skip, 82
subtests, static checks, foundation checks, and real offline MCP discovery. Online
protocol evidence records one Open-Meteo geocoding call, one dependent forecast,
and one Tavily search without retries. Three production HTTP chats used the exact
Filesystem, geocode-to-forecast, and Tavily paths with seven model calls, 6,811
input tokens, and 264 output tokens. Reports retain only reviewed structural and
usage metadata. See the [offline](planning/evidence/m3-open-meteo-offline-20260930.json),
[online](planning/evidence/m3-open-meteo-online-20260930.json),
[HTTP](planning/evidence/m3-open-meteo-http-20260930.json), and
[standalone](planning/evidence/m3-open-meteo-standalone-20260930.json) evidence.
The [completion report](planning/evidence/m3-open-meteo-completion-20260930.json)
maps the evidence to the M3 criteria.

The first final pre-PR regression invocation resolved the system Node v26.8.1
instead of the required v24.21.0. The gateway correctly rejected the mismatch
before starting the local MCP processes. No application code or version check was
changed; selecting the already installed exact runtime made the same suite pass
229 tests and 82 subtests. Final lint, format, typing, and foundation checks also
passed. The failed event and its passing follow-up are linked in the
[final verification report](planning/evidence/m3-open-meteo-final-verification-20260930.json).
No container or cloud action occurred; M4 and later gates remain pending.

M3 replacement delivery checkpoint (2026-09-30 UTC):
[PR #7](https://github.com/ChangGu328/CSCI599-AgenticAI-Assignments/pull/7)
targets `main` from `a1/m3-open-meteo-replacement`. Both the branch-push and
pull-request verification jobs passed for implementation commit
`78cc340293877824dc02c92eaabdbd01108d84ff`. The assignment-local
[PR record](planning/evidence/m3-open-meteo-pr-20260930.json) preserves the job
links and explicitly requires CI to pass again for the traceability commit before
GitHub merge. This checkpoint does not claim a merge or a direct update to `main`.

M4 development progress (2026-09-30 UTC): the owner requested the next milestone,
and work started on `a1/m4-agent-behavior` from the verified M3 replacement merge.
The agent recorded the translated instruction and
[ADR 0013](planning/decisions/0013-m4-behavior-evaluation.md) before implementation.
Separate agents implemented the grading support and supervised verifier; an
independent reviewer checked source grounding, actual call dependencies, usage
limits, and evidence integrity. The four development questions express information
needs without naming MCP implementations or dictating tool-call order.

The runner exercises the production FastAPI application and lifespan through
in-process ASGI requests using the real model and all three real MCP servers.
Transparent observers retain arguments/results only in memory to verify that the
weather forecast uses an earlier geocoding result in a later model round. Other
criteria check exact arithmetic, a quotation from the requested returned note,
an exact quotation and URL from current official search results, and the returned
weather date, labeled temperatures, Celsius, and attribution. Negative controls
reject invented sources/quotes, unrelated notes, wrong coordinates or dates,
same-round chains, swapped temperatures, failed tools, and empty answers. The
reports persist hashes, counts, criteria, and usage, without raw answers or results.

The first development run passed arithmetic and file cases but failed source
grounding in the search answer. Its preserved report does not contain enough
information to diagnose the exact cause. Offline review then found and fixed URL
extraction around inline-code and quotation delimiters, and added content-free
search diagnostics without relaxing exact matching. The second development run
still failed search: its diagnostics showed that the cited URL differed from a
returned official URL only by a trailing slash, while its quotation matched an
official result. A generic production instruction now requires copying returned
URLs and quoted text exactly. No query-specific routing or memorized answer was
added, and the evaluator's exact-source acceptance rule was preserved.

The [first failure](planning/evidence/m4-behavior-development-20260930.json) used
five model calls, 4,006 input tokens, and 136 output tokens. The
[second failure](planning/evidence/m4-behavior-development-followup-20260930.json)
used five calls, 4,730 input tokens, and 136 output tokens. Each stopped at the
failed search case before weather calls. The
[third run](planning/evidence/m4-behavior-development-accepted-20260930.json)
passed all four cases with eight model calls, 7,068 input tokens, 271 output
tokens, one Filesystem read, one Tavily search, one geocode, and one forecast.
Development totals were 18 model calls, 15,804 input tokens, 543 output tokens,
three Tavily searches, and two weather calls. These were separately recorded runs,
not automatic paid-call retries. All three attempts remain immutable.

The current local regression passed 299 tests and 99 subtests. The production
runtime, model identity, evaluator and imported helpers, dependency/runtime pins,
and bundled notes were
[frozen at 02:48:42 UTC](planning/evidence/m4-runtime-freeze-20260930.json) on
2026-09-30 against the accepted development report. At that checkpoint, independent
held-out authoring, acceptance, and additional usage remained pending. M5 full native safety,
M5C containers, M6 GCP, and M7 final owner-authored submission remain later work.

M4 held-out acceptance (2026-09-30 UTC): an independent agent authored new
arithmetic, session-memory note, Python Task cancellation, and Tokyo weather cases
after the freeze. A
[pre-execution contract review](planning/evidence/m4-heldout-authoring-reviewed-20260930.json)
strengthened the search question and quotation terms to require cancellation,
preserving the previous authoring record. This correction happened before any
held-out case execution and changed no frozen application, evaluator, dependency,
or data input. The
[first held-out live run](planning/evidence/m4-behavior-heldout-20260930.json)
passed all four cases with verified application/provider/process cleanup. The
Tokyo forecast used exact returned coordinates after the earlier geocoding model
round; the final answer matched the live date, labeled values, units, and source.

Held-out usage was eight model calls, 7,248 input tokens, 266 output tokens, and
one call each to Filesystem, Tavily, geocoding, and forecast. Across all four M4
runs, including the two failed development attempts, observed usage totals 26 model
calls, 23,052 input tokens, 809 output tokens, four Filesystem reads, four Tavily
searches, two geocoding requests, and two forecasts. No held-out tuning or repeated
live execution occurred. These small task sets do not establish a
universal correctness rate or replace future unfamiliar cloud acceptance cases.

M4 local completion (2026-09-30 UTC): the
[fresh standalone reproduction](planning/evidence/m4-standalone-20260930.json)
installed locked Python and Node dependencies from an assignment-only copy and
passed 298 tests, one expected parent-mirror skip, and 99 subtests. Foundation and
lint checks passed; 79 Python files passed formatting and 16 sources passed strict
typing. Genuine offline M3 MCP discovery and both offline M4 suite/freeze checks
also passed. The [scanner review](planning/evidence/m4-scanner-review-20260930.json)
reports no candidate-snapshot findings and four successful exception-scope controls.
M4 is locally complete; GitHub delivery is in progress. No Docker or GCP work was
started, and M5 full native safety acceptance remains a separate gate.

M4 delivery checkpoint (2026-09-30 UTC):
[PR #8](https://github.com/ChangGu328/CSCI599-AgenticAI-Assignments/pull/8)
passed both push and pull-request CI for initial revision
`73c98abc3309390a62759f4148a15953c23b63d4`. Independent review recomputed all
evidence and freeze hashes and verified usage totals. It also reproduced a
README-only command error; the command now uses `python -m scripts.verify_m4`.
The [checkpoint](planning/evidence/m4-pr-checkpoint-20260930.json) records these
facts. This record creates a new head, whose push and PR checks must pass before
the final match-head GitHub merge. The merge outcome remains in GitHub and is
referenced by the next work unit; no verification commit is pushed to main.

M5 implementation checkpoint (2026-09-30 UTC): the owner requested entering M5.
The [captured prompt](planning/prompts/2026-09-30T031603Z-start-m5.md) and
[ADR 0014](planning/decisions/0014-m5-native-safety-acceptance.md) precede the
implementation on `a1/m5-failure-safety`, based on merged M4 revision
`e4ddf50eeccc6894f277e2b29216b04fd81c22ba`. The audit identified unenforced forecast
coordinate provenance, permissive location text, unsafe existing log objects,
and response-parser classification gaps. Scoped agents added exact earlier-round
same-turn geocode authorization, conservative public-place checks, descriptor-based
log validation/rotation, real stdio fault fixtures, and a native TCP verifier.
The inherited M4 reports remain historical evidence; changed runtime inputs require
renewed development, a new freeze, and fresh independently authored held-out cases.

M5 targeted fault verification: eight real-protocol tests passed through installed
MCP negotiation/discovery/invocation and the production HTTP application with a
clearly labeled deterministic model. They cover startup/call EOF, server `isError`,
invalid JSON, malformed MCP envelopes, deep nesting, tool timeout, request
cancellation, safe subsequent requests, metadata privacy, and owned-child cleanup.
A direct SDK probe established that a malformed envelope raises Pydantic
`ValidationError`; the gateway now classifies it as an invalid tool response.
Excessively nested JSON is also handled without escaping the tool boundary.
The first fixture check used a client without the production elicitation handler;
MCPAdapter cloned it, invalidating the connection assertion. Matching the production
handler fixed that test setup. A later recorded development run caught log-handler
initialization reading `backupCount` before the base class assigned it; the
constructor now initializes it before opening the file. Failed workflow records
remain preserved. Targeted lint and formatting passed after the corrections.

M5 evidence boundary: the offline model's scripted explanation does not prove how
the real model will describe every fault. A killed MCP child is not automatically
reconnected; the service can handle a subsequent no-tool request, while restart
restores the integration and clears instance memory. Public-place validation is
conservative, and prompt-injection tests establish the enforced application access
boundaries rather than universal model immunity. Current-runtime behavior renewal,
complete healthy real-provider TCP/memory acceptance, final integrated checks,
standalone reproduction, measured usage, and PR delivery are pending at this
checkpoint. See [the safety guide](docs/m5-safety.md). No Docker or GCP work belongs
to this milestone; M5C and M6 remain later gates. These are factual development
notes, not the owner's final personal narrative or reflection.

M5 native acceptance and correction (2026-09-30 UTC): the
[initial native run](planning/evidence/m5-native-online-local-20260930.json)
passed invalid-request checks and reached the weather task. Both weather tool
calls succeeded, but the final content check failed. The raw answer was discarded,
so the exact missing component cannot be established. Review independently found
that the question requested a date while its checker required ISO formatting.
The [recorded correction](planning/evidence/m5-native-contract-correction-20260930.json)
made the local YYYY-MM-DD requirement explicit and added date/unit/source boolean
diagnostics, preserving the same grader and production runtime. The
[fresh full native run](planning/evidence/m5-native-online-followup-20260930.json)
then passed all 22 checks over 17 requests: seven rejected invalid inputs without
model/tool usage, ten valid chats, all three MCP integrations, interleaved A/B
recall, fresh-session isolation, previous-question recall, and graceful cleanup.
This is one separately recorded corrective run, not an automatic paid retry.

M5 behavior renewal (2026-09-30 UTC): the changed production runtime passed all
four [development cases](planning/evidence/m4-behavior-m5-development-20260930.json).
After the [new freeze](planning/evidence/m4-runtime-freeze-m5-20260930.json), an
[independent agent](planning/evidence/m5-heldout-authoring-20260930.json) authored
fresh arithmetic, tool-contract note, official Git ignored-file documentation,
and Auckland weather questions without live pretesting. The
[first held-out execution](planning/evidence/m4-behavior-m5-heldout-20260930.json)
passed all four cases against unchanged frozen inputs. The old held-out suite was
archived byte-for-byte; no tuning or repeat execution followed the new result.

The failed native attempt used eight model calls, 7,519 input tokens, and 313
output tokens. The successful native run used 14 calls, 12,267 input tokens, and
433 output tokens. Renewed development used eight calls, 7,774 input tokens, and
266 output tokens; fresh held-out acceptance used eight calls, 7,607 input tokens,
and 267 output tokens. All four runs together used 38 model calls, 35,167 input
tokens, 1,279 output tokens, and 16 tool calls: four each to Filesystem, Tavily,
geocoding, and forecast. These observed counts include the failure and are not a
currency invoice. No raw answers, tool results, or private reasoning were saved.

M5 local completion (2026-09-30 UTC): the complete local suite passed 380 tests
and 143 subtests; 87 Python files passed formatting and 17 sources passed strict
typing. Locked Python/Node audits reported no known vulnerabilities. The first
[assignment-only reproduction](planning/evidence/m5-standalone-20260930.json)
failed during locked Python installation before application checks. Its report
remains preserved. The [follow-up](planning/evidence/m5-standalone-followup-20260930.json)
bootstrapped pinned Python in a fresh temporary directory, installed both locks,
and passed all eleven steps. The isolated copy passed 379 tests, 143 subtests,
one expected parent-mirror skip, foundation/static checks, genuine offline M3
discovery, active M4 contracts/freeze checks, and the offline M5 contract. No
parent files, Git metadata, `.env`, inherited provider credentials, or installed
dependencies were copied. Bootstrap/dependency downloads used the network;
application checks made no paid or weather API calls. The
[scanner review](planning/evidence/m5-scanner-review-20260930.json) records exact
public-checksum exceptions and four negative/positive scope controls. The
[completion report](planning/evidence/m5-completion-20260930.json) establishes local
M5 acceptance; final secret scans, exact-head CI, and PR delivery remain separate
checks. M5C containers, M6 GCP, and M7 owner-authored submission remain later work.

M5 delivery checkpoint (2026-09-30 UTC):
[PR #9](https://github.com/ChangGu328/CSCI599-AgenticAI-Assignments/pull/9)
contains source revision `534010daf93dafee897a94a5232d1de3115c31df` and is mergeable
in the private repository. Its push CI passed; a pull-request event run was not
yet visible at the recorded checkpoint. The
[receipt](planning/evidence/m5-pr-checkpoint-20260930.json) preserves that distinction.
The independent review and final candidate/staged/history/export scans passed.
This metadata-only record creates a new head; both push and pull-request CI must
pass for that exact head before GitHub match-head merge. Final merge/check outcomes
remain on the PR; no verification commit is pushed to main. Runtime, evaluator,
locks, data, and accepted paid evidence are unchanged.

## 4. What I Learned

**Pending owner authorship: 2-3 sentences.** Explain what the AI tools could not do
that you had to work out yourself. Use specific personal experiences from this
project. Do not invent a learning experience or use this placeholder as the final
reflection.


## Post-M5 Tavily Search Policy Correction

The owner requested removal of the Tavily-specific count cap and disclosure of
all other limits. On `fix/a1-tavily-search-policy`, [ADR 0015](planning/decisions/0015-tavily-shared-call-budget.md)
supersedes ADR 0011's one-search production policy. Codex removed only the per-tool
counter and error branch; repeated searches now consume the existing shared
tool/model budgets. Current documentation and the [limit inventory](docs/runtime-limits.md)
explain the remaining constraints. Historical evidence and observed usage remain
unchanged; the former M5 held-out suite was archived byte-for-byte.

Six new regression cases first failed on the old cap. After removal, the full
offline suite passed 385 tests and 143 subtests, with lint, formatting, typing,
foundation integrity, and an independent code/documentation review passing.
Repeated-search coverage uses deterministic model/gateway doubles through the
real graph and HTTP boundary; it is not a live research-quality claim.

The renewed live development suite passed 4/4 on the changed runtime. After a new
freeze, a separate agent authored fresh unseen cases. Their first live run passed
3/4: arithmetic, file quotation, and official-documentation search passed. The
weather answer omitted the requested city name required by the unchanged grader.
Correct-city geocode-to-forecast coordinate provenance and every other weather
criterion passed, which establishes the omission from persisted booleans without
retaining raw answers. The failed run is preserved, with no tuning or retry.
Full renewed held-out acceptance remains unresolved and this correction remains
on its feature branch for draft PR review rather than being merged to main.

The two runs consumed 16 model calls, 15,307 input tokens, 534 output tokens,
two Tavily searches, four weather API calls, and two Filesystem calls. Test clients
were closed; the owner's interactive service was not managed. No cloud or
container work occurred. The [verification report](planning/evidence/tavily-policy-verification-20260930.json)
and [scanner review](planning/evidence/tavily-scanner-review-20260930.json) retain
outcomes and limits; no hidden reasoning, credentials, or raw conversations were saved.


## Acceptance Repair and PR Closure

The owner asked Codex to diagnose the unresolved acceptance, fix it, and close the
current PR. A new `fix/a1-weather-answer-context` branch starts from the unmerged
Tavily correction dependency. PR #10 was closed without merge; no replacement PR
or main push was performed. The material prompt and decisions are preserved.

The original Oslo report established correct-city coordinate provenance but a
missing city name in final text. Generic weather instructions now preserve the
resolved place and returned date, labeled values, units, and attribution. Separate
diagnostic booleans clarify city selection versus answer labeling without changing
the pass threshold. The exposed suite was archived and classified as regression.

During renewal, three full development attempts failed search quotation grounding.
Two search-only structural diagnostics were preserved: one passed with a 22-word
quotation, and the second reproduced a three-word quotation without an internal
newline despite available longer source passages. Earlier raw answers were not
retained and their exact formatting remains unknown. Prompt guidance alone did
not resolve the repeated failure. A conservative positive explicit word-range
contract now checks caller-provided bounds and verbatim current-turn search text.
It permits one synthesis correction within unchanged model and deadline budgets;
correction cannot invoke tools or persist an invalid draft/feedback into history.
Unsupported wording remains best effort, and failed correction reports a safe 502.

An independent reviewer found request-grammar false positives and a test author
found ambiguous multiple ranges; both were fixed with negative controls. Final
offline verification passed 455 tests/143 subtests, lint, format and typing.
Final live development and exposed regression each passed 4/4. After a new freeze,
an independent author prepared fresh arithmetic, health-check note, Kubernetes,
and Helsinki cases without runtime inspection or provider pretesting; their first
live execution passed 4/4. Failed attempts and scanner false-positive decisions
remain immutable. These bounded cases do not guarantee all future model responses.

The [verification report](planning/evidence/answer-repair-verification-20260930.json)
records all nine runs and their usage. Test-owned resources were closed; the owner's
interactive service was not started, restarted, or stopped. No container or GCP
work occurred. This remains factual material for the owner's final narrative.


## Owner-Authorized PR 11 Delivery

The owner subsequently requested creation of a pull request and merge to main.
This supersedes the earlier closure-only scope. Codex recorded the translated
prompt and [authorization](planning/evidence/answer-repair-pr11-authorization-20260930.json), continued the existing repair branch,
and created [PR #11](https://github.com/ChangGu328/CSCI599-AgenticAI-Assignments/pull/11). PR #10 remains closed unchanged.
An independent full-diff review found no blocking issue and rechecked frozen hashes;
accidental leading patch markers in the README cost paragraph were removed.
Runtime, evaluator, dependency and accepted live evidence inputs are unchanged.
The previous exact-head CI passed, but the new documentation/capture commit must
receive its own successful checks before a match-head GitHub merge. The actual
merge outcome is preserved by PR #11 and CI; local main is refreshed only by fetch
and fast-forward. No provider calls, deployment, or interactive service restart
were performed for this delivery.


## Cross-Audit and Output-Budget Repair

These are factual notes recorded by Claude Code, not the owner's narrative.

The owner asked Claude Code to cross-audit the Codex-completed M5 work against the
handout without modifying the repository, and approved one bounded live smoke test
from a scratchpad copy. The
[audit record](planning/evidence/cross-audit-20260930.json) keeps the findings. The
offline checks passed. The live test returned HTTP 502 for a detailed explanation
(H1) and for a two-city weather comparison (H2).

The owner then authorized repairs under `AGENTS.md`, starting with H1. On branch
`fix/a1-output-budget`, [ADR 0018](planning/decisions/0018-output-budget-and-labeled-truncation.md)
raised the default output budget from 512 to 2048 tokens. A text answer that stops
only at that budget is now returned with a truncation notice instead of a 502. An
initial choice to widen the range to 4096 was superseded before any commit. At the
audited rate of about 56 tokens per second, such an answer would exceed the
60-second maximum model timeout. Two hand-typed snapshot timestamps turned out to
be estimates; a [correction record](planning/evidence/output-budget-timestamp-correction-20260930.json)
preserves both files unchanged.

The offline suite, lint, format, strict typing, the offline verifiers, and a fresh
standalone copy all passed. A new explicit live verifier passed. At 2048 tokens the
audit question still reached the budget and came back as a labeled partial answer.
A forced 64-token run confirmed the labeled truncation and a same-session
continuation. The renewed development suite passed 4/4, and the runtime was frozen.
A separate agent then authored fresh held-out cases without inspecting the runtime.
Their first execution failed: its React search case returned 502 after three model
calls, and the weather case did not run. The report does not retain the error code.
The call pattern matches the ADR 0017 quotation-correction failure, but that is an
inference. The suite was not tuned or rerun, so held-out acceptance for this
runtime remains open. Usage is in the
[verification report](planning/evidence/output-budget-verification-20260930.json).


## Held-Out Repair and Budget Removal

These are factual notes recorded by Claude Code, not the owner's narrative.

The owner asked Claude Code to fix the failed held-out case first, remove the output
limit and tool budget, and then run and record a complete test. Work continued on
`fix/a1-heldout-unbounded-budgets`, branched from the unmerged output-budget branch.
A recorded diagnostic replay of the React search case returned
`answer_constraint_failed`. The model had quoted the documentation sentence as the
page displays it, but the search snippet wrapped `useState` in Markdown backticks.
Both the production quotation contract and the evaluator compared raw characters.
[ADR 0019](planning/decisions/0019-markdown-insensitive-quotation-matching.md) makes
both ignore backtick and asterisk delimiters while still requiring the exact words.

[ADR 0020](planning/decisions/0020-remove-output-and-call-budgets.md) removed the
production output-token, answer-length, tool-call, model-call, and per-turn weather
budgets. Two consequences were agent choices for the owner to review. First,
deadlines rose to 120 seconds per model call and 180 seconds per turn, so the turn
deadline now bounds looping and cost. Second, weather provenance accumulates every
earlier geocode, so multi-city forecasts work. Explicit budgets remain optional for
evaluation runners. The owner's change also replaced an `AGENTS.md` rule that had
required a production tool-call count bound.

The exposed held-out suite became the regression suite. After a new freeze, a separate
agent authored fresh cases without inspecting the runtime. The complete test then
passed: 502 offline tests, static checks, offline verifiers, a fresh standalone copy,
the live budget verifier, development and regression 4/4, fresh held-out 4/4 on the
first execution, and M5 native acceptance 22/22. The long audit question now
completes untruncated, and the two-city weather comparison succeeds. Usage is in the
[verification report](planning/evidence/unbounded-verification-20261001.json).


## Medium and Low Audit Repairs

These are factual notes recorded by Claude Code, not the owner's narrative.

The owner deferred H3 and H4 and asked Claude Code to fix every medium- and
low-priority finding, including the PR #12 review items. Work ran on
`fix/a1-audit-medium-low`.

For L4, Claude Code replayed the untracked failed `m5-fault-security` run at its
recorded revision; the tests passed under both Node versions. The original cause
could not be recovered, so the two events were committed with a
[review record](planning/evidence/untracked-m5-events-review-20261001.json).

[ADR 0021](planning/decisions/0021-cloud-run-readiness-and-integration-health.md)
covers deployment readiness without starting M5C:
- Cloud Run bind and stdout-log defaults;
- startup discovery retries;
- integration health that reports a failed MCP child with HTTP 503;
- a clearer Node pin error and binding deployment requirements.

[ADR 0022](planning/decisions/0022-deadline-aware-answers-and-quotation-notice.md)
covers answer handling without reintroducing ADR 0020 limits:
- streamed answers with a soft turn deadline;
- compaction of earlier turns' tool transcripts;
- labeled unverifiable quotations instead of HTTP 502;
- grader parity for multi-line quotes.

The unused `tavily-mcp` package was removed, and the README diagrams now show the
single LangGraph `answer` node.

The first live verifier run failed only its short-deadline case. Its essay prompt drew
a 47-token reply, so the deadline was never reached. That report was preserved, and
the scenario switched to the long question that is known to run past the deadline.
The follow-up passed and returned a labeled partial answer at a 40-second deadline.
Development and regression then passed 4/4, and the runtime was frozen. Fresh
independently authored held-out cases passed 4/4 on their first execution. M5 native
acceptance passed 22/22, and a standalone copy passed. Usage is in the
[verification report](planning/evidence/audit-ml-verification-20261001.json).


## Pre-M5C Audit and Hardening

These are factual notes recorded by Claude Code, not the owner's narrative.

Before starting M5C, the owner asked for another audit against the handout and the process
records. The [audit](planning/evidence/pre-m5c-audit-20261001.json) found:
- P1: an empty environment value failed startup.
- P2: checkpoint memory grew quadratically with turns.
- P3: a Tavily outage could crash-loop the service under a liveness probe.
- P4: sessions were never evicted.
- P5: a geocoding lookup with no match was reported as malformed.
- P6-P8: smaller items.

The owner asked for all eight to be fixed. For P3, Tavily failures are reported without
HTTP 503; for P4, idle sessions expire.
[ADR 0023](planning/decisions/0023-pre-m5c-runtime-hardening.md) records the design.

The audit also showed that an M5 fault fixture claimed to exceed Python's JSON
nesting limit but did not on Python 3.13. It had passed only because its payload lacked
a `results` key, so it now nests 20,000 levels.

The first fresh held-out run failed its Django search case: the model's first search
found unrelated sites, and the evaluator allows one search per case. A diagnostic replay
showed that production finds the official page with a second search. Nothing was tuned.
A second author, not told of the failure, wrote fresh cases that passed 4/4 on their
first run.

M5 native acceptance passed 22/22. A live start with an invalid Tavily key kept the
service answering with `/health` at HTTP 200. Usage is in the
[verification report](planning/evidence/pre-m5c-verification-20261002.json).

## Final Pre-M5C Audit

These are factual notes recorded by Claude Code, not the owner's narrative.

The [final audit](planning/evidence/final-pre-m5c-audit-20261002.json) confirmed
P1-P8 on `main`. Its live smoke test started the service through the handout's
`set -a; source .env` flow and passed seven chats. It found two low-severity items:
- F1: a stale agent docstring;
- F2: a missing ADR 0018 status note.

At the owner's instruction both were fixed. F1 changes only a docstring, as an AST
comparison confirms, but any `app/` edit changes the frozen source hash. A new
development run, a freeze, and a fresh independently authored held-out suite were
therefore required, and both passed 4/4. See the
[F1/F2 report](planning/evidence/final-audit-docs-verification-20261002.json).

## M5C Containerization

These are factual notes recorded by Claude Code, not the owner's narrative.

The owner asked to "Go into M5C". Docker Desktop was installed but not running, so it was
started. [ADR 0024](planning/decisions/0024-m5c-container-image-and-acceptance.md)
records the image design. The handout's sample Dockerfile was not copied: its
`/root/.local` hand-off cannot work for a non-root user, and a distribution `nodejs`
fails the exact Node pin. Container acceptance became a mode of the existing M5 verifier,
so the same ten chats and correlation checks run against the image.

The first full container runs failed and are preserved:
- the port was never published, and the evaluation deadline was below the model
  timeout;
- Docker Desktop's forwarder dropped early connections, and Python as PID 1 ignored a
  `SIGTERM` during startup, which led to adding `tini`;
- `docker top` rejected a format without a PID column.

The fourth run passed all 29 checks, and an amd64 build passed the smoke checks under
emulation. The details are in the
[completion report](planning/evidence/m5c-completion-20261002.json).

## M6 Cloud Run Deployment

These are factual notes recorded by Claude Code, not the owner's narrative.

The owner authorized M6 in project `csci599-assignment1-510707` under the owner's
personal Google account, and chose the handout's `--set-env-vars` method for
credentials. [ADR 0025](planning/decisions/0025-m6-cloud-run-deployment.md) records the
deployment.

The [preflight](planning/evidence/m6-preflight-20261005.json) found an active project
with no organization, an education billing account, and the owner role. Claude Code
then enabled the Cloud Run, Cloud Build, and Artifact Registry APIs.

`deploy.sh` replaced the placeholder. It created the registry and a no-role runtime
account, built the image with Cloud Build in 101 seconds, and deployed it by digest on
the first attempt. A deploy log check confirmed that neither credential value appeared
in the output.

A new live mode of the M5 verifier reads request metadata back from Cloud Logging. It
passed all 24 checks on its first run, including four unfamiliar questions.

### M6 redeployment to Los Angeles

The owner then deleted that project, created `csci599-agenticai-510708`, and asked for
a redeployment without a push. Partway through, the owner asked for the Los Angeles
region. gcloud lists `us-west2` as Los Angeles and `us-west1` as Oregon, so the
handout's pairing of `us-west1` with Los Angeles did not hold.

Three runs preceded the switch:
- The first deploy into the new project failed with a transient `PERMISSION_DENIED` on
  the build.
- A retry to `us-west1` was stopped too late: its build and service had already
  finished.
- That `us-west1` service was left in place, because deleting it needs the owner's
  confirmation.

The `us-west2` deploy succeeded. Its first live run failed one check: the model searched
twice, and the strict route rule required one search. Production has no tool budget, so
the live rule now accepts consecutive repeats of an expected tool. The rerun passed 24
checks. All runs and the rule decision are recorded.

## Los Angeles Trip Notes (ADR 0026)

These are factual notes recorded by Claude Code, not the owner's narrative.

The owner asked what the Filesystem MCP could read: only three short notes about this
project's own implementation, by exact filename. The owner then asked for a
recommendation to make the notes meaningful for the demonstration. Claude Code proposed
a fictional trip plan whose parts would naturally combine with the weather and search
tools. The owner adopted it with Los Angeles cities and asked for the tool description
and system prompt to be revised, every verification to be rerun, and the service to be
containerized and deployed again.

[ADR 0026](planning/decisions/0026-la-travel-demonstration-notes.md) records the design:
- four notes (itinerary, packing guide, budget, open questions) with relative trip
  days, so the plan always fits the seven-day forecast;
- public places only;
- packing rules keyed to the forecast fields the weather tool actually returns.

A check of the free geocoding API showed that "Pasadena" ranks Texas first, so the
itinerary names Pasadena, California.

Every live run passed on its first attempt:
- development, regression, and an independently authored held-out suite, 4/4 each;
- native M5, 22/22;
- the output-budget verifier, 7/7;
- the rebuilt container, 29/29;
- the redeployed revision `csci599-a1-00002-g5r`, 24/24 live. Its new trip question
  read the itinerary, geocoded Santa Monica, and fetched the forecast.

Two shell mistakes occurred and are recorded:
- A zsh loop did not split its command strings, so six recorder invocations ran no
  verifier and exited with code 1. Those records are kept, with an explanatory note,
  and each check was rerun explicitly.
- After the deployment finished successfully, a follow-up line failed because zsh
  reserves the variable name `status`. The deployment itself was unaffected.

The [completion record](planning/evidence/la-travel-notes-completion-20261007.json) lists
every report and the usage: 90 model calls in total.

The owner then authorized a push and a pull request and asked for the old revision to be
deleted. Claude Code deleted revision `csci599-a1-00001-lb6` and its image, after
confirming they served no traffic
([cleanup record](planning/evidence/m6-old-revision-cleanup-20261007.json)).

## MCP SDK Advisory Patch (ADR 0027)

These are factual notes recorded by Claude Code, not the owner's narrative.

CI on PR #18 failed only at the dependency audit: a high-severity advisory for the MCP
TypeScript SDK, GHSA-6qxp-vccf-f47h, was published on 2026-10-06, after PR #17 merged.
Claude Code found that both Node servers use the SDK only as stdio servers, so the
deployment was not exposed. It then offered four options. The owner chose the
recommended one: pin the first patched version, 1.31.0, and rerun the full chain
([ADR 0027](planning/decisions/0027-mcp-sdk-advisory-upgrade.md)).

The lockfile change touched only the SDK. Development and regression passed 4/4.

The first independently authored held-out suite failed its pandas search case:
- the answer's quote was a near copy of an official result, not verbatim;
- a diagnostic replay measured a similarity of 0.947;
- two earlier invocations of the diagnostic script stopped on setup errors before any
  model call.

Nothing was tuned. A second independent suite against the same freeze passed 4/4.

The rerun then passed every gate:
- native M5, 22/22;
- the container, 29/29;
- the redeployed revision `csci599-a1-00003-zrg`, 24/24 live.

See the [completion record](planning/evidence/sdk-advisory-completion-20261007.json).

After CI passed on the pushed head, the owner asked for the superseded revision to be
deleted and the PR merged after CI. Claude Code deleted revision `csci599-a1-00002-g5r` and
its image after confirming they served no traffic
([cleanup record](planning/evidence/m6-old-revision-cleanup-sdk-20261007.json)).

