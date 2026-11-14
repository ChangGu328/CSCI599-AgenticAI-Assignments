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

What a report can and cannot do (security review of M4). The endpoint has no
authentication: the reporter sends no credential, so every process on this
host that can open a loopback connection can post a report. The damage is
bounded by what a report is used for, not by who can send one:

- a report only sets the ``source`` and ``helperTask`` labels of log lines.
  No routing rule, deadline or model choice reads either label. A report,
  forged or not, cannot move a turn to another backend. Whatever was
  reported, these are the same bytes: the request sent upstream (method,
  path, every header name and value, body), the reply (status, body and
  every header except ``Date`` and the request id, which differ between any
  two requests) and every log field except the two labels, the request id
  and the clock fields (``ForgedReportTest`` in
  ``tests/router/test_sources.py``, on fake backends);
- the labels themselves are not protected against a process on this host.
  The last report for a session wins, whoever sent it. The plugin reports
  again before every model request, which undoes one forged report, but a
  process that keeps posting holds the label on most lines: the request
  follows the report of the plugin after a gap that a loop wins (measured
  offline against the real hook in the M4 review). So ``sourceBy: plugin``
  means "a process on this host reported this platform", never proof that a
  turn came from it;
- a forger needs the session id. The table is keyed by its digest and is
  never listed, but how hard an id is to guess is not established: the pinned
  Hermes builds a cron session id from the job id and the start second
  (``cron/scheduler.py:2577``), and whether that value is the one in the
  ``session_id`` header is the unverified point of ADR 0034 item D8;
- a label is a short ASCII identifier, and the labels of the fallback rule
  cannot be reported;
- the table and the helper queue are bounded, so a flood costs no memory. It
  can push real reports out, which puts the affected lines back on the
  fallback label. One forged helper report names the next helper call; two
  or more waiting reports leave helper calls without a name;
- ``SourceTable.tallies`` counts relabels, reports pushed out and helper calls
  left without a name. The HTTP front end shows them under ``sourceTallies``
  of ``/admin/state``. A relabel count that grows says that two senders
  disagree about a session (or that a session was resumed on another
  platform); it does not say which label was true.

Only a secret shared by the plugin and the proxy would protect the labels.
None is built: the reporter would have to send it.

``is_loopback_host`` is the rule for the ``Host`` header of an admin request.
``a3_router.server`` applies it to every path under ``/admin/``, together with
the checks on the connection and on the other headers; this module sees
neither.

