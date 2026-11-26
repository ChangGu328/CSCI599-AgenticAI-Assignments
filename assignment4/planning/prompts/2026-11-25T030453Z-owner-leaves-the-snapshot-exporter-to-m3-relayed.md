# The Owner Leaves the Oracle Snapshot Exporter to M3 (Relayed)

- Captured at (UTC): 2026-11-25T03:04:53Z
- Source: project owner, in the conversation of the M2 session; relayed to
  this session by that session's agent in a message between sessions. This
  session did not see the owner's answer itself.
- Capture mode: relayed translation. The M2 session wrote the question and the
  two button labels in Chinese; the English below is the M2 session's
  translation, which this session could not check against the original.
- Capture note: by the relay, the owner's answer arrived in the M2 session
  shortly before 2026-11-25T02:57:24Z, by that session's clock; its exact
  arrival time was not captured. The M2 session asked this session to record
  it, since it reverses one item of ADR 0051, which is recorded and cannot
  change.
- Milestone: M3 (the harness, checks T-EVAL-01 and T-EVAL-14; the oracles of
  M2 read its output, check T-EVAL-05).
- Authority: the owner's decision, as relayed.
- Working branch: `a4/m3-walking-skeleton`, with `origin/main` at `f44686f`
  merged into it.

## Translated request

The M2 session's question to the owner, as relayed: "Build the oracle
snapshot exporter (export.py) on a new M2 branch?" The buttons were "Yes,
build it here" and "Leave it to M3". By the relay, the M2 session's message
of that turn explained that ADR 0051 assigns `evals/oracles/export.py` to M2,
that it was never built, and that M2's own `evals/oracles/__init__.py`
docstring says it comes "added with the M3 harness".

The owner's answer, as relayed: "Leave it to M3"

## Agent interpretation

Explicit in the owner's answer, as relayed:

- M3, not M2, writes `evals/oracles/export.py`.

Agent reading, not the owner's words:

- The exporter reads the runtime tables as the role `eval_ro` and writes the
  snapshot format `a4-snapshot/1` that `evals/oracles/base.py` parses, with
  psycopg as its only library beyond the standard library, which the oracle
  self-test (`evals/oracles/selftest.py`) already allows for that one file.
- Item 2(b) of ADR 0051 changes accordingly; a new decision record states the
  change, because the recorded ADR 0051 cannot change.
- M3's harness imports the exporter; it is built with the harness, on the
  merged schema.

Not granted by the answer: a push, a pull request, a merge, a cloud resource
or a paid call.
