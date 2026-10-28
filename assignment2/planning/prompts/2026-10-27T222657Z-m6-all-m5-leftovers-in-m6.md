# Owner Decision: Fix Every M5 Leftover in M6 and Test Them Together

- Captured at (UTC): 2026-10-27T22:26:57.383622+00:00
- Source: project owner, as a chat message to the coordinating Claude Code session
  at 2026-10-27T21:22:46Z (time as reported by the coordinator), relayed to this M6
  session by the coordinator. This session did not see the original message.
- Capture mode: the coordinator's English translation of a Chinese chat message.
  The original text is not copied into the repository. The effects below paraphrase
  the coordinator's relay; they are not the owner's words.
- Relevant milestone: M6 (and the M5 carry-over list
  `planning/evidence/m6-inputs-from-m5-final-review-fe48b81.md`).
- Authority: explicit owner decision (scope change for M6).

## Decision (coordinator's translation)

"I approve changing M6's scope. You may resolve the M5 leftover issues just now
while completing M6. After the M5 leftover issues are fixed, run the tests together
with M6."

## Effect (paraphrase of the coordinator's relay)

- M6 takes the whole M5 carry-over list, R1 to R29 and C1 to C2, not only the page
  items. The default disposition is "fixed in M6, with a regression test that fails
  on d528e58".
- R19 and R20 are recorded as handled at posting (the PR #30 comment wording).
- R17, R18, and R22 are fixed by superseding correction records, never by edits to
  hashed evidence.
- R21 (anchoring the Gitleaks allowlist path) is in scope, with its own reviewed
  record and the Assignment 2 history and full-history scans rerun.
- Any exception (refuted with evidence, or belonging to a later milestone's artifact
  such as the M7 Dockerfile) needs the coordinator's OK, with the reason, before it
  is recorded.
- R24 (the streaming window and the T-UI-06 definition) stays an owner design
  decision.
- The other carried inputs (M4 and ADR 0039) still each need a disposition.
- The M5 fixes are verified together with M6, with no separate M5-only test or live
  round: every regression test and reviewer probe, the T-UI reruns over labeled
  doubles in the built-in browser, and the full offline and exact-head set. The page
  parts of T-UI that need real providers go into the combined M6 live run on the
  final head; the budget rule is unchanged.
- Fix commits for M5 items stay separate from M6 feature commits, small, each naming
  its R or C ID.
- This decision preceded ADR 0040 (written at 21:37Z) but reached this session after
  it; ADR 0041 records the superseding dispositions. ADR 0040 is not edited.
