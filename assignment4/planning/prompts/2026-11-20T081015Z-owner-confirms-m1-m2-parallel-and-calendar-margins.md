# The Owner Confirms M1 and M2 in Parallel and the Calendar-Day Margins

- Captured at (UTC): 2026-11-20T08:10:15Z
- Source: project owner, current conversation; a button reply in the desktop
  application.
- Capture mode: verbatim. The reply is the English label of a button. The agent
  wrote both the question and the label; the owner chose it.
- Capture note: the reply arrived while a parallel agent was editing
  `scripts/workflow.py`, shortly before this clock reading; its exact arrival
  time was not captured. The ledger event for this record is written once that
  file is stable again, before anything is done on this reply.
- Milestone: M0 (corrections before the merge); the schedule of M1 to M12.
  Requirements: none directly; ADR 0019 item 7, ADR 0017 item 11 and ADR 0011
  item 4.
- Authority: explicit user instruction, in answer to the agent's question.
- Working branch: `a4/m0-planning` at `ea8100e`, with the integrated fixes not
  yet committed.

## Translated request

The agent's question, shown in the next-step box: "Confirm M1 and M2 in
parallel and the calendar-day margins (RC Dec 4, freeze Dec 6)?" The buttons
were "Confirm both" and "Revert them". The owner's reply:

"Confirm both"

Earlier in the same turn the agent had written, in Chinese (translated): "M1
and M2 in parallel, and the margins counted in calendar days: release
candidate Dec 4, freeze Dec 6, video Dec 8, upload Dec 9 (instead of Dec 2 and
Dec 4 in ADR 0019). ADR 0019 reserved both points for your approval, and
milestones.json was already changed in e00fe30. Confirm, or change them back?"

## Agent interpretation

Explicit in the owner's reply:

- M1 and M2 run in parallel.
- The margins of ADR 0011 item 4 are counted in calendar days: release
  candidate by 2026-12-04, freeze by 2026-12-06, video by 2026-12-08, upload by
  2026-12-09 23:59 PT.

Agent reading, not the owner's words:

- This is the owner approval that ADR 0019 item 7 and ADR 0017 item 11 reserved.
  It comes after the change of `planning/milestones.json` in commit `e00fe30`
  (M2 depends on M0, M3 on M1 and M2), which therefore stays as it is.
- Documents that describe these two points as the agent's reading are updated
  to cite this confirmation, and it is recorded as a decision record.

Not granted by the reply: the push or the merge of pull request 68, or any
other action.
