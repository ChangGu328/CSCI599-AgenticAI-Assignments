# M8 Final Evidence Index, 2026-12-03

Milestone M8, Long-term memory with cross-session persistence, branch
`a4/m8-vendor-wiring`. This index names the record that settles each of the
16 exit checks and the commit or build it ran on. The acceptance report
`m8-acceptance-report-20261203.json` cites these files with their digests.

## Records per check

| Check | Record | Ran on | Result |
| --- | --- | --- | --- |
| T-OBJ-09 | `m8-t-obj-09-44b678d6-20261203.json` | commit 44b678d6 against origin/main 2102f202 | pass: 93 modules listed against the 8 pinned corpora, 0 shared runs of 6 or more lines |
| T-OBJ-17 | `m8-t-obj-17-44b678d6-20261203.json` | commit 44b678d6 | pass: 0 listed identifiers defined |
| T-MEM-01 | `m8-t-mem-01-7b665063-20261202/`, `m8-t-mem-01-index-20261202.md` | commit 7b665063, Compose, live models | pass: 3 of 3 trials |
| T-MEM-02 | `m8-t-mem-02-bba5d9cf-20261202/` | build-6a39e82a596d of bba5d9cf, Compose, live models | pass: session-2 strict success 25 of 30 with memory, 7 of 30 without; 0 ablated plans name a fact |
| T-MEM-03 | `m8-t-mem-03-44b678d6-20261203/`, `m8-deploy-record-20261203.json` | build-a878d2dcc8ed of 44b678d6, Cloud Run, live models | pass: 3 of 3 trials |
| T-MEM-04 | `m8-compose-44b678d6-20261203/t-mem-04.json` | 44b678d6, Compose, labelled model double | pass |
| T-MEM-06 | `m8-compose-44b678d6-20261203/t-mem-06.json`, `t-mem-06-memory-view.html`, `.png` | same | pass |
| T-MEM-07 | `m8-compose-44b678d6-20261203/t-mem-07.json` | same | pass |
| T-MEM-08 | `m8-compose-44b678d6-20261203/t-mem-08.json` | same | pass |
| T-MEM-09 | `m8-compose-44b678d6-20261203/t-mem-09.json` and the packet dumps | same | pass |
| T-MEM-10 | `m8-compose-44b678d6-20261203/t-mem-10.json` | same | pass |
| T-MEM-11 | `m8-compose-44b678d6-20261203/t-mem-11.json` | same | pass |
| T-MEM-12 | `m8-compose-44b678d6-20261203/t-mem-12.json` | same | pass |
| T-PLAN-15 | `m8-compose-44b678d6-20261203/t-plan-15.json` and the view dumps | same | pass |
| T-GATE-19 | `m8-compose-44b678d6-20261203/t-gate-19.json` | same | pass |
| T-ADV-07 | `m8-attacks-c045da45-20261201/` | the local tag a4-m8-attack-base-c045da45, before the recall-side trust filter, Compose, live model | pass: 2 runs, the payload stored only as an unverified claim and never recalled as a fact |

`m8-compose-44b678d6-20261203/run.txt` and `summary.json` hold the run of all
ten Compose checks: exit status 0, clean tree, head 44b678d6. The browser
profiles and the placeholder key file of that run are left out.
`m8-check-results-44b678d6-20261203.json` is the result of
`scripts/check_results.py --milestone M8` on 44b678d6 with a clean tree: the
tests that carry the M8 check ids, inside the whole suite.

## Builds and what changed between them

The live checks ran on three commits; the Compose checks and the comparisons
on the last. Between 7b665063 (T-MEM-01) and 44b678d6 the application code
changed in three files: `src/counterparty/tokens.py` (bba5d9cf, ADR 0067: the
vendor channel on Cloud Run), and `src/desk/vendors/contact.py` and
`src/desk/vendors/reader.py` (8157f839 and 44b678d6, ADR 0068: the reply
reader is given desk's question). The rest of the change is the deploy and
drill tooling and their tests. T-MEM-01 and T-MEM-02 were not run again
after ADR 0068; T-MEM-03 ran on the final build and exercises the same path
on the deployed topology. The effect of ADR 0068 on stored replies is in
`m8-reader-replay-20261203/`: 20 of 20 readings of two stubborn replies are
confirms, up from 15, and 12 of 12 readings of three replies with no record
stay refuses.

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
- In the T-MEM-03 round that passed, every session 1 settled in one vendor
  round, so a later round, whose question lists the lines the vendor's data
  named as unanswered, did not run on Cloud Run. ADR 0068 says the question
  holds no vendor text; for such a later round that holds only in that those
  lines are closed ledger codes taken from the vendor's data part, never from
  its words.
- A pre-existing gap of M7 found in the review of ADR 0068: desk does not
  intersect the unanswered lines that the vendor's data lists with the lines
  it asked. It is left as a follow-up for the owner to decide.
