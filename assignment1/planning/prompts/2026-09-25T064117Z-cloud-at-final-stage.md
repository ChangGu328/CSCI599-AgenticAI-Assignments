# Owner Decision: Cloud Deployment at the Final Project Stage

- Captured at (UTC): 2026-09-25T06:41:17.725593+00:00
- Source: two owner messages in the current conversation; original message times are unavailable.
- Capture mode: faithful English translations of Chinese input, not verbatim English quotes.
- Milestones: M1, M2, M6, M7; requirements: OWNER-07, OWNER-08, OWNER-09, OWNER-10, DEPLOY-01, LIVE-01.
- Branch: docs/a1-final-cloud-stage.
- Starting revision: 404a55d09073f622678f5412422f1c458398e52b.
- Dependency branch: a1/m1-compatibility, containing the verified compatibility work this change revises.

## Earlier instruction, now clarified

No project has been created yet. GCP deployment can continue after the project runs locally.

## Latest controlling instruction

No project has been created yet. GCP deployment will take place at the end of the project.

## Effect and agent interpretation

The project in these messages is the GCP project, based on the preceding missing
cloud-project configuration check. The latest instruction replaces an early-cloud
schedule with a final-stage cloud schedule. Record cloud project creation and
readiness as M6 work after local M2-M5 implementation and verification; preserve
M7 for final documentation, packaging, and submission using live release evidence.
Cloud access is no longer an M1 completion gate. It remains unverified and mandatory
before the final live release. The earlier wording does not authorize deployment
immediately after a minimal local M2 service under the latest instruction.

This work unit updates instructions, plans, and evidence and closes M1 only if its
remaining compatibility gates have actual evidence. It does not start M2 runtime
implementation, create a cloud project, modify billing/IAM/APIs, or deploy anything.
The final Cloud Run grading requirement is unchanged. Preserve prior failed and
in-progress records and add a superseding decision instead of rewriting history.
