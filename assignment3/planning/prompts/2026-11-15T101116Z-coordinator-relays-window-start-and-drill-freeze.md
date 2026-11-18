# Coordinator Relays the Window Start: No Drill on the Deployed Instance

- Captured at (UTC): 2026-11-15T10:11:16Z
- Message time: the message arrived shortly before that clock reading.
- Source: message from the coordinating agent session that started this side
  session; it relays a constraint from the M7 session. Not typed by the owner.
- Capture mode: reviewed English summary of an agent message.
- Relevant milestones and checks: M8, M9; T-REL-01, T-REL-05, T-MEM-13,
  T-MEM-14; the window rules of `AGENTS.md` and TEST_PLAN Section 13.
- Working branch: `a3/m8-deployed-acceptance`.

## Relayed message

The 48-hour window has been running since 2026-11-15T09:20:57Z. Nothing may
deploy, update, stop or restart the instance, or change secrets or IAM.

1. No fault drill (no inject or restore step of F01 to F11), no T-REL-05 stop
   and start drill, and nothing that touches a secret version, an IAM binding
   or the instance's lifecycle may run against the deployed instance; they stay
   procedures with DRY_RUN.
2. Normal use may still run during the window, but only after this session's
   cost report and the owner's M8 go-ahead: the chat turns of the grader tasks
   (laptop on and off), the single held-out suite run, the timed video dry run,
   and run-now of the briefing and recap. Pausing the restart switch before a
   video dry run is allowed operation 2, done by the owner and logged with a
   UTC time.
3. Add an addendum question to the owner list: whether, when and how the 44
   fault drills and the restart drill run at all now, with the options (a)
   record them as not run on the deployed instance, with the offline 44-cell
   fault matrix as the evidence and a plain disclosure; (b) run them after the
   window ends and before submission, leaving the instance exactly as frozen for
   grading; (c) void the window and start a new one; each with its grading risk,
   technical risk and a recommendation.
4. This session's commits stay repository-only and change nothing deployed.

## Agent interpretation

- The M8 order of `deploy/m8-run-plan.md` (drills, freeze and soak before the
  window) no longer holds; the window started without the M8 evidence run.
- The drill and restart tools get a guard that refuses a live run unless the
  operator states that the window has ended or the owner chose to void it.
- The proposal to build and deploy the second cloud model is a production
  change during the window and is withdrawn until the owner answers the new
  question.
