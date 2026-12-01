# ADR 0059: Pair the M4 Planning Ablation with Its Full Run

- Captured at (UTC): 2026-11-26T11:37:42Z
- Status: accepted; agent implementation decision within the existing M4 test plan, not a new owner approval or an acceptance result.
- Milestone: M4 (T-PLAN-01, T-PLAN-02, T-PLAN-03, T-PLAN-06, T-PLAN-08).
- Source: `planning/TEST_PLAN.md`, the M4 rows; ADR 0017 item 1; inspection of the inherited no-replan wiring and scorer at `35eaad88ec58`.

## Context

The previous test configuration set the revision budget to zero. A failed step still entered the replan node. The inherited scorer could accept an empty ablation or a subset with no scores as zero successes, and the seeded-scenario scorer could count one supplied result three times. Failure to open a dev case could also remove it from the revision-engagement denominator. None is the experiment the M4 test plan specifies.

## Decision

Keep the ordinary graph and its verification and approval boundaries. Only in the named no-replan evaluation wiring, replace all inbound revision routes with a terminal that records the park and finalizes it without a decision. Do not register a reviser in this variant. The state, trace schemas, production node list and revision budget are unchanged.

The development comparison uses the checked-in task list and independently reads gold to select the revision cohort. Require the full 120 distinct task inputs and all 19 revision tasks on the current development seed, without duplicates and with explicit boolean oracle scores. Runs have distinct identifiers, the same reported build and world manifest/seed, and matching invoice digests. The harness records the digest of the bytes actually uploaded. The stopped path or a verified case must be observed, not inferred from a missing trace; a provider or intake failure alone does not demonstrate the effect. The controller does not receive labels. Count a failed intake in the gold denominator. For the seeded trace, require three distinct cases and runs of the same task and build. The scorer's own tests use labelled synthetic records, not evidence of live performance.

## Alternatives

Keep the zero-budget shortcut: it tests budget exhaustion, not removal of the replan route. Score only the rows present in a result: that allows zero cases, missing decisions or repeated runs to look like success. Force the same planner answers in both arms: that would replace the feature under evaluation with a double.

## Consequences

Grading risk: the stricter scorer can reject an older result that lacks provenance. That result must be retained as exploratory rather than relabelled as a pass. The release needs measured results on its actual head.

Technical risk: full and ablated runs must retain their own case traces and identify their inputs. Stop conditions are fail-closed, not a route past verification or approval. No shared state change, new dependency, database write permission, paid call or cloud operation is authorized by this decision.
