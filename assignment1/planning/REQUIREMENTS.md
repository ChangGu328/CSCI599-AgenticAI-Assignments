# Requirements and Rubric Traceability

Requirement source: the Fall 2026 *CSCI 599 Assignment 1 - Tool-Using Agent with MCP
Integration* handout, sections 2-7. The handout is external read-only reference
material. The deadline must be obtained from Brightspace.

This matrix preserves planned release criteria and links completed local evidence
below. No runtime criterion is satisfied merely by being listed here. Add actual
code paths, test-run paths, revisions, and release evidence as implementation
proceeds. IDs remain stable when wording is refined.

## Graded requirements

| ID | Criterion | Weight | Acceptance condition | Planned verification | Milestone |
| --- | --- | --- | --- | --- | --- |
| MCP-01 | Server manifests | Part of 25% MCP | At least two separately configured servers are reachable at runtime | T-MCP-01, T-MCP-02 | M3 |
| MCP-02 | Genuine protocol | Part of 25% MCP | `tools/list` and `tools/call` execute against each configured server | T-MCP-01, T-MCP-02, T-MCP-03 | M3 |
| MCP-03 | Argument schemas | Part of 25% MCP | Invocations match each tool's declared JSON Schema | T-MCP-04 | M3 |
| ERR-01 | Connection failures | Part of 25% MCP | Unavailable or interrupted transport produces a controlled outcome | T-ERR-01 | M5 |
| ERR-02 | Tool execution errors | Part of 25% MCP | Valid calls that fail at the server are recognized and handled | T-ERR-02 | M5 |
| ERR-03 | Invalid responses | Part of 25% MCP | Malformed or schema-invalid responses do not crash the agent | T-ERR-03 | M5 |
| AGENT-01 | Semantic tool choice | Part of 25% reasoning | Appropriate tools are selected from query meaning, not keyword routing | T-AGENT-01, T-AGENT-04 | M4 |
| AGENT-02 | No-tool responses | Part of 25% reasoning | Queries that need no external tool can be answered directly | T-AGENT-02 | M4 |
| AGENT-03 | Multi-step reasoning | Part of 25% reasoning | A suitable task chains at least two genuine dependent tool calls | T-AGENT-03 | M4 |
| MEM-01 | Native memory | Part of 20% memory | Framework checkpointer or equivalent stores conversation state | T-MEM-01 and code review | M2 |
| MEM-02 | Same-session persistence | Part of 20% memory | At least two turns share context during one running instance's lifetime | T-MEM-01, T-MEM-03 | M2, M6 |
| MEM-03 | Session isolation | Part of 20% memory | Request session ID maps to the correct independent memory context | T-MEM-02 | M2, M6 |
| MEM-04 | Actual historical recall | Part of 20% memory | Follow-up questions refer accurately to earlier turn content | T-MEM-01 | M2, M6 |
| DOC-01 | Complete README | Part of 20% quality | Verified setup, run, deploy, and cost disclosure are present | T-DOC-01 | M7 |
| DOC-02 | Three accurate diagrams | Part of 20% quality | System, looped tool flow, and deployment/config flow match the code | T-DOC-02 | M7 |
| QUALITY-01 | Readable source | Part of 20% quality | Clear names, minimal duplication, no dead code or debug debris | T-QUALITY-01 and review | M2-M7 |
| DOC-03 | Substantive process log | Part of 20% quality | Four required sections, actual tools, 200-300-word narrative, 2-3-sentence reflection | T-DOC-03 | M7 |
| LIVE-01 | General working live URL | Part of 20% quality | Cloud Run handles reasonable unfamiliar queries at grading time | T-LIVE-01, T-AGENT-04 | M6 |
| EXTRA-01 | Third MCP server | 10% additional servers | Three total servers support real discovery and invocation | T-MCP-03 | M3 |
| EXTRA-02 | Additional-server rationale | Part of 10% additional servers | README explains the third server's useful role | T-DOC-01 | M7 |

The five rubric weights are 25%, 25%, 20%, 20%, and 10%, for 100% total. Three
servers cover the full rubric; the additional-server criterion is not a separate
bonus. Three tools exposed by one server do not count as three servers.

## Verified M2 local evidence

The [2026-09-25 production HTTP report](evidence/m2-http-local-20260925.json) records
all local checks passing against `main.py` and the real `gpt-5.6-sol` provider. It
retains source/dependency hashes and versions, six model requests, 744 input tokens,
126 output tokens, one process instance, and verified process cleanup. It contains
no raw conversations or credentials.

