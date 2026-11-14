"""HTTP front end of the routing proxy (``ThreadingHTTPServer``).

Endpoints:

- ``POST /responses`` and ``/v1/responses``: routed model calls.
- ``GET /models`` and ``/v1/models``: relayed to the cloud, static on failure.
- ``GET /health``: status without secrets.
- ``POST /admin/simulate-429`` and ``GET /admin/state``: behind the admin gate.
- ``POST /admin/source``: reports of the assistant plugin (session id and
  platform, helper task name; ADR 0034 item D8). Behind the admin gate, and
  also only on a loopback address of this host and only as
  ``application/json``; the body is small and is never logged.
- Everything else, including the local-server detection probes Hermes sends
  (``/api/tags``, ``/api/show``, ``/api/v1/models``, ``/props``, ``/v1/props``,
  ``/version``), is answered at once with a JSON 404 and never relayed.

The admin gate (ADR 0046 point 8). The three ``/admin/`` endpoints have no
authentication. A request to one of them is refused with 403, before any body
is read, unless all of this holds:

- the peer is a loopback address and no forwarding header is present;
- there is no ``Origin`` header. A browser names the sending page there on
  every POST and on every CORS fetch to another origin, and no client of
  these endpoints sends one, so a web page cannot switch the simulation or
  post a report. A plain GET from another page (an image, a script, a
  navigation) carries no ``Origin``: the gate lets it through to
  ``/admin/state``. It changes nothing here, and what keeps the page from
  reading the answer is the same-origin rule of the browser, not this gate;
- exactly one ``Host`` header names this host by a loopback name
  (``localhost``, an address in 127.0.0.0/8 or ``[::1]``, with or without a
  port; ``a3_router.sources.is_loopback_host``). A page that reached the proxy
  by DNS rebinding sends the name it was loaded from, so it cannot read the
  state either.

The gate keeps a web page out. It does not keep another process of this host
out: such a process can send any header it likes. The model paths have no
``Host`` rule, because a deployment may put another name in front of them.

Slow and oversized requests. Every connection has an idle time
(``IDLE_TIMEOUT_SECONDS``) for each read and write, so a request head or a
body that stops arriving ends the connection instead of holding its thread
for ever. An admin POST must state its length in one plain ``Content-Length``
header (411 otherwise), may hold ``MAX_ADMIN_BODY_BYTES`` at most (413) and
has ``ADMIN_BODY_SECONDS`` in all for its body (408). The idle time does not
bound the wait for an upstream, and a client that keeps sending slowly can
still hold a model request for as long as it keeps sending.

Refused requests are counted under fixed names (``GateTally``), shown under
``gateRefusals`` of ``/admin/state``, and reported on standard error in one
line per interval at most, never one line per request. What a burst added
after its line is written when the interval ends, or when the server closes.
"""

from __future__ import annotations

import ipaddress
import json
import sys
import threading
import time
from collections.abc import Callable, Iterable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Protocol

from a3_router import synth
from a3_router.config import Settings
from a3_router.logs import JsonLogger
from a3_router.service import JSON_TYPE, SSE_TYPE, Reply, RouterService, error_reply, json_reply
from a3_router.sources import MAX_REPORT_BYTES, SOURCE_REPORT_PATH, is_loopback_host

RESPONSES_PATHS = frozenset({"/responses", "/v1/responses"})
MODELS_PATHS = frozenset({"/models", "/v1/models"})
HEALTH_PATH = "/health"
ADMIN_STATE_PATH = "/admin/state"
ADMIN_SIMULATE_PATH = "/admin/simulate-429"
MAX_BODY_BYTES = 64 * 1024 * 1024
# The switch body is {"on": true}; a report is two or three short strings.
MAX_ADMIN_BODY_BYTES = MAX_REPORT_BYTES
# How long one read or write on a client connection may wait. It also ends a
# kept connection that sends no new request. The pinned Hermes drops an idle
# connection to its model endpoint after 20 seconds (agent/process_bootstrap.py:291,
# keepalive_expiry=20.0), so with a longer time here the client closes first.
IDLE_TIMEOUT_SECONDS = 60.0
# The whole body of an admin request: a few bytes from a client on this host.
ADMIN_BODY_SECONDS = 5.0
REFUSAL_LINE_INTERVAL_SECONDS = 60.0
_CLIENT_GONE = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError)

