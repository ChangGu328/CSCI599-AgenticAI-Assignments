# ADR 0080: M8 Preparation Design (Offline Tools and Procedures)

- Captured at (UTC): 2026-11-15T08:13:15Z
- Status: proposed; agent proposals adopted for the offline preparation under
  the owner's instruction to prepare M8 in parallel with M7. Nothing here is an
  owner decision, approves a live run, or approves M8.
- Relevant milestone: M8.
- Source: `planning/prompts/2026-11-15T073615Z-owner-asks-for-m8-preparation-in-parallel-with-m7.md`;
  `planning/TEST_PLAN.md` Sections 9 and 12 to 16; ADR 0035; ADR 0081.
- Decision ID: D80.

## Context

M8 runs every acceptance check on the deployed instance and ends with the
code freeze. The deployed runs are serial on one instance, need the owner at
several steps, and include destructive drills. M7 (the container, the start
supervisor, the web UI and the instance) is being built in parallel, so its
interfaces are known only as relayed (ADR 0070, not merged). The owner asked
for one batch of questions and minimal repeated checks.

## Decision (agent proposals)

1. Tools. Standard-library scripts under `scripts/`: `m8_common.py` (shared
   helpers), `m8_fault_drills.py` (the 44 cells of TEST_PLAN Section 12,
   T-REL-01), `m8_restart_drill.py` (T-REL-05), `m8_grader_tasks.py` (GT-01 to
   GT-26), `m8_routing_log.py` (the adapted routing log command of video step
   10 and an offline checker of T-ROUTE-18) and `m8_video_timer.py` (the timed
   16-step dry run, T-VID-01). Procedures in `deploy/m8-*.md`.
2. DRY_RUN by default. Every tool prints its plan and runs nothing unless it is
   given `--live` and a `--confirm` value equal to the target; `DRY_RUN=1` in
   the environment blocks every live run. Two DRY_RUN calls print the same plan.
3. One target per invocation. A drill cell, a restart cycle or a grader task is
   one invocation; repeated cycles are run by the procedure. The tools never
   wait inside a loop: a waiting step is one straight-line pause before one
   observation, an operator-paced prompt that blocks on input, or a blocking
   gcloud operation. This keeps `tests/test_no_sleep_polling.py` (T-PRO-06,
   ADR 0062 point 2) at zero findings without a new exemption, and
   `tests/test_m8_common.py` checks it again with the shared pause counted as a
   sleep, because the scanner judges calls file by file.
4. Keys. The API server key, the operator key and the bot token are read from
   environment variables only, never printed, never stored and never passed as
   an argument; every record passes through a redaction of the held keys. An
   agent command never reads or enters a secret value: it only disables or
   enables a secret version, changes an IAM binding, or uploads and deletes
   crafted synthetic snapshot objects. Every step that enters a value is an
   owner step.
5. Verdicts. Automatic checks decide only what they can measure (status codes,
   times, `/health` fields, log lines); the expected behaviour of a cell or a
   task is an operator question. Only a target whose every part passed is
   "pass"; a missing operator answer is "needs_review"; a failed check or a
   "no" is "fail".
6. Interfaces. The relayed M7 interface is kept in named constants
   (`m8_common.py`) and printed in every plan, so that a difference from ADR
   0070 shows before a live run and is fixed in the tool with its tests.
7. Prerequisites. A drill whose feature is missing on main is marked with its
   prerequisite and refused live until the operator confirms it: the second
   cloud model (F03, F04, F06), a 404 fault switch (F04), a way to switch the
   mocked 429 on the instance (F05), the sign-in state source (F03).
8. Evidence. Raw results go to `.artifacts/m8/` (ignored by Git). After a live
   run a new evidence file lists every target with its verdict and UTC times and
   the SHA-256 of each raw file; failures are kept unchanged.
9. Judging record. `planning/evidence/m8-carried-clauses-judging-20261115.json`
   judges the 69 clauses that ADR 0035 carried to "before the M8 evidence run"
   and the 23 M5 rows carried to M8, and is the judging record that ADR 0035
   asks for its 9 rows of that target. It marks a row met only on stored
   evidence and names every re-reading it relies on.
10. Order of the live run (`deploy/m8-run-plan.md`): the gates first (ADR 0035
    rows, the owner's go-ahead), then the laptop session (T-ROUTE-15 rerun,
    T-SEC-13), the grader tasks in both laptop states, the restart drills, the
    fault drills with the destructive ones last and F07 as the Google renewal,
    the freeze candidate, the held-out runs, the video rehearsals and the
    preliminary soak.

## Alternatives

- One long-running orchestrator that runs all 44 cells and the restart cycles
  unattended: rejected; it needs waiting loops (a new exemption in a file that
  another milestone also edits), it would run destructive steps without a
  person at each step, and most cells need an owner step anyway.
- Polling `/health` for the exact recovery moment: replaced by one observation
  at the limit of the criterion (healthy within 120 s is shown by a check at
  120 s) plus the time of the `dependency_state` log line.

## Consequences

- Grading risk: none from the tools themselves; they make no claim. The live
  results they produce are the evidence, and an interface difference from ADR
  0070 found late could cost time before the freeze.
- Technical risk: the tools target an interface that is not merged yet; the
  log kinds `boot_complete`, `heartbeat`, `registration` and
  `dependency_state`, the `/health` field names and the secret names must be
  compared with ADR 0070 before the first live run. Recovery times are read
  from logs, so they depend on the laptop clock and the log timestamps agreeing
  (both NTP-synchronised).
