# ADR 0165: Repeated Job Arguments, and the Second Dress Rehearsal

- Captured at (UTC): 2026-12-06T10:06:59Z
- Status: accepted; agent decisions under the owner's pre-approval of
  2026-12-06 (prompt record 2026-12-06T075639Z).
- Milestone: M10 (checks T-GATE-54, T-GATE-82, T-DEP-05, T-DEP-07).
- Source: planning/evidence/m10-t-gate-54-attempt-1-20261206.json (the first
  dress rehearsal); evals/harness/deployed.py; evals/release/db_reads.py.

## Context

The owner's first dress rehearsal (run m10-rehearsal-1, on the pre-release
deploy) admitted 120 of 120 development tasks. The services answered every
upload: 111 cases reached an approval request, and 9 parked. The scripted
controller decided 111. The run's model spend was 0.45 USD at list prices.
Then all 12 snapshot executions failed with exit status 2, so the result has
0 result rows and 120 harness errors.

Each execution passed ten "--task" elements in gcloud's --args list. gcloud
refuses a list element given twice: '"--task" cannot be specified multiple
times'. Offline tests could not catch this, because their fake gcloud parsed
the list without that rule. db_reads builds its probes, a2a-timing and demo
executions the same way. Those executions serve the scale-in and redeploy
drills and every T-GATE-82 run, so each would have failed on its first live
read.

## Decision

1. Each repeated option goes to the job as one element, --option=value. The
   argparse of deploy/db_report.py already accepts that form, so the
   migrate image of the release candidate is unchanged. Both job-argument
   builders refuse a list that repeats an element. The harness tests' fake
   gcloud now refuses one as gcloud does. The change is in evals/ only.
2. The form was checked against real gcloud (version 594) with a job that
   does not exist. A group of ten --task= elements parses and reaches the
   NOT_FOUND answer, where the old form stopped at the argument check.
3. The first rehearsal is kept as a failed attempt. It is not rescored: a
   rescoring path would be new code, written only to save one run. T-GATE-54
   runs again with run id m10-rehearsal-2 on the release-candidate deploy.
   The release-candidate deploy rebuilds the database, so attempt 1's cases
   are gone. Its result file stays outside the repository, and the repository
   keeps its counts and digest. The second run costs about 0.46 USD more,
   inside the 5 USD cap.

## Alternatives

- Rescore attempt 1 from the database before the release-candidate deploy: a
  new code path, and a result assembled from two runs.
- One task per execution: 120 executions of about a minute each, instead of
  12.

## Consequences

- Grading risk: low. T-GATE-54 gets a single clean run on the release
  candidate itself, and the failed attempt is recorded, not hidden.
- Technical risk: low. The live reads of the drills and of T-GATE-82 would
  have failed the same way. They now pass gcloud's argument check, and the
  first live read of each mode confirms the rest.
