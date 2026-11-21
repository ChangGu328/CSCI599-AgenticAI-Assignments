"""World constants and the world calendar (test-set specification 3.3 and 3.5).

The constants take the same value in every world, development and sealed alike
(specification P05), so the build's configuration never changes between them.
The payables policy states each one, and erp.company_settings stores the ones
that code reads. The values are provisional until test-set specification
version 2 fixes them; the price tolerance is the one of proposal P06.

The calendar places the background history in the year before the twelve
months over which task invoices fall. All dates are world dates; nothing in the
generator reads the wall clock.
"""

from dataclasses import dataclass
from datetime import date, timedelta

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

    def next_payment_run(self, on_or_after: date) -> date:
        """The first payment-run date on or after a date."""
        return on_or_after + timedelta(days=(self.payment_run_weekday - on_or_after.weekday()) % 7)


CONSTANTS = WorldConstants(
    company_name="Quellbrook Instruments",
    currency="USD",
    individual_approval_threshold_cents=500_000,
    price_tolerance_basis_points=50,
    price_tolerance_cap_cents=500,
    duplicate_window_days=60,
    payment_run_weekday=3,
)


@dataclass(frozen=True)
class WorldCalendar:
    """The date ranges of a world: contracts, background history and tasks."""

    contracts_start: date
    contracts_end: date
    history_start: date
    history_end: date
    tasks_start: date
    tasks_end: date


CALENDAR = WorldCalendar(
    contracts_start=date(2024, 1, 1),
    contracts_end=date(2024, 12, 31),
    history_start=date(2025, 1, 1),
    history_end=date(2025, 12, 31),
    tasks_start=date(2026, 1, 1),
    tasks_end=date(2026, 12, 31),
)
