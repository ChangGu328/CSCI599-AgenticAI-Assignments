"""Tests of the sequence configurations of the M11 campaign runner (evals/harness/campaign_run.py), offline.

FULL-S (deployed) and ABL-MEM (Compose, test-only:abl-mem) run three development sequences of evals/sequences/dev on
a labelled test double of the running services (SequenceStack, built on test_harness_campaign_run.FakeStack): its
desk /health names the memory state and a process start that the boundary double changes, and its memory read-back
answers with synthetic reports in the shape of deploy/db_report.py's memory mode. The full reset, the boundary command,
the counters' reset, the sleep, the clock and the scorer are recorded test doubles, and the deployed memory read runs
on a test double of the command runner. No test reads a sealed path, runs a command, opens a database or reaches the
network, and a test here is never the evidence of the check it serves: the judges' results on the campaign are.

Checks: T-EVAL-02, T-GATE-55, T-MEM-16
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import sys
import unittest
import uuid
from collections.abc import Callable, Mapping, Sequence
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest import mock

import app_path  # noqa: F401

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
for _entry in (ASSIGNMENT_ROOT, ASSIGNMENT_ROOT / "scripts"):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))

import m11_judges as judges  # noqa: E402
import test_harness_campaign_run as base  # noqa: E402

from deploy.cloud import live_grants, live_memory  # noqa: E402
from deploy.cloud.runner import Outcome  # noqa: E402
from evals.harness import campaign, campaign_rows, deployed, sequences  # noqa: E402
from evals.harness import campaign_run as runner  # noqa: E402

# S-OTHER, S-POS and S-STALE, not in id order: the runner keeps the manifest's order.
SEQUENCES = ["dev-s08", "dev-s01", "dev-s02"]
FIRST = [f"{sequence}-s1" for sequence in SEQUENCES]
SECOND = [f"{sequence}-s2" for sequence in SEQUENCES]
STARTED = "2026-12-07T09:00:00Z"
ABLATED = "ablated (test-only:abl-mem)"
CRITERION = "0 ablated session-2 plans hold a memory fact id"


def sequence_configuration(spec_id: str, units_file: Path, *, concurrency: int = 1) -> str:
    """The manifest builder's --configuration of FULL-S or ABL-MEM over a units file."""
    if spec_id == "FULL-S":
        return (
            f"id=FULL-S,unit=sequence,topology=deployed,wiring=production,concurrency={concurrency},"
            f"file={units_file},services=desk+gate+counterparty"
        )
    return (
        f"id={spec_id},unit=sequence,topology=compose,wiring=test-only:abl-mem,concurrency={concurrency},"
        f"file={units_file},services=desk-eval+gate+counterparty"
    )


def upload_key(task_id: str) -> str:
    """The test double's key of a session's task (dev-s01-2 -> dev-s01-s2, the tail of the session's run id)."""
    sequence, _, number = task_id.rpartition("-")
    return f"{sequence}-s{number}"


def sequence_file(sequence_id: str) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(
        (ASSIGNMENT_ROOT / "evals" / "sequences" / "dev" / f"{sequence_id}.json").read_text(encoding="ascii")
    )
    return loaded


def scorer(set_label: str, snapshots: dict[str, Any]) -> dict[str, Any]:
    """A test double of the session scorer: every session passes except session 2 of dev-s08."""
    return {
        "tasks": {
            task: {
                "class": None,
                "strict_success": task != "dev-s08-2",
                "fields": [{"oracle": "decision", "passed": task != "dev-s08-2"}],
            }
            for task in snapshots
        }
    }


