# Owner Decisions: Run the M4 Live Check; Add the Final-Answer Citation Requirement

- Captured at (UTC): 2026-10-27T02:10:53.390261+00:00
- Source: project owner, through two structured questions in the coordinating
  Claude Code session, relayed to this M4 session in a message the coordinator
  says it received at about 2026-10-27T02:10Z. This session did not see the
  original exchange.
- Capture mode: faithful English translations of the selected options, which
  were written in Chinese and are not copied into the repository. The question
  summaries and execution conditions paraphrase the coordinator's message; they
  are not the owner's words.
- Relevant milestone: M4. Checks T-ORCH-07, T-MCP-03 (live part), T-MCP-04 (live
  part); new requirement RAG-10 and check T-RAG-08 (ADR 0024).
- Authority: explicit owner decisions.
- Working branch: `a2/m4-supervisor-agents`, head `74307a0`.

## Decision 1: paid live run (translated)

Question (paraphrase): the M4 live run with an estimate of about USD 0.53, a
soft cap of USD 0.85, a worst case of about USD 1.00, a hard cap of USD 1.00,
and 6 to 10 Tavily credits. It covers Tavily `tools/list`, one search, and one
extract; the bad-key and unreachable-host checks; one degraded-web turn; and the
eight pre-registered development queries.

Selected option: "Run it now (recommended)".

Coordinator note (paraphrase): fixes from the live run or from the
coordinator's parallel code review will likely need one more live run on the
final code (about another USD 0.5, about USD 1 to 2 in total). That rerun needs
its own budget report before it runs.

## Decision 2: final-answer citation requirement (translated)

Question (paraphrase): add a requirement and a check that every `[S#]` or
`[W#]` marker in the final answer maps to a chunk or web page actually read in
that turn.

Selected option: "Approve adding it (recommended)". Add it to
`REQUIREMENTS.md` and `TEST_PLAN.md` under M4, numbered per the existing scheme,
with a record.

## Execution conditions (paraphrase of the coordinator's message)

- Record both decisions (prompt record, decision record, events) before acting
  on them. Keep the traceability test green.
- Run exactly the proposed command with `--max-usd 0.85` and a fresh `--report`
  path.
- After the live run, stop and report pass or fail per pre-registered
  criterion, the actual spend, the evidence path, and anything that failed,
  before writing the completion report, so live failures and the coordinator's
  review findings can be fixed together.
- State the test split exactly in the completion report. The coordinator's
  export run had 452 passed and 1 skipped (the semester ignore-policy mirror
  test, absent in an export); the worktree run had 453 passed.

## Effect

- ADR 0024 records both decisions. It supersedes ADR 0023 Section 9 (proposal)
  by adopting the requirement as RAG-10 with check T-RAG-08 under M4.
- `REQUIREMENTS.md`, `TEST_PLAN.md`, and `MILESTONES.md` change only after
  before-snapshots are saved; after-snapshots follow the edit.
- The live check runs once at a committed head with the approved cap.