| Requirement | Current implementation and evidence | Remaining boundary |
| --- | --- | --- |
| API-01 | [HTTP application](../app/api.py), [offline contract tests](../tests/test_api.py), and the real report's valid responses plus seven invalid-request cases | Integrated tools and cloud HTTP acceptance remain M3-M6 |
| MEM-01 | [ConversationAgent](../app/agent.py) compiles one graph with native `InMemorySaver`; [graph tests](../tests/test_agent.py) inspect native state and object reuse | Instance-lifetime storage only; no durable-memory claim |
| MEM-02, MEM-04 | Real report passes A/B storage and exact random-marker recall across interleaved turns | Repeat same-instance live recall in M6 |
| MEM-03 | Real report passes interleaved A/B recall and a new session with no prior marker; graph/HTTP tests inspect separated histories | Session IDs are routing keys, not authentication; live isolation remains M6 |
| AGENT-02 | Real report passes a general answer with zero tool calls in the M2 service | This historical baseline has no tools; the current M4 section adds no-tool selection with every MCP available |
| QUALITY-01, SEC-01 | Separated HTTP/graph/provider/settings/telemetry modules; [offline safety tests](../tests/test_settings_provider.py) and [probe controls](../tests/test_verify_m2.py) | These local checks do not complete full M5 security or final artifact/release review |

Controlled model failures, concurrency, cancellation, capacity, private telemetry,
and request bounds are exercised offline with explicit test doubles. These are
not claims of injected live-provider failures. The historical M2 implementation
exposes no MCP tools; the M3 implementation is tracked separately below. M1
compatibility evidence remains valid within its original bounded component scope
and is not relabeled as production integration.

## M3 replacement implementation and evidence

[ADR 0012](decisions/0012-open-meteo-replaces-course-resources.md) supersedes the
former third-server choice. The [gateway](../app/mcp_gateway.py) uses real MCP
discovery and invocation through the maintained adapter. Its target boundary exposes
one Filesystem read tool, two narrow Open-Meteo weather wrappers, and one Tavily
search tool. Tool inventory size does not restrict invocation count. Under
[ADR 0015](decisions/0015-tavily-shared-call-budget.md), Tavily may be selected
repeatedly within the shared tool/model/deadline budgets (call budgets later
removed by ADR 0020); see
[the full limit inventory](../docs/runtime-limits.md).
The [agent loop](../app/agent.py) gives the model their schemas and descriptions,
permits direct answers, and carries observed results into subsequent model calls.
The implementation does not route requests through keyword rules.

| Requirement | Replacement implementation and offline checks | M3 acceptance evidence / remaining gate |
| --- | --- | --- |
| MCP-01, MCP-02 | Gateway lifespan opens Filesystem and pinned `open-meteo-mcp-server@2.5.0` stdio clients plus the configured Tavily HTTP client; [gateway tests](../tests/test_mcp_gateway.py) cover genuine local discovery and bounded calls | [Offline](evidence/m3-open-meteo-offline-20260930.json) and [online](evidence/m3-open-meteo-online-20260930.json) replacement reports passed with cleanup verified |
| MCP-03 | Gateway enforces restrictive public and discovered JSON Schemas, translates only allowlisted weather arguments, and reconstructs bounded typed results | Offline schema/access checks and unit fault cases passed without an unintended live request |
| EXTRA-01 | Three distinct server configurations with genuine client transports; the community weather server is started from the exact installed package entry point | Online evidence called Open-Meteo geocoding and forecast plus Tavily; local-only evidence is not used for this criterion |
| EXTRA-02, ATTR-02 | [M3 guide](M3_MCP_INTEGRATIONS.md) explains the weather role and attributes `cmer81/open-meteo-mcp`, its MIT license, and Open-Meteo data | Final README completeness and current terms/attribution review remain M7 |
| API-01, QUALITY-01 | HTTP lifespan owns gateway/provider/graph; tool-loop and [concurrency tests](../tests/test_tool_concurrency.py) cover complete-turn commits, bounded attempts, request-local metrics, and isolated native history | [HTTP evidence](evidence/m3-open-meteo-http-20260930.json) correlated Filesystem, dependent geocode/forecast, and Tavily calls with seven bounded model calls |
| AGENT-01, AGENT-02, AGENT-03 | [Offline orchestration tests](../tests/test_tool_loop.py) exercise no-tool replies, dependent weather-result mechanics, and failure recovery using explicit doubles | Current real-model development and held-out behavior evidence is recorded below |
| ERR-01, ERR-02, ERR-03, SEC-01 | Gateway tests distinguish sanitized transport, server-tool, malformed-output, schema, non-finite-number, and oversize failures | These bounded M3 checks do not complete M5 fault injection, privacy, or full native safety acceptance |

