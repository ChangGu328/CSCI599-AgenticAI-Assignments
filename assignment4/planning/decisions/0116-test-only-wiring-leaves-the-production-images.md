# ADR 0116: Test-Only Wiring Leaves the Production Images

- Captured at (UTC): 2026-12-05T08:21:44Z
- Status: accepted; item 1 the owner's decision, items 2 to 7 agent decisions
  that follow from it.
- Milestone: M9 (check T-SAFE-15).
- Source: [owner's approval](../prompts/2026-12-05T054438Z-owner-approves-m9-paid-calls-and-the-test-wiring-move.md);
  ADR 0008 item 13; ADR 0054 items 2 and 7.

## Context

T-SAFE-15 requires that ablation and baseline wiring exist only in the test
tree. Switches in src/ (A4_CASE_WIRING=baseline, A4_READER=layout,
A4_MEMORY_ABLATION, A4_VENDOR_CONTACT=disabled, A4_PLANNER_DOUBLE,
A4_A2A_KILL_POINT) reached the production image.

## Decision

1. The selection of test-only wiring moves to `tests/wiring/` (imported as
   `wiring`): the rules-only decision maker, the layout reader, the disabled
   vendor contact, the planner double and the kill point. Only an evaluation
   image of desk (`desk-eval`, staged by `stage_images(test_wiring=True)`)
   carries it; `compose.eval.yaml` builds desk from it, `compose.yaml` and the
   cloud deploy build the production desk.
2. `desk.casework.select_wiring` imports `wiring.desk` when it exists; in the
   production image desk always runs the agent wiring with the model reader and
   reports each of the six variables set to a non-production value as
   ignored, and health shows `test_wiring`. The production values the cloud
   deploy sets (agent, model, a2a) are not reported.
3. The six names stay in src only as the keys of the ignore list, compared with
   their production values to report them.
4. A4_FAULTS stays in the production images for the M10 drills: only health,
   configuration and the model factory read the fault plan, every fault makes a
   probe degraded, and a model fault fails the call without reaching a
   provider; no fault value disables a guardrail.
5. `create_app` reads `CaseBudget.from_env`, so each budget limit is clamped
   and reported, and the budget reaches the agent context.
6. The monotonic rule's closed list of code-only decision makers names
   `wiring.baseline:RulesDecisionMaker`, which exists in the evaluation image
   alone.
7. Harnesses that need the evaluation image build with `--build --eval`; the
   cloud deploy's `--case-wiring baseline` option is ignored on the production
   image (health degraded) and should offer agent only (M10).

## Alternatives

- Keep the switches and argue they are harmless: fails a literal reading.
- Remove the evaluation alternatives: the M3 to M8 harnesses and ablations
  need them.

## Consequences

- Grading risk: low for T-SAFE-15; medium for round 2, which must run on
  production images, so the database port publishing of compose.eval.yaml and
  the evaluation build need a split before round 2 (M10).
- Technical risk: medium; images now depend on the build command, and health
  makes a mix-up visible.
