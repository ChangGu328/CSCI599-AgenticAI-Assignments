# ADR 0163: The Deployed Storyboard Runs Reset to the Demo World per Run

- Captured at (UTC): 2026-12-06T08:52:47Z
- Status: accepted; agent decisions under the owner's pre-approval of
  2026-12-06 (prompt record 2026-12-06T075639Z).
- Milestone: M10 (checks T-GATE-82 and T-GATE-83).
- Source: planning/TEST_PLAN.md rows T-GATE-82 and T-GATE-83;
  [ADR 0152](0152-the-owners-release-candidate-choices.md) items 5, 6 and 8;
  deploy/cloud/deploy.py (the migration job and --world);
  evals/release/demo_content.py (target cloud);
  planning/evidence/m1-a4-result-rerun-20261121.json (the T-DEP-01 cold
  starts).

## Context

T-GATE-82 asks for 20 full storyboard runs on the deployed release candidate,
each after a database reset, with the commit and image digests of the
release-candidate record in every run log. The storyboard plays the demo
world. The cloud drills (T-DEP-05, T-DEP-07 and the Cloud Run half of
T-GATE-42) write their probes with development tasks, which need the dev
world. A deploy with --world demo rebuilds every image, so the digests would
no longer be those of the record. The two worlds name the same 40 vendor
codes, so the vendor token secret serves both. The deployed sign-in
credentials are the owner's, so the owner runs every signed-in deployed run.

## Decision

1. The release candidate is deployed once, from the tag, with the dev world
   and --recreate-database (ADR 0152 item 5). T-GATE-41, T-OBJ-02, the cloud
   drills and the monitoring run on it first.
2. Each T-GATE-82 run then starts with one execution of the migration job
   with execution-level overrides A4_WORLD=demo and
   A4_RECREATE_DATABASE=countersign. The job definition, the services and the
   images stay as the release candidate deployed them. The owner runs the
   runs from a script outside the repository that reads the credentials
   without echo. The script redacts the project id and the service URLs from
   its log.
3. T-GATE-83's three timed runs are runs 1, 2 and 3 of T-GATE-82, chosen here
   before any run. Each must meet T-GATE-83's own criteria with the owner's
   timed reading of the narration (ADR 0152 item 8). If one of them fails
   T-GATE-83, the next three passing T-GATE-82 runs in order are used and the
   change is recorded.
4. Cold start, option 1 (ADR 0152 item 6). Run 11 is the cold-start run. It
   starts after the services have been idle at least 20 minutes with the
   uptime check deleted and the two scheduler ticks paused, which is longer
   than the 15-minute scale-to-zero time. The latency of its first approval
   click is gate's request latency for that POST, read from the Cloud Run
   request log. The limit is 15 s: twice the larger T-DEP-01 cold start
   (desk 7.0 s, gate 3.5 s), plus one second, rounded up.

## Alternatives

- Deploy again with --world demo: every image would be rebuilt, and the run
  logs would not match the release-candidate record.
- Update the job's A4_WORLD for the whole window: the drills and the
  T-GATE-82 runs would then depend on the order of the job updates. The
  execution-level override changes nothing that persists.
- Separate timed runs for T-GATE-83: more model spend, and no stronger
  evidence than three pre-chosen counted runs.
- A minimum instance for the cold start: costs money every hour; not chosen
  in ADR 0152.

## Consequences

- Grading risk: low. Every run log carries the record's digests, the timed
  runs are chosen before any result is known, and the cold-start limit is
  fixed before the cold-start run.
- Technical risk: medium. Each run takes minutes of live model time and three
  redeploys (beat 9), so 20 runs take hours of the owner's terminal. A failed
  reset fails the run that follows it, and the script logs the reset's
  output.
