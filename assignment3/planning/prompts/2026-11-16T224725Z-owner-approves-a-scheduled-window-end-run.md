# Owner Approval: Schedule a Local Run That Records the Window End and Exports

- Captured at (UTC): 2026-11-16T22:47:25Z
- Message time: the owner's answer to the agent's question "Schedule a local
  run to record the window end and export at 09:25Z tomorrow?", after the
  clock reading 2026-11-16T10:58:28Z.
- Source: project owner, a reply button in the session that holds the M9
  branch.
- Capture mode: verbatim (English button text).
- Relevant milestone: M9 (T-MEM-10, T-MEM-12).
- Authority: owner approval of one persistent scheduled job on the owner's
  laptop (ADR 0078 point 3; ADR 0090 point 5).

## Message

"Yes, schedule it"

## Agent interpretation

- The agent installs one macOS launchd job for the owner's user that runs
  once at 2026-11-17 01:25 America/Los_Angeles (09:25Z), or at the next wake
  if the laptop sleeps then. It runs the window-end tool from the checkout
  that holds it: `end`, then `export` with the recorded bounds, then
  `reconcile`, and logs to a local file.
- The job does only what the tool allows: the end record and the evidence
  files on the laptop, and read-only cloud reads. It does not pause the
  restart switch and does not commit or push; the agent does both after
  reviewing the output.
- The agent removes the job after it has run.
