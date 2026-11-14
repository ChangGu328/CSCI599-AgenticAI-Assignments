"""HTTP front end of the broker (``ThreadingHTTPServer``, loopback only).

Endpoints:

- ``POST /v1/call`` with ``Authorization: Bearer <key>`` and a JSON body
  ``{"op": "...", "args": {...}}``: runs one broker operation. The answer is
  the operation's JSON object with status 200, also when the operation
  itself refuses (``"ok": false``).
- ``GET /health``: ``{"ok": true}`` with no key and no detail, for a
  supervisor that only needs to know the process is up.
- Everything else: a JSON 404.

Each connection carries one request and is then closed. The server is local
and low volume, and it means that closing the server leaves no thread behind.
"""

from __future__ import annotations

import hmac
import ipaddress
import json
import sys
import time
from collections.abc import Callable, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from a3_broker.service import OPS, Broker

__all__ = [
    "CALL_PATH",
    "HEALTH_PATH",
    "MAX_BODY_BYTES",
    "BrokerServer",
    "LogSink",
    "make_server",
]

CALL_PATH = "/v1/call"
HEALTH_PATH = "/health"
MAX_BODY_BYTES = 1024 * 1024
# A client that stops sending is dropped after this long.
SOCKET_TIMEOUT_SECONDS = 10.0

# Receives one record per call: op, ok, code, status, latency_ms. Never an
# argument and never a value from the request or the answer.
LogSink = Callable[[Mapping[str, Any]], None]

_KNOWN_OPS = frozenset(OPS)
_CODE_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789_")


def _loopback_host(host: str) -> str | None:
    """The IPv4 loopback address to bind for ``host``, or None when it is not loopback."""
    if host == "localhost":
        return "127.0.0.1"
    try:
        parsed = ipaddress.ip_address(host)
    except ValueError:
        return None
    return host if parsed.version == 4 and parsed.is_loopback else None


def _is_loopback_peer(address: object) -> bool:
    try:
        parsed = ipaddress.ip_address(str(address).split("%", 1)[0])
    except ValueError:
        return False
    mapped = getattr(parsed, "ipv4_mapped", None)
    return bool((mapped or parsed).is_loopback)


def _safe_code(code: object) -> str:
    """An error code for the log: our own short names pass, anything else is hidden."""
    if isinstance(code, str) and 0 < len(code) <= 40 and set(code) <= _CODE_CHARS:
        return code
    return "other"


class BrokerServer(ThreadingHTTPServer):
    """The listening server. Handler threads are joined by ``server_close``."""

    # Not daemon threads: with one request per connection and a socket
    # timeout they end by themselves, and closing the server waits for them.
    daemon_threads = False
    block_on_close = True
    allow_reuse_address = True
    # The plugin may call from several tool threads at once.
    request_queue_size = 64

    def __init__(self, address: tuple[str, int], broker: Broker, log: LogSink | None) -> None:
        self.broker = broker
        self.log = log
        super().__init__(address, BrokerHandler)

    def handle_error(self, request: object, client_address: object) -> None:
        # Type name only: a traceback or a message could carry request content.
        error = sys.exc_info()[1]
        print(f"a3-broker: handler error {type(error).__name__}", file=sys.stderr, flush=True)


