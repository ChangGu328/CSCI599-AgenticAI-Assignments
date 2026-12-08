# ADR 0181: The Analysis Plan of the Result of Record

- Captured at (UTC): 2026-12-06T05:18:30Z
- Status: accepted; the owner chose the three open methods (items 5, 9 and 10:
  prompt record 2026-12-06T014310Z); the agent proposed the rest from plan
  Section 7 and the test-set specification, adopted under the owner's
  instruction to continue after the M9 merge (prompt record
  2026-12-06T050445Z). Recording this plan grants no permission to run
  anything.
- Milestone: M11 (checks T-GATE-55, T-EVAL-02, T-EVAL-07, T-GATE-57,
  T-PLAN-04; requirement EVAL-16).
- Source: ADR 0008 items 3 to 6 and consequence (c);
  planning/IMPLEMENTATION_PLAN.md Section 7 (Metrics, Reporting rules) and
  Section 11.5; the test-set
  specification as M9 kept it
  (`planning/evidence/m9-test-set-specification-sealed-20261205.md`),
  Sections 7.2, 10.1 (items A8 and A9), 13.3, 13.5, 13.6 and 13.9.

## Context

T-GATE-55 asks that the primary metric, the class groups and the interval
method be fixed in a decision record whose ledger event comes before the first
run record that holds a task of the held-out set, and that this record state
the infrastructure-failure rule of plan Section 7. T-EVAL-07 then checks that
every interval in the report names its method and that the method equals this
record's. Specification 13.9 lists the inputs of this record and says the
record governs over them. Plan Section 7 says the infrastructure-failure rule
holds for every evaluation run whose figures are reported, the M10 dress
rehearsal included, so the record is made now: after M9 is merged into the M11
branch (merge commit `37629434`, bringing `e059eaf4`) and before the dress
rehearsal, the campaign manifest and any run on the held-out set.

Three methods were open: the quantile method, the primary pooled interval and
the definition of tokens per session. The owner chose each (prompt record
2026-12-06T014310Z). The other items restate what the plan and the
specification already fix, so that the report has one record to cite.

The code that computes every figure is pure and already on this branch:
`evals/report/metrics.py`, `evals/report/tokens.py` and
`evals/report/plan_checks.py`. The report's table regeneration calls them.

## Decision

1. Primary metric: strict success. A task run is a strict success when the
   oracle verdict holds for every gold field. It is computed per configuration
   and per pass from the result rows (specification 13.6).
2. Configurations and class groups, fixed now (specification 13.3 and 10.1
   item A8):
   - FULL-T: the 120 tasks;
   - FULL-S: the 30 sequences (60 cases);
   - ABL-MEM: the 30 sequences;
   - BASE: the 120 tasks;
   - ABL-PLAN: classes C05, C09 and C10 (30 tasks), with the 19
     needs-revision tasks as the primary subset;
   - ABL-RAG: the five contract-language classes (50 tasks), with the 22
     multi-hop tasks as a reported subset;
   - ABL-HITL: class C11 (10 tasks), reported as the payments the approval
     step stopped;
   - ABL-A2A: classes C09 and C10 (20 tasks), with the 7 vendor-record tasks
     as the primary subset; not run on the sequences.
   These class groups do not change after the held-out set is opened.
3. Interval of each pass: strict success s of n tasks, with the Wilson score
   interval at 95 percent (z = 1.959964) on the number of tasks
   (`metrics.wilson_interval`, `metrics.strict_success_by_pass`).
4. The 3-of-3 share: the share of tasks that are a strict success in all three
   passes, with its Wilson interval on the number of tasks
   (`metrics.all_runs_share`). A task without three runs is listed, not
   counted.
5. The pooled rate over the three passes, with a task-clustered interval: the
   cluster-robust ratio estimator clustered by task at 95 percent
   (`metrics.clustered_rate`, method `cluster_robust`). The seeded cluster
   bootstrap (10000 resamples, seed 0, method `cluster_bootstrap`) is
   reported beside it as a sensitivity figure and labelled so. (Owner's
   choice.)
6. Per-class figures are counts with n (s of n per class and pass), never
   percentages (ADR 0008 consequence (c); `metrics.per_class_counts`).
7. Spread and single runs: every reported figure of the result of record is
   given per pass and with its spread across the three passes (minimum and
   maximum, `metrics.spread`). A figure from a single run (a rerun after a
   fix, round 2) is labelled a single run and draws no conclusion on its own.
