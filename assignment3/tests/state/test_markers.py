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
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from a3_state.__main__ import main
from a3_state.bucket import (
    Bucket,
    BucketUnavailable,
    GcsBucket,
    HttpResponse,
    MetadataTokenProvider,
    PreconditionFailed,
    make_user_agent,
)
from a3_state.config import Settings
from a3_state.logs import JsonLogger
from a3_state.markers import (
    MARKER_ATTEMPTS,
    MARKER_BACKOFF_SECONDS,
    MARKER_BUDGET_SECONDS,
    MARKER_CALLS_PER_REQUEST,
    MARKER_HTTP_TIMEOUT_SECONDS,
    MARKER_TOKEN_TIMEOUT_SECONDS,
    ClaimResult,
    MarkerStore,
    daily_slot,
    decide,
    event_slot,
    interval_slot,
    marker_bucket,
    marker_key,
    marker_object,
)
from a3_state.service import DEFAULT_CLIENT_TIMEOUT, MarkerClient, MarkerService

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


class _SlowThenFailingBucket(fakes.MemoryBucket):
    """The first upload succeeds slowly; every later upload fails as a bucket outage."""

    def __init__(self, delay: float) -> None:
        super().__init__()
        self._delay = delay
        self._first = threading.Lock()
        self._uploads = 0
        self.first_upload_started = threading.Event()

    def put(self, name: str, data: bytes, *, create_only: bool = False) -> None:
        with self._first:
            self._uploads += 1
            number = self._uploads
        if number > 1:
            raise BucketUnavailable("upload: injected failure")
        self.first_upload_started.set()
        time.sleep(self._delay)
        super().put(name, data, create_only=create_only)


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

    def test_a_lone_done_marker_means_the_slot_is_done(self) -> None:
        self.bucket.set_raw(self.done_name, b"{}")
        self.assertEqual(self.store.state(JOB, SLOT), "done")
        result = self.store.claim(JOB, SLOT)
        self.assertEqual(result.status, "exists_done")
        self.assertEqual(decide(result), "skip")
        self.assertEqual(decide(result, on_unconfirmed="redeliver"), "skip")
        self.assertEqual(self.store.claim(JOB, SLOT).status, "exists_done")

    def test_a_degraded_delivery_confirmed_later_is_skipped_by_the_next_container(self) -> None:
        self.bucket.unavailable = True
        first = self.store.claim(JOB, SLOT)
        self.assertEqual((first.status, decide(first)), ("degraded", "deliver_degraded"))
        # The bucket comes back before the job confirms its delivery.
        self.bucket.unavailable = False
        self.assertTrue(self.store.confirm(JOB, SLOT))
        self.assertEqual(
            self.bucket.names(f"{P}/markers/"),
            (self.claim_name, self.done_name),
            "the confirmation leaves the claim object too",
        )
        successor = MarkerStore(self.bucket, P, self.clock, "boot-b")
        result = successor.claim(JOB, SLOT)
        self.assertEqual((result.status, decide(result)), ("exists_done", "skip"))

    def test_a_confirmation_whose_claim_write_fails_still_stores_the_done_marker(self) -> None:
        self.bucket.fail_when(lambda op, name: op == "put" and name == self.claim_name)
        self.assertTrue(self.store.confirm(JOB, SLOT))
        self.assertEqual(self.bucket.names(f"{P}/markers/"), (self.done_name,))
        self.bucket.fail_when(None)
        successor = MarkerStore(self.bucket, P, self.clock, "boot-b")
        self.assertEqual(successor.claim(JOB, SLOT).status, "exists_done")

    def test_a_done_read_fault_does_not_suppress_a_first_delivery(self) -> None:
        self.bucket.fail_when(lambda op, _name: op == "exists")
        result = self.store.claim(JOB, SLOT)
        self.assertEqual((result.status, decide(result)), ("created", "deliver"))
        self.bucket.fail_when(None)
        self.assertEqual(self.store.claim(JOB, SLOT).status, "exists_unconfirmed")

    def test_confirm_of_a_slot_this_store_claimed_writes_only_the_done_marker(self) -> None:
        self.store.claim(JOB, SLOT)
        self.bucket.clear_logs()
        self.assertTrue(self.store.confirm(JOB, SLOT))
        self.assertEqual(self.bucket.calls(), [("put", self.done_name)])
        # A store that never saw the claim (a restarted daemon) tries the claim first.
        other = MarkerStore(self.bucket, P, self.clock, "boot-b")
        self.bucket.clear_logs()
        self.assertTrue(other.confirm(JOB, SLOT))
        self.assertEqual(self.bucket.calls(), [("put", self.claim_name), ("put", self.done_name)])
        self.assertEqual(self.bucket.writes(), [])

    def test_a_claim_makes_at_most_the_budgeted_number_of_bucket_calls(self) -> None:
        self.store.claim(JOB, SLOT)
        self.assertLessEqual(len(self.bucket.calls()), MARKER_CALLS_PER_REQUEST)
        for store in (self.store, MarkerStore(self.bucket, P, self.clock, "boot-b")):
            self.bucket.clear_logs()
            store.claim(JOB, SLOT)
            self.assertLessEqual(len(self.bucket.calls()), MARKER_CALLS_PER_REQUEST)
            self.bucket.clear_logs()
            store.peek(JOB, SLOT)
            self.assertLessEqual(len(self.bucket.calls()), MARKER_CALLS_PER_REQUEST)
        self.bucket.clear_logs()
        MarkerStore(self.bucket, P, self.clock, "boot-c").confirm(JOB, SLOT)
        self.assertLessEqual(len(self.bucket.calls()), MARKER_CALLS_PER_REQUEST)

    def test_peek_reads_the_slot_and_writes_nothing(self) -> None:
        self.assertEqual(self.store.peek(JOB, SLOT).status, "unclaimed")
        self.store.claim(JOB, SLOT)
        self.bucket.clear_logs()
        unconfirmed = self.store.peek(JOB, SLOT)
        self.assertEqual((unconfirmed.status, unconfirmed.done_known), ("exists_unconfirmed", True))
        self.store.confirm(JOB, SLOT)
        self.assertEqual(self.store.peek(JOB, SLOT).status, "exists_done")
        self.assertEqual(
            [op for op, _name in self.bucket.writes()], ["put"], "only the done marker"
        )
        self.assertNotIn(("put", self.claim_name), self.bucket.calls())
        self.bucket.unavailable = True
        degraded = self.store.peek(JOB, SLOT)
        self.assertEqual((degraded.status, degraded.reason), ("degraded", "bucket_unavailable"))
        self.assertEqual(MarkerStore(None, P, self.clock, "b").peek(JOB, SLOT).reason, "no_bucket")
        with self.assertRaises(ValueError):
            self.store.peek("Bad Job", SLOT)


