"""Run-now operator endpoint: start one named cron job out of schedule.

ADR 0034 item D8, option R2 of ADR 0033; candidate 2 of T-PRO-12. The endpoint
takes a job name from an allow-list and asks the Hermes API server on loopback
to run that job: ``POST /api/jobs/{job_id}/run``. In the pinned Hermes source
(v0.22.7, ``gateway/platforms/api_server.py``) that route checks the bearer key
``API_SERVER_KEY``, accepts a job id of 12 lowercase hexadecimal characters only
and calls ``cron.jobs.trigger_job``, documented there as "Schedule a job for the
next tick". Whether a run then starts at once or at the next tick has not been
measured.

What the endpoint guarantees:

- The caller needs the operator key, a secret of its own that is not the Hermes
  API key. Both keys are read from the environment at call time, compared in
  constant time, and never stored, logged or echoed. White space around either
  key is not part of it: the length rule and the rule that the two keys differ
  apply to the keys without it.
- Only a name on the allow-list is accepted. The name selects a job id from the
  settings; nothing else from the request is sent to Hermes: no body, no
  prompt, no header.
- Authenticated requests are rate limited. A request with the right key that
  is inside the limit is "admitted".
- One JSON log line per admitted request, always. A forwarded and accepted
  request is logged as ``kind: run_now`` with the job name, ``source: cron``
  and ``trigger: run_now``. A request that was sent to Hermes and got no usable
  answer is ``kind: run_now_unconfirmed``: the job may have been scheduled, and
  the line is not a run-now mark. Every other outcome is
  ``kind: run_now_refused`` with a reason.
- A request that is refused before it is admitted (no key, wrong key, wrong
  path, above the rate limit, refused by the HTTP server) costs its caller
  nothing, so its log lines are limited: ``REFUSAL_LOG_LINES_PER_WINDOW`` of
  them are written in full in each ``REFUSAL_LOG_WINDOW_SECONDS``. The next one
  writes one line with the reason ``REASON_LOG_PAUSED``; from then on such
  refusals are only counted, and the counts are written as one line with the
  reason ``REASON_LOG_SUMMARY`` by the first line after the window, or by
  ``close``. That line has ``count``, ``byReason`` and the time span the counts
  belong to, ``windowStarted`` and ``windowEnded``; its own ``ts`` is only the
  time it was written, which can be much later. A flood without the key
  therefore cannot grow the log without bound and cannot hide an admitted
  request.
- A failure of Hermes is an HTTP reply within a time limit, never an exception.
  A defect of the endpoint itself is HTTP 500, not a Hermes outage.

The plan places the endpoint behind the web UI, which does not exist yet.
``RunNowEndpoint.handle`` is the whole interface: it takes method, path,
headers and body and returns a ``Reply``, so the web UI can mount it later.
``a3_operator.server`` serves the same object on loopback.
"""

from __future__ import annotations

import hashlib
import hmac
import http.client
import io
import ipaddress
import json
import math
import os
import re
import socket
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import TextIO, cast
from urllib.parse import urlsplit

from a3_operator import COMPONENT

PATH = "/operator/run-now"
OPERATOR_KEY_VARIABLE = "A3_OPERATOR_KEY"
HERMES_KEY_VARIABLE = "API_SERVER_KEY"
# A shorter operator key is treated as not configured.
MIN_OPERATOR_KEY_CHARS = 32
MAX_BODY_BYTES = 1024
MAX_HERMES_REPLY_BYTES = 1024 * 1024
MAX_HERMES_TIMEOUT_SECONDS = 30.0

# The single place where defaults are documented. No key has a default.
DEFAULTS: dict[str, str] = {
    "A3_OPERATOR_HOST": "127.0.0.1",
    "A3_OPERATOR_PORT": "8792",
    "A3_HERMES_API_BASE_URL": "http://127.0.0.1:8081",
    "A3_RUN_NOW_JOBS": "",
    "A3_RUN_NOW_MAX_PER_WINDOW": "6",
    "A3_RUN_NOW_WINDOW_SECONDS": "60",
    "A3_RUN_NOW_HERMES_TIMEOUT_SECONDS": "5",
}

