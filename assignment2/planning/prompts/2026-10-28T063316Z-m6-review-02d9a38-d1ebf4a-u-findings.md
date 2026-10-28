# Coordinator Relay: Review of 02d9a38..d1ebf4a (U1 to U9)

- Captured at (UTC): 2026-10-28T06:33:16.129195+00:00
- Source: one message from the coordinating session after its review of
  `02d9a38..d1ebf4a`, and the review output it authorized for a read-only look
  (`review.json`, sha256 prefix `c1591f061545021b`, with probes in
  `review/probes/lifecycle/`).
- Capture mode: paraphrase of the coordinator's English message and the review.
- Relevant milestone: M6 follow-up PR (findings 2 to 8 of the earlier review), before
  the M8 freeze.
- Authority: coordinator instruction; the PR follows the owner's approval.
- Working branch: `a2/m6-ui-fixes`, head `d1ebf4a` when captured.

## Findings to fix (paraphrase)

- U1 (major regression, before the PR): Reset during the 250 ms tab check restores the
  old conversation into the new session, because `startSession` calls `restoreSession`
  after the await and the generation is read too late. Capture the generation before
  the await and drop a late restore; test with `channel=True` (Reset at 50 ms, snapshot
  at 400 ms: no turns, `session_turns` 0, and a later reload does not claim the
  conversation expired); run the session tests with the channel too.
- U2 (minor): two tabs checking one session at once keep it both about half the time;
  make the tie-break deterministic.
- U3 (minor): a question sent during the check goes into the other tab's conversation;
  disable Send until the check resolves, or queue it.
- U5 (minor): no notice when a reload stopped the very first answer (busy, empty
  history).
- U8 (minor): finding 8 is half fixed: in a loose list an indented table or rule still
  breaks out of its item; fix it, or correct the docs and ADR 0049.
- U6 (nit): `not_checked` with `write` null still says the turn "was written".
- U7 (nit): the length-cut sentence fires for any message ending with " [...]".
- U9 (nit, regression): under-indented quotes and rules now join the item, where the
  base matched CommonMark.
- U4 was refuted: no change.

## Instruction (paraphrase)

Fix each on top of `d1ebf4a` with a test that fails there (with `channel=True` where it
applies), in small commits naming the U ID, without rewriting history. Merge
`origin/main` again first (main is `e097961` after PR #32), run the full checks and a
short browser recheck of the session lifecycle with the channel, and report the head.

## Effect

- Seven fixes (U1, U2, U3, U5, U6, U7, U8, U9), each with a failing-first test; the
  session tests also run with the channel; then the merge, checks, recheck, and report.
