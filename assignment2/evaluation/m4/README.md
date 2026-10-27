# M4 Development Query Sets

These files are **development sets** for the M4 live check
(`python -m src.graph.live_check`, T-ORCH-07). Each version's pass criteria were
written before the live run that uses it and are kept with the queries, outside
production routing. Earlier versions and their results stay unchanged.

| File | Used by | Result |
| --- | --- | --- |
| `dev_live_queries.json` (v1) | live run at `648f8b3` | 7 of 8 queries passed; the multi-agent query failed (`m4-live-20261027T021252Z.json`) |
| `dev_live_queries_v2.json` | live run at `2ad760f` | stricter criteria (ADR 0026, review finding R8); every check passed except one scorer rule for the license-excluded query (`m4-live-20261027T030320Z.json`) |
| `dev_live_queries_v3.json` | the full live run at `fc91ec9` (greeting skipped by the spend guard), the greeting-only run at `404fdc9`, and the replacement full run on the final M4 head (ADR 0029) | v2 with one rule changed: a required tool counts if it finished without error, and the license query must produce the metadata-only notice (ADR 0027) |

**Reuse rule:** held-out suites (TEST_PLAN Section 11) and M9's frozen sets are
authored independently and must not reuse these queries or criteria.

The files are frozen once evidence cites them by SHA-256. A change means a new
file with a new name.
