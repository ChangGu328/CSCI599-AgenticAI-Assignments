# Owner Decisions in a Forked Session: Carry the 6-Hour Gate; Window First; Send the Plan to the M7 Session

- Captured at (UTC): 2026-11-15T10:02:11Z
- Message time: three messages typed between the clock readings
  2026-11-15T08:32:06Z and 08:39:59Z, as the forked session reported them.
  They reached the M7 session at about 10:00Z, after the 48-hour window had
  started at 2026-11-15T09:20:57Z.
- Source: project owner, typed in a session forked from the coordinating
  session; relayed to the M7 session by that fork as a cross-session message.
- Capture mode: faithful English translation from Chinese, made by the fork;
  copied here unchanged.
- Relevant milestones and checks: M7, M8, M9; T-DEP-01 (M7 part), T-REL-12,
  T-DEP-12, T-REL-05, TEST_PLAN Section 13.
- Authority: owner decisions (messages 1 and 3) and an owner priority
  (message 2). The plan below is the fork's recommendation; the owner
  approved sending it to the M7 session for execution (message 3) without
  answering its points D1 to D4 one by one, so those are agent proposals
  adopted under message 3.
- Working branch: `a3/m7-deploy`.

## Translated messages

1. Answer to the fork's question "Carry the 6-hour CPU/memory gate to M8/M9
   so M7 can close sooner?": "Yes, carry it."
2. "Prioritize getting the 48-hour verification running first. How do we do
   it?"
3. Answer to "Send your two decisions and this plan to the M7 session to
   carry out?": "Yes, send it."

## The plan as relayed (summary)

- Before the window: (1) deploy the image with the deadline-store fix;
  (2) build a heartbeat log line every 60 s with uptime, boot id and the
  dependency status, including local-model reachability and the Google token
  age; (3) T-REL-05, five stop-and-start restarts with the 95th-percentile
  duration (which sets the planned-restart gap limit) and a memory recall
  after each; (4) freeze record, a fixed normal-use script of at least 3
  Telegram and 3 web UI turns per day covering every skill, an external
  `/health` probe, the restart switch enabled at 180/37, and the UTC start
  from the clock.
- During the window: M7 evidence, pull request, CI and merge touching only
  planning, evidence, README and tests; M8 work that is normal use; the video
  after the window with the switch paused first.
- D1: the window starts before M8 acceptance. D2: the 44 deployed fault
  drills do not run inside the window. D3: the heartbeat is a log line only,
  and the bucket object of Section 13 is re-decided. D4: the slow first turn
  after a restart is accepted and recorded, not fixed before the freeze.
- Owner reminders: at least 3 Telegram messages a day to the production bot
  during the window; synthetic calendar events and mail planted before the
  first briefing at 08:00 Pacific.

## Agent interpretation

- Message 1: the 6-hour CPU and memory parts of T-DEP-01 (M7 part) and the
  6-hour run of T-REL-12 are carried to M8 and M9. The premise that the window
  measures them needs one correction: the deployed build has no CPU counter
  (the sandbox exposes no cgroup files; ADR 0075 point 3), so the window
  records memory (summed resident memory every 600 s) but no CPU figure.
- Message 2: the same priority as the records of 08:42:20Z and 08:58:14Z
  (ADR 0074), which the M7 session had already carried out.
- Message 3: the plan arrived after the window started. Its state at capture
  time is recorded in ADR 0076. Step 3 (T-REL-05 before the start) was not
  done and cannot be done inside the window, and the fixed normal-use script
  of step 4 did not exist yet. Both are handled in ADR 0076.