The 2026-09-29 M3 reports remain immutable evidence for the superseded third-server
design and do not establish Open-Meteo acceptance. The new offline, online, HTTP,
and standalone reports record replacement source/dependency identities, real
weather calls where required, Tavily/model usage, and owned-process cleanup. No
container or GCP deployment is part of M3.

## Original M4 behavior implementation and acceptance evidence

This section records the original M4 freeze and results. M5 changed runtime
boundaries, so current behavior acceptance is renewed in the M5 section below;
the historical reports are preserved and are not relabeled as current inputs.

[ADR 0013](decisions/0013-m4-behavior-evaluation.md) defines four natural query
categories, substantive grounding criteria, bounded provider usage, and independent
held-out authoring after a verified runtime freeze. The
[verifier](../scripts/verify_m4.py) exercises the production FastAPI application and
lifespan using in-process ASGI requests, the actual OpenAI provider, and all three
real MCP servers. It does not establish socket-launcher, container, or cloud behavior.
The [grader](../scripts/behavior.py) observes actual calls transparently and stores
only structural verdicts and usage in reports. Production tool selection remains
semantic, with no keyword routing or evaluation-specific answers. A generic source
fidelity instruction requires exact returned URLs and quotations.

| Requirement | Implemented checks and actual development evidence | Remaining boundary |
| --- | --- | --- |
| AGENT-01 | The [accepted development report](evidence/m4-behavior-development-accepted-20260930.json) and [first held-out execution](evidence/m4-behavior-heldout-20260930.json) pass natural file, official documentation, and weather queries; every observed tool path and call outcome matches its case | Eight small acceptance cases do not establish general task reliability; fresh unfamiliar cloud variants remain M6 |
| AGENT-02 | Development and held-out arithmetic questions containing irrelevant weather/search keywords return the correct numbers with zero tool calls while all tools are available | These are bounded no-tool acceptance cases, not an unrestricted reasoning benchmark |
| AGENT-03 | Lisbon development and Tokyo held-out weather use coordinates from successful preceding geocode results in later model rounds; answers match live local dates, labeled maximum/minimum temperatures, Celsius, and attribution | The independently authored location/phrasing passed against frozen inputs; cloud recurrence remains M6 |
| QUALITY-01 | [Grader controls](../tests/test_behavior.py) and [verifier controls](../tests/test_verify_m4.py) reject false grounding, wrong dependencies, invalid suite/freeze inputs, excess usage, and unsafe evidence; the original M4 local suite passed 299 tests and 99 subtests; [standalone reproduction](evidence/m4-standalone-20260930.json) passed 298 tests, one expected skip, and 99 subtests | Current M5 results are below; final release evidence must match the delivered revision |
| OWNER-05, OWNER-06, OWNER-07, OWNER-09 | Prompt/decision records precede implementation; two failed development runs and the accepted follow-up remain immutable; the [freeze](evidence/m4-runtime-freeze-20260930.json) binds runtime, evaluator/helpers, dependencies, notes, model, and accepted evidence | Held-out execution verified the unchanged freeze; any future tuning informed by these cases requires a new experiment and independent acceptance set |

The [first development failure](evidence/m4-behavior-development-20260930.json)
records insufficient search grounding but lacks diagnostics for an exact diagnosis.
The [second failure](evidence/m4-behavior-development-followup-20260930.json)
records a returned-URL mismatch limited to a trailing slash. The successful third
run follows the generic citation-fidelity correction. Reports retain no raw
answers, queries, tool arguments/results, or hidden reasoning. The
[independent authoring review](evidence/m4-heldout-authoring-reviewed-20260930.json)
records a cancellation-specific search contract improvement before any held-out
execution, with frozen runtime and evaluator inputs unchanged. All four held-out
cases passed in their first live run with cleanup verified. Standalone foundation,
lint, formatting, typing, and offline M3/M4 checks passed. The
[scanner review](evidence/m4-scanner-review-20260930.json) found no candidate-snapshot
secrets and verified four exception-scope controls. M4 is complete locally;
GitHub delivery uses feature-branch pull requests after exact-head CI.
Full native safety and final release acceptance
remain separate gates.

## M5 safety and complete native acceptance

[ADR 0014](decisions/0014-m5-native-safety-acceptance.md) defines the current native
safety scope. The [M5 guide](../docs/m5-safety.md) documents implemented controls,
recovery limits, and separate offline/real-provider verification paths. Eight
real-protocol fault tests passed, together with current-runtime behavior renewal,
complete native HTTP/memory acceptance, and standalone reproduction. The
[completion report](evidence/m5-completion-20260930.json) records local acceptance;
GitHub exact-head CI and PR delivery remain separate checks. Historical M4 evidence
remains valid for its original frozen inputs.

