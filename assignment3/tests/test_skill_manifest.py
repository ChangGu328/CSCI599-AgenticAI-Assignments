"""The skill manifest lists the six skills and registers every tool exactly once.

Since the security milestone the plugin also registers its hooks and the owner command
``/approve-send`` (T-SEC-04); since M6 it registers the calendar intelligence and ledger
tools and the hooks of the proactive features as well. The fake context records all of it.

``register`` reads the process environment, and a guard built from it writes its log
lines into the file that ``A3_GUARD_LOG_FILE`` names. The tests here take that variable
out of the environment for their duration, so a shell that exports it for a live run
never gets synthetic lines in its evidence file (``GuardLogIsolationTests``).
"""

from __future__ import annotations

import ast
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import a3_assistant  # noqa: E402
from a3_assistant import (  # noqa: E402
    calendar_intel,
    calendar_tools,
    email_tools,
    google_client,
    ledger_tools,
    manifest,
    send_tools,
)
from a3_assistant.activity import ActivityRecorder  # noqa: E402
from a3_assistant.guard import GUARD_LOG_FILE_ENV, HOOK_NAMES, Guard  # noqa: E402

REQUIRED_SKILLS = {"calendar", "email", "web_search"}
ALL_SKILLS = REQUIRED_SKILLS | {"weather", "deadline_radar", "proactive_ledger"}
# The hooks of the proactive features (M6), registered after the guard hooks: the hook that
# answers the three cron jobs, then the five hooks of the activity ledger.
PROACTIVE_HOOKS = [
    "pre_llm_call",
    "pre_llm_call",
    "post_tool_call",
    "post_api_request",
    "post_llm_call",
    "on_session_end",
]


class FakeContext:
    """Test double for the Hermes plugin context: records every registration."""

    def __init__(self) -> None:
        self.tools: list[dict[str, Any]] = []
        self.hooks: list[tuple[str, Any]] = []
        self.commands: list[dict[str, Any]] = []

    def register_tool(self, **kwargs: Any) -> None:
        self.tools.append(kwargs)

    def register_hook(self, name: str, callback: Any) -> None:
        self.hooks.append((name, callback))

    def register_command(self, name: str, handler: Any, **kwargs: Any) -> None:
        self.commands.append({"name": name, "handler": handler, **kwargs})


class ToolsOnlyContext:
    """A Hermes too old (or too reduced) to know hooks and commands."""

    def __init__(self) -> None:
        self.tools: list[dict[str, Any]] = []

    def register_tool(self, **kwargs: Any) -> None:
        self.tools.append(kwargs)


class RefusingContext(FakeContext):
    """Hooks and commands exist but every registration fails."""

    def register_hook(self, name: str, callback: Any) -> None:
        raise RuntimeError("hooks are refused")

    def register_command(self, name: str, handler: Any, **kwargs: Any) -> None:
        raise RuntimeError("commands are refused")


def without_guard_log_file(case: unittest.TestCase) -> None:
    """Take ``A3_GUARD_LOG_FILE`` out of the process environment until ``case`` ends."""
    patcher = mock.patch.dict(os.environ)
    patcher.start()
    case.addCleanup(patcher.stop)
    os.environ.pop(GUARD_LOG_FILE_ENV, None)


