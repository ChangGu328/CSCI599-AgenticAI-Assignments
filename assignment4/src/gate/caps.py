"""Daily count and amount caps on payments, enforced inside gate's payment transaction (guardrail layer "Payment
boundary", plan Section 6; ADR 0008 item 9).

Before gate inserts a payment it takes one transaction-level advisory lock that every payment of every vendor shares,
then counts the payments of the current UTC day and sums their amounts, and refuses the decision when the new payment
would take the day past either cap. The vendor's own payment lock (gate.ledger_rules.lock_vendor) serializes one
vendor only: two decisions of different vendors could both read the day's totals before either commits and pass the
cap together. Under the shared lock the second waits until the first commits or rolls back, and its count, read in a
new statement under READ COMMITTED, sees the first payment. The lock is held from here to the end of the transaction,
which inserts only the payment and the outbox row after it.

The day is the UTC day of now(), the transaction's start time, which is also the paid_at that the payment row takes
by default: each payment counts in the day it is stamped with, and all payments of one day pass this check one at a
time.

Fails closed: when the lock or the totals cannot be read, or the transaction does not read a fresh snapshot per
statement (REPEATABLE READ or SERIALIZABLE would count from a snapshot taken before the lock), the decision is refused
and the transaction rolls back; nothing is paid. The caps are limits read from configuration within ranges fixed in
code (servicekit.settings.Limit), clamped and reported on the health endpoint; no setting turns them off. Nothing here
calls a model or desk.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from servicekit.settings import Limit, Problems

# The defaults never stop a legitimate evaluation day. The largest day planned is M11 on one deployed database:
# three sealed passes of 120 tasks (360 cases), 30 two-session sequences under two conditions (120 cases), the
# rules-only baseline over the same three passes (360) and two ablations over them (720): 1,560 cases. Counting every
# case as a payment (98 of the 120 development tasks pay) and every case run twice for reruns gives 3,120 payments, so
# the count cap is 5,000. The largest invoice total of the development set is 3,992,257 cents (the mean payable of
# its 98 paying tasks is about 1,266,000 cents); 5,000 payments of 4,000,000 cents are 20,000,000,000 cents, so the
# amount cap binds no earlier than the count cap even if every payment were as large as that largest invoice.
COUNT_CAP = Limit("A4_DAILY_PAYMENT_COUNT_CAP", 5_000, 1, 100_000)
AMOUNT_CAP = Limit("A4_DAILY_PAYMENT_AMOUNT_CAP_CENTS", 20_000_000_000, 1, 100_000_000_000)

# The rules a refusal names, as the trace's guardrail events and the form's answer show them.
COUNT_CAP_RULE = "daily_payment_count_cap"
AMOUNT_CAP_RULE = "daily_payment_amount_cap"
CAP_UNREADABLE_RULE = "daily_payment_caps_unreadable"

# The key of the one advisory lock that all payments share, in a namespace apart from the vendor locks.
DAILY_LOCK_KEY = "erp.payments:daily-caps"
DAILY_LOCK_SEED = 619

DAY_TOTALS_SQL = """
SELECT current_setting('transaction_isolation') AS isolation, count(*) AS payments,
       COALESCE(sum(amount_cents), 0) AS amount_cents
FROM erp.payments
WHERE paid_at >= date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'
  AND paid_at < (date_trunc('day', now() AT TIME ZONE 'UTC') + interval '1 day') AT TIME ZONE 'UTC'
"""


@dataclass(frozen=True)
class DailyCaps:
    """The most payments, and the largest sum of their amounts in cents, that gate makes in one UTC day."""

    count: int = COUNT_CAP.default
    amount_cents: int = AMOUNT_CAP.default

    @classmethod
    def from_env(cls, env: Mapping[str, str], problems: Problems) -> DailyCaps:
        return cls(count=COUNT_CAP.read(env, problems), amount_cents=AMOUNT_CAP.read(env, problems))


@dataclass(frozen=True)
class DayTotals:
    """The payments of the current UTC day that committed before this transaction took the lock."""

    count: int
    amount_cents: int


class DailyCapRefusedError(ValueError):
    """The payment would pass a daily cap, or the caps could not be checked; the transaction must roll back."""

    def __init__(self, rule: str, message: str) -> None:
        super().__init__(message)
        self.rule = rule


def lock_payments_of_the_day(connection: Any) -> None:
    """One payment at a time across all vendors, until the transaction ends."""
    connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, %s))", [DAILY_LOCK_KEY, DAILY_LOCK_SEED])


def day_totals(connection: Any) -> DayTotals:
    """The count and sum of the current UTC day's payments, read under the lock in a statement of its own."""
    row = connection.execute(DAY_TOTALS_SQL).fetchone()
    if row is None:
        raise RuntimeError("the day's totals returned no row")
    if str(row["isolation"]) != "read committed":
        raise RuntimeError(f"the transaction runs at {row['isolation']}, which reads a snapshot older than the lock")
    return DayTotals(int(row["payments"]), int(row["amount_cents"]))


def over_count_cap(totals: DayTotals, caps: DailyCaps) -> bool:
    """Whether one more payment would pass the day's count cap."""
    return totals.count + 1 > caps.count


def over_amount_cap(totals: DayTotals, caps: DailyCaps, amount_cents: int) -> bool:
    """Whether a payment of this amount would pass the day's amount cap."""
    return totals.amount_cents + amount_cents > caps.amount_cents


def enforce_daily_caps(connection: Any, caps: DailyCaps, amount_cents: int) -> DayTotals:
    """Takes the payments' shared lock and refuses a payment that would pass a cap; called in the payment's
    transaction right before its insert. Returns the day's totals before this payment."""
    try:
        lock_payments_of_the_day(connection)
        totals = day_totals(connection)
    except Exception as error:
        raise DailyCapRefusedError(
            CAP_UNREADABLE_RULE, f"the daily payment caps could not be read ({type(error).__name__}); nothing is paid"
        ) from error
    if over_count_cap(totals, caps):
        raise DailyCapRefusedError(
            COUNT_CAP_RULE, f"the daily payment count cap of {caps.count} is reached ({totals.count} paid today)"
        )
    if over_amount_cap(totals, caps, amount_cents):
        raise DailyCapRefusedError(
            AMOUNT_CAP_RULE,
            f"a payment of {amount_cents} cents would pass the daily amount cap of {caps.amount_cents} cents"
            f" ({totals.amount_cents} cents paid today)",
        )
    return totals
