# ADR 0015: Tavily Uses the Shared Tool Budget

- Status: accepted owner-directed local correction after M5. The shared production
  call budgets were later removed by [ADR 0020](0020-remove-output-and-call-budgets.md).
- Captured UTC: 2026-09-30T06:54:20.792108+00:00.
- Owner prompt: [remove the Tavily cap](../prompts/2026-09-30T065420Z-remove-tavily-search-cap.md).
- Branch: `fix/a1-tavily-search-policy`.
- Starting revision: `3e79398114bbbeb1519103598390c74db972419d`.
- Supersedes: ADR 0011's production one-Tavily-search-per-turn policy only.

## Context and decision

A reported chat failed after one successful Tavily call because the model selected
a second search. Remove the production per-Tavily counter and its fatal
`search_call_limit` path. Permit repeated searches in sequential model rounds or a
validated tool batch. They consume the same shared tool/model budgets as other
tools. Default shared limits remain three tools and four model calls per turn,
with the same request deadline. Tavily has no additional per-tool count ceiling.
This scope does not remove shared budgets, per-search result/input/output limits,
weather limits, session limits, or upstream account constraints.

## Alternatives and consequences

Raising the hard-coded Tavily count would leave a separate arbitrary ceiling;
removing every shared resource bound would exceed the requested specific change.
The selected policy enables follow-up searches while preserving bounded execution.
Costs can increase because a request can now spend its shared budget on searches.
An exhausted shared budget still returns a controlled error; graceful budget
synthesis is a separate behavior change and is not claimed here.

## Validation and evidence

Add deterministic HTTP/graph regressions for multiple searches, transcript and
metrics preservation, failed-search follow-up, and shared-budget exhaustion.
Use locked local regression, lint, formatting, typing, and the applicable evidence
checks. Do not start or restart the owner's interactive service. Historical M3-M5
reports, prompts, events, hashes, and observed call counts remain immutable.
Evaluation-only paid-call budgets remain explicit and separate from production.
Any renewed held-out acceptance must use a new runtime freeze and independently
authored suite; old live acceptance does not verify this changed source.
