# ADR 0157: The Drill States and the Paused Ticks

- Captured at (UTC): 2026-12-06T06:24:51Z
- Status: accepted; agent decisions inside the drills the owner approved.
- Milestone: M10 (checks T-DEP-05, T-DEP-06, T-DEP-07).
- Source: [the owner's approval of the release-candidate cloud runs](../prompts/2026-12-06T051927Z-owner-approves-the-generator-output-rule-and-the-rc-cloud-runs.md);
  [ADR 0128](0128-the-fault-plan-stays-in-the-production-images.md) (the fault
  plan in the production images); [ADR 0152](0152-the-owners-release-candidate-choices.md)
  items 6 and 11; planning/TEST_PLAN.md rows T-DEP-05 to T-DEP-07.

## Context

The three state drills require, among the probe records written before an
instance replacement, a restart or a redeploy, a parked case and, while A2A is
claimed, a vendor-task wait, each read back with an identical content hash and
then completed with 0 resends. On a healthy release candidate neither state
lasts: a case parks only when a dependency fails, and a counterparty that
answers within the request closes every vendor round. The scheduler ticks run
every 5 minutes and take both states up, which would change the hashes between
the write and the read-back.

## Decision

1. Parked case: the model-provider fault of the production images' fault plan
   (A4_FAULTS model_provider=http_5xx, ADR 0128). The intake's model call fails
   and the case parks as dependency_unavailable. On Compose desk is recreated with
   A4_FAULTS_DESK and recreated again without it; on Cloud Run a desk revision
   sets A4_FAULTS and the next removes it, both revision names recorded.
2. Vendor wait: a real outage of counterparty while the stubborn persona's case
   (dev-115 by default) is uploaded. Desk opens the round and commits its
   opening message, the card fetch or the send fails, and the case parks with a
   round that is not terminal. No value of A4_FAULTS can produce this state:
   counterparty reads no fault plan and fails a task whose model fails. On
   Compose the counterparty container is stopped and started. On Cloud Run
   counterparty's ingress is set to internal and back to all: desk has no VPC
   egress, so its calls to counterparty's run.app address count as external and
   are refused. Ingress is a service setting, so no revision is created; the
   switch passes only when ingress reads all again with counterparty's latest
   ready revision and image digest unchanged. The restore runs in a finally, up
   to three tries, and prints the manual command (with a placeholder project)
   when all fail. A wait that is not observed stops the write.
3. Ticks: every drill pauses the ticks from the first write through the
   read-back window and resumes them in a finally (Cloud Scheduler pause and
   resume; the Compose tick service stopped and started), printing the manual
   step when the resume fails. Completion is then read after the resume.
4. All of it lives in evals/release/ (probes.py and the drills), outside src/,
   db/ and deploy/.

## Alternatives

- Vendor wait through a desk revision that points A4_VENDOR_BASE_URL at a
  refused address: a configuration change of desk, a new revision, and a
  stored round would name the wrong address.
- Removing desk's run.invoker binding on counterparty: IAM changes take minutes
  to apply in both directions.
- Test-only kill points (tests/wiring): not in the production images, which the
  drills must use.

## Consequences

- Grading risk: low. Both states are produced by real failures on the
  production images; each drill records how.
- Technical risk: medium. A failed ingress restore leaves counterparty
  unreachable until the printed command runs; a failed resume leaves the ticks
  paused. Each cloud read of the vendor wait is a migration-job execution of
  about a minute, which must fit the drill's hold. The propagation wait of 45 s
  is a first value that the first live run confirms.
