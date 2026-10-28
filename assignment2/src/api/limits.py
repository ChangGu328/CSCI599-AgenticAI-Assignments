"""Lenient usage limits on the public chat route (rubric audit G84, ADRs 0044 and 0045).

The deployed service is public and unauthenticated (owner decision of
2026-10-27T23:45:48Z). Two limits keep a quota or a budget from running out before
or during grading, and both are generous so graders who share an address are not
blocked:

- a per-client turn rate: at most `RATE_LIMIT_TURNS_PER_HOUR` chat turns started in
  any sliding hour per client address. On Cloud Run (`K_SERVICE` set) the address is
  read from `X-Forwarded-For` at `RATE_LIMIT_CLIENT_HOP`: `rightmost` (the default)
  is the address Google's front end saw and appended, which a client cannot choose;
  an integer N is the N-th hop from the right (1 is the rightmost), for a load
  balancer that appends one more hop. Hops a client sends itself sit to the left and
  are ignored. Elsewhere the address is the socket peer;
- a daily spend ceiling: once the estimated cost of this UTC day's model attempts
  (from the dated price table, `src.llm.pricing`) reaches `DAILY_SPEND_LIMIT_USD`,
  new turns are refused until 00:00 UTC. A turn already running always finishes.
  Each attempt is charged when it ends (`src.llm.executor.SPEND_METER`), and only
  when it reached billing: its reported usage, or, for one without usage whose
  provider answered (a stream the client left or a time limit cut after output
  began), its estimated prompt and the text it streamed. An attempt the provider
  rejected or never received is charged nothing, so an outage cannot reach the
  ceiling (review findings B10 and F3).

A refused request gets HTTP 429 with `Retry-After` and a plain message before any
stream opens, so no model is called and nothing hangs. 0 turns either limit off.
Both counters live in this process: with several instances, each has its own, so the
effective daily ceiling is max-instances times `DAILY_SPEND_LIMIT_USD` (`/health`
says `scope: "this instance"`).
"""

from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final

RATE_WINDOW_SECONDS: Final = 3600.0
# Most client addresses tracked at once; the least recently seen is dropped first.
MAX_TRACKED_CLIENTS: Final = 10_000
# /health reports the ceiling as near once this share of it is spent.
NEAR_SHARE: Final = 0.8
MAX_CLIENT_CHARS: Final = 64


@dataclass(frozen=True)
class Refusal:
    code: str
    message: str
    retry_after_seconds: int

    def body(self) -> dict[str, Any]:
        return {
            "error": self.code,
            "message": self.message,
            "retry_after_seconds": self.retry_after_seconds,
        }


def hop_index(setting: str) -> int:
    """`RATE_LIMIT_CLIENT_HOP` as a position from the right (1 is the rightmost)."""
    value = setting.strip().lower()
    if value == "rightmost":
        return 1
    if value.isdigit() and int(value) >= 1:
        return int(value)
    raise ValueError("RATE_LIMIT_CLIENT_HOP must be 'rightmost' or a positive integer.")


def client_address(
    headers: Mapping[str, str],
    peer: str | None,
    environ: Mapping[str, str],
    hop: str = "rightmost",
) -> str:
    """The client's address: on Cloud Run the `X-Forwarded-For` hop at `hop` (counted
    from the right, where the front end appends what it saw), else the socket peer.
    A header with fewer hops falls back to the peer.

    A repeated header is one comma-joined list in order (RFC 9110, Section 5.3), so
    every field line counts and the rightmost hop is the last value of the last line;
    a client's own extra line can never become the key (review finding B11)."""
    if environ.get("K_SERVICE"):
        getlist = getattr(headers, "getlist", None)  # Starlette's Headers keeps every line
        lines = (
            getlist("x-forwarded-for")
            if callable(getlist)
            else [headers.get("x-forwarded-for", "")]
        )
        hops = [h.strip() for h in ",".join(lines).split(",") if h.strip()]
        index = hop_index(hop)
        if len(hops) >= index:
            return hops[-index][:MAX_CLIENT_CHARS]
    return (peer or "unknown")[:MAX_CLIENT_CHARS]


def _about(seconds: float, unit: float, name: str) -> str:
    count = max(1, math.ceil(seconds / unit))
    return f"about {count} {name}" + ("" if count == 1 else "s")


