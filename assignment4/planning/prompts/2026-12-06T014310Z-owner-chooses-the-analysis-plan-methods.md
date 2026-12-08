# The Owner Chooses the Quantile Method, the Pooled Interval and the Token Definition of the Analysis Plan

- Captured at (UTC): 2026-12-06T01:43:10Z
- Source: project owner, answers to a structured three-question dialog in the
  M11 session, given a few seconds before this capture.
- Capture mode: the owner's selections among options that the agent wrote in
  English; the chosen option labels are quoted, and the option texts are
  summarized. No translation was needed.
- Milestone: M11 (preparation while M9 is open as a pull request); checks
  T-GATE-55, T-EVAL-07 and T-GATE-57; requirement EVAL-16.
- Authority: explicit owner choices; the reading below is the agent's
  interpretation.
- Working branch: `a4/m11-sealed-evaluation`, cut from `origin/main` at
  `619a06b0`, with the M10 records-only commit `c0dd1866` merged; M9 is not
  merged into it yet.

## Translated request

The dialog was in English. Each question stated the grading and the technical
risk and the agent's recommendation; the owner chose the recommendation each
time.

1. The quantile method for latency and for tokens per session. The owner chose
   "Nearest rank (Recommended)": the median and the 95th percentile are values
   that some session actually had. The other option was the linear method
   (type 7), which interpolates between observations. The question stated that
   the method must be fixed before unsealing and named on every figure
   (T-EVAL-07), and that a later change needs a new decision and reads as
   tuning.
2. The primary task-clustered interval of the strict-success rate pooled over
   the three passes. The owner chose "Cluster-robust (Recommended)": the
   cluster-robust ratio estimator clustered by task is primary, and the seeded
   cluster bootstrap (10000 resamples, seed 0) is shown beside it as a labelled
   sensitivity figure. The other option made the bootstrap primary. The
   question stated that ADR 0008 and T-EVAL-07 require a task-clustered
   interval with its method named, and that the bootstrap depends on a seed and
   a resample count.
3. The definition of tokens and cost per session (T-GATE-57). The owner chose
   "Billed view (Recommended)": FULL-T sessions only (n = 360); every
   model-call attempt is counted, failed attempts included, because each is
   billed; the vendor agents' (counterparty) tokens are reported as their own
   line, not in the desk's figure. The other options counted successful calls
   only, or added the vendor agents' tokens into the per-session figure. The
   question stated that an understated cost would be challenged against billed
   spend.

## Agent interpretation

- These choices enter the analysis-plan decision record of M11 (decision
  number block 0181 to 0210), written from the M11 session's draft, which
  already proposes exactly these three choices together with the other inputs
  of the test-set specification, Section 13.9. The record is written only after
  M9 is merged into the M11 branch and before any sealed run, ideally before
  the M10 dress rehearsal; its ledger event must precede the campaign
  manifest's event (T-GATE-55).
- The figures are computed by `evals/report/metrics.py` (`quantile` with
  method `nearest_rank`; `clustered_rate` with method `cluster_robust`, and
  `cluster_bootstrap` with 10000 resamples and seed 0 as the sensitivity
  figure) and `evals/report/tokens.py` (`session_tokens` with
  `count_failed_attempts=True` and `include_vendor_agents=False`).
- Not granted by these answers: a push, a pull request, a merge, a cloud
  action, a paid call, Docker, a download, a lock change, a milestone event, and
  writing the decision record before M9 is merged.
