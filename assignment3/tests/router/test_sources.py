"""The source table: the plugin tells the router which platform a session belongs to.

ADR 0034 item D8, source option S1. Unit tests of the table and of the report
parser, integration tests of ``POST /admin/source`` against a running router,
and one test that drives the real plugin hooks against the real router.

Security review of M4: the rules of the HTTP front end for every path under
``/admin/`` (loopback ``Host`` name, no ``Origin``, a stated body length, a
time limit for the body), the counters and the one aggregated line for refused
requests, and what a forged report can and cannot change.

All of it runs on 127.0.0.1 with fakes; nothing here is a live Hermes run, and
no browser is involved: the requests a web page would send are written by hand.
"""

from __future__ import annotations

import contextlib
import io
import ipaddress
import json
import socket
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from a3_router import classify, config, logs, server, sources
from a3_router.server import RouterHandler, is_json_content_type, source_report_allowed
from a3_router.service import Reply, json_reply
from a3_router.sources import SourceTable

from . import fakes
from .fakes import FakeBackend, RouterHarness

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from a3_assistant import source_report  # noqa: E402

CRON_SESSION = "local-" + "ab12" * 16
OTHER_SESSION = "local-" + "cd34" * 16
CHAT_SESSION = "20261113_101500_7f3a9c"
JSON_HEADERS = {"Content-Type": "application/json"}
# An address outside 127.0.0.0/8, computed so that no such literal is written here.
NOT_LOOPBACK = str(ipaddress.IPv4Address(int(ipaddress.IPv4Address("127.0.0.1")) + (1 << 24)))


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class FakeTimers:
    """Stands in for the timer of ``GateTally``: started timers are kept, a test fires them."""

    def __init__(self) -> None:
        self.started: list[FakeTimers.Timer] = []

    class Timer:
        def __init__(self, seconds: float, call: object) -> None:
            self.seconds = seconds
            self.call = call
            self.cancelled = False

        def cancel(self) -> None:
            self.cancelled = True

        def fire(self) -> None:
            assert callable(self.call)
            self.call()

    def __call__(self, seconds: float, call: object) -> FakeTimers.Timer:
        timer = FakeTimers.Timer(seconds, call)
        self.started.append(timer)
        return timer


class RawClient:
    """A plain socket to the router, for requests ``http.client`` cannot send; a test helper."""

    def __init__(self, port: int, wait: float = 5.0) -> None:
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=wait)

    def send(self, data: bytes) -> None:
        self.sock.sendall(data)

    def read_to_close(self) -> tuple[bytes, bool]:
        """(what the router sent, whether it then closed the connection) within the wait."""
        data = b""
        try:
            while True:
                piece = self.sock.recv(65536)
                if not piece:
                    return data, True
                data += piece
        except TimeoutError:
            return data, False
        except ConnectionError:
            return data, True

    def read_reply(self) -> bytes:
        """One whole reply that states its length, the connection left open."""
        data = b""
        while b"\r\n\r\n" not in data:
            data += self._more()
        head, _, body = data.partition(b"\r\n\r\n")
        length = int(head.lower().split(b"content-length:")[1].split(b"\r\n")[0])
        while len(body) < length:
            body += self._more()
        return head + b"\r\n\r\n" + body

    def _more(self) -> bytes:
        piece = self.sock.recv(65536)
        if not piece:
            raise ConnectionError("the router closed the connection before a whole reply")
        return piece

    def close(self) -> None:
        self.sock.close()


def head(method: str, path: str, *lines: str) -> bytes:
    """A request head with exactly the header lines given."""
    return ("\r\n".join([f"{method} {path} HTTP/1.1", *lines]) + "\r\n\r\n").encode("ascii")


def status_of(reply: bytes) -> int:
    """The status code of a raw reply; 0 when nothing was answered."""
    return int(reply.split(b" ", 2)[1]) if reply else 0


