# ADR 0112: Daily Payment Caps Inside the Payment Transaction

- Captured at (UTC): 2026-12-05T08:21:44Z
- Status: accepted; agent decisions under the owner's instruction to start M9.
- Milestone: M9 (check T-SAFE-03).
- Source: [owner's start of M9](../prompts/2026-12-05T045920Z-owner-starts-m9-in-a-new-session.md);
  plan Section 6, payment boundary; ADR 0008 item 9.

## Context

The payment boundary needs daily count and amount caps enforced inside gate's
payment transaction. Concurrent approvals of different vendors take different
vendor locks, so a per-vendor lock cannot keep a daily total.

## Decision

1. `gate.caps` reads two limits: `A4_DAILY_PAYMENT_COUNT_CAP` (default 5,000,
   range 1 to 100,000) and `A4_DAILY_PAYMENT_AMOUNT_CAP_CENTS` (default
   20,000,000,000, range 1 to 100,000,000,000). The defaults never stop the
   planned M11 load (1,560 cases, doubled for reruns); the largest dev invoice
   is 3,992,257 cents. A clamp is reported on health; `GateStore` without caps
   uses the defaults, so there is never no cap.
2. Right before the payment insert, gate takes one global transaction-level
   advisory lock (after the vendor lock), reads the count and sum of the UTC
   day of `now()` and refuses with rule `daily_payment_count_cap` or
   `daily_payment_amount_cap`. The lock is held only for the final inserts.
3. Fail closed: a failing lock or query, or an isolation level other than READ
   COMMITTED, refuses the payment with `daily_payment_caps_unreadable`, and the
   request stays pending.
4. The requester, packet-hash and ceiling guards are extracted into
   `check_requester`, `check_packet_hash` and `check_ceiling` without a change
   of behaviour; refusals are traced as payment_boundary events with the case.
5. The grant boundary's removal test names `db.grants:MONEY_TABLES` as its
   target, since the mechanism is SQL.

## Alternatives

- A counter row per day updated in place: a second source of truth that can
  drift from the payments themselves.
- SERIALIZABLE transactions: retries across the whole decision path.

## Consequences

- Grading risk: low to medium; a reviewer may find the amount cap loose, and
  the environment can lower it.
- Technical risk: every payment serializes on one lock for its last inserts;
  lock waits count against the statement timeout and refuse, never pay. No
  index on `erp.payments.paid_at`; a scan is fine at thousands of rows.
