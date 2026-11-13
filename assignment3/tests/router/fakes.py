"""In-process fakes for the router tests: model backends, a SOCKS5 proxy, a harness.

Everything binds 127.0.0.1 on an ephemeral port. Request shapes follow the
traffic captured from Hermes v0.22.7 in the M1 spikes (Responses API, full
history in ``input``, flat function tools plus a hosted ``web_search`` tool).
"""

from __future__ import annotations

import http.client
import io
import json
import socket
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from a3_router.config import Settings, load_settings
from a3_router.logs import JsonLogger
from a3_router.server import RouterServer, build_server
from a3_router.service import RouterService
from a3_router.state import RouterState

LOCAL_MODEL = "gemma-test:e2b"
LOCAL_SERVED = "gemma-test:e2b"
CLOUD_SERVED = "cloud-served-model"
CALLER_MODEL = "caller-model"
BEARER_SENTINEL = "SENTINEL-" + "BEARER-" + "0123456789"
ACCOUNT_SENTINEL = "SENTINEL-" + "ACCOUNT-42"
# Longer than the auxiliary limit, like the real Hermes system prompt.
MAIN_INSTRUCTIONS = "You are Hermes Agent. Be direct. " * 80
TITLE_INSTRUCTIONS = "You name chat sessions. Reply with JSON only."
# The shape of cloud encrypted reasoning: one long unbroken token.
OPAQUE_REASONING = "gAAAAAB" + "k9Zx" * 20
LOCAL_REASONING = "The user wants a file read. I will call the tool."

Json = dict[str, object]


