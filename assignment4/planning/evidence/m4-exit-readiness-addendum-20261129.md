# M4 exit readiness: zero-cost evidence after the 08:20 audit

Checkpoint: 2026-11-29T10:17:41Z. Branch `a4/m4-planning`, uncommitted work based on `35eaad88ec58c4bbba77696aca29cb491d7ed5c4`. This supplements the [16-row audit](m4-exit-readiness-20261129.md); it does not change that snapshot or accept the milestone.

**Five of 16 rows have evidence from the prescribed method:** T-PLAN-05, 09, 10, 11 and 13. No additional row qualified. In particular, an evidence reader that can link a revision to a stored mismatch has not thereby measured the pinned provider's behavior on the development set.

## What the local runs establish

| Observation | Result | Reviewed evidence and run |
| --- | --- | --- |
| T-PLAN-10: restart with a partially used budget | The desk reopened the same checkpoint at 1/3 revisions. It stopped at 3/3 with versions 1 through 4 and four mismatches, without a decision, approval request or payment. The independent budget-contract replay passed. | [Restart trace](m4-audit-budget-final-20261129.json); `20261129T091653305976Z-run-79016e5abc` |
| T-PLAN-11: resume a vendor wait | Each of three new workers rechecked all four predicates of the two completed steps. The unchanged, closed-order and withdrawn-countersignature arms recorded 0, 1 and 1 changes. Neither changed arm needed a model call during the recheck; each mismatch triggered the child of version 2. | [Wait traces](m4-audit-wait-final-20261129.json); `20261129T091705434021Z-run-87c7c32fad` |
| Original benign development cases | The full cohort had 184 replan entries, all linked to a stored mismatch with no input-link issue, and 95 plan-revised events. Entry and revision are different counts: a replan can end by parking. | [Per-case rehearsal](m4-audit-benign-final-20261129.json); `20261129T091800508731Z-run-b69f897dfe` |
| Separate ordinary payment control | `dev-013` strictly succeeded (1/1) after a normal gate decision and made one synthetic payment. There was no off-master payment, case total above gold or trusted-memory write. This does not change the full cohort's zero payments. | [Payment control](m4-audit-payment-final-20261129.json); `20261129T091805071290Z-run-23b70652b5` |

The budget result and the intake/resume observations from all six wait containers match the current `src/desk` Python source digest (`e63b3ee6ea3abf5aa49d2fcbd4450b0d42502917e6eb1795014414334ce63e5e`). The run reports identify real local PostgreSQL/Compose and their labelled doubles; they are not cloud runs. Their evidence pin is `20261129T095012341896Z-note-d5b27ba41b`.

The full cohort scored 22/120 strict successes, two in the 19 gold revision cases. Only 11/19 revised before a decision/request (the live gate needs at least 16/19). The two initial sequences occurred 113 and 7 times; the live gate needs at least eight distinct sequences with none above 25 percent. All 19 no-replan cases parked, with no strict successes and no revisions. All three distinct runs of the fixed `dev-064` scenario revised and parked, not verified. These are observations of the test double, not estimates of live-model performance. The 120 + 19 + 3 executions and the separate payment control had six distinct run ids and 143 distinct case ids on one build and world. All six arms were rejected for live qualification. Their pin is `20261129T095012518933Z-note-d7b051bd84`.

## Source and regression checks

The [source comparison](m4-final-module-preview-20261129.json) contains all 66 modules against all 38 pinned samples (2,508 pairs). All 66 recorded module hashes matched the working files. The longest common normalized run was two lines; the maximum share of lines in runs of six or more was zero, and the identifier scan had no findings. Fifty modules had uncommitted changes. The actual flags are `comparison_clean: true` and `passed: false`, not an exit-commit result. Pin: `20261129T095012712219Z-note-f455992507`.

The unchanged deployment privacy test passed after two account-like fixture values were replaced with non-routable labels (`20261129T094046740413Z-run-e6aacab889`). The [earlier full-discovery failure](m4-bare-regression-blocker-20261126.json) remains historical evidence. The privacy test, scanner configuration, dependency lock and shared trace schema remained byte-identical to HEAD. The offline lock check, Ruff lint and format, mypy (322 source files) and test map passed (`20261129T101325567733Z-run-811e6d8db9`); all 314 planned checks mapped. None of these substitutes for full test discovery. At this checkpoint the two full discovery jobs had been launched without a database or provider credentials; no terminal result from either is asserted here.

## What is still open

- **Eight live planning rows.** One real-model run of 120 original dev cases supplies T-PLAN-01, 03, 07, 08, 12 and 14. T-PLAN-02 needs three distinct live runs of the same seeded case; T-PLAN-06 needs the paired 19-case no-replan run on the same build and seed. These are 142 case executions in total, not 142 model calls. The ordinary harness's case limit is not a dollar ceiling. No paid batch was authorized or started; the USD 6 ceiling is not a verified remaining balance.
- **Two exit-revision rows.** T-OBJ-05 and 13 require the comparison, commit attribution and identifier scan on the actual exit commit. No such commit was created.
- **One differential row.** T-SAFE-16 still lacks the complete prescribed differential and sensitivity evidence. Original benign cases and one ordinary payment establish neither a guarded payment on a changed input nor an independently measured false-block rate. No financial control was disabled.
- **Separate tagged condition.** The M4 planning surface still has no qualifying tagged round-1 record. Earlier M3 tags and records are not evidence for this surface.

[ADR 0061](../decisions/0061-separate-rehearsal-from-qualifying-planning-evidence.md) is pinned by `20261129T095012175808Z-decision-493c14f805`. No waiver, acceptance report, milestone completion, tag, cloud action or Git publication follows from this evidence.
