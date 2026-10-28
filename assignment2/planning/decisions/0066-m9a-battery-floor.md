# ADR 0066: M9a Paid Run on Battery: the 20 Percent Floor Enforced by the Runner

- Captured at (UTC): 2026-10-28T03:06:42.270563+00:00
- Status: the permission to run on battery with a 20 percent floor is an owner
  decision. Enforcing it in the runner, and the up-front estimate method, are agent
  decisions within it.
- Relevant milestone: M9 (part M9a).
- Source: [owner decision on battery runs](../prompts/2026-10-28T030029Z-m9a-m7-battery-approval.md).

## Decision

1. **The floor is code, not a promise.** `--battery-floor 20` makes the budget check
   the battery (macOS `pmset -g batt`, refreshed at most every 30 seconds) before
   every reservation, so no new turn or judge pass starts below 20 percent. Work in
   flight finishes. If the battery cannot be read, the floor cannot be enforced, so
   new work is refused. A refusal stops the run and fails it visibly, like every other
   stop (ADR 0064, ADR 0065). The report keeps every reading and the floor.
2. **Up-front estimate.** Right before the run, with `caffeinate -dimsu` holding the
   display on, the session reads the percentage and the system's remaining-time
   estimate, and requires that the battery stays above 20 percent for the chosen
   mode's upper duration (75 minutes in parallel) with a 1.5 times allowance. If it
   does not, the session stops and asks the owner. The reading is recorded in the
   pre-run check evidence.
3. **Every other precondition is unchanged:** displays online, `caffeinate -dimsu`,
   no new `pmset -g log` Sleep entry, a clean tree, the USD 45 cap, the M6 merge, and
   the fixes for the reproduced review findings (ADR 0065).

## Consequences and risks

- A floor stop leaves the run part-way, reported as it happened; money already spent
  stays spent. Continuing is the owner's decision.
- Closing the lid or a sudden power loss still interrupts the run. So that a hard
  stop still leaves a record of the paid work, the runner appends each finished
  sample at once (redacted, ASCII) to `<samples>.progress.jsonl`; a normal finish
  removes it, because the samples file then holds every entry. A run never reuses an
  earlier progress file.
