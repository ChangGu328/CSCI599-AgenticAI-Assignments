# Coordinator Instruction: Merge Main Into the Follow-Up Branch After M6 Reached Main

- Captured at (UTC): 2026-10-28T05:50:37.542142+00:00
- Source: one message from the coordinating session.
- Capture mode: paraphrase of the coordinator's English message.
- Relevant milestone: M6 follow-up (findings 2 to 8 of the review of `f1816c4..416dca7`
  and the three items of the review of `416dca7..1eec57f`), before the M8 freeze.
- Authority: coordinator instruction; the PR follows the owner's approval.
- Working branch: `a2/m6-ui-fixes`, head `c88f30a` when captured.

## Instruction (paraphrase)

- M6 is on main: PR #31 merged at 2026-10-28T05:49:21Z as
  `02d9a38eb3ddf4fb9c38979cb49d8d2d898fd11f`, including this branch's freeze head
  `de3596c`.
- The follow-up branch (head `c88f30a`) becomes its own PR to main. Fetch `origin`,
  merge `origin/main` into `a2/m6-ui-fixes` with a merge commit (no rebase), run the
  full checks and the browser recheck over the doubles on the merged code, and report
  the head. The coordinator then reviews `de3596c..head`; the PR follows the owner's
  approval.
- Finding 9 (pre-existing gaps) is optional: only if cheap and without regressions,
  saying which parts were done.

## Effect

- A merge commit of `origin/main` into this branch, the full checks and a short
  browser recheck on it, and a report of the head. No push, PR, or merge to main here.
