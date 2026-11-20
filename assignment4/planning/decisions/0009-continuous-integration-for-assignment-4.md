# ADR 0009: Continuous Integration for Assignment 4

- Captured at (UTC): 2026-11-19T07:28:17Z
- Revised at (UTC): 2026-11-19T11:59:07Z, after the package review and before any ledger
  event referenced this record.
- Status: proposed; awaits the owner. Nothing in `.github/` has been changed.
- Milestone: M0 (decision); the workflow file itself is a root change.
- Source: [start request](../prompts/2026-11-19T070919Z-start-a4-read-handout-plan-first.md);
  repository rule that a root change needs the owner's approval and its own
  branch and pull request.

## Context

The repository rules say remote main changes only through a pull request whose
checks passed on the exact head commit. The same rules record that Assignment 2
has no workflow and runs its checks locally, and that Assignment 3 uses a
workflow for its offline checks. According to the owner's project notes, that
workflow had three recurring costs: every record-only commit moved the head and
cost a run of 9 to 16 minutes; the suite ran three times inside one job; and
tests that depended on timing or on the network failed intermittently on the
runner. The origin of each such fact is listed in
`planning/evidence/m0-earlier-assignment-facts-20261119.json`.

## Decision

Proposed:

1. Add `.github/workflows/assignment4-offline.yml`, named "Assignment 4 offline
   verification", on its own branch and pull request, after the owner approves
   that root change. It triggers on changes under `assignment4/` and by hand.
2. The job holds no secret and calls no provider. It runs, once each: the
   linter, the format check, the type check, the unit tests, the repository
   check (`workflow.py check`), a secret scan of the Assignment 4 history with a
   checksum-pinned scanner, and the same tests and check in a clean export of
   the directory made with `git archive`.
3. Tests that need a database or another service use a service container
   declared in the workflow, never a public endpoint.
4. No test in the workflow depends on wall-clock timing, on the network or on a
   model provider. A test that needs one of these is a live check: it runs
   locally in its milestone and stores evidence.
5. Record-only commits are batched before a push.
6. The same change updates the two root pointers that still say the
   Assignment 4 requirements are unknown (root `AGENTS.md` and root
   `README.md`).

Until the workflow exists on main, the same checks run locally on the exact
head and the result is stated in the pull request.

## Alternatives

- No workflow, local checks only, as in Assignment 2: no root change, but every
  merge waits on a manual run and nothing checks a clean export.
- A workflow that also runs live checks with real keys: rejected. Secrets in the
  workflow add a leak path and a cost path for no grading benefit.

## Consequences

- Grading risk: none directly; the graders do not see the workflow. Indirect and
  favorable: a clean-export run catches a README that names a file the archive
  lacks, which is the first thing a grader would hit.
- Technical risk: the root pull request also triggers the Assignment 1 workflow.
  According to the owner's project notes it fails on known false positives of
  its history scan, and the root pull requests of Assignments 2 and 3 were
  merged as recorded owner exceptions; the same exception would be needed
  again.
- Cost: runner minutes on the private repository. The job is sized to stay
  short by running each suite once.
