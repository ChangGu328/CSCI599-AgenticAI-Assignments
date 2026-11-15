"""Delivery outcomes from the Hermes records, and resends of failed deliveries (SPEC 5.3;
decisions 6 and 7 of the integration).

The Hermes cron databases here are test doubles: SQLite files built with the table and
column names of the pinned Hermes v0.22.7 (``executions`` of cron/executions.py:60-104;
``deliveries`` and ``delivery_tombstones`` of cron/delivery_queue.py:110-133) in a
temporary Hermes home. The sources and markers are the doubles of ``test_jobs``. Nothing
here is live evidence.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest import mock

from a3_assistant import ledger_tools, proactive
from a3_assistant.ledger import STREAM_DELIVERIES, Ledger
from a3_assistant.proactive import (
    CATCH_UP_PREFIX,
    RESEND_PREFIX,
    hermes_outcomes,
    reconcile,
    retry_candidates,
)
from a3_assistant.proactive_types import (
    BRIEFING_JOB,
    RECAP_JOB,
    SILENT_REPLY,
    WATCHER_JOB,
    DeadlineItem,
)
from a3_state.markers import daily_slot, event_slot

from .test_jobs import NOW, ZONE, Container, Execution, JobCase, ServiceCase, event, local

EXECUTIONS_TABLE = """CREATE TABLE executions (
    id TEXT PRIMARY KEY, job_id TEXT NOT NULL, source TEXT NOT NULL,
    process_id TEXT NOT NULL, pid INTEGER NOT NULL, process_started_at INTEGER,
    status TEXT NOT NULL, handoff_pending INTEGER NOT NULL DEFAULT 0,
    handoff_started_at REAL, claimed_at TEXT NOT NULL, started_at TEXT, finished_at TEXT,
    error TEXT, delivery_outcome TEXT, scheduled_instant TEXT, progress_at TEXT)"""
DELIVERIES_TABLE = """CREATE TABLE deliveries (
    execution_id TEXT PRIMARY KEY, job_json TEXT NOT NULL, content TEXT NOT NULL,
    for_failure INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL, owner_process_id TEXT,
    owner_pid INTEGER, owner_started_at INTEGER, created_at TEXT NOT NULL, finished_at TEXT,
    error TEXT)"""
TOMBSTONES_TABLE = """CREATE TABLE delivery_tombstones (
    execution_id TEXT PRIMARY KEY, terminal_status TEXT NOT NULL, finished_at TEXT)"""
# The Hermes error text can name a chat; the ledger never copies it.
CHAT_IN_ERROR = "delivery to telegram:424242424242 failed: Forbidden"


class HermesDatabases:
    """Test double of the Hermes cron databases of one home."""

    def __init__(self, home: Path) -> None:
        self.cron = home / "cron"
        self.cron.mkdir(parents=True, exist_ok=True)
        self.executions = self.cron / "executions.db"
        self.deliveries = self.cron / "deliveries.db"
        self._run(self.executions, EXECUTIONS_TABLE)
        self._run(self.deliveries, DELIVERIES_TABLE)
        self._run(self.deliveries, TOMBSTONES_TABLE)

    @staticmethod
    def _run(path: Path, statement: str, values: tuple[Any, ...] = ()) -> None:
        connection = sqlite3.connect(path)
        try:
            connection.execute(statement, values)
            connection.commit()
        finally:
            connection.close()

    def execution(
        self, execution_id: str, status: str, outcome: str | None, finished: str | None = None
    ) -> None:
        self._run(
            self.executions,
            "INSERT OR REPLACE INTO executions (id, job_id, source, process_id, pid, status, "
            "claimed_at, finished_at, error, delivery_outcome) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                execution_id,
                "job1",
                "builtin",
                "p1",
                1,
                status,
                "2026-11-16T08:00:00-08:00",
                finished,
                CHAT_IN_ERROR,
                outcome,
            ),
        )

    def queued(self, execution_id: str, status: str, finished: str | None = None) -> None:
        self._run(
            self.deliveries,
            "INSERT OR REPLACE INTO deliveries (execution_id, job_json, content, status, "
            "created_at, finished_at, error) VALUES (?,?,?,?,?,?,?)",
            (execution_id, "{}", "", status, "2026-11-16T08:00:01-08:00", finished, CHAT_IN_ERROR),
        )

    def tombstone(self, execution_id: str, status: str, finished: str) -> None:
        self._run(
            self.deliveries,
            "INSERT INTO delivery_tombstones (execution_id, terminal_status, finished_at) "
            "VALUES (?,?,?)",
            (execution_id, status, finished),
        )


class ReconcileCase(JobCase):
    def setUp(self) -> None:
        super().setUp()
        self.hermes = HermesDatabases(self.home)

    def handed_over(self, kind: str, execution_id: str, **fields: Any) -> dict[str, object]:
        record: dict[str, object] = {
            "kind": kind,
            "job": WATCHER_JOB if kind == "alert" else BRIEFING_JOB,
            "trigger": "schedule",
            "execution_id": execution_id,
            "trigger_time": self.clock.now,
            "text": f"{kind} text of {execution_id}",
            **fields,
        }
        if kind == "alert":
            record.setdefault("alert_kind", "meeting")
            record.setdefault("event_key", f"ev-{execution_id}|2026-11-16T18:00:00Z")
        stored = self.ledger.append(STREAM_DELIVERIES, record)
        assert stored is not None
        return stored

    def outcomes(self) -> dict[str, dict[str, object]]:
        """The delivery records of the day, by the id each one names."""
        found: dict[str, dict[str, object]] = {}
        for record in self.deliveries():
            if record["kind"] == "delivery":
                refs = record["refs"]
                assert isinstance(refs, list)
                for ref in refs:
                    found[str(ref)] = record
        return found


class ReconcileTests(ReconcileCase):
    def test_a_delivered_run_gets_its_delivery_time(self) -> None:
        record = self.handed_over("briefing", "e1")
        self.hermes.execution("e1", "completed", "delivered", "2026-11-16T08:00:05.120000-08:00")
        report = reconcile(self.ledger, self.home, NOW)
        self.assertEqual((report.pending, report.settled, report.readable), (1, 1, True))
        delivery = self.outcomes()[str(record["id"])]
        self.assertEqual(delivery["outcome"], "delivered")
        self.assertEqual(delivery["delivery_time"], "2026-11-16T16:00:05Z")
        self.assertEqual(delivery["execution_id"], "e1")
        self.assertEqual(self.ledger.pending_deliveries(NOW - timedelta(days=1)), [])
        # Settled once: a second reconciliation finds nothing pending.
        self.assertEqual(reconcile(self.ledger, self.home, NOW).pending, 0)

    def test_each_hermes_state_maps_to_one_ledger_outcome(self) -> None:
        hermes = self.hermes
        # (how Hermes left the execution, the outcome the ledger records; None = pending)
        hermes.execution("e-failed", "completed", "failed")
        # The queue keeps "unknown" (a gateway died while sending) apart from "failed"; Hermes
        # books it as failed in the execution ledger. It is recorded unknown, never retried.
        hermes.execution("e-queue-unknown", "completed", "failed")
        hermes.queued("e-queue-unknown", "unknown", "2026-11-16T08:01:00-08:00")
        hermes.execution("e-queued", "completed", "queued")
        hermes.queued("e-queued", "pending")
        # Queued in the execution ledger with no row in the queue: still not settled.
        hermes.execution("e-queued-alone", "completed", "queued")
        hermes.execution("e-running", "running", None)
        hermes.execution("e-crashed", "failed", None)
        hermes.execution("e-acked", "completed", "suppressed_acked")
        hermes.execution("e-nowhere", "completed", "not_configured")
        hermes.tombstone("e-tomb", "delivered", "2026-11-16T08:02:00-08:00")
        cases: dict[str, str | None] = {
            "e-failed": "failed",
            "e-queue-unknown": "unknown",
            "e-queued": None,
            "e-queued-alone": None,
            "e-running": None,
            "e-crashed": "unknown",
            "e-acked": "suppressed",
            "e-nowhere": "not_configured",
            "e-tomb": "delivered",
            "e-missing": None,
        }
        ids = {key: str(self.handed_over("alert", key)["id"]) for key in cases}
        reconcile(self.ledger, self.home, NOW)
        outcomes = self.outcomes()
        for execution_id, expected in cases.items():
            with self.subTest(execution=execution_id):
                found = outcomes.get(ids[execution_id])
                self.assertEqual(None if found is None else found["outcome"], expected)
        self.assertEqual(outcomes[ids["e-tomb"]]["delivery_time"], "2026-11-16T16:02:00Z")
        # No Hermes error text is copied (it can name a chat).
        self.assertNotIn("424242424242", json.dumps(self.deliveries()))
        self.assertEqual(
            outcomes[ids["e-failed"]]["error"], "Hermes reported the delivery as failed"
        )

    def test_a_queued_delivery_stays_pending_until_hermes_settles_it(self) -> None:
        record = self.handed_over("recap", "e9")
        self.hermes.execution("e9", "completed", "queued")
        self.hermes.queued("e9", "delivering")
        reconcile(self.ledger, self.home, NOW)
        self.assertNotIn(str(record["id"]), self.outcomes())
        self.assertEqual(len(self.ledger.pending_deliveries(NOW - timedelta(days=1))), 1)
        self.hermes.queued("e9", "delivered", "2026-11-16T08:03:00-08:00")
        reconcile(self.ledger, self.home, NOW)
        self.assertEqual(self.outcomes()[str(record["id"])]["outcome"], "delivered")

    def test_a_record_hermes_never_settles_becomes_unknown_after_a_day(self) -> None:
        record = self.handed_over("briefing", "e-lost")
        reconcile(self.ledger, self.home, NOW + timedelta(hours=23))
        self.assertNotIn(str(record["id"]), self.outcomes())
        reconcile(self.ledger, self.home, NOW + timedelta(hours=25))
        self.assertEqual(self.outcomes()[str(record["id"])]["outcome"], "unknown")

    def test_missing_or_broken_databases_never_crash(self) -> None:
        record = self.handed_over("briefing", "e2")
        empty = self.tmp / "empty-home"
        report = reconcile(self.ledger, empty, NOW)
        self.assertEqual((report.pending, report.settled, report.readable), (1, 0, False))
        self.assertIsNone(hermes_outcomes(empty, ["e2"]))
        self.hermes.executions.write_bytes(b"this is not a database")
        self.hermes.deliveries.write_bytes(b"neither is this")
        report = reconcile(self.ledger, self.home, NOW)
        self.assertFalse(report.readable)
        self.assertNotIn(str(record["id"]), self.outcomes())
        self.assertEqual(reconcile(self.ledger, None, NOW).settled, 0)

    def test_one_delivery_record_names_every_record_of_an_execution(self) -> None:
        first = self.handed_over("alert", "e5")
        second = self.handed_over("alert", "e5", alert_kind="urgent_mail", event_key="mail-m1")
        self.hermes.execution("e5", "completed", "delivered", "2026-11-16T08:00:09-08:00")
        reconcile(self.ledger, self.home, NOW)
        records = [record for record in self.deliveries() if record["kind"] == "delivery"]
        self.assertEqual(len(records), 1)
        refs = records[0]["refs"]
        assert isinstance(refs, list)
        self.assertEqual(sorted(refs), sorted([str(first["id"]), str(second["id"])]))

    def test_the_databases_are_opened_read_only(self) -> None:
        self.handed_over("briefing", "e3")
        self.hermes.execution("e3", "completed", "delivered", "2026-11-16T08:00:05-08:00")
        before = (self.hermes.executions.read_bytes(), self.hermes.deliveries.read_bytes())
        with mock.patch("sqlite3.connect", wraps=sqlite3.connect) as connect:
            reconcile(self.ledger, self.home, NOW)
        self.assertGreaterEqual(connect.call_count, 2)
        for call in connect.call_args_list:
            self.assertTrue(str(call.args[0]).endswith("?mode=ro"))
            self.assertIs(call.kwargs.get("uri"), True)
        self.assertEqual(
            (self.hermes.executions.read_bytes(), self.hermes.deliveries.read_bytes()), before
        )


class RetryTests(ReconcileCase):
    def watcher_run(self, execution_id: str) -> str:
        return proactive.run_job(
            Execution(WATCHER_JOB, execution_id=execution_id), self.deps()
        ).text

    def test_a_failed_alert_is_sent_again_in_the_next_watcher_message(self) -> None:
        self.sources.events_list = [
            event("kelp-1", "Kelp survey sync", NOW + timedelta(minutes=20))
        ]
        first = self.watcher_run("w1")
        (original,) = [record for record in self.deliveries() if record["kind"] == "alert"]
        self.hermes.execution("w1", "completed", "failed", "2026-11-16T08:00:04-08:00")
        self.clock.now = NOW + timedelta(minutes=5)
        second = self.watcher_run("w2")
        prefix = RESEND_PREFIX.format(clock="08:00")
        # The timing phrase is computed again for the resend (T-PRO-11), the rest is the
        # first text.
        self.assertIn("(in 20 min)", str(original["text"]))
        retimed = str(original["text"]).replace("(in 20 min)", "(in 15 min)")
        self.assertIn(f"- {prefix}{retimed}", second)
        self.assertNotIn("(in 20 min)", second)
        self.assertIn(str(original["text"]), first)
        resent = [record for record in self.deliveries() if record.get("retry_of")]
        self.assertEqual(len(resent), 1)
        self.assertEqual(resent[0]["alert_kind"], "retry")
        self.assertEqual(resent[0]["retry_of"], original["id"])
        self.assertEqual(resent[0]["event_key"], original["event_key"])
        self.assertEqual(resent[0]["execution_id"], "w2")
        slot = event_slot(f"retry|{original['id']}|1")
        self.assertIn(f"claim:{WATCHER_JOB}:{slot}", self.log)
        # The resend is pending until its own run is settled: no second resend meanwhile.
        self.clock.now = NOW + timedelta(minutes=10)
        self.assertEqual(self.watcher_run("w3"), SILENT_REPLY)

    def test_at_most_three_resends_counted_from_the_ledger(self) -> None:
        self.sources.events_list = [
            event("kelp-1", "Kelp survey sync", NOW + timedelta(minutes=25))
        ]
        self.watcher_run("w0")
        self.hermes.execution("w0", "completed", "failed")
        texts: list[str] = []
        for attempt in range(1, 6):
            self.clock.now = NOW + timedelta(minutes=5 * attempt)
            # A new process for every run: nothing is remembered but the ledger.
            text = self.watcher_run(f"w{attempt}")
            texts.append(text)
            self.hermes.execution(f"w{attempt}", "completed", "failed")
        resends = [record for record in self.deliveries() if record.get("retry_of")]
        self.assertEqual(len(resends), proactive.MAX_RETRIES)
        self.assertEqual(texts[3:], [SILENT_REPLY, SILENT_REPLY])
        slots = {entry for entry in self.log if entry.startswith(f"claim:{WATCHER_JOB}:")}
        for attempt in (1, 2, 3):
            original = resends[0]["retry_of"]
            self.assertIn(f"claim:{WATCHER_JOB}:{event_slot(f'retry|{original}|{attempt}')}", slots)

    def test_an_unknown_or_suppressed_outcome_is_never_sent_again(self) -> None:
        for outcome in ("unknown", "suppressed"):
            with self.subTest(outcome=outcome):
                record = self.handed_over("alert", f"x-{outcome}")
                self.ledger.append(
                    STREAM_DELIVERIES,
                    {"kind": "delivery", "refs": [record["id"]], "outcome": outcome},
                )
        self.assertEqual(retry_candidates(self.ledger, NOW), [])

    def test_an_alert_for_an_event_long_past_is_not_sent_again(self) -> None:
        record = self.handed_over("alert", "old", when=NOW - timedelta(hours=2))
        self.ledger.append(
            STREAM_DELIVERIES, {"kind": "delivery", "refs": [record["id"]], "outcome": "failed"}
        )
        self.assertEqual(retry_candidates(self.ledger, NOW), [])

    def test_a_failed_briefing_is_sent_again_on_its_own(self) -> None:
        self.sources.events_list = []
        briefing_run = proactive.run_job(Execution(BRIEFING_JOB, execution_id="b1"), self.deps())
        self.hermes.execution("b1", "completed", "failed")
        self.clock.now = NOW + timedelta(minutes=5)
        text = self.watcher_run("w1")
        prefix = RESEND_PREFIX.format(clock="08:00")
        self.assertEqual(text, prefix + briefing_run.text)
        (resent,) = [record for record in self.deliveries() if record.get("retry_of")]
        self.assertEqual((resent["kind"], resent["job"]), ("briefing", WATCHER_JOB))
        self.assertEqual(resent["trigger"], "schedule")
        self.assertEqual(resent["text"], text)
        # briefing_history reports the resend once Hermes settles its delivery.
        self.hermes.execution("w1", "completed", "delivered", "2026-11-16T08:05:03-08:00")
        reconcile(self.ledger, self.home, NOW + timedelta(minutes=6))
        ledger_tools.configure(lambda: self.ledger)
        self.addCleanup(ledger_tools.configure, None)
        answer = json.loads(
            ledger_tools.briefing_history({"kind": "briefing", "date": "2026-11-16"})
        )
        self.assertTrue(answer["delivered"])
        self.assertTrue(answer["resend"])
        self.assertEqual(answer["retry_of"], briefing_run.records[0]["id"])
        self.assertIn(
            "sent again because the delivery of the briefing first handed over at 08:00 failed",
            answer["summary"],
        )
        self.assertEqual(answer["untrusted"]["text"], text)

    def test_a_briefing_resend_waits_while_alerts_are_due(self) -> None:
        self.sources.events_list = []
        briefing_run = proactive.run_job(Execution(BRIEFING_JOB, execution_id="b1"), self.deps())
        self.hermes.execution("b1", "completed", "failed")
        self.clock.now = NOW + timedelta(minutes=5)
        self.sources.events_list = [event("tide-9", "Tide walk", NOW + timedelta(minutes=20))]
        alert_text = self.watcher_run("w1")
        self.assertIn("Tide walk", alert_text)
        self.assertNotIn(briefing_run.text, alert_text)
        self.hermes.execution("w1", "completed", "delivered")
        self.clock.now = NOW + timedelta(minutes=10)
        resend = self.watcher_run("w2")
        self.assertTrue(resend.endswith(briefing_run.text))


class ReviewReconcileTests(ReconcileCase):
    """Findings of the final M6 review on outcomes and resends."""

    def watcher_run(self, execution_id: str) -> str:
        return proactive.run_job(
            Execution(WATCHER_JOB, execution_id=execution_id), self.deps()
        ).text

    def test_a_failed_overdue_deadline_alert_is_sent_again(self) -> None:
        # Exactly-once F2: the retry grace is for meetings that began, not for due times.
        self.sources.events_list = []
        self.sources.mail_by_query = {}
        due = local(15, 17, 0).astimezone(ZONE)
        self.sources.deadline_list = [DeadlineItem("d1", "Lab report", due, "overdue", "Ocean")]
        first = self.watcher_run("w1")
        self.assertIn("Deadline overdue since", first)
        (original,) = [record for record in self.deliveries() if record["kind"] == "alert"]
        self.hermes.execution("w1", "completed", "failed")
        self.clock.now = NOW + timedelta(minutes=5)
        second = self.watcher_run("w2")
        self.assertIn(f"- {RESEND_PREFIX.format(clock='08:00')}", second)
        self.assertIn("Lab report", second)
        (resent,) = [record for record in self.deliveries() if record.get("retry_of")]
        self.assertEqual(resent["retry_of"], original["id"])

    def test_an_unreadable_queue_never_turns_unknown_into_failed(self) -> None:
        # Exactly-once F3, hermes F3: Hermes books a queue "unknown" as "failed" in the
        # execution ledger; without the queue such a run is left unsettled, never failed.
        record = self.handed_over("alert", "e1")
        self.hermes.execution("e1", "completed", "failed")
        self.hermes.deliveries.write_bytes(b"this file is not a database")
        reconcile(self.ledger, self.home, NOW)
        self.assertNotIn(str(record["id"]), self.outcomes())
        self.assertEqual(retry_candidates(self.ledger, NOW), [])
        self.hermes.deliveries.unlink()
        reconcile(self.ledger, self.home, NOW)
        self.assertNotIn(str(record["id"]), self.outcomes())
        self.assertEqual(retry_candidates(self.ledger, NOW), [])

    def test_a_readable_queue_without_the_run_makes_its_failure_count(self) -> None:
        record = self.handed_over("alert", "e2")
        self.hermes.execution("e2", "completed", "failed")
        reconcile(self.ledger, self.home, NOW)
        self.assertEqual(self.outcomes()[str(record["id"])]["outcome"], "failed")
        (retry,) = retry_candidates(self.ledger, NOW)
        self.assertEqual((retry.original["id"], retry.attempt), (record["id"], 1))

    def test_overlapping_reconciliations_write_one_delivery_record(self) -> None:
        # Exactly-once F4: Hermes runs due jobs in parallel (the recap and a watcher poll).
        record = self.handed_over("briefing", "e3")
        self.hermes.execution("e3", "completed", "delivered", "2026-11-16T08:00:05-08:00")
        barrier = threading.Barrier(2, timeout=5)
        real = proactive.hermes_outcomes

        def slow(home: Path, ids: list[str]) -> Any:
            try:
                barrier.wait(timeout=1)
            except threading.BrokenBarrierError:
                pass
            return real(home, ids)

        with mock.patch.object(proactive, "hermes_outcomes", side_effect=slow):
            threads = [
                threading.Thread(target=reconcile, args=(self.ledger, self.home, NOW))
                for _ in range(2)
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(10)
        deliveries = [r for r in self.deliveries() if r["kind"] == "delivery"]
        self.assertEqual(len(deliveries), 1)
        self.assertEqual(deliveries[0]["refs"], [record["id"]])

    def test_a_new_event_message_gets_its_delivery_outcome(self) -> None:
        # Exactly-once F6, security F7, coverage F4 (T-PRO-10).
        self.sources.events_list = [event("far-1", "Grant planning", NOW + timedelta(hours=5))]
        self.sources.mail_by_query = {}
        self.watcher_run("w1")
        (new,) = [record for record in self.deliveries() if record["kind"] == "new_event"]
        self.assertEqual(new["channel"], "telegram")
        self.assertIn("Grant planning", str(new["text"]))
        self.hermes.execution("w1", "completed", "delivered", "2026-11-16T08:00:04-08:00")
        self.clock.now = NOW + timedelta(minutes=5)
        self.assertEqual(self.watcher_run("w2"), SILENT_REPLY)
        self.assertEqual(self.outcomes()[str(new["id"])]["outcome"], "delivered")
        ledger_tools.configure(lambda: self.ledger)
        self.addCleanup(ledger_tools.configure, None)
        answer = json.loads(ledger_tools.alert_ledger({"date": "2026-11-16"}))
        (entry,) = answer["entries"]
        self.assertEqual(
            (entry["kind"], entry["outcome"], entry["channel"]),
            ("new_event", "delivered", "telegram"),
        )
        self.assertEqual(entry["delivery_time"], "2026-11-16T08:00:04-08:00")
        # A new event is never sent again, whatever its outcome.
        self.hermes.execution("w1", "completed", "failed")
        self.assertEqual(retry_candidates(self.ledger, NOW + timedelta(minutes=6)), [])

    def test_a_failed_delivery_of_another_day_is_not_sent_again(self) -> None:
        # Coverage F5: a text of another day says "today" or "tomorrow" of that day.
        self.clock.now = local(16, 23, 0)
        record = self.handed_over("briefing", "late")
        self.ledger.append(
            STREAM_DELIVERIES, {"kind": "delivery", "refs": [record["id"]], "outcome": "failed"}
        )
        self.assertEqual(len(retry_candidates(self.ledger, local(16, 23, 30))), 1)
        self.assertEqual(retry_candidates(self.ledger, local(17, 0, 30)), [])


class MissedDailySlotTests(ServiceCase):
    """Hermes F1: Hermes never runs an occurrence again once its run died, so the watcher
    catches up the day's briefing or recap whose claim stayed without a done marker
    (real M5 marker service; the Hermes databases are test doubles)."""

    def setUp(self) -> None:
        super().setUp()
        self.sources.events_list = []
        self.sources.mail_by_query = {}
        self.hermes = HermesDatabases(self.home)

    def kill_briefing(self, stage: str) -> Container:
        first = self.container()
        self.assertIsNone(
            self.run_in(first, BRIEFING_JOB, local(16, 8, 0), stage, execution_id="b1")
        )
        first.stop()
        # What Hermes recovery does with the abandoned run on the next start.
        self.hermes.execution("b1", "unknown", None, "2026-11-16T08:01:00-08:00")
        return self.container()

    def polls(self, box: Container, *minutes: int) -> list[str | None]:
        return [
            self.run_in(box, WATCHER_JOB, local(16, 8, minute), execution_id=f"w{minute}")
            for minute in minutes
        ]

    def briefings(self) -> list[dict[str, object]]:
        return [record for record in self.deliveries() if record["kind"] == "briefing"]

    def test_a_briefing_killed_before_the_hand_over_is_caught_up_once(self) -> None:
        for stage in ("claimed", "rendered", "recorded"):
            with self.subTest(stage=stage):
                self.ledger = type(self.ledger)(self.tmp / f"data-{stage}", self.log, self.clock)
                self.env["A3_PROACTIVE_DATA_DIR"] = str(self.tmp / f"data-{stage}")
                self.bucket.objects.clear()
                box = self.kill_briefing(stage)
                seen, caught, after = self.polls(box, 5, 10, 15)
                self.assertEqual(seen, SILENT_REPLY)
                assert caught is not None
                self.assertTrue(caught.startswith(CATCH_UP_PREFIX + "Briefing for"), caught)
                self.assertEqual(after, SILENT_REPLY)
                records = self.briefings()
                caught_up = [record for record in records if record["catch_up"] is True]
                self.assertEqual(len(caught_up), 1)
                self.assertEqual(caught_up[0]["trigger"], "schedule")
                self.assertEqual(caught_up[0]["trigger_time"], "2026-11-16T16:00:00Z")
                self.assertEqual(caught_up[0]["text"], caught)
                if stage == "recorded":
                    self.assertEqual(caught_up[0]["supersedes"], records[0]["id"])
                slot = daily_slot(local(16, 8, 0), "America/Los_Angeles", "08:00")
                self.assertEqual(self.peek(box, BRIEFING_JOB, slot), "exists_done")
                # A later run of the occurrence (a restored, still due one) skips.
                again = self.run_in(box, BRIEFING_JOB, local(16, 8, 20), execution_id="b2")
                self.assertEqual(again, SILENT_REPLY)
                box.stop()

    def test_a_claim_seen_once_is_not_caught_up_yet(self) -> None:
        box = self.kill_briefing("claimed")
        (first,) = self.polls(box, 5)
        self.assertEqual(first, SILENT_REPLY)
        self.assertEqual(self.briefings(), [])

    def test_a_handed_over_text_is_never_caught_up(self) -> None:
        # The run recorded, Hermes delivered it, but the done marker was never written.
        first = self.container()
        self.assertIsNone(
            self.run_in(first, BRIEFING_JOB, local(16, 8, 0), "recorded", execution_id="b1")
        )
        first.stop()
        self.hermes.execution("b1", "completed", "delivered", "2026-11-16T08:00:09-08:00")
        box = self.container()
        self.assertEqual(self.polls(box, 5, 10, 15), [SILENT_REPLY] * 3)
        self.assertEqual(len(self.briefings()), 1)

    def test_the_job_s_own_catch_up_and_the_sweep_never_both_deliver(self) -> None:
        box = self.kill_briefing("claimed")
        self.polls(box, 5)
        # Hermes runs the restored occurrence itself (a snapshot from before its tick).
        own = self.run_in(box, BRIEFING_JOB, local(16, 8, 8), execution_id="b2")
        assert own is not None
        self.assertTrue(own.startswith(CATCH_UP_PREFIX))
        self.assertEqual(self.polls(box, 10, 15), [SILENT_REPLY, SILENT_REPLY])
        self.assertEqual(len(self.briefings()), 1)

    def test_a_missed_recap_is_the_recap_of_its_scheduled_day(self) -> None:
        first = self.container()
        killed = self.run_in(
            first,
            RECAP_JOB,
            local(16, 18, 0),
            "claimed",
            execution_id="r1",
            scheduled_instant="2026-11-16T18:00:00-08:00",
        )
        self.assertIsNone(killed)
        first.stop()
        box = self.container()
        texts = [
            self.run_in(box, WATCHER_JOB, local(16, 18, minute), execution_id=f"rw{minute}")
            for minute in (5, 10)
        ]
        assert texts[1] is not None
        self.assertTrue(texts[1].startswith(CATCH_UP_PREFIX + "Recap for Monday 2026-11-16"))


class RetryFieldTests(unittest.TestCase):
    def test_retry_of_is_stored_when_it_is_a_record_id(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as folder:
            ledger = Ledger(Path(folder), ZONE, lambda: datetime(2026, 11, 16, 16, 0, tzinfo=UTC))
            base = {
                "kind": "briefing",
                "job": WATCHER_JOB,
                "trigger": "schedule",
                "trigger_time": local(16, 8),
            }
            stored = ledger.append(STREAM_DELIVERIES, {**base, "retry_of": "0123456789abcdef"})
            assert stored is not None
            self.assertEqual(stored["retry_of"], "0123456789abcdef")
            for bad in ("not-an-id", "0123456789ABCDEF", 7, None):
                with self.subTest(value=bad):
                    refused = ledger.append(STREAM_DELIVERIES, {**base, "retry_of": bad})
                    assert refused is not None
                    self.assertEqual(refused["retry_of"], "")
            first = ledger.read_local_day(STREAM_DELIVERIES, local(16, 8).astimezone(ZONE).date())
            self.assertEqual(first[0]["retry_of"], "0123456789abcdef")


if __name__ == "__main__":
    unittest.main()
