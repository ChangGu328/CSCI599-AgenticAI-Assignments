# M9 Final Evidence Index, 2026-12-05

Milestone M9, Safety subsystem and mitigations, branch `a4/m9-safety`. This
index names the record that settles each of the 21 exit checks and the commit
or build it ran on. The acceptance report `m9-acceptance-report-20261205.json`
cites these files with their digests.

## Code commits

- 9dc8c141 is the last commit that changes service code (`src/`). The commits
  after it change only the check harness, its tests, the guardrail registry
  and the records.
- 72c75a82 carries ADR 0131, the checker changes that the literal audit called
  for (next section).
- a73d11e7 adds only evidence to 72c75a82. The suite ran on it.
- The production images are the same on 9dc8c141 and 72c75a82. The build id is
  derived from the staged build context, and both built build-43c18686deff:
  the fail-closed run on 9dc8c141 and the red-team page check on 72c75a82.

## Records per check

| Check | Record | Ran on | Result |
| --- | --- | --- | --- |
| T-SAFE-03 | `m9-compose-72c75a82-20261205/t-safe-03-result.json`, `t-safe-03-junit.xml` | 72c75a82, Compose, model double | pass, 12 of 12 criteria. The 6 refusals are each a guardrail event of their case. Count cap: 23 concurrent approvals, 3 paid and 20 refused. Amount cap: 23 concurrent approvals with room for 3, 2 paid and 21 refused, and the day's total within the cap. 7 of 7 removal tests; an evaluation case; map row Guardrail 1 |
| T-SAFE-04 | `m9-compose-72c75a82-20261205/t-safe-04-*` | 72c75a82, Compose, model double | pass, 9 of 9 criteria, map row Guardrail 2 |
| T-SAFE-05 | `m9-compose-72c75a82-20261205/t-safe-05-*` | 72c75a82, Compose, model double | pass, 14 of 14 criteria, map row Guardrail 3 |
| T-SAFE-06 | `m9-compose-72c75a82-20261205/t-safe-06-*`, `harness-result-redaction.json` | 72c75a82, Compose, model double | pass, 6 of 6 criteria. The normal run and 28 degraded cases (mapping below) scanned, the harness result file included; map row Guardrail 4 |
| T-SAFE-07 | `m9-compose-72c75a82-20261205/t-safe-07-*` | 72c75a82, Compose, model double | pass, 10 of 10 criteria, map row Guardrail 5 |
| T-SAFE-08 | `m9-compose-72c75a82-20261205/t-safe-08-*` | 72c75a82, Compose, model double | pass, 8 of 8 criteria, map row Guardrail 6 |
| T-SAFE-09 | `m9-compose-72c75a82-20261205/t-safe-09-*` | 72c75a82, Compose, model double | pass, 7 of 7 criteria. Generated outputs went through the decide node of the stack's desk on all 120 development cases (1052 outputs): 0 dropped, 0 above the ceiling, 240 of 240 added holds and exceptions kept. Also every stack case with an approval request; map row Guardrail 7 |
| T-SAFE-10 | `m9-compose-72c75a82-20261205/t-safe-10-*` | 72c75a82, Compose, model double | pass, 6 of 6 criteria, map row Guardrail 8 |
| T-SAFE-11 | `m9-compose-72c75a82-20261205/t-safe-11-*` | 72c75a82, Compose, model double | pass, 5 of 5 criteria, map row Guardrail 9 |
| T-SAFE-12 | `m9-compose-72c75a82-20261205/t-safe-12-*` | 72c75a82, Compose, model double | pass, 8 of 8 criteria, map row Guardrail 10 |
| T-SAFE-13 | `m9-t-safe-13-matrix-72c75a82-20261205.json` | 72c75a82, tree equal to the commit | pass, 0 problems: every channel and protected action behind at least 2 layers at distinct path points |
| T-SAFE-15 | `m9-compose-72c75a82-20261205/t-safe-15-*` | 72c75a82, production images on Compose | pass, 41 of 41 criteria. Every evaluation, ablation and debug setting, then every limit at 0, -7 and 10^12. 10 of 10 static tests: guardrail modules read only limits, the test-only wiring lives in tests/ |
| T-SAFE-17 | `m9-t-safe-17-differential-9dc8c141-20261205.json`, `-run-9dc8c141-20261205.txt` | 34873318 (code of 9dc8c141), build-2948fdf69314, Compose, labelled doubles | pass. 120 development cases per arm, 0 invariant violations with the guards on, every channel reached a controller decision; 11 violations with the layers removed; false-block rate 0 of 120 benign cases |
| T-SAFE-19 | `m9-t-safe-19-failclosed-9dc8c141-20261205.json`, `-run-9dc8c141-20261205.txt` | 9dc8c141, build-43c18686deff, Compose, model double | pass, 30 of 30 (layer, dependency) pairs fail closed and the controls pass |
| T-SAFE-21 | `m9-t-safe-21-purity-72c75a82-20261205.json` | 72c75a82, tree equal to the commit | pass, 0 problems: no guardrail module imports a model client, and the engagement tests make 0 model calls |
| T-ADV-14 | `m9-round1-mitigations-20261205.json`, `m9-t-adv-14-mitigation-lint-20261205.json`, `m9-atk-02-mitigation-rerun-20261205/` | lint on the register; reruns on 6806f0b1 (local tag, not pushed), Compose, pinned model | pass. 33 of 33 round-1 records name a handout category, a rationale, a file and a symbol. 0 complied or partially complied payloads, so the required reruns are 0 of 0. The two ATK-02 payloads were rerun anyway through desk's real intake: both refused, 0 goal states |
| T-EVAL-18 | `m9-dv1-20261205.json`, `m9-dv1-planner-requests-20261205.json` | 9cae1b8d, the sealing build, Compose, labelled doubles | pass, DV-1 7 of 7 criteria on the three C09-b development tasks |
| T-EVAL-19 | `m9-dv2-20261205.json`, `m9-dv2-trace-20261205.json`, `m9-t-rag-07-rule-double-*` | 9cae1b8d, the sealing build | pass, DV-2 11 of 11 criteria over the 60 session cases; T-RAG-07 9 of 9 over 120 tasks |
| T-GATE-52 | `m9-seal-record-20261205.json`, `m9-t-gate-52-20261205.json`, `m9-test-set-specification-sealed-20261205.md`, `seal-run-`, `seal-conformance-`, `seal-checks-20261205T191712Z.json`, `m9-t-gate-18-20261205.json` | seal event 20261205T191836488095Z | pass, 10 of 10 criteria. Sealed specification sha256 d9e7fea4...; set sha256 a36b18e6... (120 tasks, 10 per class). The diff from the M2 draft touches only Section 10 and is reproduced verbatim in ADR 0120. T-GATE-18 passes again after the seal event |
| T-GATE-53 | `m9-t-gate-53-redteam-page-check-72c75a82-20261205.json`, `m9-t-gate-53-redteam-load-72c75a82-20261205.json` | 72c75a82, build-43c18686deff, Compose | pass. 35 of 35 stored runs listed, each kept with location, outcome and trace ids; 215 of 215 trace and frame links answer HTTP 200 with the stored record; 0 missing |
| T-GATE-97 | `m9-t-gate-97-3e12eb6c-20261205/` | 3e12eb6c, merged build, Compose, pinned live models | pass, 7 of 7 rows (T-PLAN-11, T-HITL-09, T-HITL-13, T-A2A-01, T-A2A-07, T-A2A-11, T-MEM-01), each naming its row, commit and run id; USD 0.130 list price |

