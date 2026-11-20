# The Owner States the Late Rule: No Late Submission and No Grace Period

- Captured at (UTC): 2026-11-20T06:34:13Z
- Source: project owner, current conversation; a typed message in Chinese.
- Capture mode: translated. The owner wrote in Chinese; the English below is
  the agent's translation.
- Capture note: the message answers the question that the agent put in the
  next-step box at the end of the previous turn. It arrived after the ledger
  event `20261120T062549442700Z-note-f767b966c6` and shortly before this clock
  reading; its exact arrival time was not captured.
- Milestone: M0 (check T-GATE-01). Requirements: SUB-04.
- Authority: explicit statement of the owner, in answer to the agent's
  question.
- Working branch: `a4/m0-planning` at `ea8100e`, with the scan-comparison
  evidence and its event not yet committed.

## Translated request

The agent's question, shown in the next-step box: "Does Assignment 4 have a
late rule, or any course document newer than the handout?" The buttons were
"None that I know of" and "Let me check". Earlier in the same turn the agent
had asked in more detail (translated): whether Assignment 4 has a
late-submission rule, for example a penalty per day or no late work accepted,
and whether the course has published anything after the handout, for example
an FAQ, rubric changes or announcements.

The owner's reply, typed instead of a button, translated from Chinese:

"Assignment 4 cannot be submitted late; there is no grace period of any
kind."

## Agent interpretation

Explicit in the owner's message:

- Assignment 4 accepts no late submission.
- There is no grace period.

Agent reading, not the owner's words:

- The due time of ADR 0019, 2026-12-10 23:59 PT (2026-12-11T07:59Z), is a hard
  limit. Nothing can be uploaded or replaced after it, so the upload planned
  for 2026-12-09 23:59 PT and the checks after the upload (submission checklist
  Section 7) must finish before the due time.
- This settles the late-rule part of check T-GATE-01; it is recorded as a new
  decision record, as that check's evidence method asks.
- The message does not say whether the course has published any document after
  the handout, which plan Section 14 also lists before the M0 exit. The agent
  asks again.

Not granted by the message: the push or the merge of pull request 68, or any
other action.