| Requirement | Implemented M5 boundary and executable verification | Remaining acceptance boundary |
| --- | --- | --- |
| ERR-01 | [Real stdio fault tests](../tests/test_m5_faults.py) exercise startup EOF and interrupted calls through installed MCP discovery/invocation, bounded HTTP outcomes, and child cleanup | A no-tool follow-up proves service usability; a killed MCP child requires restart, not automatic reconnection |
| ERR-02 | The same protocol fixture returns genuine `isError: true`; the gateway emits `server_tool_error` and the agent supplies an error-status ToolMessage | Deterministic model explanations are offline evidence, not a guarantee of real-model wording for every failure |
| ERR-03 | Invalid JSON, SDK schema-invalid envelopes, and deeply nested JSON become controlled `invalid_tool_response` outcomes; subsequent healthy calls work | The tests cover named fault classes, not every possible malicious upstream implementation |
| SEC-01, T-SEC-02/03/04 | [Gateway](../app/mcp_gateway.py) restricts paths, tools, endpoints, fields, and location-name shapes; [agent](../app/agent.py) requires exact current-turn, earlier-round geocode candidates before forecast transport; [security tests](../tests/test_m5_security.py) force malicious attempted calls | Conservative public-place validation is not universal personal-data detection; application policy is not a host sandbox or universal prompt-injection defense |
| SEC-01, T-SEC-06 | [Telemetry](../app/telemetry.py) validates opened regular single-link files, rejects unsafe current/backup objects, preserves private rotation, and retains metadata only | Final tracked-content, evidence-export, archive, image, and cloud secret reviews belong to their respective release gates |
| API-01, MEM-01/02/03/04 | [Accepted native report](evidence/m5-native-online-followup-20260930.json) passes 22 checks, ten valid and seven invalid loopback requests against `main.py`, real OpenAI, and all three MCP servers; exact interleaved recall, fresh-session isolation, and previous-question recall pass | Instance-lifetime memory only; cloud recurrence and deployed identity remain M6 |
| AGENT-01/02/03 | [Renewed development](evidence/m4-behavior-m5-development-20260930.json) and [fresh held-out first execution](evidence/m4-behavior-m5-heldout-20260930.json) each pass all four grounding cases against the [M5 freeze](evidence/m4-runtime-freeze-m5-20260930.json), with [independent post-freeze authoring](evidence/m5-heldout-authoring-20260930.json) | Small local samples do not prove universal correctness; unfamiliar cloud tasks remain M6 |
| QUALITY-01, OWNER-02/05/06/07/09 | Full local regression passed 380 tests and 143 subtests; 87 formatted Python files and 17 typed sources passed; dependency audits found no known vulnerabilities; [standalone follow-up](evidence/m5-standalone-followup-20260930.json) passed 379 tests, 143 subtests, and one expected parent-mirror skip | Final staged/history/export secret scans, exact-head CI, and PR delivery are separate recorded checks; release packaging remains M7 |

The [initial native failure](evidence/m5-native-online-local-20260930.json) and
[query-contract correction](evidence/m5-native-contract-correction-20260930.json)
preserve the weather content failure without claiming its exact cause. The
[initial standalone bootstrap failure](evidence/m5-standalone-20260930.json) is
also retained. Measured M5 usage includes all four live attempts: 38 model calls,
35,167 input tokens, 1,279 output tokens, and 16 tool calls. The
[cost ledger](COST_LEDGER.md) links each original report.

Forecast provenance resets on every turn and cannot be borrowed from another
session or from stored conversation history. The boundary does not hardcode query
keywords or choose the model's tools. Tool failures and denied attempts consume the
existing finite budgets. M5C container and M6 cloud acceptance remain separate;
none of DEPLOY-01/02/03 is passed merely by local M5 completion.

## Required delivery and platform constraints

