# ADR 0044: The A4 Workflow Runs Its Three Test Runs as Parallel Jobs

- Captured at (UTC): 2026-11-25T01:30:58Z
- Status: accepted. The owner approved a root CI change on its own branch so
  that the M2 test suite fits; the shape of the change (three parallel jobs,
  120 minutes each) is the agent's proposal under that approval.
- Milestone: M2 (pull request 75); a root change under ADR 0009.
- Source: [owner approves a root CI change](../prompts/2026-11-25T012938Z-owner-approves-a-root-ci-change-for-the-m2-test-suite.md);
  ADR 0009 (the workflow), ADR 0031 item 3 (the locked environment and the
  database service), ADR 0032; the cancelled run of the workflow on the head of
  pull request 75.

## Context

The workflow `Assignment 4 offline verification` ran one job with a 20-minute
limit. The job runs the unit tests three times: in the locked environment in
the checkout, then in a clean export on the bare interpreter, then in the
export in the locked environment. M2 added the world generator, the checker
and their tests: one run of the suite now takes about 40 minutes on the
development machine (2,308 tests), so the first run on pull request 75 was
cancelled at the limit during its first test run, after lint, the format check
and the type check had passed. A merge into main needs this workflow to pass on
the exact head of the pull request.

## Decision

1. The workflow has three jobs that run in parallel: `offline` (the checkout:
   lock check, locked environment, database probe, lint, format check, type
   check, unit tests, repository check, trace and the secret scan of the
   history), `export-bare` (the clean export on the bare interpreter with the
   database and world variables cleared, then the repository check and the
   trace) and `export-locked` (the clean export in the locked environment with
   its own database service, then the repository check, the trace and the
   secret scan of the export).
2. Each job may take up to 120 minutes, which leaves margin over the measured
   40 minutes per run on a slower runner.
3. Every check of the single job stays, with the same pins, the same scanner
   checksum and the same database image digest. A pull request merges only
   when all three jobs pass on its exact head.

## Alternatives

- One job with a limit of about 180 minutes: the same checks, but about three
  times the wall time for every pull request.
- Speeding up the M2 tests inside `assignment4/` more than six-fold, for
  example by sharing generated worlds across modules and shrinking sweeps:
  about a day of work, and some tests would get weaker.
- Dropping one of the two locked-environment runs: it would change what the
  workflow proves (the export shows that the tracked files alone suffice), so
  it is not taken.

## Consequences

- Grading risk: low. The workflow proves what it proved before; only its
  shape and its limits change.
- Technical risk: low to moderate. A run now takes about as long as its
  slowest job (about an hour) and uses about three times the runner minutes of
  one job, which counts against the Actions minutes of a private repository;
  later milestones that add slow tests should keep each job under its limit.
