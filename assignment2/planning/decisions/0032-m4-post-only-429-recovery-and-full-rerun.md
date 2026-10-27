# ADR 0032: POST-Only 429 Recovery, Marker-Rule Fixes, and a Full Live Rerun

- Captured at (UTC): 2026-10-27T07:36:09.091099+00:00. The prompt record was saved
  before any change. This ADR and its events were written after the fixes were
  made in the working tree and before they were committed.
- Status: decisions 1 and 2 accepted by explicit owner decisions, relayed by the
  coordinating session. Decisions 3 to 5 are this session's design.
- Relevant milestone: M4. Requirements RAG-04, RAG-10, MCP-07, ORCH-05; checks
  T-RAG-08, T-MCP-04 (M4 part), T-ORCH-05, T-ORCH-07.
- Source: [owner decisions](../prompts/2026-10-27T073609Z-m4-second-delta-audit-full-rerun.md).
- Supersedes, in part:
  - [ADR 0031](0031-m4-linear-marker-regex-and-delta-audit-fixes.md) decision 1
    (offline checks only), decision 3 (the end-of-answer grammar and the hold
    check), and decision 4 (how a lost status is filled in);
  - [ADR 0030](0030-m4-bounded-tavily-429-retry.md), for which responses count as
    a 429.

## Context

The coordinator's audit of `6441032` confirmed the B1 fix but found two blocking
issues.

1. `_lost_status` turned any recorded response with status 400 or above into
   the failure's status. That included the MCP client's GET event stream and its
   closing DELETE, which a stateful server may answer with 405. A hang became
   `http_error`, a dropped connection became `http_error`, so the breaker no longer
   cleared the cached tools, and a 429 on the GET stream could cause a retry. This
   session reproduced each case with a stateful MCP double.
2. Addendum item (h) inferred from the stored final answers that L1 did not fire
   and that no group held more than one marker. Those answers are the old
   filter's output, which closed open tails and split groups, so they cannot show
   that.

## Decision 1: one full live rerun (owner)

After all fixes and a clean offline run, the full live suite runs once on the
final head with `--max-usd 0.50`. If the pre-run estimate exceeds USD 0.50, or any
criterion fails, the session stops and reports before any further spend. The new
run supersedes `ed6bc15` as M4's live evidence; the old files stay unchanged.

## Decision 2: push pre-approval (owner, relayed)

The owner pre-approved a push of `a2/m4-supervisor-agents` (that branch only) to
update PR #29, and an exact-head comment, after the live run and the exact-head
checks pass. Merging is not included. This session had asked the owner directly
about pushing and that question is still open, so it asks the owner directly
before the push (AGENTS.md: ask before every push unless the owner authorized that
exact action in the current conversation).

## Decision 3: Tavily failure classification (agent design)

- The response hook records the request method with each status and Retry-After
  value.
- A failure whose status the MCP client lost is filled in only from a POST
  answered with 429. Any other recorded status never replaces the failure,
  including a 405 or 429 on the GET stream or the DELETE.
- An `httpx.HTTPStatusError` in a failure's exception chain counts only if it
  answers a POST.
- Tests use a stateful in-process MCP server with GET and DELETE answering 405,
  or GET answering 429. A hang stays a timeout. A dropped connection stays
  `connection` and clears the cached tools when the breaker opens, and the next
  call after the delay discovers again. A discovery timeout stays a timeout. A
  GET 429 never causes a retry, and a POST 429 is still retried.

## Decision 4: marker rules (agent design)

- **End of answer.** A group left open at the end may end in one dangling
  separator and/or letter cut off by the end, for example `[S9, S`, `[S9 to`,
  `[S1, S9,`, or `[S9-`. Its complete items are checked; an invalid one is
  removed and listed. `[S1 and S2 too` and `[S1 an` stay text. The pattern stays
  anchored and linear; the time-bound tests cover it.
- **Same characters everywhere.** Every marker pattern uses ASCII matching: the
  letters S and W in either case, ASCII digits, and ASCII whitespace. A
  character that Unicode case folding maps to S, such as U+017F, or a non-ASCII
  digit, is never a marker character. Before this change it could be one in the
  group pattern but not in the hold check.
- **Open tail first.** `check_markers` finds a group left open at the end in the
  answer as written, before it removes closed groups, as the stream filter does.
  An open group exposed by removing a trailing group stays text in both.
- **Repair streaming.** The citation repair streams exactly the text the stored
  answer gained. When the streamed answer was empty, the stored answer starts
  with `Sources:` and the stream sends the same.
- **Linear stream filter.** The filter classifies a held tail incrementally.
  - A held group of 90,000 characters fed 3 characters at a time takes 0.06 s,
    down from 2.5 s.
  - A 30,000-character whitespace prefix takes 0.009 s, down from 1.1 s.

## Decision 5: other fixes and records (agent design)

- A failure of a worker's `node_end` trace emit no longer discards the agent's
  result or its recorded errors.
- A correction record (with an event) states what the `ed6bc15` report can and
  cannot show:
  - B1 rests on the equivalence test;
  - L1 and M1 were not observable, which is why the owner chose a full rerun;
  - the history path's isolation comes from `live_check.py`, not from the report;
  - there are three M1 cases.
- ADR 0030 and ADR 0031 gain back-references and corrected text, with snapshots
  and an event.
- The next offline report states the current status of every exit check.

## Alternatives considered

- **Keep recovering any status of 400 or above and exclude 405.** Other side-request
  statuses would still mislabel failures. Only a POST 429 has a defined meaning
  here (ADR 0030).
- **Drop the response hook.** A 429 on `notifications/initialized` would again be
  classified `unknown` and never retried.
- **Accept only complete items at the end.** A truncated `[S9, S` would then stream
  an invalid marker to the user.

## Consequences

- Production changes: `src/mcp/tavily.py`, `src/agents/sources.py`,
  `src/graph/finalize.py`, and `src/graph/workers.py`.
- One more paid live run, of up to USD 0.50.
- The push waits for the owner's direct answer in this session.
