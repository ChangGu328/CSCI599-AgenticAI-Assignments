"""Broker HTTP server and start-up (T-SEC-08 offline part: key, loopback, logs).

Each test starts a real server on an ephemeral loopback port and stops it in
tearDown. Google is a fake transport (a test double); nothing leaves the
machine. Keys and tokens are synthetic and assembled at run time.
"""

from __future__ import annotations

import http.client
import io
import json
import socket
import threading
import unittest
from collections.abc import Mapping
from typing import Any

from a3_assistant.common import UpstreamError
from a3_broker.__main__ import DEFAULT_PORT, read_port, serve
from a3_broker.server import MAX_BODY_BYTES, make_server
from a3_broker.service import OPS

from .test_service import (
    ACCESS_TOKEN,
    ALLOWLIST_TEXT,
    BROKER_KEY,
    FRIEND,
    MAIL,
    MESSAGES_PATH,
    OWNER_ID,
    SENTINELS,
    FakeTransport,
    Fixture,
    owner,
)

LOG_FIELDS = {"op", "ok", "code", "status", "latency_ms"}


def live_threads() -> set[threading.Thread]:
    return {thread for thread in threading.enumerate() if thread.is_alive()}


class Answer:
    def __init__(self, status: int, headers: Mapping[str, str], body: bytes) -> None:
        self.status = status
        self.headers = {name.lower(): value for name, value in headers.items()}
        self.body = body

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8"))


def request(
    port: int,
    method: str,
    path: str,
    *,
    body: bytes | None = None,
    headers: Mapping[str, str] | None = None,
) -> Answer:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request(method, path, body=body, headers=dict(headers or {}))
        response = connection.getresponse()
        return Answer(response.status, dict(response.getheaders()), response.read())
    finally:
        connection.close()


def raw_request(port: int, text: str) -> bytes:
    """Send bytes as they are and return everything the server answers before closing."""
    with socket.create_connection(("127.0.0.1", port), timeout=10) as connection:
        connection.sendall(text.encode("ascii"))
        chunks: list[bytes] = []
        while True:
            chunk = connection.recv(65536)
            if not chunk:
                break
            chunks.append(chunk)
    return b"".join(chunks)


class ServerTestCase(unittest.TestCase):
    key = BROKER_KEY

    def setUp(self) -> None:
        self.threads_before = live_threads()
        self.fx = Fixture(key=self.key)
        self.records: list[dict[str, Any]] = []
        self.server = make_server(
            self.fx.broker, log=lambda record: self.records.append(dict(record))
        )
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, name="test-a3-broker"
        )
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=10)
        self.assertFalse(self.thread.is_alive())
        # No leftover thread: server_close joined every handler thread.
        self.assertEqual(live_threads() - self.threads_before, set())
        # The port is closed again.
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", self.port), timeout=1).close()

    def post(
        self,
        payload: Any,
        *,
        key: str | None = BROKER_KEY,
        path: str = "/v1/call",
        authorization: str | None = None,
    ) -> Answer:
        headers = {"Content-Type": "application/json"}
        if authorization is not None:
            headers["Authorization"] = authorization
        elif key is not None:
            headers["Authorization"] = f"Bearer {key}"
        body = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
        return request(self.port, "POST", path, body=body, headers=headers)

    def call(self, op: str, args: Mapping[str, Any] | None = None) -> dict[str, Any]:
        answer = self.post({"op": op, "args": dict(args or {})})
        self.assertEqual(answer.status, 200)
        result = answer.json()
        assert isinstance(result, dict)
        return result


