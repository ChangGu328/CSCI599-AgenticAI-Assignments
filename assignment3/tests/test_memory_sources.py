"""The a3_memory plugin records the source platform of every memory write (T-MEM-07, offline).

Everything here runs against a temporary directory that stands in for HERMES_HOME.
``FakeMemoryTool`` and ``FakeContext`` are test doubles of the Hermes built-in memory tool
and of the plugin context; they are not evidence of live Hermes behaviour.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import a3_memory  # noqa: E402
from a3_memory import hooks, sources  # noqa: E402

BASE = datetime(2026, 11, 17, 8, 0, tzinfo=UTC).timestamp()
DELIMITER = "\n" + chr(0xA7) + "\n"
OWN_FILES = (
    "a3_memory/__init__.py",
    "a3_memory/plugin.yaml",
    "a3_memory/sources.py",
    "a3_memory/hooks.py",
    "tests/test_memory_sources.py",
)

FACT_KICKOFF = "The Lanternfish kickoff is on Thursday at 14:00 in the tide lab."
FACT_UNITS = "Prefers metric units and Celsius in every answer."
FACT_REVIEW = "The sensor review moved to the first Monday of December."


class FakeClock:
    def __init__(self, now: float = BASE) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class FakeContext:
    """Records what the plugin registers; optionally answers the session helpers."""

    def __init__(
        self, surface: str | None = None, cron: object = None, broken: bool = False
    ) -> None:
        self.hooks: list[tuple[str, Any]] = []
        self.tools: list[dict[str, Any]] = []
        self.surface = surface
        self.cron = cron
        self.broken = broken
        self.surface_calls = 0

    def register_hook(self, hook_name: str, callback: Any, **kwargs: Any) -> None:
        self.hooks.append((hook_name, callback))

    def register_tool(self, **kwargs: Any) -> None:
        self.tools.append(kwargs)

    def session_surface(self) -> str:
        self.surface_calls += 1
        if self.broken or self.surface is None:
            raise RuntimeError("no session surface in this test double")
        return self.surface

    def current_cron_execution(self) -> object:
        if self.broken:
            raise RuntimeError("no cron identity in this test double")
        return self.cron


class BareContext:
    """A context without the session helpers at all."""


class FakeMemoryTool:
    """Test double of the Hermes built-in ``memory`` tool (v0.22.7 result shapes).

    It keeps entries in ``memories/MEMORY.md`` and ``memories/USER.md`` joined by the Hermes
    delimiter and answers with the JSON fields the real tool returns. ``detail=False``
    leaves out the before/after fields, to exercise the fallbacks of the plugin.
    """

    def __init__(self, home: Path, detail: bool = True) -> None:
        self.home = home
        self.detail = detail

    def path(self, target: str) -> Path:
        return self.home / "memories" / ("USER.md" if target == "user" else "MEMORY.md")

    def entries(self, target: str) -> list[str]:
        path = self.path(target)
        if not path.exists():
            return []
        parts = (part.strip() for part in path.read_text(encoding="utf-8").split(DELIMITER))
        return [part for part in parts if part]

    def store(self, target: str, entries: list[str]) -> None:
        path = self.path(target)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(DELIMITER.join(entries), encoding="utf-8")

    @staticmethod
    def _find(entries: list[str], old_text: str) -> int | None:
        matches = [i for i, entry in enumerate(entries) if old_text and old_text in entry]
        return matches[0] if len(matches) == 1 else None

    def call(self, args: dict[str, Any]) -> str:
        target = args.get("target", "memory")
        working = self.entries(target)
        result: dict[str, Any] = {"success": True, "done": True, "target": target}
        operations = args.get("operations")
        if operations:
            patched: dict[int, str] = {}
            produced: dict[int, str] = {}
            removed: dict[int, str] = {}
            for index, op in enumerate(operations, 1):
                content = op.get("content") or op.get("new_text") or ""
                if op.get("action") == "add":
                    if content.strip() not in working:
                        working.append(content.strip())
                    continue
                found = self._find(working, op.get("old_text") or "")
                if found is None:
                    return json.dumps({"success": False, "error": f"Operation {index}: no match"})
                before = working[found]
                if op.get("action") == "patch":
                    working[found] = before.replace(op["old_text"], content, 1)
                    patched[index], produced[index] = before, working[found]
                else:
                    del working[found]
                    removed[index] = before
            result["message"] = f"Applied {len(operations)} operation(s)."
            if self.detail and patched:
                result["patched_entries"] = patched
                result["patched_entries_after"] = produced
            if self.detail and removed:
                result["removed_entries"] = removed
        else:
            action = args.get("action")
            content = args.get("content") or args.get("new_text") or ""
            if action == "add":
                if content.strip() in working:
                    result["message"] = "Entry already exists (no duplicate added)."
                else:
                    working.append(content.strip())
                    result["message"] = "Entry added."
            else:
                found = self._find(working, args.get("old_text") or "")
                if found is None:
                    return json.dumps({"success": False, "error": "No entry matched."})
                before = working[found]
                if action == "patch":
                    working[found] = before.replace(args["old_text"], content, 1)
                    result["message"] = "Entry patched."
                    if self.detail:
                        result["patched_entry_before"] = before
                        result["patched_entry_after"] = working[found]
                else:
                    del working[found]
                    result["message"] = "Entry removed."
                    if self.detail:
                        result["removed_entry"] = before
        self.store(target, working)
        return json.dumps(result)


def batch(target: str, *operations: dict[str, Any]) -> dict[str, Any]:
    return {"target": target, "operations": list(operations)}


def ledger_lines(home: Path) -> list[dict[str, Any]]:
    raw = sources.ledger_path(home).read_text(encoding="utf-8")
    return [json.loads(line) for line in raw.splitlines() if line.strip()]


class PluginCase(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name) / "hermes-home"
        self.home.mkdir()
        environment = mock.patch.dict(os.environ, {"HERMES_HOME": str(self.home)})
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop(hooks.CONTEXT_ENV, None)
        self.clock = FakeClock()
        self.ctx = FakeContext()
        self.tool = FakeMemoryTool(self.home)
        self.plugin = hooks.MemoryHooks(self.ctx, home=self.home, clock=self.clock)

    def start(self, session: str, platform: str) -> None:
        self.plugin.on_session_start(session_id=session, model="test-model", platform=platform)

    def turn(self, session: str, platform: str) -> str | None:
        return self.plugin.pre_llm_call(
            session_id=session,
            task_id="task",
            turn_id="turn",
            user_message="hello",
            conversation_history=[],
            is_first_turn=True,
            model="test-model",
            platform=platform,
            parent_session_id="",
            sender_id="",
        )

    def write(
        self, session: str, args: dict[str, Any], plugin: hooks.MemoryHooks | None = None
    ) -> dict[str, Any]:
        result = self.tool.call(args)
        parsed: dict[str, Any] = json.loads(result)
        (plugin or self.plugin).post_tool_call(
            tool_name="memory",
            args=args,
            result=result,
            task_id="task",
            session_id=session,
            tool_call_id="call",
            turn_id="turn",
            api_request_id="",
            duration_ms=3,
            status="ok" if parsed.get("success") else "error",
            error_type=None if parsed.get("success") else "tool_error",
            error_message=None,
            middleware_trace=[],
        )
        return parsed

    def ask(self, query: str | None = None) -> list[dict[str, Any]]:
        args: dict[str, Any] = {} if query is None else {"query": query}
        answer = json.loads(self.plugin.memory_sources(args, task_id="task"))
        self.assertIs(answer["ok"], True)
        entries: list[dict[str, Any]] = answer["entries"]
        return entries


class RegistrationTests(unittest.TestCase):
    def test_register_adds_three_hooks_and_one_tool(self) -> None:
        ctx = FakeContext()
        a3_memory.register(ctx)
        self.assertEqual([name for name, _ in ctx.hooks], list(hooks.HOOK_NAMES))
        for _, callback in ctx.hooks:
            self.assertTrue(callable(callback))
        self.assertEqual(len(ctx.tools), 1)
        tool = ctx.tools[0]
        self.assertEqual(tool["name"], "memory_sources")
        self.assertEqual(tool["toolset"], "a3_memory")
        self.assertTrue(callable(tool["handler"]))
        self.assertTrue(tool["description"])
        schema = tool["schema"]
        self.assertEqual(schema["name"], "memory_sources")
        self.assertEqual(schema["parameters"]["type"], "object")
        self.assertEqual(schema["parameters"]["properties"]["query"]["type"], "string")
        self.assertEqual(schema["parameters"]["required"], [])
        json.dumps(schema)

    def test_register_survives_a_context_that_refuses_everything(self) -> None:
        class Refusing:
            def register_hook(self, *args: Any, **kwargs: Any) -> None:
                raise RuntimeError("refused")

            def register_tool(self, **kwargs: Any) -> None:
                raise RuntimeError("refused")

        a3_memory.register(Refusing())

    def test_plugin_manifest_names_the_plugin(self) -> None:
        text = (ROOT / "a3_memory" / "plugin.yaml").read_text(encoding="utf-8")
        fields = dict(line.split(": ", 1) for line in text.splitlines() if ": " in line)
        self.assertEqual(fields["name"], "a3_memory")
        self.assertEqual(fields["name"], a3_memory.PLUGIN_NAME)
        self.assertTrue(fields["version"])
        self.assertGreater(len(fields["description"]), 20)

    def test_package_uses_only_relative_self_imports(self) -> None:
        # Hermes loads a plugin under its own module name, so an absolute import of
        # "a3_memory" (or of the other plugin) inside the package fails at load time.
        package = Path(a3_memory.__file__).resolve().parent
        checked = sorted(package.glob("*.py"))
        self.assertEqual(len(checked), 3)
        for source in checked:
            for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
                with self.subTest(file=source.name):
                    if isinstance(node, ast.ImportFrom) and node.level == 0:
                        self.assertFalse((node.module or "").startswith(("a3_", "hermes")))
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            self.assertFalse(alias.name.startswith(("a3_", "hermes")))

    def test_package_imports_only_the_standard_library(self) -> None:
        package = Path(a3_memory.__file__).resolve().parent
        modules: set[str] = set()
        for source in sorted(package.glob("*.py")):
            for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    modules.update(alias.name.split(".")[0] for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    modules.add((node.module or "").split(".")[0])
        self.assertEqual(modules - set(sys.stdlib_module_names), set())

    def test_plugin_loads_under_a_different_module_name(self) -> None:
        package = Path(a3_memory.__file__).resolve().parent
        name = "a3_probe_memory_plugin_under_other_name"
        spec = importlib.util.spec_from_file_location(
            name, package / "__init__.py", submodule_search_locations=[str(package)]
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        try:
            spec.loader.exec_module(module)
            ctx = FakeContext()
            module.register(ctx)
            self.assertEqual(len(ctx.hooks), 3)
            self.assertEqual(len(ctx.tools), 1)
            with tempfile.TemporaryDirectory() as directory:
                with mock.patch.dict(os.environ, {"HERMES_HOME": directory}):
                    answer = json.loads(ctx.tools[0]["handler"]({"query": "x"}))
                self.assertEqual(answer, {"entries": [], "ok": True})
                self.assertEqual(module.describe(directory)["plugin"], "a3_memory")
        finally:
            for loaded in [n for n in sys.modules if n.startswith(name)]:
                del sys.modules[loaded]

    def test_own_files_are_ascii(self) -> None:
        for relative in OWN_FILES:
            with self.subTest(file=relative):
                self.assertTrue((ROOT / relative).read_bytes().isascii())

    def test_adapted_file_starts_with_the_attribution_line(self) -> None:
        first = (ROOT / "a3_memory" / "sources.py").read_text(encoding="utf-8").splitlines()[0]
        self.assertTrue(first.startswith("# Adapted from https://"))
        self.assertIn(" - ", first)


class PlatformRecordTests(PluginCase):
    def test_memory_record_carries_the_source_platform(self) -> None:
        self.start("tg-1", "telegram")
        self.turn("tg-1", "telegram")
        self.turn("web-1", "api_server")
        self.start("cron_job_20261117", "cron")
        self.write("tg-1", batch("memory", {"action": "add", "content": FACT_KICKOFF}))
        self.write("web-1", {"action": "add", "target": "user", "content": FACT_UNITS})
        self.write("cron_job_20261117", batch("memory", {"action": "add", "content": FACT_REVIEW}))

        rows = ledger_lines(self.home)
        self.assertEqual([row["platform"] for row in rows], ["telegram", "web_ui", "cron"])
        self.assertEqual([row["platform_raw"] for row in rows], ["telegram", "api_server", "cron"])
        self.assertEqual([row["target"] for row in rows], ["memory", "user", "memory"])
        self.assertEqual([row["action"] for row in rows], ["add", "add", "add"])
        self.assertEqual([row["origin_platform"] for row in rows], ["telegram", "web_ui", "cron"])
        for row, fact, session in zip(
            rows,
            (FACT_KICKOFF, FACT_UNITS, FACT_REVIEW),
            ("tg-1", "web-1", "cron_job_20261117"),
            strict=True,
        ):
            self.assertEqual(row["entry_sha256"], sources.entry_sha256(fact))
            self.assertEqual(row["session_id_hash"], sources.session_hash(session))
            self.assertEqual(len(row["session_id_hash"]), 12)
            self.assertNotIn(session, json.dumps(row))
            self.assertEqual(row["label"], fact[:40])
            self.assertEqual(row["ts"], "2026-11-17T08:00:00.000000Z")
            self.assertNotIn("previous_sha256", row)
        self.assertEqual(self.plugin.records_written, 3)
        self.assertEqual(self.plugin.failures, 0)

    def test_cli_and_tui_are_one_platform_and_other_names_are_kept(self) -> None:
        self.assertEqual(sources.normalise_platform("cli"), ("cli", "cli"))
        self.assertEqual(sources.normalise_platform("tui"), ("cli", "tui"))
        self.assertEqual(sources.normalise_platform("Telegram"), ("telegram", "Telegram"))
        self.assertEqual(sources.normalise_platform("api_server"), ("web_ui", "api_server"))
        self.assertEqual(sources.normalise_platform("cron"), ("cron", "cron"))
        self.assertEqual(sources.normalise_platform("discord"), ("discord", "discord"))
        self.assertEqual(sources.normalise_platform("odd name!"), ("odd_name_", "odd name!"))
        self.assertEqual(sources.normalise_platform(""), ("unknown", ""))
        self.assertEqual(sources.normalise_platform(None), ("unknown", ""))
        self.assertEqual(sources.normalise_platform(17), ("unknown", ""))
        self.assertLessEqual(len(sources.normalise_platform("x" * 500)[0]), 32)

    def test_batch_shape_add_patch_remove(self) -> None:
        self.turn("tg-1", "telegram")
        self.write(
            "tg-1",
            batch(
                "memory",
                {"action": "add", "content": FACT_KICKOFF},
                {"action": "add", "content": FACT_REVIEW},
            ),
        )
        self.turn("web-1", "api_server")
        parsed = self.write(
            "web-1",
            batch(
                "memory",
                {"action": "patch", "old_text": "Thursday", "content": "Friday"},
                {"action": "remove", "old_text": "sensor review"},
                {"action": "add", "content": FACT_UNITS},
            ),
        )
        self.assertIs(parsed["success"], True)
        rows = ledger_lines(self.home)
        self.assertEqual([row["action"] for row in rows], ["add", "add", "patch", "remove", "add"])
        patched = FACT_KICKOFF.replace("Thursday", "Friday")
        patch_row, remove_row, add_row = rows[2], rows[3], rows[4]
        self.assertEqual(patch_row["platform"], "web_ui")
        self.assertEqual(patch_row["origin_platform"], "telegram")
        self.assertEqual(patch_row["entry_sha256"], sources.entry_sha256(patched))
        self.assertEqual(patch_row["previous_sha256"], sources.entry_sha256(FACT_KICKOFF))
        self.assertEqual(patch_row["label"], patched[:40])
        self.assertEqual(remove_row["platform"], "web_ui")
        self.assertEqual(remove_row["origin_platform"], "telegram")
        self.assertEqual(remove_row["entry_sha256"], sources.entry_sha256(FACT_REVIEW))
        self.assertEqual(remove_row["previous_sha256"], sources.entry_sha256(FACT_REVIEW))
        self.assertEqual(add_row["origin_platform"], "web_ui")
        self.assertEqual(self.tool.entries("memory"), [patched, FACT_UNITS])

    def test_legacy_single_operation_shape_add_patch_remove(self) -> None:
        self.turn("cli-1", "cli")
        self.write("cli-1", {"action": "add", "target": "memory", "content": FACT_KICKOFF})
        self.write("cli-1", {"action": "add", "content": FACT_REVIEW})
        self.turn("tg-1", "telegram")
        self.write(
            "tg-1",
            {"action": "patch", "target": "memory", "old_text": "14:00", "new_text": "15:30"},
        )
        self.write("tg-1", {"action": "remove", "target": "memory", "old_text": "sensor review"})
        rows = ledger_lines(self.home)
        self.assertEqual([row["action"] for row in rows], ["add", "add", "patch", "remove"])
        self.assertEqual([row["platform"] for row in rows], ["cli", "cli", "telegram", "telegram"])
        self.assertEqual([row["origin_platform"] for row in rows], ["cli"] * 4)
        patched = FACT_KICKOFF.replace("14:00", "15:30")
        self.assertEqual(rows[2]["entry_sha256"], sources.entry_sha256(patched))
        self.assertEqual(rows[2]["previous_sha256"], sources.entry_sha256(FACT_KICKOFF))
        self.assertEqual(rows[3]["entry_sha256"], sources.entry_sha256(FACT_REVIEW))
        self.assertEqual(rows[3]["label"], FACT_REVIEW[:40])

    def test_patch_keeps_the_origin_platform_across_a_chain(self) -> None:
        self.turn("tg-1", "telegram")
        self.write("tg-1", batch("memory", {"action": "add", "content": FACT_KICKOFF}))
        self.turn("web-1", "api_server")
        self.write(
            "web-1", batch("memory", {"action": "patch", "old_text": "Thursday", "content": "Fri"})
        )
        self.start("cron_job_2", "cron")
        self.write(
            "cron_job_2", batch("memory", {"action": "patch", "old_text": "14:00", "content": "9"})
        )
        rows = ledger_lines(self.home)
        self.assertEqual([row["platform"] for row in rows], ["telegram", "web_ui", "cron"])
        self.assertEqual([row["origin_platform"] for row in rows], ["telegram"] * 3)
        self.assertEqual(rows[2]["previous_sha256"], rows[1]["entry_sha256"])
        (entry,) = self.ask("kickoff")
        self.assertEqual(entry["platform"], "cron")
        self.assertEqual(entry["origin_platform"], "telegram")

    def test_patch_and_remove_fall_back_when_the_result_has_no_entry_text(self) -> None:
        self.tool = FakeMemoryTool(self.home, detail=False)
        self.turn("tg-1", "telegram")
        self.write("tg-1", batch("memory", {"action": "add", "content": FACT_KICKOFF}))
        self.write("tg-1", batch("memory", {"action": "add", "content": FACT_REVIEW}))
        self.turn("web-1", "api_server")
        self.write(
            "web-1",
            batch("memory", {"action": "patch", "old_text": "Thursday", "content": "Saturday"}),
        )
        patched = FACT_KICKOFF.replace("Thursday", "Saturday")
        rows = ledger_lines(self.home)
        # The new entry is found by re-reading the memory file; the previous one is the only
        # entry the ledger still holds that the file no longer has.
        self.assertEqual(rows[2]["entry_sha256"], sources.entry_sha256(patched))
        self.assertEqual(rows[2]["previous_sha256"], sources.entry_sha256(FACT_KICKOFF))
        self.assertEqual(rows[2]["origin_platform"], "telegram")
        self.write("web-1", {"action": "remove", "target": "memory", "old_text": "sensor review"})
        rows = ledger_lines(self.home)
        self.assertEqual(rows[3]["action"], "remove")
        self.assertEqual(rows[3]["entry_sha256"], sources.entry_sha256(FACT_REVIEW))
        self.assertEqual(rows[3]["label"], FACT_REVIEW[:40])
        self.assertEqual(rows[3]["origin_platform"], "telegram")

    def test_a_fact_told_again_keeps_its_origin_and_a_re_added_fact_starts_anew(self) -> None:
        self.turn("tg-1", "telegram")
        self.write("tg-1", batch("memory", {"action": "add", "content": FACT_UNITS}))
        self.turn("web-1", "api_server")
        self.write("web-1", {"action": "add", "target": "memory", "content": FACT_UNITS})
        rows = ledger_lines(self.home)
        self.assertEqual(rows[1]["platform"], "web_ui")
        self.assertEqual(rows[1]["origin_platform"], "telegram")
        self.write("web-1", batch("memory", {"action": "remove", "old_text": "metric units"}))
        self.assertEqual(self.ask(), [])
        self.write("web-1", batch("memory", {"action": "add", "content": FACT_UNITS}))
        rows = ledger_lines(self.home)
        self.assertEqual(rows[3]["origin_platform"], "web_ui")
        (entry,) = self.ask()
        self.assertEqual(entry["platform"], "web_ui")

    def test_same_text_in_both_stores_is_tracked_per_target(self) -> None:
        self.turn("tg-1", "telegram")
        self.write("tg-1", batch("memory", {"action": "add", "content": FACT_UNITS}))
        self.turn("web-1", "api_server")
        self.write("web-1", batch("user", {"action": "add", "content": FACT_UNITS}))
        entries = {entry["target"]: entry for entry in self.ask("celsius")}
        self.assertEqual(entries["memory"]["platform"], "telegram")
        self.assertEqual(entries["user"]["platform"], "web_ui")
        self.assertEqual(entries["user"]["origin_platform"], "web_ui")


class UnknownPlatformTests(PluginCase):
    def test_unknown_session_is_recorded_as_unknown(self) -> None:
        self.write("never-seen", batch("memory", {"action": "add", "content": FACT_KICKOFF}))
        (row,) = ledger_lines(self.home)
        self.assertEqual(row["platform"], "unknown")
        self.assertEqual(row["platform_raw"], "")
        self.assertEqual(row["origin_platform"], "unknown")
        self.assertEqual(self.ctx.surface_calls, 1)
        self.assertEqual(self.plugin.failures, 0)

    def test_unknown_session_uses_the_session_surface_when_available(self) -> None:
        ctx = FakeContext(surface="telegram")
        plugin = hooks.MemoryHooks(ctx, home=self.home, clock=self.clock)
        self.write(
            "never-seen", batch("memory", {"action": "add", "content": FACT_KICKOFF}), plugin
        )
        self.write("never-seen", batch("memory", {"action": "add", "content": FACT_UNITS}), plugin)
        rows = ledger_lines(self.home)
        self.assertEqual([row["platform"] for row in rows], ["telegram", "telegram"])
        # The answer is remembered, so the context is asked once per session.
        self.assertEqual(ctx.surface_calls, 1)

    def test_unknown_session_inside_a_cron_execution_is_cron(self) -> None:
        ctx = FakeContext(surface="", cron=object())
        plugin = hooks.MemoryHooks(ctx, home=self.home, clock=self.clock)
        self.write(
            "never-seen", batch("memory", {"action": "add", "content": FACT_KICKOFF}), plugin
        )
        (row,) = ledger_lines(self.home)
        self.assertEqual(row["platform"], "cron")

    def test_empty_platform_in_a_hook_does_not_hide_the_surface(self) -> None:
        ctx = FakeContext(surface="api_server")
        plugin = hooks.MemoryHooks(ctx, home=self.home, clock=self.clock)
        plugin.on_session_start(session_id="web-1", model="m", platform="")
        plugin.pre_llm_call(session_id="web-1", platform="")
        self.write("web-1", batch("memory", {"action": "add", "content": FACT_KICKOFF}), plugin)
        (row,) = ledger_lines(self.home)
        self.assertEqual(row["platform"], "web_ui")
        self.assertEqual(row["platform_raw"], "api_server")

    def test_a_context_without_helpers_or_with_broken_helpers_gives_unknown(self) -> None:
        for ctx in (BareContext(), FakeContext(broken=True), None):
            with self.subTest(ctx=type(ctx).__name__):
                plugin = hooks.MemoryHooks(ctx, home=self.home, clock=self.clock)
                fact = f"Fact told through {type(ctx).__name__}."
                self.write(
                    "never-seen", batch("memory", {"action": "add", "content": fact}), plugin
                )
                self.assertEqual(ledger_lines(self.home)[-1]["platform"], "unknown")
                self.assertEqual(plugin.failures, 0)

    def test_session_map_is_bounded(self) -> None:
        plugin = hooks.MemoryHooks(self.ctx, home=self.home, clock=self.clock, max_sessions=5)
        for number in range(50):
            plugin.on_session_start(session_id=f"s-{number}", model="m", platform="telegram")
        self.assertEqual(len(plugin.sessions), 5)
        self.assertEqual(plugin.sessions.platform("s-49"), "telegram")
        self.assertEqual(plugin.sessions.platform("s-0"), "")


class FailureTests(PluginCase):
    def test_failed_tool_call_writes_nothing(self) -> None:
        self.turn("tg-1", "telegram")
        parsed = self.write("tg-1", batch("memory", {"action": "remove", "old_text": "absent"}))
        self.assertIs(parsed["success"], False)
        self.assertFalse(sources.ledger_path(self.home).exists())
        self.assertEqual(self.plugin.records_written, 0)

    def test_error_status_blocks_the_record_even_with_a_success_result(self) -> None:
        self.turn("tg-1", "telegram")
        args = batch("memory", {"action": "add", "content": FACT_KICKOFF})
        for status in ("error", "blocked", "ERROR"):
            self.plugin.post_tool_call(
                tool_name="memory",
                args=args,
                result=json.dumps({"success": True}),
                session_id="tg-1",
                status=status,
            )
        self.assertFalse(sources.ledger_path(self.home).exists())

    def test_staged_blocked_and_unreadable_results_write_nothing(self) -> None:
        self.turn("tg-1", "telegram")
        args = batch("memory", {"action": "add", "content": FACT_KICKOFF})
        results: tuple[Any, ...] = (
            json.dumps({"success": True, "staged": True, "pending_id": "p1"}),
            json.dumps({"error": "blocked by a plugin"}),
            json.dumps({"success": False, "error": "over budget"}),
            json.dumps({"success": "yes"}),
            "not json",
            "",
            None,
            ["success"],
            b"\xff\xfe",
        )
        for result in results:
            self.plugin.post_tool_call(
                tool_name="memory", args=args, result=result, session_id="tg-1", status=None
            )
        self.assertFalse(sources.ledger_path(self.home).exists())
        self.assertEqual(self.plugin.failures, 0)

    def test_other_tools_are_ignored(self) -> None:
        self.turn("tg-1", "telegram")
        self.plugin.post_tool_call(
            tool_name="memory_sources",
            args={"action": "add", "content": FACT_KICKOFF},
            result=json.dumps({"success": True}),
            session_id="tg-1",
            status="ok",
        )
        self.assertFalse(sources.ledger_path(self.home).exists())

    def test_a_result_passed_as_a_mapping_with_integer_keys_is_accepted(self) -> None:
        self.turn("tg-1", "telegram")
        self.write("tg-1", batch("memory", {"action": "add", "content": FACT_KICKOFF}))
        patched = FACT_KICKOFF.replace("Thursday", "Sunday")
        self.plugin.post_tool_call(
            tool_name="memory",
            args=batch("memory", {"action": "patch", "old_text": "Thursday", "content": "Sunday"}),
            result={
                "success": True,
                "patched_entries": {1: FACT_KICKOFF},
                "patched_entries_after": {1: patched},
            },
            session_id="tg-1",
        )
        rows = ledger_lines(self.home)
        self.assertEqual(rows[1]["entry_sha256"], sources.entry_sha256(patched))
        self.assertEqual(rows[1]["previous_sha256"], sources.entry_sha256(FACT_KICKOFF))

    def test_callbacks_never_raise_on_garbage(self) -> None:
        garbage: tuple[dict[str, Any], ...] = (
            {},
            {"session_id": object(), "platform": 123, "model": None},
            {"session_id": None, "platform": None},
            {"session_id": ["a"], "platform": {"x": 1}, "tool_name": "memory"},
            {"tool_name": "memory", "args": "not a mapping", "result": '{"success": true}'},
            {"tool_name": "memory", "args": None, "result": {"success": True}},
            {"tool_name": "memory", "args": {"target": 7}, "result": {"success": True}},
            {"tool_name": "memory", "args": {"target": None}, "result": {"success": True}},
            {
                "tool_name": "memory",
                "args": {"target": "memory", "operations": [None, 3, {"action": 9}, {}]},
                "result": {"success": True, "patched_entries": "x", "removed_entries": [1]},
                "status": 5,
            },
            {
                "tool_name": "memory",
                "args": {"operations": [{"action": "patch"}, {"action": "remove"}]},
                "result": '{"success": true}',
                "session_id": chr(0xD800),
            },
            {
                "tool_name": "memory",
                "args": {"action": "add", "content": 42, "target": "user"},
                "result": '{"success": true}',
            },
            {"tool_name": "memory", "args": {"action": "add", "content": "   "}, "result": "{}"},
            {"tool_name": object(), "result": object(), "unexpected": lambda: None},
        )
        for ctx in (self.ctx, FakeContext(broken=True), BareContext(), None, 5):
            plugin = hooks.MemoryHooks(ctx, home=self.home, clock=self.clock)
            for kwargs in garbage:
                with self.subTest(ctx=type(ctx).__name__, keys=sorted(kwargs)):
                    plugin.on_session_start(**kwargs)
                    plugin.on_session_start("positional", 1, **kwargs)
                    context = plugin.pre_llm_call(**kwargs)
                    self.assertTrue(context is None or isinstance(context, str))
                    plugin.pre_llm_call("positional", **kwargs)
                    plugin.post_tool_call(**kwargs)
                    plugin.post_tool_call("positional", **kwargs)
        for row in ledger_lines(self.home) if sources.ledger_path(self.home).exists() else []:
            self.assertIn(row["action"], ("add", "patch", "remove"))

    def test_tool_never_raises_on_garbage_arguments(self) -> None:
        self.turn("tg-1", "telegram")
        self.write("tg-1", batch("memory", {"action": "add", "content": FACT_KICKOFF}))
        arguments: tuple[Any, ...] = (None, "text", 7, [], {"query": 5}, {"query": None})
        for args in arguments:
            with self.subTest(args=repr(args)):
                answer = json.loads(self.plugin.memory_sources(args, extra=object()))
                self.assertIs(answer["ok"], True)
                self.assertEqual(len(answer["entries"]), 1)
        self.assertIs(json.loads(self.plugin.memory_sources())["ok"], True)

    def test_unwritable_ledger_location_is_counted_not_raised(self) -> None:
        # plugin-data is a regular file, so the ledger directory cannot be created.
        (self.home / "plugin-data").write_text("not a directory", encoding="utf-8")
        self.turn("tg-1", "telegram")
        with self.assertLogs("a3_memory", level="WARNING") as captured:
            parsed = self.write("tg-1", batch("memory", {"action": "add", "content": FACT_KICKOFF}))
        self.assertIs(parsed["success"], True)
        self.assertEqual(self.plugin.failures, 1)
        self.assertEqual(self.plugin.records_written, 0)
        logged = "\n".join(captured.output)
        self.assertIn("post_tool_call failed", logged)
        self.assertNotIn("Lanternfish", logged)
        # The memory itself is intact and the entry is reported with an unknown source.
        (entry,) = self.ask()
        self.assertEqual(entry["platform"], sources.UNKNOWN_SOURCE)
        self.assertIsNone(self.turn("tg-1", "telegram"))

    def test_home_that_does_not_exist_reads_as_empty(self) -> None:
        missing = self.home / "absent" / "home"
        plugin = hooks.MemoryHooks(self.ctx, home=missing, clock=self.clock)
        self.assertEqual(json.loads(plugin.memory_sources({})), {"entries": [], "ok": True})
        self.assertIsNone(plugin.pre_llm_call(session_id="s", platform="telegram"))
        self.assertEqual(sources.lookup(missing), [])
        self.assertEqual(sources.describe(missing)["ledger_records"], 0)


class CrossChannelTests(PluginCase):
    def test_fact_added_on_telegram_is_reported_as_telegram_from_the_web_session(self) -> None:
        self.start("tg-1", "telegram")
        self.turn("tg-1", "telegram")
        self.write("tg-1", batch("memory", {"action": "add", "content": FACT_KICKOFF}))
        self.clock.advance(3600)
        self.start("web-1", "api_server")
        self.turn("web-1", "api_server")
        self.write("web-1", batch("user", {"action": "add", "content": FACT_UNITS}))

        entries = self.ask("lanternfish KICKOFF")
        self.assertEqual(len(entries), 1)
        self.assertEqual(
            entries[0],
            {
                "label": FACT_KICKOFF[:40],
                "target": "memory",
                "platform": "telegram",
                "origin_platform": "telegram",
                "recorded_utc": "2026-11-17T08:00:00.000000Z",
            },
        )
        everything = {entry["label"]: entry["platform"] for entry in self.ask()}
        self.assertEqual(everything, {FACT_KICKOFF[:40]: "telegram", FACT_UNITS[:40]: "web_ui"})
        self.assertEqual(self.ask("no such words"), [])

    def test_query_matches_the_full_text_but_only_the_label_is_returned(self) -> None:
        self.turn("tg-1", "telegram")
        self.write("tg-1", batch("memory", {"action": "add", "content": FACT_KICKOFF}))
        raw = self.plugin.memory_sources({"query": "tide lab"})
        (entry,) = json.loads(raw)["entries"]
        self.assertEqual(entry["platform"], "telegram")
        self.assertNotIn("tide lab", raw)
        self.assertEqual(sorted(entry), sorted(hooks_entry_keys()))

    def test_first_turn_of_a_session_gets_the_sources_block(self) -> None:
        self.start("tg-1", "telegram")
        self.assertIsNone(self.turn("tg-1", "telegram"))
        self.write("tg-1", batch("memory", {"action": "add", "content": FACT_KICKOFF}))
        self.clock.advance(60)
        self.start("web-1", "api_server")
        block = self.turn("web-1", "api_server")
        self.assertEqual(
            block,
            "Memory sources (where each saved fact was told):\n"
            f"- {FACT_KICKOFF[:40]} [telegram, 2026-11-17]",
        )
        # Nothing was saved since this session was first seen, so later turns add nothing.
        self.assertIsNone(self.turn("web-1", "api_server"))

    def test_long_lived_session_sees_facts_saved_elsewhere_since_it_started(self) -> None:
        self.start("tg-1", "telegram")
        self.write("tg-1", batch("memory", {"action": "add", "content": FACT_KICKOFF}))
        self.assertIsNotNone(self.turn("tg-1", "telegram"))
        self.assertIsNone(self.turn("tg-1", "telegram"))
        self.clock.advance(7200)
        self.turn("web-1", "api_server")
        self.write("web-1", batch("memory", {"action": "add", "content": FACT_UNITS}))
        self.clock.advance(60)
        block = self.turn("tg-1", "telegram")
        assert block is not None
        self.assertIn(f"- {FACT_UNITS[:40]} [web_ui, 2026-11-17]", block)
        self.assertNotIn(FACT_KICKOFF[:40], block)
        # Deterministic: the same state gives the same block.
        self.assertEqual(self.turn("tg-1", "telegram"), block)

    def test_context_block_is_bounded(self) -> None:
        self.turn("tg-1", "telegram")
        for number in range(30):
            self.clock.advance(1)
            fact = f"Fact number {number:02d} " + "with a rather long tail of words " * 3
            self.write("tg-1", batch("memory", {"action": "add", "content": fact}))
        block = self.turn("web-1", "api_server")
        assert block is not None
        lines = block.splitlines()
        self.assertEqual(lines[0], sources.CONTEXT_HEADER)
        self.assertEqual(len(lines), sources.MAX_CONTEXT_LINES)
        self.assertLessEqual(len(lines), 20)
        self.assertLessEqual(len(block), 1500)
        # Newest first.
        self.assertTrue(lines[1].startswith("- Fact number 29"))
        for line in lines[1:]:
            self.assertLessEqual(len(line), 2 + 40 + len(" [telegram, 2026-11-17]"))

    def test_context_block_respects_the_character_cap(self) -> None:
        rows = [
            sources.SourceRow(
                label="L" * 40,
                target="memory",
                platform="p" * 120,
                origin_platform="p",
                recorded_utc=sources.format_ts(BASE + number),
                entry_sha256=f"{number:064d}",
                known=True,
            )
            for number in range(19)
        ]
        block = sources.format_context(rows)
        assert block is not None
        self.assertLessEqual(len(block), sources.MAX_CONTEXT_CHARS)
        self.assertLess(len(block.splitlines()), 19)
        self.assertIsNone(sources.format_context([]))
        unknown = sources.SourceRow(
            "x", "memory", sources.UNKNOWN_SOURCE, "unknown", "", "0", False
        )
        self.assertIsNone(sources.format_context([unknown]))

    def test_context_is_off_when_the_environment_says_off(self) -> None:
        self.turn("tg-1", "telegram")
        self.write("tg-1", batch("memory", {"action": "add", "content": FACT_KICKOFF}))
        for value in ("off", "OFF", " off "):
            with mock.patch.dict(os.environ, {hooks.CONTEXT_ENV: value}):
                self.assertIsNone(self.turn(f"web-{value}", "api_server"))
        with mock.patch.dict(os.environ, {hooks.CONTEXT_ENV: "off"}):
            # The platform is still remembered while the block is off.
            self.write("web-off", batch("memory", {"action": "add", "content": FACT_UNITS}))
        self.assertEqual(ledger_lines(self.home)[-1]["platform"], "web_ui")
        with mock.patch.dict(os.environ, {hooks.CONTEXT_ENV: "on"}):
            self.assertIsNotNone(self.turn("web-on", "api_server"))
        self.assertIsNotNone(self.turn("web-default", "api_server"))
        self.assertTrue(hooks.context_enabled({}))
        self.assertTrue(hooks.context_enabled({hooks.CONTEXT_ENV: "on"}))
        self.assertFalse(hooks.context_enabled({hooks.CONTEXT_ENV: "off"}))


def hooks_entry_keys() -> tuple[str, ...]:
    return ("label", "target", "platform", "origin_platform", "recorded_utc")


class LedgerFileTests(PluginCase):
    def add(self, text: str, platform: str = "telegram", **limits: int) -> None:
        sources.record_writes(
            self.home,
            [sources.WriteOp("add", "memory", entry=text)],
            platform_raw=platform,
            session_id="s",
            clock=self.clock,
            **limits,
        )

    def test_label_is_at_most_40_characters_and_the_full_text_is_never_stored(self) -> None:
        tail = "the distinctive tail of this long entry that must stay out of the ledger"
        long_entry = "Line one of a long entry.\nLine two, " + "padding " * 30 + tail
        self.turn("tg-1", "telegram")
        self.write("tg-1", batch("memory", {"action": "add", "content": long_entry}))
        self.write(
            "tg-1", batch("memory", {"action": "patch", "old_text": "tail", "content": "end"})
        )
        self.write("tg-1", batch("memory", {"action": "remove", "old_text": "distinctive"}))
        raw = sources.ledger_path(self.home).read_text(encoding="utf-8")
        rows = ledger_lines(self.home)
        self.assertEqual(len(rows), 3)
        for row in rows:
            self.assertLessEqual(len(row["label"]), 40)
            self.assertNotIn("\n", row["label"])
            self.assertEqual(row["label"], "Line one of a long entry. Line two, padd")
            self.assertLessEqual(
                set(row),
                {
                    "ts",
                    "platform",
                    "platform_raw",
                    "session_id_hash",
                    "target",
                    "action",
                    "entry_sha256",
                    "previous_sha256",
                    "origin_platform",
                    "label",
                },
            )
        self.assertNotIn("distinctive", raw)
        self.assertNotIn(long_entry[:41], raw)
        self.assertNotIn("padding padding", raw)
        self.assertTrue(raw.isascii())
        for entry in json.loads(self.plugin.memory_sources({}))["entries"]:
            self.assertLessEqual(len(entry["label"]), 40)

    def test_non_ascii_text_gives_an_ascii_ledger(self) -> None:
        fact = "Caf" + chr(0xE9) + " Saffron opens at 07:00 " + chr(0x1F600)
        self.turn("tg-1", "telegram")
        self.write("tg-1", batch("memory", {"action": "add", "content": fact}))
        self.assertTrue(sources.ledger_path(self.home).read_bytes().isascii())
        (entry,) = self.ask("saffron")
        self.assertEqual(entry["platform"], "telegram")
        self.assertTrue(self.plugin.memory_sources({}).isascii())

    def test_directory_is_0700_and_files_are_0600(self) -> None:
        self.add(FACT_KICKOFF)
        ledger = sources.ledger_path(self.home)
        self.assertEqual(ledger, self.home / "plugin-data" / "a3_memory" / "memory_sources.jsonl")
        self.assertEqual(stat.S_IMODE(ledger.parent.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(ledger.stat().st_mode), 0o600)
        lock = ledger.with_name(ledger.name + ".lock")
        self.assertEqual(stat.S_IMODE(lock.stat().st_mode), 0o600)
        os.chmod(ledger.parent, 0o755)
        self.add(FACT_UNITS)
        self.assertEqual(stat.S_IMODE(ledger.parent.stat().st_mode), 0o700)

    def test_eight_threads_times_fifty_appends_give_400_whole_lines(self) -> None:
        threads_count, rounds = 8, 50
        barrier = threading.Barrier(threads_count)
        errors: list[BaseException] = []

        def worker(number: int) -> None:
            try:
                barrier.wait(timeout=30)
                for round_number in range(rounds):
                    sources.record_writes(
                        self.home,
                        [sources.WriteOp("add", "memory", entry=f"t{number} round {round_number}")],
                        platform_raw="telegram" if number % 2 else "api_server",
                        session_id=f"session-{number}",
                    )
            except BaseException as exc:  # reported by the assertion below
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(n,)) for n in range(threads_count)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=110)
        self.assertEqual([t.name for t in threads if t.is_alive()], [])
        self.assertEqual(errors, [])
        raw = sources.ledger_path(self.home).read_bytes()
        self.assertTrue(raw.endswith(b"\n"))
        lines = raw.split(b"\n")[:-1]
        self.assertEqual(len(lines), 400)
        labels = set()
        for line in lines:
            row = json.loads(line)
            self.assertEqual(row["action"], "add")
            self.assertEqual(len(row["entry_sha256"]), 64)
            labels.add(row["label"])
        expected = {f"t{n} round {r}" for n in range(threads_count) for r in range(rounds)}
        self.assertEqual(labels, expected)
        self.assertEqual(len(sources.read_ledger(self.home)), 400)

    def test_four_processes_append_without_a_lost_or_torn_line(self) -> None:
        code = (
            "import sys\n"
            "from pathlib import Path\n"
            "sys.path.insert(0, sys.argv[1])\n"
            "from a3_memory import sources\n"
            "for n in range(25):\n"
            "    sources.record_writes(\n"
            "        Path(sys.argv[2]),\n"
            "        [sources.WriteOp('add', 'memory', entry=sys.argv[3] + ' round ' + str(n))],\n"
            "        platform_raw='cron', session_id=sys.argv[3])\n"
        )
        labels = ("cron-1", "cron-2", "handler-1", "handler-2")
        processes = [
            subprocess.Popen(
                [sys.executable, "-c", code, str(ROOT), str(self.home), label],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
            for label in labels
        ]

        def reap(process: subprocess.Popen[bytes]) -> None:
            if process.poll() is None:
                process.kill()
            process.wait()
            if process.stderr is not None:
                process.stderr.close()

        for process in processes:
            self.addCleanup(reap, process)
        for process in processes:
            _, stderr = process.communicate(timeout=100)
            self.assertEqual(process.returncode, 0, stderr.decode("utf-8", "replace")[-400:])
        raw = sources.ledger_path(self.home).read_bytes()
        lines = raw.split(b"\n")[:-1]
        self.assertEqual(len(lines), 100)
        found = {json.loads(line)["label"] for line in lines}
        self.assertEqual(found, {f"{label} round {n}" for label in labels for n in range(25)})

    def test_truncated_last_line_is_tolerated_and_the_next_append_is_whole(self) -> None:
        self.add(FACT_KICKOFF)
        self.add(FACT_UNITS, "api_server")
        ledger = sources.ledger_path(self.home)
        whole = ledger.read_bytes()
        ledger.write_bytes(whole + b'{"ts":"2026-11-17T08:00:01.000000Z","platform":"tele')
        self.assertEqual(len(sources.read_ledger(self.home)), 2)
        self.tool.store("memory", [FACT_KICKOFF, FACT_UNITS, FACT_REVIEW])
        platforms = [row.platform for row in sources.lookup(self.home)]
        self.assertEqual(platforms, ["telegram", "web_ui", sources.UNKNOWN_SOURCE])
        self.add(FACT_REVIEW, "cron")
        records = sources.read_ledger(self.home)
        self.assertEqual([record.platform for record in records], ["telegram", "web_ui", "cron"])
        self.assertEqual([row.platform for row in sources.lookup(self.home)][-1], "cron")
        self.assertTrue(ledger.read_bytes().endswith(b"\n"))

    def test_invalid_lines_are_skipped(self) -> None:
        self.add(FACT_KICKOFF)
        ledger = sources.ledger_path(self.home)
        junk = b'\n[1,2]\n"text"\n{"target":"memory"}\n'
        junk += b'{"target":"x","action":"add","entry_sha256":"a"}\n'
        ledger.write_bytes(ledger.read_bytes() + junk + b"\xff\xfe\n")
        self.add(FACT_UNITS)
        self.assertEqual(len(sources.read_ledger(self.home)), 2)
        self.assertEqual(sources.describe(self.home)["ledger_records"], 2)

    def test_compaction_keeps_the_newest_lines_by_atomic_replace(self) -> None:
        for number in range(40):
            self.add(f"fact {number}", max_lines=10, slack_lines=5)
        ledger = sources.ledger_path(self.home)
        records = sources.read_ledger(self.home)
        self.assertLessEqual(len(records), 15)
        self.assertGreaterEqual(len(records), 10)
        self.assertEqual(records[-1].label, "fact 39")
        self.assertEqual(
            [record.label for record in records],
            [f"fact {n}" for n in range(40 - len(records), 40)],
        )
        self.assertEqual(stat.S_IMODE(ledger.stat().st_mode), 0o600)
        self.assertEqual(
            sorted(path.name for path in ledger.parent.iterdir()),
            ["memory_sources.jsonl", "memory_sources.jsonl.lock"],
        )
        self.assertEqual(sources.MAX_LEDGER_LINES, 2000)

    def test_compaction_never_drops_the_record_of_an_entry_that_still_exists(self) -> None:
        self.turn("tg-1", "telegram")
        self.write("tg-1", batch("user", {"action": "add", "content": FACT_UNITS}))
        self.turn("web-1", "api_server")
        self.write(
            "web-1", batch("user", {"action": "patch", "old_text": "metric", "content": "SI"})
        )
        for number in range(20):
            self.add(f"filler {number}", "cron", max_lines=5, slack_lines=0)
        records = sources.read_ledger(self.home)
        # 5 newest lines plus the one record of the entry that is still in USER.md.
        self.assertEqual(len(records), 6)
        self.assertEqual(records[0].action, "patch")
        (row,) = sources.lookup(self.home)
        self.assertEqual((row.platform, row.origin_platform), ("web_ui", "telegram"))
        self.write(
            "web-1", batch("user", {"action": "patch", "old_text": "Celsius", "content": "C"})
        )
        self.assertEqual(ledger_lines(self.home)[-1]["origin_platform"], "telegram")


class ReconciliationTests(PluginCase):
    def test_memory_restored_from_an_older_snapshot(self) -> None:
        self.turn("tg-1", "telegram")
        self.write("tg-1", batch("memory", {"action": "add", "content": FACT_KICKOFF}))
        self.turn("web-1", "api_server")
        self.write("web-1", batch("memory", {"action": "add", "content": FACT_UNITS}))
        # The memory file comes back from an older snapshot: one recorded entry is gone and
        # one entry is present that the ledger never saw.
        self.tool.store("memory", [FACT_KICKOFF, FACT_REVIEW])
        rows = sources.lookup(self.home)
        self.assertEqual([row.label for row in rows], [FACT_KICKOFF[:40], FACT_REVIEW[:40]])
        self.assertEqual(rows[0].platform, "telegram")
        self.assertTrue(rows[0].known)
        self.assertEqual(
            rows[1].platform,
            "unknown (recorded before the source ledger or restored from an older snapshot)",
        )
        self.assertFalse(rows[1].known)
        self.assertEqual(rows[1].recorded_utc, "")
        self.assertEqual(len(sources.read_ledger(self.home)), 2)
        described = sources.describe(self.home)
        self.assertEqual(described["memory_entries"], 2)
        self.assertEqual(described["entries_with_source"], 1)
        self.assertEqual(described["entries_without_source"], 1)
        block = self.turn("fresh", "api_server")
        assert block is not None
        self.assertNotIn(FACT_UNITS[:40], block)
        self.assertNotIn(FACT_REVIEW[:40], block)

    def test_ledger_restored_from_an_older_snapshot_or_missing(self) -> None:
        self.turn("tg-1", "telegram")
        self.write("tg-1", batch("memory", {"action": "add", "content": FACT_KICKOFF}))
        older = sources.ledger_path(self.home).read_bytes()
        self.write("tg-1", batch("memory", {"action": "add", "content": FACT_UNITS}))
        sources.ledger_path(self.home).write_bytes(older)
        platforms = [row.platform for row in sources.lookup(self.home)]
        self.assertEqual(platforms, ["telegram", sources.UNKNOWN_SOURCE])
        sources.ledger_path(self.home).unlink()
        self.assertEqual(
            [row.platform for row in sources.lookup(self.home)], [sources.UNKNOWN_SOURCE] * 2
        )
        self.assertIsNone(self.turn("fresh", "api_server"))
        # A later write on the unrecorded entry starts a chain at the platform that made it.
        self.turn("web-1", "api_server")
        self.write(
            "web-1", batch("memory", {"action": "patch", "old_text": "metric", "content": "SI"})
        )
        (row,) = ledger_lines(self.home)
        self.assertEqual(row["origin_platform"], "web_ui")

    def test_entry_removed_by_a_restore_and_recorded_remove_then_present_again(self) -> None:
        self.turn("tg-1", "telegram")
        self.write("tg-1", batch("memory", {"action": "add", "content": FACT_KICKOFF}))
        self.write("tg-1", batch("memory", {"action": "remove", "old_text": "kickoff"}))
        self.assertEqual(sources.lookup(self.home), [])
        # An older memory file brings the entry back; its add record is still its source.
        self.tool.store("memory", [FACT_KICKOFF])
        (row,) = sources.lookup(self.home)
        self.assertEqual(row.platform, "telegram")

    def test_patch_of_an_entry_restored_from_an_older_snapshot_keeps_its_origin(self) -> None:
        self.turn("tg-1", "telegram")
        self.write("tg-1", batch("memory", {"action": "add", "content": FACT_KICKOFF}))
        self.turn("web-1", "api_server")
        self.write(
            "web-1", batch("memory", {"action": "patch", "old_text": "Thursday", "content": "Fri"})
        )
        # The older memory file comes back with the text from before the patch.
        self.tool.store("memory", [FACT_KICKOFF])
        (row,) = sources.lookup(self.home)
        self.assertEqual((row.platform, row.origin_platform), ("telegram", "telegram"))
        self.start("cron_job_3", "cron")
        self.write(
            "cron_job_3", batch("memory", {"action": "patch", "old_text": "14:00", "content": "9"})
        )
        last = ledger_lines(self.home)[-1]
        self.assertEqual((last["platform"], last["origin_platform"]), ("cron", "telegram"))

    def test_memory_file_parse_rule_matches_hermes(self) -> None:
        raw = DELIMITER.join(["  first  ", "", "second " + chr(0xA7) + " kept", "first", "\n"])
        (self.home / "memories").mkdir()
        (self.home / "memories" / "MEMORY.md").write_bytes(b"\xef\xbb\xbf" + raw.encode("utf-8"))
        self.assertEqual(
            sources.read_entries(self.home, "memory"), ["first", "second " + chr(0xA7) + " kept"]
        )
        self.assertEqual(sources.ENTRY_DELIMITER, DELIMITER)
        (self.home / "memories" / "USER.md").write_bytes(b"\xff\xfe broken")
        self.assertEqual(sources.read_entries(self.home, "user"), [])
        self.assertEqual(sources.read_entries(self.home, "other"), [])


class DescribeTests(PluginCase):
    def test_describe_names_the_plugin_the_ledger_and_the_counts(self) -> None:
        empty = a3_memory.describe(self.home)
        self.assertEqual(empty["plugin"], "a3_memory")
        self.assertEqual(empty["ledger"], "plugin-data/a3_memory/memory_sources.jsonl")
        self.assertIs(empty["ledger_present"], False)
        self.assertEqual(empty["ledger_records"], 0)
        self.turn("tg-1", "telegram")
        self.write("tg-1", batch("memory", {"action": "add", "content": FACT_KICKOFF}))
        self.tool.store("user", [FACT_UNITS])
        described = a3_memory.describe(str(self.home))
        self.assertIs(described["ledger_present"], True)
        self.assertEqual(described["ledger_records"], 1)
        self.assertEqual(described["memory_entries"], 2)
        self.assertEqual(described["entries_with_source"], 1)
        self.assertEqual(described["entries_without_source"], 1)
        text = json.dumps(described)
        self.assertNotIn(str(self.home), text)
        self.assertNotIn("Lanternfish", text)
        # Without an argument the home comes from the environment set up by this test.
        self.assertEqual(a3_memory.describe()["ledger_records"], 1)

    def test_home_resolution_uses_the_environment_then_the_default(self) -> None:
        self.assertEqual(sources.resolve_home({"HERMES_HOME": str(self.home)}), self.home)
        with mock.patch.dict(os.environ, {"HOME": str(self.home)}):
            self.assertEqual(sources.resolve_home({}), self.home / ".hermes")
            self.assertEqual(sources.resolve_home({"HERMES_HOME": "  "}), self.home / ".hermes")

    def test_hooks_without_an_explicit_home_use_the_environment(self) -> None:
        plugin = hooks.MemoryHooks(self.ctx, clock=self.clock)
        plugin.pre_llm_call(session_id="tg-1", platform="telegram")
        self.write("tg-1", batch("memory", {"action": "add", "content": FACT_KICKOFF}), plugin)
        self.assertEqual(ledger_lines(self.home)[0]["platform"], "telegram")


if __name__ == "__main__":
    unittest.main()
