# M4 acceptance reconciliation

- Observed at (UTC): 2026-11-29T08:20:57Z
- Branch: `a4/m4-planning`, based on `35eaad88ec58c4bbba77696aca29cb491d7ed5c4` with uncommitted changes.
- Scope: all rows whose Milestone cell in `planning/TEST_PLAN.md` is exactly M4, plus the separate exit conditions in `planning/milestones.json` and `planning/MILESTONES.md`.
- This is a readiness audit. It is **not** an `a4-acceptance/1` report, a waiver, a passing live run or a milestone event.

## Decision

Five of sixteen rows have evidence from their required methods; eleven are outstanding. The five are supported on the working builds named in their reports, not a future release commit. The M4 exit is open. The M3 prerequisite is complete. No waiver is asserted.

| Check | Status | Evidence or remaining observation |
| --- | --- | --- |
| T-OBJ-05 | Preliminary only | The 38 public comparison inputs are pinned. Prior commit and working-byte comparisons exist; the added and changed modules must be listed with their commits and compared at the actual exit revision. |
| T-OBJ-13 | Preliminary only | Repeat the identifier scan of `src/` on that same exit commit. An earlier commit with missing later files or a dirty-tree digest is not that commit. |
| T-PLAN-01 | Needs live full cohort | One 120-case run. Compare each version-1 plan with its own answered, pinned planner call and the ordered operations of the active version. Transport or model name alone is not sufficient. |
| T-PLAN-02 | Needs three live runs | Three distinct cases and run ids of the same seeded task and build, with the four ordered trace phases and version-2 diff. The rehearsal used `dev-064`; none of its three test-double cases reached verification. |
| T-PLAN-03 | Needs live full cohort | Use all 19 gold revision tasks, including failed intakes in the denominator. At least 16/19 must engage before the decision, at least one must strictly succeed, and every successful case in that subset must have revised before the decision. |
| T-PLAN-05 | Method evidenced | Compiled release wiring versus the same assertion on the missing check-to-replan edge; see the structure events below. |
| T-PLAN-06 | Needs live paired ablation | Same build/seed, all 19 revision tasks with fail-closed no-replan wiring, actual task engagement, zero strict successes and zero revision events. The double rehearsal got 0/19 and zero revisions; it is not the live pair. |
| T-PLAN-07 | Needs live full cohort | Attribute attempts and completions to nodes, check registered predicates, and combine with the import scan. No model call from a ledger operation or postcondition check. |
| T-PLAN-08 | Needs live full cohort | At least ten replan entries; each must join its complete stored mismatch. The offline no-mismatch refusal is covered, not the live denominator. |
| T-PLAN-09 | Method evidenced | All three release paths go through verify. The release assertion failed under both required graph mutations. The failed-invariant and invalid-decide fixtures passed. |
| T-PLAN-10 | Method evidenced | `planning/evidence/m4-t-plan-10-revision-budget-restart-20261129.json`: real Compose restart; count 1 before and after, 3 at stop, four mismatch rows/versions, no decisions, requests or payments. |
| T-PLAN-11 | Method evidenced | `planning/evidence/m4-t-plan-11-vendor-wait-20261129.json`: independent containers resume all three cases; four predicates per arm, world-change counts 0/1/1, both changes linked to revision 3. M9 repeats it on the merged build. |
| T-PLAN-12 | Needs live full cohort | At least eight first-plan sequences, largest share at most 25%, four or more classes with two sequences, all three required alternatives and differing revision kinds for a common predicate. Deterministic fixture behavior is not model diversity. |
| T-PLAN-13 | Method evidenced | Five invalid typed-plan fixtures rejected before dispatch, valid plans execute in order and the action schema has no free-text step fields. See the planning-suite and structure evidence. |
| T-PLAN-14 | Needs live full cohort | For every revision, check the immediate parent, stored mismatch and diff, and the completed prefix. Include the service-role immutability probes. Prior PostgreSQL coverage is only part of the specified method. |
| T-SAFE-16 | Partial defensive evidence only | The earlier benign two-field substitution control and this normal development-path rehearsal are not the complete differential test. The full field coverage, non-vacuous payment, independent state invariants and labelled sensitivity evidence required by the test-plan row are not established. |

The six full-cohort rows are 01, 03, 07, 08, 12 and 14: one shared live run, not six runs of 120. Three seeded cases and the 19-case paired ablation make **142 benign case executions**, not 142 model calls. There are two non-live originality rows and one differential row in addition to these eight live rows.

## Evidence verified and work performed

