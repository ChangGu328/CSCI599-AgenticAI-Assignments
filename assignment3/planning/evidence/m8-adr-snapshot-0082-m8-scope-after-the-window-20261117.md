# ADR 0082: M8 Scope After the Window: Low-Risk Drill Cells, Attended Block Now, No Second Sender

- Captured at (UTC): 2026-11-17T20:36:24Z (clock).
- Status: accepted; owner decisions
  (`planning/prompts/2026-11-17T203555Z-owner-chooses-m8-scope-after-the-window.md`).
- Relevant milestones: M8, M10.
- Source: ADR 0078 point 5; ADR 0081 Q8, Q11, Q15 and Q20;
  `deploy/m8-fault-drills.md`; `deploy/m8-grader-tasks.md`.
- Decision ID: ADR-0082. Narrows ADR 0081 Q20 (b) as adopted by ADR 0078
  point 5.

## Context

The window ended at 2026-11-17T09:25:05Z and the restart switch is paused
(`planning/evidence/m9-restart-switch-pause-20261117.json`). The full fault
matrix would stop and start the graded instance about 46 times, disable and
enable secret versions, change the runtime identity's bucket binding, and
revoke the ChatGPT and Google sign-ins (restored only by the owner). On the
instance, F04 and F05 have no switch (the router admin endpoint listens on
loopback inside the container) and F06 needs the second cloud model, which
was never built, so those cells fail whatever is done. Grading follows the
upload, and the agent must stay unchanged and working until regrades close.

## Decision

1. Fault drills that run on the deployed instance (T-REL-01), each with its
   restore, in this order after the video: F01-R, F01-C (Ollama quit on the
   laptop), F02-R, F02-C (`tailscale down` on the laptop), F01-B and F01-S
   (one instance boot and one stop-and-start with Ollama quit), F10-B (two
   crafted snapshot objects, uploaded create-only and deleted in the
   restore), and F08-R when the owner can run the second Telegram consumer.
2. Not run on the instance, recorded as such and disclosed in the README and
   the security audit, with the offline fault matrix (T-REL-02,
   `tests/deploy/test_fault_matrix.py`) as the evidence that exists: F02-B,
   F02-S, F03, F04, F05, F06, F07, F08-B, F08-C, F08-S, F09, F10-R, F10-C,
   F10-S and F11. T-REL-01 therefore stays unpassed; the final rubric audit
   carries it as an owner exception.
3. The 5-cycle stop-and-start restart drill (T-REL-05) runs after the video,
   and GT-08 uses one of its cycles in each laptop state.
4. No second test sender exists: GT-03, GT-04, GT-05, GT-11, GT-13 and GT-23
   and the mail seeds of `deploy/seeds/messages.json` are recorded as not
   run and disclosed.
5. The owner's attended block runs now (calendar plantings and Telegram
   messages of the grader tasks in both laptop states, then the video). The
   video therefore comes before the drills, unlike ADR 0078 point 5.

## Alternatives

- All 44 cells (ADR 0081 Q20 (b) as adopted): rejected by the owner; risk of
  a broken graded agent after a failed restore, and several cells cannot pass.
- No drills at all: not chosen; the low-risk cells give deployed evidence for
  the local-model, Tailscale-path and snapshot failures without touching a
  secret, an IAM binding or a sign-in.

## Consequences

- Grading risk: T-REL-01 is not passed (at most 7 of 44 cells run); the six
  email grader tasks are not run. Both are disclosed.
- Technical risk: each instance boot registers a new Tailscale node (known,
  disclosed); the owner removes stale offline nodes afterwards. F10-B relies
  on the restore skipping the crafted snapshots, as the offline tests show; a
  good snapshot is confirmed first.
- Cost: none beyond normal use.
