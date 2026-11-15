"""Tests for the deadline-radar skill, its command line, and the plugin adapter."""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from a3_assistant import deadline_tools  # noqa: E402

REPOSITORY = ROOT / "skills" / "deadline-radar"
SKILL_DIR = REPOSITORY / "skills" / "deadline-radar"
SCRIPT = SKILL_DIR / "scripts" / "deadline_radar.py"
NOW_TEXT = "2026-03-11T09:00"
NOW = datetime(2026, 3, 11, 9, 0)
RADAR_ENV = ("DEADLINE_RADAR_FILE", "DEADLINE_RADAR_TZ", "DEADLINE_RADAR_NOW", "HERMES_HOME", "TZ")


def _load_script() -> ModuleType:
    name = "_test_deadline_radar"
    spec = importlib.util.spec_from_file_location(name, SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    write_bytecode = sys.dont_write_bytecode
    sys.dont_write_bytecode = True  # keep the skill directory exactly as published
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = write_bytecode
    return module


radar = _load_script()


class StoreCase(unittest.TestCase):
    """A fresh temporary store per test, with the radar environment cleared."""

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.store = self.directory / "nested" / "deadlines.json"
        clean = {key: value for key, value in os.environ.items() if key not in RADAR_ENV}
        patcher = mock.patch.dict(os.environ, clean, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def add(self, title: str, due: str, **extra: Any) -> Any:
        return radar.add_deadline(self.store, title, due, now=NOW, **extra)

    def seed(self) -> dict[str, str]:
        """Four items: one overdue, one due today, one soon, one later. Returns ids by key."""
        return {
            "later": self.add("Final project", "2026-03-30", hours=20).id,
            "soon": self.add("Problem set 4", "2026-03-14", course="Algorithms", hours=6).id,
            "today": self.add("Lab report", "2026-03-11T17:00", hours=1.5).id,
            "overdue": self.add("Essay draft", "2026-03-10", course="History", hours=2).id,
        }

    def cli(
        self, *args: str, env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[str]:
        run_env = {key: value for key, value in os.environ.items() if key not in RADAR_ENV}
        run_env["DEADLINE_RADAR_FILE"] = str(self.store)
        run_env.update(env or {})
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            capture_output=True,
            text=True,
            env=run_env,
            timeout=60,
            check=False,
        )


class DeadlineApiTests(StoreCase):
    def test_add_creates_store_and_returns_item(self) -> None:
        self.assertFalse(self.store.exists())
        item = self.add(
            "  Problem set 4  ", "2026-03-14", course="Algorithms", notes="ch. 5", hours=6
        )
        self.assertTrue(self.store.is_file())
        self.assertEqual(item.title, "Problem set 4")
        self.assertEqual(
            (item.due, item.course, item.notes, item.hours),
            ("2026-03-14", "Algorithms", "ch. 5", 6.0),
        )
        self.assertEqual((item.status, item.created), ("open", NOW_TEXT))
        data = json.loads(self.store.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], 1)
        self.assertEqual([entry["id"] for entry in data["items"]], [item.id])

    def test_list_is_sorted_by_due(self) -> None:
        self.seed()
        items = radar.list_deadlines(self.store, NOW)
        self.assertEqual(
            [item["title"] for item in items],
            ["Essay draft", "Lab report", "Problem set 4", "Final project"],
        )
        self.assertEqual([item["due"] for item in items], sorted(item["due"] for item in items))

    def test_urgency_levels_and_days_left(self) -> None:
        self.seed()
        items = {item["title"]: item for item in radar.list_deadlines(self.store, NOW)}
        self.assertEqual(items["Essay draft"]["urgency"], "overdue")
        self.assertEqual(items["Essay draft"]["days_left"], -1)
        self.assertEqual(items["Lab report"]["urgency"], "today")
        self.assertEqual(items["Lab report"]["days_left"], 0)
        self.assertEqual(items["Problem set 4"]["urgency"], "soon")
        self.assertEqual(items["Problem set 4"]["days_left"], 3)
        self.assertEqual(items["Final project"]["urgency"], "later")
        self.assertEqual(items["Final project"]["days_left"], 19)

    def test_timed_item_becomes_overdue_and_dated_item_lasts_all_day(self) -> None:
        self.add("Lab report", "2026-03-11T17:00")
        self.add("Reading", "2026-03-11")
        evening = datetime(2026, 3, 11, 18, 0)
        items = {item["title"]: item for item in radar.list_deadlines(self.store, evening)}
        self.assertEqual(items["Lab report"]["urgency"], "overdue")
        self.assertEqual(items["Lab report"]["days_left"], 0)
        self.assertEqual(items["Reading"]["urgency"], "today")

    def test_due_soon_includes_overdue_and_respects_window(self) -> None:
        self.seed()
        three = radar.due_soon(self.store, NOW, 3)
        self.assertEqual(
            [item["title"] for item in three], ["Essay draft", "Lab report", "Problem set 4"]
        )
        zero = radar.due_soon(self.store, NOW, 0)
        self.assertEqual([item["urgency"] for item in zero], ["overdue", "today"])
        wide = radar.due_soon(self.store, NOW, 30)
        self.assertEqual(len(wide), 4)
        self.assertEqual(wide[-1]["urgency"], "soon")
        with self.assertRaises(radar.DeadlineError):
            radar.due_soon(self.store, NOW, -1)

    def test_done_hides_item_from_open_list(self) -> None:
        ids = self.seed()
        done = radar.mark_done(self.store, ids["today"], NOW)
        self.assertEqual((done.status, done.completed), ("done", NOW_TEXT))
        self.assertNotIn(
            ids["today"], [item["id"] for item in radar.list_deadlines(self.store, NOW)]
        )
        everything = radar.list_deadlines(self.store, NOW, include_done=True)
        self.assertEqual(len(everything), 4)
        self.assertIn("done", [item["urgency"] for item in everything])
        with self.assertRaises(radar.DeadlineError) as caught:
            radar.mark_done(self.store, ids["today"], NOW)
        self.assertIn("already done", caught.exception.message)

    def test_remove_and_unknown_id(self) -> None:
        ids = self.seed()
        removed = radar.remove_deadline(self.store, ids["later"])
        self.assertEqual(removed.title, "Final project")
        self.assertEqual(len(radar.list_deadlines(self.store, NOW, include_done=True)), 3)
        for action in (radar.remove_deadline, radar.mark_done):
            with self.assertRaises(radar.DeadlineError) as caught:
                action(self.store, "nope00")
            self.assertEqual(caught.exception.code, "not_found")

    def test_summary_text_and_plan(self) -> None:
        self.seed()
        summary = radar.summarize(self.store, NOW)
        self.assertEqual(
            summary["counts"], {"open": 4, "overdue": 1, "today": 1, "soon": 1, "later": 1}
        )
        self.assertEqual(summary["total_hours"], 29.5)
        text = summary["text"]
        self.assertIn("4 open deadlines", text)
        self.assertIn("1 overdue", text)
        self.assertIn('"Essay draft" (History)', text)
        self.assertNotIn("\n", text)
        plan = summary["plan"]
        self.assertEqual(len(plan), 7)
        self.assertEqual(plan[0]["date"], "2026-03-11")
        today = {entry["title"]: entry["hours"] for entry in plan[0]["items"]}
        # Overdue and due-today work lands on today; 6h over 4 days; 20h over 20 days.
        self.assertEqual(
            today,
            {"Essay draft": 2.0, "Lab report": 1.5, "Problem set 4": 1.5, "Final project": 1.0},
        )
        self.assertEqual(plan[0]["total_hours"], 6.0)
        self.assertEqual(plan[3]["date"], "2026-03-14")
        self.assertEqual(plan[3]["total_hours"], 2.5)
        self.assertEqual(plan[4]["total_hours"], 1.0)

    def test_summary_of_empty_store(self) -> None:
        summary = radar.summarize(self.store, NOW)
        self.assertIn("no open deadlines", summary["text"])
        self.assertEqual(summary["plan"], [])
        self.assertIsNone(summary["next"])
        self.assertFalse(self.store.exists())

    def test_plan_finishes_timed_item_the_day_before(self) -> None:
        self.add("Demo", "2026-03-13T10:00", hours=4)
        plan = radar.summarize(self.store, NOW)["plan"]
        self.assertEqual([day["date"] for day in plan], ["2026-03-11", "2026-03-12"])
        self.assertEqual([day["total_hours"] for day in plan], [2.0, 2.0])

    def test_validation_errors(self) -> None:
        bad_inputs: list[tuple[str, str, dict[str, Any]]] = [
            ("", "2026-03-14", {}),
            ("   ", "2026-03-14", {}),
            ("x" * 201, "2026-03-14", {}),
            ("Two\nlines", "2026-03-14", {}),
            ("Title", "2026-02-30", {}),
            ("Title", "14/03/2026", {}),
            ("Title", "2026-03-14T25:00", {}),
            ("Title", "tomorrow", {}),
            ("Title", "2026-03-14", {"hours": 0}),
            ("Title", "2026-03-14", {"hours": -2}),
            ("Title", "2026-03-14", {"hours": float("nan")}),
            ("Title", "2026-03-14", {"item_id": "Bad Id!"}),
            ("Title", "2026-03-14", {"course": "c" * 81}),
        ]
        for title, due, extra in bad_inputs:
            with self.subTest(title=title[:12], due=due, extra=extra):
                with self.assertRaises(radar.DeadlineError) as caught:
                    self.add(title, due, **extra)
                self.assertEqual(caught.exception.code, "invalid_input")
                self.assertTrue(caught.exception.message)
        self.assertFalse(self.store.exists())
        self.assertEqual(self.add("y" * 200, "2026-03-14").title, "y" * 200)

    def test_duplicates_are_rejected(self) -> None:
        first = self.add("Problem set 4", "2026-03-14")
        with self.assertRaises(radar.DeadlineError) as caught:
            self.add("problem SET 4", "2026-03-14")
        self.assertEqual(caught.exception.code, "duplicate")
        self.assertIn(first.id, caught.exception.message)
        self.add("Quiz", "2026-03-15", item_id="quiz-1")
        with self.assertRaises(radar.DeadlineError) as caught:
            self.add("Another quiz", "2026-03-16", item_id="quiz-1")
        self.assertEqual(caught.exception.code, "duplicate")
        self.assertEqual(len(radar.list_deadlines(self.store, NOW)), 2)

    def test_ids_are_short_and_stable(self) -> None:
        first = self.add("Problem set 4", "2026-03-14")
        radar.remove_deadline(self.store, first.id)
        again = self.add("Problem set 4", "2026-03-14")
        other = self.add("Problem set 4", "2026-03-21")
        self.assertEqual(first.id, again.id)
        self.assertNotEqual(first.id, other.id)
        self.assertRegex(first.id, r"^[0-9a-f]{6}$")

    def test_corrupt_store_is_reported_and_kept(self) -> None:
        self.store.parent.mkdir(parents=True)
        samples = [
            b"{not json",
            b"\xff\xfe\x00",
            b"[]",
            b'{"version": 1}',
            b'{"version": 99, "items": []}',
            b'{"version": 1, "items": [{"id": "a1", "title": "T", "due": "nonsense"}]}',
            b'{"version":1,"items":[{"id":"a1","title":"T","due":"2026-03-14","hours":"x"}]}',
            b'{"version": 1, "items": ["text"]}',
        ]
        for sample in samples:
            with self.subTest(sample=sample):
                self.store.write_bytes(sample)
                for action in ("list", "add", "summary"):
                    with self.assertRaises(radar.DeadlineError) as caught:
                        if action == "list":
                            radar.list_deadlines(self.store, NOW)
                        elif action == "add":
                            self.add("New item", "2026-03-14")
                        else:
                            radar.summarize(self.store, NOW)
                    self.assertEqual(caught.exception.code, "corrupt_store")
                    self.assertIn("left untouched", caught.exception.message)
                self.assertEqual(self.store.read_bytes(), sample)

    def test_atomic_write_leaves_no_temp_file(self) -> None:
        self.seed()
        radar.mark_done(self.store, radar.list_deadlines(self.store, NOW)[0]["id"], NOW)
        self.assertEqual([path.name for path in self.store.parent.iterdir()], ["deadlines.json"])
        before = self.store.read_bytes()
        with mock.patch.object(radar.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                self.add("Will not be stored", "2026-03-20")
        self.assertEqual([path.name for path in self.store.parent.iterdir()], ["deadlines.json"])
        self.assertEqual(self.store.read_bytes(), before)

    def test_store_path_resolution(self) -> None:
        home = self.directory / "home"
        with mock.patch.object(radar.Path, "home", return_value=home):
            self.assertEqual(
                radar.resolve_store_path(), home / ".hermes" / "deadline-radar" / "deadlines.json"
            )
        hermes = self.directory / "hermes-home"
        with mock.patch.dict(os.environ, {"HERMES_HOME": str(hermes)}):
            self.assertEqual(
                radar.resolve_store_path(), hermes / "deadline-radar" / "deadlines.json"
            )
            with mock.patch.dict(os.environ, {"DEADLINE_RADAR_FILE": str(self.store)}):
                self.assertEqual(radar.resolve_store_path(), self.store)

    def test_timezone_and_clock_overrides(self) -> None:
        self.assertEqual(radar.resolve_timezone()[0], "UTC")
        with mock.patch.dict(os.environ, {"TZ": "Not/AZone"}):
            self.assertEqual(radar.resolve_timezone()[0], "UTC")
        with mock.patch.dict(os.environ, {"TZ": "UTC", "DEADLINE_RADAR_TZ": "Not/AZone"}):
            with self.assertRaises(radar.DeadlineError):
                radar.resolve_timezone()
        with mock.patch.dict(os.environ, {"DEADLINE_RADAR_TZ": "UTC"}):
            real = radar.current_time()
            self.assertIsNone(real.tzinfo)
            self.assertEqual((real.second, real.microsecond), (0, 0))
        with mock.patch.dict(os.environ, {"DEADLINE_RADAR_NOW": "2026-03-11"}):
            self.assertEqual(radar.current_time(), datetime(2026, 3, 11))
            self.assertEqual(radar.current_time(NOW_TEXT), NOW)
        with self.assertRaises(radar.DeadlineError):
            radar.current_time("yesterday")


class DeadlineCliTests(StoreCase):
    def json_cli(self, *args: str) -> dict[str, Any]:
        result = self.cli(*args, "--json", "--now", NOW_TEXT)
        self.assertEqual(result.returncode, 0, result.stderr)
        payload: dict[str, Any] = json.loads(result.stdout)
        self.assertIs(payload["ok"], True)
        return payload

    def test_cli_round_trip_with_json(self) -> None:
        added = self.json_cli(
            "add", "Problem set 4", "--due", "2026-03-14", "--course", "Algorithms", "--hours", "6"
        )
        item_id = added["item"]["id"]
        self.assertEqual(added["item"]["urgency"], "soon")
        self.json_cli("add", "Essay draft", "--due", "2026-03-10", "--label", "History")
        self.json_cli("add", "Final project", "--due", "2026-03-30", "--notes", "team of 3")
        listed = self.json_cli("list")
        self.assertEqual(listed["count"], 3)
        self.assertEqual([item["title"] for item in listed["items"]][0], "Essay draft")
        soon = self.json_cli("due-soon", "--days", "3")
        self.assertEqual([item["urgency"] for item in soon["items"]], ["overdue", "soon"])
        summary = self.json_cli("summary")
        self.assertIn("3 open deadlines", summary["text"])
        self.assertEqual(summary["plan"][0]["total_hours"], 1.5)
        self.assertEqual(self.json_cli("done", item_id)["item"]["status"], "done")
        self.assertEqual(self.json_cli("remove", item_id)["item"]["id"], item_id)
        self.assertEqual(self.json_cli("list", "--all")["count"], 2)

    def test_cli_plain_text_output(self) -> None:
        self.cli(
            "add", "Lab report", "--due", "2026-03-11T17:00", "--hours", "1.5", "--now", NOW_TEXT
        )
        result = self.cli("due-soon", "--now", NOW_TEXT)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("1 deadline overdue or due within 3 days", result.stdout)
        self.assertIn("[today  ]", result.stdout)
        self.assertIn("Lab report - due today, ~1.5h", result.stdout)
        summary = self.cli("summary", env={"DEADLINE_RADAR_NOW": NOW_TEXT})
        self.assertIn("Suggested daily plan:", summary.stdout)
        self.assertIn("2026-03-11: 1.5h - Lab report 1.5h", summary.stdout)

    def test_cli_user_errors_exit_2_without_traceback(self) -> None:
        cases: list[tuple[str, ...]] = [
            ("add", "Title", "--due", "2026-13-01"),
            ("add", "", "--due", "2026-03-14"),
            ("add", "x" * 201, "--due", "2026-03-14"),
            ("done", "nope00"),
            ("remove", "nope00"),
            ("due-soon", "--days", "-4"),
            ("list", "--now", "not-a-date"),
            ("add", "No due date"),
            ("frobnicate",),
        ]
        for case in cases:
            with self.subTest(case=case[:2]):
                result = self.cli(*case)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertTrue(result.stderr.strip())
        failed = self.cli("add", "Title", "--due", "2026-13-01", "--json")
        payload = json.loads(failed.stdout)
        self.assertIs(payload["ok"], False)
        self.assertEqual(payload["error"]["code"], "invalid_input")
        self.assertIn("2026-13-01", payload["error"]["message"])
        bad_zone = self.cli("list", env={"DEADLINE_RADAR_TZ": "Not/AZone"})
        self.assertEqual(bad_zone.returncode, 2)
        self.assertNotIn("Traceback", bad_zone.stderr)

    def test_cli_corrupt_store_exits_2_and_keeps_file(self) -> None:
        self.store.parent.mkdir(parents=True)
        self.store.write_text("{broken", encoding="utf-8")
        for case in (("list",), ("add", "Title", "--due", "2026-03-14"), ("summary",)):
            result = self.cli(*case, "--json", "--now", NOW_TEXT)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn("Traceback", result.stderr)
            self.assertEqual(json.loads(result.stdout)["error"]["code"], "corrupt_store")
        self.assertEqual(self.store.read_text(encoding="utf-8"), "{broken")

    def test_cli_uses_hermes_home_by_default(self) -> None:
        hermes = self.directory / "hermes-home"
        result = self.cli(
            "add", "Title", "--due", "2026-03-14", "--now", NOW_TEXT,
            env={"DEADLINE_RADAR_FILE": "", "HERMES_HOME": str(hermes)},
        )  # fmt: skip
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((hermes / "deadline-radar" / "deadlines.json").is_file())


class DeadlineAdapterTests(StoreCase):
    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.dict(
            os.environ, {"DEADLINE_RADAR_FILE": str(self.store), "DEADLINE_RADAR_NOW": NOW_TEXT}
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def call(self, name: str, args: Any) -> dict[str, Any]:
        tools = {tool.name: tool for tool in deadline_tools.SKILL.tools}
        raw = tools[name].handler(args, task_id="t-1")
        self.assertIsInstance(raw, str)
        payload: dict[str, Any] = json.loads(raw)
        return payload

    def test_skill_contract(self) -> None:
        skill = deadline_tools.SKILL
        self.assertEqual(skill.name, "deadline_radar")
        self.assertTrue(skill.summary)
        self.assertEqual(
            [tool.name for tool in skill.tools],
            ["deadline_add", "deadline_list", "deadline_due_soon", "deadline_done"],
        )
        for tool in skill.tools:
            schema = tool.schema()
            self.assertEqual(schema["parameters"]["type"], "object")
            self.assertTrue(schema["description"])
            self.assertTrue(callable(tool.handler))
        self.assertNotIn(str(SCRIPT.parent), sys.path)

    def test_tools_round_trip(self) -> None:
        added = self.call(
            "deadline_add", {"title": "Problem set 4", "due": "2026-03-14", "hours": "6"}
        )
        self.assertIs(added["ok"], True)
        self.assertEqual(added["item"]["hours"], 6.0)
        self.call(
            "deadline_add", {"title": "Essay draft", "due": "2026-03-10", "course": "History"}
        )
        self.call("deadline_add", {"title": "Final project", "due": "2026-03-30"})
        listed = self.call("deadline_list", {})
        self.assertEqual((listed["ok"], listed["count"]), (True, 3))
        soon = self.call("deadline_due_soon", {"days": 3})
        self.assertEqual([item["urgency"] for item in soon["items"]], ["overdue", "soon"])
        self.assertIn("3 open deadlines", soon["summary"])
        self.assertEqual(self.call("deadline_due_soon", {})["days"], 3)
        done = self.call("deadline_done", {"id": added["item"]["id"]})
        self.assertEqual(done["item"]["status"], "done")
        self.assertEqual(self.call("deadline_list", {})["count"], 2)

    def test_tool_failures_return_ok_false(self) -> None:
        bad_calls: list[tuple[str, Any, str]] = [
            ("deadline_add", {"title": "Title", "due": "next week"}, "invalid_input"),
            ("deadline_add", {"due": "2026-03-14"}, "invalid_input"),
            ("deadline_add", {"title": "T", "due": "2026-03-14", "hours": "many"}, "invalid_input"),
            ("deadline_add", {}, "invalid_input"),
            ("deadline_add", None, "invalid_input"),
            ("deadline_done", {"id": "nope00"}, "not_found"),
            ("deadline_done", {}, "invalid_input"),
        ]
        for name, args, code in bad_calls:
            with self.subTest(name=name, args=args):
                payload = self.call(name, args)
                self.assertIs(payload["ok"], False)
                self.assertEqual(payload["error"]["code"], code)
                self.assertTrue(payload["error"]["message"])
        self.store.parent.mkdir(parents=True, exist_ok=True)
        self.store.write_text("{broken", encoding="utf-8")
        for name in ("deadline_list", "deadline_due_soon"):
            payload = self.call(name, {})
            self.assertEqual((payload["ok"], payload["error"]["code"]), (False, "corrupt_store"))

    def test_tools_degrade_when_skill_or_disk_is_unavailable(self) -> None:
        with mock.patch.object(deadline_tools, "script_candidates", return_value=[]):
            payload = self.call("deadline_list", {})
        self.assertEqual((payload["ok"], payload["error"]["code"]), (False, "skill_unavailable"))
        module = deadline_tools.load_skill_module()
        with mock.patch.object(module, "save_store", side_effect=PermissionError("read-only")):
            payload = self.call("deadline_add", {"title": "Title", "due": "2026-03-14"})
        self.assertEqual((payload["ok"], payload["error"]["code"]), (False, "store_unavailable"))
        with mock.patch.object(module, "load_store", side_effect=RuntimeError("boom")):
            payload = self.call("deadline_list", {})
        self.assertEqual((payload["ok"], payload["error"]["code"]), (False, "internal_error"))


class SelfContainmentTests(unittest.TestCase):
    def files(self) -> list[Path]:
        found = sorted(
            path
            for path in REPOSITORY.rglob("*")
            if path.is_file() and "__pycache__" not in path.parts
        )
        self.assertTrue(found)
        return found

    def test_layout_matches_a_skill_tap(self) -> None:
        names = {path.relative_to(REPOSITORY).as_posix() for path in self.files()}
        self.assertEqual(
            names,
            {
                "LICENSE",
                "README.md",
                "skills/deadline-radar/SKILL.md",
                "skills/deadline-radar/scripts/deadline_radar.py",
            },
        )
        self.assertFalse([path for path in REPOSITORY.rglob("*") if path.is_symlink()])

    def test_text_is_ascii_without_personal_data_or_absolute_paths(self) -> None:
        email = re.compile(rb"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+")
        for path in self.files():
            data = path.read_bytes()
            with self.subTest(path=path.name):
                self.assertTrue(data.isascii(), "non-ASCII byte found")
                self.assertIsNone(email.search(data), "email-like text found")
                for marker in (b"/Users", b"/home", b"C:\\"):
                    self.assertNotIn(marker, data)
                self.assertNotIn(b"\r", data)

    def test_script_imports_only_the_standard_library(self) -> None:
        tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
        modules: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                self.assertEqual(node.level, 0, "relative import found")
                self.assertIsNotNone(node.module)
                modules.add(str(node.module).split(".")[0])
        self.assertIn("json", modules)
        self.assertEqual(modules - set(sys.stdlib_module_names), set())

    def test_skill_frontmatter_has_the_hermes_fields(self) -> None:
        text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\n"))
        front, _, body = text[4:].partition("\n---\n")
        for line in (
            "name: deadline-radar",
            "version: 1.0.0",
            "license: MIT",
            "platforms: [linux, macos, windows]",
            "metadata:",
            "  hermes:",
            "    category: productivity",
        ):
            self.assertIn(line, front.splitlines())
        self.assertRegex(front, r"(?m)^description: \".{20,200}\"$")
        self.assertRegex(front, r"(?m)^    tags: \[.+\]$")
        self.assertIn("scripts/deadline_radar.py", body)
        for heading in ("## When to Use", "## Quick Reference", "## Safety"):
            self.assertIn(heading, body)
        self.assertIn("MIT License", (REPOSITORY / "LICENSE").read_text(encoding="utf-8"))
        self.assertIn(
            "hermes skills tap add", (REPOSITORY / "README.md").read_text(encoding="utf-8")
        )


class AssistantClockTests(StoreCase):
    """Coverage F7 (T-SKILL-04): the chat tools give the skill the assistant's clock in
    A3_TIMEZONE, the clock the briefing, recap and watcher give it, so both agree on what is
    due today. On its own the skill reads DEADLINE_RADAR_TZ, then TZ, then UTC, and nothing
    in the deployment sets either."""

    def test_the_tools_and_the_proactive_jobs_agree_on_today(self) -> None:
        from datetime import UTC
        from zoneinfo import ZoneInfo

        from a3_assistant import calendar_tools, proactive

        zone = ZoneInfo("America/Los_Angeles")
        # 17:00 in Los Angeles is 01:00 UTC of the next day.
        now = datetime(2026, 3, 11, 17, 0, tzinfo=zone).astimezone(UTC)
        env = {"DEADLINE_RADAR_FILE": str(self.store), "A3_TIMEZONE": "America/Los_Angeles"}
        created = datetime(2026, 3, 10, 9, 0)
        radar.add_deadline(self.store, "Lab report", "2026-03-11T20:00", now=created)
        radar.add_deadline(self.store, "Poster", "2026-03-12T09:00", now=created)
        tools = {tool.name: tool for tool in deadline_tools.SKILL.tools}
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(calendar_tools, "current_time", return_value=now),
        ):
            chat = json.loads(tools["deadline_due_soon"].handler({"days": 3}, task_id="t-1"))
            listed = json.loads(tools["deadline_list"].handler({}, task_id="t-1"))
            live = proactive.LiveSources(env, zone).deadlines(now, 3)
        self.assertIs(chat["ok"], True)
        urgency = {item["title"]: item["urgency"] for item in chat["items"]}
        self.assertEqual(urgency, {"Lab report": "today", "Poster": "soon"})
        self.assertEqual({item["title"]: item["urgency"] for item in listed["items"]}, urgency)
        self.assertEqual({item.title: item.urgency for item in live}, urgency)

    def test_the_skill_s_fixed_clock_still_wins(self) -> None:
        env = {"DEADLINE_RADAR_FILE": str(self.store), "DEADLINE_RADAR_NOW": NOW_TEXT}
        self.add("Lab report", "2026-03-11T17:00")
        module = deadline_tools.load_skill_module()
        with mock.patch.dict(os.environ, env):
            self.assertEqual(deadline_tools.tool_now(module), NOW)


if __name__ == "__main__":
    unittest.main()
