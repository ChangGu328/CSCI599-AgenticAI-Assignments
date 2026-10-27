# Owner Decisions on the M4 Live-Run Follow-Ups; Coordinator Review Findings

- Captured at (UTC): 2026-10-27T02:43:08.950658+00:00
- Source: project owner, through structured questions in the coordinating
  Claude Code session, relayed to this M4 session in one message on 2026-10-27.
  The same message carries the coordinator's code-review findings on `74307a0`.
  This session did not see the original exchange.
- Capture mode: the coordinator's English translations of the selected
  options, as relayed. The Chinese originals are not copied into the
  repository. Everything outside the quoted option labels paraphrases the
  coordinator's message.
- Relevant milestone: M4 (and M5 for decision 3, M6 for decision 2).
  Requirements REL-03, SEC-01, MCP-07, ORCH-05, RAG-10; checks T-REL-03,
  T-SEC-03, T-MCP-04, T-ORCH-07, T-RAG-08.
- Authority: explicit owner decisions (1 to 4). The review findings are the
  coordinator's; the owner's instruction is to fix all of them.
- Working branch: `a2/m4-supervisor-agents`, head `cefc6e1`.

## Decision 1: tool-loop guards (coordinator's translation)

Selected option: "Keep, but make visible (recommended)".

Effect (paraphrase): keep `AGENT_MAX_TOOL_ROUNDS=3` and
`AGENT_MAX_TOOL_CALLS_PER_ROUND=4` as loop guards. Every call that is not run
gets a `tool_call` trace event with status `not_run` and the reason; a forced
final round without tools adds a notice and a Notes line. Amend the AGENTS.md
sentence on hidden budgets and allowed bounds, and REL-03 and T-REL-03, to list
loop guards as an allowed, documented bound, through a superseding ADR.

## Decision 2: latency (coordinator's translation)

Selected option: "M4 fixes the stall; M6 tunes latency (recommended)".

Effect (paraphrase): in M4 fix only the correctness bug that a stalled provider
on a non-streaming attempt can use up the worker window before any fallback
(review finding R5). This touches the M3 executor, which this decision
approves. Overall time-to-first-token tuning stays in M6, with the measured TTFT
(median about 20 s, maximum 41.9 s) recorded as an M6 input.

## Decision 3: the SSE clause of T-SEC-03 (coordinator's translation)

Selected option: "Add it to M5 (recommended)".

Effect (paraphrase): schedule T-SEC-03 in M5 as well, with old and new
snapshots of the plan files. M4 evidence records T-SEC-03 as passed for logs,
trace events, and stream items, with the SSE part pending M5.

## Decision 4: live rerun budget (coordinator's translation)

Selected option: "Pre-approve (recommended)".

Effect (paraphrase): once all fixes are in and every offline check passes on a
clean tree, run the live suite once with a hard cap of USD 0.50 and no further
question. If the pre-run estimate exceeds USD 0.50, stop and report instead.

## Agreed fixes and review findings (paraphrase)

- F1 (Tavily 401 inside a successful tool result) and F2 (Data Agent answering
  PEP content from model knowledge, plus a supervisor rule) are agreed.
- Review findings to fix: R1 (concurrent Chroma opens on a cold start), R2
  (call-level Tavily failures and health), R3 (SQL truncation notice lost by
  clipping), R4 (turn-local markers in history), R5 (stall on non-streaming
  attempts), C1 (final answers that drop every marker; marker variants that
  bypass the check), R6 to R12, and seven lower-priority items to check and fix
  if real (log filter installation, untrusted web fields and URL schemes,
  credential-name matching in the redactor, a duplicate-delegation guard, health
  and disclosure gaps, the `next_agent` documented type, and evidence hygiene).
- Order: record the decisions; fix and test; update documents and ADRs; run all
  offline checks on a clean tree; author a new, stricter version of the live
  query set without editing v1; run live once (cap USD 0.50); write the
  completion report and the M4 complete event only if every exit check passes;
  rerun all local checks on the final head; stop for push and PR approval. If
  live fails again, stop and report before any further spend.

## Notes recorded by this session

- The start record `2026-10-27T011749Z-start-m4.md` calls its text a "faithful
  English translation". The coordinator asked to reword this as the
  coordinator's translation as relayed. That file is hashed evidence, so it is
  not edited; this note is the correction: its translation was supplied by the
  coordinator and relayed, as was the translation in
  `2026-10-27T021053Z-m4-live-run-and-citation-requirement.md`.
- The AGENTS.md amendment in decision 1 is not applied in this session.
  AGENTS.md is the agent-instruction file this session loads, and this session
  does not edit its own instruction files on another session's request. The
  proposed text is in ADR 0025 for the owner to confirm directly or to apply.