class MarkerBudgetTests(unittest.TestCase):
    def test_the_client_waits_longer_than_the_daemon_can_take(self) -> None:
        per_call = MARKER_ATTEMPTS * (MARKER_HTTP_TIMEOUT_SECONDS + MARKER_TOKEN_TIMEOUT_SECONDS)
        waits = sum(MARKER_BACKOFF_SECONDS * 2**step for step in range(MARKER_ATTEMPTS - 1))
        self.assertAlmostEqual(MARKER_BUDGET_SECONDS, MARKER_CALLS_PER_REQUEST * (per_call + waits))
        self.assertGreater(DEFAULT_CLIENT_TIMEOUT, MARKER_BUDGET_SECONDS)
        self.assertLessEqual(DEFAULT_CLIENT_TIMEOUT, 60.0, "a cron gate must not hang for minutes")
        self.assertGreaterEqual(MARKER_ATTEMPTS, 1)

    def test_other_bucket_objects_are_used_as_they_are(self) -> None:
        settings = fakes.make_settings(Path("/nonexistent/home"), Path("/nonexistent/rt"))
        memory = fakes.MemoryBucket()
        self.assertIs(marker_bucket(settings, memory), memory)
        self.assertIsNone(marker_bucket(settings, None))

    def test_the_marker_handle_has_short_timeouts_and_few_attempts(self) -> None:
        seen: list[tuple[str, float]] = []
        lock = threading.Lock()

        def transport(
            method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
        ) -> HttpResponse:
            is_token = url.endswith(fakes.TOKEN_PATH)
            with lock:
                seen.append(("token" if is_token else method, timeout))
            if is_token:
                payload = {"access_token": fakes.TOKEN_SENTINEL, "expires_in": 3600}
                return HttpResponse(200, {}, json.dumps(payload).encode("ascii"))
            self.assertEqual(headers["User-Agent"], make_user_agent("sync"))
            raise BucketUnavailable("network error: injected")

        env = {
            "A3_STATE_GCS_ENDPOINT": "http://127.0.0.1:9",
            "A3_STATE_METADATA_ENDPOINT": "http://127.0.0.1:9",
            "A3_STATE_HTTP_TIMEOUT_SECONDS": "20",
        }
        settings = fakes.make_settings(Path("/nonexistent/home"), Path("/nonexistent/rt"), env)
        agent = make_user_agent("sync")
        tokens = MetadataTokenProvider(settings.metadata_endpoint, transport, user_agent=agent)
        snapshots = GcsBucket(
            settings.bucket, settings.gcs_endpoint, tokens, transport, 20.0, agent
        )
        handle = marker_bucket(settings, snapshots)
        self.assertIsInstance(handle, GcsBucket)
        self.assertIsNot(handle, snapshots)
        store = MarkerStore(handle, P, time.time, "boot-budget")
        started = time.monotonic()
        result = store.claim(JOB, SLOT)
        self.assertLess(time.monotonic() - started, MARKER_BUDGET_SECONDS)
        self.assertEqual((result.status, result.reason), ("degraded", "bucket_unavailable"))
        self.assertEqual(
            seen,
            [("token", MARKER_TOKEN_TIMEOUT_SECONDS)]
            + [("POST", MARKER_HTTP_TIMEOUT_SECONDS)] * MARKER_ATTEMPTS,
        )

    def test_a_shorter_configured_timeout_is_kept(self) -> None:
        seen: list[float] = []

        def transport(
            method: str, url: str, headers: Mapping[str, str], body: bytes | None, timeout: float
        ) -> HttpResponse:
            seen.append(timeout)
            raise BucketUnavailable("network error: injected")

        env = {"A3_STATE_HTTP_TIMEOUT_SECONDS": "0.5"}
        settings = fakes.make_settings(Path("/nonexistent/home"), Path("/nonexistent/rt"), env)
        agent = make_user_agent("sync")
        tokens = MetadataTokenProvider(settings.metadata_endpoint, transport, user_agent=agent)
        snapshots = GcsBucket(settings.bucket, settings.gcs_endpoint, tokens, transport, 0.5, agent)
        handle = marker_bucket(settings, snapshots)
        assert handle is not None
        with self.assertRaises(BucketUnavailable):
            handle.exists("state/markers/x")
        self.assertEqual(seen, [0.5] * MARKER_ATTEMPTS)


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

    def new_container(self) -> None:
        """Forget the local markers, as a new container lifetime does."""
        shutil.rmtree(self.runtime / "local-markers")

    def test_second_claim_sees_the_precondition_error_from_the_bucket(self) -> None:
        self.client.claim(JOB, SLOT)
        self.server.clear_requests()
        # In the same container the second attempt only reads (see the next test);
        # the precondition error is what an attempt of another container gets.
        self.new_container()
        self.assertEqual(self.client.claim(JOB, SLOT).decision, "skip")
        uploads = [
            item
            for item in self.server.requests()
            if item.method == "POST" and item.name == self.claim_name
        ]
        self.assertEqual([item.status for item in uploads], [412])

    def test_a_second_attempt_in_the_same_container_only_reads(self) -> None:
        self.client.claim(JOB, SLOT)
        self.server.clear_requests()
        again = self.client.claim(JOB, SLOT)
        self.assertEqual(
            (again.status, again.decision, again.local_marker),
            ("exists_unconfirmed", "skip", "exists"),
        )
        self.assertEqual(self.server.write_requests(), [])
        ops = [item["op"] for item in json_lines(self.log.getvalue()) if item.get("op")]
        self.assertEqual(ops, ["claim", "peek"])

    def test_unconfirmed_redeliver_through_the_client(self) -> None:
        self.client.claim(JOB, SLOT)
        again = self.client.claim(JOB, SLOT, on_unconfirmed="redeliver")
        self.assertEqual((again.status, again.decision), ("exists_unconfirmed", "deliver"))

    def test_every_bucket_write_comes_from_the_daemon_role(self) -> None:
        self.client.claim(JOB, SLOT)
        self.client.confirm(JOB, SLOT)
        self.client.claim(JOB, SLOT)
        self.new_container()
        self.client.claim(JOB, SLOT)
        writes = self.server.write_requests()
        # The claim, the done marker, and the refused claim of the other container.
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
        # This test is the case of a healthy bucket: no attempt was degraded. The
        # mixed case is test_concurrent_claims_with_bucket_faults_deliver_exactly_once.
        records = [item for item in json_lines(self.log.getvalue()) if item.get("op")]
        self.assertEqual(len(records), 12)
        self.assertEqual([item for item in records if item["status"] == "degraded"], [])
        self.assertEqual([item["op"] for item in records].count("claim"), 1)
        uploads = [item.status for item in self.server.write_requests()]
        self.assertEqual(uploads, [200], "one claim upload, and no follower wrote anything")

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


