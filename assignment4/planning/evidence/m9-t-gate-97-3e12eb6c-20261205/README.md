# T-GATE-97 on the merged build at 3e12eb6c

The runner deploy/m9_merged.py ran from the M9 worktree at commit 3e12eb6c
with a clean tree (every row records `clean_tree: true`), on local Docker
Compose with the pinned live models, on 2026-12-05 from 22:03 to 22:43 UTC.
The files here are the runner's outputs unchanged, except run-log.txt (the
runner's log under a new name) and this note; the browser profile of
T-HITL-09 is left out.

All seven rows pass: T-PLAN-11, T-HITL-09, T-HITL-13, T-A2A-01, T-A2A-07,
T-A2A-11, T-MEM-01. The meter read USD 0.1301658 at list price over 278
model calls (summary.json). The first run, at 9b108a70, is kept in
m9-t-gate-97-run-1-9b108a70-20261205/ with its two failed rows (ADR 0129,
ADR 0130).

Observed in this run, recorded as found:

- T-HITL-13 waited for the resumed segment as ADR 0129 provides and the new
  request carries plan version 2.
- In T-A2A-01 the live reader read dev-027 and dev-115 differently from the
  first run: item numbers in their field, part numbers in the delivery notes,
  no part number. desk identified every line by its item number, so the
  catalog-checked repair of ADR 0130 left the lines as read (it only acts on
  a line that names no catalog item). The repair was therefore not exercised
  in this draw; it is shown by tests/test_app_m9_columns.py and
  tests/test_db_m9_columns.py. The misplaced part numbers stayed in the
  delivery notes of those lines; the rows' conditions held.
- Commit 9dc8c141, later than this run, changes only the Compose checker of
  T-SAFE-06 and its tests (deploy/m9_engage.py, deploy/m9_checks.py,
  tests/test_app_m9_compose_checks.py); the application and this runner are
  the same.
