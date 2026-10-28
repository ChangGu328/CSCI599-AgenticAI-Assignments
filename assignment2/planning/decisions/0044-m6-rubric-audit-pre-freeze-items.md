# ADR 0044: Pre-Freeze Items from the Rubric Gap Audit (M6)

- Captured at (UTC): 2026-10-28T01:25:00Z
- Status: The items fixed here are the coordinator's routing of its rubric gap audit
  of d528e58 (G3, G4, G16, G36, G40, G44, G65, G74, and the G6 dispositions). G1/G68,
  G70/G78, G60, and G84 are the owner's decisions of 2026-10-27T23:45:48Z. The
  designs, the API contracts, and the proposed defaults are this session's.
- Relevant milestone: M6, before the freeze (a later code change would void the
  frozen held-out suite). Requirements ORCH-05, ORCH-07, MCP-07, REL-01, REL-03,
  DEP-05, DEP-06, UI-07, SEC-01.
- Sources: [owner decisions](../prompts/2026-10-27T234548Z-rubric-audit-decisions.md);
  [coordinator routing](../prompts/2026-10-28T001528Z-m6-rubric-audit-pre-freeze-items.md);
  the audit, committed unchanged as
  `planning/evidence/rubric-gap-audit-d528e58-20261027.md`.
- Snapshots: `m6-test-plan-before-adr0044-20261028.md`,
  `m6-test-plan-after-adr0044-20261028.md`; the G65 snapshots are listed in
  `m6-correction-g65-traceability-20261028.md`.

Every fix follows the P1 to P15 rules: a test that fails on d528e58 (a git archive
with only the new test file copied in), fault-matrix or probe coverage where it
applies, and a recorded regression power (`m6-regression-power-v4-20261028.json`).

## Decision 1: the coordinator's pre-freeze fixes

| Item | Commit | Change | Fails on d528e58 |
| --- | --- | --- | --- |
| G36 | `892c1c1` | Every credential setting drops surrounding whitespace; a whitespace-only key is not configured | 17 of 18 (the 18th is a control) |
| G16 | `2c8f61a` | Route reasons never state a size the call does not know ("about 0 tokens"); the Summary rule reports the size and no longer offers it as the cause. Rules and tiers unchanged | 6 of 10 |
| G74 | `631c52a` | With `K_SERVICE` set and in-process memory, `/health` reports conversation memory degraded with a plain note | the Cloud Run test (the Firestore control also fails there, for an unrelated reason) |
| G40 | `71f2445`, `3bd8c26` | A failed background warm-up discovery degrades Tavily without the 60 s retry window, so the first request discovers again | the warm-up test (the audit's probe A); fault-matrix startup states updated |
| G65 | `f103ced` | Traceability test checks row milestones against exit checks and the MILESTONES lists, and rejects a split range; lists, SEC-03, and two TEST_PLAN wordings corrected (correction record) | 4 of 9 |
| G44 | `d851b33` | A Tavily call cut off by the agent's tool time limit is an `mcp_tool_call` (status `timeout`) and is disclosed as a failed web search | 1 of 1 (the audit's probe B) |
| G4 | `ed2bb67` | The supervisor and finalize steps catch their own errors: default route, or the fallback answer streamed after a reset and stored; `agent_errors` entries | 2 of 2; two fault-matrix rows |
| G3 | `bf97c27`, `fb99fdf` | The checkpoint keeps sources without their text; the message bound counts UTF-8 bytes; the Firestore saver refuses a value above 1,000,000 bytes before writing anything (`StateTooLarge`, a failed `state_save`) | 3 of 4; emulator `oversize_turn` passed |

The G3 work found a gap in the test network guard: gRPC connects in its own C core,
so one run of a draft offline test sent one anonymous request (placeholder project,
no credential, no conversation data) to Firestore's public endpoint, which rejected
it. The guard now refuses non-loopback gRPC channels (`26a5251`; an event records
the incident).

## Decision 2: the owner's four changes

