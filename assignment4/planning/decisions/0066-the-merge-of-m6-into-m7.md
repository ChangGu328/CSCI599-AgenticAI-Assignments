# ADR 0066: The Merge of M6 into M7

- Captured at (UTC): 2026-12-01T20:51:25Z
- Status: accepted. Agent decision on the seam of two accepted milestones; the
  owner may change it.
- Milestone: M7, after its acceptance (checks T-HITL-13, T-A2A-11, T-GATE-72).
- Source: the merge of `origin/main` at `7332be91` (M6) into `a4/m7-a2a` at
  `3e4d9c45`; [owner's words](../prompts/2026-12-01T205102Z-owner-approves-the-merge-order-of-m5-to-m7.md).
  The number is from the coordinating session, since 0091 to 0100 are used.

## Context

M6 was built on a branch where a dispute step named its vendor and the vendor
was a stub that answers everything. M7 removed that field (ADR 0094) and put the
A2A link in the stub's place. Git reported conflicts in `db/cases.sql` and two
generated planning files only. The files that merged cleanly were audited for
the dispute step against the request for evidence, the ceiling and the packet.

## Decision

1. `desk.planning.revision`: the whole plan that a controller's request runs
   again opened its dispute with the removed field. Every request for evidence
   whose reviser chose to ask the vendor ended in an error and left the case
   without an answer. The step now holds the topic only, like M7's other one.
2. `tests/test_app_m6_replan_merged.py`: three tests rested on the stub, which
   the agent wiring no longer uses. They now name it as their test double.
3. `tests/test_a2a_approval_seam.py` is new. It runs desk with the A2A link
   against counterparty over HTTP, and gate's store: a question that a request for evidence
   puts first reaches the vendor, and its factor turns a hold into the payable
   of the gold label, which gate pays; and an accepted factor, or an accepted order, gives
   the same proposal after a request for evidence, with no second contact, below
   gate's ceiling. The first test fails with the line of item 1 unfixed.
4. `README.md`, `AGENTS.md` and `docs/evaluation-report.md` hold M7: the
   check of M6 (T-GATE-72) asks for the map's row of a complete feature.

No rule, schema or test-plan row changes.

## What the audit found to hold

- gate's ceiling needs no vendor fact for goods: it bounds them by what was
  received, in the order's unit. A vendor can name only an order that gate also
  counts among the candidates, and only the cited one when the invoice cites one
  that covers it.
- Accepted facts are rows, so the segment that a decision starts reads them
  again. The packet's hash and the facts of the upload do not hold them.
- The tick's advance of open rounds stores a round's state and no fact, so it
  moves nothing under a waiting request.
- The store of each step before the next (ADR 0084) is stricter than what the
  M7 recovery rests on.

## Alternatives

- Put the M3 stub back for the tests of M6 through the service's settings:
  rejected, the service would then hold a vendor contact that answers anything.
- Offer an unanswered question again after a request for evidence: rejected
  here, it is a new rule of the reviser and not part of a merge.

## Consequences

- A question that was put and not answered is not offered again after a request
  for evidence, as one that was answered is not: M6 reads the questions put. The
  case keeps its decision, and nothing more is paid.
- A service line billed in a unit that only a vendor converts could be above
  gate's ceiling, which bounds it by the billed or the ordered quantity; gate
  then refuses the approval. No development task has such a line.
- Grading risk: without item 1 an evidence request in the demo could fail with
  an error on the merged build.
- Technical risk: the new tests run in process with test doubles of the models,
  so the two milestones together on Docker Compose are first seen in M9's runs.
- The Compose and live checks of M7 are not run on the merged build here; M9
  runs them (plan Section 11.3).