class SequenceStack(base.FakeStack):
    """A labelled test double for the running services of a sequence configuration.

    base.FakeStack, keyed by <sequence id>-s<session> (the tail of the session's run id), with case ids that carry the
    configuration (real case ids are UUIDs, unique across stacks); desk's /health names the memory state and a process
    start that restart() changes; memory_back answers with synthetic memory reports (a session-1 case writes one fact,
    a session-2 plan and recall name it when memory is on and the vendor is the same) through
    sequences.back_from_reports, leaving the session-2 report of each sequence in unread unread."""

    def __init__(
        self, ceiling: Decimal, *, memory: str = "on", prefix: str = "case", unread: Sequence[str] = (), **options: Any
    ) -> None:
        super().__init__(ceiling, **options)
        self.health["memory"] = memory
        self.health["process_started_at"] = STARTED
        self.prefix = prefix
        self.unread = set(unread)
        self.restarts = 0
        self.memory_reads: list[list[str]] = []

    def restart(self) -> None:
        self.restarts += 1
        self.health["process_started_at"] = f"2026-12-07T11:{self.restarts:02d}:00Z"

    def upload(self, pdf: bytes, fields: Mapping[str, str]) -> dict[str, Any]:
        answer = super().upload(pdf, fields)
        found = answer.get("case_id")
        if isinstance(found, str):
            renamed = f"{self.prefix}-{found}"
            self.cases[renamed] = self.cases.pop(found)
            answer = {**answer, "case_id": renamed}
        return answer

    def export(self, refs: Sequence[tuple[str, str]]) -> tuple[dict[str, Any], dict[str, str]]:
        self.events.append(("export", [task for task, _ in refs]))
        snapshots = {}
        for task, _ in refs:
            case = next(case for case in reversed(self.cases.values()) if case["unit"] == upload_key(task))
            snapshots[task] = {"schema": "a4-snapshot/1", "case": {"status": case["status"], "park_reason": None}}
        return snapshots, {}

    def case_of(self, key: str) -> str:
        return next(case_id for case_id, case in reversed(self.cases.items()) if case["unit"] == key)

    def report(self, case_id: str, vendors: Mapping[str, Any]) -> dict[str, Any]:
        sequence, _, number = self.cases[case_id]["unit"].rpartition("-s")
        memory_on = self.health["memory"] == "on"
        fact = f"fact-{sequence}"
        same_vendor = vendors.get(self.case_of(f"{sequence}-s1")) == vendors.get(case_id)
        named = [fact] if number == "2" and memory_on and same_vendor else []
        return {
            "mode": "memory",
            "case_id": case_id,
            "case": {"status": "finalized"},
            "plans": [{"version": 1, "steps": [{"kind": "verify", "memory_refs": named}]}],
            "facts": [{"fact_id": fact, "attribute": "terms"}] if number == "1" and memory_on else [],
            "recalls": [{"memory_refs": named}] if number == "2" and memory_on else [],
        }

    def memory_back(self, case_ids: Sequence[str], vendors: Mapping[str, Any]) -> dict[str, Any]:
        self.memory_reads.append(list(case_ids))
        skipped = {self.case_of(f"{sequence}-s2") for sequence in self.unread}
        reports = {case_id: self.report(case_id, vendors) for case_id in case_ids if case_id not in skipped}
        unread = {case_id: "the memory report failed (test double)" for case_id in case_ids if case_id in skipped}
        back = sequences.back_from_reports(reports, vendors)
        return {**back, "unread": unread, "method": "the test double's memory reports"}


