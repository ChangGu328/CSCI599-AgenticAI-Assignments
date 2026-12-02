# ADR 0065: The Guard Also Covers the Vendor Contact and the Approval Request

- Captured at (UTC): 2026-12-02T01:01:23Z
- Status: accepted. Agent decision under the same task and owner instructions
  as ADR 0064 (prompt records 2026-12-01T20:42:31Z and 2026-12-01T23:58:47Z).
  No push, pull request or merge is granted by it.
- Milestone: M4, with M7 and M8 (checks T-PLAN-01, T-PLAN-11, T-HITL-13).
- Source: the seam audit of M8 on `dc361d2d` (two findings, each confirmed by
  an independent check of that session), and ADR 0064.

## Context

ADR 0064 guards the nodes that read what the steps of a plan established. M8's
audit found two more that read it:

1. approval_request. With M8, the request also proposes what to remember, from
   the vendor factors that the assessment used. A segment that ends after
   decide's checkpoint and before the request is written continues at
   approval_request with no assessment, so the memory proposal and the packet
   differ from an uninterrupted run, and a confirmed vendor factor is never
   written. The test of ADR 0064 accepted no assessment there.
2. vendor_contact_and_wait. M7 asks the vendor about the lines that the terms
   and the order leave open, and it checks the reply against those lines. A
   segment that continues inside the node has neither, so it can ask about
   other lines and refuse a correct reply.

## Decision

1. approval_request runs inside the guard as decide does: when the steps did not
   run in this segment they are established again first. A change or a failure
   parks the case, and the new edge from approval_request to finalize keeps the
   interrupt from running without a request. The test asserts that the
   assessment at the request equals the uninterrupted run's at each boundary
   from the last read of terms to the request.
2. vendor_contact_and_wait runs inside the guard too, for the steps before the
   dispute step, which only establishes memory: the outcomes stay as the steps
   observed them, and a change during the wait is left to the check after the
   reply, which observes those steps again and records the world-change
   mismatch of T-PLAN-11. The vendor is never asked again by the guard. The test
   asserts that each contact sees the work of an uninterrupted run.
3. Each new guard has a test that fails when the guard is removed.

## Alternatives

- Take the asked lines from the stored opening once a round exists (M8's second
  option): it would cover the reply only, not an opening sent from a segment
  that lost the terms, and it belongs to M7's code.
- Accept no assessment at the request and let M8 propose nothing: rejected, a
  continued segment would lose a fact that an uninterrupted one keeps.

## Consequences

- A continued vendor contact observes its steps twice, once before the contact
  and once in the check after the reply; the recheck events of the first have
  the schema of ADR 0064 and do not count for T-PLAN-11.
- Grading risk: low; the packet and the memory row of a continued case are the
  ones of an uninterrupted run.
- Technical risk: the vendor contact is the M3 stub in the tests; a boundary
  inside a real A2A round is still not measured (ADR 0064, limits).
- M8 is not merged: its proposer is not in these tests, which assert the
  assessment it reads.
