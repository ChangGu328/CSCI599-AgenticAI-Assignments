# ADR 0064: A Continued Plan Establishes Its Completed Steps Again

- Captured at (UTC): 2026-12-02T00:44:38Z
- Drafted at (UTC): 2026-12-01T20:54:42Z, on main at `7332be91`; revised on `ef9ef28a`.
- Status: accepted. The owner chose item 9 (prompt record
  2026-12-01T23:58:47Z); the rest is an agent
  decision under the task that the M6 session gave (prompt record
  2026-12-01T20:42:31Z) and the owner's instruction to advance the feature
  milestones M4 to M8 (prompt record 2026-11-26T07:33:02Z). No push, pull
  request or merge is granted by it.
- Milestone: M4, after its acceptance (checks T-PLAN-01, T-PLAN-08, T-PLAN-11,
  T-PLAN-14), and M6 (T-HITL-13).
- Source: the known limit that ADR 0090 left open, found by the audit of the
  merge of M4 and M6, the known limits that ADR 0076 names, and the code of main
  at `7332be91` and, with M5 and M7, at `ef9ef28a`.

## Context

The checkpoint of a case holds its plan, the observations of its steps and the
next step. What the steps established (the governing terms and their gaps, the
order, the read proofs, the reason to park) is in the memory of the process
that runs the segment. A segment that ended between two nodes left a thread
whose completed steps count as done and whose results are gone, and the tick or
a re-sent resume continued it.

Ending the segment at every boundary between two nodes showed more than the
three reported cases (test double model, PostgreSQL, development world). On
the code before the fix, at a plan with two reads of terms (dev-022), a death
before seven of the nodes made the case propose 712595 cents in full instead of
711483 in part; a death before either of the two nodes after the last read of
terms parked it as budget_exhausted; a death before decide made it propose a
hold of nothing. dev-044 behaved the same with 271728 instead of 263576.
dev-064, whose first order is not found, proposed 1532223 cents in full
instead of a hold after a death before six of the nodes, and parked after two
others. dev-001, whose plan asks the vendor, parked as budget_exhausted at two boundaries
after its question.

M5 (ADR 0075, item 5) then let a fetch-terms step read the terms of earlier
steps again and observe their order again, so that no death raised the payment
any more. On main with M5 and M7 (`ef9ef28a`), a probe that ends the segment
before and after every node from the first dispatch to the approval request,
on dev-022, dev-044, dev-064 and dev-001 (its vendor the M3 stub), still gave
another result than an uninterrupted run at 20 of 120 boundaries: 16 parked as
budget_exhausted after the last reading, and 4 proposed a hold of nothing at
decide, which gate cannot pay and which an approval ends as held. An order that
was closed meanwhile gave a hold of nothing at three of five points, where an
uninterrupted run parks.

## Decision

1. The nodes dispatch, retrieval, check, replan, verify and decide run inside a
   guard (`desk.planning.continuation`) that knows which steps of the plan ran
   in this segment. The guard does nothing while one segment runs the plan, and
   nothing for a dispatcher that cannot observe a step again.
2. Before a node that reads what the steps established, every completed step is
   observed again, in order, when one of them did not run here. It reuses M4's
   recheck: ledger steps through the read-only dispatcher, terms from the
   receipt of their own read with the sources as they are now, a vendor's reply
   from its receipt. No model, clause reader or vendor is called.
3. Each step must give what it gave when it ran, also a step that a revision
   accepted as observed. Something else is a world-change mismatch (detected by
   recheck), and the plan is revised from it. This differs from the recheck
   after a vendor wait, which compares with the step's expectations.
4. A step that ran and was not checked runs again: nothing of it was accepted.
   A vendor question is never put again.
5. At replan the failed ledger step is observed again, since the diagnosis
   rests on it, and a mismatch of the verify node verifies again first, which
   restores the reason to park and the ban on accepting what it saw. A
   controller's request for evidence runs the whole plan again (ADR 0090) and
   establishes nothing.
