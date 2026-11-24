# The Owner Accepts the Redefinition of the A-4 DDL-Right Condition

- Captured at (UTC): 2026-11-21T07:07:31Z
- Source: project owner, current conversation; a button reply in the desktop
  application.
- Capture mode: verbatim. The reply is the English label of a button. The agent
  wrote the question and both labels; the owner chose one.
- Capture note: the reply arrived shortly before this clock reading; its exact
  arrival time was not captured. The decision record it answers, ADR 0037, was
  a draft outside the repository when the owner answered; its content is
  described below.
- Milestone: M1 (check T-DEP-01; spike A-4); M3 (check T-GATE-35).
- Authority: explicit user decision, in answer to the agent's question.
- Working branch: `a4/m1-risk-spikes` at `892c584`.

## Translated request

The agent's question, shown in the next-step box: "For T-DEP-01's DDL-right
condition: accept the redefinition in ADR 0037, or keep the first gate and
waive it?" The buttons were "Accept redefinition" and "Keep and waive". The
owner's reply:

"Accept redefinition"

The options as the agent explained them in its closing message, written in
Chinese (translated):

"Needs your decision: how T-DEP-01's condition 'desk_rw holds no DDL right' is
settled.

- Accept the redefinition (recommended): change the condition under rule 2,
  and T-DEP-01 counts as passed. The record states that the change came after
  the first failure, keeps both results, and states that under the old
  condition the same data fails. The reason for the recommendation: the old
  check already left template0 out because no one can connect to it; the new
  check applies the same reasoning with a measured connection instead of the
  catalog flag. Grading risk medium: a literal reader sees a condition
  narrowed after a failure; your decision reduces that.
- Keep the old condition and waive it: the condition is recorded as failed,
  the design item is decided again under the second branch of M1 exit line 2,
  and T-DEP-01 is recorded as waived in the M1 report. Grading risk: no one
  can say the condition was narrowed, but M1 has a waived check, and a waiver
  is not a pass.

The technical risk is the same either way: the server refuses desk_rw's
connection, so the right cannot be used, but only the connection path that the
services use was measured. In both cases the M3 deployed check T-GATE-35 is
strengthened to measure database-level rights as well."

Before the question, the agent reported the two errors that independent checks
found in its first version of ADR 0037: it described the first gate wrongly
(that gate selected the databases by the catalog flag `datallowconn`:
`cloudsqladmin`, `postgres`, `spike` and `template1`, and counted CREATE and
TEMPORARY on all of them, whatever `desk_rw`'s CONNECT privilege), and it did
not follow rule 2 of the test plan (old condition, new condition and reason,
before the row changes; the gate was changed in commit 892c584 and run before
any decision record existed).

## Agent interpretation

Explicit in the owner's reply:

- The owner accepts the redefinition of the DDL-right condition of check
  T-DEP-01 that the draft of ADR 0037 proposes: a CREATE or TEMPORARY right
  counts only on a database that accepts `desk_rw`'s connection, measured by a
  connection attempt.

Agent reading, not the owner's words:

- ADR 0037 is recorded with the status "accepted; owner decision", with the
  old condition, the new condition, the reason and the order of events, as
  rule 2 requires.
- The T-DEP-01 row changes only after ADR 0037 is recorded, to cite it. Check
  T-GATE-35 (M3, not yet run) gains the database-level measurement for
  `desk_rw` and `vendor_rw`, as the draft's item 5 says; plan Section 5 and
  Section 13, row A-4, are read through ADR 0037.
- The M1 acceptance report settles T-DEP-01 as passed under the redefined
  condition, cites ADR 0037 and states the first gate's verdict.

Not granted by the reply: a push, a pull request or a merge, or a change to
any other check.
