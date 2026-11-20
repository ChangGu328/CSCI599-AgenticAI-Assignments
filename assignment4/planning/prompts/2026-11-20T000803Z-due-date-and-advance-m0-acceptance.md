# The Owner Gives the Due Date and Asks to Advance the M0 Acceptance

- Captured at (UTC): 2026-11-20T00:08:03Z
- Source: project owner, current conversation; a message sent while the agent
  was recording the adoption of ADR 0001 and ADR 0016.
- Capture mode: faithful English translation from Chinese; the date, the time
  and the time zone were written in English and are kept verbatim.
- Capture note: the message arrived after the ledger events of ADR 0018 and
  before this clock reading. Its exact arrival time was not captured.
- Milestone: M0; affects every later milestone. Requirements: SUB-04.
- Authority: explicit user instruction.
- Working branch: `a4/m0-planning` at `2ce8ca3`, with ADR 0018 recorded and not
  yet committed.

## Translated request

"Due date: Dec 10, 2026 11:59 PM PT. Move the M0 acceptance forward."

## Agent interpretation

Explicit in the owner's message:

- The due time T is 2026-12-10 23:59 Pacific Time. On that date Pacific Time is
  standard time (PST, UTC-8), so T is 2026-12-11T07:59:00Z.
- The owner wants the M0 acceptance advanced.

Agent reading, not the owner's words:

- The message is the answer that ADR 0011, item 3, asked for, except the late
  rule and any new course document, which it does not mention. Under ADR 0011,
  items 2 and 3, the due time stays hard, no grace day is planned, and the
  upload is planned one day early.
- "Advance the M0 acceptance" means: record the date, replan the day budget,
  run every M0 exit check that an agent can run, and put the remaining
  owner-only checks to the owner. It does not authorize marking M0 complete
  while an exit check is unsettled, and it does not authorize a push, a pull
  request, a merge, a cloud resource or a paid call.
- Fewer than 17 Monday-to-Friday working days remain (15), so the fallback rule
  of ADR 0003 and ADR 0015 applies: the agent reports it with the options, and
  the owner decides (ADR 0019).
