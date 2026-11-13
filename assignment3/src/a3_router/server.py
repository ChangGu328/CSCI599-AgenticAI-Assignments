"""HTTP front end of the routing proxy (``ThreadingHTTPServer``).

Endpoints:

- ``POST /responses`` and ``/v1/responses``: routed model calls.
- ``GET /models`` and ``/v1/models``: relayed to the cloud, static on failure.
- ``GET /health``: status without secrets.
- ``POST /admin/simulate-429`` and ``GET /admin/state``: loopback clients only.
- Everything else, including the local-server detection probes Hermes sends
  (``/api/tags``, ``/api/show``, ``/api/v1/models``, ``/props``, ``/v1/props``,
  ``/version``), is answered at once with a JSON 404 and never relayed.
"""

from __future__ import annotations

import ipaddress
import json
import sys
from collections.abc import Iterable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from a3_router import synth
from a3_router.config import Settings
from a3_router.logs import JsonLogger
from a3_router.service import JSON_TYPE, SSE_TYPE, Reply, RouterService, error_reply, json_reply

RESPONSES_PATHS = frozenset({"/responses", "/v1/responses"})
MODELS_PATHS = frozenset({"/models", "/v1/models"})
HEALTH_PATH = "/health"
ADMIN_STATE_PATH = "/admin/state"
ADMIN_SIMULATE_PATH = "/admin/simulate-429"
MAX_BODY_BYTES = 64 * 1024 * 1024
_CLIENT_GONE = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError)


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


class RouterServer(ThreadingHTTPServer):
    """The listening server; owns the ``RouterService``."""

    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64

    def __init__(self, settings: Settings, service: RouterService) -> None:
        self.service = service
        super().__init__((settings.host, settings.port), RouterHandler)
        service.start_flusher()

    def server_close(self) -> None:
        """Close the socket, then write the flush line of every turn still open."""
        super().server_close()
        self.service.stop()

    def handle_error(self, request: object, client_address: object) -> None:
        # Type name only: a traceback or message could carry request content.
        error = sys.exc_info()[1]
        print(f"a3-router: handler error {type(error).__name__}", file=sys.stderr, flush=True)


class RouterHandler(BaseHTTPRequestHandler):
    """Maps HTTP requests onto ``RouterService`` calls."""

    protocol_version = "HTTP/1.1"
    server_version = "a3-router"
    sys_version = ""
    server: RouterServer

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
            if self._admin_ok():
                self._send(json_reply(200, service.admin_state()))
        else:
            self._send(error_reply(404, "Not found.", "not_found"))

    def do_POST(self) -> None:
        path = self.path.partition("?")[0]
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
        elif path == ADMIN_SIMULATE_PATH:
            if self._admin_ok():
                self._send(self._simulate(body))
        else:
            self._send(error_reply(404, "Not found.", "not_found"))

    def _simulate(self, body: bytes) -> Reply:
        try:
            payload = json.loads(body)
        except ValueError:
            payload = None
        if not isinstance(payload, dict) or not isinstance(payload.get("on"), bool):
            return error_reply(400, 'Expected a JSON body {"on": true} or {"on": false}.')
        return json_reply(200, self.server.service.set_simulate_429(payload["on"]))

    def _admin_ok(self) -> bool:
        if admin_allowed(str(self.client_address[0]), self.headers.keys()):
            return True
        self._send(error_reply(403, "Admin endpoints accept loopback clients only.", "forbidden"))
        return False

    def _read_body(self) -> bytes | None:
        """Read the request body; reply and return None when it cannot be read."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower() or length < 0:
            self.close_connection = True
            self._send(error_reply(411, "A Content-Length header is required."))
            return None
        if length > MAX_BODY_BYTES:
            self.close_connection = True
            self._send(error_reply(413, "The request body is too large."))
            return None
        return self.rfile.read(length) if length else b""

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
