# Coordinator Instruction: Compare the a2-m6 Page Work-in-Progress Hand-off

- Captured at (UTC): 2026-10-27T22:31:02.018042+00:00
- Source: the coordinating Claude Code session, in two messages to this session. The
  coordinator dated the instruction "2026-10-27T22:2xZ" (its own approximation). This
  is a coordinator instruction within the owner's split decision
  (`2026-10-27T214533Z-m6-split-page-fixes-session.md`), not a new owner decision.
- Capture mode: paraphrase of the coordinator's English messages; no Chinese text was
  involved.
- Relevant milestone: M6, page findings R13, R14, R15, R16, R25, R26, R28, R29
  (ADR 0048).
- Working branch: `a2/m6-ui-fixes`, head `f1816c4` when captured.

## Instruction (paraphrase)

- Context: before the a2-m6 session learned of the split, it had started some of the
  page items in uncommitted edits. The coordinator had it save them as a patch and
  remove them from its tree. This session keeps ownership of all eight items.
- Allowed input (widens the clean-room inputs of the split decision by one folder):
  this session may read, read-only, the side-session notes subfolder
  `handoff-m6-page-wip/` (`static.patch`, `test_page_render.patch`,
  `test_page_m6_fixes.py`, `README.txt`, with per-R hunks and hashes). a2-m6 says its
  R14 was partial. No other subfolder of the notes folder may be read.
- Because all eight items are finished on this branch, the pass is compare-only: run the
  hand-off's test cases against this head, adapted as needed, without committing them
  as they are. A case that fails here and is a real defect is fixed with this session's
  own regression test, in a small commit naming the R ID; where this branch's fix is
  equivalent or better, record that and adopt nothing.
- Record the outcome in a short evidence note (what was compared, which cases ran, what
  was adopted, possibly nothing), then report the new head.
- The coordinator is reviewing `a2/m6-ui-fixes` at `f1816c4`; any added commits are
  reviewed as a delta. History must not be rewritten.

## Effect

- This session reads only that subfolder, compares it with ADR 0048's fixes, and adds
  at most small fix commits plus one evidence note on top of `f1816c4`.
