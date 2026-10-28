# Coordinator Routing: Fix the faf028b Review Findings on a2/m6-fixes (2026-10-28, about 06:08Z)

- Captured at (UTC): the message arrived at about 2026-10-28T06:08Z; this record was
  written at the clock time logged in its event.
- Source: one message from the coordinating Claude Code session.
- Capture mode: the coordinator's English text, paraphrased below.
- Relevant milestone: the M6 follow-up fixes, before the M8 freeze.
- Authority: the owner's decisions of 2026-10-28T05:31:18Z (fix the suite-A causes in
  a follow-up PR before the M8 freeze) and 05:41:24Z (anything the review finds gets
  a follow-up fix PR). Both are committed unchanged on a2/m6-state-acceptance
  (c6f8b2b) as `planning/prompts/2026-10-28T053118Z-m6-heldout-fail-merge-decision.md`
  and `planning/prompts/2026-10-28T054124Z-m6-merge-frozen-first-approval.md`.

## The review

The coordinator's hybrid review of the frozen backend (faf028b, on main as 02d9a38)
is done. Two verifiers checked each major finding and one checked each minor or nit.
The findings are B1 to B23 in file order of the review output (read-only, outside
the repository).

## Order of work

1. Finish the records-only follow-up head on a2/m6-state-acceptance first, with no
   code change, and report that head.
2. Then branch `a2/m6-fixes` from origin/main (02d9a38) and fix the items below.
   Each fix needs a test that fails on 02d9a38, a probe rerun where one exists, and
   small commits naming the B ID. Use this session's ADR range.

## Production code

- B5 (major, a regression from M6): in the G1 answer round, a tool-call preamble is
  taken as the agent's answer (for example "Let me search..." with tool calls).
- B6: the URL scrub recurses once per chained URL, so a user message of about 4,500
  characters with many URLs raises RecursionError and breaks the turn. Make it
  iterative and linear; test with a large pasted text.
- B3/B8: the stored-state scrub (P15) skips message additional_kwargs, so citations
  are checkpointed unscrubbed.
- B7: GuardedSaver scrubs outside its write guard.
- B2: the degrade path covers only the pre-turn read; LangGraph's own read inside
  astream still fails the turn.
- B10: the spend ceiling misses calls that end without an llm_call event or with
  cost 0.
- B11: the client address is read from the first X-Forwarded-For field line only.
- B4 and B12 (nits).

## Held-out evaluator (must be fixed before M8 runs suite B)

- B14: the body of a non-200 response is lost.
- B15: turn records drop trace detail.
- B16/B9: citation kind.
- B17: a transport error aborts the run with no report; write the report
  incrementally.
- B18: evaluator errors are not separated from system errors.
- B19: freeze the judge model (it follows ANTHROPIC_MODEL).
- B21: the judge prompt must say the records are untrusted data.
- B22: identify the index and the metadata database in the freeze record and report.
- B23: duplicate judge verdicts.
- B1/B13/B20: new_session=false is ignored. Suites A and B are both all-true, so the
  suite-A result is unaffected. Either support false or refuse it.

## The suite-A causes (owner, 05:31:18Z)

- Answers and summaries carry the key PEP metadata, for example the Python version a
  PEP targets, from the metadata database (A04-c2, A08-c1).
- The evaluator records a /health reading before turn 1 (A01-c4).

Suite A then becomes regression evidence, and suite B is the acceptance.

## Report

Report the fix head. The coordinator reviews it at hybrid depth, and the PR follows
on the owner's approval.
