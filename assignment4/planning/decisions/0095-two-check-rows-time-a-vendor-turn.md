# ADR 0095: Two Check Rows Time a Vendor Turn

- Captured at (UTC): 2026-11-30T21:58:11Z
- Status: accepted. The owner's decision (prompt record 2026-11-26T08:52:09Z,
  decision 6), which named T-A2A-16 and the Cloud Run timing at M10; the second
  row's number and both rows' wording are the agent's.
- Milestone: M7 (T-A2A-16) and M10 (T-A2A-17).
- Source: [owner's decision](../prompts/2026-11-26T085209Z-owner-approves-the-six-m7-decisions.md);
  ADR 0038 (no check row measures a vendor turn, M7 is to add one); ADR 0057
  (the 240 s segment deadline).

## Context

A blocking send holds desk's request through the vendor agent's model turn.
desk's client bounds one exchange at 150 s. M7 does not deploy, so the timing
on Cloud Run belongs to M10.

## Decision

1. T-A2A-16 (M7, evaluation run) times every captured exchange and every vendor
   model call of the live run of T-A2A-01 against the client bound.
2. T-A2A-17 (M10, live check) does so on the deployed release candidate against
   the request timeouts configured there.
3. The count lines change: 316 checks; M7 22, M10 18; evaluation run 27, live
   check 17.

## Alternatives

- One row at M10 only: leaves M7 without the timing that ADR 0038 asked for.
- A drill with the model double: it answers at once and times nothing.

## Consequences

- Grading risk: none; the rows add evidence and remove no check.
- Technical risk: low. The stored maximum shows the margin; the bound covers one
  exchange, while one dispute makes several, so their sum can exceed the segment
  deadline even when every exchange passes; neither row bounds that sum.
