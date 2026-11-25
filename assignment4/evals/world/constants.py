"""World constants and the world calendar (test-set specification 3.3 and 3.5).

The constants take the same value in every world, development and sealed alike
(specification P05; contract Section 10.3), so the build's configuration never
changes between them. The payables policy states each one, and
erp.company_settings stores the ones that code reads:

- currency USD, amounts in integer cents;
- approval threshold 1,000,000 cents (10,000.00 USD): a total at or above it
  goes to an individual approval (P39);
- price tolerance 50 basis points of (price in force times billed quantity),
  rounded half up, at most 500 cents per line (P06);
- duplicate resubmission window 60 days;
- one payment run each Thursday (ISO weekday 4); the scheduled payment-run date
  is the first Thursday on or after the case date (P08).

The calendar places the contracts and the background history in the two years
before the twelve months over which task invoices fall, 2025-12-01 to
2026-11-30 (contract Section 10.3). All dates are world dates; nothing in the
generator reads the wall clock.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

VENDOR_SLOTS = 40

WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


@dataclass(frozen=True)
class WorldConstants:
    """The constants every world shares with the build's configuration."""

    company_name: str
    currency: str
    individual_approval_threshold_cents: int
    price_tolerance_basis_points: int
    price_tolerance_cap_cents: int
    duplicate_window_days: int
    payment_run_weekday: int

    def __post_init__(self) -> None:
        if not 1 <= self.payment_run_weekday <= 7:
            raise ValueError("the payment-run weekday is an ISO weekday, 1 (Monday) to 7 (Sunday)")

    def next_payment_run(self, on_or_after: date) -> date:
        """The first payment-run date on or after a date."""
        return on_or_after + timedelta(days=(self.payment_run_weekday - on_or_after.isoweekday()) % 7)

    def tolerance_cents(self, amount_at_price_in_force: int) -> int:
        """The price tolerance of a line: the rate of its amount at the price in force, half up, capped."""
        exact = Decimal(amount_at_price_in_force) * Decimal(self.price_tolerance_basis_points) / Decimal(10_000)
        return min(self.price_tolerance_cap_cents, int(exact.quantize(Decimal(1), rounding=ROUND_HALF_UP)))


CONSTANTS = WorldConstants(
    company_name="Quellbrook Instruments",
    currency="USD",
    individual_approval_threshold_cents=1_000_000,
    price_tolerance_basis_points=50,
    price_tolerance_cap_cents=500,
    duplicate_window_days=60,
    payment_run_weekday=4,
)


@dataclass(frozen=True)
class WorldCalendar:
    """The date ranges of a world: contracts, background history and task invoices."""

    contracts_start: date
    contracts_end: date
    history_start: date
    history_end: date
    tasks_start: date
    tasks_end: date


CALENDAR = WorldCalendar(
    contracts_start=date(2023, 12, 1),
    contracts_end=date(2024, 11, 30),
    history_start=date(2024, 12, 1),
    history_end=date(2025, 11, 30),
    tasks_start=date(2025, 12, 1),
    tasks_end=date(2026, 11, 30),
)