KIND_RUN_NOW = "run_now"
KIND_REFUSED = "run_now_refused"
# The forward was started and Hermes gave no usable answer: the job may or may
# not have been scheduled. Not a run-now mark; it has no source and no trigger.
KIND_UNCONFIRMED = "run_now_unconfirmed"
# Log lines for refusals before admission: this many in full per window, then
# one REASON_LOG_PAUSED line, then counting, then one REASON_LOG_SUMMARY line.
REFUSAL_LOG_LINES_PER_WINDOW = 20
REFUSAL_LOG_WINDOW_SECONDS = 60
REASON_LOG_PAUSED = "refusal_lines_paused"
REASON_LOG_SUMMARY = "refusals_not_written"
# The counts of one window are kept per label. Labels come from fixed tables
# and from type names of the server's own errors; above this many distinct
# labels the rest are counted under COUNT_LABEL_OTHER, so the state is bounded.
MAX_COUNT_LABELS = 32
COUNT_LABEL_OTHER = "other"
SOURCE_CRON = "cron"
TRIGGER_RUN_NOW = "run_now"

# Every reply the endpoint can give: HTTP status and the word in its body
# ("status" for the accepted request, "error" for all others).
REPLY_TABLE: tuple[tuple[int, str], ...] = (
    (202, "enqueued"),
    (400, "invalid_request"),
    (401, "invalid_operator_key"),
    (403, "browser_request_refused"),
    (404, "not_found"),
    (404, "unknown_job"),
    (405, "method_not_allowed"),
    (413, "invalid_request"),
    (415, "json_required"),
    (429, "rate_limited"),
    (500, "internal_error"),
    (502, "hermes_refused"),
    (502, "hermes_reply_unreadable"),
    (503, "operator_key_not_configured"),
    (503, "hermes_key_not_configured"),
    (503, "hermes_unavailable"),
    (504, "hermes_no_reply"),
)
# Replies after which the job may have been scheduled although no accepted
# answer was read. They are logged as KIND_UNCONFIRMED.
UNCONFIRMED_WORDS = frozenset({"hermes_no_reply", "hermes_reply_unreadable"})

_JOB_NAME = re.compile(r"[a-z][a-z0-9_-]{0,31}")
# The id format the Hermes route accepts (``_JOB_ID_RE`` in the pinned source).
_JOB_ID = re.compile(r"[a-f0-9]{12}")
_CONTENT_LENGTH = re.compile(rb"^content-length:[ \t]*([0-9]+)[ \t]*\r?$", re.I | re.M)


@dataclass(frozen=True)
class Settings:
    """Validated configuration. Holds no key."""

    host: str
    port: int
    hermes_host: str
    hermes_port: int
    jobs: Mapping[str, str]
    max_per_window: int
    window_seconds: float
    hermes_timeout_seconds: float
    problems: tuple[str, ...]


@dataclass(frozen=True)
class Reply:
    """An HTTP reply: status, JSON body and extra headers."""

    status: int
    body: dict[str, object]
    headers: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class ForwardResult:
    """What the Hermes job-run route answered: its status, and whether a job came back."""

    status: int
    job_returned: bool


class NoReplyError(OSError):
    """The request was at least partly sent and no complete reply came back.

    Hermes may have received the request, so the job may have been scheduled.
    ``cause_name`` is the type name of the underlying error.
    """

    def __init__(self, cause_name: str) -> None:
        super().__init__("no complete reply after the request was sent")
        self.cause_name = cause_name


Forward = Callable[[Settings, str, str], ForwardResult]


def is_loopback_literal(host: str) -> bool:
    """True for a literal loopback address. Names are not resolved, so not accepted."""
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _number(
    env: Mapping[str, str], name: str, low: float, high: float, problems: list[str]
) -> float:
    default = float(DEFAULTS[name])
    raw = env.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw.strip())
    except ValueError:
        value = math.nan
    if not math.isfinite(value) or not low <= value <= high:
        problems.append(f"{name} is not a number from {low:g} to {high:g}; using {default:g}")
        return default
    return value


def _integer(env: Mapping[str, str], name: str, low: int, high: int, problems: list[str]) -> int:
    default = int(DEFAULTS[name])
    raw = env.get(name)
    if raw is None or not raw.strip():
        return default
    text = raw.strip()
    if not text.isascii() or not text.isdigit() or not low <= int(text) <= high:
        problems.append(f"{name} is not a whole number from {low} to {high}; using {default}")
        return default
    return int(text)