def free_port() -> int:
    """A port that was free a moment ago; connecting to it is refused."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


# --- request builders ---------------------------------------------------------------


def user_item(text: str) -> Json:
    return {"type": "message", "role": "user", "content": [{"type": "input_text", "text": text}]}


def assistant_item(text: str) -> Json:
    content = [{"type": "output_text", "text": text}]
    return {"type": "message", "role": "assistant", "content": content}


def tool_round(
    call_id: str, arguments: str, output: str, reasoning: str | None = None
) -> list[Json]:
    """One tool round: optional reasoning item, a function call and its output."""
    items: list[Json] = []
    if reasoning is not None:
        summary = [{"type": "summary_text", "text": "thinking"}]
        items.append({"type": "reasoning", "encrypted_content": reasoning, "summary": summary})
    items.append(
        {"type": "function_call", "call_id": call_id, "name": "read_file", "arguments": arguments}
    )
    items.append({"type": "function_call_output", "call_id": call_id, "output": output})
    return items


def tools() -> list[Json]:
    parameters = {"type": "object", "properties": {"path": {"type": "string"}}}
    return [
        {"type": "function", "name": "read_file", "description": "Read a file.", "strict": False,
         "parameters": parameters},
        {"type": "function", "name": "web_fetch", "description": "Fetch a page.", "strict": False,
         "parameters": parameters},
        {"type": "web_search"},
    ]  # fmt: skip


def main_request(
    items: list[Json],
    model: str = CALLER_MODEL,
    stream: bool = True,
    instructions: str = MAIN_INSTRUCTIONS,
) -> Json:
    """A main agent call as Hermes sends it."""
    return {
        "include": ["reasoning.encrypted_content"],
        "instructions": instructions,
        "model": model,
        "parallel_tool_calls": True,
        "prompt_cache_key": "pck_test",
        "reasoning": {"effort": "medium", "summary": "auto"},
        "store": False,
        "stream": stream,
        "tool_choice": "auto",
        "input": items,
        "tools": tools(),
    }


def ask(text: str, **kwargs: object) -> Json:
    """A first call of a turn with a single user message."""
    request = main_request([user_item(text)])
    request.update(kwargs)
    return request


def title_request(text: str, model: str = CALLER_MODEL) -> Json:
    """The auxiliary title-generation call: no tools, short instructions, effort none."""
    return {
        "instructions": TITLE_INSTRUCTIONS,
        "model": model,
        "prompt_cache_key": "pck_title",
        "reasoning": {"effort": "none"},
        "store": False,
        "stream": True,
        "input": [{"type": "message", "role": "user", "content": text}],
    }


def main_headers(session_id: str = "api-0123abcd") -> dict[str, str]:
    return {
        "Authorization": "Bearer " + BEARER_SENTINEL,
        "Content-Type": "application/json",
        "Accept-Encoding": "gzip, deflate, br",
        "User-Agent": "OpenAI/Python 2.54.0",
        "session_id": session_id,
        "x-client-request-id": "pck_test",
    }


def title_headers() -> dict[str, str]:
    return {
        "Authorization": "Bearer " + BEARER_SENTINEL,
        "Content-Type": "application/json",
        "User-Agent": "codex_cli_rs/0.0.0 (Hermes Agent)",
        "originator": "codex_cli_rs",
        "ChatGPT-Account-ID": ACCOUNT_SENTINEL,
    }


# --- SSE helpers --------------------------------------------------------------------


def sse_event(name: str, payload: Json) -> bytes:
    data = json.dumps(dict(payload, type=name), separators=(",", ":"))
    return f"event: {name}\ndata: {data}\n\n".encode()


def response_object(model: str, text: str | None, status: str) -> Json:
    output: list[Json] = []
    if text is not None:
        content = [{"type": "output_text", "text": text, "annotations": []}]
        output.append({"id": "msg_1", "type": "message", "role": "assistant",
                       "status": "completed", "content": content})  # fmt: skip
    return {"id": "resp_1", "object": "response", "model": model, "status": status,
            "error": None, "output": output}  # fmt: skip


def ok_stream(model: str, text: str) -> list[bytes]:
    """A streamed text reply with the event order of the captured Ollama stream."""
    where: Json = {"item_id": "msg_1", "output_index": 0, "content_index": 0}
    half = max(1, len(text) // 2)
    return [
        sse_event("response.created", {"response": response_object(model, None, "in_progress")}),
        sse_event(
            "response.in_progress", {"response": response_object(model, None, "in_progress")}
        ),
        sse_event("response.output_item.added", {"output_index": 0, "item": {"id": "msg_1"}}),
        sse_event("response.content_part.added", dict(where, part={"type": "output_text"})),
        sse_event("response.output_text.delta", dict(where, delta=text[:half])),
        sse_event("response.output_text.delta", dict(where, delta=text[half:])),
        sse_event("response.output_text.done", dict(where, text=text)),
        sse_event("response.content_part.done", dict(where, part={"type": "output_text"})),
        sse_event("response.output_item.done", {"output_index": 0, "item": {"id": "msg_1"}}),
        sse_event("response.completed", {"response": response_object(model, text, "completed")}),
    ]


def tool_call_item(status: str = "completed") -> Json:
    """A function call the caller has to run: the reply that holds it does not end the turn."""
    return {"id": "fc_1", "type": "function_call", "status": status, "call_id": "call_fake",
            "name": "read_file", "arguments": "{}" if status == "completed" else ""}  # fmt: skip


def tool_response_object(model: str, status: str = "completed") -> Json:
    output = [tool_call_item()] if status == "completed" else []
    return dict(response_object(model, None, status), output=output)


def tool_stream(model: str) -> list[bytes]:
    """A streamed reply that holds one function call and no text."""
    where: Json = {"item_id": "fc_1", "output_index": 0}
    started: Json = {"response": tool_response_object(model, "in_progress")}
    return [
        sse_event("response.created", started),
        sse_event("response.in_progress", started),
        sse_event(
            "response.output_item.added", {"output_index": 0, "item": tool_call_item("in_progress")}
        ),
        sse_event("response.function_call_arguments.delta", dict(where, delta="{}")),
        sse_event("response.function_call_arguments.done", dict(where, arguments="{}")),
        sse_event("response.output_item.done", {"output_index": 0, "item": tool_call_item()}),
        sse_event("response.completed", {"response": tool_response_object(model)}),
    ]


def parse_sse(body: bytes) -> list[Json]:
    """Decode an SSE body into its JSON payloads."""
    events: list[Json] = []
    for block in body.decode("utf-8").split("\n\n"):
        for line in block.splitlines():
            if line.startswith("data:"):
                events.append(json.loads(line[5:]))
    return events


def stream_text(events: list[Json]) -> str:
    return "".join(str(e["delta"]) for e in events if e.get("type") == "response.output_text.delta")


# --- fake model backend -------------------------------------------------------------


@dataclass
class Recorded:
    """One request a fake backend received."""

    method: str
    path: str
    headers: dict[str, str]
    body: bytes

    @property
    def json(self) -> Json:
        parsed = json.loads(self.body)
        assert isinstance(parsed, dict)
        return parsed

    def input_kinds(self) -> list[str]:
        """The ``type`` of every input item the backend received."""
        items = self.json["input"]
        assert isinstance(items, list)
        return [str(item["type"]) for item in items]


class _BackendHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: _BackendServer

    def log_message(self, format: str, *args: object) -> None:
        pass

    def _record(self) -> Recorded:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        headers = {name.lower(): value for name, value in self.headers.items()}
        recorded = Recorded(self.command, self.path, headers, body)
        self.server.backend.requests.append(recorded)
        return recorded

    def _json(self, status: int, payload: object) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _chunks(self, chunks: list[bytes], finish: bool = True) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        for chunk in chunks:
            self.wfile.write(b"%x\r\n%b\r\n" % (len(chunk), chunk))
            self.wfile.flush()
        if finish:
            self.wfile.write(b"0\r\n\r\n")
        else:
            self.close_connection = True

    def do_GET(self) -> None:
        backend = self.server.backend
        self._record()
        path = self.path.partition("?")[0]
        if path == "/api/tags":
            status = backend.next_tags_status()
            if status != 200:
                self._json(status, {"error": "tags unavailable"})
            else:
                models = [{"name": name, "model": name} for name in backend.tags]
                self._json(200, {"models": models})
        elif path.endswith("/models"):
            if backend.mode != "ok":
                self._json(503, {"error": {"message": backend.error_text}})
            else:
                self._json(200, {"object": "list", "data": [{"id": backend.model}]})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self) -> None:
        backend = self.server.backend
        recorded = self._record()
        if not self.path.partition("?")[0].endswith("/responses"):
            self._json(404, {"error": "not found"})
            return
        mode = backend.next_mode()
        model, text = backend.model, backend.reply_text
        if mode == "tool_until_output":
            # A tool call for a first call, text once a tool output came back.
            mode = "ok" if "function_call_output" in recorded.input_kinds() else "tool"
        if mode.startswith("slow:"):
            # Answer correctly, but only after the given number of seconds.
            backend.release.wait(timeout=float(mode.split(":")[1]))
            mode = "ok"
        if mode == "ok":
            if recorded.json.get("stream") is True:
                self._chunks(ok_stream(model, text))
            else:
                self._json(200, response_object(model, text, "completed"))
        elif mode == "tool":
            # A completed reply that asks the caller to run a tool.
            if recorded.json.get("stream") is True:
                self._chunks(tool_stream(model))
            else:
                self._json(200, tool_response_object(model))
        elif mode == "ok_no_content_type":
            # The real ChatGPT Codex backend streams events with no Content-Type.
            self.send_response(200)
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            for chunk in ok_stream(model, text):
                self.wfile.write(b"%x\r\n%b\r\n" % (len(chunk), chunk))
                self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n")
        elif mode == "ok_close":
            # No chunking and no keep-alive: the body ends when the socket closes.
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(b"".join(ok_stream(model, text)))
        elif mode == "ok_length_close":
            # A whole short stream with a declared length and no keep-alive: the
            # client library closes the socket as soon as the body is read.
            data = b"".join(ok_stream(model, text))
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(data)
            self.close_connection = True
        elif mode.startswith("status:"):
            self._json(int(mode.split(":")[1]), {"error": {"message": backend.error_text}})
        elif mode == "hang":
            backend.release.wait(timeout=5)
            self.close_connection = True
        elif mode.startswith("drip:"):
            # A JSON reply sent one byte at a time: no single read ever times out.
            data = json.dumps(response_object(model, text, "completed")).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            pause = float(mode.split(":")[1])
            try:
                for index in range(len(data)):
                    self.wfile.write(data[index : index + 1])
                    self.wfile.flush()
                    if backend.release.wait(timeout=pause):
                        break
            except OSError:
                pass
            self.close_connection = True
        elif mode == "drop":
            self.close_connection = True
        elif mode == "error_event":
            error = {"message": backend.error_text, "code": "server_error"}
            self._chunks([sse_event("error", {"error": error})])
        elif mode == "failed_event":
            failed = dict(response_object(model, None, "failed"), error={"code": "server_error"})
            self._chunks([sse_event("response.failed", {"response": failed})])
        elif mode == "late_error":
            good = ok_stream(model, text)[:5]
            failed = dict(response_object(model, None, "failed"), error={"code": "server_error"})
            self._chunks([*good, sse_event("response.failed", {"response": failed})])
        elif mode == "truncate":
            self._chunks(ok_stream(model, text)[:5], finish=False)
        elif mode == "json_failed":
            self._json(200, dict(response_object(model, None, "failed"), error={"code": "x"}))
        else:
            raise AssertionError("unknown fake mode")


class _BackendServer(ThreadingHTTPServer):
    daemon_threads = True
    backend: FakeBackend

    def handle_error(self, request: object, client_address: object) -> None:
        pass


class FakeBackend:
    """A fake model backend that plays the cloud (Codex path) or Ollama.

    ``mode`` selects the behaviour of ``POST .../responses``: ``ok``, ``tool`` (a
    completed reply that holds a function call), ``tool_until_output`` (``tool``
    until the request holds a tool output, then ``ok``), ``ok_close``,
    ``ok_length_close``, ``status:<code>``, ``hang``, ``slow:<seconds>`` (a late but
    correct answer),
    ``drip:<seconds>`` (a JSON body sent one byte per pause), ``drop``,
    ``error_event``, ``failed_event``, ``late_error``, ``truncate`` or
    ``json_failed``. ``script`` holds one-shot modes consumed before ``mode``
    applies. ``tags_script`` holds one-shot ``/api/tags`` statuses consumed
    before ``tags_status`` applies.
    """

    def __init__(self, model: str, reply_text: str = "fake reply") -> None:
        self.model = model
        self.reply_text = reply_text
        self.error_text = "upstream failure detail"
        self.mode = "ok"
        self.script: list[str] = []
        self.tags: list[str] = [model]
        self.tags_status = 200
        self.tags_script: list[int] = []
        self.requests: list[Recorded] = []
        self.release = threading.Event()
        self._lock = threading.Lock()
        self._server: _BackendServer | None = None
        self.port = 0
        self.start()

    def start(self) -> None:
        """Listen (again on the same port after ``stop``)."""
        server = _BackendServer(("127.0.0.1", self.port), _BackendHandler)
        server.backend = self
        self.port = int(server.server_address[1])
        self._server = server
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()

    def stop(self) -> None:
        self.release.set()
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def next_mode(self) -> str:
        with self._lock:
            return self.script.pop(0) if self.script else self.mode

    def next_tags_status(self) -> int:
        with self._lock:
            return self.tags_script.pop(0) if self.tags_script else self.tags_status

    def calls(self, suffix: str = "/responses") -> list[Recorded]:
        """Recorded requests whose path (without query) ends with ``suffix``."""
        return [r for r in list(self.requests) if r.path.partition("?")[0].endswith(suffix)]


# --- stalling server ----------------------------------------------------------------


class StallingServer:
    """A raw TCP server that answers late and in pieces, then stays silent.

    For every connection and every ``(pause, data)`` step it reads what the
    client sent, waits ``pause`` seconds and sends ``data``. After the steps it
    sends ``drip[1]`` every ``drip[0]`` seconds for as long as the client stays,
    or nothing at all. It plays a backend (or a SOCKS5 proxy) whose every
    single answer is in time while the whole exchange never finishes.
    """

    def __init__(
        self, steps: list[tuple[float, bytes]], drip: tuple[float, bytes] | None = None
    ) -> None:
        self._steps = steps
        self._drip = drip
        self._listener = socket.socket()
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(16)
        self.port = int(self._listener.getsockname()[1])
        self.connections = 0
        self._stopped = threading.Event()
        self._thread = threading.Thread(target=self._accept, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._stopped.is_set():
            return
        self._stopped.set()
        try:
            socket.create_connection(("127.0.0.1", self.port), timeout=1).close()
        except OSError:
            pass
        self._thread.join(timeout=5)
        self._listener.close()

    def _accept(self) -> None:
        while True:
            try:
                client, _ = self._listener.accept()
            except OSError:
                return
            if self._stopped.is_set():
                client.close()
                return
            self.connections += 1
            threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    def _serve(self, client: socket.socket) -> None:
        try:
            for pause, data in self._steps:
                client.recv(65536)
                if self._stopped.wait(pause):
                    return
                client.sendall(data)
            pause, data = self._drip if self._drip is not None else (30.0, b"")
            while not self._stopped.wait(pause):
                if not data:
                    return
                client.sendall(data)
        except OSError:
            pass
        finally:
            client.close()


# --- fake SOCKS5 proxy --------------------------------------------------------------


class FakeSocks5:
    """A minimal no-auth SOCKS5 CONNECT proxy that records the requested targets."""

    def __init__(self) -> None:
        self.targets: list[tuple[str, int]] = []
        self._listener = socket.socket()
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(16)
        self.port = int(self._listener.getsockname()[1])
        self._stopped = threading.Event()
        self._thread = threading.Thread(target=self._accept, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Stop accepting. Returns only after the accept loop has ended.

        On Linux, closing a listening socket does not wake a thread blocked in
        ``accept``, and that thread can still take one more connection. The
        stop flag plus a wake-up connection make the stop take effect at once.
        """
        if self._stopped.is_set():
            return
        self._stopped.set()
        try:
            socket.create_connection(("127.0.0.1", self.port), timeout=1).close()
        except OSError:
            pass
        self._thread.join(timeout=5)
        self._listener.close()

    def _accept(self) -> None:
        while True:
            try:
                client, _ = self._listener.accept()
            except OSError:
                return
            if self._stopped.is_set():
                client.close()
                return
            threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    def _serve(self, client: socket.socket) -> None:
        try:
            reader = client.makefile("rb")
            version, count = reader.read(2)
            reader.read(count)
            client.sendall(b"\x05\x00")
            _, command, _, address_type = reader.read(4)
            assert version == 5 and command == 1 and address_type == 3
            host = reader.read(reader.read(1)[0]).decode("ascii")
            port = int.from_bytes(reader.read(2), "big")
            self.targets.append((host, port))
            upstream = socket.create_connection((host, port), timeout=5)
            client.sendall(b"\x05\x00\x00\x01" + bytes(4) + bytes(2))
            threading.Thread(target=_pump, args=(upstream, client), daemon=True).start()
            _pump(client, upstream)
        except (OSError, ValueError, AssertionError, IndexError):
            client.close()


