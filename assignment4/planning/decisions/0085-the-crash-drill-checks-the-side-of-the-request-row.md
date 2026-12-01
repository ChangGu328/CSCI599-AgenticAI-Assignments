# ADR 0085: The Crash Drill Checks on Which Side of the Request Row It Killed

- Captured at (UTC): 2026-11-30T22:21:05Z
- Status: accepted. Agent decision under the owner's instruction to advance
  the feature milestones M4 to M8 (prompt record 2026-11-26T07:33:02Z); a
  correction of the M6 crash drill (check T-HITL-07).
- Milestone: M6.
- Source: `deploy/m6_checks.py`; plan row A-2 (the five boundaries);
  `planning/evidence/m6-t-hitl-07-crash-attempt-baa8c4b5-20261130.json`.

## Context

The drill on the images of `baa8c4b5` reported 20 of 20. Reading its trials
showed that the three trials named after_request_row had no request row when
desk was killed. The drill's trigger held the first write of the channel
approval_request_id, and the graph's start step writes every channel of the
input, this one as null, before any node ran. Those trials therefore killed desk
at the start of the case and measured another boundary than the row asks. The
drill also recorded a case whose request never became pending as skipped, which
could have hidden a failure.

## Decision

1. The trigger holds the write only when the case's request row is committed,
   so that the write it holds is the request node's own.
2. A trial of the first two boundaries passes only when the database shows no
   request row (before) or one request row (after) at the restart. A case that
   does not reach a pending request afterwards is a failed trial; only a case
   whose pending proposal pays nothing is made again, and its proposal is kept.
3. The report of that run is kept as an attempt and is not evidence of the row.
   The services' images do not hold the drill, so they stay the same; the crash
   part runs again on them.

## Alternatives

- Keep 20 of 20 and rename the three trials: the row's five boundaries would be
  four.

## Consequences

- Grading risk: low; without the correction a claim of the report would have
  been false.
- Technical risk: low; a test-side change.
