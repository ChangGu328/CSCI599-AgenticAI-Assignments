"""The six strict-success oracles, their registry, strict success and their transcripts.

Check served: T-EVAL-05 (every oracle of the registry scores its stored passing
transcript pass and its failing transcript fail, an oracle without both fails,
and no oracle module imports a model client) and the strict-success rule of
ADR 0008, item 3. The comparison rules are those of the M2 build contract,
Section 8.

Modules:

- ``base``: the verdict type, typed readers and the rules all oracles share.
- ``decision``, ``payable``, ``exceptions``, ``route``, ``clauses``,
  ``ledger_rows``: one oracle per strict-success gold field.
- ``registry``: the oracles in their fixed order; ``strict``: strict success.
- ``transcripts``: builds the synthetic passing and failing transcript of each
  oracle from one gold file (a labelled test double, never live evidence).
- ``selftest``: scores the stored transcripts, scans the imports and writes
  JUnit XML and a JSON summary.

Standard library only. No module here imports a model client, a network or
database library, a generator module or service code. The PostgreSQL
exporter of the state snapshot (``export.py``, added with the M3 harness) is
the one exception, and only for psycopg; the self-test's import scan checks
it like every other module.
"""
