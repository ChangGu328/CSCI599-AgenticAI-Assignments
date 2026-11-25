# ADR 0058: The A-9 Kill Criterion on Cloud Run

- Captured at (UTC): 2026-11-25T21:17:33Z
- Status: accepted. The owner's decision (prompt record 2026-11-25T21:16:12Z).
- Milestone: M3 (spike A-9, live check T-DEP-03; plan row A-9).
- Source: [owner's decision](../prompts/2026-11-25T211612Z-owner-settles-a9-by-the-measured-facts.md);
  [owner's earlier choice of instance-replacement kills](../prompts/2026-11-25T111713Z-owner-chooses-instance-replacement-kills-for-a9.md);
  ADR 0052 item 8, ADR 0057 item 6; evidence
  `planning/evidence/m3-t-dep-03-a9-disconnect-20261125.json`,
  `planning/evidence/m3-t-dep-03-a9-replace-20261125.json`,
  `planning/evidence/m3-t-gate-39-drills-final-20261125.json` and
  `planning/evidence/m3-check-results-d896dba9-20261125.json`.

## Context

Plan row A-9 asks that one run segment finish inside one request under the Cloud
Run timeout, and that a case orphaned by a client disconnect or an instance
replacement be picked up by the next tick. Check T-DEP-03 measures 20 timed
segments and 5 requests killed mid-segment on the deployed skeleton, each to be
resumed by the first tick afterwards. Two runs by the owner on the deployed
services could not produce an orphaned case. In the first, the client closed
the connection mid-segment: Cloud Run kept the request running, and all 5 cases
reached their end state before the next tick. In the second, at the owner's
choice, each kill moved desk's traffic to a new revision and deleted the
revision serving the upload a few seconds into the segment (10 attempts): every
request still finished and answered 201, up to 30 seconds after its revision
was deleted. Both runs timed 20 of 20 segments under the 300-second timeout (at
most 17.7 and 39.1 seconds).

## Decision

1. On Cloud Run a segment cannot be killed from outside: the platform drains an
   in-flight request on a client disconnect and on a revision deletion. The
   deployed check therefore measures what it can: each of the 15 interrupted
   requests (5 disconnects, 10 replacements) left its case in the end state of
   an unkilled run, so 0 cases were lost, and 20 of 20 segments finished under
   the timeout in each run.
2. The tick's resume of a segment that really died is measured where the
   process can be killed: under Docker Compose, the shutdown drills of
   T-GATE-39 (each in-flight case completed, or parked and finished after the
   next start, 0 lost) and the database tests tagged T-DEP-03 (an orphan
   resumed from its upload or its last checkpoint; a segment that loses its
   lease stops at its next write and the tick finishes it), all passing at the
   exit commit.
3. Together these settle the second criterion of T-DEP-03: no interrupted case
   is lost on the deployed services, and a case whose segment dies is resumed
   by the next tick. The deployment gets no crash route: ADR 0052 item 8 keeps
   fault switches out of the deployed services.

## Alternatives

- A test-only route in the deployed desk that crashes a named segment, behind
  the edge credential: it would produce a real orphan on Cloud Run, but it puts
  a deliberate crash path into production code against ADR 0052 item 8, and the
  owner declined it.
- Leaving the criterion open: M3 would stay incomplete over a failure mode that
  the platform does not exhibit.

## Consequences

- Grading risk: medium. The literal criterion asks for 5 of 5 killed requests
  resumed by the tick on the deployed services; the evidence shows instead that
  no external kill orphans a segment there and that the tick's resume works
  where a process can die. Both a9 results are kept with every attempt, so a
  reader can see what was tried.
- Technical risk: low. The draining behaviour helps the design: an instance
  replaced mid-segment finishes its work. An instance lost without draining (a
  host failure) is the case of item 2, covered by the tick.
- Follow-up: none for M3; the A-9 gate is settled.
