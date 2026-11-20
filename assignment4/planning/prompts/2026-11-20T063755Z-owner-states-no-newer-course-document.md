# The Owner States That No Course Document Is Newer Than the Handout

- Captured at (UTC): 2026-11-20T06:37:55Z
- Source: project owner, current conversation; a button reply in the desktop
  application.
- Capture mode: verbatim. The reply is the English label of a button. The agent
  wrote both the question and the label; the owner chose it.
- Capture note: the reply answers the question that the agent put in the
  next-step box at the end of the previous turn. It arrived after the ledger
  event `20261120T063435529727Z-decision-315a5c504d` and shortly before this
  clock reading; its exact arrival time was not captured.
- Milestone: M0 (check T-GATE-01). Requirements: SUB-04.
- Authority: explicit statement of the owner, in answer to the agent's
  question.
- Working branch: `a4/m0-planning` at `ea8100e`, with later records not yet
  committed.

## Translated request

The agent's question, shown in the next-step box: "Has the course published
any document newer than the handout?" The buttons were "None" and "Let me
check". The owner's reply:

"None"

## Agent interpretation

Explicit in the owner's reply:

- The course has published no document newer than the Assignment 4 handout.

Agent reading, not the owner's words:

- The instructor documents for Assignment 4 stay the handout and the sample
  Capability-to-Code Map, identified by digest in M0, together with the
  process-log template that the owner quoted (ADR 0021).
- With ADR 0019 (the due time) and ADR 0023 (no late submission, no grace
  period), this answers the first row of plan Section 14, so check T-GATE-01 can
  be settled. It is recorded as a decision record, as that check's evidence
  method asks.
- If a newer course document appears later, the requirement register is
  checked against it before the next milestone exit.

Not granted by the reply: the push or the merge of pull request 68, or any
other action.