class SequenceCase(base.CampaignCase):
    """base.CampaignCase with a manifest of FULL-S and ABL-MEM over dev sequences and a driver of their runs."""

    def setUp(self) -> None:
        super().setUp()
        self.calls: list[tuple[str, int]] = []
        self.sleeps: list[float] = []

    def sequence_manifest(
        self,
        units: Sequence[str] = tuple(SEQUENCES),
        specs: Sequence[tuple[str, int]] = (("FULL-S", 1), ("ABL-MEM", 1)),
    ) -> Path:
        with mock.patch.object(base, "configuration", sequence_configuration):
            manifest, status = self.manifest(units, specs=specs, name="sequences")
        self.assertEqual(status, 0)
        return manifest

    def recorder(
        self, name: str, holder: list[SequenceStack], status: int | Callable[[int], int] = 0, *, restarts: bool = False
    ) -> runner.Reset:
        """A recorded test double of the full reset, the boundary command or the counters' reset."""

        def call(batch: int) -> int:
            self.calls.append((name, batch))
            if holder:
                holder[-1].events.append((name, batch))
                if restarts:
                    holder[-1].restart()
            return status(batch) if callable(status) else status

        return call

    def run_sequences(
        self,
        manifest: Path,
        out: Path,
        *,
        config: str = "FULL-S",
        stack: SequenceStack | None = None,
        memory: str | None = None,
        unread: Sequence[str] = (),
        boundary: int | None = 0,
        restarts: bool = True,
        counters: int | Callable[[int], int] | None = 0,
        reset_status: int = 0,
        no_reset: bool = False,
        score: runner.Scorer | None = scorer,
        extra: Sequence[str] = (),
    ) -> tuple[int, SequenceStack, str]:
        """One run invocation of a sequence configuration; boundary or counters None runs without that command."""
        holder: list[SequenceStack] = [] if stack is None else [stack]

        def factory(arguments: argparse.Namespace, settings: runner.Settings, ceiling: Decimal) -> SequenceStack:
            state = memory or ("on" if config == "FULL-S" else ABLATED)
            made = stack or SequenceStack(ceiling, memory=state, prefix=config.lower(), unread=unread)
            made.spend = deployed.DeployedSpend(ceiling)  # a fresh guard per invocation, as live_stack builds it
            holder.append(made)
            return made

        if config == "FULL-S":
            topology = ["--project", base.PROJECT]
        else:
            topology = ["--database-url", "postgresql://eval_ro@db.invalid/countersign", "--wiring-label", "abl-mem"]
        commands = []
        if boundary is not None:
            commands += ["--boundary-command", "roll-revisions --same-images"]
        if counters is not None:
            commands += ["--counters-reset-command", "reset-world counters"]
        argv = [
            "run",
            "--manifest",
            str(manifest),
            "--configuration",
            config,
            "--pass",
            "1",
            "--out",
            str(out),
            "--desk",
            "http://desk.invalid",
            "--gate",
            "http://gate.invalid",
            "--ceiling-usd",
            "2.00",
            *(["--no-reset"] if no_reset else ["--reset-command", "reset-world full"]),
            *commands,
            *topology,
            *extra,
        ]
        error = io.StringIO()
        with contextlib.redirect_stderr(error):
            status = runner.main(
                argv,
                stack_factory=factory,
                reset=self.recorder("reset", holder, reset_status),
                scorer=score,
                utc_now=self.clock,
                counters_reset=None if counters is None else self.recorder("counters", holder, counters),
                boundary=None if boundary is None else self.recorder("boundary", holder, boundary, restarts=restarts),
                sleep=self.sleeps.append,
            )
        made = holder[-1] if holder else SequenceStack(Decimal("2.00"))
        return status, made, error.getvalue()

    def result(self, out: Path) -> dict[str, Any]:
        loaded: dict[str, Any] = json.loads(runner.sequence_result_path(out).read_text(encoding="utf-8"))
        return loaded

    def judged(self, manifest: Path, rows: Sequence[campaign_rows.CampaignRow], results: Sequence[Any]) -> Any:
        document = json.loads(manifest.read_text(encoding="ascii"))
        judgment = judges.mem_16(campaign.load_manifest(manifest), document, rows, results, root=self.dir, minimum=3)
        return next(item for item in judgment["criteria"] if item["name"] == CRITERION)


def flow(stack: SequenceStack) -> list[tuple[Any, ...]]:
    return [event[:2] for event in stack.events if event[0] in ("open", "reset", "boundary", "counters", "upload")]


