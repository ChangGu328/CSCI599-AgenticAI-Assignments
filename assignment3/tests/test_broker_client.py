"""The plugin's client of the Google broker: address rules, request shape, degradation.

T-SEC-08 from the plugin side: the plugin holds a loopback address and a shared key, never
a Google token, and has no method that delivers mail. The real ``a3_broker`` Broker runs
in process behind a test double for the HTTP hop; one class also crosses real HTTP on an
ephemeral loopback port. Google is a fake transport. Every value is synthetic.
"""

from __future__ import annotations

import http.server
import json
import sys
import threading
import unittest
import urllib.parse
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any
from unittest import mock

_ROOT = Path(__file__).resolve().parent.parent
for _entry in (str(_ROOT / "src"), str(_ROOT)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from a3_assistant import broker_client, google_client  # noqa: E402
from a3_assistant.broker_client import (  # noqa: E402
    BrokerClient,
    BrokerGoogleClient,
    from_env,
    loopback_base_url,
    loopback_transport,
    requested,
)
from a3_assistant.common import HttpResponse, UpstreamError  # noqa: E402
from a3_broker.server import make_server  # noqa: E402
from a3_broker.service import Broker, BrokerConfig, make_store  # noqa: E402
from a3_broker.store import Allowlist  # noqa: E402

# Assembled at run time so that no file holds a token-shaped literal.
BROKER_KEY = "broker" + "-key-" + "c7" * 8
ACCESS_TOKEN = "access" + "-sentinel-" + "g3" * 10
BASE_URL = "http://127.0.0.1:8765"
EVENTS_PATH = "/calendar/v3/calendars/primary/events"
MESSAGES_PATH = "/gmail/v1/users/me/messages"
DRAFTS_PATH = "/gmail/v1/users/me/drafts"


class FakeGoogle:
    """Test double for Google: records requests and answers from routes."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str, dict[str, str], bytes | None]] = []
        self.routes: list[tuple[str, str, HttpResponse | Exception]] = []

    def add(self, method: str, fragment: str, result: Any, status: int = 200) -> None:
        if not isinstance(result, HttpResponse | Exception):
            result = HttpResponse(status, json.dumps(result).encode("utf-8"))
        self.routes.insert(0, (method, fragment, result))

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
    ) -> HttpResponse:
        self.requests.append((method, url, dict(headers), body))
        for route_method, fragment, result in self.routes:
            if route_method == method and fragment in url:
                if isinstance(result, Exception):
                    raise result
                return result
        return HttpResponse(404, b'{"error": {"code": 404}}')


class Wire:
    """Test double for the HTTP hop: records the request, then calls ``Broker.handle``."""

    def __init__(self, broker: Broker | None = None) -> None:
        self.broker = broker
        self.requests: list[tuple[str, str, dict[str, str], bytes | None, float]] = []
        self.reply: HttpResponse | Exception | None = None

    def __call__(
        self, method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
    ) -> HttpResponse:
        self.requests.append((method, url, dict(headers), body, timeout))
        if isinstance(self.reply, Exception):
            raise self.reply
        if self.reply is not None:
            return self.reply
        assert self.broker is not None and body is not None
        payload = json.loads(body.decode("utf-8"))
        answer = self.broker.handle(payload["op"], payload["args"])
        return HttpResponse(200, json.dumps(answer).encode("utf-8"))


def make_broker(google: FakeGoogle) -> Broker:
    config = BrokerConfig(
        owner_user_id="424242", allowlist=Allowlist.from_text("@example.org"), key=BROKER_KEY
    )
    return Broker(
        config=config,
        google=google_client.GoogleClient(transport=google, token_provider=lambda: ACCESS_TOKEN),
        store=make_store(config),
        scrub=lambda: (ACCESS_TOKEN,),
    )


class AddressTests(unittest.TestCase):
    def test_loopback_http_addresses_with_a_port_are_accepted(self) -> None:
        cases = {
            "http://127.0.0.1:8765": "http://127.0.0.1:8765",
            "http://localhost:8765": "http://localhost:8765",
            "http://127.0.0.1:8765/": "http://127.0.0.1:8765",
            "  http://127.0.0.1:1  ": "http://127.0.0.1:1",
            "HTTP://LOCALHOST:65535": "http://localhost:65535",
        }
        for given, expected in cases.items():
            with self.subTest(url=given):
                self.assertEqual(loopback_base_url(given), expected)

    def test_everything_else_is_refused(self) -> None:
        userinfo = "http://" + "user:pw" + "@127.0.0.1:8765"
        cases: list[Any] = [
            "",
            "127.0.0.1:8765",
            "https://127.0.0.1:8765",
            "http://127.0.0.1",
            "http://127.0.0.1:0",
            "http://127.0.0.1:99999",
            "http://127.0.0.1:port",
            "http://127.0.0.2:8765",
            "http://0.0.0.0:8765",
            "http://[::1]:8765",
            "http://10.0.0.5:8765",
            "http://broker.example.com:8765",
            "http://localhost.example.com:8765",
            "http://127.0.0.1.example.com:8765",
            "http://127.0.0.1:8765/v1/call",
            "http://127.0.0.1:8765?x=1",
            "http://127.0.0.1:8765#x",
            userinfo,
            "http://" + "127.0.0.1:8765" + "@example.com:80",
            "ftp://127.0.0.1:8765",
            "file:///etc/passwd",
            None,
            8765,
        ]
        for given in cases:
            with self.subTest(url=given):
                with self.assertRaises(ValueError) as caught:
                    loopback_base_url(given)
                if isinstance(given, str) and len(given) > 8:
                    self.assertNotIn(given, str(caught.exception))

    def test_the_client_refuses_a_bad_address_or_an_empty_key(self) -> None:
        with self.assertRaises(ValueError):
            BrokerClient("http://example.com:8765", BROKER_KEY, Wire())
        for key in ("", "   ", None):
            with self.subTest(key=key), self.assertRaises(ValueError):
                BrokerClient(BASE_URL, key, Wire())  # type: ignore[arg-type]

    def test_the_key_is_not_in_the_repr(self) -> None:
        client = BrokerClient(BASE_URL, BROKER_KEY, Wire())
        self.assertNotIn(BROKER_KEY, repr(client))
        self.assertNotIn(BROKER_KEY, str(vars(client).keys()))
        self.assertEqual(client.base_url, BASE_URL)
        self.assertEqual(client.timeout, 4.0)


class CallTests(unittest.TestCase):
    def setUp(self) -> None:
        self.google = FakeGoogle()
        self.wire = Wire(make_broker(self.google))
        self.client = BrokerClient(BASE_URL, BROKER_KEY, self.wire)

    def test_request_shape(self) -> None:
        answer = self.client.call("health")
        self.assertTrue(answer["ok"])
        self.assertEqual(answer["allowlist_size"], 1)
        ((method, url, headers, body, timeout),) = self.wire.requests
        self.assertEqual(method, "POST")
        self.assertEqual(url, BASE_URL + "/v1/call")
        self.assertEqual(headers["Authorization"], f"Bearer {BROKER_KEY}")
        self.assertEqual(headers["Content-Type"], "application/json")
        assert body is not None
        self.assertEqual(json.loads(body), {"op": "health", "args": {}})
        self.assertEqual(timeout, 4.0)
        self.assertNotIn(BROKER_KEY, url)
        self.assertNotIn(BROKER_KEY, body.decode("utf-8"))

    def test_a_per_call_timeout_is_passed_on_and_never_zero(self) -> None:
        self.client.call("health", timeout=1.5)
        self.client.call("health", timeout=-3)
        self.client.call("health", timeout=10)
        self.assertEqual([request[4] for request in self.wire.requests], [1.5, 0.05, 10.0])

    def test_a_refusal_is_returned_not_raised(self) -> None:
        for op in ("no.such.op", "gmail.send", "send.now", "token"):
            with self.subTest(op=op):
                answer = self.client.call(op, {"x": 1})
                self.assertFalse(answer["ok"])
                self.assertEqual(answer["error"]["code"], "unknown_op")
        answer = self.client.call(
            "send.execute",
            {"request_id": "r", "approval_id": "a", "to": ["a@example.org"], "subject": "s"},
        )
        self.assertEqual(answer["error"]["code"], "no_approval")
        self.assertEqual(self.google.requests, [])

    def test_every_unusable_answer_is_broker_unavailable(self) -> None:
        replies: list[tuple[str, HttpResponse | Exception]] = [
            ("timeout", UpstreamError("timeout", "The broker did not answer in time.")),
            ("unreachable", UpstreamError("unreachable", "The broker could not be reached.")),
            ("unexpected error", RuntimeError(f"boom {BROKER_KEY}")),
            ("401", HttpResponse(401, b'{"ok": false, "error": {"code": "unauthorized"}}')),
            ("403", HttpResponse(403, b'{"ok": false, "error": {"code": "forbidden"}}')),
            ("404", HttpResponse(404, b'{"ok": false, "error": {"code": "not_found"}}')),
            ("413", HttpResponse(413, b'{"ok": false, "error": {"code": "too_large"}}')),
            ("500", HttpResponse(500, b"oops")),
            ("302", HttpResponse(302, b"")),
            ("not json", HttpResponse(200, b"<html>hello</html>")),
            ("not utf-8", HttpResponse(200, bytes([0xFF, 0xFE]))),
            ("a list", HttpResponse(200, b"[1, 2]")),
            ("no ok field", HttpResponse(200, b'{"items": []}')),
            ("ok is not a boolean", HttpResponse(200, b'{"ok": "yes"}')),
            ("empty", HttpResponse(200, b"")),
        ]
        for label, reply in replies:
            with self.subTest(case=label):
                self.wire.reply = reply
                with self.assertRaises(UpstreamError) as caught:
                    self.client.call("health")
                self.assertEqual(caught.exception.code, "broker_unavailable")
                self.assertIn("broker", caught.exception.message)
                self.assertNotIn(BROKER_KEY, caught.exception.message)
                self.assertNotIn(BROKER_KEY, str(caught.exception))

    def test_arguments_that_are_not_json_are_refused_before_any_request(self) -> None:
        with self.assertRaises(UpstreamError) as caught:
            self.client.call("health", {"x": object()})
        self.assertEqual(caught.exception.code, "bad_argument")
        self.assertEqual(self.wire.requests, [])

    def test_a_wrong_key_reads_as_unavailable(self) -> None:
        answer = make_broker(self.google).handle("health", {})
        self.assertTrue(answer["ok"])
        self.wire.reply = HttpResponse(401, b'{"ok": false, "error": {"code": "unauthorized"}}')
        with self.assertRaises(UpstreamError) as caught:
            self.client.call("health")
        self.assertIn("key", caught.exception.message)
        self.assertEqual(caught.exception.status, 401)


class BrokerGoogleClientTests(unittest.TestCase):
    """The tools' Google calls, made by the broker; the token stays on the broker side."""

    def setUp(self) -> None:
        self.google = FakeGoogle()
        self.wire = Wire(make_broker(self.google))
        self.api = BrokerGoogleClient(BrokerClient(BASE_URL, BROKER_KEY, self.wire))

    def google_request(self, index: int = -1) -> tuple[str, urllib.parse.SplitResult, Any]:
        method, url, headers, body = self.google.requests[index]
        self.assertEqual(headers["Authorization"], f"Bearer {ACCESS_TOKEN}")
        return method, urllib.parse.urlsplit(url), json.loads(body) if body else None

    def test_it_is_a_google_api_and_cannot_send(self) -> None:
        api: google_client.GoogleApi = self.api
        google_client.configure(api)
        self.addCleanup(google_client.configure, None)
        self.assertIs(google_client.get_client(), self.api)
        public = [name for name in dir(BrokerGoogleClient) if not name.startswith("_")]
        self.assertEqual(
            sorted(public),
            [
                "broker",
                "create_draft",
                "get_message",
                "insert_event",
                "list_events",
                "list_message_ids",
            ],
        )
        for name in dir(BrokerGoogleClient) + dir(BrokerClient) + dir(broker_client):
            self.assertNotIn("send", name.lower())

    def test_list_events(self) -> None:
        self.google.add("GET", EVENTS_PATH, {"items": [{"id": "e1"}, "junk", {"id": "e2"}]})
        events = self.api.list_events("primary", "2026-01-15T00:00:00Z", "2026-01-16T00:00:00Z", 7)
        self.assertEqual(events, [{"id": "e1"}, {"id": "e2"}])
        method, url, _ = self.google_request()
        query = urllib.parse.parse_qs(url.query)
        self.assertEqual((method, url.path), ("GET", EVENTS_PATH))
        self.assertEqual(query["timeMin"], ["2026-01-15T00:00:00Z"])
        self.assertEqual(query["maxResults"], ["7"])

    def test_insert_event(self) -> None:
        self.google.add("POST", EVENTS_PATH, {"id": "new", "htmlLink": "https://example.com/e"})
        created = self.api.insert_event("primary", {"summary": "Review", "start": {"date": "x"}})
        self.assertEqual(created["id"], "new")
        method, url, payload = self.google_request()
        self.assertEqual((method, url.path), ("POST", EVENTS_PATH))
        self.assertEqual(payload["summary"], "Review")

    def test_list_message_ids_and_get_message(self) -> None:
        self.google.add("GET", f"{MESSAGES_PATH}?", {"messages": [{"id": "m1"}, {"id": "m2"}]})
        self.google.add("GET", f"{MESSAGES_PATH}/m1?", {"id": "m1", "snippet": "hello"})
        self.assertEqual(self.api.list_message_ids("is:unread in:inbox", 2), ["m1", "m2"])
        _, url, _ = self.google_request()
        self.assertEqual(urllib.parse.parse_qs(url.query)["q"], ["is:unread in:inbox"])
        self.assertEqual(self.api.get_message("m1", "full")["snippet"], "hello")
        _, url, _ = self.google_request()
        self.assertEqual(urllib.parse.parse_qs(url.query)["format"], ["full"])
        with self.assertRaises(ValueError):
            self.api.get_message("m1", "raw")

    def test_create_draft_saves_a_draft_and_nothing_else(self) -> None:
        self.google.add("POST", DRAFTS_PATH, {"id": "d1"})
        draft = self.api.create_draft(("outsider@example.net",), "Subject", "Body")
        self.assertEqual(draft, {"id": "d1"})
        method, url, payload = self.google_request()
        self.assertEqual((method, url.path), ("POST", DRAFTS_PATH))
        self.assertIn("raw", payload["message"])
        self.assertEqual(len(self.google.requests), 1)
        self.assertEqual([r for r in self.google.requests if "/send" in r[1]], [])

    def test_google_failures_keep_their_code_and_lose_the_double_prefix(self) -> None:
        failures: list[tuple[HttpResponse | Exception, str]] = [
            (HttpResponse(401, b"{}"), "unauthorized"),
            (HttpResponse(429, b"{}"), "rate_limited"),
            (HttpResponse(500, b"{}"), "http_error"),
            (UpstreamError("timeout", "The service did not answer in time."), "timeout"),
            (HttpResponse(200, b"not json"), "bad_response"),
        ]
        for reply, code in failures:
            with self.subTest(code=code):
                self.google.routes.clear()
                self.google.add("GET", EVENTS_PATH, reply)
                with self.assertRaises(UpstreamError) as caught:
                    self.api.list_events("primary", "a", "b")
                self.assertEqual(caught.exception.code, code)
                self.assertFalse(caught.exception.message.startswith("Google:"))
                self.assertNotIn(ACCESS_TOKEN, caught.exception.message)

    def test_a_token_echoed_by_google_never_reaches_the_plugin(self) -> None:
        self.google.add("GET", f"{MESSAGES_PATH}/m1?", {"id": "m1", "snippet": ACCESS_TOKEN})
        message = self.api.get_message("m1")
        self.assertNotIn(ACCESS_TOKEN, json.dumps(message))
        self.assertIn("[redacted]", message["snippet"])
        for request in self.wire.requests:
            self.assertNotIn(ACCESS_TOKEN, json.dumps(request[2]) + str(request[3]))

    def test_broker_refusals_and_odd_answers_become_upstream_errors(self) -> None:
        with self.assertRaises(UpstreamError) as caught:
            self.api.create_draft(["Alex <alex@example.org>"], "s", "b")
        self.assertEqual(caught.exception.code, "bad_argument")
        odd: list[tuple[bytes, str]] = [
            (b'{"ok": true, "items": "x"}', "bad_response"),
            (b'{"ok": true}', "bad_response"),
            (b'{"ok": false}', "broker_error"),
            (b'{"ok": false, "error": "no"}', "broker_error"),
            (b'{"ok": false, "error": {"code": 5, "message": 6}}', "broker_error"),
        ]
        for body, code in odd:
            with self.subTest(body=body):
                self.wire.reply = HttpResponse(200, body)
                with self.assertRaises(UpstreamError) as caught:
                    self.api.list_events("primary", "a", "b")
                self.assertEqual(caught.exception.code, code)
                self.assertTrue(caught.exception.message)

    def test_a_broker_that_is_down_degrades_every_method(self) -> None:
        self.wire.reply = UpstreamError("unreachable", "The broker could not be reached.")
        calls: list[Callable[[], Any]] = [
            lambda: self.api.list_events("primary", "a", "b"),
            lambda: self.api.insert_event("primary", {"summary": "x"}),
            lambda: self.api.list_message_ids(),
            lambda: self.api.get_message("m1"),
            lambda: self.api.create_draft(["a@example.org"], "s", "b"),
        ]
        for number, call in enumerate(calls):
            with self.subTest(call=number), self.assertRaises(UpstreamError) as caught:
                call()
            self.assertEqual(caught.exception.code, "broker_unavailable")


class FromEnvTests(unittest.TestCase):
    def test_url_and_key_give_a_client(self) -> None:
        client = from_env({"A3_BROKER_URL": f" {BASE_URL}/ ", "A3_BROKER_KEY": f" {BROKER_KEY} "})
        assert client is not None
        self.assertEqual(client.base_url, BASE_URL)
        wire = Wire(make_broker(FakeGoogle()))
        client = from_env({"A3_BROKER_URL": BASE_URL, "A3_BROKER_KEY": BROKER_KEY}, transport=wire)
        assert client is not None
        self.assertTrue(client.call("health")["ok"])
        self.assertEqual(wire.requests[0][2]["Authorization"], f"Bearer {BROKER_KEY}")

    def test_missing_or_unusable_values_give_none_and_never_raise(self) -> None:
        cases: list[dict[str, Any]] = [
            {},
            {"A3_BROKER_URL": BASE_URL},
            {"A3_BROKER_KEY": BROKER_KEY},
            {"A3_BROKER_URL": BASE_URL, "A3_BROKER_KEY": "short"},
            {"A3_BROKER_URL": BASE_URL, "A3_BROKER_KEY": "k" * 15},
            {"A3_BROKER_URL": "https://127.0.0.1:8765", "A3_BROKER_KEY": BROKER_KEY},
            {"A3_BROKER_URL": "http://broker.example.com:8765", "A3_BROKER_KEY": BROKER_KEY},
            {"A3_BROKER_URL": "   ", "A3_BROKER_KEY": BROKER_KEY},
            {"A3_BROKER_URL": 8765, "A3_BROKER_KEY": BROKER_KEY},
        ]
        for env in cases:
            with self.subTest(env=sorted(env)):
                self.assertIsNone(from_env(env))

    def test_requested_tells_a_named_broker_from_no_broker(self) -> None:
        self.assertFalse(requested({}))
        self.assertFalse(requested({"A3_BROKER_URL": "  "}))
        self.assertFalse(requested({"A3_BROKER_KEY": BROKER_KEY}))
        self.assertTrue(requested({"A3_BROKER_URL": "http://broker.example.com:1"}))


class RegisterModeTests(unittest.TestCase):
    """Which Google client the plugin installs (ADR 0041 point 5)."""

    class Context:
        def register_tool(self, **kwargs: Any) -> None:
            return None

    def setUp(self) -> None:
        import a3_assistant
        from a3_assistant import send_tools

        self.register = a3_assistant.register
        self.addCleanup(google_client.configure, None)
        self.addCleanup(send_tools.configure, guard=None, broker=None)

    def test_a_broker_address_installs_the_broker_client(self) -> None:
        self.register(self.Context(), env={"A3_BROKER_URL": BASE_URL, "A3_BROKER_KEY": BROKER_KEY})
        self.assertIsInstance(google_client.get_client(), BrokerGoogleClient)

    def test_no_broker_address_installs_the_direct_client(self) -> None:
        self.register(self.Context(), env={})
        self.assertIsInstance(google_client.get_client(), google_client.GoogleClient)

    def test_a_named_but_unusable_broker_never_falls_back_to_a_local_token(self) -> None:
        token_env = {"A3_GOOGLE_ACCESS_TOKEN": ACCESS_TOKEN}
        for env in (
            {"A3_BROKER_URL": BASE_URL},
            {"A3_BROKER_URL": BASE_URL, "A3_BROKER_KEY": "short"},
            {"A3_BROKER_URL": "http://broker.example.com:8765", "A3_BROKER_KEY": BROKER_KEY},
        ):
            with self.subTest(env=sorted(env)):
                self.register(self.Context(), env={**env, **token_env})
                with self.assertRaises(UpstreamError) as caught:
                    google_client.get_client()
                self.assertEqual(caught.exception.code, "not_configured")


class LoopbackTransportTests(unittest.TestCase):
    """Real HTTP on an ephemeral loopback port, started and stopped inside each test."""

    def serve(self, server: http.server.HTTPServer) -> str:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        thread.start()

        def stop() -> None:
            server.shutdown()
            server.server_close()
            thread.join(5)
            self.assertFalse(thread.is_alive())

        self.addCleanup(stop)
        return f"http://127.0.0.1:{server.server_address[1]}"

    def test_other_hosts_and_https_are_refused_without_any_request(self) -> None:
        userinfo = "http://" + "user:pw" + "@127.0.0.1:8765/v1/call"
        for url in (
            "https://127.0.0.1:8765/v1/call",
            "http://example.com:8765/v1/call",
            "http://example.com/v1/call",
            "http://127.0.0.1/v1/call",
            "http://10.0.0.1:8765/v1/call",
            userinfo,
            "http://127.0.0.1:8765",
            "not a url",
        ):
            with self.subTest(url=url):
                with mock.patch("urllib.request.OpenerDirector.open") as opened:
                    with self.assertRaises(UpstreamError) as caught:
                        loopback_transport("POST", url, {}, b"{}", 1.0)
                opened.assert_not_called()
                self.assertEqual(caught.exception.code, "bad_url")

    def test_round_trip_through_the_real_broker_server(self) -> None:
        google = FakeGoogle()
        google.add("POST", DRAFTS_PATH, {"id": "d-http"})
        base = self.serve(make_server(make_broker(google)))
        client = BrokerClient(base, BROKER_KEY)
        self.assertTrue(client.call("health")["ok"])
        api = BrokerGoogleClient(client)
        self.assertEqual(api.create_draft(["a@example.org"], "s", "b"), {"id": "d-http"})
        wrong = BrokerClient(base, "wrong-" + BROKER_KEY)
        with self.assertRaises(UpstreamError) as caught:
            wrong.call("health")
        self.assertEqual(caught.exception.code, "broker_unavailable")
        self.assertEqual(len(google.requests), 1)

    def test_proxy_settings_of_the_environment_are_ignored(self) -> None:
        base = self.serve(make_server(make_broker(FakeGoogle())))
        dead_proxy = "http://127.0.0.1:9"
        proxies = {"http_proxy": dead_proxy, "HTTP_PROXY": dead_proxy, "all_proxy": dead_proxy}
        with mock.patch.dict("os.environ", proxies):
            self.assertTrue(BrokerClient(base, BROKER_KEY).call("health")["ok"])

    def test_a_redirect_is_not_followed(self) -> None:
        seen: list[str] = []

        class Redirecting(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 - name fixed by http.server
                seen.append(self.path)
                self.rfile.read(int(self.headers.get("Content-Length", "0")))
                self.send_response(307)
                self.send_header("Location", "/elsewhere")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, format: str, *args: Any) -> None:
                return None

        base = self.serve(http.server.HTTPServer(("127.0.0.1", 0), Redirecting))
        response = loopback_transport("POST", base + "/v1/call", {}, b"{}", 2.0)
        self.assertEqual(response.status, 307)
        self.assertEqual(seen, ["/v1/call"])
        with self.assertRaises(UpstreamError) as caught:
            BrokerClient(base, BROKER_KEY).call("health")
        self.assertEqual(caught.exception.code, "broker_unavailable")
        self.assertEqual(seen, ["/v1/call", "/v1/call"])

    def test_a_closed_port_is_unreachable_not_an_exception(self) -> None:
        server = http.server.HTTPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler)
        port = server.server_address[1]
        server.server_close()
        with self.assertRaises(UpstreamError) as caught:
            loopback_transport("POST", f"http://127.0.0.1:{port}/v1/call", {}, b"{}", 1.0)
        self.assertIn(caught.exception.code, ("unreachable", "timeout"))
        with self.assertRaises(UpstreamError) as caught:
            BrokerClient(f"http://127.0.0.1:{port}", BROKER_KEY).call("health")
        self.assertEqual(caught.exception.code, "broker_unavailable")


if __name__ == "__main__":
    unittest.main()
