"""Shared, thread-safe state of the router.

Holds local availability (fed by the health probe and by request failures), the
cloud cooldown that follows a real HTTP 429, the reversible 429 simulation
switch, the per-turn route pins, the turns that have no route_result line yet
and plain counters. State changes are reported to an optional listener so that
they can be logged; the listener is always called outside the lock.
"""

from __future__ import annotations

import os
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

from a3_router.config import Settings
from a3_router.policy import StateSnapshot, Target

Listener = Callable[[str, dict[str, object]], None]

EVENT_LOCAL_AVAILABILITY = "local_availability"
EVENT_CLOUD_COOLDOWN = "cloud_cooldown"
EVENT_SIMULATE_429 = "simulate_429"


@dataclass
class TurnPin:
    """The route chosen for one user turn, reused by the later calls of that turn."""

    request_id: str
    target: Target
    rule: str
    model: str
    source: str
    expires_at: float
    calls: int = 0


@dataclass
class OpenTurn:
    """A user turn that has a ``route_decision`` and no ``route_result`` yet.

    Holds what the closing log line needs, taken from the latest call of the
    turn. Times are values of the state clock.
    """

    request_id: str
    source: str
    target: str
    reason: str
    opened_at: float
    last_activity: float
    served_model: str | None = None
    calls: int = 1
    in_flight: int = 1
    failover: bool = False
    closed_at: float = 0.0

    @property
    def age_ms(self) -> int:
        """Milliseconds from the arrival of the first call to the close of the turn."""
        return int((self.closed_at - self.opened_at) * 1000)


