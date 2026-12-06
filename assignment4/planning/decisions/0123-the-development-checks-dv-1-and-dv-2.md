# ADR 0123: The Development Checks DV-1 and DV-2

- Captured at (UTC): 2026-12-05T19:18:14Z
- Status: accepted; agent decisions under the owner's instruction to start M9,
  carrying out ADR 0041 item 6.
- Milestone: M9 (checks T-EVAL-18, T-EVAL-19, T-GATE-52).
- Source: [owner's start of M9](../prompts/2026-12-05T045920Z-owner-starts-m9-in-a-new-session.md);
  test-set specification draft version 4, Sections 5.6 and 12.1; ADR 0041
  item 6.

## Context

The specification defines two development checks that must pass on the commit
of the sealing build before the set is sealed (12.1): DV-1 (the reader passes
a cited PO number that names an existing PO to the planner, on the three C09-b
development tasks) and DV-2 (the procedure of T-RAG-07 on every session case
of the 30 development sequences). ADR 0041 item 6 said each is added to the
test plan in the milestone that first runs it. Neither was built at M4 or M5,
so neither has run before M9.

## Decision

1. The two checks become test-plan rows T-EVAL-18 (DV-1) and T-EVAL-19
   (DV-2), milestone M9, requirement EVAL-10, method integration test; the
   count lines of the test plan change to 318 checks, M9 21, integration test
   71.
2. `deploy/m9_dv.py` runs both on a Compose database as desk_rw and writes
   JSON reports (schema a4-m9-dv/1) that pass only when every criterion
   passes. T-RAG-07's per-task procedure in `deploy/m5_checks.py` is now one
   function, `rule_double_task`, which T-RAG-07 and DV-2 share, so DV-2 uses
   T-RAG-07's double, rule and pass conditions exactly.
3. DV-1's planner input is the prompt that `CasePlanner.draft_prompt` builds,
   captured by a labelled planner double that records it and refuses to
   answer, so every case parks before a step runs; the reader double returns
   the printed PO number and otherwise the layout extractor's facts, so the
   grounding check of ADR 0119 runs for real.
4. DV-2 reads each session case on its own invoice date. "The world as gold
   session 1 leaves it" is argued from the tables the procedure reads (kb.*,
   erp.vendors, erp.items, erp.vendor_items), none of which gold session 1
   writes; the check fails if the procedure reads any other table.
5. T-RAG-07, DV-1 and DV-2 run on the commit of the sealing build, and the
   seal record lists their reports.

## Alternatives

- Seal without them: 12.1 makes them preconditions of the seal.
- Replay session 1 into the database for DV-2: it changes no table the
  procedure reads, so the replay would add run time and nothing to the result.

## Consequences

- Grading risk: low; the late addition is stated here, and the rows carry
  their source.
- Technical risk: the refactor of `deploy/m5_checks.py` changes the code
  behind the M5 T-RAG-07 evidence; its tests and a rerun pass.
