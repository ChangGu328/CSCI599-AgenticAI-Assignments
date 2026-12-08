"""The metric library of the evaluation report (plan Section 7; checks T-EVAL-02, T-GATE-55 and T-GATE-57).

Modules:

- ``metrics``: proportions with the Wilson interval, the task-clustered interval of a rate pooled over passes, the
  share of tasks that succeed in every pass, quantiles with the method named, summaries, the spread of a figure
  across passes, per-class counts and the failure kinds of a pass.
- ``tokens``: tokens and list-price cost per session (one invoice case) from exported model-call records, with the
  choices the analysis plan fixes (attempts counted, vendor-agent calls, the quantile method) passed as parameters
  and named in the result.
- ``plan_checks``: the T-PLAN-04 judgment of a pass and of the pair with the no-replan ablation, applying T-PLAN-03's
  rule of one run, which it imports read-only from ``deploy.m4_checks``.

Every function is pure: it reads the rows it is given and returns plain data. No module here imports a service
package under src/ (``plan_checks`` imports ``deploy.m4_checks``, which reaches none), calls a model, opens the
network or a database, or writes a file, so the table regeneration command and the judges of M10 and M11 compute
every figure the same way. Standard library only, apart from that one import.
"""
