"""Tests of the M11 campaign runner (evals/harness/campaign_run.py), offline.

The running services are a labelled test double (FakeStack): its cases settle after a set number of rounds, its
uploads can fail or crash, and its export, usage and trace reads answer with synthetic values. The reset is a recorded
function, the clock a counter, and the scorer a stub. Every manifest is a rerun manifest of the development set (or a
campaign manifest held in memory with the development set's label), built from evals/meta/dev/batches.json; no test
reads a sealed path, runs a command, opens a database or reaches the network. Event ids are assembled at run time.

Checks: T-EVAL-02, T-GATE-55
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import hashlib
import io
import itertools
import json
import re
import sys
import tempfile
import unittest
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest import mock

import app_path  # noqa: F401

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))

from evals.harness import campaign, campaign_rows, deployed  # noqa: E402
from evals.harness import campaign_run as runner  # noqa: E402
from evals.harness import run as harness  # noqa: E402

EVENT = "20261205T" + "0" * 12 + "Z-change-abcdef0123"
PLAN_EVENT = "20261206T" + "1" * 6 + "0" * 6 + "Z-decision-abcdef4567"
DESK = ("desk", "sha256:" + "a1" * 32)
DESK_EVAL = ("desk-eval", "sha256:" + "d4" * 32)
GATE = ("gate", "sha256:" + "b2" * 32)
VENDOR = ("counterparty", "sha256:" + "c3" * 32)
BATCH_1 = ["dev-030", "dev-080", "dev-115", "dev-041", "dev-063"]
BATCH_2 = ["dev-075", "dev-009"]
PROJECT = "csci599-a4-fixture"


class Crash(BaseException):
    """The harness process dies (a test double of a crash)."""


def unit_of(run_id: str) -> str:
    found = re.search(r"-p[0-9]+-(.+)\Z", run_id)
    assert found is not None
    return found.group(1)


class FakeStack:
    """A labelled test double for the running services of one topology."""

    def __init__(
        self,
        ceiling: Decimal,
        *,
        topology: str = "deployed",
        settle: dict[str, int] | None = None,
        fail: dict[str, int] | None = None,
        stored_without_answer: Sequence[str] = (),
        crash_on: str | None = None,
        cost_per_case: Decimal = Decimal("0.01"),
        primary: str = "synthetic-primary-model",
    ) -> None:
        self.topology = topology
        self.spend = deployed.DeployedSpend(ceiling)
        self.health: dict[str, Any] = {
            "build_id": "build-fixture",
            "revision": "csci599-a4-desk-fixture-1",
            "planning_provider": {"routes": {"primary": {"model": primary}}},
        }
        self.usage_basis = {"basis": "test double"}
        self.settle = settle or {}
        self.fail = dict(fail or {})
        self.stored_without_answer = set(stored_without_answer)
        self.crash_on = crash_on
        self.cost_per_case = cost_per_case
        self.events: list[tuple[Any, ...]] = []
        self.cases: dict[str, dict[str, Any]] = {}
        self.uploaded: list[tuple[str, str]] = []

    def open(self) -> None:
        self.events.append(("open",))

    def mark_start(self) -> None:
        self.spend.since = "2026-12-07T10:00:00Z"

    def open_count(self) -> int:
        return sum(1 for case in self.cases.values() if case["status"] not in deployed.END_STATUSES)

    def upload(self, pdf: bytes, fields: Mapping[str, str]) -> dict[str, Any]:
        unit = unit_of(fields["run_id"])
        self.uploaded.append((unit, fields["run_id"]))
        self.events.append(("upload", unit, self.open_count()))
        if self.crash_on == unit:
            self.crash_on = None
            raise Crash
        stored = unit in self.stored_without_answer
        if self.fail.get(unit) and not stored:
            self.fail[unit] -= 1
            return {"http_status": 503}
        case_id = f"case-{unit}-{len(self.uploaded)}"
        left = self.settle.get(unit, 1)
        self.cases[case_id] = {"unit": unit, "left": left, "status": "finalized" if left == 0 else "waiting_approval"}
        if stored:
            self.stored_without_answer.discard(unit)
            return {"http_status": 503, "error": "ReadTimeout"}
        return {"case_id": case_id, "http_status": 201, "status": self.cases[case_id]["status"]}

    def statuses(self) -> dict[str, str]:
        return {case_id: case["status"] for case_id, case in self.cases.items()}

    def decide(self) -> list[dict[str, Any]]:
        self.events.append(("decide",))
        return []

    def tick(self) -> None:
        self.events.append(("tick",))
        for case in self.cases.values():
            if case["status"] not in deployed.END_STATUSES:
                case["left"] -= 1
                if case["left"] <= 0:
                    case["status"] = "finalized"

    def trace(self, case_id: str) -> tuple[int, Any]:
        return 200, {"columns": {"Verification": [{"plan_version": 1, "step_index": 0}]}, "labels": []}

    def export(self, refs: Sequence[tuple[str, str]]) -> tuple[dict[str, Any], dict[str, str]]:
        self.events.append(("export", [task for task, _ in refs]))
        snapshots = {}
        for task, _ in refs:
            case = next(case for case in reversed(self.cases.values()) if case["unit"] == task)
            snapshots[task] = {"schema": "a4-snapshot/1", "case": {"status": case["status"], "park_reason": None}}
        return snapshots, {}

    def usage(self, runs: Sequence[tuple[str, str]], uploaded: int) -> dict[str, runner.CaseUsage]:
        self.events.append(("usage", [unit_of(run) for run, _ in runs]))
        spent = self.cost_per_case * uploaded
        window = {"model_calls": uploaded, "input_tokens": 0, "output_tokens": 0, "unpriced_calls": 0}
        reading = deployed.UsageReading(
            run_spent_usd=spent, since=self.spend.since, window={**window, "cost_usd": spent}
        )
        self.spend.observe(reading, uploaded)
        usage = campaign_rows.Usage(3, 1, 1000, 200, str(self.cost_per_case))
        return {case: runner.CaseUsage(usage, fallback=False) for _, case in runs}

    def prepare(self, value: Any) -> Any:
        return value

    def leaks(self, text: str) -> list[str]:
        return []

    def describe(self) -> dict[str, Any]:
        return {"topology": "test double"}

    def uploads(self) -> list[str]:
        return [unit for unit, _ in self.uploaded]


def scorer(set_label: str, snapshots: dict[str, Any]) -> dict[str, Any]:
    return {
        "tasks": {
            task: {
                "class": "C01",
                "strict_success": task != "dev-080",
                "fields": [{"oracle": "decision", "passed": task != "dev-080"}],
            }
            for task in snapshots
        }
    }


class Clock:
    def __init__(self) -> None:
        self.moment = datetime.datetime(2026, 12, 7, 10, 0, 0, tzinfo=datetime.UTC)

    def __call__(self) -> datetime.datetime:
        self.moment += datetime.timedelta(seconds=1)
        return self.moment


def configuration(spec_id: str, units_file: Path, *, concurrency: int = 1) -> str:
    if spec_id in ("FULL-T", "ABL-HITL"):
        wiring = "production" if spec_id == "FULL-T" else "test-only:auto-approve"
        return (
            f"id={spec_id},topology=deployed,wiring={wiring},concurrency={concurrency},file={units_file},"
            "services=desk+gate+counterparty"
        )
    return (
        f"id={spec_id},topology=compose,wiring=test-only:{spec_id.lower()},concurrency={concurrency},"
        f"file={units_file},services=desk-eval+gate+counterparty"
    )


class CampaignCase(unittest.TestCase):
    """A temporary directory with a rerun manifest of the development set, and a helper that runs the runner."""

    def setUp(self) -> None:
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.dir = Path(self.scratch.name)
        self.images = self.dir / "images.json"
        self.images.write_text(
            json.dumps([{"service": service, "digest": digest} for service, digest in (DESK, DESK_EVAL, GATE, VENDOR)]),
            encoding="ascii",
        )
        self.clock = Clock()
        self.resets: list[int] = []
        self.stacks: list[FakeStack] = []

    def manifest(
        self, units: Sequence[str], *, specs: Sequence[tuple[str, int]] = (("FULL-T", 1),), name: str = "manifest"
    ) -> tuple[Path, int]:
        units_file = self.dir / f"{name}-units.json"
        units_file.write_text(json.dumps(list(units)), encoding="ascii")
        out = self.dir / f"{name}.json"
        argv = [
            "manifest",
            "--out",
            str(out),
            "--campaign-id",
            "syn-rerun",
            "--kind",
            "rerun",
            "--set-label",
            "dev",
            "--rc-tag",
            "syn-rc-4",
            "--rc-commit",
            "e5" * 20,
            "--images",
            str(self.images),
            "--primary-model",
            "synthetic-primary-model",
            "--fallback-model",
            "synthetic-fallback-model",
            "--seal-event",
            EVENT,
            "--set-sha256",
            "f6" * 32,
            "--analysis-plan",
            "planning/decisions/0181-the-analysis-plan-of-the-result-of-record.md",
            "--analysis-plan-event",
            f"planning/events/{PLAN_EVENT}.json",
            "--harness-commit",
            "29" * 20,
            "--rerun-decision",
            "ADR 0999",
            "--rerun-seed",
            "syn-seed-1",
            "--rerun-size",
            "120",
        ]
        for spec_id, concurrency in specs:
            argv += ["--configuration", configuration(spec_id, units_file, concurrency=concurrency)]
        with contextlib.redirect_stderr(io.StringIO()):
            status = runner.main(argv)
        return out, status

    def reset(self, stack_holder: list[FakeStack], status: int | Callable[[int], int] = 0) -> Callable[[int], int]:
        def reset(batch: int) -> int:
            self.resets.append(batch)
            if stack_holder:
                stack_holder[-1].events.append(("reset", batch))
            return status(batch) if callable(status) else status

        return reset

    def drive(
        self,
        manifest: Path,
        out: Path,
        *,
        config: str = "FULL-T",
        extra: Sequence[str] = (),
        stack: FakeStack | None = None,
        stack_options: dict[str, Any] | None = None,
        reset_status: int | Callable[[int], int] = 0,
        no_reset: bool = False,
    ) -> tuple[int, FakeStack | None, str]:
        holder: list[FakeStack] = []
        built: list[runner.Settings] = []

        def factory(arguments: argparse.Namespace, settings: runner.Settings, ceiling: Decimal) -> FakeStack:
            built.append(settings)
            made = stack or FakeStack(ceiling, **(stack_options or {}))
            made.spend = deployed.DeployedSpend(ceiling)  # a fresh guard per invocation, as live_stack builds it
            holder.append(made)
            self.stacks.append(made)
            return made

        topology = ["--project", PROJECT] if config in ("FULL-T", "ABL-HITL") else []
        if config not in ("FULL-T", "ABL-HITL"):
            topology = ["--database-url", "postgresql://eval_ro@db.invalid/countersign"]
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
            *(["--no-reset"] if no_reset else ["--reset-command", "reset-world --batch {batch}"]),
            *topology,
            *extra,
        ]
        if stack is not None:
            holder.append(stack)
        error = io.StringIO()
        with contextlib.redirect_stderr(error):
            status = runner.main(
                argv,
                stack_factory=factory,
                reset=None if no_reset else self.reset(holder, reset_status),
                scorer=scorer,
                utc_now=self.clock,
            )
        self.built = built
        return status, holder[-1] if holder else None, error.getvalue()

    def rows(self, out: Path) -> list[campaign_rows.CampaignRow]:
        return campaign_rows.load_rows(out)

    def summary(self, out: Path) -> dict[str, Any]:
        loaded: dict[str, Any] = json.loads(runner.summary_path(out).read_text(encoding="utf-8"))
        return loaded


class ManifestTest(CampaignCase):
    def test_the_builder_writes_a_sound_manifest_from_the_development_batch_plan(self) -> None:
        manifest, status = self.manifest(["dev-009", "dev-080"], specs=(("FULL-T", 1), ("BASE", 2), ("ABL-HITL", 1)))
        self.assertEqual(status, 0)
        document = json.loads(manifest.read_text(encoding="ascii"))
        self.assertEqual(campaign.manifest_problems(document), [])
        data = (ASSIGNMENT_ROOT / "evals/meta/dev/batches.json").read_bytes()
        self.assertEqual(document["batch_plan_sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(document["order_sha256"], runner.parse_batch_plan(data).order_sha256)
        self.assertEqual(document["analysis_plan"], {"decision": "ADR 0181", "event": PLAN_EVENT})
        self.assertEqual(document["controller_rule"], runner.CONTROLLER_RULE_ID)
        by_id = {item["id"]: item for item in document["configurations"]}
        self.assertEqual([image["service"] for image in by_id["BASE"]["images"]], ["desk-eval", "gate", "counterparty"])
        self.assertEqual(by_id["BASE"]["topology"], "compose")
        self.assertEqual(by_id["ABL-HITL"]["wiring"], runner.AUTO_APPROVE_WIRING)

    def test_unit_selectors_read_the_meta_files_in_batch_plan_order(self) -> None:
        plan = runner.parse_batch_plan((ASSIGNMENT_ROOT / "evals/meta/dev/batches.json").read_bytes())
        spec = runner.parse_configuration_spec(
            "id=ABL-PLAN,topology=compose,wiring=test-only:no-replan,concurrency=2,classes=C05+C09"
        )
        chosen = runner.unit_ids_for(spec, plan, ASSIGNMENT_ROOT, "dev")
        self.assertEqual(chosen, [unit for unit in plan.order if unit in chosen])
        classes = {
            json.loads((ASSIGNMENT_ROOT / f"evals/meta/dev/{unit}.json").read_text())["class"] for unit in chosen
        }
        self.assertEqual(classes, {"C05", "C09"})
        everything = runner.parse_configuration_spec("id=BASE,topology=compose,wiring=test-only:base,concurrency=1")
        self.assertEqual(len(runner.unit_ids_for(everything, plan, ASSIGNMENT_ROOT, "dev")), 120)
        for bad in ("id=BASE", "id=BASE,topology=compose,wiring=x,concurrency=1,classes=C01,flag=y", "nonsense"):
            with self.subTest(bad), self.assertRaises(argparse.ArgumentTypeError):
                runner.parse_configuration_spec(bad)

    def test_a_manifest_that_breaks_its_schema_is_refused_and_not_written(self) -> None:
        manifest, status = self.manifest(["dev-009"], specs=(("FULL-T", 2),))
        self.assertEqual(status, 2)
        self.assertFalse(manifest.exists())

    def test_the_analysis_plan_names_are_taken_from_paths_without_reading_them(self) -> None:
        self.assertEqual(runner.decision_name("planning/decisions/0181-the-analysis-plan.md"), "ADR 0181")
        self.assertEqual(runner.decision_name("ADR 0181"), "ADR 0181")
        self.assertEqual(runner.event_name(f"planning/events/{PLAN_EVENT}.json"), PLAN_EVENT)
        with self.assertRaises(argparse.ArgumentTypeError):
            runner.event_name("planning/events/not-an-event.json")


class OrderAndResetTest(CampaignCase):
    def test_tasks_run_in_the_batch_plans_batches_and_order_with_a_reset_before_each_batch(self) -> None:
        manifest, _ = self.manifest(["dev-009", "dev-080", "dev-075", "dev-030"])
        out = self.dir / "full-t-p1.rows.json"
        status, stack, _ = self.drive(manifest, out)
        assert stack is not None
        self.assertEqual(status, 0)
        self.assertEqual(stack.uploads(), ["dev-030", "dev-080", "dev-075", "dev-009"])
        self.assertEqual(self.resets, [1, 2])
        order = [event[:2] for event in stack.events if event[0] in ("reset", "upload")]
        self.assertEqual(
            order,
            [
                ("reset", 1),
                ("upload", "dev-030"),
                ("upload", "dev-080"),
                ("reset", 2),
                ("upload", "dev-075"),
                ("upload", "dev-009"),
            ],
        )
        rows = self.rows(out)
        self.assertEqual(
            [(row.unit_id, row.batch) for row in rows], [("dev-030", 1), ("dev-080", 1), ("dev-075", 2), ("dev-009", 2)]
        )
        self.assertEqual([row.failure_kind for row in rows], [None, "oracle_mismatch", None, None])
        summary = self.summary(out)
        self.assertEqual([entry["exit_status"] for entry in summary["resets"]], [0, 0])
        self.assertEqual(summary["status"], "finished")

    def test_a_failing_reset_stops_the_invocation_before_its_batch(self) -> None:
        manifest, _ = self.manifest(["dev-009", "dev-030"])
        out = self.dir / "rows.json"
        status, stack, _ = self.drive(manifest, out, reset_status=lambda batch: 0 if batch == 1 else 7)
        assert stack is not None
        self.assertEqual(status, 1)
        self.assertEqual(stack.uploads(), ["dev-030"])
        summary = self.summary(out)
        self.assertIn("exited 7", summary["stopped"])
        self.assertEqual(summary["status"], "stopped")

    def test_no_reset_is_recorded(self) -> None:
        manifest, _ = self.manifest(["dev-009", "dev-030"])
        out = self.dir / "rows.json"
        status, _, _ = self.drive(manifest, out, no_reset=True)
        self.assertEqual(status, 0)
        self.assertEqual(self.resets, [])
        self.assertEqual({entry["reset"] for entry in self.summary(out)["resets"]}, {"skipped: --no-reset"})


class RunIdTest(CampaignCase):
    def test_one_run_id_per_task_deterministic_from_the_manifest_and_the_pass(self) -> None:
        manifest, _ = self.manifest(BATCH_1[:3])
        out = self.dir / "rows.json"
        _, stack, _ = self.drive(manifest, out)
        assert stack is not None
        rows = self.rows(out)
        sent = dict(stack.uploaded)
        self.assertEqual({row.unit_id: row.run_id for row in rows}, sent)
        self.assertEqual(len({row.run_id for row in rows}), 3)
        parsed = campaign.load_manifest(manifest)
        for row in rows:
            self.assertTrue(runner.DESK_RUN_ID.fullmatch(row.run_id))
            self.assertTrue(row.run_id.startswith(f"syn-rerun-{parsed.sha256[:8]}-full-t-p1-"))
            self.assertEqual(row.run_id, runner.run_id_for(parsed, "FULL-T", 1, row.unit_id))
            self.assertNotEqual(row.run_id, runner.run_id_for(parsed, "FULL-T", 2, row.unit_id))
        self.assertEqual(self.summary(out)["run_ids"], sorted(sent.values()))

    def test_a_run_id_desk_would_replace_is_refused(self) -> None:
        parsed = campaign.load_manifest(self.manifest(["dev-009"])[0])
        with self.assertRaises(campaign.CampaignError):
            runner.run_id_for(parsed, "FULL-T", 1, "x" * 70)


class ConcurrencyTest(CampaignCase):
    def test_at_concurrency_one_each_task_settles_before_the_next_upload_and_exports_go_by_group(self) -> None:
        manifest, _ = self.manifest(BATCH_1)
        out = self.dir / "rows.json"
        status, stack, _ = self.drive(
            manifest, out, extra=["--export-group", "3"], stack_options={"settle": dict.fromkeys(BATCH_1, 2)}
        )
        assert stack is not None
        self.assertEqual(status, 0)
        uploads = [index for index, event in enumerate(stack.events) if event[0] == "upload"]
        self.assertTrue(all(stack.events[index][2] == 0 for index in uploads), "a case was open at an upload")
        between = [
            sum(1 for event in stack.events[start:end] if event[0] == "tick")
            for start, end in itertools.pairwise(uploads)
        ]
        self.assertEqual(between, [2, 2, 2, 2])
        exports = [event[1] for event in stack.events if event[0] == "export"]
        self.assertEqual(exports, [BATCH_1[:3], BATCH_1[3:]])
        self.assertEqual(len([event for event in stack.events if event[0] == "usage"]), 2)
        rows = self.rows(out)
        self.assertTrue(all(row.latency_seconds is not None and row.latency_seconds > 0 for row in rows))
        self.assertEqual({row.concurrency for row in rows}, {1})
        self.assertEqual(rows[0].usage, campaign_rows.Usage(3, 1, 1000, 200, "0.01"))

    def test_a_higher_concurrency_keeps_up_to_that_many_cases_open(self) -> None:
        manifest, _ = self.manifest(BATCH_1[:4], specs=(("BASE", 2),))
        out = self.dir / "rows.json"
        status, stack, _ = self.drive(
            manifest,
            out,
            config="BASE",
            extra=["--wiring-label", "base", "--export-group", "4"],
            stack_options={"settle": dict.fromkeys(BATCH_1, 3), "topology": "compose"},
        )
        assert stack is not None
        self.assertEqual(status, 0)
        open_at_upload = [event[2] for event in stack.events if event[0] == "upload"]
        self.assertEqual(max(open_at_upload), 1)
        first_tick = next(index for index, event in enumerate(stack.events) if event[0] == "tick")
        self.assertEqual(sum(1 for event in stack.events[:first_tick] if event[0] == "upload"), 2)
        self.assertEqual({row.concurrency for row in self.rows(out)}, {2})


class ResumeTest(CampaignCase):
    def test_a_crash_loses_at_most_the_task_being_uploaded_and_a_restart_resumes(self) -> None:
        manifest, _ = self.manifest(BATCH_1)
        out = self.dir / "rows.json"
        stack = FakeStack(Decimal("2.00"), crash_on="dev-041")
        with self.assertRaises(Crash):
            self.drive(manifest, out, extra=["--export-group", "2"], stack=stack)
        self.assertEqual([row.unit_id for row in self.rows(out)], BATCH_1[:2])
        journal = json.loads(runner.journal_path(out).read_text(encoding="utf-8"))
        self.assertEqual(
            [(entry["unit_id"], entry["state"]) for entry in journal["entries"]],
            [("dev-115", "settled"), ("dev-041", "submitting")],
        )
        status, _, _ = self.drive(manifest, out, extra=["--export-group", "2"], stack=stack)
        self.assertEqual(status, 0)
        self.assertEqual(stack.uploads(), [*BATCH_1[:4], "dev-041", "dev-063"])
        rows = self.rows(out)
        delivered = [row for row in rows if row.delivered]
        self.assertEqual(sorted(row.unit_id for row in delivered), sorted(BATCH_1))
        (lost,) = [row for row in rows if not row.delivered]
        self.assertEqual(lost.unit_id, "dev-041")
        redelivered = next(row for row in delivered if row.unit_id == "dev-041")
        self.assertEqual(redelivered.resumption, f"{redelivered.run_id}-resume-1")
        self.assertEqual(self.resets, [1])
        self.assertEqual(self.summary(out)["resets"], [{"batch": 1, "reset": "not run: the batch is resumed part way"}])
        self.assertFalse(runner.journal_path(out).exists())

    def test_a_restart_of_a_finished_rows_file_sends_nothing(self) -> None:
        manifest, _ = self.manifest(BATCH_1[:2])
        out = self.dir / "rows.json"
        self.drive(manifest, out)
        status, stack, _ = self.drive(manifest, out)
        assert stack is not None
        self.assertEqual((status, stack.uploads()), (0, []))
        self.assertEqual(self.summary(out)["counts"]["delivered_before_this_invocation"], 2)


class NotDeliveredTest(CampaignCase):
    def test_a_task_not_delivered_gets_its_row_and_is_delivered_once_more_under_a_resumption(self) -> None:
        manifest, _ = self.manifest(BATCH_1[:3])
        out = self.dir / "rows.json"
        status, stack, _ = self.drive(manifest, out, stack_options={"fail": {"dev-080": 1}})
        assert stack is not None
        self.assertEqual(status, 0)
        self.assertEqual(stack.uploads(), ["dev-030", "dev-080", "dev-080", "dev-115"])
        rows = [row for row in self.rows(out) if row.unit_id == "dev-080"]
        self.assertEqual([(row.delivered, row.resumption is None) for row in rows], [(False, True), (True, False)])
        self.assertEqual(rows[1].resumption, f"{rows[1].run_id}-resume-1")
        self.assertIsNone(rows[0].case_id)
        self.assertEqual(self.summary(out)["not_delivered"][0]["http_status"], 503)

    def test_a_case_the_queue_shows_was_delivered_and_is_not_sent_again(self) -> None:
        manifest, _ = self.manifest(BATCH_1[:2])
        out = self.dir / "rows.json"
        status, stack, _ = self.drive(manifest, out, stack_options={"stored_without_answer": ["dev-030"]})
        assert stack is not None
        self.assertEqual(status, 0)
        self.assertEqual(stack.uploads(), ["dev-030", "dev-080"])
        self.assertTrue(all(row.delivered for row in self.rows(out)))
        self.assertEqual(self.summary(out)["adopted_from_queue"][0]["unit_id"], "dev-030")

    def test_a_second_failure_leaves_the_task_for_a_restart_which_numbers_the_next_resumption(self) -> None:
        manifest, _ = self.manifest(BATCH_1[:2])
        out = self.dir / "rows.json"
        stack = FakeStack(Decimal("2.00"), fail={"dev-080": 2})
        status, _, _ = self.drive(manifest, out, stack=stack)
        self.assertEqual(status, 1)
        self.assertEqual([row.delivered for row in self.rows(out) if row.unit_id == "dev-080"], [False, False])
        status, _, _ = self.drive(manifest, out, stack=stack)
        self.assertEqual(status, 0)
        final = [row for row in self.rows(out) if row.unit_id == "dev-080" and row.delivered]
        self.assertEqual(final[0].resumption, f"{final[0].run_id}-resume-2")


class RefusalTest(CampaignCase):
    def test_a_repeat_of_a_delivered_key_in_another_rows_file_is_refused_by_r2(self) -> None:
        manifest, _ = self.manifest(BATCH_1[:2])
        first = self.dir / "first.rows.json"
        self.drive(manifest, first)
        second = self.dir / "second.rows.json"
        status, stack, _ = self.drive(manifest, second, extra=["--campaign-spent", str(first)])
        assert stack is not None
        self.assertEqual(status, 1)
        self.assertEqual(stack.uploads(), [])
        self.assertEqual([entry["rule"] for entry in self.summary(second)["refused"]], ["R-2", "R-2"])

    def test_the_spend_of_earlier_invocations_counts_and_a_short_budget_refuses_to_start(self) -> None:
        manifest, _ = self.manifest(BATCH_1[:4])
        earlier = self.dir / "earlier.rows.json"
        row = campaign_rows.CampaignRow(
            configuration="BASE",
            pass_number=1,
            batch=1,
            unit_id="dev-001",
            set_label="dev",
            topology="compose",
            concurrency=1,
            run_id="syn-other-dev-001",
            delivered=True,
            case_id="case-x",
            strict_success=True,
            usage=campaign_rows.Usage(1, 0, 1, 1, "14.90", vendor_cost_usd="0.08"),
        )
        campaign_rows.dump_rows(earlier, [row])
        out = self.dir / "rows.json"
        status, stack, error = self.drive(manifest, out, extra=["--campaign-spent", str(earlier)])
        self.assertEqual(status, 3)
        self.assertIsNone(stack)
        self.assertEqual(self.resets, [])
        self.assertFalse(out.exists())
        self.assertIn("0.02 USD", error)
        status, stack, _ = self.drive(manifest, out, extra=["--ceiling-usd", "0.10"])
        self.assertEqual((status, stack), (3, None))
        self.assertEqual(runner.spent_of(earlier)["spent_usd"], "14.98")

    def test_the_guard_stops_between_groups_when_the_window_would_pass_the_ceiling(self) -> None:
        manifest, _ = self.manifest(BATCH_1)
        out = self.dir / "rows.json"
        status, stack, _ = self.drive(
            manifest, out, extra=["--export-group", "2"], stack_options={"cost_per_case": Decimal("0.60")}
        )
        assert stack is not None
        self.assertEqual(status, 3)
        self.assertEqual(stack.uploads(), BATCH_1[:2])
        summary = self.summary(out)
        self.assertIn("would pass the ceiling", summary["stopped"])
        self.assertEqual(summary["campaign_spend"]["window_totals_usd"], ["1.20"])
        self.assertEqual(runner.spent_of(out)["spent_usd"], "1.20")

    def test_live_images_that_differ_from_the_manifest_are_refused_by_r3_before_anything_is_sent(self) -> None:
        manifest, _ = self.manifest(BATCH_1[:2])
        live = self.dir / "live.json"
        live.write_text(json.dumps({"desk": "sha256:" + "ee" * 32, "gate": GATE[1], "counterparty": VENDOR[1]}))
        out = self.dir / "rows.json"
        status, stack, error = self.drive(manifest, out, extra=["--live-images", str(live)])
        self.assertEqual((status, stack), (2, None))
        self.assertIn("R-3", error)
        self.assertEqual(self.resets, [])
        live.write_text(json.dumps({"desk": DESK[1], "gate": GATE[1], "counterparty": VENDOR[1]}))
        status, _, _ = self.drive(manifest, out, extra=["--live-images", str(live)])
        self.assertEqual(status, 0)

    def test_another_primary_model_on_desk_is_refused_before_any_upload(self) -> None:
        manifest, _ = self.manifest(BATCH_1[:2])
        status, stack, error = self.drive(manifest, self.dir / "rows.json", stack_options={"primary": "other-model"})
        assert stack is not None
        self.assertEqual((status, stack.uploads(), self.resets), (2, [], []))
        self.assertIn("primary model", error)

    def test_a_pass_beyond_the_manifest_is_refused_by_r4(self) -> None:
        manifest, _ = self.manifest(BATCH_1[:2])
        argv = ["run", "--manifest", str(manifest), "--configuration", "FULL-T", "--pass", "2", "--out", "x.json"]
        argv += ["--desk", "d", "--gate", "g", "--ceiling-usd", "1", "--no-reset", "--project", PROJECT]
        with contextlib.redirect_stderr(io.StringIO()) as error:
            self.assertEqual(runner.main(argv), 2)
        self.assertIn("R-4", error.getvalue())


class WiringTest(CampaignCase):
    def test_compose_configurations_carry_their_test_only_wiring_label(self) -> None:
        manifest, _ = self.manifest(BATCH_1[:2], specs=(("FULL-T", 1), ("BASE", 1), ("ABL-HITL", 1)))
        out = self.dir / "base.rows.json"
        status, _, _ = self.drive(manifest, out, config="BASE", extra=["--wiring-label", "base"])
        self.assertEqual(status, 0)
        rows = self.rows(out)
        self.assertEqual({(row.wiring, row.topology) for row in rows}, {("test-only:base", "compose")})
        self.assertEqual(rows[0].images, dict([DESK_EVAL, GATE, VENDOR]))
        self.assertEqual(self.summary(out)["label"], "test-only wiring")
        status, stack, error = self.drive(
            manifest, self.dir / "x.json", config="BASE", extra=["--wiring-label", "other"]
        )
        self.assertEqual((status, stack), (2, None))
        self.assertIn("R-3", error)
        status, _, error = self.drive(manifest, self.dir / "y.json", config="BASE")
        self.assertEqual(status, 2)
        self.assertIn("--wiring-label", error)

    def test_the_full_system_runs_production_and_abl_hitl_the_auto_approve_wiring(self) -> None:
        manifest, _ = self.manifest(BATCH_1[:2], specs=(("FULL-T", 1), ("ABL-HITL", 1)))
        out = self.dir / "full.rows.json"
        self.assertEqual(self.drive(manifest, out)[0], 0)
        self.assertEqual({row.wiring for row in self.rows(out)}, {"production"})
        out = self.dir / "hitl.rows.json"
        self.assertEqual(self.drive(manifest, out, config="ABL-HITL")[0], 0)
        self.assertEqual(self.built[0].wiring, runner.AUTO_APPROVE_WIRING)
        self.assertEqual({row.wiring for row in self.rows(out)}, {runner.AUTO_APPROVE_WIRING})
        self.assertIn("auto-approve", self.summary(out)["controller"])
        status, _, error = self.drive(manifest, self.dir / "z.json", extra=["--wiring-label", "base"])
        self.assertEqual(status, 2)
        self.assertIn("production", error)


class TraceAndCloseTest(CampaignCase):
    def test_each_delivered_case_keeps_its_trace_file_and_the_closing_record_digests_every_file(self) -> None:
        manifest, _ = self.manifest(BATCH_1[:2])
        out = self.dir / "rows.json"
        self.drive(manifest, out)
        rows = self.rows(out)
        for row in rows:
            self.assertEqual(row.trace_ids, (f"traces/{row.run_id}.json",))
            trace = json.loads((self.dir / row.trace_ids[0]).read_text(encoding="utf-8"))
            self.assertEqual(
                (trace["schema"], trace["run_id"], trace["case_id"]), (runner.TRACE_SCHEMA, row.run_id, row.case_id)
            )
        closing = self.dir / "closing.json"
        argv = ["close", "--manifest", str(manifest), "--rows", str(out), "--out", str(closing)]
        self.assertEqual(runner.main(argv), 0)
        record = json.loads(closing.read_text(encoding="utf-8"))
        self.assertEqual(sorted(run["run_id"] for run in record["runs"]), sorted(row.run_id for row in rows))
        self.assertEqual(
            sorted(item["path"] for item in record["result_files"]),
            sorted(["rows.json", "rows.summary.json", *(row.trace_ids[0] for row in rows)]),
        )
        self.assertEqual(record["result"]["FULL-T"]["n"], 2)
        self.assertEqual(record["result"]["FULL-T"]["strict_success"], 1)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(runner.main(argv), 2)

    def test_the_closing_record_lists_each_run_s_times_and_the_order_that_ran(self) -> None:
        manifest, _ = self.manifest(BATCH_1[:2])
        out = self.dir / "rows.json"
        self.drive(manifest, out)
        rows = self.rows(out)
        closing = self.dir / "closing.json"
        self.assertEqual(
            runner.main(["close", "--manifest", str(manifest), "--rows", str(out), "--out", str(closing)]), 0
        )
        record = json.loads(closing.read_text(encoding="utf-8"))
        times = {run["run_id"]: (run["started_utc"], run["finished_utc"]) for run in record["runs"]}
        self.assertEqual(times, {row.run_id: (row.started_utc, row.finished_utc) for row in rows})
        (entry,) = record["order_that_ran"]
        self.assertEqual((entry["configuration"], entry["pass_number"], entry["runs"]), ("FULL-T", 1, 2))
        self.assertEqual(entry["first_started_utc"], min(row.started_utc for row in rows if row.started_utc))
        self.assertEqual(entry["last_finished_utc"], max(row.finished_utc for row in rows if row.finished_utc))

    def test_an_incomplete_campaign_is_not_closed_without_allow_incomplete(self) -> None:
        manifest, _ = self.manifest(BATCH_1[:3])
        out = self.dir / "rows.json"
        self.drive(manifest, out, extra=["--export-group", "2"], stack=FakeStack(Decimal("2.00"), fail={"dev-115": 2}))
        closing = self.dir / "closing.json"
        argv = ["close", "--manifest", str(manifest), "--rows", str(out), "--out", str(closing)]
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(runner.main(argv), 2)
        self.assertEqual(runner.main([*argv, "--allow-incomplete"]), 0)
        self.assertEqual(json.loads(closing.read_text())["missing_runs"], 1)


class FakeCursor:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self.rows = rows

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self.rows


class FakeConnection:
    """A test double for a psycopg connection of eval_ro: answers each query by the query itself."""

    def __init__(self, answers: dict[str, list[tuple[Any, ...]]]) -> None:
        self.answers = answers
        self.queries: list[tuple[str, Any]] = []

    def execute(self, query: str, parameters: Any = None) -> FakeCursor:
        self.queries.append((query, parameters))
        return FakeCursor(self.answers.get(query, []))

    def close(self) -> None:
        return None


class ComposeStackTest(unittest.TestCase):
    def stack(self, connection: FakeConnection) -> runner.ComposeStack:
        stack = runner.ComposeStack(
            "http://desk.invalid",
            "http://gate.invalid",
            {},
            database_url="postgresql://eval_ro@db.invalid/countersign",
            auto_approve=False,
            pacer=deployed.Pacer(clock=lambda: 0.0, sleep=lambda _: None),
            spend=deployed.DeployedSpend(Decimal("2.00")),
            connect=lambda url: connection,
            utc_now=lambda: datetime.datetime(2026, 12, 7, 10, 0, 0, tzinfo=datetime.UTC),
        )
        stack.mark_start()
        return stack

    def test_usage_counts_failed_attempts_and_the_vendor_calls_of_each_case_and_feeds_the_guard(self) -> None:
        connection = FakeConnection(
            {
                runner.COMPOSE_DESK_USAGE: [("case-a", "run-a", 5, 2, 9000, 800, "0.0300", 1)],
                runner.COMPOSE_VENDOR_USAGE: [("case-a", 3, 1200, 300, "0.0040")],
                runner.COMPOSE_WINDOW: [
                    ("telemetry.model_calls", 6, 9500, 850, 0, "0.0350"),
                    ("telemetry.vendor_agent_events", 3, 1200, 300, 0, "0.0040"),
                ],
            }
        )
        stack = self.stack(connection)
        found = stack.usage([("run-a", "case-a"), ("run-b", "case-b")], uploaded=2)
        assert found is not None
        self.assertEqual(found["case-a"].usage, campaign_rows.Usage(5, 2, 9000, 800, "0.0300", 3, 1200, 300, "0.0040"))
        self.assertTrue(found["case-a"].fallback)
        self.assertEqual(found["case-b"].usage.model_calls, 0)
        self.assertEqual(stack.spend.spent_usd, Decimal("0.0390"))
        self.assertEqual(connection.queries[0][1], {"runs": ["run-a", "run-b"]})
        self.assertEqual(connection.queries[2][1], {"since": "2026-12-07T09:58:00Z"})
        self.assertIsNone(stack.spend.stopped)

    def test_token_sums_that_psycopg_returns_as_decimal_are_counted(self) -> None:
        # sum() over bigint is numeric in PostgreSQL, which psycopg returns as Decimal; the first live Compose
        # smoke run recorded 0 tokens beside a non-zero cost until the parser accepted it.
        connection = FakeConnection(
            {
                runner.COMPOSE_DESK_USAGE: [("case-a", "run-a", 5, 0, Decimal("9000"), Decimal("800"), "0.0300", 0)],
                runner.COMPOSE_VENDOR_USAGE: [("case-a", 1, Decimal("1200"), Decimal("300"), "0.0040")],
                runner.COMPOSE_WINDOW: [
                    ("telemetry.model_calls", 5, Decimal("9000"), Decimal("800"), 0, "0.0300"),
                    ("telemetry.vendor_agent_events", 1, Decimal("1200"), Decimal("300"), 0, "0.0040"),
                ],
            }
        )
        found = self.stack(connection).usage([("run-a", "case-a")], uploaded=1)
        assert found is not None
        self.assertEqual(found["case-a"].usage, campaign_rows.Usage(5, 0, 9000, 800, "0.0300", 1, 1200, 300, "0.0040"))
        self.assertEqual(runner._count(Decimal("7")), 7)
        for bad in (Decimal("1.5"), Decimal("-1"), Decimal("NaN"), True, "12", None):
            self.assertEqual(runner._count(bad), 0)

    def test_an_unreadable_database_stops_the_guard_and_gives_no_usage(self) -> None:
        def broken(url: str) -> Any:
            raise OSError("refused")

        stack = self.stack(FakeConnection({}))
        stack.connect = broken
        self.assertIsNone(stack.usage([("run-a", "case-a")], uploaded=1))
        self.assertIn("could not be read", str(stack.spend.stopped))

    def test_a_failing_export_group_is_exported_again_task_by_task(self) -> None:
        from evals.oracles import export

        stack = self.stack(FakeConnection({}))
        calls: list[list[str]] = []

        def export_snapshots(connection: Any, tasks: Sequence[Any]) -> dict[str, Any]:
            calls.append([task.task_id for task in tasks])
            if len(tasks) > 1 or tasks[0].task_id == "dev-002":
                raise export.ExportError("uploaded 2 times")
            return {tasks[0].task_id: {"case": {"status": "finalized"}}}

        with mock.patch.object(export, "export_snapshots", export_snapshots):
            snapshots, unread = stack.export([("dev-001", "a" * 64), ("dev-002", "b" * 64)])
        self.assertEqual(calls, [["dev-001", "dev-002"], ["dev-001"], ["dev-002"]])
        self.assertEqual(list(snapshots), ["dev-001"])
        self.assertIn("uploaded 2 times", unread["dev-002"])


class DeployedUsageTest(unittest.TestCase):
    """deployed.py reads the usage of several run ids in one execution (one run id per task)."""

    def test_several_run_ids_are_one_element_each_and_one_run_id_keeps_its_form(self) -> None:
        argv = deployed.usage_argv(PROJECT, ["run-a", "run-b"], "2026-12-07T10:00:00Z")
        self.assertIn(
            "--args=python,-m,deploy.db_report,usage,--run=run-a,--run=run-b,--since,2026-12-07T10:00:00Z", argv
        )
        self.assertIn("--args=python,-m,deploy.db_report,usage,--run,run-a", deployed.usage_argv(PROJECT, "run-a"))
        for bad in ([], ["run-a", "run-a"], ["bad id"]):
            with self.subTest(bad), self.assertRaises(ValueError):
                deployed.usage_argv(PROJECT, bad)

    def test_the_usage_line_is_read_for_several_run_ids_and_the_cases_are_merged(self) -> None:
        def case(case_id: str, run_id: str, cost: str) -> dict[str, Any]:
            return {"case_id": case_id, "run_id": run_id, **dict.fromkeys(deployed.USAGE_FIELDS, 1), "cost_usd": cost}

        line = {
            "ok": True,
            "cases": [case("c1", "run-a", "0.01"), case("c2", "run-b", "0.02"), case("c3", "other", "9")],
            "totals": {"run-a": {"cost_usd": "0.01"}, "run-b": {"cost_usd": "0.02"}},
        }
        reading = deployed.usage_of(line, ["run-a", "run-b"])
        self.assertEqual(set(reading.cases), {"c1", "c2"})
        self.assertEqual(reading.run_spent_usd, Decimal("0.03"))
        self.assertEqual(deployed.usage_of(line, "run-a").run_spent_usd, Decimal("0.01"))
        mode = deployed.DeployedMode(deployed.Session(PROJECT, mock.Mock()), sleep=lambda _: None)
        mode.usage = {"c0": {"cost_usd": Decimal(0)}}
        with mock.patch.object(deployed, "read_usage", return_value=(reading, {"execution": "e1"})):
            mode.meter_runs(["run-a", "run-b"], uploaded=2)
        self.assertEqual(set(mode.usage), {"c0", "c1", "c2"})


class RunWiringTest(unittest.TestCase):
    """evals/harness/run.py takes the wiring label of a Compose stack brought up with test-only wiring."""

    def test_the_wiring_label_reaches_the_admission_and_the_label(self) -> None:
        client = mock.Mock()
        client.event_hooks = {"request": [], "response": []}
        client.get.return_value = mock.Mock(text='<input name="form_token" value="t">', status_code=200)
        client.post.return_value = mock.Mock(status_code=200, json=lambda: {})
        controller = mock.Mock(**{"work_inbox.return_value": [], "work_payment_run.return_value": []})
        env = dict.fromkeys(runner.CREDENTIALS, "double")
        with (
            mock.patch("evals.harness.run.httpx.get", return_value=mock.Mock(json=lambda: {})),
            mock.patch.object(harness, "signed_in", return_value=client),
            mock.patch.object(harness, "ScriptedController", return_value=controller),
            mock.patch.object(harness, "upload", return_value={"case_id": "c", "http_status": 201}),
            mock.patch.object(harness, "tick"),
        ):
            result = harness.run("dev", "http://d", "http://g", "r", env=env, limit=1, wiring="test-only:base")
            with self.assertRaises(ValueError):
                harness.run("dev", "http://d", "http://g", "r", env=env, limit=1, wiring="staging")
        self.assertEqual(result["admission"]["wiring"], "test-only:base")
        self.assertEqual(result["label"], "single run; test-only wiring (test-only:base)")

    def test_the_command_line_refuses_a_wiring_that_is_not_a_label(self) -> None:
        base = ["--set", "dev", "--desk", "d", "--gate", "g", "--run-id", "r", "--out", "x.json"]
        _, parsed = harness.parse_arguments([*base, "--wiring", "test-only:base"])
        self.assertEqual(parsed.wiring, "test-only:base")
        for bad in (["--wiring", "staging"], ["--wiring", "test-only:base", "--controller", "auto-approve"]):
            with self.subTest(bad), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                harness.parse_arguments([*base, *bad])


class CampaignManifestInMemoryTest(CampaignCase):
    """A campaign manifest (three passes) of the development set, held in memory: run ids per pass and R-4."""

    def test_passes_get_their_own_run_ids_and_rows_files_and_a_fourth_pass_is_refused(self) -> None:
        manifest_path, _ = self.manifest(BATCH_1[:2])
        rerun = campaign.load_manifest(manifest_path)
        config = replace(rerun.configurations["FULL-T"], passes=3, concurrency=(1, 1, 1))
        held = replace(rerun, kind="campaign", configurations={"FULL-T": config})
        document = json.loads(manifest_path.read_text(encoding="ascii"))
        ids = set()
        for pass_number in (1, 2, 3):
            out = self.dir / f"p{pass_number}.rows.json"
            settings = runner.Settings(
                manifest=held,
                document=document,
                configuration=config,
                pass_number=pass_number,
                out=out,
                images=config.images,
                wiring="production",
                ceiling_usd=Decimal("1.00"),
                no_reset=True,
            )
            work = runner.CampaignRunner(settings, scorer=scorer, utc_now=self.clock)
            work.prepare()
            self.assertEqual(work.execute(FakeStack(work.effective_ceiling)), 0)
            ids |= {row.run_id for row in self.rows(out)}
        self.assertEqual(len(ids), 6)
        settings = replace(settings, pass_number=4, out=self.dir / "p4.rows.json")
        with self.assertRaises(runner.RefusalError) as refused:
            runner.CampaignRunner(settings, scorer=scorer).prepare()
        self.assertIn("R-4", str(refused.exception))


if __name__ == "__main__":
    unittest.main()
