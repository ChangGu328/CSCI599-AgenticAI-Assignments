# The Owner Approves Temporary Token Creator Grants for Two Live Checks

- Captured at (UTC): 2026-11-25T07:37:05Z
- Source: project owner, current conversation of the M3 session; one answer
  chosen in a question dialog.
- Capture mode: faithful English translation from Chinese. The agent wrote the
  question, the options and their descriptions in Chinese; the owner chose one
  option.
- Capture note: the answer arrived shortly before this clock reading; its exact
  arrival time was not captured.
- Milestone: M3 (live checks T-SAFE-18 and T-GATE-40).
- Authority: explicit user decision, in answer to the agent's question.
- Working branch: `a4/m3-walking-skeleton` at `a8c1f3fd`.

## Translated request

The agent's question, translated: "Two live checks need a temporary IAM role on
your Google account (roles/iam.serviceAccountTokenCreator, only on the four
service accounts of the Assignment 4 project: desk, counterparty, gate and
sched), to send requests as those identities: T-SAFE-18 verifies that desk and
counterparty cannot obtain another role's secrets, and T-GATE-40 verifies the
authentication of the calls between services. Revoked right after the checks.
How to proceed?" The options were:

- "Grant temporarily, revoke after the checks (recommended)": the agent runs
  gcloud to add the four bindings, removes them right after the two checks and
  records the times of adding and revoking in the evidence. No cost. Risk: while
  granted, the owner's account can act as the four service accounts (the owner
  is already the project owner); a forgotten revocation would leave extra
  rights, so the evidence verifies the revocation.
- "Do not grant; record by policy analysis": no IAM change; T-SAFE-18 rests on
  policy analysis alone with "tested as the account" not measured, and
  T-GATE-40's scheduler edges are measured by forcing scheduler runs while the
  gate-to-desk calls with the credential cannot be measured directly. Grading
  risk medium.

The owner's answer, translated: "Grant temporarily, revoke after the checks
(recommended)"

## Agent interpretation

Explicit in the owner's answer:

- Add roles/iam.serviceAccountTokenCreator for the owner's account on the
  service accounts csci599-a4-desk, csci599-a4-counterparty, csci599-a4-gate and
  csci599-a4-sched of the Assignment 4 project, for the live checks T-SAFE-18
  and T-GATE-40 only, and remove each binding right after the check that needs
  it.
- Record the times of adding and removing, and verify the removal, in the
  evidence.

Agent reading, not the owner's words:

- To keep each window short, the bindings on desk and counterparty are added
  for the T-SAFE-18 run and removed right after it; the bindings on gate and
  sched are added only when the owner runs T-GATE-40 and removed right after.
- The account name is not written into any repository file; the evidence names
  it as the owner's account.

Not granted by the answer: any other IAM change, any other role or account, a
deploy, a paid call, or any push, pull request or merge.
