# Owner Decisions: Prioritize Delivery; Hybrid Review Depth; Start M8 Preparation Now

- Captured at (UTC): the owner's instruction at 2026-10-28T04:05:48.387Z and the
  answers at 2026-10-28T04:08:08.166Z, both in the coordinating session.
- Source: the project owner, directly in the coordinating session.
- Capture mode: the owner wrote the instruction and chose the options in Chinese.
  This record gives a reviewed English rendering of them.
- Relevant milestones: the coordinator's verification of every remaining head (M6,
  M7, M9a, M10), and M8.

## Instruction (04:05:48Z)

Coordinator's translation: "Give priority to advancing the project's delivery."

## Question 1: review depth for the remaining heads

The question said:
- Every remaining head (M6, M7, M9a, M10) is reviewed by the coordinator.
- Until now each review has been fully adversarial: every finding is confirmed by
  two verifiers, followed by a completeness critic. That takes about 60 to 90
  minutes per head.
- Earlier rounds caught newly introduced regressions each time.

The owner selected "Hybrid: two verifiers only for major findings". The option said:
- The export check still runs in full: all tests and every Gitleaks scan.
- The review covers only the delta, with fewer lenses aimed at the key risks.
- A blocking or major finding is confirmed by two verifiers. A minor or nit finding
  is checked by one.
- This takes about 30 to 45 minutes per head.
- Stated risk: minor issues and small regressions are more likely to be missed.

Options not selected:
- Keep the full review. M6's PR would come about 08:00Z, and later milestones
  would slip in turn.
- Export checks only. This was the fastest, but the issues the last three rounds
  found only through review would surface during grading.

## Question 2: start an M8 preparation session now?

The question said:
- M8 deploys to Cloud Run and runs the live verification. Deployment is worth 15
  points, and the live proof for the other criteria depends on it.
- M8 is the next step on the delivery critical path, and it had not started.

The owner selected "Start the M8 preparation session now". The option said:
- **Scope:** write `deploy.sh` (Cloud Build, then the `csci599-a2` repository, then
  deploy by digest), `verify_live.py`, and the IAM and Secret Manager plan. Fold in
  the audit's M8 items: cold start, CPU settings, staying available through
  grading, and `STATE_BACKEND=firestore`.
- **No deploy yet.** The actual deploy waits for the M7 gate, and every cloud
  action is asked of the owner first.
- **Secrets:** the owner enters the key values into Secret Manager.
- **Plan:** this is a plan change recorded in an ADR. It does not break D12,
  because nothing is deployed early.

Option not selected: wait for M7 to finish.

## Why this record is outside the repository

The coordinator does not commit. The M8 work unit commits this record unchanged.
The coordinator's verification comments for later PRs cite it for the review depth.
