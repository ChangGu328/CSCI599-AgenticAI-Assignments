# ADR 0128: The Fault Plan Stays in the Production Images

- Captured at (UTC): 2026-12-05T20:32:39Z
- Status: accepted; the owner decided.
- Milestone: M9 (check T-SAFE-15); M10 (checks T-GATE-42, T-FEAT-04).
- Source: [the owner's decision](../prompts/2026-12-05T203222Z-owner-keeps-the-fault-plan-and-leaves-harness-imports-to-m10.md);
  [the earlier option](../prompts/2026-12-05T054438Z-owner-approves-m9-paid-calls-and-the-test-wiring-move.md);
  [ADR 0116](0116-test-only-wiring-leaves-the-production-images.md); src/servicekit/faults.py.

## Context

On 2026-12-05 the owner agreed to move test-only wiring to the test tree. The
text of the option chosen read that the production image holds no ablation,
baseline, double or fault injection selection. ADR 0116 then moved the
ablation, baseline and double selection under tests/ (packed only into the
evaluation image) but, in its item 4, kept A4_FAULTS in the production images
for the failure drills. The coordinator session's survey found the mismatch
(finding O2) and the owner was asked to settle it.

A4_FAULTS (servicekit.faults.FaultPlan) names a failure per declared
dependency of a service (the database, the model provider, the peer service,
a secret). Only servicekit.config, servicekit.health and desk.model_factory
import it. A fault makes the dependency fail: the health probe reports it
degraded and the model factory fails the call without reaching a provider; the
guards answer a failing dependency by failing closed (T-SAFE-19). A key that
names a guardrail is rejected as a configuration problem. The M10 drill
T-GATE-42 runs on the release-candidate images and needs model 429 and 5xx
answers, which cannot be produced for real on demand.

## Decision

1. A4_FAULTS stays in the production images, as ADR 0116 item 4 says. This
   amends the wording of the option chosen on 2026-12-05 for fault injection
   only; ablation, baseline and double selection stay in the test tree.
2. tests/test_app_m9_wiring.py, class FaultPlanOnlyFailsDependenciesTest
   (Checks: T-SAFE-15), is the proof that no fault value disables a guardrail:
   only the three modules above read the plan, every fault kind turns a
   healthy probe degraded, every model fault fails the call with no provider
   reached, and a plan naming a guardrail keeps only the declared dependency.
3. The harness-import finding of the same survey (O3: T-FEAT-04 asks the
   harness and the demo driver to import 0 src/ modules, while
   evals/harness/results.py imports servicekit and
   evals/harness/attack_documents.py imports desk modules) is left to M10, the
   milestone of T-FEAT-04, by the owner's decision. M9 changes no import.

## Alternatives

- Remove A4_FAULTS from the production images into the evaluation image's
  test-only wiring: matches the original option text, but needs an M9 code
  change and a rerun of the M9 Compose checks, and leaves T-GATE-42 without a
  way to produce model faults on the release-candidate images.
- Fix the harness imports in M9: delays M9 for an M10 check and touches the
  red-team record write path.

## Consequences

- Grading risk: low to medium; a grader comparing the earlier option text
  with the images finds this record and the test. T-SAFE-15's literal
  requirement (ablation and baseline wiring only in the test tree; guardrail
  modules read no keys but limits) holds.
- Technical risk: low; the drills keep their method. M10 must remove the
  harness's src/ imports before T-FEAT-04 is judged.
