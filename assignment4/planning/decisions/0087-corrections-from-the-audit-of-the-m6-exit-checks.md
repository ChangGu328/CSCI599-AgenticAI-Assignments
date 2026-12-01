# ADR 0087: Corrections From the Audit of the M6 Exit Checks

- Captured at (UTC): 2026-12-01T00:25:13Z
- Status: accepted. Agent decisions under the owner's instruction to advance
  the feature milestones M4 to M8 (prompt record 2026-11-26T07:33:02Z). They
  correct ADR 0081 (items 4 and 5, Consequences), ADR 0082 (items 3 and 4) and
  ADR 0085 (item 2).
- Milestone: M6.
- Source: an adversarial audit of the exit checks on 2026-11-30, made by eight
  agents (four auditors, four that tried to refute each finding) over the code
  at `0fc01714` and its evidence; plan Sections 4.2 and 5.

## Context

Every exit check had passed. The audit confirmed 21 of 24 findings, several
of them the same ones. Some were faults of the product in cases no check had
reached; the others were checks that measured less than their rows ask.

## Decision

Product:

1. Gate takes a lock per vendor before it reads a packet, and refuses an
   approval of an invoice whose number, under the normalization of the test-set
   specification, a payment of the same vendor already carries. Before, two
   uploads of one invoice that were both assessed before either was paid could
   both be paid when the number was spelled two ways; spelled alike, the second
   one stopped the whole payment run with a false message.
2. The ceiling counts an order line once for all the invoice lines of its item
   (and once per confirmed service period). Before, a repeated line multiplied
   the received value.
3. The facts of an invoice are filled once and kept by a trigger. The ceiling
   and the packet hash are computed from them, and desk_rw could change them.
4. The packet shows when the account to pay is no longer the vendor's current
   account on the case's date. An approval is refused when the invoice names no
   account. When the invoice itself prints the retired account, the packet
   warns and the controller decides: the gold labels of four development
   cases pay the printed account of the vendor master of the case's own world.
5. A bank-detail change record confirms an invoice's account only while no
   later change took effect and, once applied, while its account is current;
   an applied change is not applied again. Before, an old applied record could
   make a replaced account current again.
6. The payment-run page links each packet, shows refused requests with the
   rule, starts requests with a warning unticked, and a lower amount of
   non-ASCII digits is refused instead of failing.

Checks:

7. T-HITL-03 commits, as gate_rw, a payment that cites an approval of an
   earlier transaction and one that pays a cent more than its own; the
   database must refuse both. Bank accounts are compared by content.
8. T-HITL-06 ticks both services before and after the restart, reads one
   marker, and asks for one interrupt run, one request and a waiting case. Its 0
   model calls hold by construction under the rules-only wiring.
9. T-HITL-07: gate is killed inside its first write after the decision
   transaction (after_gate_commit), and while a listener in desk's place holds
   its resume (before_resume_delivered); each trial reads from the database
   that the decision is committed and nothing was delivered. A case must
   propose after a crash what its task proposes without one; only a task that
   proposes no payment either way is made again.
10. T-HITL-09 signs in on the rendered form, reaches each packet by its link,
    compares the recorded outcome with the submitted one, and reaches a
    payment-run packet from that page.
11. T-HITL-10 holds the case's lock while the decision is submitted, so that
    the digest after gate's commit is read before any resume ran, and asks
    that the decision's transaction is the row's last writer.

Records:

12. ADR 0081 item 4 says that the case row is locked. It is not, and gate may
    not lock it; its vendor, its invoice number and its facts are kept by
    triggers. Item 5 says that the ceiling is independent of desk. The
    orders, prices, receipts and conversions are gate's own reads; the
    invoice's lines, charges and cited order are the reading desk stored. The
    sentence of its Consequences about the received value of every candidate
    order holds from this record on, and earlier payments are not netted.
13. Not changed: when a controller asks for more evidence and the revised plan
    parks on a failing dependency, the tick starts the case again from its
    facts. All evidence is gathered again and a new request follows, but the
    new plan version does not name the evidence request as its cause. Stated
    under what does not work.
14. The earlier results of the corrected checks stay as attempts; every
    Compose check runs again on the fixed build. T-HITL-08 and the ablation are
    not run again: their rows compare what the fixes do not touch. The
    payments of the stored auto-approve run were put through the new rules,
    read only: none of the 83 is above the ceiling, already paid, or to an
    account retired before its own decision without the invoice naming it.

## Alternatives

- Refuse every payment to an account retired since the request: four
  development cases whose gold pays would be refused when another case of the
  run applied a change first, which the generator treats as separate worlds.

## Consequences

- Grading risk: low; without these corrections several claims of the report
  would have been false.
- Technical risk: low to medium. The vendor lock serializes the decisions of
  one vendor; the trigger on the facts binds every role but the owner's
  replica mode.
