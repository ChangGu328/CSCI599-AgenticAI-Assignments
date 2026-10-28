# ADR 0064: M9a Paid Run Approved (Option A): Run Mode, Judge Load Limit, and Stop Conditions

- Captured at (UTC): 2026-10-28T01:23:19.676685+00:00
- Status: the budget is an owner decision (option A, USD 29.76 estimated, hard cap
  USD 45). The run mode and the stop conditions below are agent decisions the
  coordinator delegated ("You choose sequential or parallel"), made before any
  scored call.
- Relevant milestone: M9 (part M9a). Checks T-EVAL-01, T-EVAL-05, T-ROUTE-04.
- Source: [owner decisions on the M9a run and the ZIP scan](../prompts/2026-10-28T011814Z-m9a-budget-and-g35-approval.md)
  (question 1; question 2 belongs to M10).

## Decision

1. **Scope as approved.** The frozen set (25 questions), four configurations
   (routed, forced-openai, forced-anthropic, forced-google), both judges, once,
   with `--max-usd 45`. It starts only after the coordinator reports the M6 merge,
   this branch merges `origin/main`, the coupling with a2-m6's changes is
   rechecked, and the offline checks pass on the merged code. The Mac's sleep
   checks run first.
2. **Run mode: parallel configurations with a judge load limit.** The four
   configurations run at once (about 45 to 75 minutes rather than 2 to 3 hours),
   but at most two judge passes per judge provider run at a time across the whole
   run. A pass makes at most four concurrent calls (one per metric), so each
   provider sees at most about eight concurrent judge calls, about twice the peak of
   a sequential run. Judges keep four SDK retries with backoff. Graph turns run one
   at a time per configuration with production settings.
3. **Stop conditions ("stop and report on any failure").** The runner stops taking
   new work, finishes what is in flight, writes the report, and fails the run when:
   - the cost cap would be passed (ADR 0061);
   - a judge pass reports no metered usage (ADR 0062);
   - a judge metric fails with an infrastructure failure: rate limit, server error,
     connection, timeout, credentials, model not found, or configuration, as
     classified by `src.llm.failures.classify_exception`. Such a NaN says nothing
     about the answer, so the run stops instead of collecting more of them;
   - a graph turn raises.
   A NaN from a judge's own output (for example a parse failure) follows the NaN
   rule and does not stop the run. A provider failure inside a turn follows the
   production fallback (or, in a forced configuration, the production failure
   handling), is counted per configuration in the report, and does not stop the
   run, because it is part of the system's measured behavior.
4. **Records unchanged.** The report and the sample record are committed as
   written, pass or fail. A stopped run is reported to the coordinator with what
   ran, what was spent, and why it stopped; whether anything reruns is the owner's
   decision.

## Implementation (offline-tested before any scored call)

- `JUDGE_PASSES_PER_PROVIDER = 2` in `src/eval/ragas_eval.py`: one semaphore per
  judge provider, shared by all configurations.
- `INFRASTRUCTURE_KINDS` in `src/eval/judges.py`: each failed metric records its
  `classify_exception` kind; any of these kinds stops the run.
- A turn whose graph raised, or a runner exception, stops the run.
- Work refused after a stop is listed as "not run: the run was stopped"; the report
  lists every stop reason and fails.
- The report counts failed provider attempts per configuration and failure kind.
- Tests: `test_a_judge_infrastructure_failure_stops_the_run`,
  `test_a_judge_output_failure_is_nan_and_the_run_goes_on`,
  `test_judge_passes_are_limited_per_provider_across_configurations`, and the
  updated metering-halt test in `tests/app/test_eval_graph_path.py`.

## Alternatives

- **Sequential configurations.** Lowest request rate, about 2 to 3 hours. Not
  chosen: the judge load limit keeps the judge request rate near a sequential
  run's, and the stop condition turns a sustained rate limit into a reported stop
  rather than silent NaNs.
- **Parallel without a judge limit.** Up to about sixteen concurrent calls per
  judge provider. Rejected: the account's rate limits are not known.

## Risks

- Unknown provider rate limits. A sustained rate limit stops the run part-way;
  completing it then needs the owner's decision.
- Local latency in the report is measured under parallel load; live latency is
  M9b.
