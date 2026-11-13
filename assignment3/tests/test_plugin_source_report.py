"""The plugin reports session id and platform to the router (ADR 0034 item D8, option S1).

The router here is a fake on 127.0.0.1: one that records what it is sent, one
that accepts a connection and never answers, one that answers slowly, and a
closed port. The hooks must
return quickly and silently in every case, because Hermes calls them
immediately before a model request.
"""

from __future__ import annotations

import ast
import ipaddress
import json
import socket
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import a3_assistant  # noqa: E402
from a3_assistant import source_report  # noqa: E402
from a3_assistant.source_report import SourceReporter  # noqa: E402

SESSION = "local-" + "ab12" * 16
PATH = "/admin/source"
# An address outside 127.0.0.0/8, computed so that no such literal is written here.
NOT_LOOPBACK = str(ipaddress.IPv4Address(int(ipaddress.IPv4Address("127.0.0.1")) + (1 << 24)))


class _Handler(BaseHTTPRequestHandler):
    server: FakeRouter

    def log_message(self, format: str, *args: object) -> None:
        pass

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        self.server.posts.append((self.path, dict(self.headers.items()), body))
        payload = b'{"ok":true}'
        self.send_response(self.server.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


class FakeRouter(ThreadingHTTPServer):
    """Records every POST. A test double, not the router."""

    daemon_threads = True

    def __init__(self, status: int = 200) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.status = status
        self.posts: list[tuple[str, dict[str, str], bytes]] = []
        threading.Thread(target=self.serve_forever, args=(0.01,), daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}{PATH}"

    def stop(self) -> None:
        self.shutdown()
        self.server_close()


class SilentRouter:
    """Accepts connections and never answers; counts them."""

    def __init__(self) -> None:
        self._socket = socket.socket()
        self._socket.bind(("127.0.0.1", 0))
        self._socket.listen(8)
        self.port = int(self._socket.getsockname()[1])
        self.connections = 0
        self._held: list[socket.socket] = []
        self._running = True
        threading.Thread(target=self._accept, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}{PATH}"

    def _accept(self) -> None:
        while self._running:
            try:
                client, _ = self._socket.accept()
            except OSError:
                return
            self.connections += 1
            self._held.append(client)

    def stop(self) -> None:
        self._running = False
        self._socket.close()
        for client in self._held:
            client.close()


class SlowRouter:
    """Reads one request per connection, then writes ``parts`` with a wait before each.

    The wait is ``gap`` seconds, or ``first_gap`` before the first part when
    given. A test double for a router that answers, but slowly. It counts
    connections.
    """

    def __init__(self, parts: list[bytes], gap: float, first_gap: float | None = None) -> None:
        self._parts = parts
        self._gaps = [gap] * len(parts)
        if first_gap is not None and parts:
            self._gaps[0] = first_gap
        self._socket = socket.socket()
        self._socket.bind(("127.0.0.1", 0))
        self._socket.listen(8)
        self.port = int(self._socket.getsockname()[1])
        self.connections = 0
        self._stopped = threading.Event()
        threading.Thread(target=self._accept, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}{PATH}"

    def _accept(self) -> None:
        while not self._stopped.is_set():
            try:
                client, _ = self._socket.accept()
            except OSError:
                return
            self.connections += 1
            threading.Thread(target=self._answer, args=(client,), daemon=True).start()

    def _answer(self, client: socket.socket) -> None:
        try:
            with client:
                request = b""
                while b"\r\n\r\n" not in request:
                    chunk = client.recv(4096)
                    if not chunk:
                        return
                    request += chunk
                for part, gap in zip(self._parts, self._gaps, strict=True):
                    if self._stopped.wait(gap):
                        return
                    client.sendall(part)
        except OSError:
            return

    def stop(self) -> None:
        self._stopped.set()
        self._socket.close()


REPLY_HEAD = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 11\r\n\r\n"
REPLY_BODY = b'{"ok":true}'


def closed_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


class FakeClock:
    def __init__(self) -> None:
        self.now = 500.0

    def __call__(self) -> float:
        return self.now


class FakeContext:
    def __init__(self) -> None:
        self.tools: list[dict[str, Any]] = []
        self.hooks: list[tuple[str, Any]] = []

    def register_tool(self, **kwargs: Any) -> None:
        self.tools.append(kwargs)

    def register_hook(self, hook_name: str, callback: Any, **_: Any) -> None:
        self.hooks.append((hook_name, callback))


class ToolsOnlyContext:
    """A context without ``register_hook``, like an older loader."""

    def __init__(self) -> None:
        self.tools: list[dict[str, Any]] = []

    def register_tool(self, **kwargs: Any) -> None:
        self.tools.append(kwargs)


class RegistrationTests(unittest.TestCase):
    def test_register_adds_the_two_observer_hooks(self) -> None:
        ctx = FakeContext()
        a3_assistant.register(ctx)
        # The security hooks of the M4 guard are registered first; the two observer
        # hooks come last and no security hook uses either name.
        names = [name for name, _ in ctx.hooks]
        self.assertEqual(names[-2:], ["pre_api_request", "pre_auxiliary_call"])
        self.assertEqual(names.count("pre_api_request"), 1)
        self.assertEqual(names.count("pre_auxiliary_call"), 1)
        for _, callback in ctx.hooks:
            self.assertTrue(callable(callback))
        self.assertTrue(ctx.tools)

    def test_registered_hooks_accept_the_hermes_keyword_arguments_and_return_none(self) -> None:
        ctx = FakeContext()
        a3_assistant.register(ctx)
        hooks = dict(ctx.hooks)
        # No address is configured in this process, so nothing is sent.
        self.assertIsNone(
            hooks["pre_api_request"](
                session_id=SESSION, platform="cron", task_id="t", request={}, future_field=1
            )
        )
        self.assertIsNone(
            hooks["pre_auxiliary_call"](aux_task="title_generation", session_id="", platform="")
        )
        self.assertIsNone(hooks["pre_api_request"]())

    def test_a_loader_without_hooks_still_gets_the_tools(self) -> None:
        ctx = ToolsOnlyContext()
        a3_assistant.register(ctx)
        self.assertTrue(ctx.tools)

    def test_a_failing_hook_registration_does_not_stop_the_plugin(self) -> None:
        class Failing(FakeContext):
            def register_hook(self, hook_name: str, callback: Any, **_: Any) -> None:
                raise RuntimeError("no hooks here")

        ctx = Failing()
        a3_assistant.register(ctx)
        self.assertTrue(ctx.tools)


class ReportTests(unittest.TestCase):
    def setUp(self) -> None:
        self.router = FakeRouter()
        self.addCleanup(self.router.stop)
        self.reporter = SourceReporter({source_report.ENV_URL: self.router.url})

    def bodies(self) -> list[Any]:
        return [json.loads(body) for _, _, body in self.router.posts]

    def test_pre_api_request_posts_session_id_and_platform_only(self) -> None:
        self.reporter.on_pre_api_request(
            session_id=SESSION,
            platform="cron",
            task_id="task",
            user_message="PRIVATE-TEXT-SENTINEL",
            conversation_history=[{"role": "user", "content": "PRIVATE-TEXT-SENTINEL"}],
            request_messages=[{"role": "user", "content": "PRIVATE-TEXT-SENTINEL"}],
            system_prompt="PRIVATE-TEXT-SENTINEL",
            request={"body": "PRIVATE-TEXT-SENTINEL"},
            model="m",
            provider="p",
            base_url="http://127.0.0.1:1/v1",
        )
        self.assertEqual(len(self.router.posts), 1)
        path, headers, body = self.router.posts[0]
        self.assertEqual(path, PATH)
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertEqual(
            json.loads(body), {"kind": "session", "session_id": SESSION, "platform": "cron"}
        )
        self.assertNotIn(b"PRIVATE-TEXT-SENTINEL", body)
        self.assertTrue(body.isascii())
        for name in headers:
            self.assertNotIn(name.lower(), ("authorization", "cookie"))

    def test_pre_auxiliary_call_posts_the_task_name_only(self) -> None:
        self.reporter.on_pre_auxiliary_call(
            aux_task="title_generation",
            session_id=SESSION,
            platform="telegram",
            request_messages=[{"role": "user", "content": "PRIVATE-TEXT-SENTINEL"}],
        )
        self.assertEqual(self.bodies(), [{"kind": "helper", "task": "title_generation"}])

    def test_nothing_is_sent_without_a_usable_value(self) -> None:
        self.reporter.on_pre_api_request(session_id="", platform="cron")
        self.reporter.on_pre_api_request(session_id=SESSION, platform="")
        self.reporter.on_pre_api_request(session_id=None, platform=None)
        self.reporter.on_pre_api_request(session_id=SESSION, platform="not a platform")
        self.reporter.on_pre_api_request(session_id="s" * 300, platform="cron")
        self.reporter.on_pre_api_request()
        self.reporter.on_pre_auxiliary_call(aux_task="")
        self.reporter.on_pre_auxiliary_call(aux_task=7)
        self.reporter.on_pre_auxiliary_call()
        self.assertEqual(self.router.posts, [])

    def test_the_platform_is_sent_in_lower_case(self) -> None:
        self.reporter.on_pre_api_request(session_id=SESSION, platform="Telegram")
        self.assertEqual(self.bodies()[0]["platform"], "telegram")

    def test_every_request_is_reported_again(self) -> None:
        for _ in range(3):
            self.reporter.on_pre_api_request(session_id=SESSION, platform="cron")
        self.assertEqual(len(self.router.posts), 3)

    def test_a_refusing_router_is_ignored(self) -> None:
        for status in (400, 403, 404, 500):
            self.router.status = status
            self.reporter.on_pre_api_request(session_id=SESSION, platform="cron")
        self.assertEqual(len(self.router.posts), 4)


class AddressTests(unittest.TestCase):
    def setUp(self) -> None:
        self.router = FakeRouter()
        self.addCleanup(self.router.stop)

    def send(self, env: dict[str, str]) -> None:
        SourceReporter(env).on_pre_api_request(session_id=SESSION, platform="cron")

    def test_no_address_means_no_report(self) -> None:
        self.send({})
        self.send({source_report.ENV_URL: ""})
        self.send({source_report.ENV_URL: "   "})
        self.assertEqual(self.router.posts, [])

    def test_the_address_is_read_again_at_every_call(self) -> None:
        env: dict[str, str] = {}
        reporter = SourceReporter(env)
        reporter.on_pre_api_request(session_id=SESSION, platform="cron")
        env[source_report.ENV_URL] = self.router.url
        reporter.on_pre_api_request(session_id=SESSION, platform="cron")
        self.assertEqual(len(self.router.posts), 1)

    def test_only_a_plain_loopback_http_address_is_used(self) -> None:
        port = self.router.server_address[1]
        userinfo = "name" + ":" + "word"
        refused = [
            f"https://127.0.0.1:{port}{PATH}",
            f"http://{NOT_LOOPBACK}:{port}{PATH}",
            f"http://router.example:{port}{PATH}",
            f"http://{userinfo}@127.0.0.1:{port}{PATH}",
            f"http://127.0.0.1:{port}{PATH}?session=1",
            f"http://127.0.0.1{PATH}",
            f"127.0.0.1:{port}",
            "not a url",
        ]
        for url in refused:
            with self.subTest(url=url):
                self.assertIsNone(source_report.parse_address(url))
                self.send({source_report.ENV_URL: url})
        self.assertEqual(self.router.posts, [])

    def test_accepted_address_forms(self) -> None:
        port = self.router.server_address[1]
        self.assertEqual(
            source_report.parse_address(f"http://127.0.0.1:{port}{PATH}"), ("127.0.0.1", port, PATH)
        )
        self.assertEqual(
            source_report.parse_address(f"http://localhost:{port}{PATH}"), ("localhost", port, PATH)
        )
        self.assertEqual(source_report.parse_address("http://[::1]:8791/x"), ("::1", 8791, "/x"))
        # Without a path the documented path is used.
        self.assertEqual(
            source_report.parse_address(f"http://127.0.0.1:{port}"), ("127.0.0.1", port, PATH)
        )
        self.send({source_report.ENV_URL: f"http://127.0.0.1:{port}"})
        self.assertEqual([path for path, _, _ in self.router.posts], [PATH])

    def test_proxy_variables_are_not_followed(self) -> None:
        other = FakeRouter()
        self.addCleanup(other.stop)
        proxy = f"http://127.0.0.1:{other.server_address[1]}"
        env = {source_report.ENV_URL: self.router.url, "HTTP_PROXY": proxy, "http_proxy": proxy}
        self.send(env)
        self.assertEqual((len(self.router.posts), len(other.posts)), (1, 0))


class TimeoutTests(unittest.TestCase):
    def test_timeout_setting(self) -> None:
        default = source_report.DEFAULT_TIMEOUT_SECONDS
        self.assertLessEqual(default, 0.5)
        cases = {
            "": default,
            "abc": default,
            "nan": default,
            "inf": default,
            "-1": default,
            "0": default,
            "0.1": 0.1,
            "100": source_report.MAX_TIMEOUT_SECONDS,
            "0.0001": source_report.MIN_TIMEOUT_SECONDS,
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(source_report.parse_timeout(raw), expected)
        self.assertEqual(source_report.parse_timeout(None), default)

    def test_a_router_that_is_down_costs_almost_nothing_and_raises_nothing(self) -> None:
        url = f"http://127.0.0.1:{closed_port()}{PATH}"
        reporter = SourceReporter({source_report.ENV_URL: url})
        started = time.monotonic()
        for _ in range(5):
            reporter.on_pre_api_request(session_id=SESSION, platform="cron")
            reporter.on_pre_auxiliary_call(aux_task="compression")
        self.assertLess(time.monotonic() - started, 1.0)

    def test_a_silent_router_costs_one_timeout_and_then_nothing_for_a_while(self) -> None:
        silent = SilentRouter()
        self.addCleanup(silent.stop)
        clock = FakeClock()
        env = {source_report.ENV_URL: silent.url, source_report.ENV_TIMEOUT: "0.2"}
        reporter = SourceReporter(env, clock=clock)

        started = time.monotonic()
        reporter.on_pre_api_request(session_id=SESSION, platform="cron")
        first = time.monotonic() - started
        self.assertGreaterEqual(first, 0.15)
        self.assertLess(first, 0.2 + 0.4)
        self.assertEqual(silent.connections, 1)

        # Inside the pause no connection is made, so a request is not delayed at all.
        started = time.monotonic()
        for _ in range(20):
            reporter.on_pre_api_request(session_id=SESSION, platform="cron")
            reporter.on_pre_auxiliary_call(aux_task="title_generation")
        self.assertLess(time.monotonic() - started, 0.1)
        self.assertEqual(silent.connections, 1)

        # After the pause one more attempt is made.
        clock.now += source_report.PAUSE_AFTER_TIMEOUT_SECONDS + 0.1
        reporter.on_pre_api_request(session_id=SESSION, platform="cron")
        self.assertEqual(silent.connections, 2)

    def test_a_reply_that_drips_is_cut_at_the_time_limit_and_starts_the_pause(self) -> None:
        # One byte every 0.15 s: no single read times out, the reply as a whole does.
        reply = REPLY_HEAD + REPLY_BODY
        slow = SlowRouter([reply[i : i + 1] for i in range(len(reply))], gap=0.15)
        self.addCleanup(slow.stop)
        clock = FakeClock()
        reporter = SourceReporter({source_report.ENV_URL: slow.url}, clock=clock)
        limit = source_report.DEFAULT_TIMEOUT_SECONDS

        started = time.monotonic()
        reporter.on_pre_api_request(session_id=SESSION, platform="cron")
        first = time.monotonic() - started
        self.assertGreaterEqual(first, limit - 0.05)
        self.assertLess(first, limit + 0.35)
        self.assertEqual(slow.connections, 1)
        self.assertEqual(
            reporter.pause_until, clock.now + source_report.PAUSE_AFTER_TIMEOUT_SECONDS
        )

        # The pause holds for both hooks, so the next requests are not delayed again.
        started = time.monotonic()
        reporter.on_pre_api_request(session_id=SESSION, platform="cron")
        reporter.on_pre_auxiliary_call(aux_task="compression")
        self.assertLess(time.monotonic() - started, 0.1)
        self.assertEqual(slow.connections, 1)

    def test_a_reply_head_that_comes_late_is_a_timeout(self) -> None:
        slow = SlowRouter([REPLY_HEAD + REPLY_BODY], gap=1.5)
        self.addCleanup(slow.stop)
        clock = FakeClock()
        env = {source_report.ENV_URL: slow.url, source_report.ENV_TIMEOUT: "0.2"}
        reporter = SourceReporter(env, clock=clock)
        started = time.monotonic()
        reporter.on_pre_auxiliary_call(aux_task="title_generation")
        self.assertLess(time.monotonic() - started, 0.2 + 0.35)
        self.assertGreater(reporter.pause_until, clock.now)

    def test_the_reply_body_is_not_waited_for(self) -> None:
        # The head arrives at once, so the report was taken; the body comes 1.5 s later.
        late = SlowRouter([REPLY_HEAD, REPLY_BODY], gap=1.5, first_gap=0.0)
        self.addCleanup(late.stop)
        reporter = SourceReporter({source_report.ENV_URL: late.url}, clock=FakeClock())
        started = time.monotonic()
        reporter.on_pre_api_request(session_id=SESSION, platform="cron")
        self.assertLess(time.monotonic() - started, 0.2)
        self.assertEqual(reporter.pause_until, 0.0)
        self.assertEqual(late.connections, 1)

    def test_an_endless_reply_head_is_cut_by_size(self) -> None:
        flood = SlowRouter([b"X" * 4096] * 64, gap=0.0)
        self.addCleanup(flood.stop)
        reporter = SourceReporter({source_report.ENV_URL: flood.url})
        started = time.monotonic()
        reporter.on_pre_api_request(session_id=SESSION, platform="cron")
        self.assertLess(time.monotonic() - started, source_report.DEFAULT_TIMEOUT_SECONDS + 0.35)

    def test_a_name_that_resolves_outside_loopback_is_not_connected_to(self) -> None:
        router = FakeRouter()
        self.addCleanup(router.stop)
        port = router.server_address[1]
        outside = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", (NOT_LOOPBACK, port))]
        env = {source_report.ENV_URL: f"http://localhost:{port}{PATH}"}
        with (
            mock.patch.object(socket, "getaddrinfo", return_value=outside),
            mock.patch.object(socket, "socket") as opened,
        ):
            reporter = SourceReporter(env)
            reporter.on_pre_api_request(session_id=SESSION, platform="cron")
        opened.assert_not_called()
        self.assertEqual(router.posts, [])
        self.assertEqual(reporter.pause_until, 0.0)

    def test_a_name_that_resolves_to_loopback_is_used(self) -> None:
        router = FakeRouter()
        self.addCleanup(router.stop)
        port = router.server_address[1]
        inside = [(socket.AF_INET, socket.SOCK_STREAM, 0, "", ("127.0.0.1", port))]
        env = {source_report.ENV_URL: f"http://localhost:{port}{PATH}"}
        with mock.patch.object(socket, "getaddrinfo", return_value=inside):
            SourceReporter(env).on_pre_api_request(session_id=SESSION, platform="cron")
        self.assertEqual(len(router.posts), 1)

    def test_a_reply_ends_the_pause_state(self) -> None:
        router = FakeRouter()
        self.addCleanup(router.stop)
        clock = FakeClock()
        reporter = SourceReporter({source_report.ENV_URL: router.url}, clock=clock)
        reporter.pause_until = clock.now + 5
        reporter.on_pre_api_request(session_id=SESSION, platform="cron")
        self.assertEqual(len(router.posts), 0)
        clock.now += 6
        reporter.on_pre_api_request(session_id=SESSION, platform="cron")
        reporter.on_pre_api_request(session_id=SESSION, platform="cron")
        self.assertEqual(len(router.posts), 2)

    def test_an_unexpected_error_inside_the_hook_is_swallowed(self) -> None:
        class Broken(dict[str, str]):
            def get(self, key: object, default: object = None) -> Any:
                raise RuntimeError("environment unavailable")

        reporter = SourceReporter(Broken())
        reporter.on_pre_api_request(session_id=SESSION, platform="cron")
        reporter.on_pre_auxiliary_call(aux_task="vision")


class SourceTests(unittest.TestCase):
    def test_the_module_uses_no_client_that_reads_proxy_settings(self) -> None:
        path = Path(source_report.__file__)
        imported: set[str] = set()
        for node in ast.walk(ast.parse(path.read_text(encoding="ascii"))):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add(node.module or "")
        self.assertIn("http.client", imported)
        self.assertNotIn("urllib.request", imported)
        self.assertFalse({name for name in imported if name.startswith("a3_assistant")})

    def test_the_default_limits(self) -> None:
        self.assertEqual(source_report.ENV_URL, "A3_ROUTER_SOURCE_URL")
        self.assertEqual(source_report.ENV_TIMEOUT, "A3_ROUTER_SOURCE_TIMEOUT_SECONDS")
        self.assertEqual(source_report.DOCUMENTED_PATH, PATH)
        self.assertGreater(
            source_report.PAUSE_AFTER_TIMEOUT_SECONDS, source_report.MAX_TIMEOUT_SECONDS
        )


if __name__ == "__main__":
    unittest.main()
