# ADR 0031: Coordination of M1 and M2, Which Run in Parallel

- Captured at (UTC): 2026-11-20T22:18:30Z
- Status: accepted. Agent decision, agreed between the session that works on
  M1 and the session that works on M2, each under the owner's instruction to
  start its milestone; the owner may change it.
- Milestone: M1 and M2.
- Source: [owner's message](../prompts/2026-11-20T220842Z-owner-starts-m1.md);
  ADR 0028 (M1 and M2 in parallel); plan Section 11.3.

## Context

M1 and M2 run in parallel (ADR 0028), on the branches `a4/m1-risk-spikes` and
`a4/m2-world-and-oracles`, both from `origin/main` at `02051e5`, in separate
working copies. They share the numbering of decision records, the lock file,
the workflow file at the repository root and several planning files.

## Decision

1. Decision numbers: M1 uses 0031 to 0040 and M2 uses 0041 to 0050. Either side
   agrees a further range with the other before using it.
2. One lock-file change, made on the M1 branch: the dependency groups dev, spike
   and world (reportlab 5.1.0, pdfplumber 0.11.10 and psycopg with the binary
   extra at the pin of the spike group, for M2's world, invoice files and
   database tests), with a license check of every package. It is proposed to
   the owner as a small pull request of its own that merges first (plan Section
   11.3), so M2 needs no lock change.
3. One root change for continuous integration, drafted on the M1 side: the
   workflow uses the locked environment, and a PostgreSQL service container
   (`pgvector/pgvector:pg17` pinned by digest, trust authentication on a
   job-private database) serves M2's database tests through
   `A4_TEST_DATABASE_URL` and `A4_REQUIRE_DATABASE=1` in both unittest steps. It
   merges only when the tests on main are ready for the service. The owner
   approves it as a root change.
4. Shared files: the branch that merges second merges `origin/main` into itself
   (no rebase), regenerates `planning/STATUS.md`, keeps both sides' rows in the
   decision index, and combines the current-stage lines so that they state both
   milestones.
5. Local PostgreSQL: separate containers from the same pinned image,
   `csci599-a4-m1-pg` on 127.0.0.1:55431 for M1 and `csci599-a4-m2-pg` on
   127.0.0.1:55432 for M2; neither session touches the other's container.
6. The three record commits made after M0 ride on the M1 branch only.

## Alternatives

- A lock change on each branch: the second must wait for the first and merge
  after it, with more churn in one file.
- Two root pull requests: two approvals and a conflict in one workflow file.
- One shared local database container: the tests of the two milestones would
  interfere.

## Consequences

- Grading risk: none directly.
- Technical risk: M2's packages arrive only when M1's lock pull request merges;
  until then M2 keeps standard-library code. The continuous-integration change
  that requires a database must not reach main before the tests on main are
  ready for it.
