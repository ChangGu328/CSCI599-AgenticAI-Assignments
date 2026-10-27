# ADR 0025: Visible Loop Guards, the Non-Streaming Stall Fix, T-SEC-03 in M5, and the Live Rerun

- Captured at (UTC): 2026-10-27T02:43:08.950658+00:00
- Status: accepted by explicit owner decisions, relayed by the coordinating
  session. One part (the AGENTS.md sentence) awaits the owner's direct
  confirmation; see decision 1.
- Relevant milestones: M4; M5 (decision 3); M6 (decision 2).
- Source: [owner decisions](../prompts/2026-10-27T024308Z-m4-live-follow-ups-and-review-fixes.md).
- Supersedes, in part: [ADR 0023](0023-m4-supervisor-agents-and-shared-mcp.md)
  Section 3 item 4 (loop guards: now visible in trace and Notes) and the
  "Latency" risk (split between M4 and M6). The rest of ADR 0023 stands.
- Partly superseded by [ADR 0029](0029-m4-audit-fixes-t-mcp-04-split-and-replacement-live-run.md):
  according to the coordinator, the option the owner chose for decision 1 also
  said that dropped calls get an explanation in the answer's Notes. Every call
  that is not run now gets a Notes line as well as its `not_run` event.

## Decision 1: loop guards stay, and are visible

- `AGENT_MAX_TOOL_ROUNDS` (3) and `AGENT_MAX_TOOL_CALLS_PER_ROUND` (4) remain.
- Every tool call that is not run (over the per-round limit, not bound to the
  agent, or with invalid arguments) emits a `tool_call` trace event with status
  `not_run` and the reason.
- When an agent reaches its tool-round limit and must answer without tools, it
  adds a notice, which the final answer's Notes section shows.
- REL-03 and T-REL-03 now list loop guards (the hop limit and the two agent
  tool-loop limits) as allowed, documented bounds that always end in an answer
  and never cap an answer's length.
- Proposed AGENTS.md wording (not applied by this session): replace
  "Production keeps no hidden output-token or call budget. Bounds are input
  size, per-call timeouts, the turn deadline, and the hop limit, all
  documented." with "Production keeps no hidden output-token or call budget.
  Bounds are input size, per-call timeouts, the turn deadline, and loop guards
  (the hop limit and the agent tool-round and calls-per-round limits), all
  documented; a loop guard always ends in an answer and is visible in the trace
  and the answer's Notes."

## Decision 2: fix the stall in M4, tune latency in M6

- A non-streaming attempt (`ainvoke`, `astructured`) gets its own per-attempt
  bound, `LLM_ATTEMPT_TIMEOUT_SECONDS` (default 45), and never more than the time
  left. Settings validation requires that every provider of a tier can be tried
  inside the agents' window: three attempt bounds fit in `TURN_DEADLINE_SECONDS -
  FINALIZE_RESERVE_SECONDS`.
- This changes `src/llm/executor.py` (M3 code), approved by this decision; all
  M3 tests must stay green, and `docs/sections/llm-routing.md` is corrected.
- Measured time to first token in the first live run (M6 input): median about
  20 s over the eight development queries, maximum 41.9 s (one 22 s supervisor
  call), minimum 4.4 s (greeting). Source:
  `../evidence/m4-live-20261027T021252Z.json`.

## Decision 3: T-SEC-03 is also an M5 exit check

- `TEST_PLAN.md` lists T-SEC-03 under M4 and M5; `MILESTONES.md` adds it to M5's
  exit checks; `milestones.json` adds an M5 acceptance line for secret-free SSE
  frames.
- M4 records T-SEC-03 as passed for logs, trace events, and stream items, with
  the SSE part pending M5.

## Decision 4: one pre-approved live rerun

- After all fixes and a full offline pass on a clean tree, the live suite runs
  once with `--max-usd 0.50`. The tool checks, before every turn, that the spend
  so far plus that turn's estimate stays within the cap. If the pre-run estimate
  exceeds USD 0.50, the run does not start and the result is reported.
- The rerun uses a new, stricter query file (v2); v1 and its result stay
  unchanged.

## Consequences

- Plan files change only after before-snapshots; after-snapshots follow.
- Until the owner confirms the AGENTS.md wording, AGENTS.md and the amended
  REL-03 text differ on loop guards; this ADR records the owner's decision that
  governs.
