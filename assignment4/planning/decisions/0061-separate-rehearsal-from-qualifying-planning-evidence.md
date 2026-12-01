# ADR 0061: Separate Rehearsal from Qualifying Planning Evidence

- Captured at (UTC): 2026-11-29T09:46:28Z
- Status: accepted; agent implementation of the existing M4 measurement criteria, not owner acceptance of a check.
- Milestone: M4; T-PLAN-01, T-PLAN-02, T-PLAN-03, T-PLAN-06, T-PLAN-07, T-PLAN-08, T-PLAN-12, T-PLAN-14, T-OBJ-05 and T-OBJ-13.
- Source: ADR 0017, ADR 0059, the M4 test-plan rows, the owner's acceptance-reconciliation request and subsequent zero-cost choice.

## Context

A double can return the pinned model id. A deployment SDK can also be directed at a local double. A case can have old mismatches or repeated operations on its trace. Counting a field called a model id, treating any earlier matching operation as a recheck, or using the last mismatch by timestamp could certify work that did not happen. Likewise, a working tree has no commit for its uncommitted bytes.

## Decision

1. Record non-secret planning-provider configuration from the service that receives the requests. The live qualification code requires the default SDK transport and both declared model pins, not an injected adapter or service factory, redirected SDK, fault wiring, unknown origin or absent primary. Configuration evidence is not a provider receipt: also bind the planner call to its case, run, build, route and returned model, and compare the actual parsed answer.
2. Distinguish the typed vendor-step dispatch from a reply or a remote send. Record the vendor id on a terms operation. Check ordinary dispatches in order, including the vendor handoff; exclude the explicitly read-only check-node operations from first dispatches. Inspect started attempts as well as completed records for calls at a code-only node. Without a decision boundary, do not report a revision as preceding a decision.
3. Resolve a real reviser input by case and mismatch id in the immutable store. Compare it with the checkpoint before calling the planner. Record this read even on entry to a replan that later parks or is interrupted. A missing/inconsistent row parks without a revision; an unavailable store reports a dependency problem. A stub with only checkpoint observations is identified as such, not treated as a read from the database. The scorer joins entry ids to rows and completed child versions, not to the last mismatch before a timestamp.
4. Rehearse on normal local HTTP routes and scratch worlds with an explicitly credential-free model double; the controller sees the gate packet, never gold. Keep the 120-case full cohort, its 19 gold-selected no-replan cases and three distinct runs of the same seeded scenario separate. A subsequent ordinary-payment positive control is a different fixture and a separate report; it does not change the first rehearsal's zero payments or supply adversarial evidence.
5. An originality preview lists exact current byte digests and every sample comparison. Uncommitted authorship is not assigned to a commit. The full M4 scope and pinned sample inputs are required; a clean preview must never claim a passed exit-commit check. Re-run on the actual exit revision.

## Alternatives

Use a model name or token count alone, infer revision inputs from temporal proximity, or assume zero active money-related failures proves a payment boundary. All can produce a pass without the required observation. Using a temporary Git tree as if it were a final commit, or using an earlier milestone's tagged evidence as if it ran on M4, has the same problem.

## Consequences

Grading risk: older reports without the newly required provenance and interrupted attempts do not qualify on their own. These rules do not lower any threshold or exempt the live, differential, tagged or exit-revision conditions.

Technical risk: checking a mismatch adds one read when the durable store is present. The service refuses the protected action on a failed read. The local comparison is a rehearsal, not a measurement of real model behavior, outstanding spend or overall safety. No paid call, cloud action, new shared schema, tag or Git remote action is authorized here.