class UsageLimits:
    """The two limits of one process. Thread-safe; never raises."""

    def __init__(
        self,
        turns_per_hour: int,
        daily_usd: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.turns_per_hour = max(0, int(turns_per_hour))
        self.daily_usd = max(0.0, float(daily_usd))
        self._clock = clock
        self._now = now
        self._lock = threading.Lock()
        self._turns: OrderedDict[str, deque[float]] = OrderedDict()
        self._day: date = now().date()
        self._spent = 0.0
        self.refused = {"rate_limited": 0, "spend_limit_reached": 0}

    def _roll(self) -> datetime:
        current = self._now()
        if current.date() != self._day:
            self._day, self._spent = current.date(), 0.0
        return current

    def _recent(self, client: str, at: float) -> deque[float]:
        times = self._turns.get(client)
        if times is None:
            return deque()
        while times and at - times[0] >= RATE_WINDOW_SECONDS:
            times.popleft()
        return times

    def check(self, client: str) -> Refusal | None:
        """Why a new turn from `client` is refused now, or None. Counts nothing."""
        with self._lock:
            current = self._roll()
            if self.daily_usd and self._spent >= self.daily_usd:
                midnight = datetime.combine(current.date() + timedelta(days=1), datetime.min.time())
                wait = (midnight.replace(tzinfo=UTC) - current).total_seconds()
                when = _about(wait, 3600, "hour") if wait >= 3600 else _about(wait, 60, "minute")
                self.refused["spend_limit_reached"] += 1
                return Refusal(
                    "spend_limit_reached",
                    "This demo has reached its daily model spending limit (USD "
                    f"{self.daily_usd:.2f}). It resets at 00:00 UTC, in {when}.",
                    max(1, math.ceil(wait)),
                )
            if self.turns_per_hour:
                at = self._clock()
                times = self._recent(client, at)
                if len(times) >= self.turns_per_hour:
                    wait = RATE_WINDOW_SECONDS - (at - times[0])
                    self.refused["rate_limited"] += 1
                    return Refusal(
                        "rate_limited",
                        f"This address has started {self.turns_per_hour} conversation "
                        f"turn{'' if self.turns_per_hour == 1 else 's'} "
                        "in the last hour, the limit of this public demo. Please try again "
                        f"in {_about(wait, 60, 'minute')}.",
                        max(1, math.ceil(wait)),
                    )
        return None

    def record_turn(self, client: str) -> None:
        """Count a turn that was accepted for `client`."""
        if not self.turns_per_hour:
            return
        with self._lock:
            at = self._clock()
            times = self._recent(client, at)
            times.append(at)
            self._turns[client] = times
            self._turns.move_to_end(client)
            while len(self._turns) > MAX_TRACKED_CLIENTS:
                self._turns.popitem(last=False)

    def add_cost(self, usd: float) -> None:
        """Add one model call's estimated cost (USD) to today's spend."""
        try:
            value = float(usd)
        except (TypeError, ValueError):
            return
        if not math.isfinite(value) or value <= 0:
            return
        with self._lock:
            self._roll()
            self._spent += value

    def status(self) -> dict[str, Any]:
        """The `/health` component: degraded only while the ceiling is reached."""
        with self._lock:
            current = self._roll()
            spent = round(self._spent, 6)
            reached = bool(self.daily_usd) and spent >= self.daily_usd
            near = bool(self.daily_usd) and spent >= NEAR_SHARE * self.daily_usd
        state = "limit_reached" if reached else "near_limit" if near else "ok"
        resets = datetime.combine(current.date() + timedelta(days=1), datetime.min.time())
        part: dict[str, Any] = {
            "status": "degraded" if reached else "ok",
            "state": state,
            "turns_per_hour_per_client": self.turns_per_hour or None,
            "daily_spend_limit_usd": self.daily_usd or None,
            "spent_today_usd": spent,
            "resets_at_utc": resets.replace(tzinfo=UTC).isoformat(timespec="seconds"),
            "scope": "this instance",
            "refused": dict(self.refused),
        }
        if reached:
            part["detail"] = (
                "The daily model spending limit is reached; new questions are refused "
                "with HTTP 429 until it resets."
            )
        elif near:
            part["detail"] = "Over 80% of the daily model spending limit is spent."
        return part
