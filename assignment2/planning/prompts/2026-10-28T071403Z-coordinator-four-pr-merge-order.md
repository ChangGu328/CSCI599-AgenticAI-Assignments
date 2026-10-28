# Coordinator Instruction: Four-PR Merge Order; M9a Is Fourth; Name the Evaluated Build

- Captured at (UTC): 2026-10-28T07:14:03+00:00
- Source: the coordinating Claude Code session, as a cross-session message to this
  M9a session, written about 07:1xZ (the coordinator's time).
- Capture mode: paraphrase of the coordinator's English message, with quotes. It
  relays an owner decision made at 2026-10-28T07:10:00Z.
- Relevant milestone: M9 (part M9a). Checks T-EVAL-01, T-EVAL-05, T-PKG-04 (E43).

## Owner decision as relayed

At 07:10:00Z the owner pre-approved the push, PR, and merge of four PRs, each done by
the coordinator, in this order: the page follow-up, M7, the M6 fixes, then M9a.
Conditions for each PR: the latest main is merged into the branch; the full export
check passes at the exact head; and the coordinator's hybrid review finds nothing
blocking or major.

## Instruction to this session (paraphrase)

1. "Do not push." M9a is fourth.
2. When the coordinator says that main has moved, merge it into `a2/m9-evaluation`
   with a merge commit, rerun the offline checks, and report the head.
3. A known risk, told to the owner: the RAGAS results were run on the M6 freeze
   build, and the later page fixes and M6 fixes change application code. Under E43 /
   T-PKG-04 the evaluated application set will then differ from the final build; M10
   will ask the owner whether to disclose the difference or rerun on the final code.
   "Make sure `docs/evaluation.md` and your report name the evaluated commit and its
   application digest clearly."

## Effect on the work

- This session does not push, open, or merge any PR. The approval in this message is
  the coordinator's to use, not this session's.
- `docs/evaluation.md` Section 1.5 and the draft PR comment name the evaluated commit
  (57fb809) and its application digest, and say that a build with another digest was
  not scored by this run.
- Merging main waits for the coordinator's signal, even though `origin/main` has moved
  to e097961 (PR #32, the M6 records follow-up) since the last merge.
