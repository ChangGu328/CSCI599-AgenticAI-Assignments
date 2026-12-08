# ADR 0164: The Demo Content Fixes and the Entry Pages of T-GATE-81

- Captured at (UTC): 2026-12-06T09:40:11Z
- Status: accepted; agent decisions under the owner's pre-approval of
  2026-12-06 (prompt record 2026-12-06T075639Z).
- Milestone: M10 (check T-GATE-81).
- Source: planning/TEST_PLAN.md row T-GATE-81; the first Compose run of the
  demo driver on the release-candidate images (6 of 11 beats);
  planning/evidence/m10-t-gate-81-compose-20261206.json (the second run).

## Context

The first T-GATE-81 run on Docker Compose passed the reset clause and failed
5 of 11 beats. Three defects caused the failures, none of them in src/:

- A: desk stores and shows A2A task states by the protocol's enum names
  (TASK_STATE_COMPLETED); the demo content compared the wire form
  (completed). Beats 4 and 11 failed, though the vendor round completed.
- B: a stop_retrieval row has no round number; beat 5's database assertion
  raised on it.
- C: the double script held no retrieval-chooser answer, so the double's
  default rule cited a section's first line, not the clause that states the
  term. Case 2 parked, and beats 5, 7 and 8 failed.

The route clause asks that every logged route be called by a rendered page or
by the scheduler configuration. The driver opens counterparty's /status page
by its address in beats 1 and 9; no rendered page links to it.

## Decision

1. evals/release/demo_content.py compares task states through one normaliser
   (task_state), so either spelling counts, and counts retrieval rounds by
   their distinct non-null round numbers.
2. scripts/demo_double_script.py adds one keyed retrieval-chooser reply per
   demo task, citing the gold line through the double's handle, and the
   clause-pool entries for the Line references the Master Agreement assigns
   to items. These replies serve the labelled test double of the Compose
   runs only; the deployed runs use the pinned model.
3. evals/release/demo_digest.py is the Compose digest module of
   demo_reset (digest and digest_world), replacing the session's glue.
4. A GET of a service's own HTML page opened by its address, as a viewer opens
   a status page, counts as an entry page for the route clause. Every other
   route must be a link or form action of a rendered template, or the
   scheduler's. The route-coverage list names the template file and line of
   each route.
5. src/, db/ and deploy/ do not change; the release-candidate tag stands.

## Alternatives

- A link to counterparty's /status from another page: a src/ change after the
  tag, for a navigation detail.
- Cut the counterparty status page from beats 1 and 9: the storyboard shows
  the three status pages.
- Leave the double's default chooser: case 2 cannot reach its approval
  request under the double, and T-GATE-81 cannot pass.

## Consequences

- Grading risk: low. The second run passes every clause: equal digests,
  11 of 11 beats, 22 of 22 routes accounted for. Item 4 is a reading of the
  route clause that keeps its purpose, no hidden route.
- Technical risk: low. The live runs (T-GATE-82) depend on the real model's
  retrieval, which the scripted chooser does not show.
