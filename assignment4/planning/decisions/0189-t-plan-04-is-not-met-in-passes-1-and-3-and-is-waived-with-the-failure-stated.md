# ADR 0189: T-PLAN-04 Is Not Met in Passes 1 and 3 and Is Waived with the Failure Stated

- Captured at (UTC): 2026-12-09T21:47:04Z
- Status: accepted; the agent's recommendation under the owner's
  pre-approval (prompt records 2026-12-08T033305Z and 2026-12-09T165000Z).
- Milestone: M11 (check T-PLAN-04; exit).
- Source: `planning/TEST_PLAN.md` row T-PLAN-04; the judge result
  `planning/evidence/m11-t-plan-04-20261209.json`; ADR 0181 (the analysis
  plan); T-PLAN-03's rule of one run (`deploy.m4_checks.engaged`), which
  `evals/report/plan_checks.py` imports unchanged; the FULL-T traces of
  passes 1 to 3.

## Context

T-PLAN-04 repeats T-PLAN-03 on the held-out set. In each of the 3 passes:

- at least 80 percent of the runs on the tasks that need a revision record a
  mismatch followed by a plan revision before the decision;
- s >= 1, and every successful run holds a plan revision before the
  decision;
- full-system strict success on those tasks exceeds the no-replan
  ablation's.

The judge read 19 single-session tasks that need a revision by gold in each
pass:

| Pass | Runs engaged | Engagement | s | Successes with a revision | FULL-T vs ABL-PLAN strict |
|---|---|---|---|---|---|
| 1 | 12 of 19 | 0.63 | 13 | 12 | 13 vs 0 |
| 2 | 16 of 19 | 0.84 | 16 | 16 | 16 vs 0 |
| 3 | 15 of 19 | 0.79 | 14 | 14 | 14 vs 0 |

Pass 2 meets every condition. Passes 1 and 3 miss the floor of 0.8. Pass 1
also has one success without a revision before the decision. The ablation
comparison holds in every pass.

Under T-PLAN-03's rule a run without an approval request has no decision
boundary, so it counts as not engaged. M4 measured T-PLAN-03 with the same
rule. The runs that did not engage, by their rows and traces:

- Pass 1, 7 runs:
  - 3 ended by an infrastructure failure, with no mismatch recorded: 2
    parked dependency_unavailable (no model route answered), and 1
    trace-sink failure. ADR 0181 item 13 counts them as failures of their
    tasks.
  - 3 parked after a mismatch without an approval request: 2
    budget_exhausted and 1 evidence_gap.
  - 1 strict success whose panel holds no mismatch and no approval request.
- Pass 3, 4 runs: all parked after a mismatch without an approval request,
  2 budget_exhausted and 2 evidence_gap.

A reading chosen after the passes, given here only to explain the figures:
counting a park as the decision, 3 of the 7 pass-1 runs and 3 of the 4
pass-3 runs show a mismatch followed by a plan revision. Pass 3 would read
18 of 19 and pass 1 15 of 19 (0.79), so pass 1 would still miss the floor.
This reading is not a criterion.

## Decision

1. T-PLAN-04 is not met. The acceptance report admits only passed or waived
   checks, so it lists T-PLAN-04 as waived by this record. This record and
   the final report state the check as failed, with the figures above.
2. The rule is not changed after the passes. T-PLAN-03's rule and the floor
   were fixed before the held-out set was opened (ADR 0181, T-GATE-55). A
   reading chosen after seeing held-out results would be a reporting choice
   that follows a held-out result.
3. No fix is attempted in M11. A change to desk's planning loop changes
   `src/` after the tag a4-m10-rc-4, which M11 does not allow (T-GATE-56
   admits a fix only with a decision record and a rerun on a fresh seed).
4. The measured figures are reported as they are: pass 2's result, the
   full system's lead over the no-replan ablation in every pass, and the
   failure modes of the failed runs in the failure-mode report.

## Alternatives

- Counting a park as the decision now. Rejected: it changes the rule after
  the held-out results, and pass 1 would still fail.
- Leaving M11 open. Rejected: the other exit checks and the freeze would not
  be delivered, and M12 depends on them. The failure is stated instead.
- Reporting T-PLAN-04 as passed on pass 2 alone. Rejected: the check names
  every pass.

## Consequences

- Grading risk: high for this check. The held-out evidence for the planning
  loop misses its floor in two passes of three. Stating the figures and their
  causes is the honest report; re-reading or hiding them would be worse.
- Technical risk: low. Nothing in the system changes. The final report names
  the product limit: a case that parks before an approval request shows its
  revisions in its trace, but the rule does not count them as engagement.
