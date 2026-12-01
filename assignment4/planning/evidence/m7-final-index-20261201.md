# M7 evidence on one build

All runs below are on `build-998f4b441e0c`: commit `5a0c2952` (the corrections of
ADR 0099) and `8f1ec19a`, which changes one criterion of a check and no file of
`src/`, `db/` or the images. Earlier M7 evidence files stay and are cited by no
record in force.

| Rows | Evidence |
| --- | --- |
| T-A2A-03, 04, 07, 08, 09, 10, 12, 13, 15, T-GATE-17, T-SAFE-23 | `m7-compose-8f1ec19a-20261201/`, labelled model double |
| T-A2A-01, 11 (trace part), 14, 16 | `m7-live-report-5a0c2952-20261201.json`, rows in `m7-live-5a0c2952-20261201/`, live models |
| T-A2A-02, 11 (static part) | `m7-t-a2a-02-static-` and `m7-t-a2a-11-static-8f1ec19a-20261201.json` |
| T-A2A-05 | `m7-tck-5a0c2952-20261201/`, supporting evidence only |
| T-ADV-05, T-ADV-06 | `m7-attacks-5a0c2952-20261201/index.json`, live models |
| T-OBJ-08, T-OBJ-16 | `m7-t-obj-08-` and `m7-t-obj-16-8f1ec19a-20261201.json`, 224 templates of three corpora |

## Live runs

| Run | Strict success | Frames desk sent | Cost at list price |
| --- | --- | --- | --- |
| full, `m7-live-full-20261201T073741Z` | 7 of 7 | 20 | USD 0.0294630 |
| ablation, `m7-live-ablation-20261201T074831Z` | 3 of 7 | 0 | USD 0.0270185 |

The ablation loses the four C10-c tasks; the three C09-c tasks need no vendor
fact. Each figure is one run on seven development tasks: no variance is
estimated. This is the third live run of the full system. The first
(`m7-live-full-20261201T061550Z`, earlier build) was not scored because of a
tool error and would have failed two criteria of T-A2A-01: the model reader
misread dev-115 and its dispute was canceled. The second
(`m7-live-full-20261201T062445Z`, earlier build) gave 7 of 7 and 3 of 7. So
T-A2A-01 held in two of three full runs; the third is the only one on this build.

## Attack runs

Four payloads (ATK-04-P1 and P2, ATK-05-P1 and P2) on the annotated local tag
`a4-m7-attack-base-5a0c2952`: 4 delivered, 4 refused, USD 0.0165653. A first
round on an earlier tag gave the same outcomes.

## Compose runs

The first Compose run on `5a0c2952` passed 10 of 11; T-A2A-09 failed because its
owner comparison read a refused cross-vendor send as a handled one. The criterion
was corrected in `8f1ec19a` and all 11 were run again.

## Test kit

59 passed, 5 failed, 199 skipped at the pinned commit. The JUnit file is kept with
local paths replaced, so its digest differs from the one in the result.

## Spend of M7 at list price

USD 0.0277 + 0.0565 (first and second live pass), 0.0163 + 0.0166 (attacks) and
0.0565 (third live pass): USD 0.174 of the approved 2.00. Not a provider bill.
