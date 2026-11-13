"""The source table: what the assistant plugin told the router about its callers.

ADR 0034 item D8, source option S1. The Hermes ``session_id`` header prefix
cannot tell a cron job from a command-line turn (both start with ``local-``),
and it has not been measured for Telegram. The ``a3_assistant`` plugin knows the
platform of every session, so it posts two kinds of report to a loopback
endpoint of this proxy, immediately before Hermes sends the model request:

- ``{"kind": "session", "session_id": ..., "platform": ...}`` from the Hermes
  hook ``pre_api_request``;
- ``{"kind": "helper", "task": ...}`` from the hook ``pre_auxiliary_call``.

A session report is kept under the SHA-256 of the session id, never under the
id itself, for a bounded time and in a bounded table. A helper call carries no
session id, so a helper report cannot be tied to one request with certainty: it
waits in a short queue, and a helper request is given its task name only when
exactly one report is waiting.

Nothing in this module writes a log line.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass

from a3_router.classify import SOURCE_AUXILIARY, SOURCE_CLI_OR_CRON, SOURCE_UNKNOWN

SOURCE_REPORT_PATH = "/admin/source"
# A report is two or three short strings; a larger body is refused unread.
MAX_REPORT_BYTES = 4096
MAX_SESSION_ID_CHARS = 256
MAX_HELPER_TASK_CHARS = 64
# A helper report is posted immediately before its request, so it is only
# worth keeping for a moment.
HELPER_REPORT_TTL_SECONDS = 15.0
HELPER_MAX_PENDING = 32

KIND_SESSION = "session"
KIND_HELPER = "helper"

# A platform becomes the ``source`` label of a log line, so it has the shape of
# an identifier. The labels of the fallback rule cannot be reported: a line
# with one of them always comes from that rule.
_PLATFORM_RE = re.compile(r"[a-z][a-z0-9_]{0,31}")
_TASK_RE = re.compile(rf"[a-z][a-z0-9_]{{0,{MAX_HELPER_TASK_CHARS - 1}}}")
RESERVED_LABELS = frozenset({SOURCE_AUXILIARY, SOURCE_CLI_OR_CRON, SOURCE_UNKNOWN})


@dataclass(frozen=True)
class Report:
    """One parsed report. Field checks happen in ``SourceTable``."""

    kind: str
    session_id: str = ""
    platform: str = ""
    task: str = ""


def session_digest(session_id: str) -> str:
    """The key a session is stored under."""
    return hashlib.sha256(session_id.encode("utf-8", "replace")).hexdigest()


def normal_platform(value: str) -> str:
    """The platform as a log label, or an empty string when it cannot be one."""
    label = value.strip().lower()
    if _PLATFORM_RE.fullmatch(label) and label not in RESERVED_LABELS:
        return label
    return ""


def normal_task(value: str) -> str:
    """The helper task as a log value, or an empty string when it cannot be one."""
    task = value.strip().lower()
    return task if _TASK_RE.fullmatch(task) else ""


def parse_report(raw: bytes) -> Report | None:
    """Read a report body. None when it is not one of the two shapes."""
    try:
        payload = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    kind = payload.get("kind")
    if kind == KIND_SESSION:
        session_id, platform = payload.get("session_id"), payload.get("platform")
        if isinstance(session_id, str) and isinstance(platform, str):
            return Report(KIND_SESSION, session_id=session_id, platform=platform)
    elif kind == KIND_HELPER:
        task = payload.get("task")
        if isinstance(task, str):
            return Report(KIND_HELPER, task=task)
    return None


class SourceTable:
    """Reported sessions and waiting helper reports, behind one lock."""

    def __init__(
        self,
        ttl_seconds: float,
        max_entries: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl = ttl_seconds
        self._max_entries = max_entries
        self._clock = clock
        self._lock = threading.Lock()
        # session digest -> (platform label, expiry); oldest report first.
        self._sessions: OrderedDict[str, tuple[str, float]] = OrderedDict()
        # (task name, expiry); oldest report first.
        self._helpers: deque[tuple[str, float]] = deque(maxlen=HELPER_MAX_PENDING)

    def report_session(self, session_id: str, platform: str) -> bool:
        """Remember the platform of a session. False when the report is unusable."""
        label = normal_platform(platform)
        if not label or not 0 < len(session_id) <= MAX_SESSION_ID_CHARS:
            return False
        key = session_digest(session_id)
        now = self._clock()
        with self._lock:
            for stale in [k for k, (_, expires) in self._sessions.items() if expires <= now]:
                del self._sessions[stale]
            self._sessions[key] = (label, now + self._ttl)
            self._sessions.move_to_end(key)
            while len(self._sessions) > self._max_entries:
                self._sessions.popitem(last=False)
        return True

    def lookup(self, session_id: str) -> str | None:
        """The reported platform of a session, or None. Does not extend its lifetime."""
        if not session_id or len(session_id) > MAX_SESSION_ID_CHARS:
            return None
        key = session_digest(session_id)
        now = self._clock()
        with self._lock:
            entry = self._sessions.get(key)
            if entry is None:
                return None
            if entry[1] <= now:
                del self._sessions[key]
                return None
            return entry[0]

    def report_helper(self, task: str) -> bool:
        """Queue the task name of a helper call that is about to be sent."""
        name = normal_task(task)
        if not name:
            return False
        now = self._clock()
        with self._lock:
            self._drop_expired_helpers(now)
            self._helpers.append((name, now + HELPER_REPORT_TTL_SECONDS))
        return True

    def claim_helper(self) -> str | None:
        """Take the report that belongs to an arriving helper request.

        The oldest waiting report is removed. Its task name is returned only
        when it was the only one waiting; with two or more, which report
        belongs to which request is not known and None is returned.
        """
        now = self._clock()
        with self._lock:
            self._drop_expired_helpers(now)
            if not self._helpers:
                return None
            alone = len(self._helpers) == 1
            task, _ = self._helpers.popleft()
            return task if alone else None

    def sizes(self) -> tuple[int, int]:
        """(reported sessions, waiting helper reports), expired ones left out."""
        now = self._clock()
        with self._lock:
            for stale in [k for k, (_, expires) in self._sessions.items() if expires <= now]:
                del self._sessions[stale]
            self._drop_expired_helpers(now)
            return len(self._sessions), len(self._helpers)

    def _drop_expired_helpers(self, now: float) -> None:
        while self._helpers and self._helpers[0][1] <= now:
            self._helpers.popleft()
