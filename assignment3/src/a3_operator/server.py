"""A small loopback HTTP server for the run-now endpoint.

It exists so the endpoint can be used and tested before the web UI is built.
It reads a bounded request, calls ``RunNowEndpoint.handle`` and writes the
reply. It changes no rule of ``handle`` and adds only the limits of the
connection listed below, which ``handle`` cannot apply because it sees a
parsed request. A request the server answers without calling ``handle`` (too
large, too slow, not HTTP, unknown method, a ``Host`` header that does not
name loopback) gets the same JSON reply shape and its log line through
``RunNowEndpoint.refuse``; a connection it ends without a reply gets its line
through ``RunNowEndpoint.unanswered``. Another server that mounts ``handle``
has none of these limits and must bring its own.

What the server limits, because a caller on loopback needs no key to connect:

- One time limit (``READ_TIMEOUT_SECONDS``) covers the request line, the
  headers and the body together, so a request that trickles in is cut.
- A request of more than ``MAX_REQUEST_BYTES`` in all is refused.
- At most ``MAX_OPEN_CONNECTIONS`` connections are served at a time; a further
  one is closed without a reply and counted in the log.
- A ``Host`` header on a POST must name loopback: a web page that points its
  own name at 127.0.0.1 sends its own name there.
- Writing the reply has a time limit of its own (``READ_TIMEOUT_SECONDS``),
  whatever the reads left on the socket.
- Nothing is written to standard error for a connection that breaks.
"""

from __future__ import annotations

import io
import json
import re
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from a3_operator.run_now import (
    MAX_BODY_BYTES,
    Reply,
    RunNowEndpoint,
    Settings,
    is_loopback_literal,
)

# For the whole request: request line, headers and body.
READ_TIMEOUT_SECONDS = 10
# Request line, headers and body together. A request of the documented shape is
# under 2 KiB.
MAX_REQUEST_BYTES = 16 * 1024
MAX_OPEN_CONNECTIONS = 16
# A Content-Length with more digits is above the size limit whatever its value;
# it is not converted, which keeps ``int`` away from its limit on digits.
_MAX_LENGTH_DIGITS = 9

_HOST = re.compile(r"(localhost|\[[0-9a-f:.]+\]|[0-9.]+)(?::[0-9]{1,5})?", re.I)


def names_loopback(host: str) -> bool:
    """True when a ``Host`` header value is ``localhost`` or a literal loopback address."""
    match = _HOST.fullmatch(host.strip())
    if match is None:
        return False
    name = match.group(1).strip("[]").lower()
    return name == "localhost" or is_loopback_literal(name)


class _BoundedReader(io.RawIOBase):
    """The bytes of one request, under one deadline and one size limit."""

    def __init__(self, connection: socket.socket, deadline: float) -> None:
        self._connection = connection
        self._deadline = deadline
        self._left = MAX_REQUEST_BYTES
        self.too_large = False

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: Any) -> int:
        if self._left <= 0:
            # More was asked for than the limit allows: the request ends here.
            self.too_large = True
            return 0
        left = self._deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("the request did not arrive inside the time limit")
        self._connection.settimeout(left)
        with memoryview(buffer) as view:
            count = self._connection.recv_into(view[: self._left])
        self._left -= count
        return count


