# ADR 0029: M4 Audit Fixes, the T-MCP-04 Split, and the Replacement Live Run

- Captured at (UTC): 2026-10-27T05:07:39.400273+00:00
- Status: decisions 1, 2, and 5 accepted by explicit owner decisions, relayed by
  the coordinating session. Decisions 3 and 4 are this session's design for the
  fixes that decision 2 orders.
- Relevant milestones: M4; M5 and M6 (decision 1).
- Source: [owner decisions](../prompts/2026-10-27T050739Z-m4-audit-partials-t-mcp-04-split-and-defect-fixes.md).
- Supersedes, in part:
  - [ADR 0025](0025-m4-loop-guards-latency-sse-and-rerun.md) decision 1. A call
    that is not run now also gets a Notes line, not only a `not_run` trace event.
  - [ADR 0028](0028-m4-spend-guard-and-split-live-evidence.md) consequences. M4's
    live evidence becomes one full run at the final head; the two-run verdict is
    kept and superseded.
  - [ADR 0023](0023-m4-supervisor-agents-and-shared-mcp.md) Section 6, as far as it
    implies that M4 proves T-MCP-04 in full.
- Partly superseded by:
  - [ADR 0030](0030-m4-bounded-tavily-429-retry.md), decision 2: M4's live
    evidence is the full run after the 429 retry (`ed6bc15`), not the `4035e3f`
    run;
  - [ADR 0031](0031-m4-linear-marker-regex-and-delta-audit-fixes.md), decision 3:
    a group left open at the end must follow the group grammar, the stream holds
    trailing whitespace and group prefixes, and the patterns are linear.

## Context

The coordinator's completion audit of `ebb1b5c` confirmed most M4 exit checks but
found four partial results:

- T-MCP-04 was recorded as passing clauses that M4 cannot show. M4 has no app
  start and no `/health` endpoint. The live "mid-request" case was the invalid-key
  401, which Tavily returns inside a successful tool result after a successful
  discovery, under a new label.
- T-RAG-08 had two citation-trace defects (D1, D2).
- The loop-guard Notes requirement was not met for calls dropped by the
  calls-per-round limit (D3).

## Decision 1: split T-MCP-04 (owner)

| Clause | Milestone | Where it is checked |
| --- | --- | --- |
| A Tavily failure (invalid key, unreachable host, server error, 429, hang, `isError`, a 401 inside a successful result, a transport drop after discovery) is captured, the turn still answers with a notice, and `dependency_status` reports Tavily degraded | M4 | Offline graph and client tests with the labeled in-process MCP server; the live invalid-key turn |
| The app starts with Tavily unavailable, and `GET /health` reports degraded with HTTP 200 | M5 | With `main.py` and `/health` |
| A genuine live mid-request failure (discovery succeeds, then a transport or 5xx failure during `tools/call`), and an unreachable host with a full graph turn plus a `dependency_status` reading | M6 | The fault matrix |

`TEST_PLAN.md`, `MILESTONES.md`, `milestones.json`, and `REQUIREMENTS.md` (MCP-07
and REL-01) change after before snapshots, and after snapshots follow. M4 records
T-MCP-04 as passed at the graph and dependency-status level only.

## Decision 2: fix, then one replacement live run (owner)

- Fix D1 to D3 and the cleanup items in M4. Run every offline check on a clean
  tree.
- Then run the full live suite (query set v3, unchanged) once on the final head
  with `--max-usd 0.50`. If the pre-run estimate exceeds USD 0.50, or the run
  fails any criterion, stop and report before any further spend.
- The new report replaces the `fc91ec9` plus greeting verdict
  (`m4-live-verdict-20261027.json`) as M4's live evidence. Every earlier file stays
  unchanged.

## Decision 3: citation-trace fixes (agent design)

- D1: the final `citation_check` reports every invalid marker of the final answer,
  including those the stream filter removed before a citation repair. A repair
  adds valid markers only, so it never clears that list.
- D2, long groups: the stream filter holds a marker group that has begun (`[`, a
  source letter, and a number, followed only by marker characters) until it
  closes or the stream ends, however long it is. Other text that only might start
  a marker keeps the 48-character hold limit. Holding delays text; it never drops
  or truncates it.
- D2, unterminated marker at the end: a marker group still open when the answer
  ends (for example `[W2`) is checked like a closed group. A valid marker is
  closed (`[W2]`); an invalid one is removed and listed. The streaming filter and
  `check_markers` use the same rule. In the middle of the text, an unclosed `[`
  stays plain text, because it is not a marker.
- D2, discarded attempts: when a provider fallback discards a streamed attempt
  (`token_reset`), or the final call fails after streaming part of an answer, the
  invalid markers removed from that attempt are listed in the final
  `citation_check` as `discarded_invalid_markers`.
- These rules also close the "removed and traced" clause of M2's T-RAG-05 and
  RAG-04 for the graph's answers. M2's own records are not edited.

## Decision 4: visible dropped calls and other cleanup (agent design)

- A round whose calls pass `AGENT_MAX_TOOL_CALLS_PER_ROUND` keeps its `not_run`
  events and adds one notice per round, naming the dropped tools; the notice
  becomes a Notes line.
- A call to a tool the agent does not have, or with invalid arguments, keeps its
  `not_run` event and also becomes an `agent_errors` entry (`error_kind`
  `tool_not_run`), which the Notes disclose. The agent's result becomes
  `partial`.
- A worker failure outside the agent loop (state setup or result assembly) and any
  exception in the finalize call are captured like other failures. The worker
  returns a `failed` result; finalize shows the fallback answer.
- The `mcp_discovery` event reports the discovery attempt itself (outcome, tools,
  error kind), recorded by the client when it discovers, not the client state
  after the call that triggered it.
- Live tool: `--combine` refuses a query ID that more than one report ran; reports
  record the commit and dirty flag at the start of the run, and the combine
  verdict records its own commit; every turn keeps the full (redacted, ASCII)
  answer and the content keys matched, with their positions.

## Decision 5: corrections in a superseding completion record (owner)

A new completion record supersedes `m4-completion-20261027.json` and states:

- the T-MCP-04 scope from decision 1. The live "mid-request" case was the
  invalid-key 401 inside a successful result, after a successful discovery;
- `facb9c4` failed one test in the standalone export, fixed at `ebb1b5c`;
- the `fc91ec9` run's own result was `passed: false`, because the greeting was
  skipped;
- the failed foundation checks recorded at `479bf31` and `e2a2199`, and the dirty
  flags on the v4 recorder runs;
- that the USD totals exclude Tavily credits.

## Alternatives considered

- **Keep T-MCP-04 whole in M4 with test doubles for `/health`.** Rejected by the
  owner: M4 has no app, so the clause would be simulated.
- **Raise the 48-character hold limit only.** A longer limit still lets a longer
  group through untraced; holding an open group until it closes has no such gap.
- **Treat an unclosed `[S1` in mid-text as a marker.** It would rewrite ordinary
  bracketed text (for example `[S3 bucket]`), so only the end of the answer is
  treated this way.
- **Make every dropped call an agent error.** A call dropped by the per-round limit
  is a loop guard working as designed (ADR 0025), so it is a notice. An unknown
  tool or invalid arguments is a model error, so it is an agent error.

## Consequences

- M5 and M6 each gain a T-MCP-04 part. Moving a clause never counts as passing it.
- A live turn with an invalid tool call now fails the `no_agent_errors` criterion
  instead of passing silently. No earlier live run had a `not_run` call.
- The replacement run costs up to USD 0.50. The fc91ec9 run cost USD 0.405 at
  nearly the same production code.