class RouterState:
    """All mutable router state behind one lock."""

    def __init__(
        self,
        settings: Settings,
        listener: Listener | None = None,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self._settings = settings
        self._listener = listener
        self._clock = clock
        self._wall_clock = wall_clock
        self._lock = threading.Lock()
        self._started = clock()
        # Local is unknown at start and treated as down until a probe succeeds.
        self._local_available = False
        self._local_changed_wall = wall_clock()
        self._local_cause = "startup"
        self._cooldown_until = 0.0
        self._cooldown_reported = False
        self._simulate_switch = settings.simulate_429
        self._simulate_reported = settings.simulate_429
        self._pins: OrderedDict[str, TurnPin] = OrderedDict()
        self._open_turns: dict[str, OpenTurn] = {}
        self._counters: dict[str, int] = {}

    # --- local availability ---------------------------------------------------

    def set_local_available(self, available: bool, cause: str) -> bool:
        """Record local availability; return True when the value changed."""
        with self._lock:
            changed = available != self._local_available
            if changed:
                self._local_available = available
                self._local_changed_wall = self._wall_clock()
                self._local_cause = cause
        if changed:
            self._notify(EVENT_LOCAL_AVAILABILITY, {"available": available, "cause": cause})
        return changed

    def record_probe(self, healthy: bool, confirmed: bool = True) -> bool:
        """Apply one health-probe result (a healthy probe is the only way back up).

        A failed probe that is not yet ``confirmed`` (the prober has seen fewer
        consecutive failures than its threshold) is counted and changes nothing.
        """
        self.count("probe_ok" if healthy else "probe_failed")
        if not healthy and not confirmed:
            return False
        return self.set_local_available(healthy, "probe")

    def mark_local_down(self, cause: str = "request_failure") -> bool:
        """A failed local request marks local down at once."""
        return self.set_local_available(False, cause)

    # --- cloud cooldown ---------------------------------------------------------

    def start_cloud_cooldown(self) -> None:
        """Begin (or extend) the cooldown that follows a real cloud HTTP 429."""
        seconds = self._settings.cloud_cooldown_seconds
        with self._lock:
            self._cooldown_until = self._clock() + seconds
            newly_active = seconds > 0 and not self._cooldown_reported
            self._cooldown_reported = seconds > 0
        if newly_active:
            self._notify(EVENT_CLOUD_COOLDOWN, {"active": True, "seconds": seconds})

    def cloud_cooldown_remaining(self) -> float:
        """Seconds left in the cooldown, 0.0 when none is active."""
        with self._lock:
            remaining = max(0.0, self._cooldown_until - self._clock())
            ended = remaining == 0.0 and self._cooldown_reported
            if ended:
                self._cooldown_reported = False
        if ended:
            self._notify(EVENT_CLOUD_COOLDOWN, {"active": False, "seconds": 0.0})
        return remaining

    # --- 429 simulation switch --------------------------------------------------

    def set_simulate_429(self, on: bool) -> None:
        """Admin toggle. It replaces the value that came from the environment."""
        with self._lock:
            self._simulate_switch = on
        self.simulate_429_sources()

    def simulate_429_sources(self) -> list[str]:
        """Which inputs currently turn the simulation on (empty list means off)."""
        flag_file = self._settings.simulate_429_flag_file
        flag_present = bool(flag_file) and os.path.exists(flag_file)
        with self._lock:
            sources = ["switch"] if self._simulate_switch else []
            if flag_present:
                sources.append("flag_file")
            active = bool(sources)
            changed = active != self._simulate_reported
            self._simulate_reported = active
        if changed:
            self._notify(EVENT_SIMULATE_429, {"on": active, "sources": list(sources)})
        return sources

    # --- snapshot ---------------------------------------------------------------

    def snapshot(self) -> StateSnapshot:
        """The view of the state that one routing decision uses."""
        cooldown = self.cloud_cooldown_remaining() > 0
        simulated = bool(self.simulate_429_sources())
        with self._lock:
            local = self._local_available
        return StateSnapshot(local_available=local, cloud_cooldown=cooldown, simulate_429=simulated)

    # --- turn pins --------------------------------------------------------------

    def get_pin(self, key: str) -> TurnPin | None:
        """Return the live pin for a turn key, counting one more call on it."""
        now = self._clock()
        with self._lock:
            pin = self._pins.get(key)
            if pin is None:
                return None
            if pin.expires_at <= now:
                del self._pins[key]
                return None
            self._pins.move_to_end(key)
            pin.calls += 1
            return TurnPin(**vars(pin))

    def put_pin(
        self, key: str, request_id: str, target: Target, rule: str, model: str, source: str
    ) -> None:
        """Pin a new turn; expired and oldest entries are dropped to bound the cache."""
        now = self._clock()
        expires = now + self._settings.turn_pin_ttl_seconds
        with self._lock:
            for stale in [k for k, pin in self._pins.items() if pin.expires_at <= now]:
                del self._pins[stale]
            self._pins[key] = TurnPin(request_id, target, rule, model, source, expires, calls=1)
            self._pins.move_to_end(key)
            while len(self._pins) > self._settings.turn_pin_max_entries:
                self._pins.popitem(last=False)

    def repin(self, key: str, target: Target, model: str, rule: str) -> None:
        """After a failover, keep the rest of the turn on the backend that answered."""
        with self._lock:
            pin = self._pins.get(key)
            if pin is not None:
                pin.target = target
                pin.model = model
                pin.rule = rule

    def pin_count(self) -> int:
        with self._lock:
            return len(self._pins)

    # --- open turns (one route_result per user turn, ADR 0034 item D1) ---------

    def open_turn(self, request_id: str, source: str, target: str, reason: str) -> None:
        """Register a new turn with its first call in flight."""
        now = self._clock()
        with self._lock:
            self._open_turns[request_id] = OpenTurn(request_id, source, target, reason, now, now)

    def join_turn(self, request_id: str) -> bool:
        """Count one more call on a turn. False when the turn is already closed."""
        now = self._clock()
        with self._lock:
            turn = self._open_turns.get(request_id)
            if turn is None:
                return False
            turn.calls += 1
            turn.in_flight += 1
            turn.last_activity = now
            return True

    def leave_turn(
        self,
        request_id: str,
        final: bool,
        target: str | None = None,
        served_model: str | None = None,
        reason: str | None = None,
        failover: bool = False,
    ) -> OpenTurn | None:
        """End one call of a turn; return the turn when this call closed it.

        ``final`` closes the turn. A call that is not final only records what it
        ended with, for a later flush line. A turn that is no longer open (it
        was closed by an earlier call or flushed) returns None, so a turn is
        handed out for logging exactly once.
        """
        now = self._clock()
        with self._lock:
            turn = self._open_turns.get(request_id)
            if turn is None:
                return None
            turn.in_flight = max(0, turn.in_flight - 1)
            turn.last_activity = now
            if target is not None:
                turn.target = target
                turn.served_model = served_model
            if reason is not None:
                turn.reason = reason
            turn.failover = turn.failover or failover
            if not final:
                return None
            del self._open_turns[request_id]
            turn.closed_at = now
            return turn

    def take_idle_turns(self) -> list[OpenTurn]:
        """Remove and return the open turns with no call in flight for the idle limit."""
        now = self._clock()
        limit = self._settings.turn_idle_flush_seconds
        with self._lock:
            idle = [
                turn
                for turn in self._open_turns.values()
                if turn.in_flight == 0 and now - turn.last_activity >= limit
            ]
            for turn in idle:
                del self._open_turns[turn.request_id]
                turn.closed_at = now
        return idle

    def take_open_turns(self) -> list[OpenTurn]:
        """Remove and return every open turn, with or without a call in flight."""
        now = self._clock()
        with self._lock:
            turns = list(self._open_turns.values())
            self._open_turns.clear()
            for turn in turns:
                turn.closed_at = now
        return turns

    def open_turn_count(self) -> int:
        with self._lock:
            return len(self._open_turns)

    # --- counters and reporting -------------------------------------------------

    def count(self, name: str, amount: int = 1) -> None:
        with self._lock:
            self._counters[name] = self._counters.get(name, 0) + amount

    def health(self) -> dict[str, object]:
        """A secret-free summary for /health and /admin/state."""
        cooldown = self.cloud_cooldown_remaining()
        sources = self.simulate_429_sources()
        with self._lock:
            return {
                "uptimeSeconds": round(self._clock() - self._started, 3),
                "local": {
                    "available": self._local_available,
                    "lastChangeTs": _iso(self._local_changed_wall),
                    "lastChangeCause": self._local_cause,
                },
                "cloud": {
                    "cooldownActive": cooldown > 0,
                    "cooldownRemainingSeconds": round(cooldown, 3),
                },
                "simulate429": {"on": bool(sources), "sources": sources},
                "counters": dict(sorted(self._counters.items())),
            }

    def _notify(self, event: str, fields: dict[str, object]) -> None:
        if self._listener is not None:
            self._listener(event, fields)


def _iso(wall_seconds: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(wall_seconds))


class TurnFlusher:
    """Background thread that closes abandoned turns in the log at a fixed interval.

    ``flush`` is ``RouterService.flush_idle_turns``. ``wait`` replaces the pause
    (seconds in, True to stop) so that a test can drive ``run`` without sleeping.
    """

    def __init__(
        self,
        flush: Callable[[], object],
        interval_seconds: float,
        wait: Callable[[float], bool] | None = None,
    ) -> None:
        self._flush = flush
        self._interval = interval_seconds
        self._stop = threading.Event()
        self._wait = wait if wait is not None else self._stop.wait
        self._thread = threading.Thread(target=self.run, name="a3-router-flush", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self, wait: bool = True) -> None:
        self._stop.set()
        if wait and self._thread.is_alive():
            self._thread.join(timeout=10)

    def run(self) -> None:
        """Flush until stopped. ``start`` runs this in the background thread."""
        while not self._stop.is_set():
            if self._wait(self._interval):
                break
            try:
                self._flush()
            except Exception:  # the flush thread must never die
                pass


class HealthProber:
    """Background thread that probes the local model at a fixed interval.

    Local is reported unavailable only after ``failure_threshold`` consecutive
    failed probes, so one slow answer (seen while Ollama loads the model) does
    not send local work to the cloud. After a failure that is not yet confirmed
    the next probe follows after ``retry_seconds`` instead of a whole interval.
    One healthy probe reports local available at once. Worst case from a stop to
    the report, with N the threshold: interval + (N - 1) * retry + N * the time
    one failing probe takes, which is at most the probe timeout (ADR 0031).

    ``wait`` replaces the pause between two probes (seconds in, True to stop);
    tests pass a fake that advances a clock, so that ``run`` itself is timed.
    """

    def __init__(
        self,
        state: RouterState,
        probe: Callable[[], bool],
        interval_seconds: float,
        failure_threshold: int = 1,
        retry_seconds: float | None = None,
        wait: Callable[[float], bool] | None = None,
    ) -> None:
        self._state = state
        self._probe = probe
        self._interval = interval_seconds
        self._threshold = max(1, failure_threshold)
        self._retry = interval_seconds if retry_seconds is None else retry_seconds
        self._failures = 0
        self._stop = threading.Event()
        self._wait = wait if wait is not None else self._stop.wait
        self._thread = threading.Thread(target=self.run, name="a3-router-probe", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self, wait: bool = True) -> None:
        self._stop.set()
        if wait and self._thread.is_alive():
            self._thread.join(timeout=10)

    def probe_once(self) -> bool:
        """Run one probe now and record it. A probe that raises counts as unhealthy."""
        try:
            healthy = bool(self._probe())
        except Exception:  # the probe thread must never die
            healthy = False
        self._failures = 0 if healthy else self._failures + 1
        self._state.record_probe(healthy, confirmed=self._failures >= self._threshold)
        return healthy

    def next_wait_seconds(self) -> float:
        """Seconds until the next probe: short while a failure awaits confirmation."""
        pending = 0 < self._failures < self._threshold
        return self._retry if pending else self._interval

    def run(self) -> None:
        """Probe until stopped. ``start`` runs this in the background thread."""
        while not self._stop.is_set():
            self.probe_once()
            self._wait(self.next_wait_seconds())