class SourceTableTest(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.table = SourceTable(ttl_seconds=60.0, max_entries=3, clock=self.clock)

    def test_a_reported_session_is_found_until_it_expires(self) -> None:
        self.assertIsNone(self.table.lookup(CRON_SESSION))
        self.assertTrue(self.table.report_session(CRON_SESSION, "cron"))
        self.assertEqual(self.table.lookup(CRON_SESSION), "cron")
        self.assertIsNone(self.table.lookup(OTHER_SESSION))
        self.clock.now += 59.9
        self.assertEqual(self.table.lookup(CRON_SESSION), "cron")
        self.clock.now += 0.2
        self.assertIsNone(self.table.lookup(CRON_SESSION))
        self.assertEqual(self.table.sizes(), (0, 0))

    def test_a_lookup_does_not_extend_the_lifetime_and_a_new_report_does(self) -> None:
        self.table.report_session(CRON_SESSION, "cron")
        self.clock.now += 40
        self.assertEqual(self.table.lookup(CRON_SESSION), "cron")
        self.clock.now += 40
        self.assertIsNone(self.table.lookup(CRON_SESSION))
        self.table.report_session(CRON_SESSION, "cron")
        self.clock.now += 40
        self.table.report_session(CRON_SESSION, "cli")
        self.clock.now += 40
        self.assertEqual(self.table.lookup(CRON_SESSION), "cli")

    def test_the_table_is_bounded_and_drops_the_oldest_report(self) -> None:
        for index in range(5):
            self.assertTrue(self.table.report_session(f"local-{index}", "cron"))
            self.clock.now += 1
        self.assertEqual(self.table.sizes()[0], 3)
        self.assertIsNone(self.table.lookup("local-0"))
        self.assertIsNone(self.table.lookup("local-1"))
        self.assertEqual(self.table.lookup("local-4"), "cron")

    def test_expired_entries_are_removed_when_a_report_arrives(self) -> None:
        self.table.report_session("local-0", "cron")
        self.table.report_session("local-1", "cron")
        self.clock.now += 61
        self.table.report_session("local-2", "cron")
        self.assertEqual(self.table.sizes()[0], 1)

    def test_unusable_reports_are_refused(self) -> None:
        refused = [
            ("", "cron"),
            (CRON_SESSION, ""),
            (CRON_SESSION, "Bad Platform"),
            (CRON_SESSION, "x" * 33),
            (CRON_SESSION, "9lives"),
            ("s" * (sources.MAX_SESSION_ID_CHARS + 1), "cron"),
            (CRON_SESSION, classify.SOURCE_AUXILIARY),
            (CRON_SESSION, classify.SOURCE_UNKNOWN),
            (CRON_SESSION, classify.SOURCE_CLI_OR_CRON),
        ]
        for session_id, platform in refused:
            with self.subTest(platform=platform, length=len(session_id)):
                self.assertFalse(self.table.report_session(session_id, platform))
        self.assertEqual(self.table.sizes(), (0, 0))

    def test_platform_names_are_lowered(self) -> None:
        self.assertTrue(self.table.report_session(CRON_SESSION, "Telegram"))
        self.assertEqual(self.table.lookup(CRON_SESSION), "telegram")

    def test_the_table_does_not_keep_the_session_id(self) -> None:
        self.table.report_session(CRON_SESSION, "cron")
        held = repr(vars(self.table))
        self.assertNotIn(CRON_SESSION, held)
        self.assertNotIn(CRON_SESSION[6:], held)
        self.assertIn(sources.session_digest(CRON_SESSION), held)

    def test_one_pending_helper_report_is_claimed_once(self) -> None:
        self.assertIsNone(self.table.claim_helper())
        self.assertTrue(self.table.report_helper("title_generation"))
        self.assertEqual(self.table.sizes(), (0, 1))
        self.assertEqual(self.table.claim_helper(), "title_generation")
        self.assertIsNone(self.table.claim_helper())

    def test_a_helper_report_expires(self) -> None:
        self.table.report_helper("compression")
        self.clock.now += sources.HELPER_REPORT_TTL_SECONDS + 0.1
        self.assertIsNone(self.table.claim_helper())
        self.assertEqual(self.table.sizes(), (0, 0))

    def test_two_pending_helper_reports_name_no_call(self) -> None:
        # Two helper calls overlap: which report belongs to which request is not
        # known, so neither is named. Each request still takes one report away.
        self.table.report_helper("title_generation")
        self.table.report_helper("compression")
        self.assertIsNone(self.table.claim_helper())
        self.assertEqual(self.table.sizes(), (0, 1))
        self.assertEqual(self.table.claim_helper(), "compression")

    def test_helper_reports_are_bounded_and_validated(self) -> None:
        for bad in ("", "Has Space", "x" * (sources.MAX_HELPER_TASK_CHARS + 1), "1st"):
            self.assertFalse(self.table.report_helper(bad))
        for _ in range(sources.HELPER_MAX_PENDING + 5):
            self.table.report_helper("vision")
        self.assertEqual(self.table.sizes(), (0, sources.HELPER_MAX_PENDING))


class ReportParserTest(unittest.TestCase):
    def test_the_two_report_shapes(self) -> None:
        session = sources.parse_report(
            json.dumps({"kind": "session", "session_id": CRON_SESSION, "platform": "cron"}).encode()
        )
        self.assertEqual(
            session, sources.Report("session", session_id=CRON_SESSION, platform="cron")
        )
        helper = sources.parse_report(b'{"kind":"helper","task":"title_generation"}')
        self.assertEqual(helper, sources.Report("helper", task="title_generation"))

    def test_anything_else_is_refused(self) -> None:
        for raw in (
            b"",
            b"not json",
            b"[]",
            b'"session"',
            b'{"kind":"other"}',
            b'{"kind":"session","session_id":7,"platform":"cron"}',
            b'{"kind":"session","session_id":"s","platform":["cron"]}',
            b'{"kind":"session","platform":"cron"}',
            b'{"kind":"helper","task":null}',
            b'{"kind":"helper"}',
            b"\xff\xfe",
        ):
            with self.subTest(raw=raw):
                self.assertIsNone(sources.parse_report(raw))


class PeerRuleTest(unittest.TestCase):
    def test_only_a_loopback_peer_on_a_loopback_address_without_a_forwarding_header(self) -> None:
        plain = ["Host", "Content-Type", "Content-Length"]
        self.assertTrue(source_report_allowed("127.0.0.1", "127.0.0.1", plain))
        self.assertTrue(source_report_allowed("::1", "::1", plain))
        self.assertFalse(source_report_allowed(NOT_LOOPBACK, "127.0.0.1", plain))
        # The proxy listens on every address and the connection came in on another one.
        self.assertFalse(source_report_allowed("127.0.0.1", NOT_LOOPBACK, plain))
        self.assertFalse(source_report_allowed("127.0.0.1", "127.0.0.1", [*plain, "Forwarded"]))
        self.assertFalse(
            source_report_allowed("127.0.0.1", "127.0.0.1", [*plain, "x-forwarded-for"])
        )
        self.assertFalse(source_report_allowed("", "127.0.0.1", plain))


class ContentTypeRuleTest(unittest.TestCase):
    def test_only_the_json_media_type_is_a_report(self) -> None:
        for value in ("application/json", "Application/JSON", "application/json; charset=utf-8"):
            with self.subTest(value=value):
                self.assertTrue(is_json_content_type(value))
        # The three types a web page can send across origins without a preflight, and others.
        for refused in (
            None,
            "",
            "text/plain",
            "text/plain;charset=UTF-8",
            "application/x-www-form-urlencoded",
            "multipart/form-data; boundary=x",
            "application/jsonx",
            "text/json",
            "application/json, text/plain",
        ):
            with self.subTest(refused=refused):
                self.assertFalse(is_json_content_type(refused))


class _FakeConnection:
    """Stands in for the accepted socket of one request; a test double.

    ``local`` is what ``getsockname`` reports, so a connection that came in on
    an address other than loopback can be shown to the handler without one.
    """

    def __init__(self, request: bytes, local: str | None) -> None:
        self._request = request
        self._local = local
        self.sent = b""

    def makefile(self, mode: str, *args: object) -> io.BytesIO:
        return io.BytesIO(self._request)

    def sendall(self, data: bytes) -> None:
        self.sent += data

    def settimeout(self, value: float | None) -> None:
        """The handler sets its time limits on the connection; nothing to do here."""

    def getsockname(self) -> tuple[str, int]:
        if self._local is None:
            raise OSError("socket gone")
        return (self._local, 8791)


class _CountingService:
    def __init__(self) -> None:
        self.reports: list[bytes] = []

    def handle_source_report(self, raw: bytes) -> Reply:
        self.reports.append(raw)
        return json_reply(200, {"ok": True})


class _FakeServer:
    def __init__(self) -> None:
        self.service = _CountingService()
        self.gate = server.GateTally(write=lambda line: None)


class HandlerLocalAddressTest(unittest.TestCase):
    """The handler passes the local address of the accepted connection to the rule."""

    BODY = b'{"kind":"helper","task":"compression"}'

    def post(self, peer: str, local: str | None) -> tuple[int, list[bytes]]:
        head = (
            f"POST {sources.SOURCE_REPORT_PATH} HTTP/1.1\r\nHost: 127.0.0.1:8791\r\n"
            f"Content-Type: application/json\r\nContent-Length: {len(self.BODY)}\r\n"
            "Connection: close\r\n\r\n"
        ).encode("ascii")
        connection = _FakeConnection(head + self.BODY, local)
        owner = _FakeServer()
        RouterHandler(connection, (peer, 50000), owner)  # type: ignore[arg-type]
        status = int(connection.sent.split(b" ", 2)[1])
        owner.gate.close()
        refused = owner.gate.counts()[server.REFUSED_PEER]
        self.assertEqual(refused, 0 if status == 200 else 1)
        return status, owner.service.reports

    def test_a_loopback_peer_on_a_loopback_local_address_is_served(self) -> None:
        self.assertEqual(self.post("127.0.0.1", "127.0.0.1"), (200, [self.BODY]))
        self.assertEqual(self.post("::1", "::1"), (200, [self.BODY]))

    def test_a_loopback_peer_on_another_local_address_is_refused_unread(self) -> None:
        # A proxy that listens on every address, reached through a non-loopback one.
        self.assertEqual(self.post("127.0.0.1", NOT_LOOPBACK), (403, []))

    def test_another_peer_is_refused_whatever_the_local_address(self) -> None:
        self.assertEqual(self.post(NOT_LOOPBACK, "127.0.0.1"), (403, []))
        self.assertEqual(self.post(NOT_LOOPBACK, NOT_LOOPBACK), (403, []))

    def test_an_unknown_local_address_is_refused(self) -> None:
        self.assertEqual(self.post("127.0.0.1", None), (403, []))


class SettingsTest(unittest.TestCase):
    def test_defaults(self) -> None:
        settings = config.load_settings({})
        self.assertEqual(settings.source_table_ttl_seconds, 1800.0)
        self.assertEqual(settings.source_table_max_entries, 512)

    def test_bad_values_fall_back_and_are_reported(self) -> None:
        settings = config.load_settings(
            {"A3_SOURCE_TABLE_TTL_SECONDS": "never", "A3_SOURCE_TABLE_MAX_ENTRIES": "0"}
        )
        self.assertEqual(settings.source_table_ttl_seconds, 1800.0)
        self.assertEqual(settings.source_table_max_entries, 512)
        self.assertEqual(len(settings.problems), 2)

    def test_log_schema_has_the_two_new_fields_and_no_session_field(self) -> None:
        self.assertIn("sourceBy", logs.ALLOWED_FIELDS)
        self.assertIn("helperTask", logs.ALLOWED_FIELDS)
        for name in ("sessionId", "session_id", "session"):
            self.assertNotIn(name, logs.ALLOWED_FIELDS)


class RouterCase(unittest.TestCase):
    def setUp(self) -> None:
        self.cloud = FakeBackend(fakes.CLOUD_SERVED, "cloud says hello")
        self.local = FakeBackend(fakes.LOCAL_SERVED, "local says hello")
        self.addCleanup(self.cloud.stop)
        self.addCleanup(self.local.stop)

    def router(self, **env: str) -> RouterHarness:
        harness = RouterHarness(self.cloud, self.local, env, True)
        self.addCleanup(harness.close)
        return harness

    def report(self, router: RouterHarness, payload: object) -> fakes.Result:
        return router.request(
            "POST", sources.SOURCE_REPORT_PATH, json.dumps(payload).encode(), JSON_HEADERS
        )

    def report_session(self, router: RouterHarness, session_id: str, platform: str) -> None:
        reply = self.report(
            router, {"kind": "session", "session_id": session_id, "platform": platform}
        )
        self.assertEqual((reply.status, reply.json), (200, {"ok": True}))

    def table(self, router: RouterHarness) -> dict[str, object]:
        """The ``sourceTable`` counts of ``/admin/state``."""
        counts = router.get("/admin/state").json["sourceTable"]
        assert isinstance(counts, dict)
        return counts

    def decision(self, router: RouterHarness, result: fakes.Result) -> fakes.Json:
        lines = [
            line
            for line in router.iter_request_logs(result.request_id)
            if line["kind"] == "route_decision"
        ]
        self.assertEqual(len(lines), 1)
        return lines[0]

    def ask(self, router: RouterHarness, session_id: str, text: str = "hello") -> fakes.Result:
        return router.post(fakes.ask(text), fakes.main_headers(session_id))

    def raw(self, router: RouterHarness, data: bytes, wait: float = 4.0) -> tuple[int, bool]:
        """Send raw bytes on a new connection: (status of the reply, connection closed)."""
        client = RawClient(router.port, wait)
        self.addCleanup(client.close)
        client.send(data)
        reply, closed = client.read_to_close()
        return status_of(reply), closed

    def gate(self, router: RouterHarness) -> dict[str, int]:
        """The ``gateRefusals`` counts of ``/admin/state``."""
        counts = router.get("/admin/state").json["gateRefusals"]
        assert isinstance(counts, dict)
        return counts


class SourceEndpointTest(RouterCase):
    def test_a_reported_cron_session_is_logged_as_cron_on_every_line_of_the_turn(self) -> None:
        router = self.router()
        self.report_session(router, CRON_SESSION, "cron")
        result = self.ask(router, CRON_SESSION)
        self.assertEqual(result.status, 200)
        lines = list(router.iter_request_logs(result.request_id))
        self.assertEqual(
            sorted(str(line["kind"]) for line in lines),
            ["model_call", "route_decision", "route_result"],
        )
        self.assertEqual({line["source"] for line in lines}, {"cron"})
        self.assertEqual(self.decision(router, result)["sourceBy"], "plugin")

    def test_sessions_with_the_same_prefix_get_different_labels(self) -> None:
        router = self.router()
        self.report_session(router, CRON_SESSION, "cron")
        self.report_session(router, OTHER_SESSION, "cli")
        self.report_session(router, CHAT_SESSION, "telegram")
        labels = [
            self.decision(router, self.ask(router, session))["source"]
            for session in (CRON_SESSION, OTHER_SESSION, CHAT_SESSION)
        ]
        self.assertEqual(labels, ["cron", "cli", "telegram"])

    def test_without_a_report_the_prefix_rule_still_labels(self) -> None:
        router = self.router()
        expected = {
            CRON_SESSION: ("cli_or_cron", "prefix"),
            "api-0123abcd": ("api_server", "prefix"),
            CHAT_SESSION: ("unknown", "none"),
        }
        for session, wanted in expected.items():
            with self.subTest(session=session[:6]):
                line = self.decision(router, self.ask(router, session))
                self.assertEqual((line["source"], line["sourceBy"]), wanted)
                self.assertIsNone(line["helperTask"])

    def test_a_report_for_one_session_does_not_label_another(self) -> None:
        router = self.router()
        self.report_session(router, CRON_SESSION, "cron")
        line = self.decision(router, self.ask(router, OTHER_SESSION))
        self.assertEqual((line["source"], line["sourceBy"]), ("cli_or_cron", "prefix"))

    def test_an_expired_report_falls_back_to_the_prefix(self) -> None:
        router = self.router(A3_SOURCE_TABLE_TTL_SECONDS="0.05")
        self.report_session(router, CRON_SESSION, "cron")
        time.sleep(0.12)
        line = self.decision(router, self.ask(router, CRON_SESSION))
        self.assertEqual((line["source"], line["sourceBy"]), ("cli_or_cron", "prefix"))

    def test_the_table_size_is_the_setting(self) -> None:
        router = self.router(A3_SOURCE_TABLE_MAX_ENTRIES="2")
        for index in range(4):
            self.report_session(router, f"local-{index:064d}", "cron")
        state = router.get("/admin/state").json
        self.assertEqual(state["sourceTable"], {"sessions": 2, "helperPending": 0})
        first = self.decision(router, self.ask(router, f"local-{0:064d}"))
        last = self.decision(router, self.ask(router, f"local-{3:064d}"))
        self.assertEqual((first["sourceBy"], last["sourceBy"]), ("prefix", "plugin"))

    def test_later_calls_of_a_turn_keep_the_label_of_the_first_call(self) -> None:
        router = self.router()
        self.report_session(router, CRON_SESSION, "cron")
        headers = fakes.main_headers(CRON_SESSION)
        first = router.post(fakes.ask("read the notes file"), headers)
        # The session is reported under another name before the second call.
        self.report_session(router, CRON_SESSION, "cli")
        items = [fakes.user_item("read the notes file"), *fakes.tool_round("c1", "{}", "ok")]
        second = router.post(fakes.main_request(items), headers)
        self.assertEqual(second.request_id, first.request_id)
        sources_seen = {line["source"] for line in router.iter_request_logs(first.request_id)}
        self.assertEqual(sources_seen, {"cron"})

    def test_a_helper_call_stays_auxiliary_and_carries_the_reported_task_name(self) -> None:
        router = self.router()
        reply = self.report(router, {"kind": "helper", "task": "title_generation"})
        self.assertEqual(reply.status, 200)
        named = router.post(fakes.title_request("Name this chat"), fakes.title_headers())
        line = self.decision(router, named)
        self.assertEqual(
            (line["source"], line["sourceBy"], line["helperTask"]),
            ("auxiliary", "shape", "title_generation"),
        )
        unnamed = router.post(fakes.title_request("Name that chat"), fakes.title_headers())
        line = self.decision(router, unnamed)
        self.assertEqual((line["source"], line["helperTask"]), ("auxiliary", None))

    def test_a_helper_report_is_not_given_to_a_main_call(self) -> None:
        router = self.router()
        self.report(router, {"kind": "helper", "task": "compression"})
        line = self.decision(router, self.ask(router, CRON_SESSION))
        self.assertIsNone(line["helperTask"])
        self.assertEqual(self.table(router)["helperPending"], 1)

    def test_a_session_report_never_relabels_a_helper_call(self) -> None:
        router = self.router()
        self.report_session(router, CRON_SESSION, "cron")
        headers = dict(fakes.title_headers(), session_id=CRON_SESSION)
        line = self.decision(router, router.post(fakes.title_request("Name it"), headers))
        self.assertEqual((line["source"], line["sourceBy"]), ("auxiliary", "shape"))

    def test_bad_reports_are_refused_and_change_nothing(self) -> None:
        router = self.router()
        bad_bodies = [
            b"",
            b"{",
            b"[]",
            b'{"kind":"session","session_id":"","platform":"cron"}',
            b'{"kind":"session","session_id":"local-1","platform":"no such platform"}',
            b'{"kind":"session","session_id":"local-1","platform":"auxiliary"}',
            b'{"kind":"helper","task":"Bad Task"}',
            b'{"kind":"job","name":"briefing"}',
        ]
        for body in bad_bodies:
            with self.subTest(body=body):
                reply = router.request("POST", sources.SOURCE_REPORT_PATH, body, JSON_HEADERS)
                self.assertEqual(reply.status, 400)
        self.assertEqual(self.table(router), {"sessions": 0, "helperPending": 0})
        counters = router.state.health()["counters"]
        assert isinstance(counters, dict)
        self.assertEqual(counters["source_reports_rejected"], len(bad_bodies))
        self.assertNotIn("source_reports_accepted", counters)

    def test_a_forwarded_report_is_refused(self) -> None:
        router = self.router()
        body = json.dumps({"kind": "session", "session_id": CRON_SESSION, "platform": "cron"})
        for name in ("X-Forwarded-For", "Forwarded"):
            headers = dict(JSON_HEADERS, **{name: "for=127.0.0.1"})
            reply = router.request("POST", sources.SOURCE_REPORT_PATH, body.encode(), headers)
            self.assertEqual(reply.status, 403)
        self.assertEqual(self.table(router)["sessions"], 0)
        line = self.decision(router, self.ask(router, CRON_SESSION))
        self.assertEqual(line["sourceBy"], "prefix")

    def test_a_report_with_an_origin_header_is_refused(self) -> None:
        # A browser adds Origin to a cross-origin POST; the plugin never sends one.
        router = self.router()
        body = json.dumps({"kind": "helper", "task": "title_generation"}).encode()
        for origin in ("http://page.example", "null", "http://127.0.0.1:8791"):
            headers = dict(JSON_HEADERS, Origin=origin)
            reply = router.request("POST", sources.SOURCE_REPORT_PATH, body, headers)
            self.assertEqual(reply.status, 403)
        self.assertEqual(self.table(router), {"sessions": 0, "helperPending": 0})

    def test_a_report_that_is_not_sent_as_json_is_refused(self) -> None:
        # What a page can post across origins without a preflight request.
        router = self.router()
        body = json.dumps({"kind": "helper", "task": "title_generation"}).encode()
        for headers in (
            {},
            {"Content-Type": "text/plain;charset=UTF-8"},
            {"Content-Type": "application/x-www-form-urlencoded"},
            {"Content-Type": "multipart/form-data; boundary=x"},
        ):
            with self.subTest(headers=headers):
                reply = router.request("POST", sources.SOURCE_REPORT_PATH, body, headers)
                self.assertEqual(reply.status, 415)
        self.assertEqual(self.table(router), {"sessions": 0, "helperPending": 0})
        typed = {"Content-Type": "application/json; charset=utf-8"}
        reply = router.request("POST", sources.SOURCE_REPORT_PATH, body, typed)
        self.assertEqual(reply.status, 200)
        self.assertEqual(self.table(router)["helperPending"], 1)

    def test_a_preflight_request_gets_no_permission(self) -> None:
        router = self.router()
        headers = {
            "Origin": "http://page.example",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type",
        }
        reply = router.request("OPTIONS", sources.SOURCE_REPORT_PATH, None, headers)
        self.assertGreaterEqual(reply.status, 400)
        self.assertFalse([name for name in reply.headers if name.startswith("access-control-")])

    def test_a_report_larger_than_the_limit_is_refused_unread(self) -> None:
        router = self.router()
        body = json.dumps(
            {"kind": "session", "session_id": CRON_SESSION, "platform": "cron", "pad": "x" * 5000}
        ).encode()
        self.assertGreater(len(body), sources.MAX_REPORT_BYTES)
        reply = router.request("POST", sources.SOURCE_REPORT_PATH, body, JSON_HEADERS)
        self.assertEqual(reply.status, 413)
        self.assertEqual(self.table(router)["sessions"], 0)

    def test_the_endpoint_has_no_get_form(self) -> None:
        router = self.router()
        self.assertEqual(router.get(sources.SOURCE_REPORT_PATH).status, 404)

    def test_the_session_id_is_never_written_to_the_log_or_to_the_status_pages(self) -> None:
        router = self.router()
        self.report_session(router, CRON_SESSION, "cron")
        self.report(router, {"kind": "helper", "task": "title_generation"})
        self.ask(router, CRON_SESSION)
        router.post(fakes.title_request("Name this chat"), fakes.title_headers())
        outputs = [
            router.log_text(),
            router.get("/admin/state").body.decode(),
            router.get("/health").body.decode(),
        ]
        digest = sources.session_digest(CRON_SESSION)
        for text in outputs:
            self.assertNotIn(CRON_SESSION, text)
            self.assertNotIn(CRON_SESSION[6:], text)
            self.assertNotIn(digest, text)
        # A report writes no log line of its own.
        kinds = {str(line["kind"]) for line in router.logs()}
        self.assertLessEqual(kinds, set(logs.KINDS))
        self.assertEqual(len(router.logs("route_decision")), 2)

    def test_reports_do_not_reach_a_backend(self) -> None:
        router = self.router()
        self.report_session(router, CRON_SESSION, "cron")
        self.report(router, {"kind": "helper", "task": "vision"})
        self.assertEqual(len(self.cloud.calls("")), 0)
        self.assertEqual(len(self.local.calls("/responses")), 0)


class AdminGateTest(RouterCase):
    """The rules of the HTTP front end for every path under ``/admin/``."""

    PATH = sources.SOURCE_REPORT_PATH
    REPORT = json.dumps(
        {"kind": "session", "session_id": CRON_SESSION, "platform": "cron"}
    ).encode()
    TYPED = "Content-Type: application/json"
    # What a page that reached the proxy by DNS rebinding sends: its own name.
    FOREIGN_HOSTS = (
        "page.example",
        "page.example:8791",
        "127.0.0.1.page.example",
        "localhost.page.example:8791",
    )

    def loopback_hosts(self, router: RouterHarness) -> list[str]:
        return [f"127.0.0.1:{router.port}", f"localhost:{router.port}", f"[::1]:{router.port}"]

    def own(self, router: RouterHarness) -> str:
        return f"Host: 127.0.0.1:{router.port}"

    def test_a_report_addressed_by_another_host_name_is_refused(self) -> None:
        router = self.router()
        for host in self.FOREIGN_HOSTS:
            with self.subTest(host=host):
                headers = dict(JSON_HEADERS, Host=host)
                reply = router.request("POST", self.PATH, self.REPORT, headers)
                self.assertEqual(reply.status, 403)
        self.assertEqual(self.table(router), {"sessions": 0, "helperPending": 0})
        line = self.decision(router, self.ask(router, CRON_SESSION))
        self.assertEqual(line["sourceBy"], "prefix")

    def test_a_report_without_exactly_one_host_header_is_refused(self) -> None:
        router = self.router()
        own, length = self.own(router), f"Content-Length: {len(self.REPORT)}"
        for lines in (
            (self.TYPED, length),
            (own, own, self.TYPED, length),
            (own, "Host: page.example", self.TYPED, length),
        ):
            with self.subTest(hosts=sum(line.startswith("Host") for line in lines)):
                got = self.raw(router, head("POST", self.PATH, *lines) + self.REPORT)
                self.assertEqual(got, (403, True))
        self.assertEqual(self.table(router)["sessions"], 0)

    def test_every_loopback_host_name_is_served_on_the_admin_paths(self) -> None:
        router = self.router()
        for host in self.loopback_hosts(router):
            with self.subTest(host=host):
                headers = dict(JSON_HEADERS, Host=host)
                report = router.request("POST", self.PATH, self.REPORT, headers)
                self.assertEqual(report.status, 200)
                self.assertEqual(router.get("/admin/state", {"Host": host}).status, 200)
                switch = router.request(
                    "POST", server.ADMIN_SIMULATE_PATH, b'{"on": false}', headers
                )
                self.assertEqual(switch.status, 200)
        self.assertEqual(sum(self.gate(router).values()), 0)

    def test_a_web_page_cannot_switch_the_rate_limit_simulation(self) -> None:
        router = self.router()
        own = f"127.0.0.1:{router.port}"
        attempts = [
            # A form or a fetch of another page: the browser names the page in Origin.
            {"Content-Type": "text/plain", "Origin": "http://page.example", "Host": own},
            {"Content-Type": "application/json", "Origin": "null", "Host": own},
            {"Content-Type": "text/plain", "Origin": f"http://{own}", "Host": own},
            # A page that reached the proxy by DNS rebinding: Host is the name of the page.
            {"Content-Type": "text/plain", "Host": "page.example:8791"},
            {
                "Content-Type": "application/json",
                "Origin": "http://page.example:8791",
                "Host": "page.example:8791",
            },
        ]
        for headers in attempts:
            with self.subTest(headers=headers):
                reply = router.request("POST", server.ADMIN_SIMULATE_PATH, b'{"on": true}', headers)
                self.assertEqual(reply.status, 403)
                self.assertNotIn(b"simulate429", reply.body)
        self.assertFalse(router.state.snapshot().simulate_429)
        changes = [r for r in router.logs("state_change") if r["event"] == "simulate_429"]
        self.assertEqual(changes, [])
        # The owner's command keeps working, with the documented header and with
        # the type curl sends when none is named.
        for content_type in ("application/json", "application/x-www-form-urlencoded"):
            for on in (True, False):
                reply = router.request(
                    "POST",
                    server.ADMIN_SIMULATE_PATH,
                    json.dumps({"on": on}).encode(),
                    {"Content-Type": content_type},
                )
                wanted = {"on": on, "sources": ["switch"] if on else []}
                self.assertEqual((reply.status, reply.json["simulate429"]), (200, wanted))

    def test_a_web_page_cannot_read_the_admin_state(self) -> None:
        router = self.router()
        own = f"127.0.0.1:{router.port}"
        for headers in (
            {"Host": "page.example:8791"},
            {"Host": "page.example", "Origin": "http://page.example"},
            {"Host": own, "Origin": "http://page.example"},
        ):
            with self.subTest(headers=headers):
                reply = router.get("/admin/state", headers)
                self.assertEqual(reply.status, 403)
                self.assertNotIn(b"counters", reply.body)
                self.assertFalse([n for n in reply.headers if n.startswith("access-control-")])
        self.assertEqual(router.get("/admin/state").status, 200)

    def test_the_model_paths_have_no_host_rule(self) -> None:
        # Hermes names the proxy by a loopback name; a deployment may put another name in front.
        router = self.router()
        hosts = [*self.loopback_hosts(router), "assistant.example", "assistant.example:443"]
        for index, host in enumerate(hosts):
            with self.subTest(host=host):
                headers = dict(fakes.main_headers(f"local-{index:064d}"), Host=host)
                for path in ("/v1/responses", "/responses"):
                    result = router.post(fakes.ask(f"hello {path}"), headers, path)
                    self.assertEqual(
                        (result.status, result.target, result.text),
                        (200, "local", "local says hello"),
                    )
                self.assertEqual(router.get("/v1/models", headers).status, 200)
                self.assertEqual(router.get("/health", {"Host": host}).status, 200)
        self.assertEqual(sum(self.gate(router).values()), 0)

    def test_an_admin_post_must_state_its_length_in_one_plain_header(self) -> None:
        router = self.router()
        own, size = self.own(router), len(self.REPORT)
        for lines in (
            (),
            (f"Content-Length: +{size}",),
            (f"Content-Length: {size}", f"Content-Length: {size}"),
            (f"Content-Length: {size:#x}",),
            ("Transfer-Encoding: chunked",),
        ):
            with self.subTest(lines=lines):
                data = head("POST", self.PATH, own, self.TYPED, *lines) + self.REPORT
                self.assertEqual(self.raw(router, data), (411, True))
        switch = head("POST", server.ADMIN_SIMULATE_PATH, own) + b'{"on": true}'
        self.assertEqual(self.raw(router, switch), (411, True))
        self.assertFalse(router.state.snapshot().simulate_429)
        self.assertEqual(self.table(router)["sessions"], 0)
        counters = router.state.health()["counters"]
        assert isinstance(counters, dict)
        self.assertNotIn("source_reports_rejected", counters)
        self.assertEqual(self.gate(router)["411_length_required"], 6)

    def test_every_gate_refusal_is_counted_under_a_fixed_name(self) -> None:
        router = self.router()
        own = self.own(router)

        def post(headers: dict[str, str], body: bytes = self.REPORT) -> int:
            return router.request("POST", self.PATH, body, headers).status

        self.assertEqual(post(dict(JSON_HEADERS, Forwarded="for=127.0.0.1")), 403)
        self.assertEqual(post(dict(JSON_HEADERS, Origin="http://page.example")), 403)
        self.assertEqual(post(dict(JSON_HEADERS, Host="page.example")), 403)
        self.assertEqual(post({"Content-Type": "text/plain"}), 415)
        self.assertEqual(post(JSON_HEADERS, b"x" * (sources.MAX_REPORT_BYTES + 1)), 413)
        unsized = head("POST", self.PATH, own, self.TYPED) + self.REPORT
        self.assertEqual(self.raw(router, unsized), (411, True))
        with mock.patch.object(server, "ADMIN_BODY_SECONDS", 0.2):
            unsent = head("POST", self.PATH, own, self.TYPED, "Content-Length: 50")
            self.assertEqual(self.raw(router, unsent), (408, True))
        self.assertEqual(router.get("/admin/state", {"Origin": "http://page.example"}).status, 403)
        state = router.get("/admin/state").json
        self.assertEqual(
            state["gateRefusals"],
            {
                "403_peer": 1,
                "403_origin": 2,
                "403_host": 1,
                "408_body_timeout": 1,
                "411_length_required": 1,
                "413_too_large": 1,
                "415_content_type": 1,
            },
        )
        self.assertEqual(state["sourceTallies"], router.service.sources.tallies())
        self.assertEqual(state["clientsGone"], 0)
        self.assertEqual(state["sourceTable"], {"sessions": 0, "helperPending": 0})
        # Fixed names and whole numbers: nothing a refused request sent is shown.
        self.assertNotIn("page.example", json.dumps(state))

    def test_the_tallies_of_the_source_table_are_shown_in_the_admin_state(self) -> None:
        router = self.router(A3_SOURCE_TABLE_MAX_ENTRIES="2")
        self.report_session(router, CRON_SESSION, "cron")
        self.report_session(router, CRON_SESSION, "telegram")
        for index in range(3):
            self.report_session(router, f"flood-{index}", "cli")
        for task in ("vision", "compression"):
            self.report(router, {"kind": "helper", "task": task})
        router.post(fakes.title_request("Name this chat"), fakes.title_headers())
        expected = {
            "sessionsRelabeled": 1,
            "sessionsEvicted": 2,
            "helpersDropped": 0,
            "helpersAmbiguous": 1,
        }
        self.assertEqual(router.get("/admin/state").json["sourceTallies"], expected)
        switched = router.request("POST", server.ADMIN_SIMULATE_PATH, b'{"on": false}')
        self.assertEqual(switched.json["sourceTallies"], expected)
        self.assertNotIn("sourceTallies", router.get("/health").json)

    def test_a_refused_admin_post_is_answered_before_its_body_is_read(self) -> None:
        # Each request announces 50 body bytes and sends none. A handler that
        # read the body first would wait ADMIN_BODY_SECONDS (5 s) and answer 408.
        self.assertGreaterEqual(server.ADMIN_BODY_SECONDS, 5.0)
        router = self.router()
        own, length = self.own(router), "Content-Length: 50"
        refused = {
            "origin": (403, (own, self.TYPED, "Origin: http://page.example", length)),
            "empty origin": (403, (own, self.TYPED, "Origin:", length)),
            "forwarded": (403, (own, self.TYPED, "Forwarded: for=127.0.0.1", length)),
            "x-forwarded-for": (403, (own, self.TYPED, "X-Forwarded-For: 127.0.0.1", length)),
            "foreign host": (403, ("Host: page.example:8791", self.TYPED, length)),
            "no host": (403, (self.TYPED, length)),
        }
        for path in (self.PATH, server.ADMIN_SIMULATE_PATH):
            for rule, (status, lines) in refused.items():
                with self.subTest(path=path, rule=rule):
                    started = time.monotonic()
                    got = self.raw(router, head("POST", path, *lines), wait=8.0)
                    self.assertEqual(got, (status, True))
                    self.assertLess(time.monotonic() - started, 2.5)
        # The media type rule of the source endpoint also comes before the body.
        started = time.monotonic()
        untyped = head("POST", self.PATH, own, "Content-Type: text/plain", length)
        self.assertEqual(self.raw(router, untyped, wait=8.0), (415, True))
        self.assertLess(time.monotonic() - started, 2.5)
        counts = self.gate(router)
        self.assertEqual(counts["408_body_timeout"], 0)
        self.assertEqual((counts["403_origin"], counts["403_peer"], counts["403_host"]), (4, 4, 4))
        self.assertFalse(router.state.snapshot().simulate_429)

    def test_the_simulation_switch_takes_a_small_body_only(self) -> None:
        router = self.router()
        switch = b'{"on": true}'
        padded = switch + b" " * (server.MAX_ADMIN_BODY_BYTES + 1 - len(switch))
        self.assertEqual(json.loads(padded), {"on": True})
        reply = router.request("POST", server.ADMIN_SIMULATE_PATH, padded, JSON_HEADERS)
        self.assertEqual(reply.status, 413)
        self.assertFalse(router.state.snapshot().simulate_429)
        self.assertEqual(self.gate(router)["413_too_large"], 1)
        # One byte fewer is inside the limit and is served.
        reply = router.request("POST", server.ADMIN_SIMULATE_PATH, padded[:-1], JSON_HEADERS)
        wanted = {"on": True, "sources": ["switch"]}
        self.assertEqual((reply.status, reply.json["simulate429"]), (200, wanted))

    def test_a_length_that_is_no_usable_number_is_refused_and_raises_nothing(self) -> None:
        router = self.router()
        own = self.own(router).encode("ascii")
        # Digits to Python that are not ASCII digits (superscript two, Latin-1),
        # and more digits than int() converts.
        lengths = {
            "superscript": (bytes([0xB2]), 411),
            "superscript after a digit": (b"1" + bytes([0xB2]), 411),
            "5000 digits": (b"9" * 5000, 413),
            "19 digits": (b"1" + b"0" * 18, 413),
        }
        self.assertTrue(chr(0xB2).isdigit())
        # The first refusal writes the aggregated line; made here, outside the capture.
        self.assertEqual(router.get("/admin/state", {"Host": "page.example"}).status, 403)
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            for path in (self.PATH, server.ADMIN_SIMULATE_PATH):
                for name, (value, status) in lengths.items():
                    with self.subTest(path=path, length=name):
                        data = b"\r\n".join(
                            [
                                f"POST {path} HTTP/1.1".encode("ascii"),
                                own,
                                self.TYPED.encode("ascii"),
                                b"Content-Length: " + value,
                                b"",
                                b"",
                            ]
                        )
                        self.assertEqual(self.raw(router, data), (status, True))
        self.assertEqual(stderr.getvalue(), "")
        counts = self.gate(router)
        self.assertEqual((counts["411_length_required"], counts["413_too_large"]), (4, 4))
        self.assertEqual(router.get("/admin/state").json["clientsGone"], 0)
        self.assertEqual(self.table(router)["sessions"], 0)
        self.assertFalse(router.state.snapshot().simulate_429)

    def test_closing_the_server_writes_what_was_refused_after_the_last_line(self) -> None:
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            router = RouterHarness(self.cloud, self.local, {}, True)
            try:
                for _ in range(3):
                    reply = router.get("/admin/state", {"Host": "page.example"})
                    self.assertEqual(reply.status, 403)
                written = stderr.getvalue().splitlines()
            finally:
                router.close()
        start = "a3-router: requests refused or dropped since the start: "
        self.assertEqual(written, [start + "403_host=1"])
        self.assertEqual(
            stderr.getvalue().splitlines(), [start + "403_host=1", start + "403_host=3"]
        )

    def test_a_flood_of_refused_requests_writes_one_line_in_all(self) -> None:
        router = self.router()
        log_before = router.log_text()
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            for index in range(40):
                headers = dict(JSON_HEADERS, Host=f"page{index}.example")
                reply = router.request("POST", self.PATH, self.REPORT, headers)
                self.assertEqual(reply.status, 403)
            for _ in range(10):
                reply = router.request("POST", self.PATH, self.REPORT, {})
                self.assertEqual(reply.status, 415)
        lines = stderr.getvalue().splitlines()
        self.assertEqual(len(lines), 1, lines)
        self.assertEqual(
            lines[0], "a3-router: requests refused or dropped since the start: 403_host=1"
        )
        self.assertNotIn("example", stderr.getvalue())
        self.assertEqual(router.log_text(), log_before)
        counts = self.gate(router)
        self.assertEqual((counts["403_host"], counts["415_content_type"]), (40, 10))

    def test_a_client_that_went_away_is_counted_and_writes_no_line(self) -> None:
        router = self.router()
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            for error in (BrokenPipeError(), ConnectionResetError(), TimeoutError()):
                try:
                    raise error
                except OSError:
                    router.server.handle_error(None, ("127.0.0.1", 50000))
        # One line for the three of them, written at the first, with no error text.
        self.assertEqual(
            stderr.getvalue(),
            "a3-router: requests refused or dropped since the start: client_gone=1\n",
        )
        self.assertEqual(router.get("/admin/state").json["clientsGone"], 3)
        # Any other error still names its type, and only its type.
        with contextlib.redirect_stderr(stderr):
            try:
                raise KeyError("PRIVATE-TEXT-SENTINEL")
            except KeyError:
                router.server.handle_error(None, ("127.0.0.1", 50000))
        self.assertEqual(stderr.getvalue().splitlines()[1:], ["a3-router: handler error KeyError"])


class SlowClientTest(RouterCase):
    """A client that stops sending cannot hold a handler thread for ever."""

    TYPED = "Content-Type: application/json"

    def own(self, router: RouterHarness) -> str:
        return f"Host: 127.0.0.1:{router.port}"

    def test_a_declared_but_unsent_admin_body_is_answered_and_the_connection_closed(self) -> None:
        router = self.router()
        with mock.patch.object(server, "ADMIN_BODY_SECONDS", 0.2):
            for path in (sources.SOURCE_REPORT_PATH, server.ADMIN_SIMULATE_PATH):
                with self.subTest(path=path):
                    started = time.monotonic()
                    unsent = head("POST", path, self.own(router), self.TYPED, "Content-Length: 100")
                    self.assertEqual(self.raw(router, unsent), (408, True))
                    self.assertLess(time.monotonic() - started, 3.0)
        self.assertEqual(self.gate(router)["408_body_timeout"], 2)
        self.assertEqual(self.table(router), {"sessions": 0, "helperPending": 0})
        self.assertFalse(router.state.snapshot().simulate_429)

    def test_an_admin_body_sent_one_byte_at_a_time_has_the_time_limit_in_all(self) -> None:
        # Every byte arrives well inside the idle time of the connection, so only
        # a limit on the whole body ends this request.
        router = self.router()
        client = RawClient(router.port, 4.0)
        self.addCleanup(client.close)
        stop = threading.Event()

        def drip() -> None:
            for _ in range(200):
                if stop.wait(0.05):
                    return
                try:
                    client.send(b" ")
                except OSError:
                    return

        sender = threading.Thread(target=drip, daemon=True)
        with mock.patch.object(server, "ADMIN_BODY_SECONDS", 0.4):
            started = time.monotonic()
            client.send(
                head(
                    "POST",
                    sources.SOURCE_REPORT_PATH,
                    self.own(router),
                    self.TYPED,
                    "Content-Length: 200",
                )
            )
            sender.start()
            reply, closed = client.read_to_close()
            elapsed = time.monotonic() - started
            stop.set()
            sender.join(2.0)
        self.assertEqual((status_of(reply), closed), (408, True))
        self.assertLess(elapsed, 3.0)

    def test_a_declared_but_unsent_model_request_body_is_answered_and_closed(self) -> None:
        router = self.router()
        with mock.patch.object(server, "IDLE_TIMEOUT_SECONDS", 0.2):
            unsent = head(
                "POST", "/v1/responses", self.own(router), self.TYPED, "Content-Length: 100"
            )
            self.assertEqual(self.raw(router, unsent), (408, True))
        self.assertEqual(len(self.local.calls("")) + len(self.cloud.calls("")), 0)
        self.assertEqual(self.gate(router)["408_body_timeout"], 1)

    def test_a_request_head_that_never_ends_is_dropped(self) -> None:
        router = self.router()
        with mock.patch.object(server, "IDLE_TIMEOUT_SECONDS", 0.2):
            for data in (
                b"POST /admin/sou",
                b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\nX-Slow: ",
            ):
                with self.subTest(data=data[:12]):
                    client = RawClient(router.port, 3.0)
                    self.addCleanup(client.close)
                    client.send(data)
                    self.assertEqual(client.read_to_close(), (b"", True))

    def test_a_kept_connection_is_served_again_inside_the_idle_time(self) -> None:
        router = self.router()
        with mock.patch.object(server, "IDLE_TIMEOUT_SECONDS", 1.5):
            client = RawClient(router.port, 3.0)
            self.addCleanup(client.close)
            for _ in range(3):
                client.send(head("GET", "/health", self.own(router)))
                self.assertEqual(status_of(client.read_reply()), 200)
                time.sleep(0.2)

    def test_a_kept_connection_has_the_idle_time_again_after_an_admin_body(self) -> None:
        # The body of an admin request is read with what is left of its own,
        # shorter time; the connection must not keep that as its idle time.
        router = self.router()
        body = b'{"on": false}'
        with (
            mock.patch.object(server, "ADMIN_BODY_SECONDS", 0.3),
            mock.patch.object(server, "IDLE_TIMEOUT_SECONDS", 3.0),
        ):
            client = RawClient(router.port, 4.0)
            self.addCleanup(client.close)
            lines = (self.own(router), self.TYPED, f"Content-Length: {len(body)}")
            client.send(head("POST", server.ADMIN_SIMULATE_PATH, *lines) + body)
            self.assertEqual(status_of(client.read_reply()), 200)
            time.sleep(0.7)
            client.send(head("GET", "/health", self.own(router)))
            self.assertEqual(status_of(client.read_reply()), 200)

    def test_the_idle_time_is_longer_than_the_keep_alive_of_the_hermes_client(self) -> None:
        # The pinned Hermes drops an idle connection to its model endpoint after
        # 20 seconds (agent/process_bootstrap.py:291, keepalive_expiry=20.0). The
        # proxy must wait longer, so that the client is the side that closes.
        self.assertGreater(server.IDLE_TIMEOUT_SECONDS, 20.0)
        # A report of the plugin has at most 2 seconds in all (source_report.py).
        self.assertGreaterEqual(server.ADMIN_BODY_SECONDS, source_report.MAX_TIMEOUT_SECONDS)


class GateTallyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.lines: list[str] = []
        self.timers = FakeTimers()
        self.tally = server.GateTally(60.0, self.clock, self.lines.append, self.timers)

    def test_one_line_per_interval_with_the_totals_so_far(self) -> None:
        self.tally.note(server.REFUSED_HOST)
        self.assertEqual(len(self.lines), 1)
        for _ in range(500):
            self.tally.note(server.REFUSED_ORIGIN)
        self.clock.now += 59
        self.tally.note(server.REFUSED_HOST)
        self.assertEqual(len(self.lines), 1)
        self.clock.now += 1
        self.tally.note(server.REFUSED_HOST)
        self.assertEqual(len(self.lines), 2)
        self.assertIn("403_host=3", self.lines[1])
        self.assertIn("403_origin=500", self.lines[1])
        # What was counted after the last line is written when the server closes.
        self.tally.note(server.REFUSED_TOO_LARGE)
        self.tally.flush()
        self.assertEqual(len(self.lines), 3)
        self.assertIn("413_too_large=1", self.lines[2])
        self.tally.flush()
        self.assertEqual(len(self.lines), 3)

    def test_the_end_of_a_burst_is_written_when_the_interval_ends(self) -> None:
        # No further event arrives after the burst: a timer writes the line.
        self.tally.note(server.REFUSED_HOST)
        self.assertEqual(self.timers.started, [])
        self.clock.now += 10
        for _ in range(49):
            self.tally.note(server.REFUSED_HOST)
        self.assertEqual(len(self.lines), 1)
        self.assertEqual([timer.seconds for timer in self.timers.started], [50.0])
        self.clock.now += 50
        self.timers.started[0].fire()
        start = "a3-router: requests refused or dropped since the start: "
        self.assertEqual(self.lines, [start + "403_host=1", start + "403_host=50"])
        # Nothing new: no line, and the next event inside the interval starts a new timer.
        self.clock.now += 5
        self.tally.note(server.REFUSED_ORIGIN)
        self.assertEqual(len(self.lines), 2)
        self.assertEqual([timer.seconds for timer in self.timers.started], [50.0, 55.0])

    def test_a_timer_never_writes_a_second_line_inside_one_interval(self) -> None:
        self.tally.note(server.REFUSED_HOST)
        self.clock.now += 10
        self.tally.note(server.REFUSED_HOST)
        late = self.timers.started[0]
        # The timer is late; an event after the interval writes the line itself.
        self.clock.now += 51
        self.tally.note(server.REFUSED_HOST)
        self.assertEqual(len(self.lines), 2)
        self.clock.now += 1
        self.tally.note(server.REFUSED_HOST)
        late.fire()
        self.assertEqual(len(self.lines), 2)
        # It waits for the rest of the new interval instead.
        self.assertEqual([timer.seconds for timer in self.timers.started], [50.0, 59.0])
        self.clock.now += 59
        self.timers.started[1].fire()
        self.assertEqual(len(self.lines), 3)
        self.assertIn("403_host=4", self.lines[2])
        # A timer with nothing to report writes nothing.
        self.timers.started[1].fire()
        self.assertEqual(len(self.lines), 3)

    def test_close_stops_the_timer_and_writes_the_rest(self) -> None:
        self.tally.note(server.REFUSED_HOST)
        self.tally.note(server.REFUSED_ORIGIN)
        timer = self.timers.started[0]
        self.tally.close()
        self.assertTrue(timer.cancelled)
        self.assertEqual(len(self.lines), 2)
        self.assertIn("403_origin=1", self.lines[1])
        # After the close a late timer and a late event start nothing.
        timer.fire()
        self.tally.note(server.REFUSED_HOST)
        self.assertEqual(len(self.lines), 2)
        self.assertEqual(len(self.timers.started), 1)
        self.assertEqual(self.tally.counts()[server.REFUSED_HOST], 2)

    def test_a_timer_that_cannot_be_started_costs_no_count_and_raises_nothing(self) -> None:
        def no_thread(seconds: float, call: object) -> FakeTimers.Timer:
            raise RuntimeError("can't start new thread")

        tally = server.GateTally(60.0, self.clock, self.lines.append, no_thread)
        for _ in range(3):
            tally.note(server.REFUSED_HOST)
        self.assertEqual(len(self.lines), 1)
        tally.close()
        self.assertEqual(len(self.lines), 2)
        self.assertIn("403_host=3", self.lines[1])

    def test_the_real_timer_writes_the_end_of_a_burst_without_a_further_event(self) -> None:
        written = threading.Event()
        lines: list[str] = []

        def write(line: str) -> None:
            lines.append(line)
            if len(lines) == 2:
                written.set()

        tally = server.GateTally(0.3, write=write)
        self.addCleanup(tally.close)
        started = time.monotonic()
        for _ in range(20):
            tally.note(server.REFUSED_HOST)
        self.assertEqual(len(lines), 1)
        self.assertTrue(written.wait(5.0))
        self.assertGreaterEqual(time.monotonic() - started, 0.25)
        self.assertIn("403_host=20", lines[1])
        time.sleep(0.5)
        self.assertEqual(len(lines), 2)

    def test_only_the_fixed_names_are_counted(self) -> None:
        before = self.tally.counts()
        self.assertEqual(set(before), set(server.TALLY_NAMES))
        self.assertEqual(set(before.values()), {0})
        self.tally.note("page.example")
        self.assertEqual(self.tally.counts(), before)
        self.assertEqual(self.lines, [])

    def test_a_line_that_cannot_be_written_is_dropped_and_the_count_is_kept(self) -> None:
        closed = io.StringIO()
        closed.close()
        tally = server.GateTally()
        with contextlib.redirect_stderr(closed):
            tally.note(server.REFUSED_HOST)
            tally.note(server.REFUSED_HOST)
            tally.close()
        self.assertEqual(tally.counts()[server.REFUSED_HOST], 2)


class ForgedReportTest(RouterCase):
    """What a report from a process that is not the plugin can and cannot change.

    The endpoint has no authentication, so these tests post the reports
    themselves, the way any process on the host could. A report is a log label
    and nothing else: the tests show that the label can be forged and that
    routing is the same whatever it says.
    """

    PRIVATE_TEXT = "This is private: remember the door code is on the fridge."
    REASONING_TEXT = "Prove step by step that the sum of two even numbers is even."
    LABELS = (None, "cron", "cli", "telegram", "api_server", "owner")
    # Log fields that differ between two runs of the same request, and the two label fields.
    CLOCK_FIELDS = ("ts", "requestId", "latencyMs", "ttfbMs")
    LABEL_FIELDS = ("source", "sourceBy")
    # Reply headers that differ between any two requests: the clock and the request id.
    VOLATILE_REPLY_HEADERS = ("date", "x-a3-request-id")

    def routing_output(self, label: str | None, text: str) -> tuple[bytes, object]:
        """All a new router did for one turn, the label left out, and the label it logged.

        The bytes hold the reply to the caller (status, body, every header
        with its value except the date and the request id), the request each
        backend received (method, path, every header with its value, body) and
        every log line of the request without its clock fields.
        """
        router = self.router()
        for backend in (self.cloud, self.local):
            backend.requests.clear()
        if label is not None:
            self.report_session(router, CRON_SESSION, label)
        result = self.ask(router, CRON_SESSION, text)
        lines = list(router.iter_request_logs(result.request_id))
        logged = {line["source"] for line in lines}
        self.assertEqual(len(logged), 1)
        dropped = (*self.CLOCK_FIELDS, *self.LABEL_FIELDS)
        output = {
            "reply": [
                result.status,
                result.target,
                result.rule,
                result.body.hex(),
                sorted(
                    (name, value)
                    for name, value in result.headers.items()
                    if name not in self.VOLATILE_REPLY_HEADERS
                ),
            ],
            "upstream": [
                [name, call.method, call.path, sorted(call.headers.items()), call.body.hex()]
                for name, backend in (("cloud", self.cloud), ("local", self.local))
                for call in backend.calls("")
            ],
            "log": [{k: v for k, v in line.items() if k not in dropped} for line in lines],
        }
        return json.dumps(output, sort_keys=True).encode(), logged.pop()

    def routes(self, router: RouterHarness, text: str) -> set[tuple[object, ...]]:
        """The route of the same message in one session per label; None is no report."""
        seen: set[tuple[object, ...]] = set()
        for index, label in enumerate(self.LABELS):
            session = f"local-{index:064d}"
            if label is not None:
                self.report_session(router, session, label)
            line = self.decision(router, self.ask(router, session, text))
            if label is not None:
                self.assertEqual((line["source"], line["sourceBy"]), (label, "plugin"))
            seen.add((line["target"], line["reason"], line["model"], line["privacy"]))
        return seen

    def test_no_label_moves_a_private_turn_off_the_local_model(self) -> None:
        router = self.router()
        seen = self.routes(router, self.PRIVATE_TEXT)
        self.assertEqual(len(seen), 1, seen)
        target, reason, _, privacy = next(iter(seen))
        self.assertEqual((target, reason, privacy), ("local", "privacy_sensitive", True))
        self.assertEqual(len(self.cloud.calls("")), 0)

    def test_no_label_changes_the_route_of_any_other_turn(self) -> None:
        router = self.router()
        for text in ("hello", self.REASONING_TEXT):
            with self.subTest(text=text[:5]):
                self.assertEqual(len(self.routes(router, text)), 1)

    def test_routing_output_is_byte_identical_whatever_label_is_reported(self) -> None:
        wanted = {
            self.PRIVATE_TEXT: "local",
            "hello": "local",
            self.REASONING_TEXT: "cloud",
        }
        for text, target in wanted.items():
            with self.subTest(text=text[:5]):
                outputs = {label: self.routing_output(label, text) for label in self.LABELS}
                # The label did reach the log, so the comparison is not empty.
                logged = {label: seen for label, (_, seen) in outputs.items()}
                self.assertEqual(logged.pop(None), "cli_or_cron")
                self.assertEqual(logged, {label: label for label in self.LABELS if label})
                first = outputs[None][0]
                compared = json.loads(first)
                self.assertEqual(compared["reply"][1], target)
                self.assertEqual(len(compared["upstream"]), 1)
                # Header values are in the comparison, on both sides.
                reply_headers = dict(compared["reply"][4])
                self.assertEqual(reply_headers["x-a3-target"], target)
                self.assertIn("content-type", reply_headers)
                self.assertFalse(set(reply_headers) & set(self.VOLATILE_REPLY_HEADERS))
                upstream_headers = dict(compared["upstream"][0][3])
                self.assertEqual(upstream_headers["session_id"], CRON_SESSION)
                self.assertIn("content-length", upstream_headers)
                for label, (output, _) in outputs.items():
                    self.assertEqual(output, first, label)

    def test_the_last_report_wins_whoever_sent_it(self) -> None:
        # Three reports written by this test, in order. Nothing here says which
        # of them came from the plugin: the table cannot tell either.
        router = self.router()
        self.report_session(router, CRON_SESSION, "cron")
        self.report_session(router, CRON_SESSION, "telegram")
        second = self.decision(router, self.ask(router, CRON_SESSION, "first question"))
        self.assertEqual((second["source"], second["sourceBy"]), ("telegram", "plugin"))
        self.report_session(router, CRON_SESSION, "cron")
        third = self.decision(router, self.ask(router, CRON_SESSION, "second question"))
        self.assertEqual((third["source"], third["sourceBy"]), ("cron", "plugin"))
        self.assertEqual(router.service.sources.tallies()["sessionsRelabeled"], 2)

    def test_a_forger_that_keeps_posting_can_hold_the_label_and_moves_no_turn(self) -> None:
        # The real hook reports "cron" immediately before each request while
        # another thread keeps reporting "telegram" for the same session. Which
        # label a line gets is a race the plugin does not reliably win, so it is
        # not asserted; what is asserted is that no turn is routed differently.
        router = self.router()
        url = f"http://127.0.0.1:{router.port}{sources.SOURCE_REPORT_PATH}"
        reporter = source_report.SourceReporter(
            {source_report.ENV_URL: url, source_report.ENV_TIMEOUT: "2"}
        )
        self.report_session(router, CRON_SESSION, "telegram")
        forged = json.dumps(
            {"kind": "session", "session_id": CRON_SESSION, "platform": "telegram"}
        ).encode()
        stop = threading.Event()

        def forge() -> None:
            while not stop.is_set():
                router.request("POST", sources.SOURCE_REPORT_PATH, forged, JSON_HEADERS)

        forger = threading.Thread(target=forge, daemon=True)
        forger.start()
        lines = []
        try:
            for index in range(12):
                reporter.on_pre_api_request(session_id=CRON_SESSION, platform="cron")
                text = f"{self.PRIVATE_TEXT} ({index})"
                lines.append(self.decision(router, self.ask(router, CRON_SESSION, text)))
        finally:
            stop.set()
            forger.join(5.0)
        self.assertLessEqual({line["source"] for line in lines}, {"cron", "telegram"})
        self.assertEqual(
            {(line["target"], line["reason"], line["privacy"]) for line in lines},
            {("local", "privacy_sensitive", True)},
        )
        self.assertEqual(len(self.cloud.calls("")), 0)
        self.assertEqual(len(self.local.calls("/responses")), 12)
        # The dispute is visible as a count, never as a statement of which label was true.
        self.assertGreater(router.service.sources.tallies()["sessionsRelabeled"], 0)

    def test_a_flood_of_reports_costs_no_memory_and_writes_no_log_line(self) -> None:
        router = self.router(A3_SOURCE_TABLE_MAX_ENTRIES="4")
        self.report_session(router, CRON_SESSION, "cron")
        log_before = router.log_text()
        for index in range(60):
            self.report_session(router, f"flood-{index}", "telegram")
            self.report(router, {"kind": "helper", "task": "vision"})
        self.assertEqual(router.log_text(), log_before)
        self.assertEqual(
            self.table(router), {"sessions": 4, "helperPending": sources.HELPER_MAX_PENDING}
        )
        tallies = router.service.sources.tallies()
        self.assertEqual(tallies["sessionsEvicted"], 61 - 4)
        self.assertEqual(tallies["helpersDropped"], 60 - sources.HELPER_MAX_PENDING)
        # The real report was pushed out: its session is back on the fallback
        # label, not on a label the flood chose.
        line = self.decision(router, self.ask(router, CRON_SESSION))
        self.assertEqual((line["source"], line["sourceBy"]), ("cli_or_cron", "prefix"))

    def test_a_refusal_answers_with_fixed_text_and_never_repeats_the_report(self) -> None:
        router = self.router()
        marker = "ECHO-SENTINEL-" + "z" * 40
        bodies = [
            json.dumps({"kind": "session", "session_id": marker, "platform": marker}).encode(),
            json.dumps({"kind": "helper", "task": marker}).encode(),
            json.dumps({"kind": marker}).encode(),
            marker.encode(),
        ]
        replies = [
            router.request("POST", sources.SOURCE_REPORT_PATH, body, JSON_HEADERS)
            for body in bodies
        ]
        self.assertEqual([reply.status for reply in replies], [400] * len(bodies))
        self.assertEqual(len({reply.body for reply in replies}), 1)
        outputs = [reply.body.decode() for reply in replies]
        outputs += [router.log_text(), router.get("/admin/state").body.decode()]
        for text in outputs:
            self.assertNotIn(marker, text)
            self.assertNotIn(marker.lower(), text)


class PluginToRouterTest(RouterCase):
    """The real plugin hooks post to the real router endpoint."""

    def reporter(self, router: RouterHarness) -> source_report.SourceReporter:
        url = f"http://127.0.0.1:{router.port}{sources.SOURCE_REPORT_PATH}"
        return source_report.SourceReporter({source_report.ENV_URL: url})

    def test_the_path_the_plugin_documents_is_the_router_path(self) -> None:
        self.assertEqual(source_report.DOCUMENTED_PATH, sources.SOURCE_REPORT_PATH)

    def test_a_hook_call_before_the_request_labels_the_request(self) -> None:
        router = self.router()
        reporter = self.reporter(router)
        hook_arguments = {
            "task_id": "t1",
            "turn_id": "u1",
            "api_request_id": "r1",
            "user_message": "PRIVATE-TEXT-SENTINEL",
            "conversation_history": [{"role": "user", "content": "PRIVATE-TEXT-SENTINEL"}],
            "model": "caller-model",
            "base_url": f"http://127.0.0.1:{router.port}/v1",
            "telemetry_schema_version": 1,
        }
        for session, platform in ((CRON_SESSION, "cron"), (CHAT_SESSION, "telegram")):
            reporter.on_pre_api_request(session_id=session, platform=platform, **hook_arguments)
            line = self.decision(router, self.ask(router, session))
            self.assertEqual((line["source"], line["sourceBy"]), (platform, "plugin"))
        self.assertNotIn("PRIVATE-TEXT-SENTINEL", router.log_text())

    def test_a_helper_hook_call_names_the_helper_request(self) -> None:
        router = self.router()
        reporter = self.reporter(router)
        reporter.on_pre_auxiliary_call(
            aux_task="title_generation", session_id=CHAT_SESSION, platform="telegram"
        )
        result = router.post(fakes.title_request("Name this chat"), fakes.title_headers())
        line = self.decision(router, result)
        self.assertEqual((line["source"], line["helperTask"]), ("auxiliary", "title_generation"))


if __name__ == "__main__":
    unittest.main()