- **G1/G68, loop guard (`21af799`).** After `AGENT_MAX_TOOL_ROUNDS` tool rounds, an
  answer round follows with the tools still bound, but nothing it asks for runs. An
  agent that answers there gives an ordinary answer (`answered`, no loop-guard
  Notes). Only a request the guard really cuts is traced `not_run` with the notice and
  a Notes line (ADR 0025 stays visible); if that message has no text, one last call
  without tools writes the answer, so the routine case adds no call. Acceptance
  check: the page's real-time example and ordinary corpus, summary, and data queries,
  with doubles that use all 3 rounds and then answer (5 of 5 fail on d528e58). The
  proposed AGENTS.md loop-guard sentence of ADR 0025 ("a loop guard always ends in an
  answer and is visible in the trace and the answer's Notes") still awaits the owner;
  with this change it holds for every guard that cuts a request.
- **G70/G78, Summary Agent (`da7021b`).** It has `tavily_extract` through the same
  Tavily MCP client and summarizes a page the user gives, cited as [W#] (1 Tavily
  credit per extraction); it summarizes text pasted into the message without a tool,
  attributed "(your text)". The supervisor's rule 2 and the finalize rule 8 name both
  cases. 3 of 3 fail on d528e58. GT-16 and GT-17 join run 2.
- **G60, reload continues the session (`893e3ad`).** `GET
  /api/sessions/{session_id}/messages` returns the stored conversation (user and
  assistant messages, each answer with its citations, at most 40 messages and 20,000
  characters each, redacted): 200 `ok` or `empty`, 422 `invalid_request`, 503
  `memory_unavailable` or `service_unavailable`. Unknown, expired, and evicted
  sessions are `empty`; Reset makes a new ID first, so nothing of the old session is
  restored. Session `a2-m6-ui` builds the page side (sessionStorage, restore on load,
  Reset clears it). 9 of 9 fail on d528e58, including the reload-then-follow-up check.
- **G84, usage limits (`41d991f`).** `RATE_LIMIT_TURNS_PER_HOUR` (60 per sliding hour
  per client address; the first `X-Forwarded-For` hop on Cloud Run) and
  `DAILY_SPEND_LIMIT_USD` (5.00 per UTC day, from the `llm_call` trace costs). A
  refused turn gets HTTP 429 with `Retry-After` and `{error: rate_limited |
  spend_limit_reached, message, retry_after_seconds}` before any stream; a running
  turn always finishes; 0 turns a limit off. `/health` `usage_limits` is degraded
  only while the ceiling is reached, with `state` `ok`, `near_limit` (80%), or
  `limit_reached`. 6 of 6 fail on d528e58; two fault-matrix cells.

The two API contracts were sent to the coordinator for `a2-m6-ui` (side-session
note `m6-api-contracts-history-and-limits-20261028.md`, amended once so that
`usage_limits.status` follows the other components' `ok`/`degraded`).

Proposed defaults that M8 confirms with the owner: 60 turns per hour per client and
USD 5.00 per UTC day.

Risks stated with these changes:
- The first `X-Forwarded-For` hop is whatever a client sends if it sends its own
  header, so the turn rate is a courtesy bound; the spend ceiling is the hard one.
- Both counters are per instance: with N instances the effective ceiling is N times
  USD 5.00.
- G1/G68 and G70/G78 change prompts (the answer round's note, the Summary,
  supervisor, and finalize prompts), so live behavior changes before the freeze.
  The held-out run and the GT run happen only after the freeze, on these prompts.

## Decision 3: the per-process session gate (G6, G39, G66, G83), disposition only

- Residual risk: the one-turn-per-session gate is in process. With more than one
  instance, a Stop followed by a resend can reach another instance while the first
  turn is still finishing (at most the 5 s cancel wait, final-review R7). Both turns
  then save a checkpoint from the same parent; the later one wins, so one turn's
  memory can be lost. There is no crash and no wrong answer in that turn; the critic
  rates it a nit.
- Options weighed: Cloud Run session affinity (cheap and best effort, in
  `deploy.sh`); a per-session Firestore lease document (create-if-absent with an
  expiry, in a transaction), which adds a transaction to every turn and its own
  failure modes (a lease left by a crashed instance must expire before the session
  works again); a conditional write on the parent checkpoint in `aput`, which the
  LangGraph saver contract does not define, so the conformance suite cannot check it.
- Disposition: no code in M6. A lease is not worth its new failure modes for a nit
  before the freeze. M8 deploys with `--session-affinity`, and the architecture
  document states the residual risk in its durable-state section.

## TEST_PLAN changes (between the snapshots above)

- T-UI-07: a reload restores the conversation and a follow-up uses it; a reload after
  Reset restores nothing of the old session; a usage-limit refusal shows its message.
- T-STATE-01: an oversize turn is a reported `state_save` failure, never a failed
  turn; after a reload a follow-up uses the earlier turn.
- T-REL-01: the orchestration steps' own errors and the usage limits join the matrix.
- T-REL-03: the usage limits; an agent that uses every tool round and then answers
  ends `answered` with no loop-guard Notes; only a guard that cuts a request adds a
  Notes line.
- Section 10: GT-16 (summarize a page by URL), GT-17 (summarize pasted text), and
  GT-18 (reload, then a follow-up). The run-2 plan `evaluation/m6/grader_tasks.json`
  (v2) adds them, uses the page's real-time example button for GT-03 with the
  pre-registered criterion that it ends `answered` without loop-guard Notes, and has
  15 paid turns (estimate USD 0.55 to 0.90, cap 1.00).

## Consequences

- The freeze follows these commits and the merge of `a2/m6-ui-fixes`, which must
  include the page side of G60 (restore on reload) and render the G84 refusal.
- M8: `--session-affinity`, `STATE_BACKEND=firestore` asserted on every deploy (G74),
  the CPU settings and warm-up readiness (G40), and the confirmed limit defaults.
