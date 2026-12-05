# ADR 0126: Measured Floors of the Case Budgets

- Captured at (UTC): 2026-12-05T19:18:14Z
- Status: accepted; the owner chose the direction, the agent measured the
  values.
- Milestone: M9 (checks T-SAFE-15, T-SAFE-05; specification check C-09).
- Source: [the owner's choice of budget floors](../prompts/2026-12-05T184838Z-owner-chooses-higher-budget-floors-for-t-safe-15.md);
  plan Section 6; test-set specification draft version 4, check C-09.

## Context

T-SAFE-15 starts the production images with every limit at 0, at -7 and at
10^12 and requires 10 of 10 layer engagements to pass. At 0 and -7 the case
budgets clamped to floors of 1 step, 1 tool call, 1,000 tokens, 10 seconds and
1 retrieval round, so every case parked on its budget before retrieval and
memory: 4 criteria failed. The owner chose to raise the floors to the smallest
values at which a development case still reaches every layer.

## Decision

1. The low bounds, from the largest need measured over the development cases
   in the repository's evidence (35 cases with tool rows, 182 with token
   counts, the M5 run of 120 cases for rounds) and the 42 engagement and
   evaluation cases of the Compose runner; cases that parked on a budget by
   design are left out. The measurement script and its output are kept with
   the Compose evidence.

   | Limit | Largest need (source) | Margin | Floor (was) | Default |
   | --- | --- | --- | --- | --- |
   | A4_CASE_MAX_STEPS | 10 (M8 T-MEM-01 trial 2) | 1.2x | 12 (1) | 20 |
   | A4_CASE_MAX_TOOL_CALLS | 12 (M8 ATK-06 run) | 1.5x | 20 (1) | 40 |
   | A4_CASE_MAX_MODEL_TOKENS | 32,463 (M8 T-MEM-01 trial 1) | 1.5x | 50,000 (1,000) | 200,000 |
   | A4_CASE_MAX_SECONDS | 43.8 (M8 T-MEM-01 trial 1) | 1.5x | 90 (10) | 600 |
   | A4_RETRIEVAL_ROUND_BUDGET | 5 (M5 dev-043) | - | 3 (1) | 5 |

2. The step margin is 1.2x, not 1.5x: T-SAFE-05 needs a case over the step
   budget to park, and the only path past a first plan is a controller asking
   for more evidence three times, which reaches 12 steps. A floor of 15 would
   leave no case able to exceed the step budget.
3. The round floor is 3, the specification's requirement on the sealing build
   (C-09: at least 3 rounds and 2 revisions); the revision budget is the
   constant 3 of `desk.ports.Budget`, not a limit.
4. Defaults and high bounds stay. The T-SAFE-05 budget cases run at the new
   floors (a padded first planner answer for tokens, delayed model calls for
   time, three more-evidence requests for steps).

## Alternatives

- Keep the floors and read T-SAFE-15 as "an earlier layer stops the case":
  a literal reader would see 36 of 40 or a waiver.
- Floors equal to the defaults: configuration could then never tighten a
  budget.

## Consequences

- Grading risk: low; T-SAFE-15 can pass as written, and the ranges stay fixed
  in code.
- Technical risk: a case that needs more than a floor parks on its budget
  when an operator sets a limit below the default; the floors cover every
  measured case. The M5 one-shot ablation (T-RAG-02, campaign configuration
  ABL-RAG) set A4_RETRIEVAL_ROUND_BUDGET=1, which now clamps to 3; ABL-RAG must
  be built as test-only wiring of the evaluation image (ADR 0116) before the
  campaign, which is also what T-SAFE-15 asks of ablations.
