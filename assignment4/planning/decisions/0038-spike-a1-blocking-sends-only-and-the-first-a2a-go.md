# ADR 0038: Spike A-1: Blocking Sends Only, and the First A2A Go

- Captured at (UTC): 2026-11-21T07:00:13Z
- Revised at (UTC): 2026-11-21T08:34:56Z, after an independent re-check and before any
  ledger event referenced this record.
- Status: accepted. Agent decision on the A-1 result under the owner's
  instruction to start M1; the owner may change it.
- Milestone: M1 (check T-GATE-10; spike A-1); M7 (the A2A link between the
  desk and the vendor agents).
- Source: plan Section 13, row A-1; plan Section 4 (the send mode) and
  Section 12 (streaming on the A2A link is cut); check T-GATE-10; ADR 0004
  (the claim rule and the cut order); ADR 0005, item 6; ADR 0014; the A-1
  record `planning/evidence/m1-a1-result-20261121.json`; the A-1 probe log in
  `planning/evidence/m1-cloud-run-logs-20261121.txt`; the independent check
  `planning/evidence/m1-cloud-skeptic-20261121.json`;
  [owner's message](../prompts/2026-11-20T220842Z-owner-starts-m1.md).

## Context

Row A-1 of plan Section 13 asks whether `a2a-sdk` 1.3.1 serves and calls
protocol version 1.0 between two Cloud Run services that have the default CPU
allocation and a database task store, with no work depending on background
CPU. ADR 0005, item 6, says that the spike records one choice: blocking sends
only, or instance-based billing with its weekly cost. Check T-GATE-10 requires
the A-1 record to state that choice and the first A2A go or no-go, and keeps a
decision record. ADR 0004 gives the gated A2A feature two go or no-go points,
this spike on Cloud Run (M1) and the M7 exit; a cut is the owner's decision in
a new decision record.

The live run took place on 2026-11-21 from 05:42:38Z to 05:43:18Z. It used the
two throwaway services of A-4: desk as the client and gate as the server. Both
kept request-based billing: every captured service description, before and
after the forced revision, shows CPU allocated only during requests and no
minimum number of instances. The results:

- 20 of 20 round trips. Each was a card fetch, a blocking SendMessage that
  reached input-required, a follow-up SendMessage that completed the task, and
  GetTask.
- All 67 JSON-RPC exchanges returned 200, used exactly the methods
  SendMessage, GetTask and CancelTask, and carried the header A2A-Version 1.0.
- After a forced new revision of gate, a new process returned the parked task
  from its database row and completed it.
- A parked task was canceled.
- desk, gate and the local probe ran `a2a-sdk` 1.3.1.

All 7 gate conditions passed, and the independent check recomputed them from
the raw fields. The wire capture records, for each exchange, the method, the
HTTP status, the A2A-Version header, the serving process and the revision; it
keeps no message bodies. It does not record the blocking flag: the client was
built with streaming and polling turned off, so each send was a blocking
SendMessage.

## Decision

1. Choice: blocking sends only. Every A2A send between services is a blocking
   SendMessage, which answers when the task reaches a resting state such as
   input-required or completed. The server finishes its work before it
   answers, so no step runs on CPU outside a request. A waiting task waits as
   a database row. As plan Section 4 describes, GetTask is state recovery
   after a restart or a new revision, not a way to wait for background work;
   CancelTask cancels a parked task. Two modes are not used:
   - non-blocking sends, whose work would continue after the answer;
   - push notifications, which the server would send outside any request.

   Streaming on the A2A link was already cut (plan Section 12).
2. Instance-based billing is not chosen, so there is no weekly cost to report
   for it.
3. Go: the first A2A go. The A2A link between the desk and the vendor agents
   stays in the plan, and the cut that row A-1 names is not proposed. The
   other triggers of ADR 0004 still apply, the M7 exit among them.

## Alternatives

- Instance-based billing with non-blocking sends: work could continue after
  an answer, but an instance would be billed for every hour it is up, idle or
  not. That cost needs the owner's go-ahead under the cost rule, and nothing
  in the plan needs work after an answer.
- No-go: propose the cut of the gated fifth feature, which ADR 0004 leaves to
  the owner. Not warranted, since every gate condition passed.

## Consequences

- Grading risk: low. The record states the choice and the go that check
  T-GATE-10 asks for. The A2A feature stays on the claim list as the gated
  fifth feature; it is claimed only after the M7 go and after its exit checks
  pass (ADR 0004).
- Technical risk: medium.
  - A blocking send holds its request open for the whole turn of the called
    agent. The spike's agents answered at once, while a real vendor agent
    calls a model first. Each turn must finish inside the Cloud Run request
    timeout (300 s in the spike), or the task must rest in input-required and
    resume later.
  - Spike A-9 (M3, not yet run) times only desk's run segments, on the
    skeleton, whose vendor-contact node is a stub. M7, which builds the A2A
    client, sets its timeouts inside the Cloud Run request timeout. No check
    row yet measures a vendor turn, with its model call, against that
    timeout; M7 is to add one (carried forward in
    `planning/evidence/m1-cloud-spikes-summary-20261121.json`).
  - A-1 authenticated desk to gate with a Cloud Run identity token in the
    Authorization header. ADR 0014 puts one bearer token per vendor on the
    desk-to-counterparty edge, checked by middleware in counterparty. If
    counterparty also keeps Cloud Run's identity check, as A-1's services
    did, the two tokens compete for that header unless the identity token
    moves to the alternative header that Cloud Run documents for it. No
    record decides this yet, and the combination is untested until M7.
  - The cold-start figures of A-4 are expected to be lower bounds for the
    heavier images of M3.
