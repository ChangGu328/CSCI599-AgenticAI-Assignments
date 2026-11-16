# Owner Instruction: Start the 48-Hour Window First, and It Must Be Valid

- Captured at (UTC): 2026-11-15T08:42:20Z
- Message time: arrived while the agent was adding the resource lines, after
  the clock reading 2026-11-15T08:36:49Z and before 08:42:20Z.
- Source: project owner, typed directly in the session that holds the M7
  branch.
- Capture mode: faithful English translation from Chinese, made by the agent.
- Relevant milestones: M7, M8, M9 (T-MEM-10, T-MEM-14, T-MEM-15, T-MEM-11).
- Authority: owner instruction on priority and acceptance.
- Working branch: `a3/m7-deploy`.

## Translated message

"Give priority to getting the 48-hour window running. At the same time it
must be guaranteed that this 48-hour window in the end is a valid result that
can be submitted for the assignment. Give priority to getting the 48-hour
window running."

## Agent interpretation

- The window is started as early as a valid window allows: one last build
  with what the window acceptance test needs from the image (the heartbeat
  log line and bucket object every 60 s, the resource lines), deployed,
  briefly verified, frozen (Git commit, lockfile hashes, image digest, public
  skill commit, instance description), and then started, with the switch of
  ADR 0018 enabled and an external probe of `/health` only.
- Valid means the acceptance test and the void rule of `planning/TEST_PLAN.md`
  Section 13: no production change (image, code, instance configuration,
  skill content, cron definitions, persona files) after the start, no
  heartbeat gap above the limit, no duplicate or uncaught missed delivery, no
  manual recovery beyond the allowed operations.
- The plan's preconditions (M8 complete, a 6-hour preliminary soak before the
  start is recorded) conflict with starting first. The agent's proposal,
  recorded in ADR 0074: the first 6 hours of the window serve as the soak; if
  they show a defect that needs a production change, this window is declared
  void and a new one starts after the fix. M8 checks that need no production
  change run during the window as normal use; checks that need one (the fault
  drills that change a secret or an IAM binding) do not run inside the window.
- Not read into the message: any change of the cost, of the restart cadence,
  or of the evidence rules of Section 13.
