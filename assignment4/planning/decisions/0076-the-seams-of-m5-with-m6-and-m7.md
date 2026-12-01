# ADR 0076: The Seams of M5 with M6 and M7

- Captured at (UTC): 2026-12-01T22:09:10Z
- Status: accepted. Agent decisions under the owner's approval to stack M7 and
  push (prompt record 2026-12-01T20:50:52Z), which names the same steps.
- Milestone: M5, on M4, M6 and M7 of main; T-RAG-01, T-HITL-13, T-A2A-11,
  T-PLAN-14.
- Source: ADR 0075, ADR 0084, ADR 0090, ADR 0066; the merges b7bf701a and
  9e905218; two audits of the merged trees by model agents, each finding judged
  by a second agent (`planning/evidence/m5-seam-audit-20261201.json`) and one Compose smoke
  (`planning/evidence/m5-seam-compose-smoke-20261201.json`).

## Context

M5 was accepted and tested against M4's main before M6 and M7 entered. A first
run of the stack showed that every case with retrieval parked. The CI of the
earlier head `df2153f3` was green with that gap, since it held no M6.

## Decision

1. M6 runs the case graph with durability `sync` (ADR 0084), a setting that a
   nested run of the graph takes over. The loop's graph has no checkpointer and
   the library then waits for a checkpoint that it never wrote. `drive` states
   its own durability, `async`, which is what it ran with before M6. The graph
   tests of M5 now run as desk does; without the line 46 of 47 fail. The library
   prints one warning per process that durability has no effect there.
2. The per-case tool budget counts desk's own tool requests only. Gate's page
   views and decisions, the interrupt and the A2A frames are traced as tool calls
   too, and a controller who opened the packet often spent the case's 40 calls;
   with the loop's calls the third request for more evidence that the revision
   budget allows parked the case. The limit of 40 itself is unchanged. A case
   with a full loop in each of four segments can still reach it: dev-023 uses 42.
3. Two names changed (`Workspace.read_sections`, the embedder's run) so that
   M7's static check, which follows functions by name, does not join M5's tools to
   the A2A send path. No tool reaches it; the check itself is unchanged, and its
   expectation now lists M5's four tools.
4. The doubles of M6 and M7 that answer the clause reader also answer the chooser.
5. The development-run check does not count the A2A frames that the tick records on an
   open vendor round (M7): a tick belongs to no case run. Every other tool call still has
   to carry the run id.

## Alternatives

- Set the nested durability through the library's private config key, which
  prints no warning: the key is not part of the public interface.
- Raise the tool budget: it is a bound of the safety design, so the owner
  decides it; the count was wrong before the limit is.

## Consequences

- Grading risk: low. M5's acceptance figures are of the pre-merge build; M9
  repeats the cross-feature checks on this build (T-GATE-97), M11 the paid runs.
- Technical risk: medium. Known limits, none of them paying a wrong amount:
  - one request for evidence on a plan that reads the terms before it loads a
    closed order can cost two revisions, and a case that has none left parks (M5
    alone had it);
  - the citation page lists the rounds of every proposal of a case in one table;
  - a process that ends after verify and before decide proposes a hold of 0
    that waits for approval (dev-022, dev-044), where ADR 0075 named only the
    parks with budget_exhausted after the last fetch-terms step; an order closed
    between the death and the tick gives no world_change mismatch. Both were
    measured on `f6000e53` by the session that works on that defect; PR 83 does
    not change them, and the owner decides which mechanism stays;
  - desk held 437 MiB in the Compose smoke after the embedder was loaded
    (ADR 0073 item 11 is open).
