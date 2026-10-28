# ADR 0080: Prepare M8 in Parallel; Deploy and Verify Only After the M7 Gate

- Captured at (UTC): 2026-10-28T04:15:19.474336+00:00
- Status: decisions 1 and 2 accepted by explicit owner decision (2026-10-28T04:08:08Z,
  question 2), relayed by the coordinating session. Decisions 3 to 6 are the
  coordinator's execution conditions for that decision, recorded here as received.
- Relevant milestone: M8 (with M6 and M7 as its gates).
- Sources: [owner decisions](../prompts/2026-10-28T040808Z-delivery-priority-review-depth-m8.md)
  and [coordinator brief](../prompts/2026-10-28T041453Z-start-m8-preparation.md).
- Supersedes, in part: `IMPLEMENTATION_PLAN.md` Section 7, "A milestone starts only
  after the milestones it depends on pass their full exit gates", for M8's
  preparation only. ADR 0004 otherwise stands, including the rejection of D12.

## Context

M8 (Cloud Run deployment and live verification) carries the 15 deployment points
and the live proof for every other criterion. On 2026-10-28 M6 was about to freeze
and M7 was in review fixes, so M8 had not started. The owner asked to prioritize
delivery and chose to start an M8 preparation session at once rather than wait for
M7 to finish.

## Decision 1: M8 is prepared now, offline (owner)

This session writes and tests, without any cloud action or paid call:

- `deploy.sh` (Cloud Build to the `csci599-a2` Artifact Registry repository, then a
  deploy by image digest), with dry-run and check modes;
- the secret-creation steps the owner runs personally (D6);
- `scripts/verify_live.py`, the live verifier for M8's exit checks;
- the deployment ADR, a new docs section, offline tests, and a decision note for
  the owner on memory, minimum instances, CPU allocation, and the usage limits.

## Decision 2: nothing is deployed early (owner)

The deploy and the live checks run only after M6 and M7 merge, on the merged code,
and each cloud action needs the owner's explicit approval at the time. No walking
skeleton or interim service is deployed, so D12 stays rejected and the milestone
order local, then container, then cloud is unchanged. Read-only `gcloud` describe
and list calls with value-free output formats are not cloud actions in this sense.

## Decision 3: acceptance runs on the merged code

When the coordinator says so, after M6 and M7 merge, this branch merges
`origin/main`, reruns every offline check, and then (with approval) rebuilds the
image with Cloud Build for linux/amd64, deploys it by digest, and runs every M8 exit
check against the live URL. Nothing produced during preparation counts as an M8 exit
check: tooling tests prove the tooling, not the deployment.

## Decision 4: plan files and milestone state

- M8 is recorded as `in_progress` now. Its definition and exit checks in
  `milestones.json` and `MILESTONES.md` are unchanged.
- `MILESTONES.md`, `TEST_PLAN.md`, and `REQUIREMENTS.md` change only with the
  coordinator's OK; this session proposes changes instead of making them.

## Decision 5: ADR numbers for parallel sessions

To keep parallel branches from colliding, M6 uses ADR numbers 0040 to 0049, M7 0050
to 0059, M8 0080 to 0089, M9 0060 to 0069, and M10 0070 to 0079.

## Decision 6: file ownership

M8 owns `deploy.sh`, `scripts/verify_live.py`, any new deployment scripts, their
tests, a new docs section, and its own planning records. `src/` belongs to M6 until
M6 merges, and the container files belong to M7; an application hook that M8 needs
is proposed to the coordinator, not edited here.

## Alternatives considered

- **Wait for M7 to finish** (not selected by the owner): no rework risk, but M8 would
  start only after M7, and the deploy tooling, the IAM and secret plan, and the live
  verifier would all be written on the critical path.
- **Deploy an interim build now** (D12): rejected in ADR 0004 and not reopened.

## Consequences and risks

- Rework risk: M6 changes `/health` (durable memory, usage limits) and the trace, and
  M7 sets the container. The verifier reads those fields defensively and reports a
  missing field as a failed criterion, never as a crash; it is rechecked against the
  merged code before any live run.
- Grading risk: none from the order change itself, because M8's exit checks and
  their order relative to M7 are unchanged. The risk is that preparation is mistaken
  for verification; every preparation record says what was and was not run.
- The coordinator's review of later heads uses the hybrid depth the owner chose in
  question 1 of the same record. That is the coordinator's process and does not
  change any check in this repository.
