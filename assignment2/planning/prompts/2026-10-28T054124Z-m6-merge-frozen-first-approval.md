# Owner Decision: Merge the Frozen M6 Code Now, Without the Coordinator's Review; Acceptance Records Follow

- Captured at (UTC): the question at 2026-10-28T05:39:33.591Z and the answer at
  2026-10-28T05:41:24.403Z.
- Source: the project owner, directly in a session forked from the coordinating
  session (fork transcript 9a2e8f50-2066-4b7e-955c-bebdb4ad4e33).
- Capture mode: the owner wrote and chose in Chinese. This record gives a reviewed
  English rendering.
- Relevant milestones: M6. Indirectly also M7, M8, M9 and M10, because each depends
  on M6 being on main.

## Context given before the question

The owner asked how to deliver a version quickly. The coordinator laid out the
options. The owner then asked whether the current M6 review could be cancelled and
M6 merged directly. Coordinator's translation: "Can we cancel the current M6 review
and merge directly?"

## Question

The coordinator answered that its own review of M6 can be skipped. Two
requirements in AGENTS.md cannot be skipped:
- the assignment-local checks and the Gitleaks scans must pass on the exact commit
  being merged (about 5 minutes);
- the merge must go through a pull request, never a direct push to main.

The coordinator also disclosed that it has never adversarially reviewed M6's
backend: 176 commits, covering the state store, the history endpoint, the limits
and the shutdown handling. Each of the previous three review rounds found real
defects.

## Selected option

"Merge the frozen code first; the acceptance follows." The option said:
- No coordinator review.
- Run the local checks and the Gitleaks scans, then push the branch, open the PR,
  and merge (about 06:00Z). M7, M9a and M8 can then build on main at once.
- The three paid acceptance runs continue after the merge, on code identical to the
  frozen build. Their results arrive in a follow-up PR that contains only records.
- In parallel, a quick security review covers three questions: can the history
  endpoint leak across sessions, can the rate limit be bypassed by spoofing, and is
  the stored answer redacted. Anything found gets a follow-up fix PR.
- Stated risks:
  - unreviewed defects reach main;
  - this reverses ADR 0004's rule that a milestone passes its full exit gate before
    the next one depends on it, and the owner's earlier rejection of D13 (process
    compression), so it must be recorded;
  - if an acceptance run fails, a separate PR fixes it, and under the held-out
    protocol a fresh held-out suite is then needed.

Options not selected:
- Merge after the paid acceptance runs, skipping only the coordinator's review
  (about 07:00Z).
- Keep the current plan: acceptance plus the hybrid review, then merge (about
  07:30-07:45Z).

## Effect

- The merge commit is the exact head that passes the local checks: a commit on
  `a2/m6-state-acceptance` that includes the freeze record and suite A.
- Merge with a merge commit, locked with `--match-head-commit`. Push only
  `refs/heads/a2/m6-state-acceptance`.
- Records written after that head (the paid runs, the completion record) reach main
  in a records-only follow-up PR. Its exact-head checks are run the same way.
- M6's application code must not change after the merge, except through a
  separately reviewed fix PR.

## Why this record is outside the repository

The coordinator does not commit. The M6 work unit commits this record unchanged in
its follow-up records PR.
