# M4 Development Query Set

`dev_live_queries.json` is a **development set** for the M4 live check
(`python -m src.graph.live_check`, T-ORCH-07). Its pass criteria were written
before the first live run and are kept with the queries, outside production
routing.

**Reuse rule:** held-out suites (TEST_PLAN Section 11) and M9's frozen sets are
authored independently and must not reuse these queries or criteria.

The file is frozen once evidence cites it by SHA-256. A change means a new file
with a new name.