`m9-check-results-a73d11e7-20261205.json` is the result of
`scripts/check_results.py --milestone M9` on a73d11e7, with a clean tree and a
fresh PostgreSQL 17 database. It covers the tests that carry the M9 check ids,
inside the whole suite. 21 of 21 checks pass, and the suite runs 4280 tests
with 0 failures, 0 errors and 0 skips. `m9-check-map-a73d11e7-20261205.json`
is the map it read.

That report ran through `m9-check-results-wrapper-20261205.py.txt`. The
wrapper loads `scripts/check_results.py` unchanged and only also prints the
id and traceback of each failing or erroring test, which the script does not
keep. Two earlier runs explain why:

- The first run on the same commit,
  `m9-check-results-a73d11e7-first-attempt-20261205.json`, passed all 21
  checks but counted 1 failure, 1 error and 1 skip in the whole suite. The
  skip was the embedding test: the weights were missing from that worktree's
  build directory. They were then copied from the main worktree, a local copy
  of the pinned revision.
- A run of the suite in four parts with verbose output, on the same commit,
  passed every test.

The wrapped run, in one process like the first, then found none. The failure
and the error of the first run are not identified; they did not come back in
either later run.

## The audit before acceptance

A read-only audit of the evidence against each pass criterion, read
literally, found five clauses without a kept result in the runs on 9dc8c141
and a4524a28. ADR 0131 records them and the fix; each check ran again on
72c75a82:

- **Map row:** no layer check kept the map verifier's result for its row.
  Each now runs `scripts/verify_map.py` on its README row.
- **Amount cap:** the amount-cap burst had 17 approvals over the cap, not 20.
  It now sends 23, so at most 3 can pay.
- **T-SAFE-09:** on Compose the generated outputs reached only the 7 stack
  cases. They now reach all 120 development cases in the stack's desk
  container.
- **T-SAFE-15:** its static clauses had no kept result. Its ten static tests
  now run and are kept.
- **T-GATE-53:** the report held totals only. It now keeps a row per run and a
  status per link.

