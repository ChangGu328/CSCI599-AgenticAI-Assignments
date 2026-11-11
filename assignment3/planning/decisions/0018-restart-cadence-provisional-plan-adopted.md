# ADR 0018: Restart Cadence - Provisional Plan Adopted

- Captured at (UTC): 2026-11-11T10:56:06Z
- Status: accepted. Owner-confirmed. Closes the open question of ADR 0013
  without an instructor answer.
- Relevant milestone: M7, M8, M9, M10.
- Source: [owner instruction](../prompts/2026-11-11T105606Z-start-m1-provisional-restart-lighter-checks.md).
- Decision ID: D18.

## Context

ADR 0013 left the restart cadence open because two handouts conflict: the
description recommends a planned clean restart every three hours during the
48-hour run; the newer local-Gemma handout says no restarts or redeploys during
the recording and the grading window.

## Decision

1. During the 48-hour window the instance performs planned clean restarts every
   three hours, each logged with state save, restore and resumed jobs.
2. The cadence is driven by a switch outside the image and instance
   configuration.
3. The switch is paused before the video recording and stays paused through
   grading and regrades. Pausing it is an allowed operational state and not a
   production change.
4. The README states this behavior and its basis in both handouts.

## Alternatives

- Ask the instructor first. Not chosen by the owner; no answer is awaited.
- No planned restarts at all. Not chosen: the description recommends them and
  they produce the restart-recovery evidence.

## Consequences

- Grading risk: a grader may read planned restarts as an interruption of the
  48-hour run, or read the pause as a change after submission. Mitigation: every
  restart is logged with recovery evidence and the README explains the rule.
- Technical risk: the switch mechanism and restart duration are unverified until
  M7.
