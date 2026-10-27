# ADR 0033: A Higher-Limit Tavily Key, One More Full Live Run, and a Coordinator Push

- Captured at (UTC): 2026-10-27T07:58:56.536325+00:00
- Status: accepted by explicit owner decisions, relayed by the coordinating
  session. The pre-flight call is this session's design.
- Relevant milestone: M4. Checks T-ORCH-07, T-MCP-03 (live part), T-MCP-04 (M4
  part).
- Source: [owner decisions](../prompts/2026-10-27T075856Z-m4-higher-limit-tavily-key-and-coordinator-push.md).
- Supersedes, in part:
  [ADR 0032](0032-m4-post-only-429-recovery-and-full-rerun.md) decision 2. The
  coordinating session, not this one, pushes `a2/m4-supervisor-agents`, posts the
  exact-head comment, and merges PR #29.

## Context

Two of the four full live runs on query set v3 failed on the same call:

- `4035e3f`: `m4-live-20261027T052455Z.json`;
- `cf01932`: `m4-live-20261027T074910Z.json`, even with the ADR 0030 retry.

In both, the first Tavily call of the development queries, in web-research,
returned HTTP 429. Later calls in the same runs succeeded. The owner then
replaced the Tavily key with one on a higher limit.

## Decision 1: one more full run with the new key, no code changes (owner)

- The Tavily credential in the assignment's `.env` file was replaced by a key on
  a higher limit. This is recorded as a fact only; nothing about the key is
  recorded.
- Production code and the live-check tool stay as at `cf01932`. This decision
  adds only records.
- The full live suite runs once on the current head with `--max-usd 0.50`. If the
  pre-run estimate exceeds USD 0.50, or any criterion fails, the session stops and
  reports. If the first Tavily call fails with an auth error, the session stops
  without retrying.
- A passing run supersedes `ed6bc15` as M4's live evidence; every earlier file
  stays unchanged.

## Decision 2: the coordinator pushes (owner)

This session does not push and does not post a PR comment. After a passing run, it
writes the superseding completion record and runs the full ADR 0005 exact-head
set on the final head. It then drafts the PR comment outside the repository and
stops. The coordinator verifies, pushes only `a2/m4-supervisor-agents`, comments,
and merges.

## Design: a pre-flight Tavily call (agent design)

The live-check tool runs all of its Tavily calls and graph turns in one process.
It cannot stop after its first Tavily call without a code change, which decision 1
rules out. So, before the suite, one `tavily_search` runs through the production
`TavilyMCP` client from a script outside the repository. It uses one Tavily credit
and no LLM call, and it prints only the outcome status and error kind. The suite
starts only if that call succeeds. An auth failure stops the session.

## Consequences

- One more paid live run, of up to USD 0.50, plus one Tavily credit for the
  pre-flight call.
- Whether the earlier 429s came from the old key's limit is not shown by any
  record. A passing run only shows that the suite passes with the new key.
