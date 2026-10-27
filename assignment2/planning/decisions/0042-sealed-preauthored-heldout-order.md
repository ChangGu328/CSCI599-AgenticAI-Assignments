# ADR 0042: Held-Out Suites Are Pre-Authored and Sealed Before the Freeze

- Captured at (UTC): 2026-10-27T22:30:24.663017+00:00
- Status: accepted by explicit owner decision (21:37:53Z, decision 3), relayed by
  the coordinating session, which asked for this ADR in this session's range.
- Relevant milestones: M6 (T-LIVE-03 local), M8 (T-LIVE-03 live). Requirements
  DEP-01, DEP-06.
- Source: [owner decisions](../prompts/2026-10-27T222711Z-m6-page-split-sealed-heldout-and-p1-p12.md);
  [coordinator notice and hash commitments](../prompts/2026-10-27T222734Z-firestore-ready-and-heldout-sealed.md).
- Snapshots: `m6-test-plan-before-adr0042-20261027.md` and
  `m6-test-plan-after-adr0042-20261027.md`.

## Context

TEST_PLAN Section 11 had the freeze first and the independent authoring second. The
owner chose "pre-author and seal": two fresh agents that have seen only the README
and the handout write the M6 (local) and M8 (live) suites now, and the coordinator
holds them sealed until the implementing session freezes.

## Decision

- Section 11 now reads: (1) author the suites independently before the freeze and
  keep them sealed from the implementing session, which commits their SHA-256
  commitments before freezing; (2) freeze the hashes of the sources, dependencies,
  prompts, router rules, and the evaluator, including how content criteria are
  judged; (3) after the freeze record is committed, hand the suite over, check its
  SHA-256 against the commitment, commit it, and run it once. Steps 4 and 5 are
  unchanged.
- The commitments are in `planning/evidence/m6-heldout-hash-commitments-20261027.json`
  (suite A for M6, suite B for M8, and their isolation records).
- The implementing session builds its evaluator against the coordinator's schema
  without seeing a suite, and must not read the sealed folder.

## Alternatives considered

- Author after the freeze (the previous order). Not chosen by the owner; it
  delays the run, and sealing already prevents tuning against the suite.

## Consequences

- Sealing, not timing, is what keeps the suite independent: the implementing
  session must never see suite content before its freeze, and suite B is never
  handed to it.
- If a held-out failure leads to a fix, that suite becomes regression evidence and
  a fresh, independently authored suite is needed (Section 11 step 4, unchanged).
