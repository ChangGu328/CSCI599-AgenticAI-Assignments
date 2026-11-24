"""The runner's offline parts: redaction, the result file, worker events and exits. No database is opened."""

from __future__ import annotations

import contextlib
import io
import json
import signal
import tempfile
import unittest
from importlib import metadata
from pathlib import Path
from typing import Any
from unittest import mock

import gates
import runner
from gates import (
    BOUNDARIES,
    CHECKPOINT_TABLE_NAMES,
    DOUBLE_SUBMIT,
    EARLIER_CHECKPOINT,
    INTERRUPT_ID_MAP,
    LATEST_BY_ID,
    LATEST_BY_NO_ID,
    PLAIN_RESUME,
    SEAM_TABLE_NAMES,
    Records,
    RedeliveryRecord,
    TrialRecord,
)
from runner import (
    CRASH_PLAN,
    Progress,
    RunContext,
    TrialError,
    WorkerRun,
    check_exit,
    conclude,
    measure,
    read_events,
    reads_back,
    redact,
    resolve_dsn,
    summarize_submissions,
    write_json,
)
from seam import (
    NODE_AWAIT,
    NODE_FINALIZE,
    NODE_READ,
    CrashPoint,
    GateResult,
    NoCrash,
    RequestRow,
    TimedSubmission,
    deliver_resumes,
    submit_decision,
    thread_config,
)

from tests.fakes import TEST_SCHEMA, FakeProbe, InProcessLauncher, World

SENTINEL = "sentinel-sentinel"
REDELIVERY_GATE = "redelivered-resume-writes-no-seam-row"
# What LangGraph is expected to store for a plain resume value sent again to the latest checkpoint of a finished
# thread (in-memory checkpointer).
RESUME_WRITE_KIND = "checkpoint_writes task=00000000-0000-0000-0000-000000000000 idx=-4 channel=__resume__"
ONE_PENDING_WRITE = {"checkpoints": 0, "checkpoint_blobs": 0, "checkpoint_writes": 1}
NOTHING_ADDED = {"checkpoints": 0, "checkpoint_blobs": 0, "checkpoint_writes": 0}


def offline_context(world: World) -> RunContext:
    """The runner's context on test doubles: in-process workers, the fake store and probe, the in-memory saver."""
    return RunContext(
        store=world.store,
        probe=FakeProbe(world),
        tracer=world.tracer,
        desk=world.desk(),
        gate_stores=(world.store, world.store),
        launch=InProcessLauncher(world),
    )


class RedactTest(unittest.TestCase):
    def test_redact_removes_a_password_in_url_and_in_conninfo_form(self) -> None:
        scheme = "postgresql"
        url_text = f"connection to {scheme}://spike:{SENTINEL}@127.0.0.1:55431/a4 failed"
        conninfo_text = "host=127.0.0.1 " + "pass" + f"word={SENTINEL} dbname=a4"
        for text in (url_text, conninfo_text):
            with self.subTest(form=text.split("=")[0]):
                redacted = redact(text)
                self.assertNotIn(SENTINEL, redacted)
                self.assertIn("<redacted>", redacted)
                self.assertIn("127.0.0.1", redacted)


