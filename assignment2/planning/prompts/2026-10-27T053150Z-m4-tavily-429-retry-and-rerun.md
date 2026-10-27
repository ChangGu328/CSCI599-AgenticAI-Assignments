# Owner Decision: Add a Bounded Tavily 429 Retry, Then Rerun the Full Live Suite

- Captured at (UTC): 2026-10-27T05:31:50.903501+00:00
- Source: project owner, through a structured question in the coordinating Claude
  Code session, relayed to this M4 session on 2026-10-27. This session did not see
  the original exchange.
- Capture mode: the coordinator's English translation of the selected option and
  of the option text shown to the owner, as relayed. The Chinese original is not
  copied into the repository. The steps paraphrase the coordinator's message.
- Relevant milestone: M4. Requirements MCP-07, REL-01; checks T-ORCH-07, T-MCP-04
  (M4 part), T-SEC-03.
- Authority: explicit owner decision. It approves one more production code change
  in the Tavily client and pre-approves one full live run with a hard cap of
  USD 0.50.
- Working branch: `a2/m4-supervisor-agents`, head `440953b`.
- Context: the replacement full live run at `4035e3f`
  (`../evidence/m4-live-20261027T052455Z.json`) failed one criterion. Tavily
  returned HTTP 429 for two of the three `tavily_search` calls in the
  web-research turn.

## Decision (coordinator's translation)

Selected option: "Add a 429 retry, then rerun (recommended)".

Option text shown to the owner (coordinator's translation): add one bounded retry
to the Tavily client. It honors Retry-After, backs off briefly, retries once, and
never exceeds the per-call time limit. Add offline tests. Then, after a short
wait, rerun the full suite once with a USD 0.50 cap. Graders may hit rate limits
on the deployed service too, so this is more robust. The cost is one more
production code change.

## Steps (paraphrase)

1. In `src/mcp/tavily.py`, retry exactly once on HTTP 429, including a 429 inside
   a successful tool result.
   - Wait for Retry-After when the server sends it, capped so that the retry
     still fits in `TAVILY_CALL_TIMEOUT_SECONDS` and in the turn deadline.
     Otherwise use a short fixed backoff of about 1 to 2 seconds.
   - A 429 retried successfully counts as no failure. A 429 that fails again
     counts as one failure toward the consecutive-failure breaker, not two.
   - Trace the retry inside the `mcp_tool_call` event (attempts and seconds
     waited), with no secrets.
   - Do not retry any other status.
   - Add `TAVILY_RATE_LIMIT_RETRIES=1` and `TAVILY_RATE_LIMIT_MAX_WAIT_SECONDS` to
     the settings and `.env.example`; both are additive.
   - Offline tests: a 429 then success; two 429s; a Retry-After larger than the
     remaining time (no wait past the deadline); the 429-in-result shape; breaker
     counting; and a sentinel-key leak check on the retry path.
2. Update `docs/sections/orchestration.md` and the ADR text, then run every
   offline check on a clean tree.
3. Wait a few minutes after the last Tavily call. Then run the full live suite once
   on the final head with `--max-usd 0.50`.
   - If the pre-run estimate exceeds USD 0.50, stop and report.
   - If any criterion fails, stop and report before any further spend.
   - The `4035e3f` run's evidence stays unchanged and is superseded.
4. If the run passes:
   - write the superseding completion record, with every correction from the
     audit decision and the full live spend history;
   - run all exact-head local checks on the final head;
   - stop for push and PR approval.

## Notes for later milestones (paraphrase)

- M6 inputs: Tavily returned HTTP 429 during a normal-volume live run.
- M8 should check the account's plan and rate limits before deployment.
- The coordinator is asking the owner to look at the Tavily dashboard.

## Still open

The AGENTS.md loop-guard sentence (ADR 0025) still needs the owner's direct
confirmation in this session.
