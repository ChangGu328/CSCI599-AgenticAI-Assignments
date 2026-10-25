# PR #24 Merge Conditions and Red-CI Exception

- Captured at (UTC): 2026-10-25T10:24:53.366120+00:00. The two instructions
  below were given before this time, in the previous work unit. Per the owner's
  instruction, they are recorded in this next Assignment 2 work unit.
- Source: project owner, current conversation.
- Capture mode: exact English quotations; the owner wrote both in English.
- Relevant milestone: M0 follow-up (root documentation PR #24), recorded in M1.
- Authority: explicit user instructions.
- Working branch: `a2/m1-compatibility` from `origin/main` at
  `3adaa7e24c89b1d333fcf62757b0f9112292f1d9`.

## Instruction 1 (given after PR #24 was opened; exact time not available)

"Check PR #24's CI on the exact head and merge it if it passed."

Effect: the agent checked the exact head `39779b4`. Both Assignment 1 workflow
runs had failed, so the agent did not merge and reported the cause.

## Instruction 2 (given shortly before 2026-10-25T10:20:55Z)

"Merge PR #24 as a recorded exception: the CI failure is the A1 dependency
audit, unrelated to this diff. Record the exception in the next A2 work unit."

Effect: the agent re-verified the head and the failing step, then merged PR #24
with the exception stated in the merge commit message. This record, ADR 0006, and
`planning/evidence/m0-merge-outcomes-20261025.json` fulfill the "record in the
next A2 work unit" part.
