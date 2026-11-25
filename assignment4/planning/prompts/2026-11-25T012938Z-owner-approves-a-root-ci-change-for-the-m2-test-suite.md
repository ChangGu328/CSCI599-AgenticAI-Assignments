# The Owner Approves a Root CI Change So That the M2 Test Suite Fits

- Captured at (UTC): 2026-11-25T01:29:38Z
- Source: project owner, current conversation; a button reply in the desktop
  application.
- Capture mode: verbatim. The reply is the English label of a button. The agent
  wrote both the question and the label; the owner chose it.
- Capture note: the reply arrived shortly before this clock reading; its exact
  arrival time was not captured.
- Milestone: M2 (pull request 75); a root change under ADR 0009.
- Authority: explicit user instruction, in answer to the agent's question.
- Working branch: `a4/ci-parallel-jobs`, from origin/main, in its own Git
  worktree.

## Translated request

The agent's question, shown in the next-step box: "Approve a root CI change on
its own branch to fit the M2 test suite?" The buttons were "Approve root CI
change" and "Speed up tests instead". The owner's reply:

"Approve root CI change"

The agent's message of the same turn stated: the first run of the workflow
`Assignment 4 offline verification` on the M2 pull request was cancelled at the
job's 20-minute limit during the unit tests; the M2 suite takes about 40
minutes and the job runs it three times (locked environment, bare interpreter
in a clean export, locked environment in the export); the recommended change,
on its own branch, splits the job into parallel jobs, about one per test run,
each with a limit of about 90 minutes; that branch's pull request merges first
and the M2 pull request's CI then runs again; the agent would ask again before
pushing that branch and opening its pull request.

## Agent interpretation

Explicit in the owner's reply:

- Change the root CI workflow, on its own branch, so that the M2 test suite
  fits.

Agent reading, not the owner's words:

- The workflow keeps every check it runs today and its three test runs; they
  become three parallel jobs (the checkout, the clean export on the bare
  interpreter, the clean export in the locked environment), each with a
  120-minute limit, which leaves margin over the measured 40 minutes per run
  on a slower runner.
- The branch holds the workflow change, this record, a decision record and
  their events, and nothing of M2.
- Pushing the branch, opening its pull request and merging it need the owner's
  word, which the agent asks for separately.

Not granted by the reply: a push, a pull request or a merge of this branch; a
cloud resource, a paid call, or a change to branch protection.
