# Correction Record: Requirement Lists and Traceability Checks (Rubric Audit G65)

- Captured at (UTC): 2026-10-28T00:50:00Z
- Source: rubric audit G65 (`rubric-gap-audit-d528e58-20261027.md`), routed to M6
  records by the coordinator (prompt record `2026-10-28T001528Z-m6-rubric-audit-pre-freeze-items.md`).
- Work: a subagent of the M6 session made the edits; the M6 session reviewed the
  diff, checked the snapshots byte for byte, and ran the test.
- Snapshots: `m6-requirements-before-g65-20261028.md`,
  `m6-requirements-after-g65-20261028.md`, `m6-milestones-before-g65-20261028.md`,
  `m6-milestones-after-g65-20261028.md`, `m6-test-plan-before-g65-20261028.md`,
  `m6-test-plan-after-g65-20261028.md`. `milestones.json` is unchanged.

## What changed

- `tests/test_traceability.py` now asserts that a requirement row's milestones are
  milestones that schedule its checks as exit checks, that the rows and the MILESTONES
  "Requirements" lists agree in both directions, that every milestone has a
  Requirements list, and that an ID range is written on one line (the range
  "SUB-01 to / SUB-13" was split across two lines and silently not expanded).
- SEC-03 names its M4 part, checked by T-ORCH-03 (a call to a tool the agent does not
  have is never run; `tests/app/test_agents_distinct.py`, listed in the M4 offline
  checks record), and its M6 part, T-SEC-05. No exit check is added to M4.
- TEST_PLAN: T-LIVE-03 cites Section 11 (the held-out protocol), not Section 10; the
  offline mode and T-CON-01 say "the local check set (no CI, ADR 0005)" instead of
  "runs in CI".

## Lists of finished milestones (M0 to M5)

These corrections make each milestone's Requirements list agree with the requirement
rows and with the checks the milestone actually ran. They change neither what those
milestones delivered nor which checks they ran or passed:

- M0 gains a Requirements line: DEP-03 (placeholders only in Git) and SUB-12
  (standalone delivery), whose rows name M0 and whose checks (T-SEC-01, T-FND-01)
  were M0 exit checks.
- M3 no longer lists ROUTE-05: its row says M5, and its only check, T-UI-02, was
  never an M3 exit check.
- M4 adds SEC-02 (T-SEC-04 for the SQL tool as bound to the Data Agent was an M4
  exit check that passed in the M4 completion record v3) and a scope note on SEC-03.
- M5 no longer lists UI-07 (its row says M8, its check T-LIVE-02 is M8's, and the M5
  completion record defers it to M8), and it names ADR 0034's supporting
  requirements (REL-01, MCP-07, SEC-01, ORCH-04, ROUTE-02, ROUTE-05, RAG-04), each
  checked by an M5 exit check.

The M4 and M5 completion records keep their own `requirements` fields as written;
this record is the correction.

## Lists of open milestones (M6 to M10)

M6 adds MCP-07; M7 adds DEP-03 (image part); M8 widens "DEP-01 to DEP-04" to
"DEP-01 to DEP-07" and adds UI-05, ORCH-01, ORCH-08, MCP-02, and REL-04; M10 lists
"SUB-01 to SUB-06, SUB-08 to SUB-10, SUB-12, SUB-13" on one line (SUB-07 and SUB-11
are M9's) and adds ROUTE-08 and DEP-09. Each added requirement's row already names
that milestone, and its check there is already an exit check.

## Results

- On the edited tree: `uv run --frozen pytest -q tests/test_traceability.py`, 9
  passed with 331 subtests; `python -m unittest tests.test_traceability`, OK.
- On d528e58 (a git archive with only the new test file copied in): 4 of the 9 tests
  fail, with 25 subtest failures (22 list-versus-row mismatches, SEC-03's M4 without
  a check, M0 without a Requirements list, and the split SUB range).

## The unlinked evidence file

`planning/evidence/m2-merged-verify-index-20261026.json` is the offline T-RAG-02
index-integrity report of 2026-10-26T02:33:56Z (all 15 checks true, 16,591 chunk
IDs, corpus commit 018ddd7). It was linked from no event or record; the event that
records this correction links it.