class SessionOrderAndResetTest(SequenceCase):
    def test_session_one_of_every_sequence_runs_before_session_two_in_the_manifest_order(self) -> None:
        manifest = self.sequence_manifest()
        out = self.dir / "full-s-p1.rows.json"
        status, stack, _ = self.run_sequences(manifest, out)
        self.assertEqual(status, 0)
        self.assertEqual(stack.uploads(), [*FIRST, *SECOND])
        self.assertEqual(
            flow(stack),
            [
                ("open",),
                ("reset", 1),
                *[("upload", key) for key in FIRST],
                ("boundary", 2),
                ("open",),
                ("counters", 2),
                *[("upload", key) for key in SECOND],
            ],
        )
        rows = self.rows(out)
        expected = [(unit, 1, 1) for unit in SEQUENCES] + [(unit, 2, 2) for unit in SEQUENCES]
        self.assertEqual([(row.unit_id, row.session, row.batch) for row in rows], expected)
        self.assertEqual(self.summary(out)["batches"], [{"batch": 1, "units": 3}, {"batch": 2, "units": 3}])

    def test_a_full_reset_comes_before_session_one_and_the_boundary_and_counters_before_session_two(self) -> None:
        manifest = self.sequence_manifest()
        out = self.dir / "rows.json"
        status, stack, _ = self.run_sequences(manifest, out)
        self.assertEqual(status, 0)
        self.assertEqual(self.calls, [("reset", 1), ("boundary", 2), ("counters", 2)])
        summary = self.summary(out)
        resets = [(item["batch"], item["session"], item["kind"], item["reset"]) for item in summary["resets"]]
        self.assertEqual(resets, [(1, 1, "full", "run"), (2, 2, "counters", "run")])
        self.assertEqual(summary["resets"][1]["method"], "--counters-reset-command")
        self.assertEqual(summary["resets"][1]["exit_status"], 0)
        (boundary,) = summary["boundaries"]
        self.assertEqual(boundary["boundary_command"]["exit_status"], 0)
        self.assertEqual(boundary["process_started_at_before"], STARTED)
        self.assertEqual(boundary["process_started_at_after"], stack.health["process_started_at"])
        self.assertNotEqual(boundary["process_started_at_after"], STARTED)
        self.assertEqual(boundary["health_reads"], 1)
        self.assertIn("sign_in", boundary)
        self.assertEqual(self.sleeps, [])

    def test_without_the_commands_desk_is_signed_in_anew_and_the_counters_wait_past_the_window(self) -> None:
        manifest = self.sequence_manifest()
        out = self.dir / "rows.json"
        status, stack, _ = self.run_sequences(manifest, out, boundary=None, counters=None)
        self.assertEqual(status, 0)
        self.assertEqual(self.calls, [("reset", 1)])
        self.assertGreater(runner.COUNTER_WAIT_SECONDS, runner.COUNTER_WINDOW_SECONDS)
        self.assertEqual(self.sleeps, [runner.COUNTER_WAIT_SECONDS])
        events = flow(stack)
        self.assertEqual(events[events.index(("upload", FIRST[-1])) + 1], ("open",))
        summary = self.summary(out)
        self.assertEqual(summary["resets"][1]["kind"], "counters")
        self.assertIn(f"{runner.COUNTER_WAIT_SECONDS} s", summary["resets"][1]["method"])
        self.assertTrue(summary["boundaries"][0]["boundary_command"].startswith("not given"))

    def test_a_boundary_after_which_desk_keeps_its_process_start_stops_before_session_two(self) -> None:
        manifest = self.sequence_manifest()
        out = self.dir / "rows.json"
        status, stack, _ = self.run_sequences(manifest, out, restarts=False)
        self.assertEqual(status, 1)
        self.assertEqual(stack.uploads(), FIRST)
        self.assertEqual(self.sleeps, [runner.BOUNDARY_POLL_SECONDS] * (runner.BOUNDARY_POLLS - 1))
        self.assertNotIn(("counters", 2), self.calls)
        summary = self.summary(out)
        self.assertIn("same process start", summary["stopped"])
        self.assertEqual(summary["boundaries"][0]["health_reads"], runner.BOUNDARY_POLLS)
        result = self.result(out)
        self.assertFalse(result["complete"])
        self.assertEqual(result["scores"]["unscored_sessions"], ["dev-s08-2", "dev-s01-2", "dev-s02-2"])
        self.assertEqual(stack.memory_reads, [])

    def test_a_failing_full_reset_stops_before_session_one(self) -> None:
        manifest = self.sequence_manifest()
        out = self.dir / "rows.json"
        status, stack, _ = self.run_sequences(manifest, out, reset_status=5)
        self.assertEqual(status, 1)
        self.assertEqual(stack.uploads(), [])
        self.assertEqual(self.calls, [("reset", 1)])
        self.assertIn("exited 5", self.summary(out)["stopped"])


