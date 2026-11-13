"""HTTP relay to the two model backends, with failure classification.

Both backends are reached with ``http.client`` over a socket this module opens
itself: directly, or through a SOCKS5 proxy (the tailscaled listener) for the
local model, and wrapped in TLS for an ``https`` backend. Process proxy
variables such as ``ALL_PROXY`` are never read.

Before a response is handed to the caller its head is inspected: the HTTP
status, and the first event of an SSE stream (or the JSON body of a
non-streaming reply). That is where failover is still possible, so every
failure found there raises ``UpstreamError``. The error text holds a kind, a
status code and an exception type name only, never request or response content.
"""

from __future__ import annotations

import http.client
import importlib
import json
import socket
import ssl
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from urllib.parse import urlsplit

from a3_router.config import Settings

# Failure kinds (logged as ``errorKind``).
KIND_CONNECT = "connect_failed"
KIND_TIMEOUT = "timeout"
KIND_DROPPED = "connection_dropped"
KIND_RATE_LIMITED = "rate_limited"
KIND_HTTP_STATUS = "http_status"
KIND_STREAM_ERROR = "error_in_stream"
KIND_BAD_RESPONSE = "bad_response"

HEAD_LIMIT_BYTES = 4 * 1024 * 1024
JSON_LIMIT_BYTES = 64 * 1024 * 1024
READ_CHUNK_BYTES = 65536
FAILED_EVENT_TYPES = frozenset({"error", "response.failed"})
# Markers of a failure event, looked for in every relayed chunk.
_FAILED_MARKERS: tuple[bytes, ...] = (
    b"event: error",
    b"event:error",
    b"event: response.failed",
    b"event:response.failed",
    b'"type":"response.failed"',
    b'"type": "response.failed"',
)
_MARKER_OVERLAP = max(len(marker) for marker in _FAILED_MARKERS) - 1
# Output item types that the caller has to execute and answer with one more
# model call. A reply that holds one of them does not end the user turn (ADR
# 0034 item D1). Tool calls the backend runs itself inside the same reply
# (``web_search_call`` and the like) are not listed: no further call follows.
CLIENT_TOOL_CALL_TYPES = frozenset(
    {
        "function_call",
        "custom_tool_call",
        "local_shell_call",
        "shell_call",
        "apply_patch_call",
        "computer_call",
    }
)
EVENT_COMPLETED = "response.completed"
_ITEM_EVENT_TYPES = frozenset({"response.output_item.added", "response.output_item.done"})
# Only events that hold one of these byte strings are parsed.
_TURN_END_MARKERS: tuple[bytes, ...] = (b"response.output_item.", b"response.completed")
# One event larger than this is not inspected; the reply then counts as not final.
TURN_END_EVENT_LIMIT_BYTES = 16 * 1024 * 1024