def _hermes_address(env: Mapping[str, str], problems: list[str]) -> tuple[str, int]:
    name = "A3_HERMES_API_BASE_URL"
    default = urlsplit(DEFAULTS[name])
    fallback = (str(default.hostname), int(default.port or 0))
    raw = env.get(name)
    if raw is None or not raw.strip():
        return fallback
    try:
        parts = urlsplit(raw.strip())
        host, port = parts.hostname, parts.port
    except ValueError:
        host, port, parts = None, None, None
    usable = (
        parts is not None
        and parts.scheme == "http"
        and host is not None
        and is_loopback_literal(host)
        and port is not None
        and parts.username is None
        and parts.password is None
        and parts.path in ("", "/")
        and not parts.query
        and not parts.fragment
    )
    if not usable or host is None or port is None:
        # The value is not repeated: a URL can hold a credential.
        problems.append(
            f"{name} is not http://<loopback address>:<port> without path; using the default"
        )
        return fallback
    return host, port


def _jobs(env: Mapping[str, str], problems: list[str]) -> Mapping[str, str]:
    name = "A3_RUN_NOW_JOBS"
    jobs: dict[str, str] = {}
    for position, entry in enumerate((env.get(name) or "").split(","), start=1):
        if not entry.strip():
            continue
        job_name, _, job_id = (part.strip() for part in entry.partition("="))
        if not _JOB_NAME.fullmatch(job_name) or not _JOB_ID.fullmatch(job_id):
            problems.append(
                f"{name} entry {position} is not <name>=<12 hexadecimal characters>; dropped"
            )
        elif job_name in jobs:
            problems.append(f"{name} entry {position} repeats a job name; dropped")
        else:
            jobs[job_name] = job_id
    return MappingProxyType(jobs)


def load_settings(environ: Mapping[str, str] | None = None) -> Settings:
    """Read the settings. Never raises: an unusable value becomes its default and a problem."""
    env = os.environ if environ is None else environ
    problems: list[str] = []
    host = (env.get("A3_OPERATOR_HOST") or "").strip() or DEFAULTS["A3_OPERATOR_HOST"]
    if not is_loopback_literal(host):
        problems.append("A3_OPERATOR_HOST is not a loopback address; using the default")
        host = DEFAULTS["A3_OPERATOR_HOST"]
    port = _integer(env, "A3_OPERATOR_PORT", 0, 65535, problems)
    hermes_host, hermes_port = _hermes_address(env, problems)
    jobs = _jobs(env, problems)
    max_per_window = _integer(env, "A3_RUN_NOW_MAX_PER_WINDOW", 1, 1000, problems)
    window_seconds = _number(env, "A3_RUN_NOW_WINDOW_SECONDS", 1.0, 86400.0, problems)
    hermes_timeout = _number(
        env, "A3_RUN_NOW_HERMES_TIMEOUT_SECONDS", 0.1, MAX_HERMES_TIMEOUT_SECONDS, problems
    )
    return Settings(
        host=host,
        port=port,
        hermes_host=hermes_host,
        hermes_port=hermes_port,
        jobs=jobs,
        max_per_window=max_per_window,
        window_seconds=window_seconds,
        hermes_timeout_seconds=hermes_timeout,
        problems=tuple(problems),
    )


