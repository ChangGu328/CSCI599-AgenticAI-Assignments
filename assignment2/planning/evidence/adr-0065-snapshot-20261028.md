# ADR 0065: M9a Runner Review Fixes: a Hard Cap with Live Guards, Per-Sample Cross-Provider Judging, and Scoring Rules

- Captured at (UTC): 2026-10-28T03:03:54.744981+00:00
- Status: agent fixes, made at the coordinator's instruction and before any scored
  call. They refine ADR 0061, ADR 0062, and ADR 0064. The owner's budget (option A,
  hard cap USD 45) is unchanged.
- Relevant milestone: M9 (part M9a). Checks T-EVAL-01, T-EVAL-05.
- Source: [coordinator instruction on the runner review findings](../prompts/2026-10-28T025339Z-coordinator-review-findings-runner.md).
- Evidence: `planning/evidence/m9a-review-findings-repro-20261028.json` (this
  session's own reproductions with labeled doubles, before and after the fixes; SHA-256
  `f5e67cea2e6dceff542c02e6024d298cc6a6b08d91a463148c2da313e0a12253`).

## Findings and what was reproduced

Every finding below was reproduced by this session's own probe before any change
(evidence above); each now has a regression test in
`tests/app/test_eval_review_fixes.py` or `tests/app/test_eval_graph_path.py`.

| ID | Finding | Reproduced |
| --- | --- | --- |
| F1 | Judge passes were projected from the largest pass of any type, so summary passes started on fact-sized projections and could not stop; `passed` ignored spending past the cap | yes: 0.82 USD spent against a 0.30 cap, `passed: true` |
| F2 | The routed answer writer was fixed to OpenAI; a finalize fallback to Anthropic left its self-judging unmarked | yes |
| F3 | When every model call failed, the canned outage text was scored and the run passed | yes |
| F4a | A cited answer declining one part was flagged a refusal | yes |
| F4b | A Notes section the model wrote itself was cut from the scored response | yes |
| F5 | A judge pass refused at the cap counted as NaN | yes, at cap 0.05 |
| F6 | One pass makes 6 concurrent calls, not the 4 ADR 0064 stated | yes |
| F7 | A pass priced on summed usage crossed gpt-6-sol's 272K long-context threshold (1.995 vs 1.05 USD for 70 calls) | yes |
| F8 | Two concurrent passes on one judge shared an embedder, so each claimed the other's tokens | yes |

## Decisions

1. **Hard cap (F1, F7).**
   - `Budget` admits work against a limit: the cap minus a safety margin (USD 3.00
     for the USD 45 cap; a tenth of smaller caps in tests). The margin covers the
     model calls already in flight when a guard stops: up to about 30 at once (four
     turns, and two judges times two passes times six calls), each under about USD
     0.10.
   - Every turn and every judge pass reserves a typed projection first: the turn by
     question type and configuration (the estimate, or the largest metered turn of
     that type and configuration); the judge pass by question type and context
     count (the estimate, the largest metered pass of that type for that judge, or
     that judge's largest metered cost per judge call times this pass's calls).
     A reservation that would pass the limit stops the run.
   - A live guard watches running work: after each routed call of a turn
     (`stream_question`, the evaluator's own loop over `stream_turn`, replacing
     M4's `run_one`) and after each judge call (`JudgeMeter.on_llm_end`, raising
     `BudgetStop`), it stops that work once the exposure (spent, plus the larger of
     reservation and running cost of everything in flight) passes the limit.
   - Each judge call is priced on its own usage (`JudgeMeter`), never on a pass's
     summed usage.
   - The report gives `cap_usd`, `margin_usd`, `limit_usd`, `spent_usd`,
     `within_cap`, and the largest single call (`max_call_cost_usd`), so the margin
     can be checked against the run. `passed` requires `spent_usd <= cap_usd`.
2. **Per-sample writer and cross-provider headline (F2).** Each sample records its
   writer (`answer_writer`: the provider of the successful finalize attempt). Each
   judge record carries `self_judged` for that sample. The headline
   ("cross-provider") score of a sample comes from the configuration's preferred
   judge, unless that judge's provider wrote the sample, in which case from the
   other judge. Reports list the self-judged samples per judge and how many headline
   scores each judge supplied. This replaces ADR 0061's fixed primary judge per
   configuration as the headline; the preferred judge is the same as before.
3. **Outage and empty fallback (F3).** A turn with no successful model call is a
   failed sample and stops the run (an infrastructure failure, ADR 0064). A
   finalize fallback with no agent answer is a failed sample. Scored fallback and
   partial answers are listed per configuration.
4. **Refusal and Notes (F4).** A refusal is a turn whose final citation check says
   `not_in_sources`, or whose whole scored response is the not-in-sources sentence.
   A cited answer that declines one part is listed as a partial refusal. Only the
   Notes section finalize appended (the last one, when the answer status is
   `partial` or `fallback`) is removed before scoring.
5. **Not scored is not NaN (F5).** An answered sample that a judge never scored is
   listed under `not_scored_ids`, apart from NaN, and counts as 0 in the
   conservative mean.
6. **Stated load corrected (F6).** One pass makes up to six concurrent calls (answer
   relevance sends its three generations at once). With two passes per judge
   provider, a provider sees up to about twelve concurrent judge calls, about twice
   a sequential run's peak of six. ADR 0064's figures of four and eight are wrong;
   the limit itself is unchanged.
7. **Per-pass embedders (F8).** Each judge pass builds its own embedder, so
   concurrent passes never share a token counter.

## Consequences and risks

- **The cap holds only up to the margin.** A guard can stop work only after a call
  returns, so spending can pass the limit by the calls in flight. The USD 3 margin
  assumes no call costs more than about USD 0.10; the report's
  `max_call_cost_usd` shows whether that held, and `passed` is false if spending
  ever passed USD 45.
- **Earlier stops.** Typed projections are more conservative, so the run can stop
  earlier if the measured costs run above the estimates. Such a stop is reported;
  any continuation is the owner's decision.
- **Less coupling to M4.** The runner no longer imports `run_one`; it still uses
  `_turn_record`, `ascii_text`, and `ascii_value` from `src/graph/live_check.py`,
  which a2-m6 changed (P12). That is rechecked after the merge.
- The remaining review findings, when the full verified list arrives, get the same
  treatment before the run.
