# Owner Decision: Merge the Docs Fix Round, Then Rerun RAGAS on the Final Build (All Four Configurations, Cap USD 30)

- Captured at (UTC): 2026-10-29T01:27:49.869Z, the time of the owner's reply in the
  coordinating session.
- Source: the project owner, directly in the coordinating session.
- Capture mode: the owner chose a reply written in English; this record quotes it.
- Relevant milestones: M10 (docs fix round) and M9 (RAGAS).
- Amends: `m9-ragas-final-m8-m9-pr-preapproval-record-20261028T115451Z.md`, question 1.
  That record kept the earlier RAGAS scores as final, with no rerun.

## Before the decision

The owner ran an instructor-style grading audit of their own. Its record lives outside
the repository, at `/private/tmp/a2-grading-audit-20261029/GRADING_AUDIT.md`. The
owner raised two of its findings in the coordinating session and asked for an
estimate before any change.

1. **The README's fresh-project deploy order.** In the uploaded ZIP (`9c93eeb`):
   - the README ran `./deploy.sh --setup-only` before `deploy/create_secrets.sh`;
   - but `deploy.sh` checks the secrets during setup and exits when one is missing.

   The coordinator reported that the pending docs fix round (branch
   `a2/m10-final-docs`, commit `3a542d7`) already reorders the steps. The new order
   enables the Secret Manager API, creates the secrets, and then runs the setup.
   `deploy.sh` does not change.
2. **The RAGAS scores and the final build.** The scores were measured at `57fb809`.
   Prompting, metadata injection and finalization changed afterwards, so the scores
   are historical evaluation and not a remeasurement of the release.

   The coordinator estimated two rerun options, from the earlier run's record:
   - **Routed configuration only:** about USD 4-5 (cap 8), about 25-30 minutes of
     run time.
   - **All four configurations:** about USD 20 (cap 30), about 35-45 minutes of run
     time.

   Either way it is about 2 to 2.5 hours in total with docs and packaging, finishing
   around 04:00-04:30Z. The grace-day deadline is 06:59Z.

   Stated risks:
   - the new scores may be higher or lower, and are reported as measured;
   - a failed judge call is recorded as NaN and not rerun;
   - if the run fails, the historical results stay.

## The owner's reply

"Merge the docs fix round now and send me that ZIP; then rerun RAGAS on the final
build for all four configurations (cap USD 30) and do a second ZIP."

## Effect

1. The coordinator quick-checks and merges the docs fix round, on M10's terms. Then it
   sends the owner that round's ZIP, for re-upload.
2. The M9 work unit reruns RAGAS once:
   - on the final build, whose application files equal the deployed build commit
     `8016915`;
   - with the frozen question set v2, all four configurations (routed and the three
     forced providers), and the same judges and method;
   - under a cap of USD 30, with the Mac on AC power and kept awake;
   - recorded unchanged.
3. `docs/evaluation.md` sections 1 and 2, and every place that quotes the RAGAS
   numbers, change to the new run. The earlier run stays in the evidence as history.
4. M10 builds the second final ZIP and its release manifest.
5. The coordinator quick-checks and merges. The owner uploads the second ZIP.

The coordinator reads "do a second ZIP" as approving the push, PR and merge of the M9
rerun PR and of the second M10 packaging PR. Those steps are needed to build that ZIP
from main. The terms are the same as before:
- the work unit's own exact-head checks pass;
- the coordinator's quick export check passes;
- the merge uses a merge commit locked to the head, and only that branch is pushed;
- if anything fails, the coordinator stops and asks.

## Why this record is outside the repository

The coordinator does not commit. M9 commits this record unchanged before the rerun. M10
commits an identical copy at the same path.
