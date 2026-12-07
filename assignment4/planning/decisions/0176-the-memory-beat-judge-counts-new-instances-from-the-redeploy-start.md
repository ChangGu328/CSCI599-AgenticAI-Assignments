# ADR 0176: The Memory-Beat Judge Counts New Instances from the Redeploy's Start

- Captured at (UTC): 2026-12-07T14:27:00Z
- Status: accepted; agent decision under the owner's pre-approval of
  2026-12-06 (prompt record 2026-12-06T075639Z) and the owner's request of
  2026-12-07 to finish the M10 acceptance quickly.
- Milestone: M10 (check T-MEM-14).
- Source: the first T-MEM-14 judgement of the 19 T-GATE-82 attempt-5 runs on
  the release-candidate-4 deploy that reach the recall.

## Context

T-MEM-14 asks, for each full storyboard run, that the recall in beat 10 be
served by a desk instance id first seen after the deploy of beat 9.
evals/release/instances.py mem14 measured "after the deploy" from desk's
updated_utc in the redeploy journal, the moment `gcloud run services update`
returned. Cloud Run routes traffic to a new revision once it is ready, a
moment before the command returns. In all 19 runs the recall instance's first
request reached the new desk revision one or two seconds before updated_utc
(run 1: first request 08:08:52.2Z on csci599-a4-desk-demo-1207-080722,
updated_utc 08:08:54Z). The clause therefore failed on every run although
each recall was served by an instance of the new revision that started
during the redeploy. The other two clauses passed on every run. The deployed
build is not involved.

## Decision

1. "After the deploy" counts from the redeploy's start, the journal's
   started_utc (deploy/cloud/redeploy.py writes it). A journal without it
   falls back to desk's updated_utc, the earlier behaviour.
2. An instance is new only when its earliest request in the rows came after
   that start and reached the beat's desk revision (the journal's
   expected_revision for desk). An instance of the old revision that first
   appears during the redeploy is not new.
3. The rows must hold a desk request before that start, else the clause is
   unmeasured, as before.
4. A test (tests/test_m10_instances_drill.py) covers an instance of the new
   revision first seen two seconds before updated_utc, and the same instance
   on the old revision. The first case fails with the old clause.
5. The evidence keeps both results for each run.

## Alternatives

- Allow a fixed grace period before updated_utc. Rejected: any fixed span is
  arbitrary, and the revision of the instance's first request says directly
  whether it belongs to the new deploy.
- Rerun the 20 storyboard runs. Rejected: the runs and their logs are sound;
  only the judge's reference time was wrong.

## Consequences

T-MEM-14 is judged as the test plan words it: the recall is served by a
process that started after the deploy began, on the new revision.
Grading risk: a reviewer could read the change as loosening a check after it
failed. The record answers that: the cause is shown with run 1's times, the
new clause adds a revision condition that the old one lacked, and both
results are kept. Technical risk: started_utc has whole seconds, so an
instance first seen in the same second as the start is not counted as new;
in these runs the gap is over a minute.