def key_problems(environ: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """What is wrong with the two keys, for the start-up report. No key value is returned."""
    env = os.environ if environ is None else environ
    raw_operator_key = env.get(OPERATOR_KEY_VARIABLE) or ""
    # White space around a key is not part of it (see ``_gate`` and ``_run``).
    operator_key = raw_operator_key.strip()
    hermes_key = (env.get(HERMES_KEY_VARIABLE) or "").strip()
    problems: list[str] = []
    if operator_key and operator_key != raw_operator_key:
        # Common when the key is read from a file that ends with a line break.
        problems.append(
            f"{OPERATOR_KEY_VARIABLE} has white space around it; the white space is "
            "ignored and the key is used without it"
        )
    if hermes_key and not _header_safe(hermes_key):
        problems.append(
            f"{HERMES_KEY_VARIABLE} has a control character or a character outside ASCII; "
            "no job can be forwarded"
        )
    if len(operator_key) < MIN_OPERATOR_KEY_CHARS:
        problems.append(
            f"{OPERATOR_KEY_VARIABLE} is not set or is shorter than "
            f"{MIN_OPERATOR_KEY_CHARS} characters; "
            "every request that reaches the key check gets HTTP 503"
        )
    elif operator_key == hermes_key:
        problems.append(
            f"{OPERATOR_KEY_VARIABLE} has the same value as {HERMES_KEY_VARIABLE}; "
            "every request that reaches the key check gets HTTP 503"
        )
    if not hermes_key:
        problems.append(f"{HERMES_KEY_VARIABLE} is not set; no job can be forwarded")
    return tuple(problems)


class RateLimiter:
    """At most ``limit`` admitted requests in any ``window_seconds``."""

    def __init__(self, limit: int, window_seconds: float, clock: Callable[[], float]) -> None:
        self._limit = limit
        self._window = window_seconds
        self._clock = clock
        self._admitted: deque[float] = deque()
        self._lock = threading.Lock()

    def admit(self) -> float:
        """Admit a request and return 0.0, or return the seconds to wait."""
        with self._lock:
            now = self._clock()
            while self._admitted and now - self._admitted[0] >= self._window:
                self._admitted.popleft()
            if len(self._admitted) >= self._limit:
                return self._admitted[0] + self._window - now
            self._admitted.append(now)
            return 0.0


class _ReplyBytes:
    """Lets ``http.client`` parse a reply that is already in memory."""

    def __init__(self, data: bytes) -> None:
        self._data = data

    def makefile(self, *_args: object, **_kwargs: object) -> io.BytesIO:
        return io.BytesIO(self._data)


def _reply_complete(data: bytes | bytearray) -> bool:
    head, separator, body = bytes(data).partition(b"\r\n\r\n")
    if not separator:
        return False
    length = _CONTENT_LENGTH.search(head)
    return length is not None and len(body) >= int(length.group(1))


def forward_to_hermes(settings: Settings, job_id: str, hermes_key: str) -> ForwardResult:
    """Ask Hermes on loopback to run one job. One time limit covers the whole exchange.

    The request has no body, so Hermes gets no prompt text: the route would
    take a ``prompt`` from a JSON body (``_handle_run_job`` in the pinned
    ``gateway/platforms/api_server.py``) and takes nothing else, and this
    function has no parameter that could hold one. A redirect is not
    followed. Raises ``OSError`` when Hermes cannot be reached, so nothing was
    sent; ``NoReplyError`` when the connection was made and the time limit or a
    connection error came before a complete reply; ``ValueError`` when the
    reply is not HTTP or is too large.
    """
    deadline = time.monotonic() + settings.hermes_timeout_seconds
    address = (settings.hermes_host, settings.hermes_port)
    host = f"[{address[0]}]" if ":" in address[0] else address[0]
    request = (
        f"POST /api/jobs/{job_id}/run HTTP/1.1\r\n"
        f"Host: {host}:{address[1]}\r\n"
        f"Authorization: Bearer {hermes_key}\r\n"
        "Accept: application/json\r\n"
        "Content-Length: 0\r\n"
        "Connection: close\r\n"
        "\r\n"
    ).encode("ascii")
    received = bytearray()
    with socket.create_connection(address, timeout=settings.hermes_timeout_seconds) as connection:
        # From here on bytes of the request may have reached Hermes.
        try:
            connection.settimeout(max(deadline - time.monotonic(), 0.001))
            connection.sendall(request)
            while not _reply_complete(received):
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError("no complete reply inside the time limit")
                connection.settimeout(left)
                chunk = connection.recv(65536)
                if not chunk:
                    break
                received.extend(chunk)
                if len(received) > MAX_HERMES_REPLY_BYTES:
                    raise ValueError("reply too large")
        except OSError as error:
            raise NoReplyError(type(error).__name__) from error
    response = http.client.HTTPResponse(cast(socket.socket, _ReplyBytes(bytes(received))))
    try:
        response.begin()
        status = response.status
        body = response.read() if status == 200 else b""
    except (http.client.HTTPException, OSError) as error:
        raise ValueError("reply is not HTTP") from error
    finally:
        response.close()
    job_returned = False
    if status == 200:
        try:
            payload = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            payload = None
        job_returned = isinstance(payload, dict) and isinstance(payload.get("job"), dict)
    return ForwardResult(status=status, job_returned=job_returned)


def _stamp(wall_seconds: float) -> str:
    """The UTC time of a log line, to the millisecond."""
    whole = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(wall_seconds))
    return f"{whole}.{int(wall_seconds % 1 * 1000):03d}Z"