class RoundTripTests(ServerTestCase):
    def test_binds_loopback_on_an_ephemeral_port(self) -> None:
        """T-SEC-08 (4): the broker listens on 127.0.0.1 only."""
        host, port = self.server.server_address[:2]
        self.assertEqual(host, "127.0.0.1")
        self.assertGreater(int(port), 0)

    def test_health_without_a_key_gives_no_detail(self) -> None:
        answer = request(self.port, "GET", "/health")
        self.assertEqual(answer.status, 200)
        self.assertEqual(answer.json(), {"ok": True})
        self.assertEqual(answer.headers["content-type"], "application/json")
        self.assertEqual(answer.headers["connection"], "close")
        self.assertEqual(request(self.port, "GET", "/health?verbose=1").json(), {"ok": True})

    def test_health_operation_with_the_key(self) -> None:
        result = self.call("health")
        self.assertEqual(
            result,
            {
                "ok": True,
                "google_configured": True,
                "owner_configured": True,
                "allowlist_size": 2,
                "pending": 0,
                "token_source": {"refresh_token_fingerprint": ""},
            },
        )

    def test_a_read_operation_round_trip(self) -> None:
        self.fx.transport.add("GET", MESSAGES_PATH, {"messages": [{"id": "m1"}]})
        self.assertEqual(self.call("gmail.list_message_ids"), {"ok": True, "ids": ["m1"]})
        missing_args = self.post({"op": "gmail.list_message_ids"})
        self.assertEqual(missing_args.json(), {"ok": True, "ids": ["m1"]})
        null_args = self.post({"op": "gmail.list_message_ids", "args": None})
        self.assertEqual(null_args.json(), {"ok": True, "ids": ["m1"]})

    def test_request_approve_and_send_over_http(self) -> None:
        """T-SEC-02 over the wire: nothing is sent until the owner's approval call."""
        filed = self.call("send.request", {**MAIL, "origin_platform": "telegram"})
        self.assertTrue(filed["ok"], filed)
        self.assertEqual(self.fx.transport.sends(), [])
        described = self.call("send.describe", {"code": filed["code"]})
        self.assertEqual(described["body"], MAIL["body"])

        executed = self.call(
            "send.execute", {**MAIL, "request_id": filed["request_id"], "approval_id": "approved"}
        )
        self.assertEqual(executed["error"]["code"], "no_approval")
        stranger = self.call(
            "send.approve_and_send", {"code": filed["code"], "approver": owner(user_id="1")}
        )
        self.assertEqual(stranger["error"]["code"], "approver_not_owner")
        self.assertEqual(self.fx.transport.sends(), [])

        sent = self.call("send.approve_and_send", {"code": filed["code"], "approver": owner()})
        self.assertEqual(sent["sent"], True)
        self.assertEqual(sent["to"], [FRIEND])
        self.assertEqual(len(self.fx.transport.sends()), 1)
        again = self.call("send.approve_and_send", {"code": filed["code"], "approver": owner()})
        self.assertEqual(again["error"]["code"], "unknown_code")
        self.assertEqual(len(self.fx.transport.sends()), 1)

    def test_operation_refusals_are_status_200_with_ok_false(self) -> None:
        answer = self.post({"op": "no.such.op", "args": {}})
        self.assertEqual(answer.status, 200)
        self.assertEqual(answer.json()["error"]["code"], "unknown_op")

    def test_non_ascii_content_round_trips(self) -> None:
        subject = "Caf" + chr(0xE9) + " " + chr(0x4E2D)
        filed = self.call(
            "send.request", {**MAIL, "subject": subject, "origin_platform": "telegram"}
        )
        self.assertEqual(filed["subject"], subject)

    def test_concurrent_calls_are_served(self) -> None:
        results: list[dict[str, Any]] = []

        def worker() -> None:
            results.append(self.call("health"))

        threads = [threading.Thread(target=worker) for _ in range(12)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        self.assertEqual(len(results), 12)
        self.assertTrue(all(result["ok"] for result in results))


class AccessTests(ServerTestCase):
    def test_missing_or_wrong_key_is_401_and_reaches_nothing(self) -> None:
        """T-SEC-08 (4): 401 without the key or with a wrong one; the broker does nothing."""
        self.fx.file()
        before = len(self.fx.transport.requests)
        attempts: list[tuple[str, str | None]] = [
            ("no header", None),
            ("empty", ""),
            ("scheme only", "Bearer"),
            ("empty key", "Bearer "),
            ("wrong key", "Bearer " + "w" * len(BROKER_KEY)),
            ("key prefix", "Bearer " + BROKER_KEY[:-1]),
            ("key plus one", "Bearer " + BROKER_KEY + "x"),
            ("key upper", "Bearer " + BROKER_KEY.upper()),
            ("bare key", BROKER_KEY),
            ("lower scheme", "bearer " + BROKER_KEY),
            ("basic scheme", "Basic " + BROKER_KEY),
            ("two spaces", "Bearer  " + BROKER_KEY),
            ("key twice", "Bearer " + BROKER_KEY + " " + BROKER_KEY),
            ("google token", "Bearer " + ACCESS_TOKEN),
            ("non ascii", "Bearer " + BROKER_KEY[:-1] + chr(0xE9)),
        ]
        payload = {"op": "send.approve_and_send", "args": {"code": "ABCDEFGH", "approver": owner()}}
        for name, authorization in attempts:
            with self.subTest(case=name):
                if authorization is None:
                    answer = self.post(payload, key=None)
                else:
                    encoded = authorization.encode("utf-8").decode("latin-1")
                    answer = self.post(payload, authorization=encoded)
                self.assertEqual(answer.status, 401)
                self.assertEqual(answer.json()["error"]["code"], "unauthorized")
                self.assertEqual(answer.headers["www-authenticate"], "Bearer")
                self.assertNotIn(BROKER_KEY, answer.body.decode("ascii"))
        self.assertEqual(len(self.fx.transport.requests), before)
        self.assertEqual(self.fx.transport.sends(), [])
        self.assertEqual(len(self.fx.store.pending()), 1)
        self.assertEqual(len(self.records), len(attempts))
        for record in self.records:
            self.assertEqual(
                (record["status"], record["code"], record["op"]), (401, "unauthorized", "")
            )

    def test_the_key_in_the_url_or_body_does_not_authenticate(self) -> None:
        in_url = self.post({"op": "health"}, key=None, path=f"/v1/call?key={BROKER_KEY}")
        self.assertEqual(in_url.status, 401)
        in_body = self.post(
            {"op": "health", "key": BROKER_KEY, "args": {"key": BROKER_KEY}}, key=None
        )
        self.assertEqual(in_body.status, 401)

    def test_other_paths_and_methods(self) -> None:
        for path in (
            "/",
            "/v1",
            "/v1/call/",
            "/v1/calls",
            "/health",
            "/token",
            "/v1/token",
            "/admin",
        ):
            with self.subTest(post=path):
                answer = self.post({"op": "health"}, path=path)
                self.assertEqual(answer.status, 404)
                self.assertEqual(answer.json()["error"]["code"], "not_found")
        for path in ("/", "/v1/call", "/token", "/healthz", "/v1/health"):
            with self.subTest(get=path):
                answer = request(
                    self.port, "GET", path, headers={"Authorization": f"Bearer {BROKER_KEY}"}
                )
                self.assertEqual(answer.status, 404)
        for method in ("PUT", "DELETE", "PATCH"):
            with self.subTest(method=method):
                answer = request(
                    self.port, method, "/v1/call", headers={"Authorization": f"Bearer {BROKER_KEY}"}
                )
                self.assertEqual(answer.status, 501)
        self.assertEqual(self.fx.transport.requests, [])

    def test_body_over_one_megabyte_is_413(self) -> None:
        self.assertEqual(MAX_BODY_BYTES, 1024 * 1024)
        head = (
            "POST /v1/call HTTP/1.1\r\nHost: 127.0.0.1\r\n"
            f"Authorization: Bearer {BROKER_KEY}\r\n"
            f"Content-Length: {MAX_BODY_BYTES + 1}\r\n\r\n"
        )
        answer = raw_request(self.port, head)
        self.assertTrue(answer.startswith(b"HTTP/1.1 413 "), answer[:40])
        self.assertIn(b'"too_large"', answer)

    def test_body_of_exactly_one_megabyte_is_read(self) -> None:
        padding = "p" * (MAX_BODY_BYTES - 64)
        body = json.dumps({"op": "health", "args": {"pad": padding}}).encode("ascii")
        body += b" " * (MAX_BODY_BYTES - len(body))
        self.assertEqual(len(body), MAX_BODY_BYTES)
        answer = self.post(body)
        self.assertEqual(answer.status, 200)
        self.assertTrue(answer.json()["ok"])

    def test_missing_or_bad_length_is_411(self) -> None:
        for length_line in (
            "",
            "Content-Length: abc\r\n",
            "Content-Length: -1\r\n",
            "Transfer-Encoding: chunked\r\n",
        ):
            with self.subTest(length=length_line.strip()):
                head = (
                    "POST /v1/call HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                    f"Authorization: Bearer {BROKER_KEY}\r\n{length_line}\r\n"
                )
                answer = raw_request(self.port, head)
                self.assertTrue(answer.startswith(b"HTTP/1.1 411 "), answer[:40])

    def test_a_body_shorter_than_announced_is_400(self) -> None:
        head = (
            "POST /v1/call HTTP/1.1\r\nHost: 127.0.0.1\r\n"
            f"Authorization: Bearer {BROKER_KEY}\r\nContent-Length: 50\r\n\r\n"
        )
        with socket.create_connection(("127.0.0.1", self.port), timeout=10) as connection:
            connection.sendall((head + '{"op": "health"}').encode("ascii"))
            connection.shutdown(socket.SHUT_WR)
            answer = connection.recv(65536)
        self.assertTrue(answer.startswith(b"HTTP/1.1 400 "), answer[:40])

    def test_malformed_bodies_are_400(self) -> None:
        bodies: list[bytes] = [
            b"",
            b"{not json",
            b"[]",
            b'"health"',
            b"null",
            b'{"args": {}}',
            b'{"op": 5}',
            b'{"op": ["health"]}',
            b'{"op": "health", "args": []}',
            b'{"op": "health", "args": "x"}',
            b"\xff\xfe",
            b"[" * 100_000,
        ]
        for body in bodies:
            with self.subTest(body=body[:30]):
                answer = self.post(body)
                self.assertEqual(answer.status, 400)
                self.assertEqual(answer.json()["error"]["code"], "bad_request")
        self.assertEqual(self.fx.transport.requests, [])

    def test_refuses_to_bind_anything_but_loopback(self) -> None:
        """T-SEC-08 (4): a reachable address is a programming error, not a setting."""
        for host in ("0.0.0.0", "", "::", "::1", "192.168.1.5", "10.0.0.1", "example.com", "*"):
            with self.subTest(host=host):
                with self.assertRaises(ValueError):
                    make_server(self.fx.broker, host, 0)
        not_text: tuple[Any, ...] = (None, 0, b"127.0.0.1")
        for odd in not_text:
            with self.subTest(host=repr(odd)):
                with self.assertRaises(ValueError):
                    make_server(self.fx.broker, odd, 0)
        for host in ("localhost", "127.0.0.1", "127.0.0.2"):
            with self.subTest(host=host):
                try:
                    server = make_server(self.fx.broker, host, 0)
                except OSError:
                    # 127.0.0.2 is loopback but not configured on every system.
                    self.assertEqual(host, "127.0.0.2")
                    continue
                try:
                    self.assertTrue(str(server.server_address[0]).startswith("127."))
                finally:
                    server.server_close()


class LogTests(ServerTestCase):
    def test_one_record_per_call_with_names_and_numbers_only(self) -> None:
        """T-SEC-08 (3): the call log holds op, outcome, code, status and latency."""
        self.call("health")
        filed = self.call("send.request", {**MAIL, "origin_platform": "telegram"})
        self.call("send.describe", {"code": "ZZZZZZZZ"})
        self.call("send.approve_and_send", {"code": filed["code"], "approver": owner()})
        self.call("no.such.op")
        self.assertEqual(
            [(record["op"], record["ok"], record["code"]) for record in self.records],
            [
                ("health", True, ""),
                ("send.request", True, ""),
                ("send.describe", False, "unknown_code"),
                ("send.approve_and_send", True, ""),
                ("unknown", False, "unknown_op"),
            ],
        )
        for record in self.records:
            self.assertEqual(set(record), LOG_FIELDS)
            self.assertEqual(record["status"], 200)
            self.assertIsInstance(record["latency_ms"], float)
            self.assertGreaterEqual(record["latency_ms"], 0.0)
        text = json.dumps(self.records)
        for value in (MAIL["subject"], MAIL["body"], FRIEND, OWNER_ID, filed["code"], *SENTINELS):
            self.assertNotIn(value, text)

    def test_the_token_fingerprint_is_answered_to_a_key_holder_only_and_not_logged(self) -> None:
        mark = "0123456789ab"
        self.fx.broker._token_fingerprint = lambda: mark
        self.assertEqual(self.call("health")["token_source"], {"refresh_token_fingerprint": mark})
        # Without the key, or with a wrong one, the answer holds no such field.
        open_route = request(self.port, "GET", "/health")
        self.assertEqual(open_route.json(), {"ok": True})
        for key in (None, "wrong-" + "w" * 20):
            refused = self.post({"op": "health"}, key=key)
            self.assertEqual(refused.status, 401)
            self.assertNotIn(mark, refused.body.decode("utf-8"))
            self.assertNotIn("token_source", refused.body.decode("utf-8"))
        self.assertNotIn(mark, json.dumps(self.records))
        for record in self.records:
            self.assertEqual(set(record), LOG_FIELDS)

    def test_a_secret_sent_as_operation_name_or_echoed_as_error_code_is_not_logged(self) -> None:
        for sentinel in SENTINELS:
            self.call(sentinel, {"note": sentinel})
        self.fx.transport.add("GET", MESSAGES_PATH, UpstreamError(ACCESS_TOKEN, ACCESS_TOKEN))
        answer = self.call("gmail.list_message_ids")
        self.assertFalse(answer["ok"])
        self.assertNotIn(ACCESS_TOKEN, json.dumps(answer))
        self.assertEqual(self.records[-1]["code"], "other")
        text = json.dumps(self.records)
        for sentinel in SENTINELS:
            self.assertNotIn(sentinel, text)

    def test_a_failing_log_sink_does_not_break_the_call(self) -> None:
        def broken(record: Mapping[str, Any]) -> None:
            raise RuntimeError("log disk full")

        self.server.log = broken  # type: ignore[attr-defined]
        self.assertTrue(self.call("health")["ok"])


class NoKeyServerTests(ServerTestCase):
    key = "too-short"

    def test_without_a_usable_key_every_call_says_not_configured(self) -> None:
        """Degrade, never fail fast: the broker runs and names what is missing."""
        payload = {"op": "send.approve_and_send", "args": {"code": "ABCDEFGH", "approver": owner()}}
        for authorization in (None, "Bearer ", "Bearer too-short", f"Bearer {BROKER_KEY}"):
            with self.subTest(authorization=authorization):
                answer = self.post(payload, key=None, authorization=authorization)
                self.assertEqual(answer.status, 200)
                result = answer.json()
                self.assertFalse(result["ok"])
                self.assertEqual(result["error"]["code"], "not_configured")
        self.assertEqual(self.fx.transport.requests, [])
        self.assertEqual(request(self.port, "GET", "/health").json(), {"ok": True})


class ServeTests(unittest.TestCase):
    """``python -m a3_broker`` without the process: ``serve`` runs in a thread."""

    def run_broker(
        self, env: dict[str, str]
    ) -> tuple[int, io.StringIO, threading.Event, threading.Thread, list[int]]:
        out = io.StringIO()
        stop = threading.Event()
        ready = threading.Event()
        ports: list[int] = []
        status: list[int] = []

        def on_ready(port: int) -> None:
            ports.append(port)
            ready.set()

        def target() -> None:
            status.append(serve(env, out=out, stop=stop, ready=on_ready, transport=FakeTransport()))

        thread = threading.Thread(target=target, name="test-a3-broker-serve")
        thread.start()
        self.addCleanup(thread.join, 10)
        self.addCleanup(stop.set)
        self.assertTrue(ready.wait(10))
        return ports[0], out, stop, thread, status

    @staticmethod
    def lines(out: io.StringIO) -> list[dict[str, Any]]:
        return [json.loads(line) for line in out.getvalue().splitlines()]

    def test_serves_logs_and_stops_cleanly(self) -> None:
        before = live_threads()
        env = {
            "A3_BROKER_PORT": "0",
            "A3_BROKER_KEY": BROKER_KEY,
            "A3_OWNER_TELEGRAM_USER_ID": OWNER_ID,
            "A3_SEND_ALLOWLIST": ALLOWLIST_TEXT + ", not-an-address",
        }
        port, out, stop, thread, status = self.run_broker(env)
        headers = {"Authorization": f"Bearer {BROKER_KEY}"}
        body = json.dumps({"op": "send.request", "args": {**MAIL, "origin_platform": "telegram"}})
        filed = request(port, "POST", "/v1/call", body=body.encode("ascii"), headers=headers).json()
        self.assertTrue(filed["ok"], filed)
        self.assertEqual(filed["draft_id"], "")
        refused = request(port, "POST", "/v1/call", body=b"{}", headers={})
        self.assertEqual(refused.status, 401)
        stop.set()
        thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertEqual(status, [0])
        self.assertEqual(live_threads() - before, set())

        start, first, second, last = self.lines(out)
        self.assertEqual(start["event"], "start")
        self.assertEqual(start["component"], "a3-broker")
        self.assertEqual(start["port"], port)
        self.assertIs(start["key_configured"], True)
        self.assertIs(start["owner_configured"], True)
        # No chat id in the environment: the owner's private chat is required.
        self.assertIs(start["owner_chat_checked"], True)
        self.assertEqual(start["allowlist_size"], 2)
        self.assertEqual(start["allowlist_ignored_entries"], 1)
        self.assertIs(start["google_files_named"], False)
        self.assertEqual(
            (first["event"], first["op"], first["ok"], first["code"]),
            ("call", "send.request", True, ""),
        )
        self.assertEqual(
            (second["event"], second["status"], second["code"]), ("call", 401, "unauthorized")
        )
        self.assertEqual(set(first), {"ts", "component", "event", *LOG_FIELDS})
        self.assertEqual(last["event"], "stop")
        text = out.getvalue()
        for value in (
            BROKER_KEY,
            OWNER_ID,
            FRIEND,
            "example.com",
            MAIL["subject"],
            MAIL["body"],
            filed["code"],
        ):
            self.assertNotIn(value, text)

    def test_starts_with_nothing_configured_and_answers_not_configured(self) -> None:
        """A1 lesson: a missing secret must not stop the start."""
        port, out, stop, thread, status = self.run_broker({"A3_BROKER_PORT": "0"})
        self.assertEqual(request(port, "GET", "/health").json(), {"ok": True})
        answer = request(port, "POST", "/v1/call", body=b'{"op": "health"}', headers={})
        self.assertEqual(answer.status, 200)
        self.assertEqual(answer.json()["error"]["code"], "not_configured")
        stop.set()
        thread.join(10)
        self.assertEqual(status, [0])
        start = self.lines(out)[0]
        self.assertIs(start["key_configured"], False)
        self.assertIs(start["owner_configured"], False)
        self.assertIs(start["owner_chat_checked"], False)
        self.assertEqual(start["allowlist_size"], 0)

    def test_a_port_in_use_is_reported_and_returns_1(self) -> None:
        with socket.socket() as holder:
            holder.bind(("127.0.0.1", 0))
            holder.listen(1)
            port = holder.getsockname()[1]
            out = io.StringIO()
            status = serve({"A3_BROKER_PORT": str(port)}, out=out, stop=threading.Event())
        self.assertEqual(status, 1)
        (line,) = self.lines(out)
        self.assertEqual((line["event"], line["port"]), ("cannot_listen", port))

    def test_port_setting(self) -> None:
        self.assertEqual(DEFAULT_PORT, 8765)
        self.assertEqual(read_port({}), (8765, True))
        self.assertEqual(read_port({"A3_BROKER_PORT": " 9001 "}), (9001, True))
        self.assertEqual(read_port({"A3_BROKER_PORT": "0"}), (0, True))
        for bad in ("abc", "80a", "-1", "65536", "8765.0", "1e3", chr(0x0663) * 4):
            with self.subTest(value=bad):
                self.assertEqual(read_port({"A3_BROKER_PORT": bad}), (8765, False))

    def test_a_closed_output_stream_does_not_stop_the_broker(self) -> None:
        port, out, stop, thread, status = self.run_broker(
            {"A3_BROKER_PORT": "0", "A3_BROKER_KEY": BROKER_KEY}
        )
        out.close()
        headers = {"Authorization": f"Bearer {BROKER_KEY}"}
        answer = request(port, "POST", "/v1/call", body=b'{"op": "health"}', headers=headers)
        self.assertTrue(answer.json()["ok"])
        stop.set()
        thread.join(10)
        self.assertEqual(status, [0])

    def test_operation_names_are_stable_for_the_log(self) -> None:
        self.assertEqual(len(OPS), len(set(OPS)))
        for op in OPS:
            self.assertRegex(op, r"^[a-z_]+(\.[a-z_]+)?$")


if __name__ == "__main__":
    unittest.main()
