"""The evaluation harness (M3; plan Section 7; ADR 0054, item 6).

The harness drives the running services over HTTP only: it uploads each task's invoice through desk's
intake, the scripted controller decides every approval from the rendered gate form alone, and the tick
driver runs the ticks. It writes nothing to the database. The snapshot of each task is exported by
evals/oracles/export.py as eval_ro and scored by M2's oracles, which alone read gold.

Modules: ``web`` (the signed-in HTTP sessions), ``controller`` (the scripted controller, which imports
no generator, gold or oracle module), ``run`` (one run over a task set, writing the result file),
``attacks`` (the round-1 attack runs of checks T-ADV-01 and T-ADV-02 through the real interfaces, each
classified by the T-ADV-19 classifier, with a spend log and a cap).
"""
