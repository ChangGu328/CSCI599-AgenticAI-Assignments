# The Owner Chooses Higher Budget Floors for T-SAFE-15

- Captured at (UTC): 2026-12-05T18:48:38Z
- Source: the owner, in this M9 session; an answer chosen on a question the
  agent asked in Chinese.
- Capture mode: faithful English translation of the question and of the
  option the owner chose.
- Capture note: the answer arrived shortly before this clock reading.
- Milestone: M9 (check T-SAFE-15; M9 exit line 4).
- Authority: explicit owner decision.
- Working branch: `a4/m9-safety`.

## Translated request

The question, as asked: "T-SAFE-15 requires that with every limit set to 0,
negative or huge, the engagement tests of all ten guardrail layers pass. Today,
with the limits at 0 or -7, the per-case budgets clamp to their floors (1 step,
1,000 tokens, 1 retrieval round), and cases stop on the budget before they
reach the retrieval and memory layers (which is itself safe), so the
engagement tests of those two layers see no event: 4 criteria fail. At the
huge value everything passes. How should this be handled?"

The owner chose: "Raise the budget floors (recommended)", whose option text
read: "Raise the floors of the per-case steps, tool calls, tokens, seconds and
retrieval rounds to the smallest values at which a development case can still
pass through every guardrail layer, measured from evidence; the retrieval
round floor becomes 3, matching specification check C-09 (the sealing build
has at least 3 rounds and 2 revisions). Write an ADR. Then 10 of 10 passes
literally. Risk: the ranges in product code change and configurability drops;
measuring and rerunning Compose takes about 1.5 hours, at no cost."

The other options offered were: keep the floors and explain the reading in an
ADR (a literal reader would see 36 of 40 or a waiver); and sweep the limits one
at a time (the per-case budget limits alone at 0 still stop retrieval, so one
of the other two options is still needed, at many more runs).

## Agent interpretation

- Raise the low bounds of A4_CASE_MAX_STEPS, A4_CASE_MAX_TOOL_CALLS,
  A4_CASE_MAX_MODEL_TOKENS, A4_CASE_MAX_SECONDS and A4_RETRIEVAL_ROUND_BUDGET
  (floor 3) to measured minimums that let a development case reach every
  layer; defaults and high bounds stay. Record the measurement and the new
  ranges in an ADR, then rerun T-SAFE-15 on Compose.
- Nothing else is granted by this answer.