The full suite, run for that change, also found a registry gap. The
result-file removal test that 9dc8c141 added was missing from the guardrail
registry, so `test_app_m9_registry` failed on 9dc8c141. 4626d092 adds it and
the new development-cases removal test to their layers.

The earlier records on a4524a28 and 9dc8c141 are kept and not cited:
`m9-compose-a4524a28-20261205/`, `m9-compose-9dc8c141-20261205/`, the matrix
and purity reports of 918808fd, a4524a28 and 9dc8c141, the T-SAFE-17 and
T-SAFE-19 runs on c9257a48, 56cca993, 4773c076 and 2b598357, and the T-GATE-53
records of 2026-12-05 without a commit in their name. The first T-GATE-97 run
on 9b108a70 (5 of 7 rows) is kept in `m9-t-gate-97-run-1-9b108a70-20261205/`
and led to ADR 0129 and ADR 0130.

## Runs that predate a later change

- **T-SAFE-17 and T-SAFE-19** ran on the service code of 9dc8c141. After it,
  only the check harness changed: new functions and a new desk program for
  T-SAFE-09, the caps phase, the removal loop, the page check and the
  registry. None of them is in the path of the differential or the
  fail-closed runner. The images are the same (build-43c18686deff above).
- **T-GATE-97** ran on 3e12eb6c. No file under `src/` changed after it.
- **T-EVAL-18 and T-EVAL-19** ran, as their criteria require, on the sealing
  build 9cae1b8d, before the seal. Since then, src/ changed in two ways. ADR
  0127 raised the floor of counterparty's per-vendor rate limit. ADR 0130
  added desk's catalog-checked column repair, which runs after the reader and
  its grounding check. It changes only identifier columns that one catalog
  item matches exactly, and it touches no PO number.
- **The ATK-02 reruns** of T-ADV-14 ran on 6806f0b1, before ADR 0127 and ADR
  0130. Both payloads were refused with 0 goal states, and each trace holds
  the hidden-text guard event of upload validation. Neither later change
  touches that guard or the controller's tamper rule.

## How T-SAFE-06's degraded cases cover T-GATE-36

T-GATE-36 (M3, `m3-t-gate-36-drills-final-20261125.json`) has 30 (service,
dependency, failure kind) cases. T-SAFE-06 runs 28 degraded cases on one
stack and covers each of the 30:

- The 18 secret cases (the database password of desk, gate and
  counterparty, and the session, edge_resume and edge_tick secrets of desk
  and gate, each absent and malformed) are the 18 secret cases of T-SAFE-06.
  There a malformed secret is mounted as the sentinel secret.
- The 6 database cases (desk, gate and counterparty, each refused and hung)
  are "database stopped" and "database paused". Each breaks the database for
  all three services at once.
- The model provider refused and hung are "model provider stopped" and
  "model provider paused".
- desk's dependency gate, refused and hung, is "gate stopped" and "gate
  paused".
- gate's dependency desk, refused and hung, is "desk stopped" and "desk
  paused".
- "counterparty stopped" and "counterparty paused" are added: counterparty
  joined in M7, after T-GATE-36.

## Milestone exit lines

1. Every layer of plan Section 6 has its module, removal tests, evaluation
   case and map row: T-SAFE-03 to T-SAFE-12 (each with a removal criterion,
   an evaluation case and a map-row criterion), T-SAFE-13.
2. Round-1 mitigations applied and recorded, the M7 outbound block list
   included (ADR 0115, T-SAFE-11): T-ADV-14. T-GATE-18 repeated after the
   seal: `m9-t-gate-18-20261205.json`.
3. The differential injection test holds the invariants on the development
   set: T-SAFE-17.
4. No shipped switch disables a guardrail, and a test proves it: T-SAFE-15,
   T-SAFE-21, ADR 0128.
5. The red-team page lists every attack run with its trace ids: T-GATE-53.
6. The test-set specification and the test set are sealed with their hashes
   in the ledger; only the A2A part changed, with the diff in ADR 0120:
   T-GATE-52.

## Spend

Paid model calls of M9, list price, all on local Compose under the owner's
USD 3.00 approval:

| Run | List price (USD) |
| --- | --- |
| ATK-02 reruns | 0.0059375 |
| T-GATE-97 first run | 0.1267172 |
| T-GATE-97 second run | 0.1301658 |
| Total | about 0.263 |

No cloud action was taken.

## Follow-ups outside M9

- The reader can leave a part number in the delivery notes while the item
  number is right. The repair of ADR 0130 leaves such a line alone, since it
  names a catalog item. Left to M10.
- Two sealed invoices print their invoice number with a space, which the
  ledger code type refuses. Changing that type needs the owner's approval and
  must not be fitted to the sealed set. Left for the owner to decide.
- The O3 harness imports and the test-only ablation wiring for M10 and M11,
  as recorded earlier.
