# ADR 0175: The Scale-In Judge Lists Superseded Revisions Instead of Failing on Them

- Captured at (UTC): 2026-12-07T14:13:30Z
- Status: accepted; agent decision under the owner's pre-approval of
  2026-12-06 (prompt record 2026-12-06T075639Z).
- Milestone: M10 (check T-DEP-05).
- Source: the first T-DEP-05 attempt on the release-candidate-4 deploy
  (evidence m10-t-dep-05-scale-in-attempt-1-rc4-20261207.json) and desk's
  revision list read at 14:12Z.

## Context

The scale-in drill (evals/release/scale_in_drill.py) reads the request logs
from 30 minutes before its start, so that the instances serving before the
idle window are seen. Its new_instances clause required every row of a
service in that look-back to name one revision. The probe writer
(evals/release/probes.py write) makes the parked case on Cloud Run with a
desk revision carrying A4_FAULTS and then one without it, as its docstring
says. In the first attempt these two desk revisions were created at
12:47:17Z and 12:47:47Z, and the drill started at 12:49:10Z. Desk's rows
before the idle window therefore named three revisions, and the clause could
never pass for desk on a drill started within 30 minutes of the write. A
drill started later would see no request at all before the idle window,
because both ticks stay paused from the write on, and the clause would stay
unmeasured. The two modules contradict each other; the deployed build is not
involved.

## Decision

1. Every instance seen before the idle window still counts as old, whatever
   its revision, so the new-instance test is as strict as before.
2. Rows before the idle window of a revision other than the latest ready one
   (read at the drill's start and again at its end) are superseded. They are
   listed per service as superseded_revisions_before and do not fail the
   same-revision clause.
3. Every row from the start of the idle window on must name the latest ready
   revision, which must be the same at the start and the end. A service
   whose rows before the window are all superseded is unmeasured.
4. A test (tests/test_m10_scale_in_drill.py) covers rows of two earlier desk
   revisions before the window. It fails with the old clause.
5. The first attempt stays a failed attempt. It also failed for other
   reasons: no request reached any service in the hold, because of the
   driver's buffered output and its read-back without desk's tick. The
   second attempt is judged with this clause.

## Alternatives

- Start the drill 30 minutes after the write. Rejected: with the ticks
  paused there is then no request before the idle window, so the clause is
  unmeasured.
- Shorten the look-back to start after the write. Rejected: the look-back is
  there to see the instances that served before the window, and a fixed
  shorter span would hide them on other runs.
- Make the parked case without a desk revision. Rejected: the probe writer's
  fault switch is the M10 lead's design and is already evidenced by T-DEP-06.

## Consequences

The clause now matches the test plan's wording ("a new instance id under the
same revision name"): the instances before and after the idle window are
compared under the latest ready revision. Grading risk: a reviewer could read
the change as loosening the check after a failure. The record answers that:
the new-instance test is unchanged, the superseded revisions are listed in
the result, and the change was made before the second attempt's result was
known. Technical risk: a revision switch inside the look-back but after the
drill read the latest ready revision would be listed as superseded; the
drill reads the revisions at its start and its end, and a change between
them still fails the clause.
