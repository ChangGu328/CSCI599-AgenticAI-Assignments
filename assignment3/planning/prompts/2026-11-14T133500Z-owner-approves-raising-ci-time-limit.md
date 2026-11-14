# Owner approves raising the time limit of the Assignment 3 CI job

- Captured at (UTC): 2026-11-14T21:32:47Z (the file name carries 13:35, the time the question was asked; the answer came at the time given here)
- Source: the owner, in the M4 session (answer "approve raising the limit" to the question "May I raise the Assignment 3 CI time limit from 15 to 30 minutes on a branch of its own?")
- Relevant milestone: M4

## Content (reviewed, in English)

The CI job on the final M4 head 0e0ba22 was cancelled twice by its 15-minute
limit, in its last test step, with no failed test. The run on b8cbb45 passed
in 14 min 35 s. The owner was shown this procedure and approved it:

1. A new branch that changes only `timeout-minutes` from 15 to 30 in
   `.github/workflows/assignment3-offline.yml`, with its own pull request.
2. That pull request is merged after its CI run passes.
3. The new main is merged into `a3/m4-security`; pull request 55 is merged
   after CI passes on its final head (approved earlier); local main is
   refreshed by fast-forward.

## Reading

- This is the owner's approval of a root change on its own branch
  (repository rule for changes outside `assignment3/`).
- The message that asked said step 2 needs the owner's agreement and that it
  could be given with this approval. The approval is read as covering the
  procedure as shown, step 2 included. Agent's reading, stated here.
- A change to the workflow file alone starts no run, so the run for step 2
  is started by hand (workflow_dispatch) on the new branch.
