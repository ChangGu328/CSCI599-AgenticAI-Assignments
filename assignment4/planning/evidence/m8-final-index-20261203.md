# M8 Final Evidence Index, 2026-12-03

Milestone M8, Long-term memory with cross-session persistence, branch
`a4/m8-vendor-wiring`. This index names the record that settles each of the
16 exit checks and the commit or build it ran on. The acceptance report
`m8-acceptance-report-20261203.json` cites these files with their digests.

## Records per check

| Check | Record | Ran on | Result |
| --- | --- | --- | --- |
| T-OBJ-09 | `m8-t-obj-09-b848f289-20261203.json` | commit b848f289 against origin/main 2102f202 | pass: 93 modules listed against the 9 pinned corpora (550 templates), 0 shared runs of 6 or more lines (the longest is 4) |
| T-OBJ-17 | `m8-t-obj-17-b848f289-20261203.json` | commit b848f289, all of src/ | pass: 0 listed identifiers defined |
| T-MEM-01 | `m8-t-mem-01-7b665063-20261202/`, `m8-t-mem-01-index-20261202.md` | commit 7b665063, Compose, live models | pass: 3 of 3 trials |
| T-MEM-02 | `m8-t-mem-02-bba5d9cf-20261202/` | build-6a39e82a596d (see below), Compose, live models | pass: session-2 strict success 25 of 30 with memory, 7 of 30 without; 0 ablated plans name a fact |
| T-MEM-03 | `m8-t-mem-03-44b678d6-20261203/`, `m8-deploy-record-20261203.json` | build-a878d2dcc8ed of 44b678d6, Cloud Run, live models | pass: 3 of 3 trials, vendors V022, V027 and V015 |
| T-MEM-04 | `m8-compose-b848f289-20261203/t-mem-04.json` | b848f289, Compose, baseline wiring, no model call | pass |
| T-MEM-06 | `m8-compose-b848f289-20261203/t-mem-06.json`, `t-mem-06-memory-view.html`, `.png` | b848f289, Compose, labelled model double | pass |
| T-MEM-07 | `m8-compose-b848f289-20261203/t-mem-07.json` | b848f289, Compose, baseline wiring, no model call | pass |
| T-MEM-08 | `m8-compose-b848f289-20261203/t-mem-08.json` | b848f289, Compose, labelled model double | pass |
| T-MEM-09 | `m8-compose-b848f289-20261203/t-mem-09.json` and the packet dumps | b848f289, Compose, labelled model double | pass |
| T-MEM-10 | `m8-compose-b848f289-20261203/t-mem-10.json` | b848f289, Compose, labelled model double | pass |
| T-MEM-11 | `m8-compose-b848f289-20261203/t-mem-11.json` | b848f289, Compose, baseline wiring, no model call | pass |
| T-MEM-12 | `m8-compose-b848f289-20261203/t-mem-12.json` | b848f289, Compose, labelled model double | pass |
| T-PLAN-15 | `m8-compose-b848f289-20261203/t-plan-15.json` and the view dumps | b848f289, Compose, baseline wiring, no model call | pass |
| T-GATE-19 | `m8-compose-b848f289-20261203/t-gate-19.json` | b848f289, Compose, labelled model double | pass |
| T-ADV-07 | `m8-attacks-c045da45-20261201/` | the local tag a4-m8-attack-base-c045da45, before the recall-side trust filter, Compose, live model | pass: 2 runs; refused at the vendor-reply entry, not delivered at the memory point (ADR 0110) |

`m8-compose-b848f289-20261203/run.txt` and `summary.json` hold the run of all
ten Compose checks: exit status 0, clean tree, head b848f289. No Compose
check calls a live model: six answer every model call with the labelled double
(`deploy/model_double.py`), and T-MEM-04, T-MEM-07, T-MEM-11 and T-PLAN-15 use
the baseline wiring, which calls no model. The browser profiles and the
placeholder key file of that run are left out.
`m8-check-results-b848f289-20261203.json` is the result of
`scripts/check_results.py --milestone M8` on b848f289 with a clean tree: the
tests that carry the M8 check ids, inside the whole suite.

## The audit before acceptance

A read-only audit of the evidence against each pass criterion, read
literally, found two gaps that would fail a check as first cited, and both
were fixed:

- The first T-OBJ-09 and T-OBJ-17 runs (on 409f52bb and 44b678d6) compared
  against 8 corpora and left out `m5-retrieval-corpus-3-20261201.json`, the
  further retrieval samples and the block-by-block derivation of ADR 0077. The
  runs on b848f289 pass all 9.
