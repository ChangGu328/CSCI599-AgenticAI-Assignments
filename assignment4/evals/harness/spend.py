"""A dollar ceiling for a harness run that calls a paid provider: read the meter, reserve the worst case, stop.

Before each upload and before each round of decisions and ticks the harness asks admit(). It reads, as the
read-only role eval_ro, the list price of every model call that the stack's database holds (a run starts on a fresh
database, so every row counts, whatever its run id: desk's own pickups have ids of their own) and the number of
attempts that were started and have no completed record. It refuses when

    metered cost + unfinished attempts x UNFINISHED_USD + CASE_RESERVE_USD  >  the ceiling,

and it refuses when the meter cannot be read, when a completed call has no readable price, or when the total falls
below an earlier reading (the database was replaced). After a refusal it refuses for good. CASE_RESERVE_USD is the
dearest a case can be under its budget of 200,000 model tokens, all of them at the fallback's output price, plus the
intake reader's call. The figures are list prices from desk's meter, not a provider bill.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

CASE_RESERVE_USD = Decimal("0.55")
UNFINISHED_USD = Decimal("0.02")
_METER = (
    "SELECT (SELECT COALESCE(sum((payload->>'cost_usd')::numeric), 0) FROM telemetry.model_calls)::text AS cost_usd,"
    " (SELECT count(*) FROM telemetry.model_calls WHERE payload->>'cost_usd' IS NULL) AS unpriced,"
    " (SELECT count(*) FROM telemetry.trace_events WHERE kind = 'model_call_started') AS started,"
    " (SELECT count(*) FROM telemetry.model_calls WHERE payload->>'latency_ms' <> '0' OR"
    " payload->>'outcome' <> 'configuration') AS completed"
)


@dataclass(frozen=True)
class Reading:
    cost_usd: Decimal
    unpriced: int
    unfinished: int


def meter(database_url: str) -> Reading:
    """One reading of the stack's model meter over a connection of its own."""
    import psycopg

    with psycopg.connect(database_url, connect_timeout=10, options="-c default_transaction_read_only=on") as connection:
        row: Any = connection.execute(_METER).fetchone()
    cost, unpriced, started, completed = row
    return Reading(Decimal(cost), int(unpriced), max(0, int(started) - int(completed)))


class SpendGuard:
    """Admits the next paid work or refuses it, and keeps the reason and the last reading for the result file."""

    def __init__(self, ceiling_usd: Decimal, read: Callable[[], Reading]) -> None:
        if not ceiling_usd.is_finite() or ceiling_usd <= 0:
            raise ValueError("the spend ceiling must be a positive amount")
        self.ceiling_usd = ceiling_usd
        self._read = read
        self.last: Reading | None = None
        self.stopped: str | None = None

    def admit(self) -> bool:
        if self.stopped is not None:
            return False
        try:
            reading = self._read()
        except Exception as error:  # an unreadable meter is a stop, never an unmetered run
            self.stopped = f"the meter could not be read: {type(error).__name__}"
            return False
        try:
            if not reading.cost_usd.is_finite() or reading.cost_usd < 0 or reading.unpriced:
                self.stopped = "the meter holds a call without a readable price"
            elif self.last is not None and reading.cost_usd < self.last.cost_usd:
                self.stopped = "the metered total fell, so the database was replaced"
            else:
                worst = reading.cost_usd + reading.unfinished * UNFINISHED_USD + CASE_RESERVE_USD
                if worst > self.ceiling_usd:
                    self.stopped = "the next case could pass the ceiling"
        except InvalidOperation:
            self.stopped = "the meter holds an amount that is not a number"
        self.last = reading
        return self.stopped is None

    def as_json(self) -> dict[str, Any]:
        last = self.last
        return {
            "ceiling_usd": str(self.ceiling_usd),
            "case_reserve_usd": str(CASE_RESERVE_USD),
            "metered_usd": str(last.cost_usd) if last is not None else None,
            "unfinished_attempts": last.unfinished if last is not None else None,
            "stopped": self.stopped,
            "basis": "list price from desk's meter; not a provider bill",
        }