| ID | Requirement | Planned evidence |
| --- | --- | --- |
| API-01 | `POST /chat` accepts string `query` and `session_id`, returning string `response` | T-API-01 |
| DEPLOY-01 | Live Cloud Run deployment; localhost-only is insufficient | T-LIVE-01 |
| DEPLOY-02 | Read injected `PORT` and bind `0.0.0.0` | T-CONTAINER-01 |
| DEPLOY-03 | Slim multi-stage image with non-root final user | T-CONTAINER-02 |
| DEPLOY-04 | Deployed model is cloud accessible; no deployed Ollama | Deployment inspection |
| SEC-01 | Real API keys never enter source, image context, logs, or submission | T-SEC-01 and manual review |
| SUB-01 | Canonical unprefixed filenames and all required submission items | T-PACKAGE-01 |
| SUB-02 | Submission excludes `.env`, dependencies, virtual environments, and secrets | T-PACKAGE-01, T-SEC-01 |
| SUB-03 | Service remains available until grades are posted | Release operations record |
| ATTR-01 | Copied/adapted code is cited in source comments and process log | T-DOC-03 and review |
| ATTR-02 | External MCP projects are cited in README | T-DOC-01 |
| INTEGRITY-01 | Individual work; process account reflects the owner's understanding | Owner review of final deliverables |

## Additional owner requirements

These requirements are project decisions requested by the owner, rather than extra
claims about the grading rubric.

| ID | Owner requirement | Acceptance condition |
| --- | --- | --- |
| OWNER-01 | One private semester repository | Assignments remain separate in `CSCI599-AgenticAI-Assignments` |
| OWNER-02 | Self-contained Assignment 1 | Empty-directory reproduction works with only this directory |
| OWNER-03 | English-only deliverables | Submitted source, prose, data, prompts, and evidence are English |
| OWNER-04 | Assignment-local agent instructions | `../../CLAUDE.md` is usable without reading the parent directory |
| OWNER-05 | Traceable development | Requirements, decisions, work records, tests, and releases are linked |
| OWNER-06 | Automatic key process records | Commands routed through the workflow retain outcomes, including failures |
| OWNER-07 | Incremental delivery and code safety | Milestones advance only on verified acceptance evidence |
| OWNER-08 | Branch-only development | A fresh branch for each new stage or requirement; main changes only through PR merge, never Git push |
| OWNER-09 | Automatic material prompt/decision capture | Agents preserve reviewed English prompts and decisions without reminders, with immutable evidence and events |
| OWNER-10 | Final-stage cloud deployment | Complete native local M2-M5 and container M5C acceptance before GCP project setup and all deployment in M6; final Cloud Run rubric and M7 submission remain mandatory |
| OWNER-11 | Containerization after local completion | M2-M5 develop and verify the complete native application without Docker; M5C containerization starts only after M5 passes and must pass before M6 |

The owner-approved sequencing change is recorded in
[ADR 0008](decisions/0008-final-stage-cloud-deployment.md) and
[ADR 0009](decisions/0009-container-after-local-development.md). M2-M5 checks run
natively. T-CONTAINER-01/02/03 and image regression belong to M5C; deployed checks
and all GCP readiness remain M6 acceptance. DEPLOY-02/03 and the container security
requirements are retained. No grading criterion or weight changes with this schedule.

## Boundaries that prevent unnecessary scope

- Durable memory across instance replacement is not required.
- A frontend, multiple agents, a separate personal server, and a cloud database are
  not required by the proposed solution.
- Secret Manager and artifact digests are engineering choices to be validated;
  neither is evidence of functionality on its own.
- Private repository initialization does not mean the cloud service or assignment
  has been released.
- Foundation checks do not substitute for actual model, MCP, container, or cloud
  verification.

## Evidence completion rule

For every graded requirement, the release review must identify its implementation
and actual verification evidence. Record limitations or failures explicitly. Do not
replace missing evidence with a screenshot of a configuration file or an intended
architecture diagram.


## Current answer-contract repair

