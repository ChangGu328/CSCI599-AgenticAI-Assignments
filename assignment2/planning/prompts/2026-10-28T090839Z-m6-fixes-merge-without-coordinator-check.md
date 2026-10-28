# Owner Instruction: Merge the M6 Fixes When the M6 Session Completes Them, With No Coordinator Recheck; Advance the Deployment

- Captured at (UTC): 2026-10-28T09:08:39.378Z, from the owner's message in the
  coordinating session.
- Source: the project owner, writing directly in the coordinating session.
- Capture mode: the owner wrote in Chinese. This is the coordinator's English
  translation.
- Relevant milestones: the M6 fixes (`a2/m6-fixes`) and M8.
- Amends:
  - `four-pr-preapproval-record-20261028T071000Z.md`, for the M6 fixes PR only;
  - `order-m7-m6fixes-m8-then-m9-record-20261028T074303Z.md`, for M8's start.

## Instruction (translation)

"About the M6 fixes: merge that branch directly once the M6 session has completed
it. You do not need to check it again. Finish the fixes on that branch and close it
as soon as possible, and advance the deployment."

## State when the instruction arrived

- `a2/m6-fixes` was at `d790c93`. It holds F1 to F12 and merges main `8574668`.
- The M6 session's own exact-head check set at `d790c93` was still running.
- Before the merge, the coordinator had confirmed two things:
  - the main merge is clean: the tree equals an automatic merge, plus two ledger
    files;
  - `planning/prompts/2026-10-28T071000Z-four-pr-preapproval.md` is byte-identical
    to the coordinator's record.
- Two coordinator review rounds were in progress: 52d0e8f..d6c6f6e (F1 to F4) and
  d6c6f6e..d790c93 (F5 to F12). The coordinator's full export check at `d790c93`
  was also running. The coordinator stopped all three on this instruction, with no
  result recorded.

## Effect

- For the M6 fixes PR, these conditions of the 07:10:00Z pre-approval are waived:
  - the coordinator's full export check at the exact head;
  - the coordinator's hybrid review.
- These conditions still hold:
  - the M6 session's own exact-head checks pass on the final head (ADR 0005; A2
    has no CI);
  - the head contains current main;
  - only `a2/m6-fixes` is pushed;
  - the PR merges with a merge commit, locked to the reported head
    (`--match-head-commit`).
- The coordinator pushes, opens the PR, and merges it as soon as the M6 session
  reports its final head with passing checks.
- M8 resumes now with the work that does not depend on the fix code:
  - records;
  - merging main `8574668`;
  - offline checks;
  - Batch A `./deploy.sh --setup-only` (approved 2026-10-28T05:45:32Z);
  - the live mode of the held-out runner.
- M8's freeze, image build and deploy (Batch B) start once the M6 fixes PR has
  merged and M8 has merged that main.
- Stated risk: the evaluator fixes F5 to F12 drive the one-shot live run of sealed
  suite B. Without a coordinator review, a defect in them would first show up during
  that run. The PR and the M8 records disclose that the coordinator did not recheck
  this PR.

## Why this record is outside the repository

The coordinator does not commit. M8 is the work unit that acts on this instruction
next, so it commits this record unchanged, with its copy of the 07:43:03Z order. The
M6 fixes PR's comments cite this record by name.