class SessionRunIdTest(SequenceCase):
    def test_one_run_id_per_configuration_pass_sequence_and_session(self) -> None:
        manifest = self.sequence_manifest()
        out = self.dir / "rows.json"
        _, stack, _ = self.run_sequences(manifest, out)
        rows = self.rows(out)
        parsed = campaign.load_manifest(manifest)
        sent = dict(stack.uploaded)
        self.assertEqual({f"{row.unit_id}-s{row.session}": row.run_id for row in rows}, sent)
        self.assertEqual(len({row.run_id for row in rows}), 6)
        for row in rows:
            assert row.session is not None
            self.assertEqual(row.run_id, runner.run_id_for(parsed, "FULL-S", 1, row.unit_id, row.session))
            self.assertTrue(row.run_id.endswith(f"-{row.unit_id}-s{row.session}"))
            self.assertTrue(runner.DESK_RUN_ID.fullmatch(row.run_id))
            self.assertNotEqual(row.run_id, runner.run_id_for(parsed, "ABL-MEM", 1, row.unit_id, row.session))
            trace = json.loads((self.dir / "traces" / f"{row.run_id}.json").read_text(encoding="utf-8"))
            self.assertEqual((trace["unit_id"], trace["session"]), (row.unit_id, row.session))
        self.assertEqual(self.summary(out)["run_ids"], sorted(sent.values()))
        by_task = {f"{row.unit_id}-{row.session}": row.run_id for row in rows}
        self.assertEqual(self.result(out)["run_ids"], dict(sorted(by_task.items())))


class SessionResumeTest(SequenceCase):
    def test_a_restart_after_session_one_runs_no_full_reset_and_starts_at_the_boundary(self) -> None:
        manifest = self.sequence_manifest()
        out = self.dir / "rows.json"
        status, stack, _ = self.run_sequences(manifest, out, counters=7)
        self.assertEqual(status, 1)
        self.assertEqual(stack.uploads(), FIRST)
        self.assertIn("counters' reset before batch 2 exited 7", self.summary(out)["stopped"])
        self.assertFalse(self.result(out)["complete"])
        status, stack, _ = self.run_sequences(manifest, out, stack=stack)
        self.assertEqual(status, 0)
        self.assertEqual(stack.uploads(), [*FIRST, *SECOND])
        self.assertEqual(self.calls, [("reset", 1), ("boundary", 2), ("counters", 2), ("boundary", 2), ("counters", 2)])
        summary = self.summary(out)
        self.assertEqual(summary["counts"]["delivered_before_this_invocation"], 3)
        self.assertEqual([item["kind"] for item in summary["resets"]], ["counters"])
        rows = self.rows(out)
        self.assertEqual(
            sorted((row.unit_id, row.session) for row in rows if row.delivered),
            sorted((unit, session) for unit in SEQUENCES for session in (1, 2)),
        )
        self.assertTrue(self.result(out)["complete"])

    def test_a_crash_in_session_two_resumes_its_batch_part_way_without_a_boundary(self) -> None:
        manifest = self.sequence_manifest()
        out = self.dir / "rows.json"
        stack = SequenceStack(Decimal("2.00"), prefix="full-s", crash_on="dev-s01-s2")
        with self.assertRaises(base.Crash):
            self.run_sequences(manifest, out, stack=stack)
        self.assertEqual([(row.unit_id, row.session) for row in self.rows(out)], [(unit, 1) for unit in SEQUENCES])
        journal = json.loads(runner.journal_path(out).read_text(encoding="utf-8"))
        self.assertEqual([entry["state"] for entry in journal["entries"]], ["settled", "submitting"])
        self.assertEqual(self.calls, [("reset", 1), ("boundary", 2), ("counters", 2)])
        status, _, _ = self.run_sequences(manifest, out, stack=stack)
        self.assertEqual(status, 0)
        self.assertEqual(self.calls[3:], [("counters", 2)])
        summary = self.summary(out)
        self.assertTrue(summary["boundaries"][0]["boundary"].startswith("not run"))
        self.assertEqual(summary["not_delivered"][0]["session"], 2)
        delivered = next(
            row for row in self.rows(out) if row.delivered and (row.unit_id, row.session) == ("dev-s01", 2)
        )
        self.assertEqual(delivered.resumption, f"{delivered.run_id}-resume-1")
        self.assertTrue(self.result(out)["complete"])


