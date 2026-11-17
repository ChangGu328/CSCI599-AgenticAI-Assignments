"""The planned-restart switch of ADR 0018, as ADR 0070 point 7 builds it.

The switch is a JSON object in the state bucket (``control/restart-cadence.json`` by
default), written by the owner and only read here::

    {"enabled": true, "interval_minutes": 180, "offset_minutes": 37}

A missing, unreadable or malformed object means paused. While the switch is enabled the
instance restarts at the fixed UTC slots ``offset + k * interval`` (minutes since the Unix
epoch), the first slot being the first one at or after both the boot plus the minimum
uptime and the moment the switch was first seen enabled in this boot. Pure functions;
the supervisor calls them once a minute.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass

DEFAULT_INTERVAL_MINUTES = 180
DEFAULT_OFFSET_MINUTES = 37
MIN_INTERVAL_MINUTES = 30
MAX_INTERVAL_MINUTES = 7 * 24 * 60


@dataclass(frozen=True)
class Switch:
    """``state`` is ``enabled``, ``paused``, ``missing``, ``unreadable`` or ``unavailable``."""

    state: str
    interval_minutes: int = DEFAULT_INTERVAL_MINUTES
    offset_minutes: int = DEFAULT_OFFSET_MINUTES

    @property
    def enabled(self) -> bool:
        return self.state == "enabled"

    def describe(self) -> dict[str, object]:
        return {
            "state": self.state,
            "intervalMinutes": self.interval_minutes,
            "offsetMinutes": self.offset_minutes,
        }


def parse_switch(outcome: str, body: bytes) -> Switch:
    """The switch from one read of the object (``outcome`` as ``Gcp.read_object`` says)."""
    if outcome == "missing":
        return Switch("missing")
    if outcome != "ok":
        return Switch("unavailable")
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return Switch("unreadable")
    if not isinstance(data, dict) or not isinstance(data.get("enabled"), bool):
        return Switch("unreadable")
    interval = data.get("interval_minutes", DEFAULT_INTERVAL_MINUTES)
    offset = data.get("offset_minutes", DEFAULT_OFFSET_MINUTES)
    if (
        type(interval) is not int
        or type(offset) is not int
        or not MIN_INTERVAL_MINUTES <= interval <= MAX_INTERVAL_MINUTES
        or not 0 <= offset < interval
    ):
        return Switch("unreadable")
    return Switch("enabled" if data["enabled"] else "paused", interval, offset)


def first_slot_at_or_after(moment: float, interval_minutes: int, offset_minutes: int) -> float:
    """The first slot time (Unix seconds) at or after ``moment``."""
    interval = interval_minutes * 60.0
    offset = offset_minutes * 60.0
    steps = math.ceil((moment - offset) / interval)
    return offset + steps * interval


def planned_slot(
    switch: Switch, *, boot_wall: float, enabled_since: float, min_uptime_seconds: float
) -> float | None:
    """The slot at which this boot restarts, or None while the switch is not enabled."""
    if not switch.enabled:
        return None
    earliest = max(boot_wall + min_uptime_seconds, enabled_since)
    return first_slot_at_or_after(earliest, switch.interval_minutes, switch.offset_minutes)