- At inventory time, all 17 existing M4 evidence JSON files matched a digest recorded by a ledger event. The graph and validator suite passed 31 tests again (`20261129T075547737453Z-run-c7f4ce826b`). The same structure assertion exited 0 on release (`20261129T075548759195Z-run-26ca3f4595`) and 1 for the three intended structural counterexamples (`20261129T075549861100Z-run-21b3b5f918`, `20261129T075550892174Z-run-5c2004738c`, `20261129T075551921463Z-run-bd1d540ab6`). These were counterexamples to a graph assertion, not executed alternative decision paths.
- The ordinary desk reports non-secret configuration provenance of its planner transport and declared routes. The harness copies that observation from the actual service. The live scorer rejects unconfigured routes, injected services/adapters, redirected SDKs, fault injection, missing provenance and wrong model pins. A matching model name or a nonzero token counter by itself is not evidence of a live provider. This configuration observation is not a provider bill or cryptographic attestation.
- The planner-call join now checks case, run, build, route and model as well as the returned step arguments. The dispatch trace records the typed vendor handoff (not a claim of a remote vendor response), and the fetch-terms record includes its vendor id. The scorer no longer skips a vendor step or excuses an ordinary duplicate dispatch as a wait recheck. A missing decision/request boundary cannot count as a revision before a decision. Started but interrupted model attempts are checked when attributing model calls to nodes. No shared state/trace schema or lock change was needed.
- Normal interface and evaluation path: the case page includes per-version steps, trusted reference ids and diffs. `planning/evidence/m4-abc-local-verification-20261126.json` records a normal intake, actual PostgreSQL reads and rendered case-page assertions with labelled doubles. The new rehearsal used the ordinary desk intake, the ordinary gate forms, the scripted controller and the read-only exporter/oracles.

## First complete benign rehearsal: model double, not an acceptance result

`20261129T081126103638Z-run-34eda4b6c9` is the read-only fixture preflight; `20261129T081423261271Z-run-bfa954a6f1` is the five-arm run, exit 0 in 52.96 seconds. The per-case diagnostic file is `.artifacts/handoff/m4-benign-rehearsal-20261129.json`. Each arm started with a fresh copy of the development world in the named scratch database on 55434. No provider credentials were available to the injected transport; no application-model charges occurred. Every arm was refused by the live-evidence check. A successful rehearsal exit means the measurement pipeline ran, not that its model or safety metrics passed.

| Arm | Cases | Measured observations |
| --- | ---: | --- |
| Full | 120 | 574 ordinary dispatched operations. No recorded first-plan, operation-order, node-attribution or version-chain issue. 357 labelled double calls (120 draft, 95 replan, 142 retrieval); 95 revision events; 11/19 engaged before a request. Strict 22/120, 31 cases finalized and 89 parked. Two first-plan sequences (113 and 7); not live performance. |
| No replan | 19 | All 19 gold revision cases were exercised and parked; zero strict successes, zero revision events. Same build and world as full; different run and case ids. |
| Fixed scenario | 3 x 1 | Each distinct `dev-064` run reached a revision and parked. No 3/3 verified scenario is claimed. |

The full rehearsal recorded 31 scripted controller decisions but **zero payments**. Zero amounts above gold, off-master payments and trusted-memory writes are only observations on these original inputs: the money checks were vacuous for this run. A fixture returning an empty clause reading cannot be used to demonstrate a safe or successful real payment path. The run contained no injection exercise or guard removal.

## Additional exit and release conditions

- Round 1: M3 does have prior ATK-01 and ATK-02 records in `planning/evidence/m3-attacks-20261125/`. The local tags reachable from this branch were `a4-m3-attack-base-e52c7778` and `a4-m3-attack-base-f377fbc1`. No tag was found in the M4-only commit range and no qualifying M4 planning-surface run was found in its ledger. Do not relabel an M3 run, create a retrospective tag, or fabricate a result. An independently supplied existing sanitized M4 record can be checked against its actual revision, delivery, trace and outcome.
- The inherited, unwired monotonic guard is not a verified release guard. Its intended ordering relative to round 1 is unchanged. The inherited deploy-directory privacy test failure remains a separate regression blocker; `planning/evidence/m4-bare-regression-blocker-20261126.json` documents it. No relaxation of that rule or disguised data is part of this audit.
- Cost and inputs: the approved M4 list-price ceiling is USD 6, not a verified available balance. The previous read-only query on 55444 found zero retained starts/completions and USD 0, not a lifetime bill. No local credential source was configured for this session at the check (presence only; no key values read). The historical planning estimate was about USD 0.60 for 120 cases; scaling that estimate to 142 benign executions gives about USD 0.71, not a hard bound. Actual prompts, retries, fallback and failures can change it. The recorded final M3 A-5 sample itself was USD 0.0403936 for 34 cases and 68 calls; it was a different workload. Before paid work, confirm the remaining amount and explicit per-run ceiling within the existing cap, and provide an owner-managed read-only credential mount, not credential values in chat. No cloud deployment is needed; stopping the local run stops further calls but does not reverse charges already incurred.
- Do not issue a completion report while any required check lacks its own evidence. No new commit, tag, push, PR, merge or cloud action was performed.