# Headers that describe one hop and are rebuilt for the upstream connection.
# Accept-Encoding is dropped so that the upstream answers uncompressed and the
# first stream event can be inspected.
HOP_BY_HOP_HEADERS = frozenset(
    {
        "accept-encoding",
        "connection",
        "content-length",
        "host",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "proxy-connection",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)
# Additionally removed on the local route: the laptop never sees a credential
# or an account identifier.
LOCAL_STRIPPED_HEADERS = frozenset(
    {"authorization", "chatgpt-account-id", "originator", "cookie", "x-api-key"}
)


class UpstreamError(Exception):
    """A classified upstream failure. Carries no request or response content.

    ``deadline_cut`` is True when the total deadline of the call chain ended the
    attempt, not a limit of the backend's own (its timeout, its status, its
    connection). Such a failure says nothing about the health of the backend.
    """

    def __init__(
        self,
        kind: str,
        status: int | None = None,
        cause: BaseException | None = None,
        deadline_cut: bool = False,
    ):
        self.kind = kind
        self.status = status
        self.deadline_cut = deadline_cut
        self.cause_type = type(cause).__name__ if cause is not None else ""
        detail = kind
        if status is not None:
            detail += f" status={status}"
        if self.cause_type:
            detail += f" cause={self.cause_type}"
        super().__init__(detail)


@dataclass(frozen=True)
class Endpoint:
    """A parsed upstream base URL."""

    scheme: str
    host: str
    port: int
    base_path: str

    @classmethod
    def parse(cls, url: str) -> Endpoint:
        parts = urlsplit(url)
        scheme = parts.scheme or "http"
        port = parts.port or (443 if scheme == "https" else 80)
        return cls(scheme, parts.hostname or "", port, parts.path.rstrip("/"))

    @property
    def host_header(self) -> str:
        default = 443 if self.scheme == "https" else 80
        host = f"[{self.host}]" if ":" in self.host else self.host
        return host if self.port == default else f"{host}:{self.port}"


@dataclass(frozen=True)
class Timeouts:
    """Seconds allowed to connect, to receive the response head, and between chunks."""

    connect: float
    first_byte: float
    idle: float


# --- sockets --------------------------------------------------------------------


def _recv_exact(sock: socket.socket, count: int) -> bytes:
    data = b""
    while len(data) < count:
        piece = sock.recv(count - len(data))
        if not piece:
            raise ConnectionError("SOCKS5 proxy closed the connection")
        data += piece
    return data


Watch = Callable[[socket.socket], None]


class Watchdog:
    """Ends every wait on a socket when a deadline passes.

    A socket timeout bounds one operation, and a reply head takes several (the
    proxy handshake, the status line, each header line, each chunk). The
    watchdog shuts the watched socket down at the deadline, which ends the
    operation in progress no matter how many came before it. ``deadline`` is a
    ``time.monotonic`` value; ``None`` means there is nothing to enforce.
    """

    def __init__(self, deadline: float | None) -> None:
        self._lock = threading.Lock()
        self._sock: socket.socket | None = None
        self._fired = False
        self._timer: threading.Timer | None = None
        if deadline is not None:
            self._timer = threading.Timer(max(0.0, deadline - time.monotonic()), self._fire)
            self._timer.daemon = True
            self._timer.start()

    @property
    def fired(self) -> bool:
        with self._lock:
            return self._fired

    def watch(self, sock: socket.socket) -> None:
        """Watch ``sock`` from now on (it replaces the socket watched before)."""
        with self._lock:
            self._sock = sock
            fired = self._fired
        if fired:
            _shut_down(sock)

    def cancel(self) -> bool:
        """Stop watching. True when the deadline had already ended the socket."""
        if self._timer is not None:
            self._timer.cancel()
        with self._lock:
            self._sock = None
            return self._fired

    def _fire(self) -> None:
        with self._lock:
            self._fired = True
            sock = self._sock
        if sock is not None:
            _shut_down(sock)


def _shut_down(sock: socket.socket) -> None:
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


def socks5_connect(
    proxy: tuple[str, int], host: str, port: int, timeout: float, watch: Watch | None = None
) -> socket.socket:
    """Open a TCP tunnel to ``host:port`` through a no-auth SOCKS5 proxy.

    The host name is sent to the proxy unresolved (the ``socks5h`` behaviour),
    so tailnet names are resolved by tailscaled, not by the container. ``watch``
    receives the socket as soon as it exists, before the handshake.
    """
    name = host.encode("idna")
    if not 0 < len(name) < 256:
        raise ConnectionError("SOCKS5 host name has an unsupported length")
    sock = socket.create_connection(proxy, timeout=timeout)
    try:
        if watch is not None:
            watch(sock)
        sock.sendall(b"\x05\x01\x00")
        if _recv_exact(sock, 2) != b"\x05\x00":
            raise ConnectionError("SOCKS5 proxy refused the no-auth method")
        sock.sendall(b"\x05\x01\x00\x03" + bytes([len(name)]) + name + port.to_bytes(2, "big"))
        version, reply, _, address_type = _recv_exact(sock, 4)
        if version != 5 or reply != 0:
            raise ConnectionError(f"SOCKS5 connect failed with reply code {reply}")
        if address_type == 1:
            _recv_exact(sock, 4 + 2)
        elif address_type == 4:
            _recv_exact(sock, 16 + 2)
        elif address_type == 3:
            _recv_exact(sock, _recv_exact(sock, 1)[0] + 2)
        else:
            raise ConnectionError("SOCKS5 reply has an unknown address type")
    except BaseException:
        sock.close()
        raise
    return sock


def tls_context() -> ssl.SSLContext:
    """Default verifying TLS context; uses the certifi bundle when it is installed."""
    context = ssl.create_default_context()
    try:
        certifi = importlib.import_module("certifi")
        context.load_verify_locations(cafile=certifi.where())
    except Exception:  # certifi is optional
        pass
    return context


def open_socket(
    endpoint: Endpoint,
    socks5: tuple[str, int] | None,
    timeout: float,
    watch: Watch | None = None,
) -> socket.socket:
    """Connect to an endpoint, optionally through SOCKS5, with TLS for https.

    ``watch`` receives every socket this call creates as soon as it exists, so
    that a watchdog can end the proxy and the TLS handshake as well.
    """
    if socks5 is not None:
        sock = socks5_connect(socks5, endpoint.host, endpoint.port, timeout, watch)
    else:
        sock = socket.create_connection((endpoint.host, endpoint.port), timeout=timeout)
        if watch is not None:
            watch(sock)
    if endpoint.scheme != "https":
        return sock
    try:
        # The handshake is run below, after the TLS socket is being watched.
        tls = tls_context().wrap_socket(
            sock, server_hostname=endpoint.host, do_handshake_on_connect=False
        )
    except BaseException:
        sock.close()
        raise
    try:
        if watch is not None:
            watch(tls)
        tls.do_handshake()
    except BaseException:
        tls.close()
        raise
    return tls


class _RelayConnection(http.client.HTTPConnection):
    """An HTTP connection over a socket supplied by ``opener``."""

    def __init__(self, endpoint: Endpoint, opener: Callable[[], socket.socket]) -> None:
        super().__init__(endpoint.host, endpoint.port)
        self._opener = opener

    def connect(self) -> None:
        self.sock = self._opener()


# --- response head ---------------------------------------------------------------


class FailureScanner:
    """Looks for a failure event anywhere in a relayed SSE stream."""

    def __init__(self) -> None:
        self.failed = False
        self._tail = b""

    def feed(self, chunk: bytes) -> None:
        if self.failed:
            return
        window = self._tail + chunk
        self.failed = any(marker in window for marker in _FAILED_MARKERS)
        self._tail = window[-_MARKER_OVERLAP:]


def _holds_client_tool_call(output: object) -> bool:
    """True when a Responses ``output`` list holds a tool call the caller must run."""
    if not isinstance(output, list):
        return False
    return any(
        isinstance(item, dict) and item.get("type") in CLIENT_TOOL_CALL_TYPES for item in output
    )


class TurnEndScanner:
    """Decides whether a relayed reply ends the user turn (ADR 0034 item D1).

    A reply ends the turn when it completed and holds no tool call that the
    caller has to run. For a stream the scanner reads the item events and the
    ``response.completed`` event; for a JSON reply it reads the body. It keeps
    no message text: an event is parsed, two type names are read, and the
    event is dropped. Anything it cannot read counts as "not final".

    A JSON body must say ``"status": "completed"`` itself: an HTTP 200 object
    without that field is not taken for a completed reply. In a stream the
    ``response.completed`` event states the completion, so there only a status
    other than ``completed`` (or an error) counts against it.
    """

    def __init__(self, streaming: bool) -> None:
        self._streaming = streaming
        self._buffer = bytearray()
        self._searched = 0
        self._gave_up = False
        self.completed = False
        self.tool_call = False

    @property
    def ends_turn(self) -> bool:
        """True when the reply seen so far is a completed reply without a tool call."""
        if self._buffer and not self._gave_up:
            # A JSON body, or a last event that no blank line followed.
            rest = bytes(self._buffer)
            self._buffer.clear()
            if self._streaming:
                self._inspect_event(rest)
            else:
                self._inspect_json(rest)
        return self.completed and not self.tool_call and not self._gave_up

    def feed(self, chunk: bytes) -> None:
        if self._gave_up:
            return
        self._buffer += chunk
        while self._streaming:
            ends = [
                (found, len(sep))
                for sep in (b"\n\n", b"\r\n\r\n")
                if (found := self._buffer.find(sep, self._searched)) >= 0
            ]
            if not ends:
                self._searched = max(0, len(self._buffer) - 3)
                break
            end, width = min(ends)
            event = bytes(self._buffer[:end])
            del self._buffer[: end + width]
            self._searched = 0
            self._inspect_event(event)
        if len(self._buffer) > TURN_END_EVENT_LIMIT_BYTES:
            self._gave_up = True
            self._buffer.clear()

    def _inspect_event(self, event: bytes) -> None:
        if not any(marker in event for marker in _TURN_END_MARKERS):
            return
        event_type = ""
        data_lines: list[bytes] = []
        for line in event.splitlines():
            if line.startswith(b"event:"):
                event_type = line[6:].strip().decode("ascii", "replace")
            elif line.startswith(b"data:"):
                data_lines.append(line[5:].strip())
        try:
            payload = json.loads(b"\n".join(data_lines)) if data_lines else None
        except ValueError:
            return
        if not isinstance(payload, dict):
            return
        if isinstance(payload.get("type"), str):
            event_type = payload["type"]
        if event_type in _ITEM_EVENT_TYPES:
            if _holds_client_tool_call([payload.get("item")]):
                self.tool_call = True
        elif event_type == EVENT_COMPLETED:
            self._inspect_response(payload.get("response"), status_required=False)

    def _inspect_json(self, body: bytes) -> None:
        try:
            self._inspect_response(json.loads(body), status_required=True)
        except ValueError:
            return

    def _inspect_response(self, response: object, status_required: bool) -> None:
        if not isinstance(response, dict):
            return
        status = response.get("status") if status_required else response.get("status", "completed")
        if status == "completed" and response.get("error") is None:
            self.completed = True
        if _holds_client_tool_call(response.get("output")):
            self.tool_call = True


def _first_event_end(buffer: bytes) -> int:
    """Index just past the first complete SSE event, or -1."""
    ends = [buffer.find(sep) + len(sep) for sep in (b"\n\n", b"\r\n\r\n") if sep in buffer]
    return min(ends) if ends else -1


def inspect_event(event: bytes) -> tuple[str, str]:
    """Return (event type, model) of one SSE event; empty strings when absent."""
    event_type = ""
    data_lines: list[bytes] = []
    for line in event.splitlines():
        if line.startswith(b"event:"):
            event_type = line[6:].strip().decode("ascii", "replace")
        elif line.startswith(b"data:"):
            data_lines.append(line[5:].strip())
    model = ""
    try:
        payload = json.loads(b"\n".join(data_lines)) if data_lines else None
    except ValueError:
        payload = None
    if isinstance(payload, dict):
        if isinstance(payload.get("type"), str):
            event_type = payload["type"]
        model = _model_of(payload.get("response"))
    return event_type, model


def _model_of(response: object) -> str:
    if isinstance(response, dict) and isinstance(response.get("model"), str):
        return str(response["model"])
    return ""


def inspect_json_body(body: bytes) -> tuple[bool, str]:
    """Return (failed, model) for a non-streaming Responses JSON body."""
    try:
        payload = json.loads(body)
    except ValueError:
        return True, ""
    if not isinstance(payload, dict):
        return True, ""
    failed = payload.get("error") is not None or payload.get("status") == "failed"
    return failed, _model_of(payload)


class UpstreamResponse:
    """An accepted upstream reply: its head was checked and its body can be relayed."""

    def __init__(
        self,
        connection: http.client.HTTPConnection,
        response: http.client.HTTPResponse,
        head: bytes,
        streaming: bool,
        model: str,
    ) -> None:
        self._connection = connection
        self._response = response
        self._head = head
        self.streaming = streaming
        self.model = model
        self.content_type = response.getheader("Content-Type") or (
            "text/event-stream" if streaming else "application/json"
        )
        self._scanner = FailureScanner()
        self._turn_end = TurnEndScanner(streaming)
        self.bytes_relayed = 0

    @property
    def failed_in_stream(self) -> bool:
        """True when a failure event was seen after the head had been accepted."""
        return self._scanner.failed

    @property
    def ends_turn(self) -> bool:
        """True when the relayed reply completed and holds no tool call for the caller."""
        return self._turn_end.ends_turn

    def iter_bytes(self) -> Iterator[bytes]:
        """Yield the body as it arrives. Raises ``UpstreamError`` if the stream breaks."""
        try:
            chunk = self._head
            while chunk:
                self._scanner.feed(chunk)
                self._turn_end.feed(chunk)
                self.bytes_relayed += len(chunk)
                yield chunk
                if not self.streaming:
                    break
                try:
                    chunk = self._response.read1(READ_CHUNK_BYTES)
                except TimeoutError as exc:
                    raise UpstreamError(KIND_TIMEOUT, cause=exc) from None
                except (OSError, http.client.HTTPException) as exc:
                    raise UpstreamError(KIND_DROPPED, cause=exc) from None
        finally:
            self.close()

    def close(self) -> None:
        self._response.close()
        self._connection.close()


def wait_limit(limit: float, deadline: float | None) -> float:
    """Seconds one socket operation may wait: ``limit``, cut to what the deadline leaves.

    ``deadline`` is a ``time.monotonic`` value. Raises ``TimeoutError`` once it has passed.
    """
    if deadline is None:
        return limit
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("deadline passed")
    return min(limit, remaining)


def open_upstream(
    endpoint: Endpoint,
    method: str,
    path: str,
    headers: Sequence[tuple[str, str]],
    body: bytes | None,
    timeouts: Timeouts,
    socks5: tuple[str, int] | None = None,
    deadline: float | None = None,
) -> UpstreamResponse:
    """Send one request and return the reply once its head has been accepted.

    Raises ``UpstreamError`` for a connect failure, a timeout, a dropped
    connection, HTTP 429, any other non-2xx status, and an ``error`` or
    ``response.failed`` first event (or failed JSON body) inside an HTTP 200.

    ``deadline`` (a ``time.monotonic`` value) bounds everything from the proxy
    handshake up to the accepted head: the wait of each socket operation is cut
    to the time left, and a watchdog shuts the socket down when the deadline
    passes, so no sequence of short waits can outlast it. A failure the
    deadline caused is a timeout with ``deadline_cut`` set. The deadline no
    longer applies once a streamed reply has started; the idle timeout governs
    from there. Not covered: the name lookup and the TCP connect of a direct
    connection, which the connect timeout bounds.
    """
    watchdog = Watchdog(deadline)

    def cut() -> bool:
        """True when the deadline, not the backend, ended the attempt."""
        return watchdog.fired or (deadline is not None and time.monotonic() >= deadline)

    def deadline_error() -> UpstreamError:
        return UpstreamError(KIND_TIMEOUT, cause=TimeoutError(), deadline_cut=True)

    connection = _RelayConnection(
        endpoint,
        lambda: open_socket(
            endpoint, socks5, wait_limit(timeouts.connect, deadline), watchdog.watch
        ),
    )
    try:
        try:
            connection.connect()
        except (OSError, UnicodeError) as exc:
            if cut():
                raise deadline_error() from None
            raise UpstreamError(KIND_CONNECT, cause=exc) from None
        # Keep our own reference: http.client drops ``connection.sock`` when the
        # reply says "Connection: close", while the response still reads from it.
        sock = connection.sock

        def arm() -> None:
            sock.settimeout(wait_limit(timeouts.first_byte, deadline))

        try:
            arm()
            connection.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            connection.putheader("Host", endpoint.host_header)
            connection.putheader("Accept-Encoding", "identity")
            for name, value in headers:
                connection.putheader(name, value)
            if body is not None:
                connection.putheader("Content-Length", str(len(body)))
            connection.endheaders(body)
            response = connection.getresponse()
            status = response.status
            if status == 429:
                raise UpstreamError(KIND_RATE_LIMITED, status)
            if not 200 <= status < 300:
                raise UpstreamError(KIND_HTTP_STATUS, status)
            content_type = (response.getheader("Content-Type") or "").lower()
            first = b""
            streaming = "text/event-stream" in content_type
            if not streaming and "json" not in content_type:
                # The ChatGPT Codex backend streams events without a Content-Type
                # header (observed 2026-11-11), so the body decides.
                arm()
                first = response.read1(READ_CHUNK_BYTES)
                streaming = first.lstrip().startswith((b"event:", b"data:"))
            head, model = _read_head(response, streaming, status, first, arm)
        except UpstreamError as error:
            # A complete HTTP status is the backend's own answer. Everything else
            # (a short body, a missing first event) is what a shut socket looks like.
            if cut() and error.kind not in (KIND_RATE_LIMITED, KIND_HTTP_STATUS):
                raise deadline_error() from None
            raise
        except TimeoutError as exc:
            raise UpstreamError(KIND_TIMEOUT, cause=exc, deadline_cut=cut()) from None
        except (OSError, http.client.HTTPException) as exc:
            if cut():
                raise deadline_error() from None
            raise UpstreamError(KIND_DROPPED, cause=exc) from None
        if watchdog.cancel():
            # The deadline passed while the head was being accepted: the socket
            # is shut, so the rest of the reply could not be relayed.
            raise deadline_error()
        try:
            sock.settimeout(timeouts.idle)
        except OSError:
            # A reply with a declared length and "Connection: close" can be read
            # to its end with the head; the library has then closed the socket
            # and no read is left to time.
            pass
        return UpstreamResponse(connection, response, head, streaming, model)
    except BaseException:
        connection.close()
        raise
    finally:
        watchdog.cancel()


def _read_head(
    response: http.client.HTTPResponse,
    streaming: bool,
    status: int,
    first: bytes = b"",
    arm: Callable[[], None] = lambda: None,
) -> tuple[bytes, str]:
    """Read and check the first SSE event, or the whole JSON body.

    ``first`` holds bytes already read while sniffing the body type. ``arm`` is
    called before every read so that each one waits no longer than the deadline
    of the call allows.
    """
    if not streaming:
        pieces = [first]
        size = len(first)
        while size <= JSON_LIMIT_BYTES:
            arm()
            piece = response.read1(READ_CHUNK_BYTES)
            if not piece:
                break
            pieces.append(piece)
            size += len(piece)
        if size > JSON_LIMIT_BYTES:
            raise UpstreamError(KIND_BAD_RESPONSE, status)
        body = b"".join(pieces)
        failed, model = inspect_json_body(body)
        if failed:
            raise UpstreamError(KIND_STREAM_ERROR, status)
        return body, model
    head = first
    while _first_event_end(head) < 0:
        arm()
        chunk = response.read1(READ_CHUNK_BYTES)
        if not chunk:
            # The stream ended before one complete event arrived.
            raise UpstreamError(KIND_DROPPED, status)
        head += chunk
        if len(head) > HEAD_LIMIT_BYTES:
            raise UpstreamError(KIND_BAD_RESPONSE, status)
    event_type, model = inspect_event(head[: _first_event_end(head)])
    if event_type in FAILED_EVENT_TYPES:
        raise UpstreamError(KIND_STREAM_ERROR, status)
    return head, model


# --- request headers and probes ---------------------------------------------------


def forward_headers(headers: Sequence[tuple[str, str]], local: bool) -> list[tuple[str, str]]:
    """The caller's headers minus hop-by-hop ones; the local route also loses credentials."""
    dropped = HOP_BY_HOP_HEADERS | LOCAL_STRIPPED_HEADERS if local else HOP_BY_HOP_HEADERS
    return [(name, value) for name, value in headers if name.lower() not in dropped]


def local_endpoint(settings: Settings) -> Endpoint:
    return Endpoint.parse(settings.local_base_url)


def cloud_endpoint(settings: Settings) -> Endpoint:
    return Endpoint.parse(settings.cloud_base_url)


def tags_list_model(body: bytes, model: str) -> bool:
    """True when an Ollama ``/api/tags`` body lists the configured model."""
    try:
        payload = json.loads(body)
    except ValueError:
        return False
    models = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(models, list):
        return False
    wanted = {model} if ":" in model else {model, model + ":latest"}
    for entry in models:
        if isinstance(entry, dict) and (
            entry.get("name") in wanted or entry.get("model") in wanted
        ):
            return True
    return False


def probe_local(settings: Settings) -> bool:
    """Health probe: ``GET /api/tags`` on the local backend must list the local model.

    Uses the probe timeout, which is separate from the inference timeout. It
    is one limit for the whole probe (connect, proxy handshake, request and
    reply), enforced by a watchdog, so a failing probe takes no longer than it.
    Any failure means "down"; nothing is restarted or reconfigured.
    """
    endpoint = local_endpoint(settings)
    limit = settings.probe_timeout_seconds
    deadline = time.monotonic() + limit
    watchdog = Watchdog(deadline)
    connection = _RelayConnection(
        endpoint, lambda: open_socket(endpoint, settings.local_socks5, limit, watchdog.watch)
    )
    try:
        connection.connect()
        connection.sock.settimeout(wait_limit(limit, deadline))
        connection.request(
            "GET",
            endpoint.base_path + "/api/tags",
            headers={"Host": endpoint.host_header, "Accept": "application/json"},
        )
        response = connection.getresponse()
        if response.status != 200:
            return False
        return tags_list_model(response.read(HEAD_LIMIT_BYTES), settings.local_model)
    except (OSError, http.client.HTTPException, UnicodeError):
        return False
    finally:
        watchdog.cancel()
        connection.close()
