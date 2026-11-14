"""Security review of ``POST /admin/source`` (ADR 0034 item D8): the parts in ``sources.py``.

The endpoint has no authentication, because the reporter in
``a3_assistant/source_report.py`` sends none. These tests cover what the source
table itself does about that:

- the rule for the ``Host`` header (a page that reached the proxy by DNS
  rebinding names its own host there, never a loopback name), and that the
  header the real reporter sends passes it;
- a report body that cannot be read is refused, never raised;
- only ASCII text becomes a label;
- the tallies that count a relabel, a flood that pushes reports out of the
  table and a helper queue with more than one waiting report;
- the order of the table, which the sweep of expired reports relies on.

The tallies count a disputed label; they do not protect it. A process on the
host that keeps posting can hold the label of a session, and nothing in this
file claims otherwise. That the rules are applied by the HTTP front end, and
that routing is the same whatever is reported, is tested in
``tests/router/test_sources.py``.

Everything runs offline; the one socket is a listener on 127.0.0.1 that records
the request head of the real reporter. Nothing here is a live Hermes run.
"""

from __future__ import annotations

import socket
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

_ROOT = Path(__file__).resolve().parent.parent
for _entry in (str(_ROOT), str(_ROOT / "src")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from a3_assistant import source_report  # noqa: E402
from a3_router import sources  # noqa: E402
from a3_router.sources import SourceTable  # noqa: E402

SESSION = "local-" + "ab12" * 16
# The Kelvin sign: a character outside ASCII whose lower-case form is the ASCII letter k.
KELVIN = chr(0x212A)


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class HostHeaderRuleTest(unittest.TestCase):
    def test_loopback_names_with_or_without_a_port_pass(self) -> None:
        for value in (
            "127.0.0.1",
            "127.0.0.1:8791",
            "127.8.9.10:80",
            "localhost",
            "localhost:8791",
            "LocalHost:8791",
            "[::1]",
            "[::1]:8791",
            "[::ffff:127.0.0.1]:8791",
            " 127.0.0.1:8791 ",
        ):
            with self.subTest(value=value):
                self.assertTrue(sources.is_loopback_host(value))

    def test_every_other_host_is_refused(self) -> None:
        for value in (
            None,
            "",
            "page.example",
            "page.example:8791",
            "127.0.0.1.page.example",
            "localhost.page.example:8791",
            "localhost.",
            "sub.localhost",
            "0.0.0.0:8791",
            "10.0.0.1:8791",
            "192.0.2.7",
            # Other spellings of an address are not read as one.
            "2130706433",
            "0x7f.0.0.1",
            "127.1",
            "::1",
            "[::1",
            "[::2]:8791",
            "[127.0.0.1]:8791",
            "user@127.0.0.1:8791",
            "127.0.0.1:8791:1",
            "127.0.0.1:",
            "127.0.0.1:port",
            "127.0.0.1:123456",
            "127.0.0.1, page.example",
            "127.0.0.1 page.example",
            "localhost/path",
            "x" * 5000,
            # Only spaces and tabs around the value are ignored.
            "127.0.0.1:8791\n",
            "\n127.0.0.1:8791",
            "127.0.0.1\r",
            "127.0.0.1" + chr(0x0B),
            chr(0x0C) + "localhost:8791",
            "localhost" + chr(0xA0),
        ):
            with self.subTest(value=value):
                self.assertFalse(sources.is_loopback_host(value))

    def test_the_host_the_real_reporter_sends_passes(self) -> None:
        # The reporter must keep working when the server applies the rule.
        for host in ("127.0.0.1", "localhost"):
            with self.subTest(host=host):
                head = self._head_the_reporter_sends(host)
                lines = head.split("\r\n")
                self.assertTrue(lines[0].startswith("POST /admin/source "))
                named = [line for line in lines if line.lower().startswith("host:")]
                hosts = [line.split(":", 1)[1] for line in named]
                self.assertEqual(len(hosts), 1)
                self.assertTrue(sources.is_loopback_host(hosts[0]), hosts[0])
                self.assertFalse([line for line in lines if line.lower().startswith("origin:")])

    def _head_the_reporter_sends(self, host: str) -> str:
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.addCleanup(listener.close)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(5.0)
        port = int(listener.getsockname()[1])
        seen: list[bytes] = []

        def serve() -> None:
            connection, _ = listener.accept()
            with connection:
                connection.settimeout(5.0)
                data = b""
                while b"\r\n\r\n" not in data:
                    piece = connection.recv(4096)
                    if not piece:
                        break
                    data += piece
                seen.append(data)
                connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        reporter = source_report.SourceReporter(
            env={
                source_report.ENV_URL: f"http://{host}:{port}",
                source_report.ENV_TIMEOUT: "2",
            }
        )
        reporter.on_pre_api_request(session_id=SESSION, platform="cron")
        thread.join(5.0)
        self.assertEqual(len(seen), 1)
        return seen[0].split(b"\r\n\r\n", 1)[0].decode("ascii")


class ReportParserRobustnessTest(unittest.TestCase):
    def test_a_body_nested_too_deeply_to_read_is_refused_not_raised(self) -> None:
        with mock.patch("json.loads", side_effect=RecursionError):
            self.assertIsNone(sources.parse_report(b"[" * sources.MAX_REPORT_BYTES))

    def test_deep_nesting_inside_the_size_limit_is_refused(self) -> None:
        # A record of what the pinned interpreter does, not a regression test:
        # these bodies were refused before ``RecursionError`` was caught too.
        # Only the test above fails without that change.
        half = sources.MAX_REPORT_BYTES // 2
        for body in (
            b"[" * sources.MAX_REPORT_BYTES,
            b"[" * half + b"]" * half,
            b'{"a":' * (sources.MAX_REPORT_BYTES // 5),
        ):
            self.assertIsNone(sources.parse_report(body))

    def test_wrong_types_and_broken_text_are_refused(self) -> None:
        for body in (
            b'{"kind":"session","session_id":5,"platform":"cron"}',
            b'{"kind":"session","session_id":["local-1"],"platform":"cron"}',
            b'{"kind":"session","session_id":"local-1","platform":{"name":"cron"}}',
            b'{"kind":"session","session_id":"local-1","platform":null}',
            b'{"kind":"helper","task":true}',
            b'{"kind":["session"],"session_id":"local-1","platform":"cron"}',
            b'{"kind":"helper","task":"\xff"}',
            b"\xff\xfe\xfd",
            b"null",
            b"1e999",
            b'"session"',
        ):
            with self.subTest(body=body):
                self.assertIsNone(sources.parse_report(body))


class LabelTextTest(unittest.TestCase):
    def test_text_outside_ascii_never_becomes_a_label(self) -> None:
        self.assertEqual((KELVIN + "ron").lower(), "kron")
        self.assertEqual(sources.normal_platform(KELVIN + "ron"), "")
        self.assertEqual(sources.normal_task(KELVIN + "ind"), "")
        table = SourceTable(ttl_seconds=60.0, max_entries=3)
        self.assertFalse(table.report_session(SESSION, KELVIN + "ron"))
        self.assertFalse(table.report_helper(KELVIN + "ind"))
        self.assertEqual(table.sizes(), (0, 0))

    def test_plain_names_still_pass(self) -> None:
        self.assertEqual(sources.normal_platform(" Telegram "), "telegram")
        self.assertEqual(sources.normal_platform("api_server"), "api_server")
        self.assertEqual(sources.normal_task(" Title_Generation "), "title_generation")

    def test_a_session_id_of_any_text_is_stored_under_a_digest_and_bounded(self) -> None:
        table = SourceTable(ttl_seconds=60.0, max_entries=8)
        accent = "s" + chr(0xE9) + "ssion"
        self.assertTrue(table.report_session(accent, "cron"))
        self.assertEqual(table.lookup(accent), "cron")
        self.assertTrue(table.report_session("x" * sources.MAX_SESSION_ID_CHARS, "cron"))
        self.assertFalse(table.report_session("x" * (sources.MAX_SESSION_ID_CHARS + 1), "cron"))
        self.assertFalse(table.report_session("", "cron"))
        self.assertIsNone(table.lookup("x" * (sources.MAX_SESSION_ID_CHARS + 1)))


class TallyTest(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.table = SourceTable(ttl_seconds=60.0, max_entries=3, clock=self.clock)

    def test_a_new_table_has_every_tally_at_zero(self) -> None:
        self.assertEqual(
            self.table.tallies(),
            {
                "sessionsRelabeled": 0,
                "sessionsEvicted": 0,
                "helpersDropped": 0,
                "helpersAmbiguous": 0,
            },
        )

    def test_a_changed_label_of_a_live_session_is_counted(self) -> None:
        self.table.report_session(SESSION, "cron")
        self.table.report_session(SESSION, "cron")
        self.assertEqual(self.table.tallies()["sessionsRelabeled"], 0)
        # What a forged report does to a session the plugin reported: the last report wins.
        self.table.report_session(SESSION, "telegram")
        self.assertEqual(self.table.lookup(SESSION), "telegram")
        self.assertEqual(self.table.tallies()["sessionsRelabeled"], 1)
        # The next report wins again, whoever sends it; each change is counted.
        self.table.report_session(SESSION, "cron")
        self.assertEqual(self.table.lookup(SESSION), "cron")
        self.assertEqual(self.table.tallies()["sessionsRelabeled"], 2)

    def test_a_new_label_after_the_old_one_expired_is_not_a_relabel(self) -> None:
        self.table.report_session(SESSION, "cron")
        self.clock.now += 61
        self.table.report_session(SESSION, "cli")
        self.assertEqual(self.table.tallies()["sessionsRelabeled"], 0)

    def test_reports_pushed_out_by_a_flood_are_counted_and_expired_ones_are_not(self) -> None:
        self.table.report_session(SESSION, "cron")
        for index in range(3):
            self.table.report_session(f"flood-{index}", "telegram")
        self.assertIsNone(self.table.lookup(SESSION))
        self.assertEqual(self.table.sizes()[0], 3)
        self.assertEqual(self.table.tallies()["sessionsEvicted"], 1)
        self.clock.now += 61
        self.table.report_session(SESSION, "cron")
        self.assertEqual(self.table.sizes()[0], 1)
        self.assertEqual(self.table.tallies()["sessionsEvicted"], 1)

    def test_a_flood_never_grows_the_table_or_the_helper_queue(self) -> None:
        for index in range(2000):
            self.table.report_session(f"flood-{index}", "telegram")
            self.table.report_helper("vision")
        self.assertEqual(self.table.sizes(), (3, sources.HELPER_MAX_PENDING))
        tallies = self.table.tallies()
        self.assertEqual(tallies["sessionsEvicted"], 2000 - 3)
        self.assertEqual(tallies["helpersDropped"], 2000 - sources.HELPER_MAX_PENDING)

    def test_a_helper_call_that_could_not_be_named_is_counted(self) -> None:
        self.table.report_helper("compression")
        self.assertEqual(self.table.claim_helper(), "compression")
        self.assertIsNone(self.table.claim_helper())
        self.assertEqual(self.table.tallies()["helpersAmbiguous"], 0)
        # Two waiting reports, for example one real and one forged: no name is given.
        self.table.report_helper("compression")
        self.table.report_helper("vision")
        self.assertIsNone(self.table.claim_helper())
        self.assertEqual(self.table.tallies()["helpersAmbiguous"], 1)


class _LockWatchingClock(FakeClock):
    """A clock that notes every reading made while the table lock is not held; a test double."""

    def __init__(self) -> None:
        super().__init__()
        self.table: SourceTable | None = None
        self.readings = 0
        self.unlocked_readings = 0

    def __call__(self) -> float:
        if self.table is not None:
            self.readings += 1
            if not self.table._lock.locked():
                self.unlocked_readings += 1
        return self.now


class ExpiryOrderTest(unittest.TestCase):
    """Expired reports are at the front of the table, so a sweep stops at the first live one."""

    def setUp(self) -> None:
        self.clock = FakeClock()
        self.table = SourceTable(ttl_seconds=60.0, max_entries=100, clock=self.clock)

    def test_the_clock_is_only_read_while_the_table_is_locked(self) -> None:
        # Two handler threads that read the clock before taking the lock can
        # enter it in the other order; the later entry then expires first and
        # the sweep, which stops at the first live entry, leaves it in place.
        clock = _LockWatchingClock()
        table = SourceTable(ttl_seconds=60.0, max_entries=100, clock=clock)
        clock.table = table
        table.report_session(SESSION, "cron")
        table.lookup(SESSION)
        table.report_helper("vision")
        table.claim_helper()
        table.sizes()
        self.assertEqual(clock.readings, 5)
        self.assertEqual(clock.unlocked_readings, 0)

    def test_a_report_is_gone_at_the_instant_it_expires(self) -> None:
        self.table.report_session("local-a", "cron")
        self.table.report_session("local-b", "cron")
        self.clock.now += 60.0
        # The sweep of ``sizes`` and the check of ``lookup`` agree on the instant.
        self.assertIsNone(self.table.lookup("local-a"))
        self.assertEqual(self.table.sizes()[0], 0)
        # A report at that instant starts a new entry; it is not a relabel.
        self.table.report_session("local-b", "telegram")
        self.assertEqual(self.table.tallies()["sessionsRelabeled"], 0)
        self.assertEqual(self.table.lookup("local-b"), "telegram")

    def test_a_refreshed_report_outlives_the_ones_reported_after_it_first(self) -> None:
        self.table.report_session("local-a", "cron")
        self.clock.now += 10
        self.table.report_session("local-b", "cli")
        self.clock.now += 10
        self.table.report_session("local-c", "telegram")
        self.clock.now += 10
        self.table.report_session("local-a", "cron")
        self.clock.now += 45
        # b (reported at 10, gone at 70) is past; c (at 20) and a (again at 30) are live.
        self.assertEqual(self.table.sizes()[0], 2)
        self.assertIsNone(self.table.lookup("local-b"))
        self.assertEqual(self.table.lookup("local-c"), "telegram")
        self.clock.now += 10
        self.assertEqual(self.table.sizes()[0], 1)
        self.assertEqual(self.table.lookup("local-a"), "cron")
        self.clock.now += 20
        self.assertEqual(self.table.sizes()[0], 0)

    def test_a_sweep_looks_at_no_more_than_the_expired_reports_and_one_live_one(self) -> None:
        for index in range(50):
            self.table.report_session(f"local-{index}", "cron")
        self.clock.now += 59
        looked_at = _CountingItems.install(self.table)
        self.table.report_session("local-new", "cron")
        self.table.sizes()
        self.assertLessEqual(looked_at.count, 4)
        self.clock.now += 2
        self.assertEqual(self.table.sizes(), (1, 0))


class _CountingItems:
    """Counts how many entries of the session table a sweep reads; a test double."""

    def __init__(self) -> None:
        self.count = 0

    @classmethod
    def install(cls, table: SourceTable) -> _CountingItems:
        counter = cls()
        original = table._sessions

        class Counted(type(original)):  # type: ignore[misc]
            def items(self):  # type: ignore[no-untyped-def]
                for item in super().items():
                    counter.count += 1
                    yield item

            def __iter__(self):  # type: ignore[no-untyped-def]
                for key in super().__iter__():
                    counter.count += 1
                    yield key

        table._sessions = Counted(original)
        return counter


if __name__ == "__main__":
    unittest.main()
