# Owner Instruction: Prepare M8 in Parallel With M7

- Captured at (UTC): 2026-11-15T07:36:15Z
- Message time: the brief that relays the instruction arrived shortly before
  2026-11-15T07:34:19Z, the first clock reading of this work unit.
- Source: the owner's request, relayed in English by the coordinating agent
  session that started this side session. The owner's own words were not
  visible to this session; the relayed text is the brief of that session.
- Capture mode: reviewed English summary of an agent-relayed instruction. It
  is not a translation of the owner's words.
- Relevant milestones: M8 (preparation only); M7 runs in parallel in another
  session.
- Authority: owner instruction, as relayed. It authorizes offline preparation
  of M8 on its own branch. It does not pre-approve M8: the M7 pre-approval
  (ADR 0072, on the M7 branch) covers M7 only.
- Working branch: `a3/m8-deployed-acceptance`, created from `origin/main` at
  `550e949`.

## Relayed request

The owner asked for the M8 preparation (deployed acceptance and code freeze)
to start now, in parallel with the M7 deployment work. The relayed brief also
states the owner's standing preferences: full marks first, one batch of
questions, and minimal repeated checks in M6 and M7.

The brief orders the work:

1. one batched list of the questions only the owner can settle for M8, each
   with the grading risk, the technical risk and a recommendation, posted in
   the first hour, without waiting for the answers;
2. the 44 fault drills of TEST_PLAN Section 12 as procedures or scripts with
   inject, observe and restore steps, UTC times and a `DRY_RUN` mode, and the
   restart drill of T-REL-05;
3. the grader-task runner for GT-01 to GT-26 over the web chat API, with
   laptop-on and laptop-off labels, and manual prompts for the Telegram and
   mailbox steps;
4. the timed 16-step video dry-run checklist and the adapted routing-log
   command;
5. one new evidence file that judges each clause ADR 0035 carried to "before
   the M8 evidence run" and each M5 row carried to M8.

## Agent interpretation

- In scope: new files under `assignment3/` only (`scripts/m8_*.py`, tests
  against labelled test doubles, `deploy/m8-*.md`, one judging evidence file),
  plus prompt and decision records and their events. ADR numbers 0080 to 0089.
- Not in scope until M7 is merged: edits to `README.md`,
  `planning/TEST_PLAN.md`, `planning/MILESTONES.md`,
  `planning/milestones.json`, `src/a3_supervisor/`, `src/a3_web/`,
  `deploy/deploy.sh`, `Dockerfile`, `a3_assistant/hermes_config.py` and
  `a3_assistant/isolation.py`. M7 owns them.
- Not approved by this instruction: any cloud resource, any paid call, any
  live drill, the seed planting, a push, a pull request, a merge, or marking
  M8. Live M8 runs start only after M7 reports its own deployed checks
  finished, the cost is reported, and the owner gives the M8 go-ahead.
- One read-only, free check of the instance at the end of the offline work is
  allowed by the brief: describe the instance URL and fetch `/health` once,
  with no polling.
- The sealed held-out suite is written by another session outside the
  repository and is not opened here.