class OperatorServer(ThreadingHTTPServer):
    """The listening server; owns the endpoint object."""

    daemon_threads = True
    allow_reuse_address = True
    # Connections the system holds until the accept loop takes them. With the
    # default of 5, a burst is refused by the system before the server sees
    # it (seen on macOS as a reset of the connect), and such a connection is
    # neither served nor counted in the log. Taken connections above
    # ``MAX_OPEN_CONNECTIONS`` are still closed at once.
    request_queue_size = 4 * MAX_OPEN_CONNECTIONS

    def __init__(self, settings: Settings, endpoint: RunNowEndpoint) -> None:
        self.endpoint = endpoint
        self.open_connections = 0
        self._count_lock = threading.Lock()
        if ":" in settings.host:
            self.address_family = socket.AF_INET6
        super().__init__((settings.host, settings.port), OperatorHandler)

    def process_request(self, request: Any, client_address: Any) -> None:
        """Serve the connection on a thread of its own, or close it above the limit."""
        with self._count_lock:
            free = self.open_connections < MAX_OPEN_CONNECTIONS
            if free:
                self.open_connections += 1
        if not free:
            # The line first: when the caller sees the close, it is in the log.
            self.endpoint.unanswered("connection_limit")
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            # No thread was started, so nothing else gives the slot back.
            self._release()
            raise

    def process_request_thread(self, request: Any, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._release()

    def _release(self) -> None:
        with self._count_lock:
            self.open_connections -= 1

    def handle_error(self, request: Any, client_address: Any) -> None:
        """No traceback on standard error: a caller without the key could fill it.

        A connection that breaks is the same as one that is closed: no reply
        and no line. Anything else is a defect of the server and gets a line.
        """
        error = sys.exception()
        if error is not None and not isinstance(error, OSError):
            self.endpoint.unanswered("internal_error", type(error).__name__)


class OperatorHandler(BaseHTTPRequestHandler):
    server: OperatorServer
    # Read in ``setup`` as the time limit for the whole request.
    timeout = READ_TIMEOUT_SECONDS
    server_version = "a3-operator"
    sys_version = ""

    def setup(self) -> None:
        super().setup()
        limit = float(self.timeout or READ_TIMEOUT_SECONDS)
        self._reader = _BoundedReader(self.connection, time.monotonic() + limit)
        self.rfile.close()
        self.rfile = io.BufferedReader(self._reader)

    def log_message(self, format: str, *args: object) -> None:
        """Nothing: the endpoint writes its own log line, without request text."""

    def _serve(self) -> None:
        endpoint = self.server.endpoint
        raw_length = (self.headers.get("Content-Length") or "0").strip()
        if (
            self._reader.too_large
            or "Transfer-Encoding" in self.headers
            or not (raw_length.isascii() and raw_length.isdigit())
        ):
            self._write(endpoint.refuse(400, "invalid_request"))
            return
        if len(raw_length) > _MAX_LENGTH_DIGITS or int(raw_length) > MAX_BODY_BYTES:
            # Refused without reading the body.
            self._write(endpoint.refuse(413, "invalid_request"))
            return
        try:
            body = self.rfile.read(int(raw_length)) if int(raw_length) else b""
        except OSError:
            body = None
        if body is None or len(body) != int(raw_length):
            # The body did not arrive in full inside the time and size limits.
            self._write(endpoint.refuse(400, "invalid_request"))
            return
        # Asked of a POST only. A request line of two words (HTTP/0.9) is a
        # GET, and the base class gives it a plain ``dict`` without ``get_all``.
        hosts = (self.headers.get_all("Host") or []) if self.command == "POST" else []
        if not all(names_loopback(host) for host in hosts):
            # DNS rebinding: the page reaches this port under its own name.
            self._write(endpoint.refuse(403, "browser_request_refused"))
            return
        headers: dict[str, str] = {}
        for name, value in self.headers.items():
            headers.setdefault(name.lower(), value)
        self._write(endpoint.handle(self.command, self.path, headers, body))

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        """Replace the HTML error page of ``http.server`` by the JSON reply, with a log line.

        The base class calls this for a request it cannot parse and for a
        method this class does not define.
        """
        endpoint = self.server.endpoint
        if code == 501:
            self._write(endpoint.refuse(405, "method_not_allowed", (("Allow", "POST"),)))
        else:
            self._write(endpoint.refuse(400, "invalid_request"))

    def _write(self, reply: Reply) -> None:
        data = json.dumps(reply.body, separators=(",", ":"), ensure_ascii=True).encode("ascii")
        self.close_connection = True
        if getattr(self, "request_version", "HTTP/0.9") == "HTTP/0.9":
            # No version was read from the request line. The base class writes
            # no status line and no headers for HTTP/0.9; every reply here has both.
            self.request_version = "HTTP/1.0"
        try:
            # The last read may have left a time limit of almost nothing on the socket.
            self.connection.settimeout(READ_TIMEOUT_SECONDS)
            self.send_response(reply.status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            for name, value in reply.headers:
                self.send_header(name, value)
            self.end_headers()
            if getattr(self, "command", None) != "HEAD":
                # A reply to HEAD has the headers of the reply and no body.
                self.wfile.write(data)
        except OSError:
            # The caller went away; there is nobody to answer.
            pass

    do_GET = _serve  # noqa: N815
    do_HEAD = _serve  # noqa: N815
    do_POST = _serve  # noqa: N815
    do_PUT = _serve  # noqa: N815
    do_PATCH = _serve  # noqa: N815
    do_DELETE = _serve  # noqa: N815
    do_OPTIONS = _serve  # noqa: N815


def build_server(settings: Settings, endpoint: RunNowEndpoint | None = None) -> OperatorServer:
    """Bind the server. Raises ``OSError`` when the address cannot be used."""
    return OperatorServer(settings, endpoint if endpoint is not None else RunNowEndpoint(settings))
