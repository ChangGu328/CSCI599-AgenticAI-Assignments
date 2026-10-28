# ADR 0082: Deploy Right After the M7 Merge, With the Secrets and Setup Ready First

- Captured at (UTC): 2026-10-28T05:41:38.998011+00:00
- Status: decision 1 accepted by explicit owner decision (2026-10-28T04:54:42Z,
  question 2), relayed by the coordinating session. Decision 2 is the coordinator's
  request to this session for one approval batch; each cloud action still needs the
  owner's approval at the time.
- Relevant milestone: M8 (M6 and M7 as its gates).
- Source: [owner decisions](../prompts/2026-10-28T045442Z-quick-delivery-freeze-deploy.md).
- Amends: [ADR 0080](0080-m8-preparation-in-parallel.md) decision 3 (when the setup
  steps may run). ADR 0080 decision 2 stands: nothing is deployed early, so D12 still
  holds.

## Decision 1 (owner): keep the order; deploy as soon as M7 merges

The owner chose quick delivery without an early deploy. Everything that does not
deploy the application is done first: the M8 scripts are ready, and the owner enters
the keys in Secret Manager ahead of time. The build, the deploy, and the live checks
follow the M7 merge directly.

## Decision 2: what may run before the M7 merge, with approval

- The owner creates the four secrets (`deploy/create_secrets.sh`, or the hand commands
  in `docs/sections/deployment.md`); no agent sees a value.
- The setup batch (`./deploy.sh --setup-only`): one API enablement
  (cloudresourcemanager), the staging bucket, the runtime and build service accounts,
  their IAM bindings, and labels on the existing Assignment 2 repository. It creates
  no service and runs no build.
- The build (`gcloud builds submit`), the deploy (`gcloud run deploy`), and every live
  check wait for the M7 merge and this branch's merge of `origin/main`.

The coordinator collects the owner's approval for these in one batch (the list given
to the coordinator with each command and its effect).

## Consequences and risks

- Grading risk stated by the owner's option: there will most likely be no live URL at
  the recorded due time (2026-10-28T06:59Z). If the work is submitted then, the
  deployment criterion (15 points) and the live proof for the other criteria are
  affected. When to submit remains the owner's decision (ADR 0004).
- Technical risk: setup before the merge uses M8's tooling as committed now; if M7's
  merge changes the build inputs, `./deploy.sh --check` catches it before the build.
- Doing setup early shortens the path after the M7 merge to check, build, deploy, and
  verify. A setup failure (for example an organization policy) surfaces before the
  merge instead of after it.
