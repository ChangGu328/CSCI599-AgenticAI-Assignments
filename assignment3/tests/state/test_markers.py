"""Idempotency marker tests: names, slots, the store, the socket service and its client.

Everything runs against labelled test doubles (an in-process bucket and a fake
Cloud Storage server on 127.0.0.1). Nothing here is live evidence.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from a3_state.__main__ import main
from a3_state.bucket import (
    Bucket,
    GcsBucket,
    MetadataTokenProvider,
    PreconditionFailed,
    make_user_agent,
)
from a3_state.config import Settings
from a3_state.logs import JsonLogger
from a3_state.markers import (
    ClaimResult,
    MarkerStore,
    daily_slot,
    decide,
    event_slot,
    interval_slot,
    marker_key,
    marker_object,
)
from a3_state.service import MarkerClient, MarkerService

from . import fakes

P = "state"
SRC = Path(__file__).resolve().parents[2] / "src"
JOB = "a3-briefing"
SLOT = "2026-11-17T08-00"
ZONE = "America/Los_Angeles"


def short_dir(case: unittest.TestCase) -> Path:
    """A temporary directory with a short path (a Unix socket path has about 100 bytes)."""
    base = "/tmp" if os.path.isdir("/tmp") else None
    path = Path(tempfile.mkdtemp(prefix="a3m", dir=base))
    case.addCleanup(shutil.rmtree, path, True)
    return path


def fast_bucket(settings: Settings) -> Bucket:
    """The real client with role "sync" and no waiting between retries."""
    agent = make_user_agent("sync")
    tokens = MetadataTokenProvider(settings.metadata_endpoint, None, timeout=5.0, user_agent=agent)
    return GcsBucket(
        settings.bucket,
        settings.gcs_endpoint,
        tokens,
        None,
        5.0,
        agent,
        sleep=lambda _seconds: None,
    )


def json_lines(text: str) -> list[dict[str, object]]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


class _LostAnswerBucket(fakes.MemoryBucket):
    """Stores a create-only write and then reports the precondition error once.

    This is what a retried upload looks like when the first answer was lost.
    """

    def __init__(self) -> None:
        super().__init__()
        self.lose_next = True

    def put(self, name: str, data: bytes, *, create_only: bool = False) -> None:
        super().put(name, data, create_only=create_only)
        if self.lose_next and create_only:
            self.lose_next = False
            raise PreconditionFailed("object exists")


class MarkerKeyTests(unittest.TestCase):
    def test_valid_names_give_the_key(self) -> None:
        self.assertEqual(marker_key("a3-briefing", "2026-11-17T08-00"), f"markers/{JOB}/{SLOT}")
        self.assertEqual(marker_key("job_1", "a.b_c-d"), "markers/job_1/a.b_c-d")

    def test_colon_in_the_slot_becomes_a_hyphen(self) -> None:
        self.assertEqual(marker_key(JOB, "2026-11-17T08:00"), f"markers/{JOB}/{SLOT}")

    def test_full_object_names(self) -> None:
        self.assertEqual(marker_object(P, JOB, SLOT, ".claim"), f"{P}/markers/{JOB}/{SLOT}.claim")
        self.assertEqual(marker_object("a/b", JOB, SLOT, ".done"), f"a/b/markers/{JOB}/{SLOT}.done")

    def test_invalid_jobs_are_refused(self) -> None:
        for job in ("", "Briefing", "a b", "a/b", "../x", "a" * 65, "job.name", "a\n"):
            with self.subTest(job=job), self.assertRaises(ValueError):
                marker_key(job, SLOT)

    def test_invalid_slots_are_refused(self) -> None:
        for slot in ("", "a/b", "a b", "..", ".", "a" * 81, "a\\b", "x\n", "s?"):
            with self.subTest(slot=slot), self.assertRaises(ValueError):
                marker_key(JOB, slot)

    def test_non_string_input_is_refused(self) -> None:
        bad: object = 7
        with self.assertRaises(ValueError):
            marker_key(bad, SLOT)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            marker_key(JOB, bad)  # type: ignore[arg-type]

    def test_an_invalid_name_writes_nothing(self) -> None:
        bucket = fakes.MemoryBucket()
        store = MarkerStore(bucket, P, fakes.ManualClock(), "boot-a")
        with self.assertRaises(ValueError):
            store.claim("Bad Job", SLOT)
        with self.assertRaises(ValueError):
            store.confirm(JOB, "../escape")
        self.assertEqual(bucket.calls(), [])


class SlotTests(unittest.TestCase):
    def local(self, hour: int, minute: int, second: int = 0, day: int = 17) -> datetime:
        return datetime(2026, 11, day, hour, minute, second, tzinfo=ZoneInfo(ZONE))

    def test_a_tick_59_seconds_late_is_the_same_slot(self) -> None:
        on_time = daily_slot(self.local(8, 0, 0), ZONE, "08:00")
        late = daily_slot(self.local(8, 0, 59), ZONE, "08:00")
        self.assertEqual(on_time, "2026-11-17T08-00")
        self.assertEqual(late, on_time)

    def test_a_catch_up_run_90_minutes_late_is_the_same_slot(self) -> None:
        self.assertEqual(daily_slot(self.local(9, 30), ZONE, "08:00"), "2026-11-17T08-00")
        self.assertEqual(daily_slot(self.local(23, 59, 59), ZONE, "08:00"), "2026-11-17T08-00")

    def test_before_the_scheduled_time_it_is_yesterdays_slot(self) -> None:
        self.assertEqual(daily_slot(self.local(7, 59, 59), ZONE, "08:00"), "2026-11-16T08-00")

    def test_the_slot_is_local_whatever_zone_now_is_given_in(self) -> None:
        # 16:00:59 UTC on 17 November is 08:00:59 in Los Angeles (UTC-8 in winter).
        in_utc = datetime(2026, 11, 17, 16, 0, 59, tzinfo=UTC)
        self.assertEqual(daily_slot(in_utc, ZONE, "08:00"), "2026-11-17T08-00")
        naive = datetime(2026, 11, 17, 16, 0, 59)
        self.assertEqual(daily_slot(naive, ZONE, "08:00"), "2026-11-17T08-00")
        self.assertEqual(daily_slot(in_utc, "UTC", "18:00"), "2026-11-16T18-00")

    def test_the_slot_is_a_valid_marker_slot(self) -> None:
        slot = daily_slot(self.local(8, 0), ZONE, "08:00")
        self.assertEqual(marker_key("a3-recap", slot), f"markers/a3-recap/{slot}")

    def test_bad_zone_or_time_is_refused(self) -> None:
        now = self.local(8, 0)
        for zone, hhmm in (
            (ZONE, "8:00"),
            (ZONE, "24:00"),
            (ZONE, "08:60"),
            ("Nowhere/None", "08:00"),
        ):
            with self.subTest(zone=zone, hhmm=hhmm), self.assertRaises(ValueError):
                daily_slot(now, zone, hhmm)

    def test_interval_slot_floors_in_utc(self) -> None:
        def at(hour: int, minute: int, second: int) -> datetime:
            return datetime(2026, 11, 17, hour, minute, second, tzinfo=UTC)

        self.assertEqual(interval_slot(at(12, 7, 31), 5), "2026-11-17T12-05Z")
        self.assertEqual(interval_slot(at(12, 9, 59), 5), "2026-11-17T12-05Z")
        self.assertEqual(interval_slot(at(12, 10, 0), 5), "2026-11-17T12-10Z")
        self.assertEqual(interval_slot(at(12, 59, 59), 60), "2026-11-17T12-00Z")
        self.assertEqual(interval_slot(self.local(4, 7), 5), "2026-11-17T12-05Z")
        marker_key("a3-watcher", interval_slot(at(12, 7, 31), 5))

    def test_interval_must_be_whole_minutes(self) -> None:
        now = datetime(2026, 11, 17, 12, 0, tzinfo=UTC)
        for minutes in (0, -5, True):
            with self.subTest(minutes=minutes), self.assertRaises(ValueError):
                interval_slot(now, minutes)

    def test_event_slot_is_stable_and_distinct(self) -> None:
        first = event_slot("message id 123 / thread 9")
        self.assertEqual(first, event_slot("message id 123 / thread 9"))
        self.assertNotEqual(first, event_slot("message id 124 / thread 9"))
        self.assertRegex(first, r"\Aev-[0-9a-f]{32}\Z")
        marker_key("a3-watcher", first)
        with self.assertRaises(ValueError):
            event_slot("")


class MarkerStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.bucket = fakes.MemoryBucket()
        self.clock = fakes.ManualClock()
        self.store = MarkerStore(self.bucket, P, self.clock, "boot-a")
        self.claim_name = f"{P}/markers/{JOB}/{SLOT}.claim"
        self.done_name = f"{P}/markers/{JOB}/{SLOT}.done"

    def test_first_claim_is_created_and_means_deliver(self) -> None:
        result = self.store.claim(JOB, SLOT)
        self.assertEqual(result.status, "created")
        self.assertEqual(decide(result), "deliver")
        self.assertEqual(self.bucket.names(f"{P}/markers/"), (self.claim_name,))

    def test_second_claim_gets_the_precondition_error_and_means_skip(self) -> None:
        self.store.claim(JOB, SLOT)
        self.bucket.clear_logs()
        other = MarkerStore(self.bucket, P, self.clock, "boot-b")
        result = other.claim(JOB, SLOT)
        self.assertEqual(result.status, "exists_unconfirmed")
        self.assertEqual(decide(result), "skip")
        # The create-only write was attempted and refused: logged as a call, not as a write.
        self.assertIn(("put", self.claim_name), self.bucket.calls())
        self.assertEqual(self.bucket.writes(), [])

    def test_confirm_then_claim_is_exists_done(self) -> None:
        self.store.claim(JOB, SLOT)
        self.assertTrue(self.store.confirm(JOB, SLOT))
        self.assertTrue(self.store.confirm(JOB, SLOT), "a second confirm (412) is success")
        result = self.store.claim(JOB, SLOT)
        self.assertEqual(result.status, "exists_done")
        self.assertEqual(decide(result), "skip")
        self.assertEqual(decide(result, on_unconfirmed="redeliver"), "skip")
        self.assertEqual(self.bucket.names(f"{P}/markers/"), (self.claim_name, self.done_name))

    def test_unconfirmed_can_be_redelivered_on_request(self) -> None:
        self.store.claim(JOB, SLOT)
        result = self.store.claim(JOB, SLOT)
        self.assertEqual(decide(result, on_unconfirmed="skip"), "skip")
        self.assertEqual(decide(result, on_unconfirmed="redeliver"), "deliver")

    def test_bucket_unavailable_is_degraded(self) -> None:
        self.bucket.unavailable = True
        result = self.store.claim(JOB, SLOT)
        self.assertEqual(result.status, "degraded")
        self.assertEqual(result.reason, "bucket_unavailable")
        self.assertEqual(decide(result), "deliver_degraded")
        self.assertFalse(self.store.confirm(JOB, SLOT))
        self.assertEqual(self.store.state(JOB, SLOT), "degraded")
        self.assertEqual(self.bucket.names(), ())

    def test_no_bucket_is_degraded(self) -> None:
        store = MarkerStore(None, P, self.clock, "boot-a")
        result = store.claim(JOB, SLOT)
        self.assertEqual((result.status, result.reason), ("degraded", "no_bucket"))
        self.assertEqual(decide(result), "deliver_degraded")
        self.assertFalse(store.confirm(JOB, SLOT))
        self.assertEqual(store.state(JOB, SLOT), "degraded")

    def test_unreadable_done_marker_never_redelivers(self) -> None:
        self.store.claim(JOB, SLOT)
        self.bucket.fail_when(lambda op, _name: op in ("exists", "get"))
        result = self.store.claim(JOB, SLOT)
        self.assertEqual(result.status, "exists_unconfirmed")
        self.assertFalse(result.done_known)
        self.assertEqual(decide(result), "skip")
        self.assertEqual(decide(result, on_unconfirmed="redeliver"), "skip")

    def test_a_write_whose_answer_was_lost_is_still_ours(self) -> None:
        bucket = _LostAnswerBucket()
        store = MarkerStore(bucket, P, self.clock, "boot-a")
        first = store.claim(JOB, SLOT)
        self.assertEqual(first.status, "created", "the stored body carries this call's nonce")
        second = store.claim(JOB, SLOT)
        self.assertEqual(second.status, "exists_unconfirmed")

    def test_claim_bodies_are_unique_and_hold_identifiers_only(self) -> None:
        self.store.claim(JOB, SLOT)
        self.store.claim(JOB, "2026-11-18T08-00")
        first = json.loads(self.bucket.raw(self.claim_name))
        second = json.loads(self.bucket.raw(f"{P}/markers/{JOB}/2026-11-18T08-00.claim"))
        self.assertEqual(
            sorted(first), ["boot_id", "job", "kind", "nonce", "schema", "slot", "written_utc"]
        )
        self.assertEqual((first["job"], first["slot"], first["boot_id"]), (JOB, SLOT, "boot-a"))
        self.assertNotEqual(first["nonce"], second["nonce"])
        self.assertEqual(first["written_utc"], "2027-01-15T08:00:00Z")

    def test_state(self) -> None:
        self.assertEqual(self.store.state(JOB, SLOT), "none")
        self.store.claim(JOB, SLOT)
        self.assertEqual(self.store.state(JOB, SLOT), "claimed")
        self.store.confirm(JOB, SLOT)
        self.assertEqual(self.store.state(JOB, SLOT), "done")

    def test_slots_and_jobs_are_independent(self) -> None:
        self.assertEqual(self.store.claim(JOB, SLOT).status, "created")
        self.assertEqual(self.store.claim(JOB, "2026-11-18T08-00").status, "created")
        self.assertEqual(self.store.claim("a3-recap", SLOT).status, "created")
        self.assertEqual(self.store.claim(JOB, "2026-11-17T08:00").status, "exists_unconfirmed")

    def test_sixteen_concurrent_claims_give_exactly_one_created(self) -> None:
        results: list[str] = []
        lock = threading.Lock()
        start = threading.Barrier(16)

        def attempt(number: int) -> None:
            store = MarkerStore(self.bucket, P, self.clock, f"boot-{number}")
            start.wait(timeout=10)
            status = store.claim(JOB, SLOT).status
            with lock:
                results.append(status)

        threads = [threading.Thread(target=attempt, args=(n,)) for n in range(16)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertEqual(len(results), 16)
        self.assertEqual(results.count("created"), 1)
        self.assertEqual(results.count("exists_unconfirmed"), 15)

    def test_decide_treats_an_unknown_status_as_degraded(self) -> None:
        self.assertEqual(decide(ClaimResult("something_else")), "deliver_degraded")


class ServiceCase(unittest.TestCase):
    """A marker service on a Unix socket in front of the fake Cloud Storage server."""

    def setUp(self) -> None:
        self.server = fakes.FakeGcsServer().start()
        self.addCleanup(self.server.stop)
        self.root = short_dir(self)
        self.runtime = self.root / "rt"
        self.settings = fakes.make_settings(self.root / "home", self.runtime, self.server.env())
        self.assertEqual(self.settings.problems, ())
        self.log = io.StringIO()
        self.store = MarkerStore(fast_bucket(self.settings), P, time.time, "boot-service")
        self.service = MarkerService(
            self.settings.socket_path, self.store, logger=JsonLogger(self.log)
        )
        self.assertTrue(self.service.start())
        self.addCleanup(self.service.stop)
        self.client = MarkerClient(self.runtime, timeout=10.0)
        self.claim_name = f"{P}/markers/{JOB}/{SLOT}.claim"
        self.done_name = f"{P}/markers/{JOB}/{SLOT}.done"

    def raw(self, data: bytes, *, shut: bool = True) -> bytes:
        """Send raw bytes to the socket and return everything the service answers."""
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(10)
            connection.connect(str(self.settings.socket_path))
            connection.sendall(data)
            if shut:
                try:
                    connection.shutdown(socket.SHUT_WR)
                except OSError:
                    pass  # the service has already answered and closed its side
            chunks: list[bytes] = []
            while True:
                chunk = connection.recv(65536)
                if not chunk:
                    break
                chunks.append(chunk)
        return b"".join(chunks)

    def env(self) -> dict[str, str]:
        values = {"HERMES_HOME": str(self.root / "home"), "A3_STATE_RUNTIME_DIR": str(self.runtime)}
        values.update(self.server.env())
        return values


class MarkerServiceTests(ServiceCase):
    def test_socket_is_private(self) -> None:
        info = os.lstat(self.settings.socket_path)
        self.assertTrue(stat.S_ISSOCK(info.st_mode))
        self.assertEqual(stat.S_IMODE(info.st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.runtime).st_mode), 0o700)

    def test_claim_confirm_states_through_the_socket(self) -> None:
        first = self.client.claim(JOB, SLOT)
        self.assertEqual(
            (first.status, first.decision, first.degraded), ("created", "deliver", False)
        )
        self.assertTrue(self.server.has_object(self.claim_name))

        second = self.client.claim(JOB, SLOT)
        self.assertEqual((second.status, second.decision), ("exists_unconfirmed", "skip"))
        self.assertFalse(second.degraded)

        confirmed = self.client.confirm(JOB, SLOT)
        self.assertTrue(confirmed.ok)
        self.assertEqual(confirmed.status, "confirmed")
        self.assertTrue(self.server.has_object(self.done_name))

        third = self.client.claim(JOB, SLOT)
        self.assertEqual((third.status, third.decision), ("exists_done", "skip"))

    def test_second_claim_sees_the_precondition_error_from_the_bucket(self) -> None:
        self.client.claim(JOB, SLOT)
        self.server.clear_requests()
        self.assertEqual(self.client.claim(JOB, SLOT).decision, "skip")
        uploads = [
            item
            for item in self.server.requests()
            if item.method == "POST" and item.name == self.claim_name
        ]
        self.assertEqual([item.status for item in uploads], [412])

    def test_unconfirmed_redeliver_through_the_client(self) -> None:
        self.client.claim(JOB, SLOT)
        again = self.client.claim(JOB, SLOT, on_unconfirmed="redeliver")
        self.assertEqual((again.status, again.decision), ("exists_unconfirmed", "deliver"))

    def test_every_bucket_write_comes_from_the_daemon_role(self) -> None:
        self.client.claim(JOB, SLOT)
        self.client.confirm(JOB, SLOT)
        self.client.claim(JOB, SLOT)
        writes = self.server.write_requests()
        self.assertGreaterEqual(len(writes), 3)
        self.assertEqual({item.user_agent for item in writes}, {make_user_agent("sync")})

    def test_bucket_unavailable_falls_back_to_the_local_marker(self) -> None:
        self.server.set_unavailable(True)
        first = self.client.claim(JOB, SLOT)
        self.assertEqual((first.status, first.decision), ("degraded", "deliver_degraded"))
        self.assertTrue(first.degraded)
        self.assertEqual(first.reason, "bucket_unavailable")
        self.assertEqual(first.local_marker, "created")
        local = self.runtime / "local-markers" / JOB / f"{SLOT}.claim"
        self.assertTrue(local.is_file())
        self.assertEqual(stat.S_IMODE(local.stat().st_mode), 0o600)

        second = self.client.claim(JOB, SLOT)
        self.assertEqual((second.status, second.decision), ("degraded", "skip"))
        self.assertTrue(second.degraded)
        self.assertEqual(second.local_marker, "exists")

        confirm = self.client.confirm(JOB, SLOT)
        self.assertFalse(confirm.ok)
        self.assertTrue(confirm.degraded)
        self.assertEqual(self.server.object_names(), ())

    def test_no_daemon_falls_back_to_the_local_marker_and_never_writes_the_bucket(self) -> None:
        self.service.stop()
        self.assertFalse(os.path.lexists(self.settings.socket_path))
        self.server.clear_requests()
        first = self.client.claim(JOB, SLOT)
        self.assertEqual((first.status, first.decision), ("degraded", "deliver_degraded"))
        self.assertEqual(first.reason, "daemon_unreachable")
        second = self.client.claim(JOB, SLOT)
        self.assertEqual((second.status, second.decision), ("degraded", "skip"))
        other = self.client.claim(JOB, "2026-11-18T08-00")
        self.assertEqual(other.decision, "deliver_degraded")
        self.assertFalse(self.client.confirm(JOB, SLOT).ok)
        self.assertIsNone(self.client.status())
        self.assertEqual(self.client.snapshot_now(1.0)["status"], "degraded")
        self.assertEqual(self.server.requests(), [], "the client must never talk to the bucket")

    def test_a_delivered_slot_is_skipped_when_the_bucket_goes_away_later(self) -> None:
        self.assertEqual(self.client.claim(JOB, SLOT).decision, "deliver")
        self.server.set_unavailable(True)
        later = self.client.claim(JOB, SLOT)
        self.assertEqual((later.status, later.decision), ("degraded", "skip"))

    def test_malformed_requests_get_bad_request_and_the_service_survives(self) -> None:
        bad_lines = (
            b"not json\n",
            b"[]\n",
            b'"claim"\n',
            b"{}\n",
            b'{"op":"nope"}\n',
            b'{"op":"claim","job":"a"}\n',
            b'{"op":"claim","job":"Bad Job","slot":"x"}\n',
            b'{"op":"claim","job":"a","slot":"../../x"}\n',
            b'{"op":"confirm","job":7,"slot":null}\n',
            b"\xff\xfe\x00\x01\n",
            b"\n",
            b'{"op":"claim","job":"a","slot":"' + b"x" * 10_000 + b'"}\n',
            b'{"op":"status"',
        )
        for line in bad_lines:
            with self.subTest(line=line[:40]):
                self.assertEqual(json.loads(self.raw(line)), {"ok": False, "error": "bad_request"})
        self.assertEqual(self.raw(b""), b'{"ok":false,"error":"bad_request"}\n')
        self.assertEqual(self.server.object_names(), (), "a bad request writes nothing")
        status = self.client.status()
        assert status is not None
        self.assertEqual(status["status"], "running")
        self.assertEqual(self.client.claim(JOB, SLOT).decision, "deliver")

    def test_a_silent_connection_does_not_block_other_clients(self) -> None:
        idle = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.addCleanup(idle.close)
        idle.connect(str(self.settings.socket_path))
        started = time.monotonic()
        self.assertEqual(self.client.claim(JOB, SLOT).decision, "deliver")
        self.assertLess(time.monotonic() - started, 4.0)

    def test_twelve_concurrent_clients_give_exactly_one_delivery(self) -> None:
        decisions: list[str] = []
        lock = threading.Lock()
        start = threading.Barrier(12)

        def attempt() -> None:
            client = MarkerClient(self.runtime, timeout=20.0)
            start.wait(timeout=10)
            decision = client.claim(JOB, SLOT).decision
            with lock:
                decisions.append(decision)

        threads = [threading.Thread(target=attempt) for _ in range(12)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertEqual(sorted(decisions), ["deliver"] + ["skip"] * 11)

    def test_snapshot_now_without_a_daemon_behind_it_is_not_available(self) -> None:
        self.assertEqual(
            json.loads(self.raw(b'{"op":"snapshot_now"}\n')),
            {"ok": False, "error": "not_available"},
        )
        self.assertEqual(self.client.snapshot_now(1.0)["status"], "degraded")

    def test_status_and_snapshot_callbacks_are_passed_through(self) -> None:
        self.service.stop()
        waits: list[float] = []

        def snapshot_now(wait: float) -> dict[str, object]:
            waits.append(wait)
            return {"status": "complete", "snapshot_id": "20270115T080000Z-abcdef"}

        service = MarkerService(
            self.settings.socket_path,
            self.store,
            snapshot_now=snapshot_now,
            status=lambda: {"snapshots": 3, "status": "overridden", "pending": False},
        )
        self.assertTrue(service.start())
        self.addCleanup(service.stop)
        status = self.client.status()
        assert status is not None
        self.assertEqual((status["status"], status["snapshots"]), ("running", 3))
        reply = self.client.snapshot_now(7.5)
        self.assertEqual(reply["status"], "complete")
        self.assertEqual(reply["snapshot_id"], "20270115T080000Z-abcdef")
        self.assertEqual(waits, [7.5])
        self.raw(b'{"op":"snapshot_now","timeout":"soon"}\n')
        self.raw(b'{"op":"snapshot_now","timeout":-1}\n')
        self.assertEqual(waits[1:], [30.0, 30.0], "an unusable timeout falls back to the default")

    def test_a_failing_callback_is_answered_and_does_not_stop_the_service(self) -> None:
        self.service.stop()

        def broken() -> dict[str, object]:
            raise RuntimeError("status source failed")

        service = MarkerService(self.settings.socket_path, self.store, status=broken)
        self.assertTrue(service.start())
        self.addCleanup(service.stop)
        self.assertEqual(
            json.loads(self.raw(b'{"op":"status"}\n')), {"ok": False, "error": "internal_error"}
        )
        self.assertEqual(self.client.claim(JOB, SLOT).decision, "deliver")

    def test_a_stale_socket_file_is_replaced_at_start(self) -> None:
        self.service.stop()
        dead = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        dead.bind(str(self.settings.socket_path))
        dead.close()
        self.assertTrue(os.path.lexists(self.settings.socket_path), "the stale file is left behind")
        self.assertIsNone(self.client.status())
        service = MarkerService(self.settings.socket_path, self.store)
        self.assertTrue(service.start())
        self.addCleanup(service.stop)
        self.assertEqual(self.client.claim(JOB, SLOT).decision, "deliver")

    def test_a_second_service_does_not_take_a_live_socket(self) -> None:
        second = MarkerService(self.settings.socket_path, self.store)
        self.assertFalse(second.start())
        second.stop()
        self.assertTrue(os.path.lexists(self.settings.socket_path))
        self.assertEqual(self.client.claim(JOB, SLOT).decision, "deliver")

    def test_a_socket_path_that_cannot_be_bound_is_reported_not_raised(self) -> None:
        long_dir = self.root / ("d" * 120)
        log = io.StringIO()
        service = MarkerService(long_dir / "a3-state.sock", self.store, logger=JsonLogger(log))
        self.assertFalse(service.start())
        service.stop()
        records = json_lines(log.getvalue())
        self.assertEqual((records[-1]["event"], records[-1]["ok"]), ("service_start", False))
        client = MarkerClient(long_dir)
        self.assertEqual(client.claim(JOB, SLOT).decision, "deliver_degraded")

    def test_log_lines_name_the_marker_and_hold_no_token(self) -> None:
        self.client.claim(JOB, SLOT)
        self.client.confirm(JOB, SLOT)
        text = self.log.getvalue()
        records = [item for item in json_lines(text) if item.get("op")]
        self.assertEqual(
            [
                (item["kind"], item["op"], item["job"], item["slot"], item["status"])
                for item in records
            ],
            [
                ("marker", "claim", JOB, SLOT, "created"),
                ("marker", "confirm", JOB, SLOT, "confirmed"),
            ],
        )
        self.assertNotIn(fakes.TOKEN_SENTINEL, text)


class MarkerCliTests(ServiceCase):
    def run_cli(self, *argv: str) -> tuple[int, list[dict[str, object]]]:
        out = io.StringIO()
        code = main(list(argv), env=self.env(), stdout=out)
        return code, json_lines(out.getvalue())

    def test_claim_and_confirm_print_one_line_with_the_decision(self) -> None:
        code, lines = self.run_cli("marker", "claim", "--job", JOB, "--slot", "2026-11-17T08:00")
        self.assertEqual(code, 0)
        self.assertEqual(len(lines), 1)
        self.assertEqual(
            (lines[0]["kind"], lines[0]["decision"], lines[0]["status"], lines[0]["degraded"]),
            ("marker", "deliver", "created", False),
        )
        self.assertTrue(self.server.has_object(self.claim_name))

        code, lines = self.run_cli("marker", "claim", "--job", JOB, "--slot", SLOT)
        self.assertEqual((code, len(lines), lines[0]["decision"]), (0, 1, "skip"))

        code, lines = self.run_cli(
            "marker", "claim", "--job", JOB, "--slot", SLOT, "--on-unconfirmed", "redeliver"
        )
        self.assertEqual((code, lines[0]["decision"]), (0, "deliver"))

        code, lines = self.run_cli("marker", "confirm", "--job", JOB, "--slot", SLOT)
        self.assertEqual((code, len(lines)), (0, 1))
        self.assertEqual((lines[0]["decision"], lines[0]["ok"]), ("confirmed", True))

        code, lines = self.run_cli(
            "marker", "claim", "--job", JOB, "--slot", SLOT, "--on-unconfirmed", "redeliver"
        )
        self.assertEqual((lines[0]["decision"], lines[0]["status"]), ("skip", "exists_done"))

    def test_without_a_daemon_the_decision_is_degraded_once_then_skip(self) -> None:
        self.service.stop()
        code, lines = self.run_cli("marker", "claim", "--job", JOB, "--slot", SLOT)
        self.assertEqual(code, 0)
        self.assertEqual(
            (lines[0]["decision"], lines[0]["degraded"], lines[0]["status"]),
            ("deliver_degraded", True, "degraded"),
        )
        code, lines = self.run_cli("marker", "claim", "--job", JOB, "--slot", SLOT)
        self.assertEqual((code, lines[0]["decision"], lines[0]["degraded"]), (0, "skip", True))
        code, lines = self.run_cli("marker", "confirm", "--job", JOB, "--slot", SLOT)
        self.assertEqual((code, lines[0]["decision"], lines[0]["ok"]), (0, "unconfirmed", False))

    def test_an_invalid_name_is_reported_and_nothing_is_written(self) -> None:
        code, lines = self.run_cli("marker", "claim", "--job", "Bad Job", "--slot", "../x")
        self.assertEqual((code, len(lines)), (0, 1))
        self.assertEqual(
            (lines[0]["decision"], lines[0]["error"], lines[0]["degraded"]),
            ("deliver_degraded", "invalid_marker_name", True),
        )
        self.assertNotIn("job", lines[0])
        self.assertFalse((self.runtime / "local-markers").exists())
        self.assertEqual(self.server.object_names(), ())

    def test_an_invalid_command_line_returns_2(self) -> None:
        for argv in (
            ["marker", "claim", "--job", JOB],
            ["marker", "steal", "--job", JOB, "--slot", SLOT],
            ["marker", "claim", "--job", JOB, "--slot", SLOT, "--on-unconfirmed", "maybe"],
            ["no-such-command"],
            [],
        ):
            with self.subTest(argv=argv), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(main(argv, env=self.env(), stdout=io.StringIO()), 2)

    def test_status_reports_the_daemon_and_no_secret(self) -> None:
        code, lines = self.run_cli("status")
        self.assertEqual((code, len(lines)), (0, 1))
        line = lines[0]
        self.assertEqual((line["kind"], line["status"]), ("config", "daemon_running"))
        self.assertEqual(
            (line["bucket_configured"], line["runtime_dir"], line["problems"]),
            (True, str(self.runtime), []),
        )
        self.service.stop()
        code, lines = self.run_cli("status")
        self.assertEqual((code, lines[0]["status"]), (0, "daemon_not_running"))
        self.assertNotIn(fakes.TOKEN_SENTINEL, json.dumps(lines))

    def test_the_module_entry_point_as_a_process(self) -> None:
        env = self.env()
        env.update(
            PYTHONPATH=str(SRC), PYTHONDONTWRITEBYTECODE="1", PATH=os.environ.get("PATH", "")
        )
        command = [
            sys.executable,
            "-m",
            "a3_state",
            "marker",
            "claim",
            "--job",
            JOB,
            "--slot",
            SLOT,
        ]
        decisions: list[object] = []
        for _ in range(2):
            done = subprocess.run(command, env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
            lines = json_lines(done.stdout)
            self.assertEqual(len(lines), 1)
            decisions.append(lines[0]["decision"])
        self.assertEqual(decisions, ["deliver", "skip"])
        bad = subprocess.run(
            [sys.executable, "-m", "a3_state", "marker", "claim"],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(bad.returncode, 2)


if __name__ == "__main__":
    unittest.main()
