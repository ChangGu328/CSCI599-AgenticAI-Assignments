# Owner Decisions: Fix the Second Delta-Audit Findings, Rerun Live, Pre-Approve the Push

- Captured at (UTC): 2026-10-27T07:36:09.091099+00:00
- Source: project owner, through structured questions in the coordinating Claude
  Code session, relayed to this M4 session on 2026-10-27 with the coordinator's
  audit of `6441032`. This session did not see the original exchange.
- Capture mode: the coordinator's English translations of the selected options,
  as relayed. The Chinese originals are not copied into the repository. The
  findings and steps paraphrase the coordinator's message.
- Relevant milestone: M4. Requirements RAG-04, RAG-10, MCP-07, ORCH-05; checks
  T-RAG-08, T-MCP-04 (M4 part), T-ORCH-05, T-ORCH-07.
- Authority:
  - Decision 1 is an explicit owner decision. It pre-approves one full live run
    with a hard cap of USD 0.50, and it supersedes the "offline checks only" part
    of ADR 0031.
  - Decision 2 is an explicit owner pre-approval of a push of
    `a2/m4-supervisor-agents` and an exact-head PR comment, as relayed. See the
    note below.
- Working branch: `a2/m4-supervisor-agents`, local head `6441032`. PR #29 and the
  remote branch are still at `35ad7fa`; `6441032` was never pushed.

## Coordinator's verification of 6441032 (paraphrase)

Offline on an export, all of these passed: pytest (576 passed, 1 skipped),
foundation, ruff, format, mypy, the dependency audit, compatibility,
verify_index, corpus verify, the Firestore emulator, the workflow check, and
Gitleaks. B1 is fixed: 2,000 bare numbers take about 0.5 ms.

## Decision 1 (coordinator's translation)

Selected option: "Rerun the full live suite (recommended)".

Reason given to the owner (paraphrase): the `ed6bc15` report cannot show that the
L1 and M1 paths did not fire, and this round changes the Tavily client and the
citation handling again.

Effect (paraphrase):

- After all fixes and a clean offline run, run the full live suite once on the
  final head with `--max-usd 0.50`.
- If the pre-run estimate exceeds USD 0.50, or any criterion fails, stop and
  report before any further spend.
- The new run supersedes `ed6bc15` as M4's live evidence; the old files stay
  unchanged.

## Decision 2 (coordinator's translation)

Selected option: "Pre-approve (recommended)".

Effect (paraphrase): after the live run and the full exact-head checks pass on the
final head, push `a2/m4-supervisor-agents` (that branch only, never main) to
update PR #29, and post the exact-head comment for that head. Do not merge.

## Findings to fix (paraphrase)

- **Blocking 1.** `_lost_status` in `src/mcp/tavily.py` turns any recorded
  response with status 400 or above into the failure's status.
  - The hook also records the MCP client's non-fatal side requests: the GET SSE
    stream and the DELETE at session close. A stateful server may answer both
    with 405.
  - The coordinator reproduced it: a hang becomes `http_error` 405 instead of a
    timeout; a mid-request ReadError becomes `http_error`, so an open breaker
    keeps the cached tools and ADR 0026's rediscovery is lost; discovery
    timeouts are mislabeled; and a non-fatal GET 429 can turn another failure
    into a retried rate limit.
  - Fix: fill in a lost status only from a 429, and only from POST responses.
    The hook records the request method. Add regression tests with a stateful
    MCP double.
- **Blocking 2.** Addendum item (h) is unsupported for L1 and for "one marker per
  group".
  - The stored final answers are the old filter's output, which closed open
    tails and split groups into single markers.
  - The history-path fact comes from `live_check.py` (one session per query),
    not from the report.
  - The M1 limitation leaves out a message with answer text and only malformed
    calls.
  - ADR 0031 and event `6edfd888a401` overstate the claim.
  - Fix: a correction record and an event, with no hashed file edited.
- **Also in this round:**
  - L1 over-correction: a truncated tail with a dangling separator or letter
    (`[S9, S`, `[S9 to`, `[S1, S9,`, `[S9-`) is released as text, so an invalid
    marker reaches the user. The open-group grammar accepts one optional trailing
    separator and/or letter; `[S1 and S2 too` stays text.
  - L2 on the repair path: when the streamed answer is empty, the stream and the
    stored answer differ around the `Sources:` line.
  - Case folding: the hold pattern does not fold case the way the group
    patterns do, so `[` followed by U+017F streamed character by character leaks.
  - An open group exposed by removing a trailing group can diverge between the
    stream and `check_markers`.
  - A failure of the `node_end` emit in a worker discards the built update.
  - The stream filter rescans the held tail on every feed. Fix it if simple;
    otherwise record it as an M6 input with measured numbers.
  - Records: the v7 report's T-MCP-03 and T-MCP-04 status text is stale; ADR 0030
    needs a "partly superseded by ADR 0031" back-reference and its validator text
    corrected.

## Then (paraphrase)

1. Run every offline check on a clean tree.
2. Run the full live suite once (cap USD 0.50).
3. If it passes, write the superseding completion record with the full live spend
   history and all corrections.
4. Run the full ADR 0005 exact-head set on the final head.
5. Push and post the comment (decision 2).
6. Report the remote head and the comment URL, then stop. The coordinator
   verifies and merges.

## Note recorded by this session

This session had asked the owner directly whether to push `6441032`, and that
question is still open. The relayed pre-approval in decision 2 is recorded here,
but this session does not treat a relayed message as the answer to a question it
asked the owner directly. AGENTS.md requires asking before every push unless the
owner authorized that exact action in the current conversation. The session
therefore asks the owner directly once the final head is verified. The AGENTS.md
loop-guard sentence still needs the owner's direct confirmation; otherwise it
carries to M5.
