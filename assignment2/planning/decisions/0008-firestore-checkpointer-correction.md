# ADR 0008: Correction and Reopened Choice for the Firestore Checkpointer

- Captured at (UTC): 2026-10-25T10:51:58.104664+00:00
- Status: proposed. It corrects a factual error in ADR 0007 item 6 and reopens
  that choice for the owner.
- Settled by [ADR 0009](0009-own-async-firestore-saver.md): the owner chose option B.
- Relevant milestone: M1 (durable-state option), M6 (DEP-05, T-STATE-01).
- Source: [owner question](../prompts/2026-10-25T105158Z-question-firestore-checkpointer.md).
- Evidence: `../evidence/firestore-checkpointer-review-20261025.json`.
- Supersedes: ADR 0007 item 6 only. The other ADR 0007 items stand.

## Correction

ADR 0007 rejected the community package `langgraph-checkpoint-firestore` partly
because "its package metadata declares no license". That was wrong. The agent
read only the empty `license` and `license_expression` fields. The package
declares MIT through its PyPI classifier and ships a LICENSE file in both the
wheel and the source archive.

ADR 0007 also called using the package an "integrity risk". That overstated it.
Handout Section 6 allows frameworks and libraries as dependencies. Depending on
an MIT library is not an academic-integrity problem, as long as it is declared
and documented. The supply-chain point (one maintainer, a small project) remains
true.

## Options

| Option | Work | Main risk | Grading view |
| --- | --- | --- | --- |
| A. Use `langgraph-checkpoint-firestore==0.4.0`, pinned with hashes | Small: configure and document | Behavior unverified; small single-maintainer project | Full credit if verified and documented (DEP-05 grades behavior and documentation) |
| B. Write our own saver on the official async Firestore client | About 250-350 lines plus tests | Our own bugs | Same, if verified and documented |

Either option must pass the same gate:

- the official `langgraph-checkpoint-conformance` suite, against the Firestore
  emulator and then a real database;
- the live test that a conversation survives instance replacement (T-LIVE-07).

## Recommendation

Run the conformance suite against option A on the emulator first.

- If every base capability passes, adopt A. It is less new code, and the
  remaining supply-chain risk is limited by the exact pin, the hash, the code
  review in the evidence file, and the dependency audit.
- If it fails, build B.

The owner decides.
