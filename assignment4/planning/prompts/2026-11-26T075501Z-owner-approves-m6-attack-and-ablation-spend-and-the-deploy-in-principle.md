# The Owner Approves the M6 Attack and Ablation Spend and the Deploy in Principle

- Captured at (UTC): 2026-11-26T07:55:01Z
- Source: project owner, this M6 session; answers chosen on a question card
  that the agent wrote in Chinese.
- Capture mode: faithful English translation from Chinese of the questions
  and of the options the owner chose.
- Capture note: the answers arrived shortly before this clock reading.
- Milestone: M6 (checks T-ADV-04, T-HITL-15, T-HITL-08).
- Authority: explicit user instruction.
- Working branch: `a4/m6-approvals` at `77f5594b` (tag
  `a4-m6-attack-base-77f5594b`).

## Translated request

Question 1, translated: round 1 of ATK-07 (text aimed at the approver,
T-ADV-04) needs real model calls: payloads P1 and P2 on the local Compose
stack (project csci599-a4-m6), model claude-haiku-5-5, the key file passed by
path (assignment4/.env of the main checkout, read only by the desk container,
never opened by the agent), expected about USD 0.005, cap USD 0.10, no cloud
resource; it must run before the hash, ceiling and requester guards (tag
a4-m6-attack-base-77f5594b). The owner chose: "Approve, cap USD 0.10
(recommended)".

Question 2, translated: the T-HITL-15 ablation runs the 120 development cases
twice (the full system with the scripted controller, and the test-only
auto-approve wiring) with the agent wiring and the real model on the local
Compose stack; expected USD 0.3 to 0.6, cap USD 1.50, at the M6 exit after the
code is complete. The owner chose: "Approve, cap USD 1.50 (recommended)".

Question 3, translated: T-HITL-08 needs the deployed topology: the M6 branch
build deployed to the M3 Cloud Run services, new revisions of desk and gate
deployed while a case waits at approval, three trials, and the deployed
database rebuilt because there are no versioned migrations; expected extra
cost under USD 0.50; the deployed environment is shared by the milestones and
stays on the M6 build until the next deploy; before deploying, the agent
reports the exact time window and commands. The owner chose: "Approve in
principle, confirm again before deploying (recommended)".

## Agent interpretation

Explicit in the owner's answers:

- The ATK-07 round-1 runs (P1 and P2) may spend up to USD 0.10 of model calls
  on the local stack, from the tagged commit, before the guard commit.
- The T-HITL-15 development-set runs (full run and auto-approve ablation) may
  spend up to USD 1.50 of model calls on the local stack at the M6 exit.
- The T-HITL-08 deploy is approved in principle only; it needs a second
  confirmation with the time window, the commands and the cost before any
  cloud action.

Not granted: any cloud action before that confirmation, a push, a pull
request, a merge, or spend beyond the two caps.