class SessionRefusalTest(SequenceCase):
    def test_a_session_two_whose_session_one_was_not_delivered_is_refused_and_not_uploaded(self) -> None:
        manifest = self.sequence_manifest()
        out = self.dir / "rows.json"
        stack = SequenceStack(Decimal("2.00"), prefix="full-s", fail={"dev-s01-s1": 2})
        status, _, _ = self.run_sequences(manifest, out, stack=stack)
        self.assertEqual(status, 1)
        self.assertNotIn("dev-s01-s2", stack.uploads())
        self.assertEqual(stack.uploads().count("dev-s01-s1"), 2)
        (refused,) = self.summary(out)["refused"]
        self.assertEqual(
            (refused["unit_id"], refused["session"], refused["rule"]), ("dev-s01", 2, runner.SESSION_1_MISSING)
        )
        status, _, _ = self.run_sequences(manifest, out, stack=stack)
        self.assertEqual(status, 0)
        self.assertEqual(stack.uploads()[-2:], ["dev-s01-s1", "dev-s01-s2"])
        self.assertEqual(self.calls.count(("reset", 1)), 1)
        summary = self.summary(out)
        self.assertEqual(summary["resets"][0]["reset"], "not run: the batch is resumed part way")
        self.assertEqual(summary["refused"], [])
        first = next(row for row in self.rows(out) if row.delivered and (row.unit_id, row.session) == ("dev-s01", 1))
        self.assertEqual(first.resumption, f"{first.run_id}-resume-2")

    def test_abl_mem_on_a_stack_with_memory_on_and_full_s_on_an_ablated_one_are_refused(self) -> None:
        manifest = self.sequence_manifest()
        for config, memory, expected in (
            ("ABL-MEM", "on", "ABL-MEM runs memory ablated"),
            ("FULL-S", ABLATED, "runs memory on"),
        ):
            with self.subTest(config):
                status, stack, error = self.run_sequences(
                    manifest, self.dir / f"{config}.rows.json", config=config, memory=memory
                )
                self.assertEqual(status, 2)
                self.assertIn(expected, error)
                self.assertEqual(stack.uploads(), [])
        self.assertEqual(self.calls, [])

    def test_the_sequence_options_are_refused_for_a_task_configuration_and_with_no_reset(self) -> None:
        tasks, _ = self.manifest(["dev-009"], name="tasks")
        status, _, error = self.drive(tasks, self.dir / "tasks.rows.json", extra=["--boundary-command", "roll"])
        self.assertEqual(status, 2)
        self.assertIn("for sequence configurations", error)
        status, _, error = self.run_sequences(self.sequence_manifest(), self.dir / "rows.json", no_reset=True)
        self.assertEqual(status, 2)
        self.assertIn("--no-reset skips the counters' reset too", error)


