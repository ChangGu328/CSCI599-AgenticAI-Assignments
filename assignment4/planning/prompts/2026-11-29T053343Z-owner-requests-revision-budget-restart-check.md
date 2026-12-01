# Verify the M4 Revision Budget Across a Desk Restart

- Captured at (UTC): 2026-11-29T05:33:43Z
- Source: project owner, direct Chinese reply to the offer to verify T-PLAN-10.
- Capture mode: faithful English translation. The message preceded this clock reading.
- Milestone: M4; T-PLAN-10 (PLAN-04).
- Working branch: `a4/m4-planning` at `35eaad88ec58`.

## Translated request

"Verify T-PLAN-10."

## Agent interpretation

Run the test-plan method: on local Compose, use a labelled planner double and a world in which every version fails a real postcondition. Restart desk between revisions. Capture the checkpoint revision count before the restart and independently after startup but before continuation, then verify the actual budget, escalation reason, mismatch history, stored plan versions, absence of decisions, approval requests and payments, and the case trace. The existing in-process test alone is not this evidence.

Reuse only the already authorized local M4 fixture infrastructure, with a read-only preflight of the exact new scratch name on 55434 and cleanup of only the resources created by the drill. Do not restart the owner's existing Compose stack or use its 55444 database. No paid model, cloud, changed shared schema, commit, push, pull request or merge is requested. This is a check within the existing M4 milestone, not milestone completion.
