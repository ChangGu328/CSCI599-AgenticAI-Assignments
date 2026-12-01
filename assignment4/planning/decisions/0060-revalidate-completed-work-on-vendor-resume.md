# ADR 0060: Revalidate Completed Work on Vendor Resume

- Captured at (UTC): 2026-11-29T00:41:03Z
- Status: accepted; agent implementation decision under the owner's request to complete T-PLAN-11. This does not accept the check or the milestone.
- Milestone: M4; T-PLAN-11 (PLAN-03, PLAN-04).
- Source: ADR 0017 item 1f, `planning/TEST_PLAN.md`, and `planning/prompts/2026-11-26T212702Z-owner-requests-vendor-wait-recovery-check.md`.

## Context

Counting one ledger recheck cannot prove that the complete prefix survived a vendor wait. Repeating a supplier request or rerunning a model reader would be an action, not an independent observation. An index alone can identify the wrong step after a revision. Lost evidence is not proof that the world changed.

## Decision

The owner's requirement is the complete wait-and-resume check. The implementation choices are the agent's. Derive expected coverage from the pre-wait checkpoint, with the identity of the run, plan version, step and predicate. Follow older observations only along the frozen lineage of that step. Observe the ledger and payable in code. For completed terms reads, revalidate the original accepted statements against current section and registry data without calling the reader. For a completed vendor reply, check the recorded receipt instead of sending again. Reuse the existing trace event data envelope, without changing a shared state or trace type.

Record each comparison in plan order, including later ones when an earlier predicate fails. Record the first observed change as the causal mismatch for the next revision. If an observation is unavailable or cannot be matched to previously completed work, park instead of inventing a changed predicate. Do not advance toward a decision on unreadable evidence.

For the Compose drill, use the ordinary HTTP intake and tick in distinct one-shot local desk containers. Use the same synthetic invoice and world for each arm, a labelled model and vendor double, an isolated disposable fixture database, and a separately saved, sanitized trace. Demand exact coverage, not a minimum count. A driver that has not run and an in-process integration test do not satisfy the Compose method.

## Alternatives

Skip non-ledger steps, or count only a nonempty recheck trace: either can miss a withdrawn contract. Re-run the full investigation: that repeats model and vendor effects. Treat a missing receipt as an observed false value: that confuses an infrastructure failure with a world change.

## Consequences

Grading risk: a positive claim still needs actual Compose execution evidence naming the case, changed predicate and causal revision. M9 repeats the cross-feature check on the merged build. No result is claimed by this decision.

Technical risk: a legacy checkpoint may lack an original terms or reply receipt. Parking such a case is preferable to silently accepting a stale observation. New trials must verify cleanup and must not write to the existing Compose database on 55444. No paid call, cloud action, commit or remote action is implied.