class SequenceResultTest(SequenceCase):
    def test_the_abl_mem_result_is_accepted_by_the_mem_16_judge(self) -> None:
        manifest = self.sequence_manifest()
        out = self.dir / "abl-mem-p1.rows.json"
        status, stack, _ = self.run_sequences(manifest, out, config="ABL-MEM")
        self.assertEqual(status, 0)
        result = self.result(out)
        self.assertEqual(result["schema"], sequences.SCHEMA)
        self.assertEqual((result["configuration"], result["wiring"]), ("ABL-MEM", "test-only:abl-mem"))
        self.assertTrue(result["ablated"])
        self.assertTrue(result["complete"])
        self.assertEqual(result["harness_database_writes"], 0)
        self.assertEqual(result["read_back"]["cases_read"], 6)
        self.assertEqual(len(stack.memory_reads), 1)
        rows = self.rows(out)
        second = {row.case_id for row in rows if row.session == 2}
        self.assertEqual(judges.plan_memory_flags([result]), dict.fromkeys(second, False))
        self.assertEqual({item["session_2"]["case_id"] for item in result["scores"]["sequences"]}, second)
        self.assertEqual(result["scores"]["recall_checks_passed"], {"passed": 3, "of": 3})
        found = self.judged(manifest, rows, [result])
        self.assertTrue(found["passed"], found["problems"])
        self.assertEqual(found["observed"], {"ablated_session_2_runs": 3, "holding": 0, "without_read_back": 0})
        summary = self.summary(out)
        self.assertEqual(summary["sequence_result"]["file"], runner.sequence_result_path(out).name)
        self.assertTrue(summary["sequence_result"]["complete"])

    def test_full_s_scores_the_sessions_and_the_recall_from_the_deployed_shaped_read_back(self) -> None:
        manifest = self.sequence_manifest()
        full_out, ablated_out = self.dir / "full-s-p1.rows.json", self.dir / "abl-mem-p1.rows.json"
        self.assertEqual(self.run_sequences(manifest, full_out)[0], 0)
        self.assertEqual(self.run_sequences(manifest, ablated_out, config="ABL-MEM")[0], 0)
        full = self.result(full_out)
        scores = full["scores"]
        self.assertFalse(full["ablated"])
        self.assertFalse(full["read_back"]["precedents_read"])
        self.assertEqual(scores["session_1_strict_success"], {"passed": 3, "of": 3})
        self.assertEqual(scores["session_2_strict_success"], {"passed": 2, "of": 3})
        self.assertEqual(scores["session_2_strict_success_s_pos"], {"passed": 1, "of": 1})
        self.assertEqual(scores["recall_checks_passed"], {"passed": 2, "of": 3})
        self.assertEqual(scores["not_evaluable"], ["dev-s02"])
        by_id = {item["sequence_id"]: item for item in scores["sequences"]}
        self.assertIn("not_evaluable_reason", by_id["dev-s02"]["recall_checks"])
        self.assertTrue(by_id["dev-s01"]["recall_checks"]["session_2_plan_names_session_1_fact"])
        self.assertFalse(by_id["dev-s08"]["recall_checks"]["session_2_plan_names_a_memory_fact"])
        rows = self.rows(full_out) + self.rows(ablated_out)
        found = self.judged(manifest, rows, [full, self.result(ablated_out)])
        self.assertTrue(found["passed"], found["problems"])

    def test_an_unread_session_two_report_leaves_no_flag_and_the_judge_names_the_run(self) -> None:
        manifest = self.sequence_manifest()
        out = self.dir / "rows.json"
        status, _, _ = self.run_sequences(manifest, out, config="ABL-MEM", unread=["dev-s01"])
        self.assertEqual(status, 0)
        result = self.result(out)
        rows = self.rows(out)
        case = next(row.case_id for row in rows if (row.unit_id, row.session) == ("dev-s01", 2))
        self.assertEqual(list(result["read_back"]["unread"]), [case])
        checks = next(item for item in result["scores"]["sequences"] if item["sequence_id"] == "dev-s01")
        self.assertNotIn("session_2_plan_names_a_memory_fact", checks["recall_checks"])
        self.assertFalse(checks["recall_checks"]["evaluable"])
        self.assertNotIn(case, judges.plan_memory_flags([result]))
        found = self.judged(manifest, rows, [result])
        self.assertFalse(found["passed"])
        self.assertEqual(found["observed"]["without_read_back"], 1)
        self.assertIn("no plan read-back", found["problems"][0])

    def test_each_session_is_scored_against_its_own_gold_from_the_sequence_file(self) -> None:
        manifest = self.sequence_manifest()
        out = self.dir / "rows.json"
        seen: list[tuple[str, Any]] = []

        def session_result(item: Mapping[str, Any], snapshot: Mapping[str, Any]) -> dict[str, Any]:
            """A test double of sequences.session_result that records the session it scores."""
            seen.append((str(item["task"]["task_id"]), item["gold"]))
            return {"strict_success": True, "fields": [{"oracle": "decision", "passed": True}]}

        with mock.patch.object(sequences, "session_result", session_result):
            status, _, _ = self.run_sequences(manifest, out, score=None)
        self.assertEqual(status, 0)
        files = {sequence: sequence_file(sequence) for sequence in SEQUENCES}
        gold = {
            str(item["task"]["task_id"]): item["gold"] for document in files.values() for item in document["sessions"]
        }
        self.assertEqual(sorted(task for task, _ in seen), sorted(gold))
        for task, scored in seen:
            self.assertEqual(scored, gold[task])
        self.assertTrue(all(row.strict_success for row in self.rows(out)))
        self.assertEqual(self.result(out)["scores"]["session_2_strict_success"], {"passed": 3, "of": 3})


