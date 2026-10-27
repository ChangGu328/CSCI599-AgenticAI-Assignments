# M4 Development Query Sets

These files are **development sets** for the M4 live check
(`python -m src.graph.live_check`, T-ORCH-07). Each version's pass criteria were
written before the live run that uses it and are kept with the queries, outside
production routing. Earlier versions and their results stay unchanged.

| File | Used by | Result |
| --- | --- | --- |
| `dev_live_queries.json` (v1) | live run at `648f8b3` | 7 of 8 queries passed; the multi-agent query failed (`m4-live-20261027T021252Z.json`) |
| `dev_live_queries_v2.json` | live run at `2ad760f` | stricter criteria (ADR 0026, review finding R8); every check passed except one scorer rule for the license-excluded query (`m4-live-20261027T030320Z.json`) |
| `dev_live_queries_v3.json` | four live runs: the full run at `fc91ec9` (`m4-live-20261027T031628Z.json`; `passed: false`, because the spend pre-check skipped the greeting); the greeting-only run at `404fdc9` (`m4-live-greeting-20261027T032732Z.json`; passed), combined with the first in `m4-live-verdict-20261027.json` (passed, later superseded); the full run at `4035e3f` (`m4-live-20261027T052455Z.json`; failed one criterion, Tavily HTTP 429 in web-research); and the full run at `ed6bc15` after the ADR 0030 429 retry (`m4-live-20261027T054021Z.json`; passed every criterion, M4's live evidence) | v2 with one rule changed: a required tool counts if it finished without error, and the license query must produce the metadata-only notice (ADR 0027) |

**Reuse rule:** held-out suites (TEST_PLAN Section 11) and M9's frozen sets are
authored independently and must not reuse these queries or criteria.

The files are frozen once evidence cites them by SHA-256. A change means a new
file with a new name.