6. At decide the case is verified again after its steps were established. When
   that fails, or something changed, the case parks, since decide leads to the
   approval request only; the edge from decide to finalize is new.
7. When the steps cannot be established again (no receipt, a broken lineage, a
   failed read) the case parks as dependency_unavailable, which the tick starts
   again from its facts with new reads; a budget, the tool policy or the trace
   keeps its own reason. Nothing is proposed from a part of the plan.
8. The recheck events have a schema of their own,
   `m4-continuation-recheck/1`, in the existing data field, so the counts of
   T-PLAN-11 do not change. No shared type, state schema, trace schema or
   database object changes. ADR 0083, 0084, 0086 and 0090 stay in force.
9. The guard is the one mechanism (owner, in this session). This record
   replaces the first half of item 5 of ADR 0075 (M5, accepted), which ADR 0075
   itself does not say: `AgentRetriever._rebuild`, which read the terms of
   earlier steps again with the model and observed their order again, is
   removed. With the guard it never finds anything to do, and the probe gave the
   same 120 results and the same model calls with and without it. The second
   half, that verify refuses a decision while a fetch-terms step has no standing
   reading, stays. The test of the removed function is replaced by one that, on
   a dispatcher with the receipts of the earlier process, shows that the terms
   of the earlier step stand again before the next step runs, without a reader
   call, and by one that parks without a receipt.
10. The assessment that the approval request reads, from which M8 takes the
    vendor factors a payment used, is the one of the whole plan or none: decide
    establishes every step again before it proposes. A test asserts it at each
    boundary from the last read of terms to the approval request.
11. It closes the three known limits that ADR 0076 records for a process that
    ends between two steps: the hold of nothing that waits for approval, the
    park as budget_exhausted after the last read of terms, and an order closed
    between the death and the tick without a world-change mismatch.

## Alternatives

- Keep the terms in the checkpoint: rejected, the state schema is fixed and the
  state holds closed types only; a stored term would also be used without
  reading its section again.
- Start every continued case again from its facts: rejected, it repeats model
  calls and vendor questions after each crash and drops the revisions.
- Keep M5's rebuild beside the guard: rejected by the owner, it would be code
  that never runs. Keep it alone and add the missing boundaries: it reads terms
  again with the model, and decide, the state after the last reading and a
  world that changed would each need their own code; none was written.
- Park every continued plan: rejected, an instance that goes away is ordinary
  on Cloud Run and the case would wait for a person each time.
- Let the planner revise from the first missing read: rejected, that is what
  spent all three revisions.

## Consequences

- A continuation costs one read-only tool call per completed ledger step. They
  count in the case's tool budget, so a case whose segments keep dying parks.
- A death between a retrieval and its check costs one more clause reader call.
- Grading risk: without the fix an instance that goes away mid-plan can raise
  the proposed payment, or lose a hold, and the packet shows no sign of it.
  With it a reader of the trace sees which steps were established again.
- Technical risk: M8 is not merged and changes what a step can use. A result that
  it keeps in CaseWork and that the recheck of its step does not restore is
  lost again; the boundary tests must run on each merge with a case of theirs.
- Limits of the comparison: on `7332be91` an earlier, smaller form of the tests
  ran, not the probe, so that main and `ef9ef28a` are compared on different
  sets; the vendor contact of dev-001 was the M3 stub, so no boundary inside a
  real A2A wait of M7 was measured on this build; and the probe covers four
  development tasks and one change of the world.
- The guard also runs in the rules-only wiring, whose stubs can observe a step
  again, so the crash drill of M6 exercises it with no model. The agent's own
  steps are covered in process on PostgreSQL with a test double model
  (`tests/test_app_m4_continuation.py`). No live run of a killed agent segment
  was made.
- The test-only no-replan wiring names a case that the guard stopped with its
  own park reason, as it does for every mismatch.
- The boundary tests keep their plain database sessions between blocks (a labelled
  test double of a pool), so that they do not use up the host's ports.
