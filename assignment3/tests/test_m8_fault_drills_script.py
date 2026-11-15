"""Offline tests of ``scripts/m8_fault_drills.py`` (T-REL-01, TEST_PLAN Section 12).

The instance, gcloud, Cloud Logging and the operator's answers are TEST DOUBLES
(``tests/m8_doubles.py``). These tests show that the drill table equals Section 12, that
DRY_RUN runs nothing and prints a stable plan, that a live run is refused without its
confirmation, and what verdict the runner computes from given answers. They do not show
that the deployed instance degrades as required: that is what the live drills show.
"""

from __future__ import annotations

import contextlib
import json
import re
import sys
import tempfile
import unittest
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for _entry in (str(ROOT / "scripts"), str(ROOT / "tests"), str(ROOT / "src")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import m8_common as common  # noqa: E402
import m8_doubles as doubles  # noqa: E402
import m8_fault_drills as drills  # noqa: E402

from a3_state.snapshot import ManifestError, parse_manifest  # noqa: E402

TEST_PLAN = ROOT / "planning" / "TEST_PLAN.md"


def section_12_rows() -> list[list[str]]:
    rows = []
    for line in TEST_PLAN.read_text(encoding="utf-8").splitlines():
        if re.match(r"^\| F\d\d \|", line):
            rows.append([cell.strip() for cell in line.strip().strip("|").split("|")])
    return rows


class Harness:
    """A fake instance, a fake gcloud and a fake clock for one live run."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.key = doubles.sentinel_key("api")
        self.operator = doubles.sentinel_key("operator")
        self.state = doubles.InstanceState(api_key=self.key, operator_key=self.operator)
        self.clock = doubles.FakeClock()
        self.gcloud = doubles.FakeGcloud(self.state, self.clock)
        self.state.chat_hook = self.gcloud.route
        self.printed: list[str] = []
        self.prompts: list[str] = []
        self.answers: dict[str, str] = {}

    def env(self, url: str) -> dict[str, str]:
        return {
            common.ENV_API_KEY: self.key,
            common.ENV_OPERATOR_KEY: self.operator,
            common.ENV_BASE_URL: url,
        }

    def answer(self, prompt: str) -> str:
        self.prompts.append(prompt)
        for needle, reply in self.answers.items():
            if needle in prompt:
                return reply
        return "y" if "expected behaviour" in prompt else ""

    def when(self, needle: str, action: Callable[[], None]) -> None:
        def hook(command: tuple[str, ...]) -> None:
            if needle in " ".join(command):
                action()

        self.gcloud.on_command.append(hook)

    def run(
        self, argv: list[str], url: str, *, input_fn: Any = "default", window: bool = False
    ) -> int:
        """Run the tool; a live run states --outside-window unless ``window`` is True."""
        flags = ["--outside-window"] if "--live" in argv and not window else []
        return drills.main(
            [*argv, *flags, "--out-dir", str(self.folder)],
            env=self.env(url),
            clock=self.clock,
            execute=self.gcloud,
            input_fn=self.answer if input_fn == "default" else input_fn,
            echo=self.printed.append,
        )

    def results(self) -> list[dict[str, Any]]:
        found = []
        for path in sorted(self.folder.glob("*.jsonl")):
            for record in common.read_records(path):
                if record.get("kind") == "cell_result":
                    found.append(record["result"])
        return found


@contextlib.contextmanager
def live_harness() -> Iterator[tuple[Harness, doubles.FakeInstance]]:
    """A harness and a running instance double that share one state."""
    with tempfile.TemporaryDirectory() as folder:
        harness = Harness(Path(folder))
        with doubles.FakeInstance(harness.state) as instance:
            yield harness, instance


class TableTests(unittest.TestCase):
    def test_the_table_equals_test_plan_section_12(self) -> None:
        rows = section_12_rows()
        self.assertEqual([row[0] for row in rows], [d.drill_id for d in drills.DRILLS])
        for drill_id, failure, injection, *cells in rows:
            drill = drills.DRILLS_BY_ID[drill_id]
            with self.subTest(drill=drill_id):
                self.assertEqual(drill.failure, failure)
                self.assertEqual(drill.injection, injection)
                for phase, cell in zip(drills.PHASE_ORDER, cells, strict=True):
                    prefix = f"{drill_id}-{phase}: "
                    self.assertTrue(cell.startswith(prefix), cell)
                    self.assertEqual(drill.behaviours[phase], cell[len(prefix) :])

    def test_44_cells_in_matrix_order(self) -> None:
        cells = drills.cell_ids()
        self.assertEqual(len(cells), 44)
        self.assertEqual(cells[0], "F01-B")
        self.assertEqual(cells[-1], "F11-S")
        for cell in cells:
            drill, phase = drills.parse_cell(cell)
            self.assertEqual(f"{drill.drill_id}-{phase}", cell)
        for bad in ("F12-B", "F01-X", "F01", ""):
            with self.assertRaises(ValueError):
                drills.parse_cell(bad)

    def test_every_cell_has_inject_restore_and_dependencies(self) -> None:
        ctx = self._context()
        for cell in drills.cell_ids():
            drill, phase = drills.parse_cell(cell)
            with self.subTest(cell=cell):
                self.assertTrue(drill.inject(ctx, phase))
                self.assertTrue(drill.restore(ctx, phase))
                self.assertTrue(drill.dependencies)
                for name in drill.dependencies:
                    self.assertIn(name, common.DEPENDENCIES)

    def test_agent_commands_never_read_or_enter_a_secret_value(self) -> None:
        ctx = self._context()
        for cell in drills.cell_ids():
            drill, phase = drills.parse_cell(cell)
            for action in (*drill.inject(ctx, phase), *drill.restore(ctx, phase)):
                if action.actor == drills.ACTOR_OWNER:
                    continue
                text = " ".join(action.argv)
                with self.subTest(cell=cell, action=action.text):
                    self.assertNotIn("versions access", text)
                    self.assertNotIn("versions add", text)
                    self.assertNotIn("run deploy", text)
                    self.assertNotIn(" services ", text)

    def test_destructive_and_owner_drills(self) -> None:
        destructive = {d.drill_id for d in drills.DRILLS if d.destructive}
        self.assertEqual(destructive, {"F02", "F03", "F06", "F07", "F08", "F09", "F10", "F11"})
        ctx = self._context()
        for drill_id in ("F07", "F08"):
            actors = {a.actor for a in drills.DRILLS_BY_ID[drill_id].inject(ctx, "R")}
            self.assertEqual(actors, {drills.ACTOR_OWNER})

    def test_prerequisites_name_the_missing_router_features(self) -> None:
        for drill_id in ("F03", "F04", "F06"):
            text = " ".join(drills.DRILLS_BY_ID[drill_id].prerequisites)
            self.assertIn("second cloud model", text)
        self.assertIn("404", " ".join(drills.DRILLS_BY_ID["F04"].prerequisites))

    def test_f11_dependencies_follow_the_secret(self) -> None:
        f11 = drills.DRILLS_BY_ID["F11"]
        self.assertEqual(drills.cell_dependencies(f11, "csci599-a3-api-server-key"), ("secrets",))
        self.assertEqual(
            drills.cell_dependencies(f11, "csci599-a3-telegram-bot-token"), ("secrets", "telegram")
        )
        self.assertEqual(drills.secret_role("other-secret"), "")

    def _context(self) -> drills.Context:
        clock = doubles.FakeClock()
        recorder = common.Recorder(None, clock=clock, echo=None)
        return drills.Context(
            settings=common.Settings(),
            recorder=recorder,
            runner=common.Runner(dry_run=True, recorder=recorder, clock=clock),
            clock=clock,
            http=None,
            input_fn=None,
            dry_run=True,
            allow_laptop=False,
        )


class CraftedSnapshotTests(unittest.TestCase):
    def test_crafted_objects_are_newer_and_rejected_by_the_restore_parser(self) -> None:
        ctx = TableTests()._context()
        objects = dict(drills.crafted_objects(ctx))
        incomplete, wrong = drills.crafted_snapshot_ids(ctx)
        now_stamp = ctx.clock.now().strftime("%Y%m%dT%H%M%SZ")
        self.assertGreater(incomplete, now_stamp)
        self.assertGreater(wrong, incomplete)
        self.assertIn(f"state/snapshots/{incomplete}/begin.json", objects)
        self.assertNotIn(f"state/snapshots/{incomplete}/manifest.json", objects)
        manifest = objects[f"state/snapshots/{wrong}/manifest.json"]
        with self.assertRaises(ManifestError) as caught:
            parse_manifest(manifest, expected_id=wrong)
        self.assertEqual(str(caught.exception), "checksum_mismatch")


class DryRunTests(unittest.TestCase):
    def test_plan_is_stable_and_runs_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            harness = Harness(Path(folder))
            first = drills.main(
                ["plan", "--cell", "F09-R"],
                env={},
                clock=harness.clock,
                execute=harness.gcloud,
                echo=harness.printed.append,
            )
            lines_one = list(harness.printed)
            harness.printed.clear()
            harness.clock.advance(3600)
            drills.main(
                ["plan", "--cell", "F09-R"],
                env={},
                clock=harness.clock,
                execute=harness.gcloud,
                echo=harness.printed.append,
            )
            self.assertEqual(first, 0)
            self.assertEqual(lines_one, harness.printed)
            self.assertEqual(harness.gcloud.calls, [])
            self.assertTrue(any("remove-iam-policy-binding" in line for line in lines_one))
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_run_without_live_is_a_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            harness = Harness(Path(folder))
            code = harness.run(["run", "--drill", "F06"], "http://127.0.0.1:9")
            self.assertEqual(code, 0)
            self.assertEqual(harness.gcloud.calls, [])
            self.assertTrue(any("DRY_RUN: nothing was run" in line for line in harness.printed))
            self.assertEqual(sum("Cell F06-" in line for line in harness.printed), 4)

    def test_list_names_every_cell(self) -> None:
        printed: list[str] = []
        self.assertEqual(drills.main(["list"], env={}, echo=printed.append), 0)
        self.assertIn("44 cells", printed[-1])


class LiveGateTests(unittest.TestCase):
    def test_refusals(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            harness = Harness(Path(folder))
            url = "http://127.0.0.1:9"
            self.assertEqual(harness.run(["run", "--cell", "F09-R", "--live"], url), 2)
            self.assertEqual(
                drills.main(
                    [
                        "run",
                        "--cell",
                        "F09-R",
                        "--live",
                        "--confirm",
                        "F09-R",
                        "--outside-window",
                        "--out-dir",
                        folder,
                    ],
                    env={**harness.env(url), "DRY_RUN": "1"},
                    clock=harness.clock,
                    execute=harness.gcloud,
                    echo=harness.printed.append,
                ),
                2,
            )
            self.assertEqual(
                harness.run(["run", "--cell", "F03-R", "--live", "--confirm", "F03-R"], url), 2
            )
            self.assertEqual(
                harness.run(["run", "--cell", "F11-R", "--live", "--confirm", "F11-R"], url), 2
            )
            self.assertEqual(
                harness.run(
                    ["run", "--cell", "F11-R", "--secret", "other", "--live", "--confirm", "F11-R"],
                    url,
                ),
                2,
            )
            self.assertEqual(harness.gcloud.calls, [])

    def test_a_live_cell_is_refused_while_the_window_runs(self) -> None:
        with live_harness() as (harness, instance):
            code = harness.run(
                ["run", "--cell", "F09-R", "--live", "--confirm", "F09-R"],
                instance.url,
                window=True,
            )
            self.assertEqual(code, 2)
            self.assertEqual(harness.gcloud.calls, [])
            self.assertEqual(instance.state.requests, [])
            self.assertIn("48-hour window", harness.printed[-1])
            self.assertIn(common.WINDOW_START_UTC, harness.printed[-1])

    def test_the_second_consumer_is_refused_while_the_window_runs(self) -> None:
        printed: list[str] = []
        token = doubles.sentinel_key("bot")
        code = drills.main(
            ["telegram-conflict", "--live", "--confirm", "telegram-conflict"],
            env={drills.ENV_TELEGRAM_TOKEN: token},
            echo=printed.append,
            telegram_post=lambda _u, _t: self.fail("no request while the window runs"),
        )
        self.assertEqual(code, 2)
        self.assertIn("48-hour window", printed[-1])
        self.assertNotIn(token, "\n".join(printed))

    def test_plan_needs_no_window_flag(self) -> None:
        printed: list[str] = []
        self.assertEqual(drills.main(["plan", "--cell", "F09-R"], env={}, echo=printed.append), 0)

    def test_live_needs_a_public_url(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            harness = Harness(Path(folder))
            code = drills.main(
                [
                    "run",
                    "--cell",
                    "F09-R",
                    "--live",
                    "--confirm",
                    "F09-R",
                    "--outside-window",
                    "--out-dir",
                    folder,
                ],
                env={common.ENV_API_KEY: harness.key},
                clock=harness.clock,
                execute=harness.gcloud,
                echo=harness.printed.append,
            )
            self.assertEqual(code, 2)


class LiveRunTests(unittest.TestCase):
    def test_bucket_request_cell_passes_when_the_instance_degrades(self) -> None:
        with live_harness() as (harness, instance):
            harness.when(
                "remove-iam-policy-binding",
                lambda: harness.gcloud.set_status("bucket", "unavailable"),
            )
            harness.when(
                "add-iam-policy-binding", lambda: harness.gcloud.set_status("bucket", "ok")
            )
            code = harness.run(
                ["run", "--cell", "F09-R", "--live", "--confirm", "F09-R"], instance.url
            )
            result = harness.results()[-1]
            self.assertEqual(result["verdict"], common.PASS, result["criteria"])
            self.assertEqual(code, 0)
            self.assertEqual(harness.clock.sleeps, [120.0, 120.0])
            self.assertEqual(result["detections"], 2)
            self.assertNotIn(harness.key, doubles.read_all_text(harness.folder))
            self.assertNotIn(harness.key, "\n".join(harness.printed))
            self.assertNotIn(harness.operator, doubles.read_all_text(harness.folder))

    def test_a_dependency_that_is_not_marked_fails(self) -> None:
        with live_harness() as (harness, instance):
            code = harness.run(
                ["run", "--cell", "F09-R", "--live", "--confirm", "F09-R"], instance.url
            )
            result = harness.results()[-1]
            self.assertEqual(code, 1)
            self.assertEqual(result["criteria"]["marked"], common.FAIL)
            self.assertEqual(result["criteria"]["logged"], common.FAIL)
            self.assertEqual(result["verdict"], common.FAIL)

    def test_api_key_boot_cell_expects_chat_unavailable(self) -> None:
        with live_harness() as (harness, instance):
            state = harness.state
            harness.gcloud.state = state

            def disable() -> None:
                state.server_key_present = False
                harness.gcloud.set_status("secrets", "unavailable")

            def enable() -> None:
                state.server_key_present = True
                harness.gcloud.set_status("secrets", "ok")

            harness.when("versions disable", disable)
            harness.when("versions enable", enable)
            code = harness.run(
                [
                    "run",
                    "--cell",
                    "F11-B",
                    "--secret",
                    "csci599-a3-api-server-key",
                    "--live",
                    "--confirm",
                    "F11-B",
                ],
                instance.url,
            )
            result = harness.results()[-1]
            self.assertEqual(result["verdict"], common.PASS, result["criteria"])
            self.assertEqual(code, 0)
            self.assertEqual(result["request"]["status"], 503)
            self.assertEqual(result["boot_lines"], 1)
            disabled = [c for c in harness.gcloud.calls if "disable" in c]
            self.assertEqual(disabled[0][4], "7")

    def test_laptop_command_cell_routes_to_cloud(self) -> None:
        with live_harness() as (harness, instance):
            harness.when("osascript", lambda: harness.gcloud.set_status("local_model", "down"))
            harness.when("open -a Ollama", lambda: harness.gcloud.set_status("local_model", "ok"))
            code = harness.run(
                [
                    "run",
                    "--cell",
                    "F01-R",
                    "--live",
                    "--confirm",
                    "F01-R",
                    "--allow-laptop-commands",
                ],
                instance.url,
            )
            result = harness.results()[-1]
            self.assertEqual(code, 0, result["criteria"])
            reasons = [route["reason"] for route in result["routes"]]
            self.assertIn("simple_task_local_unavailable", reasons)

    def test_laptop_step_without_permission_is_an_owner_step(self) -> None:
        with live_harness() as (harness, instance):

            def answer(prompt: str) -> str:
                harness.prompts.append(prompt)
                if "Quit Ollama" in prompt:
                    harness.gcloud.set_status("local_model", "down")
                if "Start Ollama" in prompt:
                    harness.gcloud.set_status("local_model", "ok")
                return "y" if "expected behaviour" in prompt else ""

            code = harness.run(
                ["run", "--cell", "F01-R", "--live", "--confirm", "F01-R"],
                instance.url,
                input_fn=answer,
            )
            self.assertEqual(code, 0)
            self.assertFalse(any("osascript" in c for c in harness.gcloud.calls))
            self.assertTrue(any("osascript -e" in prompt for prompt in harness.prompts))

    def test_cron_cell_triggers_the_briefing_with_the_operator_key(self) -> None:
        with live_harness() as (harness, instance):
            harness.when(
                "remove-iam-policy-binding",
                lambda: harness.gcloud.set_status("bucket", "unavailable"),
            )
            harness.when(
                "add-iam-policy-binding", lambda: harness.gcloud.set_status("bucket", "ok")
            )
            code = harness.run(
                ["run", "--cell", "F09-C", "--live", "--confirm", "F09-C"], instance.url
            )
            self.assertEqual(code, 0)
            self.assertEqual(instance.state.run_now_jobs, ["a3-briefing"])
            self.assertEqual(harness.clock.sleeps, [120.0, 90.0, 120.0])

    def test_shutdown_cell_reads_the_shutdown_line(self) -> None:
        with live_harness() as (harness, instance):
            harness.when(
                "remove-iam-policy-binding",
                lambda: harness.gcloud.set_status("bucket", "unavailable"),
            )
            harness.when(
                "add-iam-policy-binding", lambda: harness.gcloud.set_status("bucket", "ok")
            )
            code = harness.run(
                ["run", "--cell", "F09-S", "--live", "--confirm", "F09-S"], instance.url
            )
            result = harness.results()[-1]
            self.assertEqual(code, 0, result["criteria"])
            self.assertEqual(result["criteria"]["shutdown"], common.PASS)
            self.assertEqual(result["shutdown_lines"], 1)

    def test_no_operator_leaves_the_cell_for_review(self) -> None:
        with live_harness() as (harness, instance):
            harness.when(
                "remove-iam-policy-binding",
                lambda: harness.gcloud.set_status("bucket", "unavailable"),
            )
            harness.when(
                "add-iam-policy-binding", lambda: harness.gcloud.set_status("bucket", "ok")
            )
            code = harness.run(
                ["run", "--cell", "F09-R", "--live", "--confirm", "F09-R", "--no-input"],
                instance.url,
            )
            result = harness.results()[-1]
            self.assertEqual(code, 1)
            self.assertEqual(result["verdict"], common.REVIEW)


class LiveEdgeTests(unittest.TestCase):
    def test_crafted_objects_are_the_same_at_upload_and_restore(self) -> None:
        with live_harness() as (harness, instance):
            harness.gcloud.on_command.append(lambda _command: harness.clock.advance(7))
            harness.run(["run", "--cell", "F10-R", "--live", "--confirm", "F10-R"], instance.url)
            uploaded = [
                c[4].split("/", 3)[3]
                for c in harness.gcloud.calls
                if c[:3] == ("gcloud", "storage", "cp")
            ]
            removed = [
                c[3].split("/", 3)[3]
                for c in harness.gcloud.calls
                if c[:3] == ("gcloud", "storage", "rm")
            ]
            self.assertEqual(len(uploaded), 3)
            self.assertEqual(uploaded, removed)
            self.assertTrue(all(name.startswith("state/snapshots/") for name in uploaded))

    def test_a_no_effect_cell_leaves_an_unseen_failure_for_review(self) -> None:
        with live_harness() as (harness, instance):
            code = harness.run(
                ["run", "--cell", "F10-R", "--live", "--confirm", "F10-R"], instance.url
            )
            result = harness.results()[-1]
            self.assertEqual(result["criteria"]["marked"], common.REVIEW)
            self.assertEqual(result["criteria"]["logged"], common.REVIEW)
            self.assertEqual(result["criteria"]["request"], common.PASS)
            self.assertEqual(result["verdict"], common.REVIEW)
            self.assertEqual(code, 1)

    def test_a_secret_without_an_enabled_version_fails_before_any_change(self) -> None:
        with live_harness() as (harness, instance):
            original = harness.gcloud._answer

            def no_versions(command: tuple[str, ...]) -> str:
                if " ".join(command).startswith("gcloud secrets versions list"):
                    return ""
                return original(command)

            harness.gcloud._answer = no_versions  # type: ignore[method-assign]
            code = harness.run(
                [
                    "run",
                    "--cell",
                    "F11-R",
                    "--secret",
                    "csci599-a3-tavily-api-key",
                    "--live",
                    "--confirm",
                    "F11-R",
                ],
                instance.url,
            )
            self.assertEqual(code, 1)
            self.assertFalse(any("disable" in c for c in harness.gcloud.calls))

    def test_redeploy_criterion_reads_the_image_digest(self) -> None:
        state = doubles.InstanceState(api_key="a", operator_key="b")
        health = state.health()
        common_args: dict[str, Any] = {
            "page": 200,
            "during_status": 200,
            "during_health": health,
            "request": {"status": 200, "reply_chars": 5, "seconds": 3.0},
            "dependencies": ("bucket",),
            "detections": [],
            "boots": 0,
            "planned": 0,
            "after_status": 200,
            "after_health": health,
            "api_key_cell": False,
            "dry_run": False,
        }
        same = drills.judge_cell(
            generation_before=3,
            generation_after=3,
            digest_before="d1",
            digest_after="d1",
            **common_args,
        )
        self.assertEqual(same["redeploys"], common.PASS)
        changed = drills.judge_cell(
            generation_before=3,
            generation_after=3,
            digest_before="d1",
            digest_after="d2",
            **common_args,
        )
        self.assertEqual(changed["redeploys"], common.FAIL)
        generation = drills.judge_cell(
            generation_before=3,
            generation_after=4,
            digest_before="d1",
            digest_after="d1",
            **common_args,
        )
        self.assertEqual(generation["redeploys"], common.REVIEW)
        unknown = drills.judge_cell(
            generation_before=None,
            generation_after=None,
            digest_before=None,
            digest_after=None,
            **common_args,
        )
        self.assertEqual(unknown["redeploys"], common.REVIEW)


class JudgeTests(unittest.TestCase):
    def test_detection_lines(self) -> None:
        line = {"dependency": "bucket", "status": "unavailable", "bootId": "b1"}
        self.assertEqual(drills.judge_detection([line], ["bucket"]), common.PASS)
        self.assertEqual(drills.judge_detection([line, line], ["bucket"]), common.REVIEW)
        self.assertEqual(drills.judge_detection([], ["bucket"]), common.FAIL)
        healthy = {"dependency": "bucket", "status": "ok", "bootId": "b1"}
        self.assertEqual(drills.judge_detection([healthy], ["bucket"]), common.FAIL)

    def test_restarts_and_planned_boots(self) -> None:
        self.assertEqual(drills.judge_restarts(2, 1), common.PASS)
        self.assertEqual(drills.judge_restarts(3, 1), common.FAIL)
        f03 = drills.DRILLS_BY_ID["F03"]
        self.assertEqual(drills.planned_boots(f03, "B"), 2)
        self.assertEqual(drills.planned_boots(f03, "S"), 2)
        self.assertEqual(drills.planned_boots(drills.DRILLS_BY_ID["F09"], "R"), 0)

    def test_shutdown_timing(self) -> None:
        clock = doubles.FakeClock()
        stop = clock.now()

        def at(seconds: float) -> dict[str, Any]:
            moment = stop.timestamp() + seconds
            from datetime import UTC, datetime

            text = datetime.fromtimestamp(moment, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            return {"_ts": text}

        self.assertEqual(drills.judge_shutdown([at(12)], stop), common.PASS)
        self.assertEqual(drills.judge_shutdown([at(60)], stop), common.REVIEW)
        self.assertEqual(drills.judge_shutdown([at(200)], stop), common.FAIL)
        self.assertEqual(drills.judge_shutdown([], stop), common.FAIL)


class TelegramConflictTests(unittest.TestCase):
    def test_bounded_long_polls_and_no_token_in_output(self) -> None:
        token = doubles.sentinel_key("bot")
        clock = doubles.FakeClock()
        printed: list[str] = []
        recorder = common.Recorder(None, clock=clock, secrets=(token,), echo=printed.append)
        urls: list[str] = []
        statuses = iter([409, 200, 409, 200])

        def post(url: str, timeout: float) -> int:
            urls.append(url)
            clock.advance(40)
            return next(statuses)

        summary = drills.telegram_conflict(
            token, seconds=120, post=post, clock=clock, recorder=recorder
        )
        self.assertEqual(summary["polls"], 3)
        self.assertEqual(summary["conflicts"], 2)
        self.assertTrue(all("offset" not in url for url in urls))
        self.assertNotIn(token, json.dumps(recorder.records))
        self.assertNotIn(token, "\n".join(printed))
        self.assertEqual(clock.sleeps, [])

    def test_never_more_than_the_poll_limit(self) -> None:
        clock = doubles.FakeClock()
        recorder = common.Recorder(None, clock=clock, echo=None)
        summary = drills.telegram_conflict(
            "t", seconds=120, post=lambda _u, _t: 409, clock=clock, recorder=recorder
        )
        self.assertEqual(summary["polls"], drills.TELEGRAM_MAX_POLLS)

    def test_dry_run_and_missing_token(self) -> None:
        printed: list[str] = []
        self.assertEqual(drills.main(["telegram-conflict"], env={}, echo=printed.append), 0)
        self.assertIn("DRY_RUN", printed[-1])
        code = drills.main(
            ["telegram-conflict", "--live", "--confirm", "telegram-conflict", "--outside-window"],
            env={},
            echo=printed.append,
        )
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
