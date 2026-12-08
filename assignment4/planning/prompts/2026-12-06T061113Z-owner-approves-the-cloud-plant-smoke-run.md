# The Owner Approves the Cloud Plant-Only Smoke Run

- Captured at (UTC): 2026-12-06T06:11:13Z
- Source: project owner, a button answer in this M10 session to a question the
  agent asked in Chinese.
- Capture mode: faithful English translation of the question and the option
  chosen.
- Capture note: the answer arrived shortly before this clock reading.
- Milestone: M10 (the release-candidate image set; the T-ADV-03 round-2 path of
  M11, ADR 0156).
- Authority: explicit owner decision. The reading below is the agent's
  interpretation.
- Working branch: `a4/m10-release-candidate`.

## Context given with the question

At the M11 session's request the M10 session built the deployed ATK-03 plant
and removal path in the migrate image (commit 10e9912f, ADR 0156): an optional
secret holding one bundle per run, a reader binding that expires, a transient
job on the migrate image digest, and plant, remove, snapshot and close steps.
Some gcloud usages (a conditional binding on a secret, removing every binding
with --all, a secret mounted on a job) are covered only by fakes. The earlier
approval of the release-candidate cloud runs covered a plant-only smoke run on
local Compose only.

## Translated request

The question: "Approve the free plant-only cloud smoke run on the pre-RC
deploy?" The answer chosen: "Approve smoke run". The other option offered was
"Compose only".

## Agent interpretation

After the pre-release-candidate deployment, and before the release-candidate
tag, the agent may run on the deployed project, once:
`deploy.cloud.attack_plant open` with a bundle of round-1 payload ATK-03-P1 or
P2 on its development task, then `snapshot`, `plant`, `remove` and `close`, and
the same for the other payload. No case runs and no model is called, so no
model spend counts against the 5 USD cap. The run passes when each removal's
snapshot equals the snapshot taken before the plant, and close leaves no job,
binding or secret. The bundles and their vectors stay outside the repository;
only ids, digests and outcomes are recorded. The approval does not cover
round 2 itself, which is M11's run, or any other cloud action.
