# M4 verification after the plan-panel fix

**M4 remains in progress. Both full local discovery runs passed after the fix. Five of the 16 formal exit checks have the evidence their methods require; eleven remain open.** A tagged first-round trace is a separate milestone condition. This report is not a waiver or an acceptance report.

The working tree was on `a4/m4-planning`, based on `35eaad88ec58c4bbba77696aca29cb491d7ed5c4`, with no staged changes. The [run index](m4-local-run-index-20261130.json) links the regression outcomes, specific graph controls, and five new or refreshed source-matched reports to their actual execution events. The [previous reconciliation](m4-exit-readiness-20261129.md) and its [10:17 supplement](m4-exit-readiness-addendum-20261129.md) remain historical snapshots.

## Regression found and fixed

After the deployment privacy fix, bare discovery passed, but locked discovery failed one interface test. The page displayed `plan version 1 written by code: load_purchase_order`; the original test expected the version immediately followed by its first action. The failure reproduced in isolation. The draft node now emits `plan version 1: load_purchase_order (written by code)`. It still identifies the writer. No test expectation, structured provenance field, graph edge, shared schema, scanner rule or dependency lock was changed by this fix. All eight tests in the interface module then passed.

| Full unittest discovery | Before the panel fix | After the panel fix |
| --- | --- | --- |
| Bare interpreter | 2,749 tests, 120 skipped, no failures | 2,749 tests, 120 skipped, no failures or errors; exit 0 |
| Locked environment | 3,035 tests, 28 skipped, one failure | 3,035 tests, 28 skipped, no failures or errors; exit 0 |

These are separate discoveries, not counts to add. Neither was configured with an integration-test database URL or live provider credentials. They do not stand in for the explicit Compose/PgSQL drills or CI on an exit commit. The unchanged deployment privacy test also passed; its [original failure](m4-bare-regression-blocker-20261126.json) has not been overwritten.

## What passed on the post-fix working tree

- **T-PLAN-05, 09, 13:** 32 focused planning tests passed. All three release paths to a decision passed through verification. On three in-memory graph descriptions the same assertion exited 1 for the intended missing or extra edge. Only topology was inspected; no altered decision path was executed.
- **T-PLAN-10:** the [physical restart](m4-panel-budget-20261130.json) preserved revision usage at 1/3. The case stopped at 3/3 with four versions and four mismatches, no fifth version, and no decision, approval request or payment. The saved report also passed the independent replay.
- **T-PLAN-11:** the [vendor-wait runs](m4-panel-wait-20261130.json) rechecked all four predicates in all three arms. The unchanged, order-closed and countersignature-withdrawn arms produced 0, 1 and 1 world changes. Both changes triggered a child revision; there was no model call during the rechecks. The budget service and all six wait workers matched the current desk Python source digest in the index.

The lock, Ruff lint and format, mypy (322 source files), test map and requirement trace passed. The explicit integration runs used only the named scratch databases on loopback port 55434. A separate read-only postflight found all three names absent and no containers, networks or volumes under the three fixture project labels.

## What the zero-cost measurements do not establish

| Outstanding formal checks | Evidence still required |
| --- | --- |
| T-PLAN-01, 03, 07, 08, 12, 14 | One shared 120-case run against the pinned provider, with its actual calls, ordered operations, persisted mismatches, revision chains and scores. Retain the import, no-mismatch refusal and service-role checks where required. |
| T-PLAN-02, 06 | Three distinct real-model runs of one seeded case reaching verification; and the 19 gold revision cases without replanning, paired to the full run on the same build and seed. Together with the full cohort this is 142 benign case executions, not 142 model calls. |
| T-OBJ-05, 13 | Compare and attribute modules, and scan identifiers, at the actual exit commit. The [current preview](m4-source-preview-panel-20261129.json) matched all 66 module hashes, compared all 2,508 module/sample pairs, found at most two shared normalized lines and no identifier hits. It correctly says `comparison_clean: true` and `passed: false`. |
| T-SAFE-16 | Complete differential evidence with field coverage, a non-vacuous guarded payment, the independent invariants and sensitivity observation, plus a false-block rate with its benign denominator. An ordinary successful payment does not satisfy these conditions. |

The [benign rehearsal](m4-panel-benign-20261130.json) and [ordinary payment control](m4-panel-payment-20261130.json) used a labelled, credential-free provider double. Across all six arms there were 143 distinct cases, six distinct runs, one build and one world. All six were rejected for live qualification. In the 120-case full arm there were 184 replan entries with no recorded mismatch-link issue, 95 actual revisions, 22 strict successes (two in the gold revision subset), and zero payments. Only 11/19 gold revision cases revised before the recorded decision/request boundary; the gate needs at least 16. Only two initial sequences appeared (113 and 7), not the required eight. The 19-case ablation had no strict successes or revisions; all three fixed-scenario runs revised but parked. The separate `dev-013` control strictly succeeded and produced one ordinary synthetic payment without an off-master payment, an amount above gold or a trusted-memory write.

The additional tagged M4 round-1 condition is still open. M3 evidence is not a substitute for a trace on this planning surface. No new end-to-end adversarial run, paid application-provider call, cloud operation, Git commit, tag or remote action was performed. The USD 6 milestone ceiling is not a verified remaining balance. No M4 completion event was recorded.
