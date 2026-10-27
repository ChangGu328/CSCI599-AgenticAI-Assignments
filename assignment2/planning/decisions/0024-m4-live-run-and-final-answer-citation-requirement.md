# ADR 0024: M4 Live-Run Budget and the Final-Answer Citation Requirement

- Captured at (UTC): 2026-10-27T02:10:53.390261+00:00
- Status: accepted by explicit owner decisions, relayed by the coordinating
  session.
- Relevant milestone: M4. Checks T-ORCH-07, T-MCP-03 (live part), T-MCP-04 (live
  part); new RAG-10 and T-RAG-08.
- Source: [owner decisions](../prompts/2026-10-27T021053Z-m4-live-run-and-citation-requirement.md).
- Supersedes: [ADR 0023](0023-m4-supervisor-agents-and-shared-mcp.md) Section 9
  only, which was a proposal; it is now adopted as below. The rest of ADR 0023
  stands.

## Decision 1: live-run budget

- Run `python -m src.graph.live_check --online` once at a committed head, with
  `--max-usd 0.85` and a fresh `--report` path under `planning/evidence/`.
- The estimate is about USD 0.53 for about 45 LLM calls, priced with the table
  in `src/llm/pricing.py` (verified 2026-10-25), plus 6 to 10 Tavily credits.
  The tool stops before a turn once the estimated spend reaches the cap, so the
  worst case is about USD 1.00; it refuses a cap above USD 1.00.
- A later rerun on the final code needs its own budget report and approval.

## Decision 2: requirement RAG-10 and check T-RAG-08 (M4)

| Item | Text |
| --- | --- |
| RAG-10 | Every `[S#]` and `[W#]` marker in a finalized answer maps to a corpus chunk or web result read in that turn; any other marker is removed before the user sees it and listed in the trace. |
| T-RAG-08 | Feed the streaming and final checks valid, invalid, grouped, and partial `[S#]` and `[W#]` markers, and run a graph turn whose final answer contains invalid markers. Pass: every kept marker maps to a source read in the turn, and every invalid marker is absent from the streamed and stored answer and listed in a `citation_check` trace event. Mode offline; milestone M4. |

- Numbering follows the existing scheme: the RAG section ends at RAG-09 and the
  RAG checks at T-RAG-07.
- The rubric clause served is "Citations link generated answers back to source
  chunks" (Section 7.2), applied to the answer the user actually sees.
- `MILESTONES.md` lists RAG-10 and T-RAG-08 under M4, because the traceability
  test requires every check to be scheduled where the test plan assigns it.
  `milestones.json` is unchanged; its M4 acceptance text is not affected.
- The implementation and tests already exist from M4 (`src/agents/sources.py`,
  `src/graph/finalize.py`, `tests/app/test_agent_sources.py`).

## Alternatives

- Keep the behavior without a requirement: the check would not be traced to the
  rubric or audited in M10. The owner chose to add it.
- Schedule T-RAG-08 also in M8 as a live spot check: not part of the owner's
  instruction ("under M4"). M8's live checks still exercise the same code.

## Consequences

- M4's exit checks gain T-RAG-08. Its offline evidence already exists at
  `873a964`; it is rerun with the M4 checks on the final head.
- The traceability test must stay green after the plan edit.
