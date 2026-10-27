# ADR 0030: A Bounded Tavily 429 Retry and One More Full Live Run

- Captured at (UTC): 2026-10-27T05:31:50.903501+00:00
- Status: accepted by explicit owner decision, relayed by the coordinating
  session. The details under "Design" are this session's, within that decision.
- Relevant milestone: M4. Requirements MCP-07, REL-01; checks T-ORCH-07, T-MCP-04
  (M4 part), T-SEC-03.
- Source: [owner decision](../prompts/2026-10-27T053150Z-m4-tavily-429-retry-and-rerun.md).
- Supersedes, in part:
  - [ADR 0026](0026-m4-review-fixes.md), the Tavily failure model. An HTTP 429 is
    retried once before it counts as a failure.
  - [ADR 0029](0029-m4-audit-fixes-t-mcp-04-split-and-replacement-live-run.md)
    decision 2. M4's live evidence is the run that follows this change, not the
    `4035e3f` run.
- Partly superseded by:
  - [ADR 0031](0031-m4-linear-marker-regex-and-delta-audit-fixes.md): a 429 is
    also detected through an httpx response hook, the state is rechecked after the
    wait, and the wait is capped at run time instead of by a settings validator;
  - [ADR 0032](0032-m4-post-only-429-recovery-and-full-rerun.md): only a POST
    answered with 429 counts.

## Context

The replacement full live run at `4035e3f`
(`../evidence/m4-live-20261027T052455Z.json`) passed every check except one. In
the web-research turn, Tavily returned HTTP 429 for two of three `tavily_search`
calls, and the turn failed `no_agent_errors`. Every later Tavily call in that run
succeeded, so the 429s were short-lived. A grader using the deployed service can
hit the same limit.

## Decision (owner)

Add one bounded retry for HTTP 429 to the Tavily client, with offline tests. After
a short wait, run the full live suite once on the final head with `--max-usd
0.50`. If the pre-run estimate exceeds USD 0.50, or any criterion fails, stop and
report before any further spend.

## Design

- **What is retried.** Only HTTP 429 from a `tools/call`: an HTTP response with
  status 429, or a 429 status in a JSON error object inside a successful tool
  result. Every other status is not retried, including Tavily's plan-limit codes
  432 and 433, auth errors, 5xx, timeouts, and connection errors. Discovery
  (`tools/list`) is not retried; it keeps its own retry delay.
- **How many times.** `TAVILY_RATE_LIMIT_RETRIES` (default 1; 0 turns the retry
  off; at most 1).
- **How long it waits.**
  - With a Retry-After value (an HTTP header, or a `retry_after` field in the
    error object), the client waits that long.
  - Without one, it waits a fixed 1.5 seconds.
  - It never waits longer than `TAVILY_RATE_LIMIT_MAX_WAIT_SECONDS` (default 10).
  - The whole call, including the wait and the retry, stays within
    `TAVILY_CALL_TIMEOUT_SECONDS` measured from its start. Inside an agent turn,
    it also stays within the tool call's deadline, which the agent loop derives
    from the turn deadline.
  - If the wait would leave less than 2 seconds for the retry inside those
    limits, there is no retry. The client returns the 429 failure at once
    instead of waiting past the deadline.
- **Breaker counting.** A call is one call, however many attempts it makes. A 429
  followed by a success counts as a success. A 429 that fails again counts as one
  failure toward `TRANSIENT_FAILURE_THRESHOLD`, with the last attempt's kind.
- **Trace.** The `mcp_tool_call` event gains `attempts`, the number of requests
  sent: 0 when the breaker is open, otherwise 1 or 2. It also gains
  `waited_seconds`. The status detail stays fixed text with the HTTP status.
  There is no URL, header value, or key.
- **Settings.** The two settings are additive and documented in
  `.env.example`. (Superseded by ADR 0031: the validator below was removed,
  because it rejected configurations that were valid before; the wait is capped
  at run time at the call timeout minus 2 seconds.) Validation requires the
  maximum wait to be shorter than the
  call timeout.

## Alternatives considered

- **Retry at the agent level (let the model call again).** That spends a model
  round, counts toward the tool-round limit, and still records an agent error.
- **Retry 432 and 433 too.** These are plan-usage limits that do not clear in
  seconds, so a retry only delays the failure.
- **More than one retry.** This was not chosen by the owner, and it would stretch a
  turn that is already slow (M6 input).
- **Wait part of a long Retry-After, then retry.** The server asked for a longer
  wait, so an early retry is likely to fail again.

## Consequences

- One more production change in M4 (`src/mcp/tavily.py`, `src/agents/agent.py` for
  the tool-call deadline, `src/agents/tools.py` for the trace fields,
  `src/config.py`, `.env.example`). The offline checks run again on a clean tree
  before the live run.
- A 429 retry can add up to `TAVILY_RATE_LIMIT_MAX_WAIT_SECONDS` to a turn.
- M6 records that Tavily returned 429s during a normal-volume live run. M8 checks
  the account's plan and rate limits before deployment.
