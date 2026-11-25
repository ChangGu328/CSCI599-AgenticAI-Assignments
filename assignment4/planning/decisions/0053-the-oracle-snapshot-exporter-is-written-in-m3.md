# ADR 0053: The Oracle Snapshot Exporter Is Written in M3

- Captured at (UTC): 2026-11-25T03:05:05Z
- Status: accepted. The owner's decision, relayed by the M2 session (prompt
  record 2026-11-25T03:04:53Z); the way it is carried out is the agent's
  proposal under the owner's instruction to carry M3 to its acceptance. It
  changes item 2(b) of ADR 0051 and nothing else in it.
- Milestone: M3 (the harness, checks T-EVAL-01 and T-EVAL-14); M2's oracles
  read the exporter's output (check T-EVAL-05).
- Source: [owner's answer, relayed](../prompts/2026-11-25T030453Z-owner-leaves-the-snapshot-exporter-to-m3-relayed.md);
  ADR 0051, item 2(b); ADR 0042 (the oracles and the snapshot format);
  `evals/oracles/__init__.py` and `evals/oracles/selftest.py`.

## Context

ADR 0051, item 2(b), assigned `evals/oracles/export.py`, the exporter of the
database state to the snapshot format `a4-snapshot/1`, to M2, with M3's
harness importing it and stubbing it until M2 merged. M2 merged without it
(pull request 75); M2's own package docstring says the exporter comes "added
with the M3 harness". Asked by the M2 session whether M2 should build it on a
new branch, the owner answered "Leave it to M3".

## Decision

1. M3 writes `evals/oracles/export.py`, with the harness, on the merged
   schema. ADR 0051, item 2(b), is changed to this; its other items stand.
2. The exporter connects as the role `eval_ro`, reads the runtime tables that
   the oracles judge (`cases.cases`, `cases.case_exceptions`,
   `cases.citations`, `cases.approval_requests`, `approvals.decisions`,
   `erp.payments` and the rows of `erp.vendor_bank_accounts` that a gate
   decision inserted or retired), replaces surrogate keys by natural keys,
   leaves out surrogate ids and timestamps, and writes a snapshot that
   `evals/oracles/base.py` parses (agent proposal, following ADR 0042 and the
   field lists M2 committed).
3. Its only library beyond the standard library is psycopg, which the oracle
   self-test allows for that one file; the self-test scans it like every
   other oracle module.
4. It is tested on the M2 database fixtures against the oracles' own parser
   before the harness uses it.

## Alternatives

- M2 builds it on a branch of its own: the alternative the owner did not
  choose.
- The harness builds snapshots without the exporter: two readers of one
  format, which the oracles' parser would have to reconcile.

## Consequences

- Grading risk: none directly; the exporter decides whether the harness's
  strict-success figures are read from the database state the oracles
  expect, which T-EVAL-01 and T-EVAL-14 need.
- Technical risk: low to medium. The format and the table list are fixed by
  M2's committed code; a field that the exporter fills wrongly makes a
  correct run fail its oracle, which the test of item 4 catches before any
  evaluation run.