# The names a refused request is counted under: the status and the rule.
REFUSED_PEER = "403_peer"
REFUSED_ORIGIN = "403_origin"
REFUSED_HOST = "403_host"
REFUSED_BODY_TIMEOUT = "408_body_timeout"
REFUSED_LENGTH = "411_length_required"
REFUSED_TOO_LARGE = "413_too_large"
REFUSED_CONTENT_TYPE = "415_content_type"
REFUSAL_NAMES = (
    REFUSED_PEER,
    REFUSED_ORIGIN,
    REFUSED_HOST,
    REFUSED_BODY_TIMEOUT,
    REFUSED_LENGTH,
    REFUSED_TOO_LARGE,
    REFUSED_CONTENT_TYPE,
)
# A handler that ended because its client went away; not a refusal.
CLIENT_GONE = "client_gone"
TALLY_NAMES = (*REFUSAL_NAMES, CLIENT_GONE)


def is_loopback_address(address: str) -> bool:
    """True for 127.0.0.0/8, ::1 and their IPv4-mapped forms."""
    try:
        parsed = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    mapped = getattr(parsed, "ipv4_mapped", None)
    return bool((mapped or parsed).is_loopback)


def admin_allowed(client_address: str, header_names: Iterable[str]) -> bool:
    """Admin endpoints need a loopback peer and no sign of a forwarding proxy."""
    forwarded = any(name.lower() in ("x-forwarded-for", "forwarded") for name in header_names)
    return is_loopback_address(client_address) and not forwarded


def source_report_allowed(
    client_address: str, local_address: str, header_names: Iterable[str]
) -> bool:
    """The source endpoint is for a caller on this host, reached over loopback.

    On top of the admin rule the connection must have come in on a loopback
    address of this host, so a proxy that listens on every address still
    serves the endpoint on loopback only.
    """
    return admin_allowed(client_address, header_names) and is_loopback_address(local_address)


def host_header_allowed(values: list[str] | None) -> bool:
    """True when a request has exactly one ``Host`` header and it is a loopback name."""
    return values is not None and len(values) == 1 and is_loopback_host(values[0])


def is_json_content_type(value: str | None) -> bool:
    """True when the media type of a ``Content-Type`` value is ``application/json``.

    A web page can post ``text/plain``, form and multipart bodies to another
    origin without asking first; it cannot post this type that way.
    """
    return (value or "").split(";", 1)[0].strip().lower() == "application/json"


def _stderr_line(line: str) -> None:
    try:
        print(line, file=sys.stderr, flush=True)
    except (OSError, ValueError):
        # Standard error is closed or full; the count is kept either way.
        pass


class _Timer(Protocol):
    def cancel(self) -> None: ...


def _daemon_timer(seconds: float, call: Callable[[], None]) -> _Timer:
    """Run ``call`` once after ``seconds`` on a thread that does not keep the process alive."""
    timer = threading.Timer(max(seconds, 0.0), call)
    timer.daemon = True
    timer.start()
    return timer


