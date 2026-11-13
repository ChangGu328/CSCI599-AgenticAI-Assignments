"""Settings for the routing proxy, read from environment variables.

Every default lives in ``DEFAULTS`` below and nowhere else. Loading never
raises: a value that cannot be used is replaced by its default and the problem
is recorded in ``Settings.problems`` so the caller can report it and keep
running (a bad variable must not stop the agent from starting).
"""

from __future__ import annotations

import math
import os
from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

# The single place where defaults are documented. An empty cloud model means
# "keep the model named in the caller's request".
DEFAULTS: dict[str, str] = {
    "A3_ROUTER_HOST": "127.0.0.1",
    "A3_ROUTER_PORT": "8791",
    "A3_CLOUD_BASE_URL": "https://chatgpt.com/backend-api/codex",
    "A3_CLOUD_GENERAL_MODEL": "",
    "A3_CLOUD_REASONING_MODEL": "",
    "A3_CLOUD_MIN_REASONING_EFFORT": "low",
    "A3_CLOUD_FIRST_BYTE_TIMEOUT_SECONDS": "60",
    "A3_CLOUD_COOLDOWN_SECONDS": "120",
    "A3_LOCAL_BASE_URL": "http://127.0.0.1:11434",
    "A3_LOCAL_MODEL": "gemma4-a3:e2b-mlx",
    "A3_LOCAL_SOCKS5": "",
    "A3_LOCAL_CONTEXT_TOKENS": "32768",
    "A3_LOCAL_PROMPT_BUDGET_TOKENS": "24000",
    "A3_LOCAL_REQUEST_TIMEOUT_SECONDS": "120",
    "A3_CONNECT_TIMEOUT_SECONDS": "4",
    "A3_STREAM_IDLE_TIMEOUT_SECONDS": "600",
    "A3_TOTAL_DEADLINE_SECONDS": "95",
    "A3_FIRST_ATTEMPT_MAX_SECONDS": "60",
    "A3_HELPER_SMALL_PROMPT_TOKENS": "2000",
    "A3_HELPER_SMALL_LIMIT_SECONDS": "9",
    "A3_PROBE_INTERVAL_SECONDS": "20",
    "A3_PROBE_TIMEOUT_SECONDS": "5",
    "A3_PROBE_FAILURE_THRESHOLD": "2",
    "A3_PROBE_RETRY_SECONDS": "3",
    "A3_TURN_PIN_TTL_SECONDS": "1800",
    "A3_TURN_PIN_MAX_ENTRIES": "512",
    "A3_TURN_IDLE_FLUSH_SECONDS": "300",
    "A3_SOURCE_TABLE_TTL_SECONDS": "1800",
    "A3_SOURCE_TABLE_MAX_ENTRIES": "512",
    "A3_SIMULATE_429": "0",
    "A3_SIMULATE_429_FLAG_FILE": "",
    "A3_BUILD_ID": "dev",
}

# The probe defaults are chosen together (ADR 0031, numbers set by ADR 0034 item
# D10): interval + retry + two probe timeouts is the longest a silent host goes
# unreported, and it must stay inside 35 s (T-ROUTE-19): 20 + 3 + 2 * 5 = 33.
MAX_PROBE_TIMEOUT_SECONDS = 5.0
# One proxied call, with its failover, never waits longer than this for a reply
# to start (T-REL-07); a watchdog enforces it from the proxy handshake to the
# accepted reply head. A larger setting is rejected.
MAX_TOTAL_DEADLINE_SECONDS = 100.0
REASONING_EFFORTS = ("minimal", "low", "medium", "high")
_TRUE_WORDS = frozenset({"1", "true", "yes", "on"})
_FALSE_WORDS = frozenset({"", "0", "false", "no", "off"})


@dataclass(frozen=True)
class Settings:
    """Validated configuration. Holds no credential."""

    host: str
    port: int
    cloud_base_url: str
    cloud_general_model: str
    cloud_reasoning_model: str
    cloud_min_reasoning_effort: str
    cloud_first_byte_timeout_seconds: float
    cloud_cooldown_seconds: float
    local_base_url: str
    local_model: str
    local_socks5: tuple[str, int] | None
    local_context_tokens: int
    local_prompt_budget_tokens: int
    local_request_timeout_seconds: float
    connect_timeout_seconds: float
    stream_idle_timeout_seconds: float
    total_deadline_seconds: float
    # Longest first attempt of a turn without a privacy marker, so that the other
    # backend still has time (ADR 0034 item D10). Equal to the total deadline when
    # nothing can be reserved.
    first_attempt_max_seconds: float
    # A helper (auxiliary) call whose estimated prompt is below the first value
    # must start to answer within the second one, or the caller gets the
    # synthetic message (ADR 0034 item D5). 0 tokens turns the limit off.
    helper_small_prompt_tokens: int
    helper_small_limit_seconds: float
    probe_interval_seconds: float
    probe_timeout_seconds: float
    probe_failure_threshold: int
    probe_retry_seconds: float
    turn_pin_ttl_seconds: float
    turn_pin_max_entries: int
    # A turn that got no turn-final reply is closed in the log after this long
    # without a call (ADR 0034 item D1).
    turn_idle_flush_seconds: float
    # How long and how many session reports of the assistant plugin are kept
    # (ADR 0034 item D8).
    source_table_ttl_seconds: float
    source_table_max_entries: int
    simulate_429: bool
    simulate_429_flag_file: str
    build_id: str
    problems: tuple[str, ...] = ()