class LocalArbiterTests(unittest.TestCase):
    """One container lifetime, one delivery per slot: the local marker decides who may ask."""

    def setUp(self) -> None:
        self.root = short_dir(self)
        self.runtime = self.root / "rt"
        self.bucket: fakes.MemoryBucket = fakes.MemoryBucket()
        self.log = io.StringIO()
        self.claim_name = f"{P}/markers/{JOB}/{SLOT}.claim"
        self.done_name = f"{P}/markers/{JOB}/{SLOT}.done"
        self.service: MarkerService | None = None
        self.addCleanup(self.stop_service)
        self.client = MarkerClient(self.runtime, timeout=10.0)

    def start_service(self, bucket: fakes.MemoryBucket | None = None) -> None:
        if bucket is not None:
            self.bucket = bucket
        store = MarkerStore(self.bucket, P, time.time, "boot-arbiter")
        service = MarkerService(self.runtime / "a3-state.sock", store, logger=JsonLogger(self.log))
        self.assertTrue(service.start())
        self.service = service

    def stop_service(self) -> None:
        if self.service is not None:
            self.service.stop()
            self.service = None

    def new_container(self) -> None:
        shutil.rmtree(self.runtime / "local-markers")

    def claim_puts(self) -> int:
        return self.bucket.calls().count(("put", self.claim_name))

    def row(self, on_unconfirmed: str = "skip") -> tuple[str, str, str, bool]:
        if on_unconfirmed == "redeliver":
            claim = self.client.claim(JOB, SLOT, on_unconfirmed="redeliver")
        else:
            claim = self.client.claim(JOB, SLOT)
        return claim.local_marker, claim.status, claim.decision, claim.degraded

    # --- an outage and its end (the sequential orderings) ---

    def test_a_bucket_outage_then_recovery_delivers_once(self) -> None:
        self.start_service()
        self.bucket.unavailable = True
        first = self.client.claim(JOB, SLOT)
        self.assertEqual(
            (first.status, first.decision, first.reason, first.local_marker),
            ("degraded", "deliver_degraded", "bucket_unavailable", "created"),
        )
        self.bucket.unavailable = False
        for _ in range(2):
            later = self.client.claim(JOB, SLOT)
            self.assertEqual(
                (later.status, later.decision, later.degraded, later.local_marker, later.reason),
                ("unclaimed", "skip", False, "exists", "local_marker_exists"),
            )
        self.assertEqual(self.client.claim(JOB, SLOT, on_unconfirmed="redeliver").decision, "skip")
        self.assertEqual(self.bucket.names(), (), "a follower never creates the bucket marker")

        # The job confirms its degraded delivery now that the bucket answers.
        self.assertTrue(self.client.confirm(JOB, SLOT).ok)
        self.assertEqual(self.bucket.names(), (self.claim_name, self.done_name))
        self.assertEqual(self.row(), ("exists", "exists_done", "skip", False))
        self.new_container()
        self.assertEqual(self.row(), ("created", "exists_done", "skip", False))

    def test_a_daemon_outage_then_recovery_delivers_once(self) -> None:
        first = self.client.claim(JOB, SLOT)
        self.assertEqual(
            (first.status, first.decision, first.reason, first.local_marker),
            ("degraded", "deliver_degraded", "daemon_unreachable", "created"),
        )
        self.assertEqual(stat.S_IMODE(os.stat(self.runtime).st_mode), 0o700)
        self.start_service()
        for _ in range(2):
            self.assertEqual(self.row(), ("exists", "unclaimed", "skip", False))
        self.assertEqual(self.bucket.names(), ())
        self.stop_service()
        self.assertEqual(self.row(), ("exists", "degraded", "skip", True))

    def test_a_bad_reply_counts_as_no_daemon(self) -> None:
        self.start_service()
        self.assertEqual(self.row(), ("created", "created", "deliver", False))
        self.stop_service()

        class _OldStore(MarkerStore):
            def peek(self, job: str, slot: str) -> ClaimResult:
                return ClaimResult("created", job, slot)

        service = MarkerService(
            self.runtime / "a3-state.sock", _OldStore(self.bucket, P, time.time, "b")
        )
        self.assertTrue(service.start())
        self.service = service
        follower = self.client.claim(JOB, SLOT, on_unconfirmed="redeliver")
        self.assertEqual(
            (follower.status, follower.decision, follower.reason, follower.degraded),
            ("degraded", "skip", "bad_reply", True),
            "a peek cannot be answered created",
        )

    # --- the table of the module text, row by row ---

    def test_holder_rows(self) -> None:
        self.start_service()
        self.assertEqual(self.row(), ("created", "created", "deliver", False))
        for policy in ("skip", "redeliver"):
            with self.subTest(answer="created", policy=policy):
                self.new_container()
                self.bucket.remove_raw(self.claim_name)
                self.assertEqual(self.row(policy), ("created", "created", "deliver", False))
            with self.subTest(answer="exists_done", policy=policy):
                self.new_container()
                self.bucket.set_raw(self.done_name, b"{}")
                self.assertEqual(self.row(policy), ("created", "exists_done", "skip", False))
                self.bucket.remove_raw(self.done_name)
            with self.subTest(answer="degraded", policy=policy):
                self.new_container()
                self.bucket.unavailable = True
                self.assertEqual(
                    self.row(policy), ("created", "degraded", "deliver_degraded", True)
                )
                self.bucket.unavailable = False
        self.new_container()
        self.assertEqual(self.row(), ("created", "exists_unconfirmed", "skip", False))
        self.new_container()
        self.assertEqual(self.row("redeliver"), ("created", "exists_unconfirmed", "deliver", False))
        self.new_container()
        self.bucket.fail_when(lambda op, name: op == "exists" and name == self.done_name)
        self.assertEqual(
            self.row("redeliver"),
            ("created", "exists_unconfirmed", "skip", False),
            "no redelivery on a done marker that could not be read",
        )
        self.bucket.fail_when(None)
        self.stop_service()
        for policy in ("skip", "redeliver"):
            with self.subTest(answer="no reply", policy=policy):
                self.new_container()
                self.assertEqual(
                    self.row(policy), ("created", "degraded", "deliver_degraded", True)
                )

    def test_follower_rows(self) -> None:
        self.start_service()
        self.bucket.unavailable = True
        self.assertEqual(self.row(), ("created", "degraded", "deliver_degraded", True))
        for policy in ("skip", "redeliver"):
            with self.subTest(answer="degraded", policy=policy):
                self.assertEqual(self.row(policy), ("exists", "degraded", "skip", True))
        self.bucket.unavailable = False
        for policy in ("skip", "redeliver"):
            with self.subTest(answer="unclaimed", policy=policy):
                self.assertEqual(self.row(policy), ("exists", "unclaimed", "skip", False))
        self.assertEqual(self.claim_puts(), 1, "only the holder asked for the bucket marker")

        self.bucket.set_raw(self.claim_name, b"{}")
        self.assertEqual(self.row(), ("exists", "exists_unconfirmed", "skip", False))
        self.assertEqual(self.row("redeliver"), ("exists", "exists_unconfirmed", "deliver", False))
        self.bucket.set_raw(self.done_name, b"{}")
        for policy in ("skip", "redeliver"):
            with self.subTest(answer="exists_done", policy=policy):
                self.assertEqual(self.row(policy), ("exists", "exists_done", "skip", False))
        self.stop_service()
        for policy in ("skip", "redeliver"):
            with self.subTest(answer="no reply", policy=policy):
                self.assertEqual(self.row(policy), ("exists", "degraded", "skip", True))
        self.assertEqual(self.claim_puts(), 1)

    def test_an_unusable_local_marker_never_blocks_a_delivery(self) -> None:
        self.start_service()
        (self.runtime / "local-markers").write_bytes(b"not a directory")
        self.assertEqual(self.row(), ("error", "created", "deliver", False))
        self.assertEqual(self.row(), ("error", "exists_unconfirmed", "skip", False))
        self.bucket.unavailable = True
        self.assertEqual(self.row(), ("error", "degraded", "deliver_degraded", True))

    # --- a marker left by a holder that was told to skip ---

    def test_a_skipped_holder_keeps_the_marker_and_later_decisions_stay_right(self) -> None:
        self.start_service()
        self.bucket.set_raw(self.claim_name, b"{}")
        self.assertEqual(self.row(), ("created", "exists_unconfirmed", "skip", False))
        self.assertTrue((self.runtime / "local-markers" / JOB / f"{SLOT}.claim").is_file())
        # Redelivery follows the bucket, not the local marker.
        self.assertEqual(self.row("redeliver"), ("exists", "exists_unconfirmed", "deliver", False))
        self.assertEqual(self.row(), ("exists", "exists_unconfirmed", "skip", False))
        # The bucket goes away: this container has seen the slot claimed, so no
        # degraded delivery, under either policy.
        self.bucket.unavailable = True
        self.assertEqual(self.row(), ("exists", "degraded", "skip", True))
        self.assertEqual(self.row("redeliver"), ("exists", "degraded", "skip", True))

    def test_a_done_slot_is_not_delivered_in_degraded_mode_after_it_was_seen(self) -> None:
        self.start_service()
        self.bucket.set_raw(self.claim_name, b"{}")
        self.bucket.set_raw(self.done_name, b"{}")
        self.assertEqual(self.row(), ("created", "exists_done", "skip", False))
        self.bucket.unavailable = True
        self.assertEqual(self.row(), ("exists", "degraded", "skip", True))
        self.stop_service()
        self.assertEqual(self.row(), ("exists", "degraded", "skip", True))

    # --- attempts at the same time ---

    def run_together(self, count: int, stagger: float = 0.0) -> list[tuple[str, str, str]]:
        results: list[tuple[str, str, str]] = []
        lock = threading.Lock()
        start = threading.Barrier(count)

        def attempt(number: int) -> None:
            client = MarkerClient(self.runtime, timeout=20.0)
            start.wait(timeout=10)
            time.sleep(stagger * number)
            claim = client.claim(JOB, SLOT)
            with lock:
                results.append((claim.decision, claim.status, claim.local_marker))

        threads = [threading.Thread(target=attempt, args=(n,)) for n in range(count)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        self.assertEqual(len(results), count)
        return results

    def test_two_overlapping_claims_one_failing_at_the_bucket_deliver_once(self) -> None:
        # The first upload succeeds slowly, the second would fail: the reviewer's ordering.
        self.start_service(_SlowThenFailingBucket(0.3))
        results = self.run_together(2, stagger=0.1)
        delivering = [item for item in results if item[0] != "skip"]
        self.assertEqual(delivering, [("deliver", "created", "created")], results)
        self.assertEqual(self.claim_puts(), 1, "the follower never asked for the bucket marker")

    def test_concurrent_claims_with_bucket_faults_deliver_exactly_once(self) -> None:
        for faults in (0, 1, 6, 12):
            with self.subTest(faults=faults):
                self.stop_service()
                shutil.rmtree(self.runtime, ignore_errors=True)
                self.start_service(fakes.MemoryBucket())
                self.bucket.fail_next(faults, ops=("put",))
                results = self.run_together(12)
                delivering = [item[0] for item in results if item[0] != "skip"]
                self.assertEqual(len(delivering), 1, results)
                self.assertEqual(delivering, ["deliver" if faults == 0 else "deliver_degraded"])
                self.assertEqual([item[2] for item in results].count("created"), 1)
                self.assertEqual(self.claim_puts(), 1)

    def test_a_follower_does_not_take_the_bucket_marker_from_a_holder_in_flight(self) -> None:
        # If the follower claimed in the bucket, the holder would be told
        # exists_unconfirmed and nobody would deliver.
        bucket = _SlowThenFailingBucket(0.5)
        self.start_service(bucket)
        holder: list[tuple[str, str]] = []

        def hold() -> None:
            claim = MarkerClient(self.runtime, timeout=20.0).claim(JOB, SLOT)
            holder.append((claim.decision, claim.status))

        thread = threading.Thread(target=hold)
        thread.start()
        self.assertTrue(bucket.first_upload_started.wait(10))
        self.assertEqual(self.row(), ("exists", "unclaimed", "skip", False))
        thread.join(timeout=20)
        self.assertEqual(holder, [("deliver", "created")])


class RuntimeDirectoryTests(unittest.TestCase):
    """The service never changes a directory it did not create."""

    def setUp(self) -> None:
        self.root = short_dir(self)
        self.log = io.StringIO()
        self.store = MarkerStore(fakes.MemoryBucket(), P, time.time, "boot-dir")

    def service_in(self, directory: Path) -> MarkerService:
        service = MarkerService(
            directory / "a3-state.sock", self.store, logger=JsonLogger(self.log)
        )
        self.addCleanup(service.stop)
        return service

    def last_start(self) -> dict[str, object]:
        return [item for item in json_lines(self.log.getvalue()) if item.get("event")][-1]

    def test_a_new_directory_is_created_private(self) -> None:
        runtime = self.root / "a" / "rt"
        self.assertTrue(self.service_in(runtime).start())
        self.assertEqual(stat.S_IMODE(os.stat(runtime).st_mode), 0o700)

    def test_an_existing_shared_directory_is_refused_and_left_as_it_is(self) -> None:
        for mode in (0o1777, 0o755, 0o750, 0o701):
            with self.subTest(mode=oct(mode)):
                shared = self.root / f"shared-{mode:o}"
                shared.mkdir()
                (shared / "someone-else.tmp").write_bytes(b"x")
                os.chmod(shared, mode)
                service = self.service_in(shared)
                self.assertFalse(service.start())
                self.assertEqual(stat.S_IMODE(os.stat(shared).st_mode), mode)
                self.assertFalse(os.path.lexists(shared / "a3-state.sock"))
                line = self.last_start()
                self.assertEqual(
                    (line["event"], line["ok"], line["error"]),
                    ("service_start", False, "runtime_dir_not_private"),
                )
                # A job is not blocked: it gets the degraded answer.
                claim = MarkerClient(shared).claim(JOB, SLOT)
                self.assertEqual(claim.decision, "deliver_degraded")
                self.assertEqual(stat.S_IMODE(os.stat(shared).st_mode), mode)

    def test_an_existing_private_directory_of_this_user_is_used(self) -> None:
        runtime = self.root / "rt"
        os.mkdir(runtime, 0o700)
        first = self.service_in(runtime)
        self.assertTrue(first.start())
        first.stop()
        self.assertTrue(self.service_in(runtime).start(), "the directory of an earlier run")

    def test_a_symbolic_link_or_a_file_is_refused(self) -> None:
        target = self.root / "target"
        os.mkdir(target, 0o700)
        link = self.root / "link"
        os.symlink(target, link)
        self.assertFalse(self.service_in(link).start())
        self.assertEqual(self.last_start()["error"], "runtime_dir_not_private")
        plain = self.root / "plain"
        plain.write_bytes(b"")
        os.chmod(plain, 0o600)
        self.assertFalse(self.service_in(plain).start())
        self.assertEqual(os.listdir(target), [])

    def test_a_job_that_runs_first_leaves_a_directory_the_service_accepts(self) -> None:
        runtime = self.root / "b" / "rt"
        self.assertEqual(MarkerClient(runtime).claim(JOB, SLOT).decision, "deliver_degraded")
        self.assertEqual(stat.S_IMODE(os.stat(runtime).st_mode), 0o700)
        self.assertTrue(self.service_in(runtime).start())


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
