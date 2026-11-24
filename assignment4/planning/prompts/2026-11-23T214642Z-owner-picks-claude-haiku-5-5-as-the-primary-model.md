# The Owner Picks claude-haiku-5-5 as the Primary Model

- Captured at (UTC): 2026-11-23T21:46:42Z
- Source: project owner, current conversation; one answer chosen in a question
  dialog.
- Capture mode: verbatim. The answer is the English label of an option. The
  agent wrote the question, the options and their descriptions in Chinese; the
  question and the descriptions below are faithful English translations.
- Capture note: the answer arrived shortly before this clock reading; its exact
  arrival time was not captured. Three independent checks had confirmed the
  Claude results before the question was asked; the Gemini route had not yet
  been measured again.
- Milestone: M1 (spike A-3; check T-LLM-01; ADR 0036, item 4).
- Authority: explicit user decision, in answer to the agent's question.
- Working branch: this record is kept on `a4/m1-risk-spikes` at `0ee6772`.

## Translated request

The question, as the agent asked it: "The Claude results of A-3 have been
confirmed by three independent checks: Haiku, Sonnet and Opus 5.5 each passed
50 of 50 on the first attempt, and each reached the test's ceiling for
throughput (at least 20 requests per minute). Under ADR 0036 you pick the
primary model among these three; from M3 the agent uses it. The USD 45 cap
covers every paid model call of the project, and about USD 40 of it is left.
The planned evaluation is about 1,500 sessions, each calling the model several
times. The cost of the whole evaluation below is a rough estimate, assuming
about 10 calls per session with about 8K input tokens each; A-7 in M3 measures
it. Which one should be the primary model?"

The options, with their descriptions:

- "Haiku 5.5 (Recommended)": USD 0.00036 per case; median latency 1.85 s, p95
  4.87 s. The whole evaluation roughly USD 10 to 16, inside the cap. Grading
  risk low to medium: task success may be lower than with the larger models;
  the M3 thin slice measures it, and before the test set is sealed in M9 a
  decision record can still change the model. Technical risk medium: weaker
  multi-step reasoning, offset by deterministic tools (such as
  compute_payable) and verification nodes.
- "Sonnet 5.5": USD 0.0060 per case, 17 times Haiku; median 2.03 s, p95
  2.76 s. The whole evaluation roughly USD 100 to 300, over the cap: the owner
  would raise the cap, or the scope is cut in the order of ADR 0004, possibly
  cutting the pending fifth feature. Grading risk medium; technical risk low,
  stronger reasoning.
- "Opus 5.5": USD 0.0123 per case, 34 times Haiku; median 2.26 s, p95 3.02 s.
  The whole evaluation roughly USD 200 to 600, which needs a large raise of the
  cap. Grading risk medium to high: the cost check of A-7 would very likely
  fail; technical risk low.

The owner's answer:

"Haiku 5.5 (Recommended)"

## Agent interpretation

Explicit in the owner's answer:

- The primary model is `claude-haiku-5-5` on route 4 (the Claude API), chosen
  among the three passing Claude candidates as ADR 0036, item 4, provides.

Agent reading, not the owner's words:

- The decision record of check T-LLM-01 pins `claude-haiku-5-5` as primary
  with its measured results and the date its identity was read (2026-11-21).
  It is written after the Gemini route has been measured again under a new
  preregistration, and the fallback follows the rule of T-LLM-01 from that
  rerun.
- The per-case costs in the question are the case-phase list-price costs of
  the bake-off divided by 50. The whole-evaluation figures are the agent's
  rough estimates, not measurements; spike A-7 in M3 measures tokens per
  session.
- The settings the bake-off measured for this model (adaptive thinking at
  effort medium, max_tokens 6144, strict tools with tool choice auto and the
  tool named in the request) are the starting point for the model factory of
  M3, which may tune them under its own checks.
- The choice can change before the sealed test set (M9) only through a new
  decision record, for example if the M3 thin slice or spike A-7 shows a
  quality or cost problem.

Not granted by the answer: spend beyond the existing approvals, a change of
the cap, and any push, pull request or merge.
