# ADR 0028: Per-Turn Spend Guard and M4 Live Evidence Split Across Two Runs

- Captured at (UTC): 2026-10-27T03:23:15.572810+00:00
- Status: accepted by explicit owner decision, relayed by the coordinating session.
- Relevant milestone: M4. Check T-ORCH-07 (live part).
- Source: [owner decision](../prompts/2026-10-27T032315Z-m4-spend-guard-fix-and-greeting-run.md).
- Supersedes, in part: [ADR 0026](0026-m4-review-fixes.md) row R9 (the pre-check
  rule). The mid-turn stop stays.
- Partly superseded by
  [ADR 0029](0029-m4-audit-fixes-t-mcp-04-split-and-replacement-live-run.md),
  consequences: M4's live evidence is one full run at the final head, and the
  two-run verdict is kept but superseded.

## Context

The full rerun at `fc91ec9` (`../evidence/m4-live-20261027T031628Z.json`) passed
every check that ran, but the pre-check skipped the greeting query. It used the
larger of the greeting's own estimate (USD 0.005) and the costliest earlier turn
(USD 0.099) as the expected cost, and 0.405 + 0.099 exceeded the USD 0.50 cap.

## Decision

1. The pre-check compares the spend so far plus each turn's own upper estimate
   with the cap. The mid-turn stop still ends a turn whose running cost would pass
   the remaining budget, so at most the call in flight can pass the cap.
2. `live_check --only <query id>` runs only the named queries, without the MCP
   checks or the degraded turn; its own verdict covers only those queries.
3. The greeting query runs once with `--max-usd 0.01`.
4. `live_check --combine <reports>` writes a combined verdict: it cites each report
   by path and SHA-256, takes each query's result from the run that ran it,
   recomputes the suite checks over the union, and records `git diff --stat`
   between the runs' commits for `src/`, which must show only
   `src/graph/live_check.py` changed. Existing evidence stays unchanged.

## Consequences

- M4's live evidence spans two runs at different commits whose production code is
  identical; the combined verdict proves it.
- If the greeting query fails, the session stops and reports.