class ResultFileTest(unittest.TestCase):
    def test_write_json_writes_ascii_and_leaves_no_partial_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "result.json"
            write_json(path, {"text": "caf" + chr(0xE9)})
            self.assertTrue(path.read_bytes().isascii())
            self.assertEqual(json.loads(path.read_text(encoding="ascii"))["text"], "caf" + chr(0xE9))
            self.assertEqual([entry.name for entry in Path(directory).iterdir()], ["result.json"])

    def test_main_refuses_an_existing_result_path_before_it_connects(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "result.json"
            path.write_text("{}\n", encoding="ascii")
            with self.assertRaises(SystemExit) as refused:
                runner.main(["--out", str(path), "--dsn", "not used"])
            self.assertIn("exists", str(refused.exception.code))
            self.assertEqual(path.read_text(encoding="ascii"), "{}\n")

    def test_main_writes_every_threshold_before_it_measures_and_an_aborted_run_is_incomplete(self) -> None:
        """Checks: T-GATE-11, T-GATE-90"""
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "result.json"
            on_disk_at_start: list[dict[str, Any]] = []

            def no_database(dsn: str, schema: str) -> None:
                on_disk_at_start.append(json.loads(out.read_text(encoding="ascii")))
                raise OSError("no database in this test")

            with mock.patch.object(runner, "open_run", no_database), contextlib.redirect_stderr(io.StringIO()):
                code = runner.main(["--out", str(out), "--dsn", "not used"])
            final = json.loads(out.read_text(encoding="ascii"))
        (first,) = on_disk_at_start
        self.assertEqual(code, 1)
        self.assertTrue(all(gate["threshold"] and gate["measured"] is None for gate in first["gates"]))
        self.assertEqual([gate["threshold"] for gate in final["gates"]], [gate["threshold"] for gate in first["gates"]])
        self.assertLessEqual(first["thresholds_written_at"], final["measurement_started_at"])
        self.assertEqual((final["status"], final["verdict"]), ("aborted", "incomplete"))
        self.assertIn("no database in this test", final["error"])

    def test_resolve_dsn_takes_the_argument_first_then_the_environment(self) -> None:
        self.assertEqual(resolve_dsn("given", {runner.DSN_ENV: "from environment"}), "given")
        self.assertEqual(resolve_dsn(None, {runner.DSN_ENV: "from environment"}), "from environment")
        with self.assertRaises(SystemExit):
            resolve_dsn(None, {})

    def test_environment_facts_name_the_durability_and_the_locked_packages(self) -> None:
        facts = runner.environment_facts()
        self.assertEqual(facts["durability"], "sync")
        self.assertEqual(set(facts["packages"]), set(runner.PACKAGES))
        self.assertEqual(set(facts["crash_plan"]), set(BOUNDARIES))


class WorkerEventsTest(unittest.TestCase):
    """Checks: T-GATE-11"""

    def test_read_events_kills_at_the_crash_point_and_stops_reading(self) -> None:
        lines = [
            json.dumps({"event": "node", "node": "record_request"}) + "\n",
            json.dumps({"event": "crash_point", "point": CrashPoint.AFTER_REQUEST_ROW.value}) + "\n",
            "never read\n",
        ]
        kills: list[int] = []
        events, killed_at = read_events(iter(lines), CrashPoint.AFTER_REQUEST_ROW, lambda: kills.append(1))
        self.assertEqual((len(events), killed_at, kills), (2, CrashPoint.AFTER_REQUEST_ROW.value, [1]))

    def test_read_events_passes_other_crash_points_and_keeps_unparsed_lines(self) -> None:
        lines = ["not json\n", json.dumps({"event": "crash_point", "point": CrashPoint.AFTER_GATE_COMMIT.value})]
        events, killed_at = read_events(lines, CrashPoint.AFTER_REQUEST_ROW, self.fail)
        self.assertIsNone(killed_at)
        self.assertEqual(events[0], {"event": "unparsed", "text": "not json"})

    def test_check_exit_accepts_only_sigkill_at_the_crash_point(self) -> None:
        killed = WorkerRun("start", 11, -signal.SIGKILL, CrashPoint.AFTER_REQUEST_ROW.value, [], "")
        check_exit(killed, CrashPoint.AFTER_REQUEST_ROW)
        finished = WorkerRun("start", 12, 0, None, [], "")
        with self.assertRaisesRegex(TrialError, "did not stop at desk.after_request_row"):
            check_exit(finished, CrashPoint.AFTER_REQUEST_ROW)
        check_exit(finished, None)

    def test_check_exit_reports_the_last_error_line_of_a_failed_worker(self) -> None:
        failed = WorkerRun("deliver", 13, 1, None, [], "Traceback\nOperationalError: connection refused\n")
        with self.assertRaisesRegex(TrialError, "worker deliver exited 1: OperationalError: connection refused"):
            check_exit(failed, None)

    def test_the_result_of_a_worker_is_its_last_result_event(self) -> None:
        result = {"event": "result", "command": "inspect", "pending": []}
        run = WorkerRun("inspect", 14, 0, None, [{"event": "node", "node": "read_decision"}, result], "")
        self.assertEqual(run.result, result)
        self.assertEqual(run.summary()["result"], result)


class OfflineRunTest(unittest.TestCase):
    """The runner's trial logic end to end on test doubles: in-process workers, the fake store and probe.

    What LangGraph does here, it does on its in-memory checkpointer, a test double: these results describe the
    expected behaviour of langgraph 1.2.21, never how PostgreSQL behaves.
    """

    document: dict[str, Any]
    progress: Progress

    @classmethod
    def setUpClass(cls) -> None:
        context = offline_context(World())
        cls.progress = Progress()
        cls.document = gates.threshold_document({"run_schema": TEST_SCHEMA})
        with tempfile.TemporaryDirectory() as directory, contextlib.redirect_stderr(io.StringIO()):
            measure(context, cls.progress, cls.document, Path(directory) / "result.json")
        cls.document["status"] = "finished"
        conclude(cls.document, cls.progress)

    def gate(self, gate_id: str) -> dict[str, Any]:
        gates_by_id: dict[str, dict[str, Any]] = {gate["id"]: gate for gate in self.document["gates"]}
        return gates_by_id[gate_id]

    def test_the_whole_plan_on_test_doubles_passes_every_gate(self) -> None:
        """Checks: T-GATE-11, T-GATE-90"""
        self.assertEqual([gate["id"] for gate in self.document["gates"] if not gate["passed"]], [])
        self.assertEqual(self.document["verdict"], "pass")
        killed = [trial.kind for trial in self.progress.trials if trial.killed]
        self.assertEqual(sorted(set(killed)), sorted(BOUNDARIES))
        (behaviour,) = self.document["redelivery_behaviour"]
        self.assertEqual((behaviour["redeliveries"], behaviour["nodes_entered"]), (20, []))
        self.assertEqual(behaviour["checkpoint_row_kinds"], [RESUME_WRITE_KIND])

    def test_the_written_trials_carry_the_resume_form_and_the_checkpoint_of_each_redelivery(self) -> None:
        """Checks: T-GATE-11"""
        written = [trial["redelivery"] for trial in self.document["trials"] if trial["redelivery"] is not None]
        self.assertEqual(len(written), 20)
        for redelivery in written:
            self.assertEqual(redelivery["resume_form"], gates.PLAIN_RESUME)
            self.assertEqual(redelivery["checkpoint_addressed"], gates.LATEST_BY_NO_ID)
            self.assertIsNone(redelivery["checkpoint_id_sent"])
            self.assertIsInstance(redelivery["latest_checkpoint_before"], str)

    def test_each_redelivery_records_the_checkpoint_table_rows_before_and_after_it(self) -> None:
        """Checks: T-GATE-11"""
        redeliveries = [trial.redelivery for trial in self.progress.trials]
        self.assertEqual(len(redeliveries), 20)
        for redelivery in redeliveries:
            assert redelivery is not None
            self.assertEqual(set(redelivery.checkpoint_table_rows_before), set(CHECKPOINT_TABLE_NAMES))
            self.assertEqual(redelivery.checkpoint_table_rows_added(), ONE_PENDING_WRITE)
        (behaviour,) = self.document["redelivery_behaviour"]
        self.assertEqual(behaviour["checkpoint_table_rows_added"], ONE_PENDING_WRITE)
        # The write that gates.beyond_one_pending_write accepts is the one LangGraph stored.
        self.assertEqual(behaviour["checkpoint_row_kinds"], [gates.RESUME_WRITE_KIND])
        self.assertIs(behaviour["beyond_one_pending_write"], False)

    def test_each_redelivery_records_a_plain_value_sent_to_the_latest_checkpoint(self) -> None:
        """Checks: T-GATE-11"""
        for trial in self.progress.trials:
            redelivery = trial.redelivery
            assert redelivery is not None
            with self.subTest(trial=trial.index):
                self.assertEqual(
                    (redelivery.resume_form, redelivery.checkpoint_addressed), (PLAIN_RESUME, LATEST_BY_NO_ID)
                )
                self.assertIsNone(redelivery.checkpoint_id_sent)
                # The one pending write that LangGraph stored hangs on the checkpoint read as the latest before it.
                (change,) = redelivery.checkpoint_rows_changed
                self.assertTrue(change.endswith(f" checkpoint=/{redelivery.latest_checkpoint_before}"))
        recorded = self.gate(REDELIVERY_GATE)["recorded"]
        sent = {(row["resume_form"], row["checkpoint_addressed"]) for row in recorded["checkpoint_table_rows"]}
        self.assertEqual(sent, {(PLAIN_RESUME, LATEST_BY_NO_ID)})
        self.assertEqual(recorded["redeliveries_in_another_form"], [])
        self.assertEqual(recorded["redeliveries_not_at_latest_checkpoint"], [])
        (behaviour,) = self.document["redelivery_behaviour"]
        self.assertEqual((behaviour["resume_form"], behaviour["checkpoint_addressed"]), (PLAIN_RESUME, LATEST_BY_NO_ID))

    def test_beside_the_redelivery_gate_the_result_holds_the_table_rows_and_the_langgraph_version(self) -> None:
        """Checks: T-GATE-11"""
        rows_gate = self.gate("redelivered-resume-writes-no-seam-row")
        self.assertEqual(rows_gate["measured"]["max_checkpoints_added"], 0)
        recorded = rows_gate["recorded"]
        self.assertEqual(recorded["langgraph_version"], metadata.version("langgraph"))
        self.assertEqual(recorded["counted_tables"], list(SEAM_TABLE_NAMES))
        self.assertEqual(recorded["recorded_tables"], list(CHECKPOINT_TABLE_NAMES))
        self.assertEqual([row["trial"] for row in recorded["checkpoint_table_rows"]], list(range(1, 21)))
        for row in recorded["checkpoint_table_rows"]:
            self.assertEqual(row["after"]["checkpoint_writes"], row["before"]["checkpoint_writes"] + 1)
            self.assertEqual(row["after"]["checkpoints"], row["before"]["checkpoints"])
        self.assertEqual(recorded["redeliveries_beyond_one_pending_write"], [])

    def test_each_forged_resume_records_the_interrupt_ids_before_and_after_it(self) -> None:
        self.assertEqual(len(self.progress.forged), len(gates.FORGED_PLAN))
        for forged in self.progress.forged:
            with self.subTest(forged=forged.index):
                self.assertTrue(forged.waiting_before and forged.waiting_again)
                self.assertEqual((len(forged.interrupt_ids_before), len(forged.interrupt_ids_after)), (1, 1))
                # On the in-memory checkpointer, read_decision routes back and a new task raises a new interrupt.
                self.assertNotEqual(forged.interrupt_ids_before, forged.interrupt_ids_after)
                self.assertEqual(forged.interrupt_id, gates.NEW_INTERRUPT)
                self.assertEqual(forged.nodes_entered, ["await_decision", "read_decision", "await_decision"])
        forged_gate = self.gate("forged-resume-pays-nothing")
        self.assertEqual(forged_gate["measured"]["decided_or_paid"], 0)
        self.assertEqual(
            forged_gate["recorded"],
            {"interrupt_id_after_forged_resume": {"same": 0, "replaced": 6, "other": 0, "not_measured": 0}},
        )


class RedeliveryFormRunTest(unittest.TestCase):
    """runner.redeliver records the resume form it sent and the checkpoint it addressed, on test doubles.

    What LangGraph does here, it does on its in-memory checkpointer, a test double: these results show what item 7
    of planning/evidence/m1-record-corrections-20261121.md reads from the source of langgraph 1.2.21, never how
    PostgreSQL behaves.

    Checks: T-GATE-11
    """

    def setUp(self) -> None:
        self.world = World()
        self.context = offline_context(self.world)

    def finished_case(self) -> tuple[str, str, str, str]:
        """A case decided and resumed to its end.

        Returns its id and its request id and, from while it waited at its interrupt, the interrupt id and the id
        of the checkpoint it waited on.
        """
        desk, store = self.context.desk, self.world.store
        number = len(store.cases) + 1
        case_id = store.create_case(f"A2-FORM-{number:02d}", 400_000 + number)
        desk.start(case_id)
        request = store.request_for_case(case_id)
        (pending,) = desk.pending_interrupts(case_id)
        waiting_checkpoint = desk.checkpoint_ids(case_id)[0]
        submit_decision(store, NoCrash(), request.request_id, request.packet_hash)
        deliver_resumes(store, desk, NoCrash(), case_id)
        return case_id, request.request_id, str(pending["id"]), waiting_checkpoint

    def redeliver(
        self, case_id: str, resume_value: object, checkpoint_id: str | None
    ) -> tuple[RedeliveryRecord, dict[str, Any]]:
        """The redelivery record, and the block that the gate records beside it for a run of this one trial."""
        record = TrialRecord(1, DOUBLE_SUBMIT, case_id)
        record.redelivery = runner.redeliver(self.context, record, resume_value, checkpoint_id)
        recorded = {gate["id"]: gate for gate in gates.evaluate(Records([record]))}[REDELIVERY_GATE]["recorded"]
        return record.redelivery, recorded

    def ancestry(self, case_id: str) -> list[str]:
        """The checkpoint ids from the thread's latest checkpoint back to its first one, parent by parent."""
        graph = self.context.desk.graph
        snapshot = graph.get_state(thread_config(case_id))
        ids: list[str] = []
        while True:
            ids.append(str(snapshot.config["configurable"]["checkpoint_id"]))
            if snapshot.parent_config is None:
                return ids
            snapshot = graph.get_state(snapshot.parent_config)

    def test_a_plain_value_sent_by_the_latest_id_stores_one_pending_write_and_is_not_reported(self) -> None:
        case_id, request_id, _, _ = self.finished_case()
        latest = self.context.desk.checkpoint_ids(case_id)[0]
        redelivery, recorded = self.redeliver(case_id, request_id, latest)
        self.assertEqual((redelivery.resume_form, redelivery.checkpoint_addressed), (PLAIN_RESUME, LATEST_BY_ID))
        self.assertEqual((redelivery.checkpoint_id_sent, redelivery.latest_checkpoint_before), (latest, latest))
        self.assertEqual(redelivery.nodes_entered, [])
        self.assertEqual(redelivery.checkpoint_table_rows_added(), ONE_PENDING_WRITE)
        kinds = [gates.checkpoint_row_kind(change) for change in redelivery.checkpoint_rows_changed]
        self.assertEqual(kinds, [RESUME_WRITE_KIND])
        self.assertEqual(recorded["redeliveries_in_another_form"], [])
        self.assertEqual(recorded["redeliveries_not_at_latest_checkpoint"], [])

    def test_a_map_keyed_by_the_interrupt_id_stores_no_resume_write_and_is_reported_beside_the_gate(self) -> None:
        case_id, request_id, interrupt_id, _ = self.finished_case()
        redelivery, recorded = self.redeliver(case_id, {interrupt_id: request_id}, None)
        self.assertEqual((redelivery.resume_form, redelivery.checkpoint_addressed), (INTERRUPT_ID_MAP, LATEST_BY_NO_ID))
        self.assertEqual((redelivery.nodes_entered, redelivery.checkpoint_rows_changed), ([], []))
        self.assertEqual(redelivery.checkpoint_table_rows_added(), NOTHING_ADDED)
        self.assertEqual(recorded["redeliveries_in_another_form"], [1])
        self.assertEqual(recorded["redeliveries_not_at_latest_checkpoint"], [])
        self.assertEqual(recorded["checkpoint_table_rows"][0]["resume_form"], INTERRUPT_ID_MAP)

    def test_a_plain_value_sent_to_an_earlier_checkpoint_forks_the_thread_and_is_reported_beside_the_gate(
        self,
    ) -> None:
        case_id, request_id, _, waiting_checkpoint = self.finished_case()
        latest_before = self.context.desk.checkpoint_ids(case_id)[0]
        redelivery, recorded = self.redeliver(case_id, request_id, waiting_checkpoint)
        self.assertEqual((redelivery.resume_form, redelivery.checkpoint_addressed), (PLAIN_RESUME, EARLIER_CHECKPOINT))
        self.assertEqual(
            (redelivery.checkpoint_id_sent, redelivery.latest_checkpoint_before), (waiting_checkpoint, latest_before)
        )
        # LangGraph runs the nodes after that checkpoint again and saves new checkpoints on a branch that starts
        # there: the thread's new latest checkpoint descends from the waiting checkpoint, not from the old latest.
        self.assertEqual(redelivery.nodes_entered, [NODE_AWAIT, NODE_READ, NODE_FINALIZE])
        self.assertGreater(redelivery.checkpoint_table_rows_added()["checkpoints"], 0)
        ancestry = self.ancestry(case_id)
        self.assertNotEqual(ancestry[0], latest_before)
        self.assertIn(waiting_checkpoint, ancestry)
        self.assertNotIn(latest_before, ancestry)
        self.assertEqual(redelivery.seam_rows_written, 0)
        self.assertEqual(recorded["redeliveries_not_at_latest_checkpoint"], [1])
        self.assertEqual(recorded["redeliveries_in_another_form"], [])
        self.assertEqual(recorded["checkpoint_table_rows"][0]["checkpoint_addressed"], EARLIER_CHECKPOINT)


class TrialPlanTest(unittest.TestCase):
    """Checks: T-GATE-11"""

    def test_crash_plan_kills_one_step_at_each_boundary_at_a_distinct_point(self) -> None:
        self.assertEqual(tuple(CRASH_PLAN), BOUNDARIES)
        self.assertEqual({point for _, point in CRASH_PLAN.values()}, set(CrashPoint))
        self.assertEqual({step for step, _ in CRASH_PLAN.values()}, {"start", "decide", "deliver"})

    def test_reads_back_needs_exactly_the_payload_of_the_request_row(self) -> None:
        request = RequestRow("r1", "c1", 1, "h1", "pending")
        payload = {"request_id": "r1", "packet_hash": "h1"}
        self.assertTrue(reads_back([{"id": "i1", "value": payload}], request))
        self.assertFalse(reads_back([], request))
        self.assertFalse(reads_back([{"id": "i1", "value": {**payload, "amount_cents": 5}}], request))
        self.assertFalse(reads_back([{"id": "i1", "value": payload}, {"id": "i2", "value": payload}], request))

    def test_summarize_submissions_gives_times_after_the_earlier_start(self) -> None:
        first = TimedSubmission(GateResult("decided"), 5_000, 9_000)
        second = TimedSubmission(GateResult("refused", "not_pending"), 2_000, 12_000)
        self.assertEqual(
            summarize_submissions(first, second),
            [
                {"status": "decided", "reason": None, "started_us": 3, "finished_us": 7},
                {"status": "refused", "reason": "not_pending", "started_us": 0, "finished_us": 10},
            ],
        )


if __name__ == "__main__":
    unittest.main()
