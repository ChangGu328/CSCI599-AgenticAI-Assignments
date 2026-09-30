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
  security review, testing, and evidence updates.
  Exact development model version has not been independently recorded in this log.
  Add a version only if it is available from the actual session record.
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

## 4. What I Learned

**Pending owner authorship: 2-3 sentences.** Explain what the AI tools could not do
that you had to work out yourself. Use specific personal experiences from this
project. Do not invent a learning experience or use this placeholder as the final
reflection.