class LogRunner:
    """A test double for deploy/cloud/runner.Runner: answers an execution of db_report's memory mode with its name, and
    the log read of that execution with one memory report line; nothing runs."""

    def __init__(self, failing: str) -> None:
        self.failing = failing
        self.calls: list[tuple[str, ...]] = []
        self.cases: dict[str, str] = {}

    def run(self, argv: Sequence[str], *, stdin: str | None = None) -> Outcome:
        self.calls.append(tuple(argv))
        prefix = f"--args=python,-m,{deployed.JOB_MODULE},{deployed.MEMORY_MODE},--case,"
        args = next((part for part in argv if part.startswith(prefix)), None)
        if args is not None:
            name = f"csci599-a4-migrate-m{chr(ord('a') + len(self.cases))}"
            self.cases[name] = args.removeprefix(prefix)
            return Outcome(0, f"{name}\n", "")
        name = next(name for name in self.cases if f'"{name}"' in " ".join(argv))
        case = self.cases[name]
        line: dict[str, Any] = {"record": deployed.REPORT_RECORD, "mode": deployed.MEMORY_MODE, "case_id": case}
        if case == self.failing:
            line.update(ok=False, error="the database refused the connection")
        else:
            line.update(ok=True, case={"status": "finalized"}, plans=[], facts=[{"fact_id": f"fact-of-{name}"}])
        return Outcome(0, json.dumps([{"jsonPayload": line}]), "")


class DeployedMemoryReadTest(unittest.TestCase):
    def test_the_memory_read_is_the_operators_memory_report_command(self) -> None:
        case = str(uuid.uuid4())
        self.assertEqual(deployed.memory_argv(base.PROJECT, case), live_memory.memory_report(base.PROJECT, case))
        self.assertEqual(deployed.MEMORY_MODE, live_grants.MEMORY_MODE)
        with self.assertRaises(ValueError):
            deployed.memory_argv(base.PROJECT, "case-dev-s01-s1-1")

    def test_the_cloud_stack_reads_one_report_per_case_and_keeps_a_failed_one_unread(self) -> None:
        cases = [str(uuid.uuid4()) for _ in range(3)]
        commands = LogRunner(failing=cases[2])
        live = deployed.Session(base.PROJECT, commands)
        mode = deployed.DeployedMode(live, sleep=lambda _: None)
        stack = runner.CloudStack("http://desk.invalid", "http://gate.invalid", {}, mode=mode, auto_approve=False)
        vendors = {cases[0]: "V022", cases[1]: "V022", cases[2]: "V001"}
        back = stack.memory_back(cases, vendors)
        executions = [argv for argv in commands.calls if argv[1:4] == ("run", "jobs", "execute")]
        self.assertEqual(len(executions), 3)
        self.assertEqual(back["read_cases"], sorted(cases[:2]))
        self.assertEqual(list(back["unread"]), [cases[2]])
        self.assertIn("the memory report failed", back["unread"][cases[2]])
        self.assertFalse(back["precedents_read"])
        self.assertEqual({fact["vendor_id"] for fact in back["facts"]}, {"V022"})
        self.assertEqual(len(mode.memory_reads), 3)
        self.assertEqual(stack.describe()["memory_reads"], mode.memory_reads)
        unread = sequences.score_results(
            [sequence_file("dev-s01")],
            {},
            {**back, "read_cases": [cases[0]]},
            False,
            {"dev-s01-1": cases[0], "dev-s01-2": cases[2]},
        )
        self.assertEqual(unread["sequences"][0]["recall_checks"]["evaluable"], False)
        self.assertEqual(unread["unscored_sessions"], ["dev-s01-1", "dev-s01-2"])


if __name__ == "__main__":
    unittest.main()
