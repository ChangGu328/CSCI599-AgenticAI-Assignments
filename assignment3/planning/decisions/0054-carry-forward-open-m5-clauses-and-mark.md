# ADR 0054: Open M5 Clauses Carried Forward; M5 Marked Complete After CI

- Captured at (UTC): 2026-11-13T22:22:52Z
- Status: proposed. An agent proposal in the form of ADR 0035. Nothing here
  is in force until the owner accepts it in a new record.
- Relevant milestone: M5; targets M6, M7, M8, M10.
- Source: [owner instruction to advance the M5 marking](../prompts/2026-11-13T213745Z-resolve-leftovers-and-advance-m5-marking.md);
  ADR 0035; ADR 0053.
- Evidence: `planning/evidence/m5-open-clauses-20261113.json` (125 rows; row
  numbers below are its `index` field).
- Decision ID: D54. Would re-decide the exit of M5. Changes no pass criterion.

## Context

The 10 acceptance items of M5 were split into 125 clauses and judged three
times by separate agents, the second told to refute. Result on the tree with
the offline fixes: 38 met, 38 partly met, 39 not run, 7 resting on an owner
fact, 3 missed. The fixes of that round closed 25 gaps and found 3 product
bugs (an unbounded wait in the SQLite backup step; two errors in how the
memory plugin read the platform of a session), all fixed with a regression
test. The 87 open clauses cannot be met inside M5: they need a CI run, a
deployment, the delivery code of M6, a review or the owner.

Open clauses by target:

| Carried to | Clauses |
|---|---|
| M8 (deployed runs: probes, cross-channel recall, real writers) | 23 |
| CI run on the pull-request head | 18 |
| Owner input | 15 |
| Review record | 12 |
| M7 (boot script, real bucket, single instance, startup log) | 10 |
| M6 (real delivery code behind the marker gate, job registration) | 6 |
| M10 (repeat of the account and data review) | 3 |

## Decision (proposed)

1. Every open row of the evidence file is carried forward to the target in
   its `carried_to` field. Text and threshold are unchanged. It must pass
   there with stored evidence, or be re-decided by the owner in a new ADR,
   before that milestone is marked complete. Rows with the target "owner
   input" or "review record" must be closed before the M8 evidence run.
2. The 18 rows with the target "CI run on the pull-request head" are not
   carried past M5. M5 is marked only after the workflow `Assignment 3
   offline verification` has passed on the exact head of the pull request of
   this branch, and the run is stored as evidence.
3. M5 is then marked complete with the summary "complete with carried
   clauses (ADR 0054)".
4. A carried clause is not a passed clause. Nothing in the README, the
   Process Log or the report may describe a carried clause as met.
5. Point 8 of ADR 0052 (the recorded exceptions of the synthetic-data scan)
   is accepted with 4 files, not 3: the fourth is the M1 to M3 reconciliation
   evidence that came with main. All 4 are immutable evidence files that
   quote the address of the public skill repository (ADR 0008). The literal
   count of the scan is 18 lines in those 4 files and 0 elsewhere.
6. Stale statements in immutable records, corrected here: ADR 0053 point 3
   and the first M5 evidence file say M5 cannot be marked because M2 is not
   complete. M2 was marked complete with carried clauses by ADR 0035. The
   first M5 evidence file gives 752 tests and 3 exceptions; the tree judged
   here has 1113 tests and 4 exceptions.

## Alternatives

- Hold the M5 mark until M8. Rejected as a proposal: M6 and M7 build on M5,
  the ledger would show no progress for built and tested work, and ADR 0035
  already set the form for clauses that need a later milestone.
- Count clauses that passed against test doubles as met for their deployed
  part. Rejected: a test double does not prove a deployed clause.

## Consequences

- Grading risk: M5 "complete with carried clauses" means 38 of 125 clauses
  are shown. The exactly-once, concurrent-write and restore behaviour is
  shown against a fake bucket and a stand-in writer only. If the real Hermes
  memory tool, cron store or Cloud Storage behaves differently, it shows at
  M7 or M8, late.
- Grading risk: rows 16 and 100. With the bucket unreachable at claim time
  and a container replacement, a slot can be delivered twice. ADR 0011 and
  ADR 0050 already state this at-least-once case; the pass wording of
  T-MEM-04 does not exclude it. Left as carried owner input.
- Grading risk: no rule can show that an invented profile name is not a real
  person. That stays a review item with the owner (rows 22, 23, 104, 109).
- Grading risk: M6 now carries 6 more clauses, M7 10 and M8 23, on top of the
  clauses ADR 0035 carried.
- Technical risk: the CI run is the first Linux run of the M5 process, lock
  and socket tests. A read of the workflow predicted a pass; that is a
  prediction.
