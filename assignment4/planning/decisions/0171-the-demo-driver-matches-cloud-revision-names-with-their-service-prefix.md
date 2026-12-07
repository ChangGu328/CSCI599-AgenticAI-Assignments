# ADR 0171: The Demo Driver Matches Cloud Revision Names With Their Service Prefix

- Captured at (UTC): 2026-12-07T02:17:00Z
- Capture correction: first written as 2026-12-07T02:22:00Z, later than
  its ledger event; corrected on 2026-12-07.
- Status: accepted; agent decision under the owner's pre-approval of
  2026-12-06 (prompt record 2026-12-06T075639Z).
- Milestone: M10 (checks T-GATE-82, T-GATE-83; T-GATE-81 shares the driver).
- Source: the first run of the third T-GATE-82 attempt on the
  release-candidate-4 deploy (run m10-g82-01, 10 of 11 beats; summary in the
  attempt's evidence file).

## Context

Run 1 of the third attempt passed every beat but beat 9. Beat 9 redeploys the
three services with a fresh revision suffix and reloads their status pages
until each shows a later process start and, on the cloud, the revision
`<service>-<suffix>`. The pages showed the new revisions
(`csci599-a4-desk-demo-1207-015709` and the same for gate and counterparty)
and later process starts. But evals/release/demo_content.py compared them
with the short label of --service (`desk-demo-1207-015709`). The match could
never hold, so the beat waited out its full wait (about 15 minutes) and
failed. The test double named cloud revisions the same short way, so the
offline tests passed. The first two attempts never reached the end of beat 9,
so this is the first time the defect showed.

## Decision

1. _restarted compares a cloud revision with
   `<Cloud Run service>-<suffix>`. The service name comes from
   deploy/cloud/names.py (CLOUD_SERVICE_OF, the inverse of IMAGE_OF_SERVICE),
   as deploy/cloud/redeploy.py names it. Compose is unchanged.
2. The test double names cloud revisions the same way, and the cloud test
   asserts the prefixed name. With the old comparison put back, the cloud test
   fails.
3. evals/release/ goes into no image (deploy/build_context.py), so the
   release candidate stays a4-m10-rc-4 and nothing is redeployed. The owner
   stops the third attempt, and T-GATE-82 restarts from run 1. The third
   attempt is kept as a failed attempt.

## Alternatives

- Count the third attempt's runs with the old driver: every run would fail
  beat 9, and a beat that waits out 15 minutes would distort the timings of
  T-GATE-83.
- Match on the suffix alone: a revision from another redeploy with the same
  suffix cannot occur, but the full name is what the redeploy record states,
  and it is just as cheap to compare.

## Consequences

- Grading risk: low. The defect, its fix and the restart are recorded; the
  deployed build is untouched.
- Technical risk: low. The comparison now uses the same naming source as the
  redeploy command, and a test covers the cloud case.