class GateTally:
    """Refused requests and vanished clients under fixed names, and one line for many.

    Each name of ``TALLY_NAMES`` has a whole number that only grows. An event
    writes no line of its own: the first one writes a line with the totals so
    far, and after that at most one line is written per interval. An event
    that arrives inside the interval of the last line starts one timer for the
    rest of that interval, and the timer writes the totals then, so the last
    line after a burst holds the whole burst without a further event.
    ``flush`` writes what was counted since the last line, and ``close`` stops
    the timer and does the same. So a flood of refused requests grows standard
    error by one line per interval, and no line holds anything a request sent.

    ``start_timer(seconds, call)`` runs ``call`` once after ``seconds`` and
    returns an object with ``cancel``. A timer that cannot be started is done
    without: the counts are kept and the next event or ``close`` writes them.
    """

    def __init__(
        self,
        interval_seconds: float = REFUSAL_LINE_INTERVAL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
        write: Callable[[str], None] = _stderr_line,
        start_timer: Callable[[float, Callable[[], None]], _Timer] = _daemon_timer,
    ) -> None:
        self._interval = interval_seconds
        self._clock = clock
        self._write = write
        self._start_timer = start_timer
        self._lock = threading.Lock()
        self._counts = dict.fromkeys(TALLY_NAMES, 0)
        self._unreported = 0
        self._last_line: float | None = None
        self._timer: _Timer | None = None
        self._closed = False

    def note(self, name: str) -> None:
        """Count one event; a name outside ``TALLY_NAMES`` is ignored."""
        with self._lock:
            if name not in self._counts:
                return
            self._counts[name] += 1
            self._unreported += 1
            line = self._line_or_timer(self._clock())
        if line is not None:
            self._write(line)

    def flush(self) -> None:
        """Write the totals if anything was counted since the last line."""
        with self._lock:
            line = self._take_line(self._clock()) if self._unreported else None
        if line is not None:
            self._write(line)

    def close(self) -> None:
        """Stop the timer and write what was counted since the last line."""
        with self._lock:
            self._closed = True
            timer, self._timer = self._timer, None
        if timer is not None:
            try:
                timer.cancel()
            except Exception:  # a timer that cannot be stopped must not stop the close
                pass
        self.flush()

    def _line_or_timer(self, now: float) -> str | None:
        """The line to write now, or None with a timer running for the rest of the interval.

        Called with the lock held and something counted since the last line.
        """
        waited = None if self._last_line is None else now - self._last_line
        if waited is None or waited >= self._interval:
            return self._take_line(now)
        if self._timer is None and not self._closed:
            try:
                self._timer = self._start_timer(self._interval - waited, self._timer_fired)
            except Exception:  # no thread to be had: the next event or close writes the line
                self._timer = None
        return None

    def _timer_fired(self) -> None:
        with self._lock:
            self._timer = None
            if self._closed or not self._unreported:
                return
            # A line written since the timer started moves the next one on.
            line = self._line_or_timer(self._clock())
        if line is not None:
            self._write(line)

    def counts(self) -> dict[str, int]:
        with self._lock:
            return dict(self._counts)

    def _take_line(self, now: float) -> str:
        self._last_line = now
        self._unreported = 0
        totals = " ".join(f"{name}={count}" for name, count in self._counts.items() if count)
        return f"a3-router: requests refused or dropped since the start: {totals}"


class RouterServer(ThreadingHTTPServer):
    """The listening server; owns the ``RouterService``."""

    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64

    def __init__(self, settings: Settings, service: RouterService) -> None:
        self.service = service
        self.gate = GateTally()
        super().__init__((settings.host, settings.port), RouterHandler)
        service.start_flusher()

    def server_close(self) -> None:
        """Close the socket, then write the flush line of every turn still open.

        The refusals counted since the last aggregated line are written last.
        """
        super().server_close()
        self.service.stop()
        self.gate.close()

    def handle_error(self, request: object, client_address: object) -> None:
        error = sys.exc_info()[1]
        if isinstance(error, _CLIENT_GONE):
            # A client that reset or left its connection can do so as often as
            # it likes: counted, and reported with the refusals, not line by line.
            self.gate.note(CLIENT_GONE)
            return
        # Type name only: a traceback or message could carry request content.
        print(f"a3-router: handler error {type(error).__name__}", file=sys.stderr, flush=True)