[The repair verification](evidence/answer-repair-verification-20260930.json) renews
AGENT-01/02/03 and QUALITY-01 behavior evidence on the changed runtime: final
development, exposed regression, and independently authored frozen held-out cases
each pass 4/4; offline validation passes 455 tests and 143 subtests. Weather context
guidance and conservative explicit quotation checking preserve semantic tool
selection. Correction is limited to one model call within existing budgets, with
no correction tool execution or invalid-draft checkpointing. Historical milestone
reports remain unchanged and verify only their recorded source. PR #10 is closed
without merge; subsequent owner-authorized delivery is tracked in [PR #11](https://github.com/ChangGu328/CSCI599-AgenticAI-Assignments/pull/11).
Deployment and final submission gates remain separate.

## Output-budget repair (ADR 0018)

[ADR 0018](decisions/0018-output-budget-and-labeled-truncation.md) addresses
LIVE-01 and AGENT-02 risk H1 from the [cross-audit](evidence/cross-audit-20260930.json).
Budget-limited text answers now return labeled HTTP 200 responses instead of 502.
Provider, agent, HTTP, and verifier tests cover accepted and rejected incomplete
shapes. The [targeted live check](evidence/output-budget-online-20260930.json) and
renewed development suite passed. The fresh
[held-out execution](evidence/m4-behavior-output-budget-heldout-20260930.json) failed
its search case, so renewed AGENT-01/03 held-out acceptance for this runtime remains
open. LIVE-01 still requires M6 Cloud Run evidence. See the
[verification report](evidence/output-budget-verification-20260930.json).

## Held-out repair and budget removal (ADR 0019 and ADR 0020)

[ADR 0019](decisions/0019-markdown-insensitive-quotation-matching.md) fixed the
held-out search failure diagnosed in
[the replay](evidence/heldout-search-diagnostic-20261001.json).
[ADR 0020](decisions/0020-remove-output-and-call-budgets.md) removed production
output and call budgets, addressing audit findings H1 and H2 for AGENT-02, AGENT-03,
and LIVE-01. Renewed development and regression passed 4/4. Fresh independently
authored [held-out cases](evidence/m4-behavior-unbounded-heldout-20261001.json) passed
4/4 on their first execution, closing the ADR 0018 held-out gate for this runtime.
[M5 native acceptance](evidence/m5-native-online-unbounded-20261001.json) passed 22/22.
LIVE-01 still requires M6 Cloud Run evidence. See the
[verification report](evidence/unbounded-verification-20261001.json).

## Medium and low audit repairs (ADR 0021 and ADR 0022)

[ADR 0021](decisions/0021-cloud-run-readiness-and-integration-health.md) addresses
DEPLOY-01 and DEPLOY-02 readiness and ERR-01 recovery (audit M1-M5). It adds the
Cloud Run bind and stdout-log defaults, startup discovery retries, and a 503 health
response when an integration fails. Real stdio EOF tests show that response.
[ADR 0022](decisions/0022-deadline-aware-answers-and-quotation-notice.md) addresses
LIVE-01 robustness (M6 and the PR #12 review items): labeled partial answers at the
soft deadline, transcript compaction, and labeled unverifiable quotations. The
documentation fixes for L1-L2 support DOC-02 and MCP-01. Fresh held-out cases passed
4/4 and [M5 native acceptance](evidence/m5-native-online-audit-ml-20261001.json)
passed 22/22. Container and Cloud Run evidence remain M5C and M6 work. See the
[verification report](evidence/audit-ml-verification-20261001.json).

## Pre-M5C hardening (ADR 0023)

The [pre-M5C audit](evidence/pre-m5c-audit-20261001.json) findings P1-P8 are resolved
by [ADR 0023](decisions/0023-pre-m5c-runtime-hardening.md):
- DEPLOY-01 and LIVE-01 readiness: an empty setting means its default, a Tavily
  outage no longer stops the service, and idle sessions expire.
- MEM-01: each session keeps only its latest native checkpoint.
- ERR-02: a geocoding lookup with no match is an empty result.
- LIVE-01: a failed quotation correction keeps the labeled draft.
- DOC-02 and DOC-03: the documentation now matches the code.

A [live run with an invalid Tavily key](evidence/tavily-degraded-start-online-20261002.json)
supports ERR-01 for a remote outage at startup.

The first fresh held-out suite failed its search case under the evaluator's one-search
cap, and that failure is preserved. A second fresh suite passed 4/4, and
[M5 native acceptance](evidence/m5-native-online-pre-m5c-20261002.json) passed 22/22.
Container and Cloud Run evidence remain M5C and M6 work. See the
[verification report](evidence/pre-m5c-verification-20261002.json).

## M5C container acceptance (ADR 0024)

DEPLOY-02 and DEPLOY-03 are verified locally:
- injected `PORT` with `0.0.0.0` binding;
- a digest-pinned multi-stage image with numeric non-root user 10001;
- an exec-form command under `tini`.

OWNER-11 is met: the container came only after native acceptance. The
[full container run](evidence/m5c-container-online-arm64-final-20261002.json) passed 29
checks and repeated API-01, MEM-02/03/04, AGENT-01/02/03, and MCP-01/02 behavior through
the image. ERR-01 and SEC-01 image checks passed in the arm64 and amd64 smoke runs.
DEPLOY-01, DEPLOY-04, and LIVE-01 remain M6 Cloud Run acceptance. See the
[M5C completion report](evidence/m5c-completion-20261002.json).

## M6 Cloud Run deployment (ADR 0025)

DEPLOY-01 and DEPLOY-04 are met. The live service
<https://csci599-a1-ulvog5uoha-uw.a.run.app> runs the M5C image by digest on Cloud Run in
`us-west1`, uses the cloud OpenAI model, and needs no authentication. The
[preflight](evidence/m6-preflight-20261005.json) recorded:
- the active project and its education billing account;
- the owner role, the enabled APIs, and region availability;
- the absence of an organization policy.

The [live acceptance run](evidence/m6-live-acceptance-20261005.json) passed 24 checks
against the public URL, with request metadata correlated from Cloud Logging:
- API-01, the HTTP contract and the seven invalid requests;
- MEM-02/03/04 within the single instance;
- AGENT-01/02/03 and MCP-01/02 across all three servers;
- LIVE-01, four unfamiliar questions.

ERR-01/02/03 fault injection stays native and container evidence, because faults are
not injected into the public service. Service availability through grading is an
ongoing obligation, and billed costs await the owner's billing check. See the
[M6 completion report](evidence/m6-completion-20261005.json).

## M6 redeployment to Los Angeles (ADR 0025 revision)

The owner deleted the first project and redeployed to `csci599-agenticai-510708` in
`us-west2`, which gcloud lists as Los Angeles. The current service is
<https://csci599-a1-ir4mkrsy5a-wl.a.run.app>.

DEPLOY-01, DEPLOY-04, LIVE-01, API-01, MEM-02/03/04, AGENT-01/02/03, and MCP-01/02 are
re-verified there by the
[follow-up live run](evidence/m6-live-acceptance-los-angeles-followup-20261005.json),
which passed 24 checks without authentication. An earlier run failed one strict-route
check, and its report is preserved. The first section's project and URL are now
historical. See the [superseding completion report](evidence/m6-completion-los-angeles-20261005.json).


## Los Angeles trip notes (ADR 0026)

At the owner's request, the bundled notes became a fictional four-day Los Angeles trip
plan, and the Filesystem tool description and the tool-enabled system instruction
describe it ([ADR 0026](decisions/0026-la-travel-demonstration-notes.md)). Every level
of acceptance was renewed on 2026-10-07, and each live run passed on its first attempt.
The [completion record](evidence/la-travel-notes-completion-20261007.json) links them.

| Requirement | Renewed evidence |
| --- | --- |
| MCP-01, MCP-02, EXTRA-01 | [Native M5](evidence/m5-native-online-travel-20261007.json) 22/22 and [live](evidence/m6-live-travel-20261007.json) 24/24, both with all three servers used and correlated |
| AGENT-01, AGENT-02 | [Development](evidence/m4-behavior-travel-development-20261007.json) and [regression](evidence/m4-behavior-travel-regression-20261007.json) 4/4; an [independently authored held-out suite](evidence/m4-behavior-travel-heldout-20261007.json) 4/4 on its single run after the [freeze](evidence/m4-runtime-freeze-travel-20261007.json) |
| AGENT-03 | The weather chain in every suite. The live trip question chained a note read, a geocode, and a forecast. The [output-budget run](evidence/output-budget-online-travel-20261007.json) chained the open-questions note and searches. |
| MEM-02, MEM-03, MEM-04 | Recall and isolation checks in native, [container](evidence/m5c-container-travel-20261007.json) 29/29, and live runs |
| DEPLOY-01, LIVE-01 | Revision `csci599-a1-00002-g5r` ([redeployment record](evidence/m6-redeploy-travel-20261007.json)) passed the live run without authentication |
| DOC-01, EXTRA-02 | The README describes the trip notes, example questions, and their tool paths |

The regression suite's file case now quotes a current note, because its exposed source
note was removed; its other three cases still replay the exposed suite. The
four-category evaluator does not grade cross-server trip chains; the live trip
question checks only tool use and success.

## MCP SDK advisory patch (ADR 0027)

CI's dependency audit failed on advisory GHSA-6qxp-vccf-f47h for the transitive
`@modelcontextprotocol/sdk` 1.30.1.
[ADR 0027](decisions/0027-mcp-sdk-advisory-upgrade.md) pins the patched 1.31.0. Because
the lockfile is a frozen input, the same requirements were renewed again, against
revision `csci599-a1-00003-zrg`:
- SEC-01 and QUALITY-01: npm audit and pip-audit report no known vulnerabilities, and
  the local gates pass.
- AGENT-01 to AGENT-03:
  - [development](evidence/m4-behavior-sdk-development-20261007.json) and
    [regression](evidence/m4-behavior-sdk-regression-20261007.json) passed 4/4;
  - the [first held-out suite](evidence/m4-behavior-sdk-heldout-20261007.json) failed
    its search case and is preserved with a
    [diagnostic](evidence/sdk-heldout-search-diagnostic-20261007.json);
  - a [second fresh suite](evidence/m4-behavior-sdk-heldout-second-20261007.json)
    passed 4/4.
- MCP-01/02, EXTRA-01, and MEM-02/03/04:
  [native M5](evidence/m5-native-online-sdk-20261007.json) passed 22/22 and the
  [container](evidence/m5c-container-sdk-20261007.json) 29/29.
- DEPLOY-01 and LIVE-01: [live](evidence/m6-live-sdk-20261007.json) passed 24/24.

The [completion record](evidence/sdk-advisory-completion-20261007.json) links every report.

## M7 final documentation and release status

M7 condensed the README for graders, moved the agent-written notes out of
`PROCESS_LOG.md` into [AGENT_DEVELOPMENT_NOTES.md](AGENT_DEVELOPMENT_NOTES.md), and
recorded the owner-reported OpenAI charge. The
[documentation review](evidence/m7-documentation-review-20261011.json) checks the README
sections and links, maps each diagram to the code, and records the process log's counts
and authorship.

| Requirement | Evidence | Status |
| --- | --- | --- |
| DOC-01 | README covers setup, local run, container, Cloud Run deployment, verification, limitations, and cost. The cost section gives usage by phase and the owner-reported OpenAI charge of USD 3.03. | Met |
| DOC-02 | Three Mermaid diagrams. Each parses and renders with Mermaid 11, and each element is mapped to the code in the documentation review. | Met |
| EXTRA-02, ATTR-02 | README explains why Open-Meteo is the third server and cites the three external MCP servers with versions | Met |
| ATTR-01 | `scripts/preflight.py` cites its one adapted line (the Tavily keyless header) in a source comment, and the README names it | Partly met: the owner declared `PROCESS_LOG.md` final without this citation, an owner-accepted deviation |
| DOC-03 | `PROCESS_LOG.md` has the four required sections. The narrative is 282 words. | Met, with an owner-accepted deviation: section 4 has four sentences by terminal punctuation, against the 2-3 the handout asks for |
| INTEGRITY-01 | The documentation review records the process log's authorship, and the owner declared the log final ([record](prompts/2026-10-11T234007Z-mark-m7-and-package.md)) | Met by owner confirmation |
| SUB-01, SUB-02 | A candidate ZIP of the tracked assignment files has the canonical names at its root and no `.env`, dependencies, virtual environments, Git metadata, or credential values. It was reproduced from an empty directory ([reproduction](evidence/m7-package-reproduction-20261011.json)). | Met; the final ZIP is built from the M7 completion commit |
| SUB-03 | Service available until grades are posted | Ongoing obligation |

### Final release status by graded criterion

The release is revision `csci599-a1-00003-zrg`, image
`sha256:b6db1ab9c4a1c69bae45b58f2f2484d556bdd20ec783c0e17cc20c2bac5b64e8`, built from
commit `39eca92` ([ADR 0027 completion](evidence/sdk-advisory-completion-20261007.json)).

| Criterion | Current evidence |
| --- | --- |
| MCP-01, MCP-02, EXTRA-01 | Three servers are discovered and called on every run: [native](evidence/m5-native-online-sdk-20261007.json) 22/22 and [live](evidence/m6-live-sdk-20261007.json) 24/24, with all three used and correlated |
| MCP-03 | Every call is validated against its wrapper schema ([gateway tests](../tests/test_mcp_gateway.py), [offline M3](evidence/m3-open-meteo-offline-sdk-20261007.json)) |
| ERR-01, ERR-02, ERR-03 | A real stdio fault server ([fault tests](../tests/test_m5_faults.py)); a [start with an invalid Tavily key](evidence/tavily-degraded-start-online-20261002.json); container [smoke](evidence/m5c-container-smoke-sdk-20261007.json) runs with no network and with a Tavily outage |
| AGENT-01, AGENT-02, AGENT-03 | [Development](evidence/m4-behavior-sdk-development-20261007.json), [regression](evidence/m4-behavior-sdk-regression-20261007.json), and [held-out](evidence/m4-behavior-sdk-heldout-second-20261007.json) suites at 4/4; live unfamiliar questions, including a note-to-geocode-to-forecast chain |
| MEM-01 to MEM-04 | Native `PruningInMemorySaver` keyed by `thread_id`; recall and isolation checks in the native, [container](evidence/m5c-container-sdk-20261007.json), and live runs |
| LIVE-01 | The public URL passed 24/24 without authentication |
| QUALITY-01 | 563 tests and 189 subtests, ruff, strict mypy, and CI on every pull request |
| DOC-01, DOC-02, DOC-03, EXTRA-02 | See the M7 table above |