Nothing in this module writes a log line.
"""

from __future__ import annotations

import hashlib
import ipaddress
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
# A ``Host`` header value: a name or an IPv4 address, or an IPv6 address in
# brackets, then an optional port.
_HOST_RE = re.compile(
    r"(?:\[(?P<v6>[0-9A-Fa-f:.]{2,45})\]|(?P<name>[A-Za-z0-9.-]{1,253}))(?::[0-9]{1,5})?"
)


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


def is_loopback_host(value: str | None) -> bool:
    """True when a ``Host`` header names this host by a loopback name.

    A page that reached the proxy by DNS rebinding sends the name it was
    loaded from, which is never one of these: ``localhost``, an address in
    127.0.0.0/8, or ``[::1]``, each with or without a port. Other spellings of
    a loopback address, a missing header and an unreadable value are refused,
    and so are other names for this host, such as ``localhost.`` with a
    trailing dot or a name ending in ``.localhost``.
    The reporter of the plugin connects to exactly the accepted names.
    """
    match = _HOST_RE.fullmatch((value or "").strip(" \t"))
    if match is None:
        return False
    try:
        if match["v6"] is not None:
            v6 = ipaddress.IPv6Address(match["v6"])
            return bool((v6.ipv4_mapped or v6).is_loopback)
        name = match["name"].lower()
        return name == "localhost" or ipaddress.IPv4Address(name).is_loopback
    except ValueError:
        return False


def normal_platform(value: str) -> str:
    """The platform as a log label, or an empty string when it cannot be one."""
    if not value.isascii():
        # Lower-casing can turn a character outside ASCII into an ASCII letter.
        return ""
    label = value.strip().lower()
    if _PLATFORM_RE.fullmatch(label) and label not in RESERVED_LABELS:
        return label
    return ""


def normal_task(value: str) -> str:
    """The helper task as a log value, or an empty string when it cannot be one."""
    if not value.isascii():
        return ""
    task = value.strip().lower()
    return task if _TASK_RE.fullmatch(task) else ""


def parse_report(raw: bytes) -> Report | None:
    """Read a report body. None when it is not one of the two shapes."""
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError):
        # RecursionError: nesting deeper than the interpreter reads.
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
        # Fixed names, whole numbers that only grow; see ``tallies``.
        self._relabeled = 0
        self._evicted = 0
        self._helpers_dropped = 0
        self._helpers_ambiguous = 0

    def report_session(self, session_id: str, platform: str) -> bool:
        """Remember the platform of a session. False when the report is unusable."""
        label = normal_platform(platform)
        if not label or not 0 < len(session_id) <= MAX_SESSION_ID_CHARS:
            return False
        key = session_digest(session_id)
        with self._lock:
            # The clock is read under the lock, so entries are in expiry order.
            now = self._clock()
            self._drop_expired_sessions(now)
            known = self._sessions.get(key)
            if known is not None and known[0] != label:
                self._relabeled += 1
            self._sessions[key] = (label, now + self._ttl)
            self._sessions.move_to_end(key)
            while len(self._sessions) > self._max_entries:
                self._sessions.popitem(last=False)
                self._evicted += 1
        return True

    def lookup(self, session_id: str) -> str | None:
        """The reported platform of a session, or None. Does not extend its lifetime."""
        if not session_id or len(session_id) > MAX_SESSION_ID_CHARS:
            return None
        key = session_digest(session_id)
        with self._lock:
            now = self._clock()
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
        with self._lock:
            now = self._clock()
            self._drop_expired_helpers(now)
            if len(self._helpers) >= HELPER_MAX_PENDING:
                # The queue is full: appending pushes the oldest report out.
                self._helpers_dropped += 1
            self._helpers.append((name, now + HELPER_REPORT_TTL_SECONDS))
        return True

    def claim_helper(self) -> str | None:
        """Take the report that belongs to an arriving helper request.

        The oldest waiting report is removed. Its task name is returned only
        when it was the only one waiting; with two or more, which report
        belongs to which request is not known and None is returned.
        """
        with self._lock:
            now = self._clock()
            self._drop_expired_helpers(now)
            if not self._helpers:
                return None
            alone = len(self._helpers) == 1
            task, _ = self._helpers.popleft()
            if not alone:
                self._helpers_ambiguous += 1
            return task if alone else None

    def sizes(self) -> tuple[int, int]:
        """(reported sessions, waiting helper reports), expired ones left out."""
        with self._lock:
            now = self._clock()
            self._drop_expired_sessions(now)
            self._drop_expired_helpers(now)
            return len(self._sessions), len(self._helpers)

    def tallies(self) -> dict[str, int]:
        """What happened to reports since the start, under fixed names.

        - ``sessionsRelabeled``: a report gave a session that still had a label
          another one. A session keeps its platform, so this is a forged
          report or a session that was resumed on another platform. The count
          does not say which of the two labels was the true one.
        - ``sessionsEvicted``: a report that had not expired was pushed out
          because the table was full: a flood, or a table that is too small.
        - ``helpersDropped``: the same for the helper queue.
        - ``helpersAmbiguous``: a helper call got no task name because two or
          more reports were waiting.
        """
        with self._lock:
            return {
                "sessionsRelabeled": self._relabeled,
                "sessionsEvicted": self._evicted,
                "helpersDropped": self._helpers_dropped,
                "helpersAmbiguous": self._helpers_ambiguous,
            }

    def _drop_expired_sessions(self, now: float) -> None:
        # Reports are kept oldest first, all live equally long and every report
        # reads the clock under the lock, so the expired ones are at the front
        # and the sweep stops at the first live one.
        while self._sessions:
            key = next(iter(self._sessions))
            if self._sessions[key][1] > now:
                return
            del self._sessions[key]

    def _drop_expired_helpers(self, now: float) -> None:
        while self._helpers and self._helpers[0][1] <= now:
            self._helpers.popleft()