8. Comparisons: the full system against the baseline and against each
   ablation is the difference in strict success on the same tasks in the same
   pass (`metrics.rate_difference`), given per pass with its spread. Each
   ablation or baseline figure names its mode. T-PLAN-04 and the ABL-PLAN
   subset count the 120 single-session tasks only (`plan_checks.t_plan_04`).
   Sequences are scored as specification 7.2 gives.
9. Latency quantile method: end-to-end latency per session, from intake to the
   final decision, summarized by the median and the 95th percentile with the
   nearest-rank quantile method (`metrics.quantile` and `metrics.summary`,
   method `nearest_rank`). FULL-T and FULL-S run at concurrency one, so
   latency is given per pass with its spread. If the campaign manifest fixes
   a higher concurrency for passes 2 and 3 (specification 13.5), the latency
   percentiles come from pass 1 only and the report states each pass's
   concurrency. FULL-S latency is labelled separately from FULL-T. (Owner's
   choice of method.)
10. Tokens and cost per session (T-GATE-57):
    - Sessions: FULL-T only, n = 360 (120 tasks, 3 passes); every exclusion
      is listed with its reason, and the run ids are given.
    - Attempts: every model-call attempt is counted, failed attempts
      included, because each one is billed.
    - Vendor agents: their tokens (counterparty) are not part of the desk's
      figure; they are reported as a line of their own.
    - Figures: list-price cost; mean, median and 95th percentile with the
      nearest-rank quantile method (`tokens.session_tokens` with
      `count_failed_attempts=True`, `include_vendor_agents=False` and
      `quantile_method="nearest_rank"`).
    - Other lines: FULL-S figures, if given, are labelled separately. Model
      charges billed outside the cloud account are their own cost item, and
      deployment cost per week is given as line items from the billing
      window (T-GATE-58), never spread over sessions.
    (Owner's choice.)
11. Secondary metrics of plan Section 7: per-field accuracy, citation
    precision and recall, plan revisions, retrieval rounds, A2A turns per
    case (specification 10.1 item A9), and the guardrail block rate on attacks
    and false-block rate on benign cases. They are descriptive and carry no
    interval:
    - shares are given as counts with n per pass (`metrics.proportion`);
    - per-case counts are summarized with the nearest-rank median and 95th
      percentile (`metrics.summary`);
    - each is given with its spread across passes, or labelled a single run;
    - each names the configuration and the runs it comes from.
12. The not-delivered rule (specification 13.6): a task that never reached
    the intake endpoint, because the harness failed before submission, is
    recorded as not delivered. It holds no run id, it is delivered once more
    in the same pass under a recorded resumption, and it counts as neither a
    success nor a failure before delivery.
13. The infrastructure-failure rule (plan Section 7, Reporting rules): a task
    run ended by an infrastructure failure counts as a failure of that task in
    its pass and is reported by failure kind (`metrics.failure_kinds`). Such
    failures include a rate limit after the bounded retries, a timeout and a
    provider error. A run that completes on the fallback route is scored on
    its outcome and counted as a fallback run. No run is repeated except under
    the fix rule of plan Section 11.5 (specification 13.8). This rule holds for
    every evaluation run whose figures are reported, the M10 dress rehearsal
    included.
14. Build and mode labels: results from a build other than the release
    candidate are flagged. A figure computed from a test double, an offline
    replay, an ablation or the baseline names that mode next to it. A figure
    for the full system rests only on live runs.

## Alternatives

- A linear (type 7) quantile for latency and tokens: it smooths between
  observations, but it can report a latency that no session had. Nearest rank
  reports an observed value. Either is acceptable when named; the owner chose
  nearest rank.
- The cluster bootstrap as the primary pooled interval: it makes no
  distributional assumption, but its result depends on a seed and a resample
  count. It is kept as the sensitivity figure.
- Counting only successful model calls for tokens: understates billed cost.
  Adding the vendor agents' tokens into the desk's figure: mixes the system
  under test with the counterparty. Both were offered to the owner and not
  chosen.
- Leaving the secondary metrics to the report: a method picked after the
  results are seen would look tuned, so they are fixed here as descriptive
  figures.

## Consequences

- Grading risk: a method fixed after the held-out set is opened would look
  tuned (specification P34). T-GATE-55 checks that this record's event comes
  before the campaign manifest's event and before the first run record of the
  held-out set; the campaign manifest names this record and its event. A
  report interval whose method differs from this record fails T-EVAL-07.
- Technical risk: the report must compute every figure with the functions
  named here. A change of method needs a new decision record before the
  figure is computed. After the held-out set is opened, such a change is
  reported as a deviation next to the figure. The row adapters of
  `scripts/failure_modes.py` and `scripts/analysis_plan_gate.py` still need to
  match the runner's real row schema once M10 supplies the result-write path;
  that changes no method named here.
