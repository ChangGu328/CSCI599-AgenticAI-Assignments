# Owner Instruction: All Operations Pre-Approved; Window First; It Must Not Need a Re-Run

- Captured at (UTC): 2026-11-15T08:58:14Z
- Message time: arrived while the agent was deploying the release candidate,
  between the clock readings 2026-11-15T08:42:20Z and 08:58:14Z.
- Source: project owner, typed directly in the session that holds the M7
  branch.
- Capture mode: faithful English translation from Chinese, made by the agent.
- Relevant milestones: M7, M8, M9.
- Authority: owner instruction; widens the pre-approval of ADR 0072 from the
  M7 operations to all operations of this work, and repeats the adoption of
  every recommendation of the agent.
- Working branch: `a3/m7-deploy`.

## Translated message

"I pre-approve all operations and adopt all of your recommendations in
advance. Make sure as soon as possible that the 48-hour window is started
first, and at the same time guarantee that the 48 hours will not need to be
run again. Leave out unnecessary checks and reviews."

## Agent interpretation

- Same priority as the record of 08:42:20Z (ADR 0074), with one addition: the
  window must be valid on the first run. Before the start the agent therefore
  shows on the instance the things whose failure would void the window or
  make it fail its acceptance: one planned restart through the switch of
  ADR 0018 (the instance comes back by itself and the heartbeat gap stays
  under the limit), one scheduled job delivered through the scheduled path
  (run-now), the heartbeat line and object, and the memory headroom.
- Pre-approved: every operation this needs, including the cloud actions of
  the window (the restart switch object, the external probe) and the memory
  size of ADR 0074 point 5. The owner-only actions of `AGENTS.md` stay the
  owner's; the cost rule's report is still given.
- Checks: only those whose failure could void the window or fail its
  acceptance, each run once; no other review round.
