"""The source table: the plugin tells the router which platform a session belongs to.

ADR 0034 item D8, source option S1. Unit tests of the table and of the report
parser, integration tests of ``POST /admin/source`` against a running router,
and one test that drives the real plugin hooks against the real router. All of
it runs on 127.0.0.1 with fakes; nothing here is a live Hermes run.
"""

from __future__ import annotations

import io
import ipaddress
import json
import sys
import time
import unittest
from pathlib import Path

from a3_router import classify, config, logs, sources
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
        server = _FakeServer()
        RouterHandler(connection, (peer, 50000), server)  # type: ignore[arg-type]
        status = int(connection.sent.split(b" ", 2)[1])
        return status, server.service.reports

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