def _pump(source: socket.socket, sink: socket.socket) -> None:
    try:
        while True:
            data = source.recv(65536)
            if not data:
                break
            sink.sendall(data)
    except OSError:
        pass
    finally:
        for sock in (source, sink):
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


# --- router harness -----------------------------------------------------------------


@dataclass
class Result:
    """A reply from the router."""

    status: int
    headers: dict[str, str]
    body: bytes
    seconds: float
    events: list[Json] = field(default_factory=list)

    @property
    def text(self) -> str:
        """The assistant text of a streamed or JSON reply."""
        if self.events:
            return stream_text(self.events)
        output = self.json.get("output")
        assert isinstance(output, list)
        return str(output[0]["content"][0]["text"])

    @property
    def json(self) -> Json:
        parsed = json.loads(self.body)
        assert isinstance(parsed, dict)
        return parsed

    @property
    def target(self) -> str:
        return self.headers.get("x-a3-target", "")

    @property
    def rule(self) -> str:
        return self.headers.get("x-a3-rule", "")

    @property
    def request_id(self) -> str:
        return self.headers.get("x-a3-request-id", "")


class RouterHarness:
    """A router on an ephemeral port wired to fake backends, with captured logs."""

    def __init__(
        self,
        cloud: FakeBackend | None = None,
        local: FakeBackend | None = None,
        env: dict[str, str] | None = None,
        local_up: bool = True,
    ) -> None:
        cloud_port = cloud.port if cloud is not None else free_port()
        local_port = local.port if local is not None else free_port()
        values = {
            "A3_ROUTER_PORT": "0",
            "A3_CLOUD_BASE_URL": f"http://127.0.0.1:{cloud_port}/backend-api/codex",
            "A3_LOCAL_BASE_URL": f"http://127.0.0.1:{local_port}",
            "A3_LOCAL_MODEL": LOCAL_MODEL,
            "A3_CONNECT_TIMEOUT_SECONDS": "1",
            "A3_CLOUD_FIRST_BYTE_TIMEOUT_SECONDS": "0.5",
            "A3_LOCAL_REQUEST_TIMEOUT_SECONDS": "0.5",
            "A3_STREAM_IDLE_TIMEOUT_SECONDS": "2",
            "A3_PROBE_TIMEOUT_SECONDS": "0.5",
            "A3_PROBE_INTERVAL_SECONDS": "0.05",
            "A3_CLOUD_COOLDOWN_SECONDS": "30",
            "A3_BUILD_ID": "test-build",
        }
        values.update(env or {})
        self.settings: Settings = load_settings(values)
        self.log_stream = io.StringIO()
        self.server: RouterServer = build_server(self.settings, JsonLogger(self.log_stream))
        self.port = int(self.server.server_address[1])
        self.state.set_local_available(local_up, "test")
        self._results_seen = 0
        threading.Thread(target=self.server.serve_forever, args=(0.01,), daemon=True).start()

    @property
    def service(self) -> RouterService:
        return self.server.service

    @property
    def state(self) -> RouterState:
        return self.server.service.state

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def request(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> Result:
        started = time.monotonic()
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        try:
            connection.request(method, path, body=body, headers=headers or {})
            response = connection.getresponse()
            data = response.read()
            reply_headers = {name.lower(): value for name, value in response.getheaders()}
            result = Result(response.status, reply_headers, data, time.monotonic() - started)
        finally:
            connection.close()
        if "text/event-stream" in result.headers.get("content-type", ""):
            result.events = parse_sse(data)
        return result

    def post(
        self,
        body: Json,
        headers: dict[str, str] | None = None,
        path: str = "/v1/responses",
    ) -> Result:
        """Send a Responses request and wait until the router has logged its end.

        The router counts a request as finished after it has written the last
        log line of that request (``requests_finished`` in ``/health``).
        """
        payload = json.dumps(body).encode()
        result = self.request("POST", path, payload, headers or main_headers())
        self._results_seen += 1
        deadline = time.monotonic() + 5
        while self.finished() < self._results_seen:
            if time.monotonic() > deadline:
                raise AssertionError("the end of the request was not logged")
            time.sleep(0.005)
        return result

    def finished(self) -> int:
        """How many Responses requests the router has finished and logged."""
        counters = self.state.health()["counters"]
        assert isinstance(counters, dict)
        return int(counters.get("requests_finished", 0))

    def get(self, path: str, headers: dict[str, str] | None = None) -> Result:
        return self.request("GET", path, None, headers)

    def log_text(self) -> str:
        return self.log_stream.getvalue()

    def logs(self, kind: str | None = None) -> list[Json]:
        records: list[Json] = [json.loads(line) for line in self.log_text().splitlines()]
        return [r for r in records if kind is None or r["kind"] == kind]

    def turn_logs(self) -> list[Json]:
        """Every record that belongs to a request (state changes left out)."""
        return [r for r in self.logs() if r["kind"] != "state_change"]

    def iter_request_logs(self, request_id: str) -> Iterator[Json]:
        return (r for r in self.logs() if r.get("requestId") == request_id)
