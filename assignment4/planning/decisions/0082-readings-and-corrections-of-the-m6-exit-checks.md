# ADR 0082: Readings and Corrections of the M6 Exit Checks

- Captured at (UTC): 2026-11-30T21:03:17Z
- Status: accepted. Agent decisions under the owner's instruction to advance
  the feature milestones M4 to M8 (prompt record 2026-11-26T07:33:02Z). The
  owner may change any item.
- Milestone: M6 (checks T-HITL-02, T-HITL-05, T-HITL-06, T-HITL-07, T-HITL-08,
  T-HITL-10, T-HITL-12, T-HITL-14, T-HITL-15, T-OBJ-07, T-GATE-72).
- Source: the M6 rows of `planning/TEST_PLAN.md`; ADR 0040 item 5; ADR 0081;
  the prompt records of 2026-11-26 on the attack, ablation and deploy approvals.

## Context

A review of the M6 check code by its author found that the Compose run of
2026-11-26 on commit `b04a7124`
(`planning/evidence/m6-compose-checks-20261126/`) reported four checks as
passed although they measured less than their rows ask, and that one rule of
ADR 0081 item 4 could leave a request that nobody can decide. A restart of the
owner's machine before 2026-11-30 also removed the session scratch directory
with the results of the browser check, the restart and crash drills, the
double-submit pairs and both ablation runs, none of which had been copied into
the repository.

## Decision

1. Correction of ADR 0081 item 4. Every decision is bound to the hash the form
   showed, which must equal the stored hash. The hash that gate recomputes must
   equal it too for an approval and a lower amount. A reject and a request for
   more evidence, which pay nothing, stay open when the recomputed hash
   differs; under item 4 as first built such a request could never be decided,
   while the page told the controller to reject it.
2. The run of 2026-11-26 is kept as an attempt and is not the evidence of any
   check that item 3 changes. Its files are not edited.
3. Corrections of the checks, none of which weakens a row:
   - T-HITL-02 takes the routes from gate's own route table and calls them with
     the clerk's desk session cookie as well as with no session. POST /login is
     the sign-in itself and is called with the clerk's account.
   - T-HITL-10 runs the mutant interrupt node that the row asks for, with a
     control on desk's own node in the same graph. The first run had no mutant.
   - T-HITL-12 compares every field of the packet page, the untrusted texts
     included, with a value computed from the rows that the request id leads
     to, and adds the statement log of the database for a render and a positive
     control of the access log. The first run compared nine fields.
   - T-HITL-14 opens the pages in a headless browser and compares parent,
     trigger values and each diff item with the stored rows. The first run used
     an HTTP client and compared the kinds of diff items only.
   - T-HITL-07 counts a crash trial only when the process was killed while the
     database held it at its boundary, and T-HITL-06 counts every later trace
     event of desk, not only case events.
4. T-HITL-07 boundaries: before the request row, after the request row and
   before its checkpoint, after gate's commit with the resume undeliverable,
   while gate waits for desk's answer to the resume, and while desk finalizes
   the resumed case. The kill is SIGKILL of the container's process. The moment
   is held by a table lock or by a drill trigger that the administrator creates
   for one trial in the local database and drops after it.
5. T-HITL-08 is run by the owner with `live redeploy`, because it signs in
   with the owner's passwords; the row counts come from the rows report.
   A trial that does not end as the row asks fails the criterion.
6. T-HITL-15 approves through gate's own forms. Gate's guards still apply, so
   a case that the scripted controller rejected for an amount above the ceiling
   would not be paid by the ablation; such a case would fail the row and be
   reported, not excluded.
7. T-OBJ-07 compares with the M3 corpus and the corpus of
   `planning/evidence/m6-hitl-corpus-20261126.json`. The Agent Inbox user
   interface (TypeScript) and the outbox pattern page (no code) are listed and
   not compared.
8. T-GATE-72: at the M6 exit commit no feature milestone is complete, so the
   map has no feature row; the row of this feature is added in the first commit
   after the completion event. The merge gate runs
   `tests/test_deliverables_current.py` with the unit tests.
9. Results are written to a durable directory outside the repository while a
   run goes on and copied into `planning/evidence/` right after it.
10. The ceiling comparison with gold on the development set, first made with a
    scratch script that no longer exists, is a test of the repository
    (`tests/test_app_m6_ceiling.py`).

## Alternatives

- Keeping the first Compose run as evidence with a note: the rows' conditions
  would not be met by what was measured.
- Refusing every decision on a changed packet: safe, but the case would wait
  for ever and would be a case dropped in practice (plan Section 5).

## Consequences

- Grading risk: low after the reruns. The first run overstated four checks; the
  correction is recorded instead of replaced.
- Technical risk: low. Item 1 opens only outcomes that pay nothing, and a test
  covers each outcome.