class _Reader:
    """Reads typed values from a mapping and collects problems instead of raising."""

    def __init__(self, env: Mapping[str, str]) -> None:
        self._env = env
        self.problems: list[str] = []

    def text(self, name: str) -> str:
        return self._env.get(name, DEFAULTS[name]).strip()

    def _reject(self, name: str, why: str) -> None:
        # The offending value is not echoed: a variable may hold anything.
        self.problems.append(f"{name}: {why}; using default {DEFAULTS[name]!r}")

    def number(self, name: str, low: float, high: float) -> float:
        fallback = float(DEFAULTS[name])
        raw = self.text(name)
        try:
            value = float(raw)
        except ValueError:
            self._reject(name, "not a number")
            return fallback
        if not math.isfinite(value) or not low <= value <= high:
            self._reject(name, f"outside {low:g}..{high:g}")
            return fallback
        return value

    def integer(self, name: str, low: int, high: int) -> int:
        raw = self.text(name)
        try:
            value = int(raw)
        except ValueError:
            self._reject(name, "not an integer")
            return int(DEFAULTS[name])
        if not low <= value <= high:
            self._reject(name, f"outside {low}..{high}")
            return int(DEFAULTS[name])
        return value

    def flag(self, name: str) -> bool:
        raw = self.text(name).lower()
        if raw in _TRUE_WORDS:
            return True
        if raw not in _FALSE_WORDS:
            self._reject(name, "not a boolean (use 1 or 0)")
        return False

    def base_url(self, name: str) -> str:
        raw = self.text(name).rstrip("/")
        parts = urlsplit(raw)
        try:
            usable = parts.scheme in ("http", "https") and bool(parts.hostname)
            usable = usable and parts.port != 0 and not parts.username and not parts.query
        except ValueError:
            usable = False
        if not usable:
            self._reject(name, "not a plain http(s) URL")
            return DEFAULTS[name]
        return raw

    def socks5(self, name: str) -> tuple[str, int] | None:
        """Parse ``host:port``; an optional ``socks5://`` or ``socks5h://`` prefix is allowed."""
        raw = self.text(name)
        if not raw:
            return None
        for prefix in ("socks5h://", "socks5://"):
            if raw.startswith(prefix):
                raw = raw[len(prefix) :]
        host, _, port_text = raw.rstrip("/").rpartition(":")
        if host and port_text.isdigit() and 0 < int(port_text) < 65536:
            return host.strip("[]"), int(port_text)
        self.problems.append(f"{name}: expected host:port; the local route is DIRECT (no SOCKS5)")
        return None


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Build settings from ``env`` (default: the process environment). Never raises."""
    reader = _Reader(os.environ if env is None else env)

    effort = reader.text("A3_CLOUD_MIN_REASONING_EFFORT").lower()
    if effort not in REASONING_EFFORTS:
        reader.problems.append(
            "A3_CLOUD_MIN_REASONING_EFFORT: expected one of "
            + ", ".join(REASONING_EFFORTS)
            + f"; using default {DEFAULTS['A3_CLOUD_MIN_REASONING_EFFORT']!r}"
        )
        effort = DEFAULTS["A3_CLOUD_MIN_REASONING_EFFORT"]

    local_base = reader.base_url("A3_LOCAL_BASE_URL")
    if local_base.endswith("/v1"):
        # The Ollama root is expected; /v1 is appended for the Responses call.
        local_base = local_base[: -len("/v1")]

    probe_timeout = reader.number("A3_PROBE_TIMEOUT_SECONDS", 0.05, 3600.0)
    if probe_timeout > MAX_PROBE_TIMEOUT_SECONDS:
        reader.problems.append(
            f"A3_PROBE_TIMEOUT_SECONDS: above {MAX_PROBE_TIMEOUT_SECONDS:g}; clamped"
        )
        probe_timeout = MAX_PROBE_TIMEOUT_SECONDS

    context_tokens = reader.integer("A3_LOCAL_CONTEXT_TOKENS", 256, 10_000_000)
    budget_tokens = reader.integer("A3_LOCAL_PROMPT_BUDGET_TOKENS", 64, 10_000_000)
    if budget_tokens > context_tokens:
        reader.problems.append(
            "A3_LOCAL_PROMPT_BUDGET_TOKENS: above A3_LOCAL_CONTEXT_TOKENS; clamped to it"
        )
        budget_tokens = context_tokens

    total_deadline = reader.number("A3_TOTAL_DEADLINE_SECONDS", 0.05, MAX_TOTAL_DEADLINE_SECONDS)
    first_attempt = reader.number("A3_FIRST_ATTEMPT_MAX_SECONDS", 0.05, MAX_TOTAL_DEADLINE_SECONDS)
    if first_attempt >= total_deadline:
        name = "A3_FIRST_ATTEMPT_MAX_SECONDS"
        fallback = float(DEFAULTS[name])
        if fallback < total_deadline:
            reader.problems.append(
                f"{name}: not below A3_TOTAL_DEADLINE_SECONDS; using default {DEFAULTS[name]!r}"
            )
            first_attempt = fallback
        else:
            reader.problems.append(
                f"{name}: not below A3_TOTAL_DEADLINE_SECONDS, and neither is the default "
                f"{DEFAULTS[name]!r}; no time is reserved for the other backend"
            )
            first_attempt = total_deadline

    local_model = reader.text("A3_LOCAL_MODEL")
    if not local_model:
        reader.problems.append("A3_LOCAL_MODEL: empty; using the default")
        local_model = DEFAULTS["A3_LOCAL_MODEL"]

    return Settings(
        host=reader.text("A3_ROUTER_HOST") or DEFAULTS["A3_ROUTER_HOST"],
        port=reader.integer("A3_ROUTER_PORT", 0, 65535),
        cloud_base_url=reader.base_url("A3_CLOUD_BASE_URL"),
        cloud_general_model=reader.text("A3_CLOUD_GENERAL_MODEL"),
        cloud_reasoning_model=reader.text("A3_CLOUD_REASONING_MODEL"),
        cloud_min_reasoning_effort=effort,
        cloud_first_byte_timeout_seconds=reader.number(
            "A3_CLOUD_FIRST_BYTE_TIMEOUT_SECONDS", 0.05, 3600.0
        ),
        cloud_cooldown_seconds=reader.number("A3_CLOUD_COOLDOWN_SECONDS", 0.0, 86400.0),
        local_base_url=local_base,
        local_model=local_model,
        local_socks5=reader.socks5("A3_LOCAL_SOCKS5"),
        local_context_tokens=context_tokens,
        local_prompt_budget_tokens=budget_tokens,
        local_request_timeout_seconds=reader.number(
            "A3_LOCAL_REQUEST_TIMEOUT_SECONDS", 0.05, 3600.0
        ),
        connect_timeout_seconds=reader.number("A3_CONNECT_TIMEOUT_SECONDS", 0.05, 30.0),
        stream_idle_timeout_seconds=reader.number("A3_STREAM_IDLE_TIMEOUT_SECONDS", 0.05, 7200.0),
        total_deadline_seconds=total_deadline,
        first_attempt_max_seconds=first_attempt,
        helper_small_prompt_tokens=reader.integer("A3_HELPER_SMALL_PROMPT_TOKENS", 0, 10_000_000),
        helper_small_limit_seconds=reader.number(
            "A3_HELPER_SMALL_LIMIT_SECONDS", 0.05, MAX_TOTAL_DEADLINE_SECONDS
        ),
        probe_interval_seconds=reader.number("A3_PROBE_INTERVAL_SECONDS", 0.01, 3600.0),
        probe_timeout_seconds=probe_timeout,
        probe_failure_threshold=reader.integer("A3_PROBE_FAILURE_THRESHOLD", 1, 10),
        probe_retry_seconds=reader.number("A3_PROBE_RETRY_SECONDS", 0.01, 3600.0),
        turn_pin_ttl_seconds=reader.number("A3_TURN_PIN_TTL_SECONDS", 1.0, 86400.0),
        turn_pin_max_entries=reader.integer("A3_TURN_PIN_MAX_ENTRIES", 1, 100_000),
        turn_idle_flush_seconds=reader.number("A3_TURN_IDLE_FLUSH_SECONDS", 0.05, 86400.0),
        source_table_ttl_seconds=reader.number("A3_SOURCE_TABLE_TTL_SECONDS", 0.05, 86400.0),
        source_table_max_entries=reader.integer("A3_SOURCE_TABLE_MAX_ENTRIES", 1, 100_000),
        simulate_429=reader.flag("A3_SIMULATE_429"),
        simulate_429_flag_file=reader.text("A3_SIMULATE_429_FLAG_FILE"),
        build_id=reader.text("A3_BUILD_ID") or DEFAULTS["A3_BUILD_ID"],
        problems=tuple(reader.problems),
    )