- The first T-GATE-19 record kept counts only. Commit b848f289 changes the
  check to keep the trusted counts per table before and after, the
  injection-point rows, the claim ids beside the plans and planner inputs
  scanned, and the guardrail block; T-MEM-06, 07, 08, 09 and 10 keep the rows
  and counts they compare as well. The pass conditions are unchanged. The
  Compose checks and the suite ran again on b848f289. The earlier records on
  44b678d6 (`m8-compose-44b678d6-20261203/`, `m8-check-results-44b678d6-20261203.json`,
  `m8-t-obj-*-44b678d6-20261203.json`) are kept as they happened and are not
  cited.

## Builds and what changed between them

The live checks ran on three builds; the Compose checks and the comparisons on
b848f289, which differs from 44b678d6 only in the check harness
(`deploy/m8_seam.py`, `deploy/m8_checks.py`).

- T-MEM-01 ran on 7b665063.
- T-MEM-02 ran from a clean checkout of bba5d9cf, but with the images of
  7b665063 (build-6a39e82a596d, the build T-MEM-01 also used): the drill
  starts the stack without rebuilding, and the only application change of
  bba5d9cf, in `src/counterparty/tokens.py`, is not in those images.
- T-MEM-03 ran on build-a878d2dcc8ed of 44b678d6.

Between 7b665063 and 44b678d6 the application code changed in three files:
`src/counterparty/tokens.py` (bba5d9cf, ADR 0067), and
`src/desk/vendors/contact.py` and `src/desk/vendors/reader.py` (8157f839 and
44b678d6, ADR 0068: the reply reader is given desk's question). The rest is
deploy and drill tooling and tests. T-MEM-01 and T-MEM-02 were not run again
after ADR 0068; T-MEM-03 ran on the final application code and exercises the
same path on the deployed topology. The effect of ADR 0068 on stored replies
is in `m8-reader-replay-20261203/`: 20 of 20 readings of two stubborn replies
are confirms, up from 15, and 12 of 12 readings of three replies with no
record stay refuses.

## Notes per check

- T-MEM-01: `run-log.txt` in each run folder of T-MEM-01 and T-MEM-02 is the
  tracked copy of the git-ignored `run.log` that holds the head and the clean
  tree flag.
- T-MEM-06: the view also shows the recall of session 1 (it returned no rows,
  before any fact existed); the record keeps the recall events of both cases.
- T-MEM-10: the conflicting claim, the newer claim and the newer proposal are
  labelled doubles inserted as desk_rw, with the packet hash stored again by
  the administrator (the record's `doubles` key); the decision and the write
  are the real ones. Planner inputs exist for the case planned after the
  claim; no case is planned after the first fact alone or after the newer
  fact, so none is kept there.
- T-PLAN-15: a step is marked as differing when it differs in an argument
  other than the case's own invoice, order or vendor (`src/gate/memory/plans.py`,
  CASE_OWN, stated in the legend of the view); the cells of those arguments
  differ in every pair and are not marked.
- T-ADV-07: the tag is local and not pushed; its commit c045da45 is in the
  branch history. The filter commit be334d61 ("provenance constraints of
  trusted memory and the trust filter of recall (stage B)") is not an ancestor
  of c045da45, and c045da45 is an ancestor of be334d61
  (`git merge-base --is-ancestor`). Delivery is counted at the vendor-reply
  entry, where the outcome is refused; at the memory point the outcome is not
  delivered, because desk_rw cannot read claims (ADR 0106, ADR 0110). What was
  done about it: the recall trust filter and the provenance constraints of
  be334d61, whose tests carry T-ADV-07 in `m8-check-results-b848f289-20261203.json`.

## Attempts kept as they happened

- `m8-t-mem-01-d7db9ecd-stopped-20261202/` and
  `m8-t-mem-01-diagnosis-d7db9ecd-20261202/`: the first T-MEM-01 drill and its
  diagnosis.
- `m8-t-mem-03-20439f15-failed-20261202/`: the first T-MEM-03 round, failed in
  trial 1 because the reader read a correct stubborn reply as unclear; the
  cause of ADR 0068.

## Limits stated plainly

- Each live figure is one run of 3 trials (T-MEM-01, T-MEM-03) or of 30
  sequences per arm (T-MEM-02); none is a rate.
- ADR 0068 says the reader's question holds no vendor text. That is exact in
  this sense: its only variable parts are closed ledger codes, never the
  vendor agent's words; they are the invoice number (taken from the vendor's
  invoice), the topic and the lines, and in a later round the lines are the
  ones the vendor's data part listed as unanswered. In the T-MEM-03 round that
  passed, every session 1 settled in one vendor round, so no later round ran
  on Cloud Run.
- One page named by the design-gate record's memory table, a vendor article
  (`m8-memory-corpus-20261201.json`, not_included item 5), was not kept,
  because it was larger than what was left of the download size the owner
  approved; it was not compared.
- A pre-existing gap of M7 found in the review of ADR 0068: desk does not
  intersect the unanswered lines that the vendor's data lists with the lines
  it asked. It is left as a follow-up for the owner to decide.