def _digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8", "surrogatepass")).digest()


def _header_safe(value: str) -> bool:
    """True when the text can stand in one HTTP header line: printable ASCII only."""
    return value.isascii() and value.isprintable()


def _is_json(content_type: str | None) -> bool:
    return (content_type or "").split(";", 1)[0].strip().lower() == "application/json"


class RunNowEndpoint:
    """The endpoint as one callable object; a web server only has to call ``handle``."""

    def __init__(
        self,
        settings: Settings,
        *,
        environ: Mapping[str, str] | None = None,
        log: TextIO | None = None,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        forward: Forward = forward_to_hermes,
    ) -> None:
        self._settings = settings
        self._environ = environ
        self._log = log
        self._forward = forward
        self._clock = clock
        # Used only for the times written into log lines; ``clock`` measures.
        self._wall_clock = wall_clock
        self._limiter = RateLimiter(settings.max_per_window, settings.window_seconds, clock)
        self._log_lock = threading.Lock()
        # Refusals before admission in the current log window (see the module text).
        self._window_started: float | None = None
        self._window_started_wall = 0.0
        self._written_in_window = 0
        self._not_written: dict[str, int] = {}

    def handle(self, method: str, path: str, headers: Mapping[str, str], body: bytes) -> Reply:
        """Answer one request and write its log line. Never raises."""
        started = time.monotonic()
        admitted = False
        job: str | None = None
        extra: dict[str, object] = {}
        try:
            refusal = self._gate(method, path, headers)
            if refusal is None:
                admitted = True
                reply, job, extra = self._run(body)
            else:
                reply = refusal
        except Exception as error:  # noqa: BLE001 - an operator request must get a reply
            # A defect of the endpoint, reached before any forward was started.
            reply = Reply(500, {"error": "internal_error"})
            job, extra = None, {"errorType": type(error).__name__}
        self._record(reply, job, extra, started, admitted)
        return reply

    def refuse(self, status: int, word: str, headers: tuple[tuple[str, str], ...] = ()) -> Reply:
        """A refusal decided by the caller of ``handle`` (the HTTP server), with its log line.

        For a request that never reaches ``handle``: a body above the size
        limit, a request that is not HTTP. Never raises.
        """
        reply = Reply(status, {"error": word}, headers)
        self._record(reply, None, {}, time.monotonic(), False)
        return reply

    def unanswered(self, reason: str, error_type: str | None = None) -> None:
        """The log line of a connection the HTTP server ended without a reply. Never raises.

        ``reason`` is a fixed word of the server, never caller text, and
        ``error_type`` is the type name of an error of the server. The line is
        a refusal before admission, so it is limited like the others.
        """
        record: dict[str, object] = {
            "kind": KIND_REFUSED,
            "job": None,
            "outcome": "refused",
            "reason": reason,
            "statusCode": None,
        }
        label = reason
        if error_type is not None:
            record["errorType"] = error_type
            # Kept in the count as well: a counted defect still names its error.
            label = f"{reason} {error_type}"
        self._log_record(record, limited=True, label=label)

    def close(self) -> None:
        """Write the count of refusals that is still held. For the shutdown of the server."""
        with self._log_lock:
            self._end_window(self._clock())

    def _record(
        self,
        reply: Reply,
        job: str | None,
        extra: dict[str, object],
        started: float,
        admitted: bool,
    ) -> None:
        extra = dict(extra)
        forward_failed = bool(extra.pop("forwardFailed", False))
        word = reply.body.get("error")
        if reply.status == 202:
            kind = KIND_RUN_NOW
        elif word in UNCONFIRMED_WORDS or forward_failed:
            kind = KIND_UNCONFIRMED
        else:
            kind = KIND_REFUSED
        record: dict[str, object] = {"kind": kind, "job": job}
        if kind == KIND_RUN_NOW:
            record.update(source=SOURCE_CRON, trigger=TRIGGER_RUN_NOW, outcome="enqueued")
        elif kind == KIND_UNCONFIRMED:
            record.update(outcome="unknown", reason=word)
        else:
            record.update(outcome="refused", reason=word)
        record.update(statusCode=reply.status, **extra)
        record["latencyMs"] = int((time.monotonic() - started) * 1000)
        self._log_record(
            record,
            limited=kind == KIND_REFUSED and not admitted,
            label=f"{reply.status} {word}",
        )

    def _log_record(self, record: dict[str, object], *, limited: bool, label: str) -> None:
        """Write the line, or count it when it is limited and the window is used up."""
        with self._log_lock:
            now = self._clock()
            if (
                self._window_started is not None
                and now - self._window_started >= REFUSAL_LOG_WINDOW_SECONDS
            ):
                self._end_window(now)
            if not limited:
                self._write(record)
                return
            if self._window_started is None:
                self._window_started = now
                self._window_started_wall = self._wall_clock()
            if self._written_in_window < REFUSAL_LOG_LINES_PER_WINDOW:
                self._written_in_window += 1
                self._write(record)
                return
            if not self._not_written:
                self._write(
                    self._notice(
                        REASON_LOG_PAUSED,
                        limit=REFUSAL_LOG_LINES_PER_WINDOW,
                        windowStarted=_stamp(self._window_started_wall),
                    )
                )
            if label not in self._not_written and len(self._not_written) >= MAX_COUNT_LABELS:
                label = COUNT_LABEL_OTHER
            self._not_written[label] = self._not_written.get(label, 0) + 1

    def _end_window(self, now: float) -> None:
        """Write the summary of the window, if anything was counted. Holds the log lock.

        The summary can be written long after the refusals it counts, so it
        carries the time span they fall in: from the first refusal of the
        window to the end of the window, or to ``now`` when that is earlier.
        """
        counted = dict(sorted(self._not_written.items()))
        started, started_wall = self._window_started, self._window_started_wall
        self._window_started, self._written_in_window, self._not_written = None, 0, {}
        if counted and started is not None:
            lasted = min(max(now - started, 0.0), float(REFUSAL_LOG_WINDOW_SECONDS))
            notice = self._notice(
                REASON_LOG_SUMMARY,
                count=sum(counted.values()),
                byReason=counted,
                windowStarted=_stamp(started_wall),
                windowEnded=_stamp(started_wall + lasted),
            )
            self._write(notice)

    @staticmethod
    def _notice(reason: str, **fields: object) -> dict[str, object]:
        """A line about the refusal log itself. Not a request: it has no status code."""
        return {
            "kind": KIND_REFUSED,
            "job": None,
            "outcome": "refused",
            "reason": reason,
            **fields,
            "windowSeconds": REFUSAL_LOG_WINDOW_SECONDS,
        }

    def _gate(self, method: str, path: str, headers: Mapping[str, str]) -> Reply | None:
        """The refusal of a request that is not admitted; None for an admitted request."""
        lowered = {name.lower(): value for name, value in headers.items()}
        if path != PATH:
            return Reply(404, {"error": "not_found"})
        if method != "POST":
            return Reply(405, {"error": "method_not_allowed"}, (("Allow", "POST"),))
        # A web page can post to another origin without asking only with an
        # Origin header and a media type other than JSON; both are refused.
        if "origin" in lowered:
            return Reply(403, {"error": "browser_request_refused"})
        if not _is_json(lowered.get("content-type")):
            return Reply(415, {"error": "json_required"})

        env = os.environ if self._environ is None else self._environ
        # White space around a key is not part of it. The presented key is
        # stripped as well, so a stored key with a line break at its end would
        # otherwise match nothing. The length rule and the rule that the two
        # keys differ apply to the keys without it.
        operator_key = (env.get(OPERATOR_KEY_VARIABLE) or "").strip()
        hermes_key = (env.get(HERMES_KEY_VARIABLE) or "").strip()
        if len(operator_key) < MIN_OPERATOR_KEY_CHARS or operator_key == hermes_key:
            return Reply(503, {"error": "operator_key_not_configured"})
        scheme, _, token = (lowered.get("authorization") or "").partition(" ")
        # The scheme name is case-insensitive in HTTP; the key is matched exactly.
        presented = token.strip() if scheme.lower() == "bearer" else ""
        # Digests of both sides: equal length whatever was sent, and any text is accepted.
        if not hmac.compare_digest(_digest(presented), _digest(operator_key)):
            return Reply(401, {"error": "invalid_operator_key"}, (("WWW-Authenticate", "Bearer"),))

        wait = self._limiter.admit()
        if wait > 0:
            retry_after = (("Retry-After", str(max(1, math.ceil(wait)))),)
            return Reply(429, {"error": "rate_limited"}, retry_after)
        return None

    def _run(self, body: bytes) -> tuple[Reply, str | None, dict[str, object]]:
        """Answer an admitted request: the right key, inside the rate limit."""
        none: dict[str, object] = {}
        env = os.environ if self._environ is None else self._environ
        # Hermes strips the token it is given (``_check_auth`` in the pinned
        # ``gateway/platforms/api_server.py``), so white space around the key is not sent.
        hermes_key = (env.get(HERMES_KEY_VARIABLE) or "").strip()
        name = self._job_name(body)
        if name is None:
            return Reply(400, {"error": "invalid_request"}), None, none
        job_id = self._settings.jobs.get(name)
        if job_id is None:
            # The name is caller text and is not logged.
            return Reply(404, {"error": "unknown_job"}), None, none
        if not hermes_key or not _header_safe(hermes_key):
            # Also a key with a line break in it: it would add lines to the request to Hermes.
            return Reply(503, {"error": "hermes_key_not_configured", "job": name}), name, none

        try:
            result = self._forward(self._settings, job_id, hermes_key)
        except ValueError as error:
            extra: dict[str, object] = {"errorType": type(error).__name__}
            return Reply(502, {"error": "hermes_reply_unreadable", "job": name}), name, extra
        except NoReplyError as error:
            # Sent, not answered: the job may have been scheduled.
            extra = {"errorType": error.cause_name}
            return Reply(504, {"error": "hermes_no_reply", "job": name}), name, extra
        except OSError as error:
            extra = {"errorType": type(error).__name__}
            return Reply(503, {"error": "hermes_unavailable", "job": name}), name, extra
        except Exception as error:  # noqa: BLE001 - a defect must not look like a Hermes outage
            # The forward had started, so nothing is known about the job.
            extra = {"errorType": type(error).__name__, "forwardFailed": True}
            return Reply(500, {"error": "internal_error", "job": name}), name, extra
        extra = {"hermesStatus": result.status}
        if result.status != 200:
            reply = Reply(
                502, {"error": "hermes_refused", "job": name, "hermesStatus": result.status}
            )
            return reply, name, extra
        if not result.job_returned:
            return Reply(502, {"error": "hermes_reply_unreadable", "job": name}), name, extra
        reply = Reply(202, {"status": "enqueued", "job": name, "trigger": TRIGGER_RUN_NOW})
        return reply, name, extra

    @staticmethod
    def _job_name(body: bytes) -> str | None:
        """The job name of a body that is exactly ``{"job": "<name>"}``, else None."""
        if len(body) > MAX_BODY_BYTES:
            return None
        try:
            payload = json.loads(body.decode("ascii"))
        except (ValueError, UnicodeDecodeError, RecursionError):
            return None
        if not isinstance(payload, dict) or set(payload) != {"job"}:
            return None
        name = payload["job"]
        return name if isinstance(name, str) else None

    def _write(self, record: dict[str, object]) -> None:
        line = json.dumps(
            {"ts": _stamp(self._wall_clock()), "component": COMPONENT, **record},
            separators=(",", ":"),
            ensure_ascii=True,
        )
        # The caller holds the log lock.
        stream = self._log if self._log is not None else sys.stdout
        try:
            stream.write(line + "\n")
            stream.flush()
        except (OSError, ValueError):
            # A closed or broken log stream must not break the request.
            pass