class RouterHandler(BaseHTTPRequestHandler):
    """Maps HTTP requests onto ``RouterService`` calls."""

    protocol_version = "HTTP/1.1"
    server_version = "a3-router"
    sys_version = ""
    server: RouterServer

    def setup(self) -> None:
        super().setup()
        # Every read and write on the accepted socket waits this long at most.
        self.connection.settimeout(IDLE_TIMEOUT_SECONDS)

    def log_message(self, format: str, *args: object) -> None:
        """Silence the default access log; routing events go to the JSON log."""

    def do_GET(self) -> None:
        path, _, query = self.path.partition("?")
        service = self.server.service
        if path == HEALTH_PATH:
            self._send(json_reply(200, service.health()))
        elif path in MODELS_PATHS:
            self._send(service.handle_models(self.headers.items(), query))
        elif path == ADMIN_STATE_PATH:
            if self._admin_gate():
                self._send(json_reply(200, self._admin_report(service.admin_state())))
        else:
            self._send(error_reply(404, "Not found.", "not_found"))

    def do_POST(self) -> None:
        path = self.path.partition("?")[0]
        if path == SOURCE_REPORT_PATH:
            self._source_report()
            return
        if path == ADMIN_SIMULATE_PATH:
            self._simulate_switch()
            return
        body = self._read_body()
        if body is None:
            return
        service = self.server.service
        if path in RESPONSES_PATHS:
            try:
                reply = service.handle_responses(self.headers.items(), body)
            except Exception as error:  # never answer a model call with a crash
                service.state.count("internal_errors")
                print(f"a3-router: internal error {type(error).__name__}", file=sys.stderr)
                reply = _fallback_reply(body)
            self._send(reply)
        else:
            self._send(error_reply(404, "Not found.", "not_found"))

    def _simulate_switch(self) -> None:
        """Switch the rate-limit simulation; every refusal comes before the body is read."""
        if not self._admin_gate():
            return
        body = self._read_body(MAX_ADMIN_BODY_BYTES, admin=True)
        if body is not None:
            self._send(self._simulate(body))

    def _simulate(self, body: bytes) -> Reply:
        try:
            payload = json.loads(body)
        except ValueError:
            payload = None
        if not isinstance(payload, dict) or not isinstance(payload.get("on"), bool):
            return error_reply(400, 'Expected a JSON body {"on": true} or {"on": false}.')
        report = self.server.service.set_simulate_429(payload["on"])
        return json_reply(200, self._admin_report(report))

    def _admin_report(self, report: dict[str, object]) -> dict[str, object]:
        """Add what only the front end and the source table count to the admin state."""
        counts = self.server.gate.counts()
        report["sourceTallies"] = self.server.service.sources.tallies()
        report["gateRefusals"] = {name: counts[name] for name in REFUSAL_NAMES}
        report["clientsGone"] = counts[CLIENT_GONE]
        return report

    def _source_report(self) -> None:
        """Take one report of the assistant plugin; every refusal comes before the body is read."""
        if not self._admin_gate(source=True):
            return
        if not is_json_content_type(self.headers.get("Content-Type")):
            self._refuse(
                REFUSED_CONTENT_TYPE, error_reply(415, "A report is sent as application/json.")
            )
            return
        body = self._read_body(MAX_REPORT_BYTES, admin=True)
        if body is None:
            return
        try:
            reply = self.server.service.handle_source_report(body)
        except Exception as error:  # a report must never take the proxy down
            print(f"a3-router: source report error {type(error).__name__}", file=sys.stderr)
            reply = error_reply(500, "The report could not be stored.", "internal_error")
        self._send(reply)

    def _admin_gate(self, source: bool = False) -> bool:
        """Apply the admin gate (module docstring); a refused request is answered here."""
        peer = str(self.client_address[0])
        if source:
            try:
                local_address = str(self.connection.getsockname()[0])
            except OSError:
                local_address = ""
            allowed = source_report_allowed(peer, local_address, self.headers.keys())
            subject = "The source endpoint accepts"
        else:
            allowed = admin_allowed(peer, self.headers.keys())
            subject = "Admin endpoints accept"
        if not allowed:
            name, message = REFUSED_PEER, f"{subject} loopback clients only."
        elif self.headers.get("Origin") is not None:
            # A browser names the page that sent the request; no admin client sends one.
            name, message = REFUSED_ORIGIN, "Admin endpoints do not answer a web page."
        elif not host_header_allowed(self.headers.get_all("Host")):
            name, message = REFUSED_HOST, "Admin endpoints are addressed by a loopback name."
        else:
            return True
        self._refuse(name, error_reply(403, message, "forbidden"))
        return False

    def _refuse(self, name: str, reply: Reply) -> None:
        """Answer a request that is not served, count it and give up the connection."""
        # A body may be left unread, so the connection cannot be used again.
        self.close_connection = True
        self.server.gate.note(name)
        self._send(reply)

    def _read_body(self, limit: int = MAX_BODY_BYTES, admin: bool = False) -> bytes | None:
        """Read the request body; reply and return None when it cannot be read.

        An admin request states its length in one plain ``Content-Length``
        header and has ``ADMIN_BODY_SECONDS`` in all for its body. On the other
        paths a request without the header has no body, as before, and every
        read has the idle time of the connection.
        """
        length = self._declared_length(strict=admin)
        if length is None:
            self._refuse(REFUSED_LENGTH, error_reply(411, "A Content-Length header is required."))
            return None
        if length > limit:
            self._refuse(REFUSED_TOO_LARGE, error_reply(413, "The request body is too large."))
            return None
        try:
            return self._read_exactly(length, ADMIN_BODY_SECONDS if admin else None)
        except TimeoutError:
            self._refuse(
                REFUSED_BODY_TIMEOUT, error_reply(408, "The request body did not arrive in time.")
            )
            return None

    def _declared_length(self, strict: bool) -> int | None:
        """The body length a request states; None when it states none that can be used."""
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
            return None
        values = self.headers.get_all("Content-Length") or []
        if strict:
            # One header of digits only: no sign, no second header to disagree with.
            text = values[0].strip(" \t") if len(values) == 1 else ""
            if not (text.isascii() and text.isdigit()):
                return None
            return int(text) if len(text) <= 18 else sys.maxsize
        try:
            length = int(values[0] or 0) if values else 0
        except ValueError:
            return None
        return length if length >= 0 else None

    def _read_exactly(self, length: int, seconds: float | None) -> bytes:
        """Read ``length`` body bytes, or fewer when the client closes early.

        ``seconds`` is the time for the whole body; None leaves each read to
        the idle time of the connection. Raises ``TimeoutError``.
        """
        if not length:
            return b""
        if seconds is None:
            return self.rfile.read(length)
        deadline = time.monotonic() + seconds
        pieces: list[bytes] = []
        remaining = length
        try:
            while remaining:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError
                self.connection.settimeout(left)
                piece = self.rfile.read1(remaining)
                if not piece:
                    break
                pieces.append(piece)
                remaining -= len(piece)
        finally:
            self.connection.settimeout(IDLE_TIMEOUT_SECONDS)
        return b"".join(pieces)

    def _send(self, reply: Reply) -> None:
        """Write a reply; a streaming reply uses chunked transfer encoding."""
        client_gone = False
        try:
            if reply.streaming:
                self._send_head(reply)
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                for chunk in reply.chunks:
                    if chunk:
                        self.wfile.write(b"%x\r\n%b\r\n" % (len(chunk), chunk))
                        self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
            else:
                body = b"".join(reply.chunks)
                self._send_head(reply)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            self.wfile.flush()
        except _CLIENT_GONE:
            client_gone = True
            self.close_connection = True
        finally:
            reply.close(client_gone)

    def _send_head(self, reply: Reply) -> None:
        self.send_response(reply.status)
        self.send_header("Content-Type", reply.content_type)
        for name, value in reply.headers:
            self.send_header(name, value)


def _fallback_reply(body: bytes) -> Reply:
    """The synthetic unavailable answer, for an unexpected internal error."""
    try:
        parsed = json.loads(body)
    except ValueError:
        parsed = None
    if isinstance(parsed, dict) and parsed.get("stream") is True:
        return Reply(200, SSE_TYPE, [synth.build_sse()], streaming=True)
    return Reply(200, JSON_TYPE, [synth.build_json()])


def build_server(settings: Settings, logger: JsonLogger | None = None) -> RouterServer:
    """Create the service and bind the listening socket (raises ``OSError`` if it cannot)."""
    return RouterServer(settings, RouterService(settings, logger))
