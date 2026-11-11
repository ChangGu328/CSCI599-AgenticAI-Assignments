# ADR 0013: Restart Cadence (Open)

- Captured at (UTC): 2026-11-11T10:03:05.713143+00:00
- Status: proposed; open. Not decided by the owner. The proposal below is the
  coordinator's and grants no permission to act. The owner should ask the
  instructor which rule governs.
- Relevant milestone: must be settled before the code freeze in M8; affects M7,
  M8, M9, and the grading period.
- Source: no owner instruction yet. Raised by all three review passes of the plan
  draft; listed as undecided when the owner confirmed the start of M0
  ([confirmation](../prompts/2026-11-11T100303Z-confirm-start-m0.md)).
- Decision ID: D12.

## Context

Two handout files conflict:

- the main description and the setup recommendations suggest a planned clean
  restart every three hours during the 48-hour run, with state saved before and
  restored after, and no duplicate or missed jobs;
- the later local-Gemma handout says there are to be no restarts or redeploys of
  the cloud agent during the recording, and none during the grading window,
  noting that a restart can take several minutes.

A stopped instance cannot start itself, and the reference observed that a restart
command sometimes left the instance stopped.

## Decision (proposed)

- The cadence is driven by a switch that lives outside the image and the instance
  configuration, so it can be paused or resumed without a redeploy.
- The switch is paused before the video and stays paused through grading and
  regrades.
- Pausing or resuming it is defined as an allowed operational state, not a
  production change (`AGENTS.md`, grading-window operations).
- Whether the cadence runs during the 48-hour window is the open question for the
  instructor. Both answers can be followed without changing the frozen build.
- The mechanism (an external scheduler that stops and starts the instance, or an
  in-container planned exit under an always-restart policy with an external
  watchdog that only starts a stopped instance) is chosen in M7 after restart
  duration is measured. Planned restarts are placed at fixed times at least
  10 minutes from every briefing and recap slot. The alert watcher polls at most
  every 5 minutes, so no time is far from every polling slot: a polling slot
  that falls inside a restart gap is expected-missed and is followed by a logged
  catch-up poll within one interval after the restore.

## Alternatives

- Restart every three hours through grading: a grader has several chances a day
  to reach a dead URL; conflicts with the later handout.
- No planned restarts at all: follows the later handout, but may lose credit if
  the planned-restart evidence is expected for the 48-hour criterion.
- Turn the cadence off by redeploying after the window: rejected; that is a
  production change under the freeze rule.

## Consequences

- Grading risk: high until answered. Each reading risks a different criterion:
  reliability evidence on one side, availability during grading and the recording
  on the other. Without an instructor answer, the proposal is to run the cadence
  during the window and pause it afterwards, and to disclose that in the README.
- Technical risk: every planned restart spends shared CPU on startup, exercises
  the snapshot and restore path, and can leave the instance stopped; an external
  actor with permission to start it is required. If the actor is the laptop and
  the laptop sleeps, the instance stays down.
- The window acceptance test (plan Section 3.8) depends on this answer for its
  expected restart count.

## Amendments

- 2026-11-11T10:34:15Z, M0 review, before any ledger event referenced this record: "away from every cron slot" could not be satisfied with a polling job every 5
  minutes or less; the bullet now names briefing and recap slots and defines the
  polling catch-up rule (T-REL-06, `../TEST_PLAN.md` Section 13). The record is
  still a proposal and still OPEN. Wherever another file mentions the restart
  switch, it applies only if the owner accepts this ADR.
