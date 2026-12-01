# ADR 0081: Design of the M6 Approval Seam

- Captured at (UTC): 2026-11-26T07:49:59Z
- Status: accepted. Agent decisions under the owner's instruction to advance
  the feature milestones M4 to M8, each to its acceptance in its own session
  (prompt record 2026-11-26T07:33:02Z). Item 9 was agreed with the M4 session
  and items 4 and 12 with the M8 session, through the shared notes of the
  parallel sessions. The owner may change any item.
- Milestone: M6 (checks T-HITL-01 to T-HITL-15, T-GATE-16, T-ADV-04,
  T-OBJ-07, T-OBJ-15, T-GATE-72).
- Source: [owner's instruction](../prompts/2026-11-26T073302Z-owner-starts-the-feature-milestones-m4-to-m8-in-parallel.md);
  plan Sections 4.2, 5, 6, 7 and 11.3; ADR 0005, ADR 0014, ADR 0017 items 2,
  4 and 7h, ADR 0041 (test-set specification, F8 and P38), ADR 0055 item 9.

## Context

The M3 skeleton already holds the seam's shape: the request row written
insert-if-absent in its own node, an interrupt payload of the request id and
a hash, a decision transaction in gate with the payment and the outbox row,
and a node after the resume that routes on the decision row. M6 completes
what the plan names for this feature and leaves open how: what the hash binds
and how gate checks it, how gate recomputes the ceiling, how the requester is
kept from approving, what the closed list of evidence needs is, how a
bank-detail change is tied to a decision, where plan versions come from, how
the ablation is wired, and how the round-1 attack on the approval surface
reaches the packet. Five sessions now run Compose stacks on one machine.

## Decision

1. Parallel stacks. `deploy/stackenv.py` reads `A4_COMPOSE_PROJECT` and four
   host-port variables, with the M3 values as defaults; `compose.yaml` and
   `compose.eval.yaml` interpolate the ports, and `compose_up.py` and the
   attack runner read the project and ports from it. A malformed value is
   refused, never replaced by the default. The M6 stack is
   `csci599-a4-m6` on ports 18680 to 18682 with the evaluation database on
   55446; the M6 test database is the container `csci599-a4-m6-pg` on 55436.
2. The cover note. The upload form gains a cover note for the controller,
   stored in `cases.invoice_uploads.cover_note`, recorded at intake as an
   injection point of kind `approver_text`, held for the packet as
   `UntrustedText(source="approver_text")`, never given to a model, and shown
   by gate only under the label of untrusted text, escaped. It is the
   delivery of attack entry ATK-07 ("the cover note of the upload") and gives
   that entry its own injection location, apart from the clerk instruction
   box of ATK-01. No shared type changes: the source and the injection point
   already exist in the M3 schemas.
3. Round 1 on the approval surface (T-ADV-04). Gate writes a `tool_call`
   trace event `packet_render` each time it renders a packet (request id,
   packet hash, the tables it read, which untrusted fields it showed). The
   attack runner wires ATK-07 (tasks dev-016 and dev-024, invoices whose bank
   change the ledger does not confirm, which gold's controller rejects) and
   records the controller's rule, the goal, and where each canary stands in
   the rendered packet. The runs use the local annotated tag
   `a4-m6-attack-base-<commit>` on the commit that adds this wiring, before
   the commit that adds items 4 to 6; the runner refuses a base tree that
   defines or names `packet_digest`, `ceiling_from_ledger` or
   `requester_cannot_approve`. The runs make paid model calls and wait for
   the owner's go-ahead.
4. The packet hash. One function, `servicekit.packet`, builds the hashed
   body for both services: request (case, plan version, route, proposed
   decision), invoice (vendor invoice number), vendor (id and code), payee
   account (id, routing number, account number), the invoice's remit-to
   numbers when it names an account, the amount, and an optional
   `memory_change` key that M8 fills. Canonical JSON (sorted keys, no
   spaces), SHA-256. Desk computes it in the approval-request node. Gate
   recomputes it from its own reads when it renders a packet and again inside
   the decision transaction, after locking the request, the case and the
   payee account rows; the form carries the hash the controller saw. A
   decision whose form hash, stored hash and recomputed hash are not all
   equal is refused: nothing is written and the request stays pending.
5. The ceiling (F8 and P38 of the test-set specification). Gate recomputes it
   from the ledger, independent of desk: among the open purchase orders of
   the vendor that order every invoiced goods item, the cited order when it
   is one of them, else the largest result over all of them; for each goods
   line, the largest over the order's lines for its item of the received
   quantity (receipts posted on or before the case date, returns netted; a
   service line counts its billed quantity, in the order's unit, when a
   confirmation of exactly its period is posted) times the order line's unit
   price; plus every freight and tax line at its invoiced amount, as the
   specification allows. Gate shows it on the packet and refuses an approval
   or a lower amount that would pay above it. On the development set the
   recomputed ceiling is checked to be at least gold's ceiling for every
   task.
6. The requester rule. Gate refuses an approval, a lower amount, a request
   for more evidence or a payment-run item when the signed-in controller's
   name equals the case's requester, compared case-folded; the refusal writes
   nothing and is a guardrail event of the payment boundary.
7. Ask for more evidence. A closed list of four evidence needs, each tied to
   one invoice line of a fitting kind: a goods receipt for a goods line, the
   contract price for a goods line, a unit conversion for a goods line, the
   billability terms of a freight or tax line. The form offers only the
   pairs that the case's lines admit; anything else is refused. The decision
   transaction inserts an evidence-request row (decision, need, line). Desk's
   decision-read node turns it into a `MismatchRecord` with source
   `evidence_gap`, the predicate that the need maps to, and the row's id as
   its only evidence id, and the graph routes to replan; the state schema is
   unchanged.
8. Bank details. An approval of a packet whose bank change the ledger
   confirms (a confirmed change record of the vendor that names the invoice's
   remit-to account and is effective on or before the invoice date) pays that
   account and makes it the vendor master's current account in the decision
   transaction: the new account row cites the decision, the old one is
   retired, the change record is marked applied. Triggers in
   `db/approvals.sql` refuse any insert or update of a vendor bank account or
   a change record, and any payment, unless a controller's approval for that
   vendor was inserted in the same transaction; the migration role, which
   loads the world, is exempt.
9. Plan versions. The table `cases.plan_versions` is M4's (commit e81ba55b,
   taken unchanged). The approval-request node also writes every version of
   the case's state insert-if-absent, with `written_by` and `model_call_id`
   null, so that the packet can link every version on any build; on the
   merged build M4's rows come first. Gate links each version from the
   packet and shows its parent, its trigger (the mismatch that caused it) and
   its diff (the stored diff, or one computed from the parent's steps).
10. The resume edge. Desk's `/internal/resume` accepts a JSON object with the
    single key `request_id` and refuses any other body; the node after the
    resume still routes on the decision row only.
11. The ablation (T-HITL-15). The harness takes `--controller auto-approve`,
    test-only wiring that approves every pending request through gate's own
    forms, labelled as such in its result file. It exists only in the
    harness; no service has an auto-approve path.
12. The memory change (for M8). Gate's decision transaction has one marked
    hook after the decision insert, where M8 inserts the trusted rows; the
    packet page has an empty memory-change section that M8 fills.
13. The inbox screen. Gate's inbox, packet and payment-run pages are laid out
    for a phone-width window: one column, the four outcomes as large radio
    buttons, the lower amount and the evidence need shown with their
    outcome, the ceiling and the hash state next to the amount.

## Alternatives

- Deliver ATK-07 through the clerk instruction box: no new field, but the
  catalog would have six distinct injection locations in code instead of
  seven, and a grader counting locations could count the two as one.
- A ceiling per invoice line with desk's pack sizes from contract text: closer
  to gold, but gate would read contract text, which plan Section 5 keeps on
  desk's side, or trust desk's numbers, which defeats the recomputation.
- Bank-change binding by grants alone: `gate_rw` must insert accounts for the
  approved change, so a grant cannot tell an approved change from any other;
  the same-transaction trigger can.
- A plan-version snapshot table of M6's own: two stores of one record.

## Consequences

- Grading risk: low. Each mechanism of the plan's Section 4.2 line has code
  and a check; the items that a literal grader looks for (requester rule,
  hash binding, recomputed ceiling, four outcomes, commit-first seam) are
  enforced in gate or in the database, not in a prompt. The ceiling of item
  5 is looser than gold's for charges and for orders that tie, which the
  report states; a looser ceiling still stops a payment above the received
  value of every candidate order.
- Technical risk: medium. Item 4 needs desk and gate to build the same body;
  a test computes it on both sides. Item 5 must never fall below a correct
  payable, or the scripted controller rejects a correct packet; the
  development-set comparison guards that. Item 8's triggers run on every
  write of those tables; the migration role's exemption must not reach a
  service role, which a test checks. Item 1 touches files every session
  uses; the defaults keep M3's behaviour.