class BrokerHandler(BaseHTTPRequestHandler):
    """Maps one HTTP request onto one ``Broker.handle`` call."""

    protocol_version = "HTTP/1.1"
    server_version = "a3-broker"
    sys_version = ""
    timeout = SOCKET_TIMEOUT_SECONDS
    server: BrokerServer

    def log_message(self, format: str, *args: object) -> None:
        """Silence the default access log: it would print request lines."""

    def do_GET(self) -> None:
        if self.path.partition("?")[0] == HEALTH_PATH:
            self._send(200, {"ok": True})
        else:
            self._send(404, _error("not_found", "Not found."))

    def do_POST(self) -> None:
        started = time.perf_counter()
        status, op, answer = self._answer_post()
        # Logged before the reply goes out, so the record of a call exists by
        # the time its caller can act on the answer.
        self._log(op, status, answer, started)
        self._send(status, answer)

    def _answer_post(self) -> tuple[int, str, dict[str, Any]]:
        """Decide the reply: status, operation name (empty before one is known), answer."""
        try:
            length = int(self.headers.get("Content-Length") or "")
        except ValueError:
            length = -1
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower() or length < 0:
            return 411, "", _error("length_required", "A Content-Length header is required.")
        if length > MAX_BODY_BYTES:
            return 413, "", _error("too_large", "The request body is too large.")
        # The body is read before any refusal: closing a socket with unread
        # data resets the connection and the client may never see the reply.
        try:
            body = self.rfile.read(length) if length else b""
        except OSError:
            return 400, "", _error("bad_request", "The request body could not be read.")
        if self.path.partition("?")[0] != CALL_PATH:
            return 404, "", _error("not_found", "Not found.")
        # The socket is bound to loopback already; this is a second check.
        if not _is_loopback_peer(self.client_address[0]):
            return 403, "", _error("forbidden", "The broker accepts loopback clients only.")
        broker = self.server.broker
        if not broker.config.key_configured:
            # No key, so nobody can be authenticated; the broker's own answer
            # to every operation says so and discloses nothing.
            return 200, "", broker.handle("health", {})
        if not self._authorized(broker.config.key):
            return 401, "", _error("unauthorized", "A valid broker key is required.")
        if len(body) != length:
            return 400, "", _error("bad_request", "The request body is incomplete.")
        try:
            payload = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            payload = None
        if not isinstance(payload, dict) or not isinstance(payload.get("op"), str):
            return (
                400,
                "",
                _error("bad_request", 'Expected a JSON body {"op": "...", "args": {...}}.'),
            )
        args = payload.get("args", {})
        if args is None:
            args = {}
        if not isinstance(args, dict):
            return 400, "", _error("bad_request", "args must be a JSON object.")
        op = payload["op"]
        return 200, op, broker.handle(op, args)

    def _authorized(self, key: str) -> bool:
        given = self.headers.get("Authorization") or ""
        # Bytes on both sides: compare_digest refuses non-ASCII text.
        return hmac.compare_digest(
            given.encode("utf-8", "surrogateescape"), f"Bearer {key}".encode()
        )

    def _send(self, status: int, answer: dict[str, Any]) -> None:
        try:
            body = json.dumps(answer, ensure_ascii=True).encode("ascii")
        except (TypeError, ValueError):
            status = 500
            body = json.dumps(_error("internal_error", "The answer could not be encoded.")).encode(
                "ascii"
            )
        self.close_connection = True
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            if status == 401:
                self.send_header("WWW-Authenticate", "Bearer")
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            # The client went away; there is nobody to tell.
            return

    def _log(self, op: str, status: int, answer: dict[str, Any], started: float) -> None:
        sink = self.server.log
        if sink is None:
            return
        error = answer.get("error")
        code = error.get("code") if isinstance(error, dict) else ""
        record = {
            # The name comes from the client: only a known one is repeated.
            "op": op if op in _KNOWN_OPS else ("unknown" if op else ""),
            "ok": answer.get("ok") is True,
            "code": _safe_code(code) if code else "",
            "status": status,
            "latency_ms": round((time.perf_counter() - started) * 1000.0, 1),
        }
        try:
            sink(record)
        except Exception:  # a broken log must not break the call
            return


def _error(code: str, message: str) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message}}


def make_server(
    broker: Broker, host: str = "127.0.0.1", port: int = 0, *, log: LogSink | None = None
) -> ThreadingHTTPServer:
    """Build the server (not yet serving). ``port`` 0 picks a free port.

    Raises ``ValueError`` for a host that is not loopback: the broker holds
    the Google token and must never listen on a reachable address.
    """
    bind_host = _loopback_host(host) if isinstance(host, str) else None
    if bind_host is None:
        raise ValueError("The broker binds loopback addresses only.")
    return BrokerServer((bind_host, port), broker, log)