class ManifestTests(unittest.TestCase):
    def setUp(self) -> None:
        # The log file of the shell that runs the tests is not this test's to write.
        without_guard_log_file(self)
        # register() installs module-level state; leave none behind for other tests.
        self.addCleanup(google_client.configure, None)
        self.addCleanup(send_tools.configure, guard=None, broker=None)
        self.addCleanup(calendar_intel.configure_profile_people, None)

    def test_six_skills_including_the_three_required(self) -> None:
        names = {skill.name for skill in manifest.SKILLS}
        self.assertEqual(names, ALL_SKILLS)
        self.assertTrue(REQUIRED_SKILLS <= names)
        self.assertGreaterEqual(len(names), 4)

    def test_every_skill_has_tools_and_a_summary(self) -> None:
        for skill in manifest.SKILLS:
            with self.subTest(skill=skill.name):
                self.assertTrue(skill.tools)
                self.assertGreater(len(skill.summary), 20)

    def test_tool_names_are_unique_and_schemas_are_objects(self) -> None:
        tools = manifest.all_tools()
        names = [tool.name for tool in tools]
        self.assertEqual(len(names), len(set(names)))
        for tool in tools:
            with self.subTest(tool=tool.name):
                schema = tool.schema()
                self.assertEqual(schema["name"], tool.name)
                self.assertEqual(schema["parameters"]["type"], "object")
                self.assertTrue(tool.description)
                json.dumps(schema)

    def test_the_only_send_tool_is_the_gated_one(self) -> None:
        """The guard that replaced "no tool sends email": one send tool, and it is gated."""
        sending = [tool for tool in manifest.all_tools() if "send" in tool.name]
        self.assertEqual([tool.name for tool in sending], ["email_send"])
        self.assertIs(sending[0], send_tools.TOOL)
        self.assertIs(sending[0].handler, send_tools.email_send)
        self.assertIn("never sends by itself", sending[0].description)
        # The read and draft module still has no send tool of its own.
        self.assertEqual(
            [tool.name for tool in email_tools.SKILL.tools],
            ["email_list_unread", "email_read", "email_create_draft"],
        )
        email_skill = next(skill for skill in manifest.SKILLS if skill.name == "email")
        self.assertEqual(
            [tool.name for tool in email_skill.tools],
            ["email_list_unread", "email_read", "email_create_draft", "email_send"],
        )
        self.assertNotIn("nothing is ever sent", email_skill.summary)
        self.assertIn("owner approves", email_skill.summary)

    def test_register_registers_every_tool_in_the_plugin_toolset(self) -> None:
        ctx = FakeContext()
        a3_assistant.register(ctx)
        self.assertEqual(
            sorted(t["name"] for t in ctx.tools), sorted(t.name for t in manifest.all_tools())
        )
        self.assertEqual({t["toolset"] for t in ctx.tools}, {manifest.TOOLSET})
        for registered in ctx.tools:
            self.assertTrue(callable(registered["handler"]))

    def test_register_registers_the_hooks_and_the_owner_command(self) -> None:
        """T-SEC-04: the six hooks belong to one Guard; the command is /approve-send."""
        ctx = FakeContext()
        a3_assistant.register(ctx)
        # The guard hooks come first; the hooks of the proactive features follow (M6), then
        # the two observer hooks of source_report.py (ADR 0034 item D8). Neither of the
        # later groups belongs to a Guard.
        self.assertEqual(
            [name for name, _ in ctx.hooks],
            [*HOOK_NAMES, *PROACTIVE_HOOKS, "pre_api_request", "pre_auxiliary_call"],
        )
        proactive_hooks = ctx.hooks[len(HOOK_NAMES) : len(HOOK_NAMES) + len(PROACTIVE_HOOKS)]
        self.assertEqual(proactive_hooks[0][1].__name__, "pre_llm_call")
        recorders = {id(callback.__self__) for _, callback in proactive_hooks[1:]}
        self.assertEqual(len(recorders), 1)
        self.assertIsInstance(proactive_hooks[1][1].__self__, ActivityRecorder)
        # Outside a cron run of a proactive job (here: no execution identity at all) the
        # proactive hook stays out of the turn.
        self.assertIsNone(proactive_hooks[0][1](session_id="s", platform="telegram"))
        self.assertEqual(
            sorted(HOOK_NAMES),
            [
                "on_session_start",
                "post_tool_call",
                "pre_llm_call",
                "pre_tool_call",
                "transform_llm_output",
                "transform_tool_result",
            ],
        )
        guard_hooks = ctx.hooks[: len(HOOK_NAMES)]
        guards = {id(callback.__self__) for _, callback in guard_hooks}
        self.assertEqual(len(guards), 1)
        self.assertIsInstance(ctx.hooks[0][1].__self__, Guard)
        (command,) = ctx.commands
        self.assertEqual(command["name"], "approve-send")
        self.assertIs(command["handler"], send_tools.approve_send_command)
        self.assertTrue(command["description"])
        # The handler declares the context keywords Hermes offers and stays synchronous.
        self.assertIn("Nothing was sent", command["handler"]("", source=None, platform="cli"))

    def test_register_degrades_when_hooks_or_commands_are_missing_or_refused(self) -> None:
        for ctx in (ToolsOnlyContext(), RefusingContext()):
            with self.subTest(context=type(ctx).__name__):
                a3_assistant.register(ctx)
                self.assertEqual(len(ctx.tools), len(manifest.all_tools()))
                # Without the hook the tool itself still refuses to send.
                handler = next(t["handler"] for t in ctx.tools if t["name"] == "email_send")
                result = json.loads(
                    handler({"to": "a@example.org", "subject": "s", "body": "b"}, task_id="t")
                )
                self.assertFalse(result["ok"])
                self.assertFalse(result["sent"])
                self.assertEqual(result["error"]["code"], "send_blocked")

    def test_package_uses_only_relative_self_imports(self) -> None:
        # Hermes loads the plugin under its own module name, so an absolute import of
        # "a3_assistant" inside the package fails at load time (seen in a real load).
        package = Path(a3_assistant.__file__).resolve().parent
        for source in sorted(package.glob("*.py")):
            for node in ast.walk(ast.parse(source.read_text(encoding="utf-8"))):
                with self.subTest(file=source.name):
                    if isinstance(node, ast.ImportFrom) and node.level == 0:
                        self.assertFalse((node.module or "").startswith("a3_assistant"))
                    if isinstance(node, ast.Import):
                        for alias in node.names:
                            self.assertFalse(alias.name.startswith("a3_assistant"))

    def test_plugin_loads_under_a_different_module_name(self) -> None:
        package = Path(a3_assistant.__file__).resolve().parent
        spec = importlib.util.spec_from_file_location(
            "a3_probe_plugin_under_other_name",
            package / "__init__.py",
            submodule_search_locations=[str(package)],
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        try:
            spec.loader.exec_module(module)
            ctx = FakeContext()
            module.register(ctx)
            self.assertEqual(len(ctx.tools), len(manifest.all_tools()))
        finally:
            for name in [
                n for n in sys.modules if n.startswith("a3_probe_plugin_under_other_name")
            ]:
                del sys.modules[name]

    def test_describe_is_plain_data(self) -> None:
        described = manifest.describe()
        self.assertEqual(len(described), 6)
        json.dumps(described)

    def test_the_calendar_skill_carries_the_calendar_intelligence_tools(self) -> None:
        calendar = next(skill for skill in manifest.SKILLS if skill.name == "calendar")
        self.assertEqual(
            [tool.name for tool in calendar.tools],
            [
                *(tool.name for tool in calendar_tools.SKILL.tools),
                "calendar_conflicts",
                "calendar_suggest_slot",
                "meeting_prep",
            ],
        )
        self.assertEqual(calendar.tools[-3:], calendar_intel.CALENDAR_INTEL_TOOLS)

    def test_the_proactive_ledger_skill_carries_the_ledger_tools(self) -> None:
        ledger = next(skill for skill in manifest.SKILLS if skill.name == "proactive_ledger")
        self.assertEqual(ledger.tools, ledger_tools.LEDGER_TOOLS)
        self.assertEqual(
            [tool.name for tool in ledger.tools],
            ["alert_ledger", "briefing_history", "activity_ledger"],
        )


class GuardLogIsolationTests(unittest.TestCase):
    """An exported ``A3_GUARD_LOG_FILE`` is not written by the manifest tests."""

    def setUp(self) -> None:
        self.addCleanup(google_client.configure, None)
        self.addCleanup(send_tools.configure, guard=None, broker=None)
        self.addCleanup(calendar_intel.configure_profile_people, None)
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "live-evidence.jsonl"

    def run_manifest_tests(self) -> tuple[unittest.TestResult, list[Guard]]:
        """Run every ManifestTests test and return the guards its register calls built."""
        guards: list[Guard] = []
        configure = send_tools.configure

        def recording(**kwargs: Any) -> None:
            if isinstance(kwargs.get("guard"), Guard):
                guards.append(kwargs["guard"])
            configure(**kwargs)

        suite = unittest.defaultTestLoader.loadTestsFromTestCase(ManifestTests)
        with mock.patch.object(send_tools, "configure", recording):
            result = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
        return result, guards

    def test_the_exported_log_file_is_not_written(self) -> None:
        with mock.patch.dict(os.environ, {GUARD_LOG_FILE_ENV: str(self.path)}):
            result, guards = self.run_manifest_tests()
            # The variable of the shell is back once the tests are over.
            self.assertEqual(os.environ.get(GUARD_LOG_FILE_ENV), str(self.path))
        self.assertTrue(result.wasSuccessful(), result.failures + result.errors)
        self.assertGreater(result.testsRun, 5)
        # The register calls built guards and at least one of them logged a blocked
        # send, so with the variable in place there would have been lines to write.
        self.assertGreaterEqual(len(guards), 4)
        logged = 0
        for guard in guards:
            self.addCleanup(guard.block_log.close)
            self.assertTrue(guard.block_log.flush(5.0))
            status = guard.block_log.status()
            self.assertIs(status["file"], False)
            self.assertEqual(status["file_written"], 0)
            logged += len(guard.block_log.lines())
        self.assertGreater(logged, 0)
        self.assertFalse(self.path.exists(), "a manifest test wrote into the exported log file")

    def test_the_isolation_is_what_keeps_the_file_empty(self) -> None:
        """The same register call and blocked send, with the variable left in place."""
        with mock.patch.dict(os.environ, {GUARD_LOG_FILE_ENV: str(self.path)}):
            ctx = FakeContext()
            a3_assistant.register(ctx)
            guard = ctx.hooks[0][1].__self__
            self.addCleanup(guard.block_log.close)
            handler = next(t["handler"] for t in ctx.tools if t["name"] == "email_send")
            handler({"to": "a@example.org", "subject": "s", "body": "b"}, task_id="t")
            self.assertTrue(guard.block_log.flush(5.0))
        self.assertTrue(self.path.exists())
        self.assertGreater(len(self.path.read_text(encoding="utf-8").splitlines()), 0)


if __name__ == "__main__":
    unittest.main()
