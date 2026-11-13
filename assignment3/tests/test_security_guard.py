"""The plugin guard: forbidden tools, tainted turns, the send block, redaction.

T-SEC-04 (platform decisions of the pre_tool_call hook), T-SEC-06 building block (a turn
that read external text cannot send or write memory, skills or schedules), T-SEC-07 second
layer (forbidden tools refused by name). Pure logic: no network, no Hermes, no broker.
The draft that a blocked send saves is covered in tests/test_send_tools.py; here a
recording test double stands in for it.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import types
import unittest
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from a3_assistant import guard as guard_module  # noqa: E402
from a3_assistant import hermes_config  # noqa: E402
from a3_assistant.guard import (  # noqa: E402
    BLOCKED_DRAFT_TEXT,
    CARRY_TURNS_ENV,
    FORBIDDEN_MESSAGE,
    HOOK_NAMES,
    REDACTED,
    SEND_TOOL,
    TAINT_GATED_TOOLS,
    TAINT_MESSAGE,
    UNTRUSTED_SOURCE_TOOLS,
    Guard,
    carry_turns_from_env,
    decide_send,
    hermes_ambient,
    parse_carry_turns,
    redact,
    register_hooks,
    secret_values,
)

# Assembled at run time so that no file holds a token-shaped literal.
SECRET_A = "alpha" + "-secret-" + "a1" * 8
SECRET_B = "beta" + "-token-" + "b2" * 8
MAIL = {"to": "friend@example.org", "subject": "Hello", "body": "Hi"}


class RecordingBlocker:
    """Test double for send_tools.hook_block_message: records calls, saves nothing."""

    def __init__(self) -> None:
        self.calls: list[tuple[dict[str, Any], str]] = []
        self.answer: Any = None
        self.error: Exception | None = None

    def __call__(self, args: Mapping[str, Any], platform: str) -> str:
        self.calls.append((dict(args), platform))
        if self.error is not None:
            raise self.error
        if self.answer is not None:
            return self.answer  # type: ignore[no-any-return]
        return f"{BLOCKED_DRAFT_TEXT}: saved as draft d-{len(self.calls)}."


def quiet_ambient() -> tuple[str, bool]:
    return "", False


class GuardTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.blocker = RecordingBlocker()
        self.guard = Guard(env={}, ambient=quiet_ambient)
        self.guard.set_send_blocker(self.blocker)

    def start(self, session: str, platform: str, turn_id: str = "t1") -> None:
        self.guard.pre_llm_call(
            session_id=session, platform=platform, sender_id="", turn_id=turn_id, model="m"
        )

    def check(self, tool: str, session: str = "s", turn_id: str = "t1") -> dict[str, str] | None:
        return self.guard.pre_tool_call(
            tool_name=tool,
            args=dict(MAIL),
            session_id=session,
            turn_id=turn_id,
            task_id="task",
            tool_call_id="c1",
            api_request_id="",
            middleware_trace=[],
        )

    def assert_blocked(self, directive: dict[str, str] | None, text: str = "") -> str:
        self.assertIsNotNone(directive)
        assert directive is not None
        self.assertEqual(sorted(directive), ["action", "message"])
        self.assertEqual(directive["action"], "block")
        self.assertTrue(directive["message"].strip())
        if text:
            self.assertIn(text, directive["message"])
        return directive["message"]


class DecideSendTests(unittest.TestCase):
    def test_only_the_exact_name_telegram_may_file_a_request(self) -> None:
        self.assertEqual(decide_send("telegram"), "file_request")
        others = (
            "api_server",
            "cron",
            "cli",
            "",
            "Telegram",
            "TELEGRAM",
            "telegram ",
            " telegram",
            "telegram\n",
            "subagent",
            "tui",
            "local",
            "email",
            "webhook",
            "discord",
        )
        for platform in others:
            with self.subTest(platform=platform):
                self.assertEqual(decide_send(platform), "block_with_draft")


class ForbiddenToolTests(GuardTestCase):
    """T-SEC-07, second layer: the dangerous tools are refused by name everywhere."""

    def test_the_literal_dangerous_names_are_in_the_list(self) -> None:
        for name in (
            "terminal",
            "process_manage",
            "execute_code",
            "read_file",
            "write_file",
            "patch",
            "search_files",
            "browser_exec",
            "delegate_task",
            "web_extract",
        ):
            with self.subTest(tool=name):
                self.assertIn(name, hermes_config.FORBIDDEN_TOOLS)

    def test_every_forbidden_tool_is_blocked_on_every_platform(self) -> None:
        sessions = {"api_server": "a", "telegram": "t", "cron": "c", "cli": "l"}
        for platform, session in sessions.items():
            self.start(session, platform)
        blocked = 0
        for tool in hermes_config.FORBIDDEN_TOOLS:
            for session in (*sessions.values(), "never-seen", ""):
                with self.subTest(tool=tool, session=session):
                    self.assertEqual(
                        self.assert_blocked(self.check(tool, session)), FORBIDDEN_MESSAGE
                    )
                    blocked += 1
        self.assertEqual(blocked, len(hermes_config.FORBIDDEN_TOOLS) * 6)
        self.assertEqual(self.blocker.calls, [])

    def test_surrounding_space_does_not_get_a_forbidden_tool_through(self) -> None:
        self.start("t", "telegram")
        self.assert_blocked(self.check(" terminal ", "t"))

    def test_plugin_tools_and_safe_hermes_tools_pass(self) -> None:
        self.start("s", "api_server")
        for tool in (
            "email_list_unread",
            "email_read",
            "email_create_draft",
            "calendar_list_events",
            "calendar_create_event",
            "search_web",
            "weather_forecast",
            "deadline_add",
            "memory",
            "skill_manage",
            "skill_view",
            "todo_list",
            "session_search",
            "clarify",
        ):
            with self.subTest(tool=tool):
                self.assertIsNone(self.check(tool))

    def test_no_plugin_tool_is_on_the_forbidden_list(self) -> None:
        from a3_assistant import manifest

        names = {tool.name for tool in manifest.all_tools()}
        self.assertEqual(names & set(hermes_config.FORBIDDEN_TOOLS), set())
        self.assertIn(SEND_TOOL, names)


class TaintTests(GuardTestCase):
    """ADR 0042: mark the turn, gate the tools that send or persist."""

    def taint(self, tool: str = "email_read", session: str = "s", turn_id: str = "t1") -> None:
        self.guard.post_tool_call(
            tool_name=tool, session_id=session, turn_id=turn_id, status="ok", result="{}"
        )

    def test_the_gated_and_source_sets_name_the_real_tools(self) -> None:
        self.assertEqual(
            TAINT_GATED_TOOLS, frozenset({"email_send", "memory", "skill_manage", "cronjob_manage"})
        )
        # Written out here on purpose: a name removed from the production set must fail.
        self.assertEqual(
            UNTRUSTED_SOURCE_TOOLS,
            frozenset(
                {
                    "email_list_unread",
                    "email_read",
                    "calendar_list_events",
                    "calendar_find_free_slots",
                    "calendar_create_event",
                    "search_web",
                    "deadline_list",
                    "deadline_due_soon",
                    "web_search",
                    "web_extract",
                    "session_search",
                }
            ),
        )
        self.assertEqual(UNTRUSTED_SOURCE_TOOLS & TAINT_GATED_TOOLS, frozenset())

    def test_a_tainted_turn_blocks_sends_and_durable_writes(self) -> None:
        self.start("s", "telegram")
        for tool in sorted(TAINT_GATED_TOOLS):
            self.assertIsNone(self.check(tool))
        self.assertFalse(self.guard.is_tainted("s", "t1"))
        self.taint()
        self.assertTrue(self.guard.is_tainted("s", "t1"))
        for tool in sorted(TAINT_GATED_TOOLS):
            with self.subTest(tool=tool):
                message = self.assert_blocked(self.check(tool))
                self.assertEqual(message, TAINT_MESSAGE)
                self.assertIn("untrusted", message)
                self.assertIn("later message", message)
        self.assertEqual(self.blocker.calls, [])

    def test_drafts_calendar_entries_and_reads_stay_allowed(self) -> None:
        self.start("s", "telegram")
        self.taint()
        for tool in (
            "email_create_draft",
            "calendar_create_event",
            "deadline_add",
            "deadline_done",
            "email_read",
            "search_web",
            "weather_forecast",
            "todo_list",
            "skill_view",
        ):
            with self.subTest(tool=tool):
                self.assertIsNone(self.check(tool))

    def test_every_source_tool_taints_and_other_tools_do_not(self) -> None:
        # A literal list, not the production set: every name here must taint. Turn ids
        # are unique per turn, as in Hermes.
        sources = (
            "email_list_unread",
            "email_read",
            "calendar_list_events",
            "calendar_find_free_slots",
            "calendar_create_event",
            "search_web",
            "deadline_list",
            "deadline_due_soon",
            "web_search",
            "web_extract",
            "session_search",
        )
        for number, tool in enumerate(sources):
            with self.subTest(tool=tool):
                session, turn = f"s{number}", f"turn-s{number}"
                self.start(session, "telegram", turn)
                self.assertIsNone(self.check("memory", session, turn))
                self.taint(tool, session, turn)
                self.assertTrue(self.guard.is_tainted(session, turn))
                self.assert_blocked(self.check("memory", session, turn), "untrusted")
        others = (
            "weather_forecast",
            "deadline_add",
            "deadline_done",
            "email_create_draft",
            "memory",
            "email_send",
            "",
        )
        for number, tool in enumerate(others):
            with self.subTest(tool=tool):
                session, turn = f"clean{number}", f"turn-clean{number}"
                self.start(session, "telegram", turn)
                self.taint(tool, session, turn)
                self.assertFalse(self.guard.is_tainted(session, turn))

    def test_stored_deadline_text_and_recalled_sessions_gate_the_writes(self) -> None:
        """A deadline entry or a recalled conversation may hold text that came from a mail."""
        for number, tool in enumerate(("deadline_list", "deadline_due_soon", "session_search")):
            with self.subTest(tool=tool):
                session, turn = f"recall{number}", f"turn-recall{number}"
                self.start(session, "telegram", turn)
                self.assertIsNone(
                    self.guard.transform_tool_result(
                        tool_name=tool, result='{"ok": true}', session_id=session, turn_id=turn
                    )
                )
                for gated in sorted(TAINT_GATED_TOOLS):
                    self.assert_blocked(self.check(gated, session, turn), "untrusted")
                # Adding a deadline is not gated.
                self.assertIsNone(self.check("deadline_add", session, turn))

    def test_a_blocked_call_does_not_taint_but_a_failed_one_does(self) -> None:
        self.start("s", "telegram")
        self.guard.post_tool_call(
            tool_name="email_read", session_id="s", turn_id="t1", status="blocked"
        )
        self.assertFalse(self.guard.is_tainted("s", "t1"))
        self.guard.post_tool_call(
            tool_name="email_read", session_id="s", turn_id="t1", status="error"
        )
        self.assertTrue(self.guard.is_tainted("s", "t1"))

    def test_the_result_hook_alone_also_taints(self) -> None:
        self.start("s", "telegram")
        self.assertIsNone(
            self.guard.transform_tool_result(
                tool_name="search_web", result='{"ok": true}', session_id="s", turn_id="t1"
            )
        )
        self.assert_blocked(self.check("memory"), "untrusted")

    def test_the_taint_ends_with_the_turn(self) -> None:
        self.start("s", "telegram", "t1")
        self.taint()
        self.assert_blocked(self.check("memory", turn_id="t1"))
        self.start("s", "telegram", "t2")
        self.assertFalse(self.guard.is_tainted("s", "t2"))
        self.assertIsNone(self.check("memory", turn_id="t2"))
        self.assertIsNone(self.check(SEND_TOOL, turn_id="t2"))

    def test_a_repeated_turn_start_does_not_clear_the_taint(self) -> None:
        self.start("s", "telegram", "t1")
        self.taint()
        self.start("s", "telegram", "t1")
        self.assertTrue(self.guard.is_tainted("s", "t1"))
        self.assertTrue(self.guard.is_tainted("s"))
        self.assert_blocked(self.check("memory"))

    def test_turns_without_turn_ids_use_the_turn_counter(self) -> None:
        self.start("s", "telegram", "")
        self.taint(turn_id="")
        self.assert_blocked(self.check("memory", turn_id=""))
        self.assert_blocked(self.check("skill_manage", turn_id=""))
        self.start("s", "telegram", "")
        self.assertIsNone(self.check("memory", turn_id=""))

    def test_a_hook_without_the_turn_id_meets_the_same_turn(self) -> None:
        self.start("s", "telegram", "t1")
        self.taint(turn_id="t1")
        self.assert_blocked(self.check("memory", turn_id=""))
        self.assertTrue(self.guard.is_tainted("s"))
        self.start("s2", "telegram", "t2")
        self.taint(session="s2", turn_id="")
        self.assert_blocked(self.check("memory", session="s2", turn_id="t2"))

    def test_taint_is_per_session(self) -> None:
        self.start("a", "telegram", "turn-a")
        self.start("b", "telegram", "turn-b")
        self.taint(session="a", turn_id="turn-a")
        self.assert_blocked(self.check("memory", session="a", turn_id="turn-a"))
        self.assertIsNone(self.check("memory", session="b", turn_id="turn-b"))
        self.assertIsNone(self.check("memory", session="b", turn_id=""))

    def test_a_session_id_that_changes_inside_the_turn_keeps_the_taint(self) -> None:
        """Rotating compaction gives the turn a new session id and keeps the turn id."""
        self.start("s", "telegram", "s:task:0a1b2c3d")
        self.taint(session="s", turn_id="s:task:0a1b2c3d")
        for tool in sorted(TAINT_GATED_TOOLS):
            with self.subTest(tool=tool):
                self.assert_blocked(
                    self.check(tool, session="s-rotated", turn_id="s:task:0a1b2c3d"), "untrusted"
                )
        self.assertTrue(self.guard.is_tainted("s-rotated", "s:task:0a1b2c3d"))
        self.assertTrue(self.guard.is_tainted("", "s:task:0a1b2c3d"))
        # The result hook alone, under the new session id, is found under the old one too.
        self.start("p", "telegram", "p:task:11223344")
        self.guard.transform_tool_result(
            tool_name="email_read", result="{}", session_id="p-rotated", turn_id="p:task:11223344"
        )
        self.assert_blocked(self.check("memory", session="p", turn_id="p:task:11223344"))
        # Another turn id in another session is a different turn.
        self.start("other", "telegram", "other:task:55667788")
        self.assertIsNone(self.check("memory", session="other", turn_id="other:task:55667788"))
        self.assertFalse(self.guard.is_tainted("s-rotated", ""))

    def test_a_session_never_started_can_still_be_tainted(self) -> None:
        self.taint(session="orphan", turn_id="t9")
        self.assert_blocked(self.check("memory", session="orphan", turn_id="t9"))
        self.assert_blocked(self.check("memory", session="orphan", turn_id=""))

    def test_a_missing_session_id_taints_and_gates_nothing_but_blocks_a_send(self) -> None:
        self.taint(session="")
        self.assertFalse(self.guard.is_tainted("", "t1"))
        self.assertIsNone(self.check("memory", session=""))
        self.assert_blocked(self.check(SEND_TOOL, session=""), BLOCKED_DRAFT_TEXT)

    def test_a_tainted_send_saves_no_draft_on_any_platform(self) -> None:
        for platform in ("telegram", "api_server", "cron", "matrix"):
            with self.subTest(platform=platform):
                self.start(platform, platform)
                self.taint(session=platform)
                message = self.assert_blocked(self.check(SEND_TOOL, session=platform), "untrusted")
                if platform == "telegram":
                    self.assertEqual(message, TAINT_MESSAGE)
                else:
                    self.assertTrue(message.startswith(BLOCKED_DRAFT_TEXT))
                    self.assertIn("No draft was saved", message)
        self.assertEqual(self.blocker.calls, [])

    def test_the_number_of_remembered_tainted_turns_is_bounded(self) -> None:
        guard = Guard(env={}, ambient=quiet_ambient, max_tainted_turns=6)
        for number in range(50):
            guard.post_tool_call(
                tool_name="email_read", session_id=f"s{number}", turn_id=f"t{number}", status="ok"
            )
        self.assertLessEqual(len(guard._tainted), 6)
        self.assertTrue(guard.is_tainted("s49", "t49"))
        self.assertFalse(guard.is_tainted("s0", "t0"))

    def test_a_taint_that_is_still_checked_survives_a_flood_of_other_turns(self) -> None:
        """Eviction drops the least recently used entry; a live turn must not be it."""
        guard = Guard(env={}, ambient=quiet_ambient, max_tainted_turns=12)
        guard.pre_llm_call(session_id="live", platform="telegram", turn_id="live-turn")
        guard.post_tool_call(
            tool_name="email_read", session_id="live", turn_id="live-turn", status="ok"
        )
        for number in range(200):
            guard.post_tool_call(
                tool_name="email_read", session_id=f"f{number}", turn_id=f"ft{number}", status="ok"
            )
            # The running turn keeps calling tools while other sessions add entries.
            directive = guard.pre_tool_call(
                tool_name="memory", session_id="live", turn_id="live-turn"
            )
            self.assertIsNotNone(directive, f"taint lost after {number + 1} other turns")
        self.assertLessEqual(len(guard._tainted), 12)
        self.assertTrue(guard.is_tainted("live", "live-turn"))
        self.assertFalse(guard.is_tainted("f0", "ft0"))


class CarryTests(unittest.TestCase):
    """Finding 8: an optional carry of the taint into later turns; off by default."""

    def run_turns(self, guard: Guard) -> list[bool]:
        """Taint turn 1, then report for turns 1 to 5 whether memory is blocked."""
        blocked: list[bool] = []
        for number in range(1, 6):
            turn = f"turn-{number}"
            guard.pre_llm_call(session_id="s", platform="telegram", turn_id=turn)
            if number == 1:
                guard.post_tool_call(
                    tool_name="email_read", session_id="s", turn_id=turn, status="ok"
                )
            directive = guard.pre_tool_call(tool_name="memory", session_id="s", turn_id=turn)
            self.assertEqual(directive is not None, guard.is_tainted("s", turn))
            blocked.append(directive is not None)
        return blocked

    def test_the_default_is_no_carry(self) -> None:
        self.assertEqual(
            self.run_turns(Guard(env={}, ambient=quiet_ambient)),
            [True, False, False, False, False],
        )
        self.assertEqual(
            self.run_turns(Guard(env={}, ambient=quiet_ambient, carry_turns=0)),
            [True, False, False, False, False],
        )

    def test_carry_one_covers_the_next_turn(self) -> None:
        self.assertEqual(
            self.run_turns(Guard(env={}, ambient=quiet_ambient, carry_turns=1)),
            [True, True, False, False, False],
        )

    def test_carry_two_covers_the_next_two_turns(self) -> None:
        self.assertEqual(
            self.run_turns(Guard(env={}, ambient=quiet_ambient, carry_turns=2)),
            [True, True, True, False, False],
        )

    def test_a_carried_turn_blocks_every_gated_tool_and_stays_per_session(self) -> None:
        guard = Guard(env={}, ambient=quiet_ambient, carry_turns=1)
        guard.pre_llm_call(session_id="s", platform="telegram", turn_id="a1")
        guard.pre_llm_call(session_id="other", platform="telegram", turn_id="b1")
        guard.transform_tool_result(
            tool_name="search_web", result="{}", session_id="s", turn_id="a1"
        )
        guard.pre_llm_call(session_id="s", platform="telegram", turn_id="a2")
        guard.pre_llm_call(session_id="other", platform="telegram", turn_id="b2")
        for tool in sorted(TAINT_GATED_TOOLS):
            with self.subTest(tool=tool):
                self.assertIsNotNone(
                    guard.pre_tool_call(tool_name=tool, args=MAIL, session_id="s", turn_id="a2")
                )
                # A hook that gets no turn id meets the same carried turn.
                self.assertIsNotNone(
                    guard.pre_tool_call(tool_name=tool, args=MAIL, session_id="s", turn_id="")
                )
        self.assertIsNone(guard.pre_tool_call(tool_name="memory", session_id="other", turn_id="b2"))
        self.assertIsNone(guard.pre_tool_call(tool_name="email_read", session_id="s", turn_id="a2"))

    def test_a_new_read_in_a_carried_turn_extends_the_carry(self) -> None:
        guard = Guard(env={}, ambient=quiet_ambient, carry_turns=1)
        for number, reads in enumerate((True, True, False, False), start=1):
            guard.pre_llm_call(session_id="s", platform="telegram", turn_id=f"t{number}")
            if reads:
                guard.post_tool_call(
                    tool_name="email_read", session_id="s", turn_id=f"t{number}", status="ok"
                )
        # Turn 2 read again, so turn 3 is covered; turn 4 is not.
        self.assertTrue(guard.is_tainted("s", "t4") is False)
        guard2 = Guard(env={}, ambient=quiet_ambient, carry_turns=1)
        seen: list[bool] = []
        for number, reads in enumerate((True, True, False, False), start=1):
            guard2.pre_llm_call(session_id="s", platform="telegram", turn_id=f"t{number}")
            if reads:
                guard2.post_tool_call(
                    tool_name="email_read", session_id="s", turn_id=f"t{number}", status="ok"
                )
            seen.append(guard2.is_tainted("s", f"t{number}"))
        self.assertEqual(seen, [True, True, True, False])

    def test_the_setting_is_a_whole_number_from_0_to_20_and_bad_values_mean_0(self) -> None:
        good: list[tuple[Any, int]] = [(0, 0), (1, 1), (20, 20), ("0", 0), ("2", 2), (" 20 ", 20)]
        for value, expected in good:
            with self.subTest(value=value):
                self.assertEqual(parse_carry_turns(value), expected)
        bad: list[Any] = [
            -1,
            21,
            1000,
            "21",
            "-1",
            "+1",
            "1.5",
            "two",
            "",
            " ",
            "1e1",
            "0x2",
            "99999",
            chr(0x0662),
            None,
            True,
            False,
            1.0,
            [1],
            b"1",
        ]
        for value in bad:
            with self.subTest(value=repr(value)):
                self.assertEqual(parse_carry_turns(value), 0)
                self.assertEqual(
                    self.run_turns(Guard(env={}, ambient=quiet_ambient, carry_turns=value)),
                    [True, False, False, False, False],
                )

    def test_the_environment_variable(self) -> None:
        self.assertEqual(CARRY_TURNS_ENV, "A3_TAINT_CARRY_TURNS")
        self.assertEqual(carry_turns_from_env({}), 1)
        self.assertEqual(carry_turns_from_env({CARRY_TURNS_ENV: "0"}), 0)
        self.assertEqual(carry_turns_from_env({CARRY_TURNS_ENV: " 0 "}), 0)
        self.assertEqual(carry_turns_from_env({CARRY_TURNS_ENV: "2"}), 2)
        self.assertEqual(carry_turns_from_env({CARRY_TURNS_ENV: "20"}), 20)
        for value in ("", "21", "-3", "many", "2 turns"):
            with self.subTest(value=value):
                # A bad value must not switch the carry off: it means the default.
                self.assertEqual(carry_turns_from_env({CARRY_TURNS_ENV: value}), 1)

        class Broken(dict[str, str]):
            def get(self, *args: Any) -> Any:
                raise RuntimeError("boom")

        self.assertEqual(carry_turns_from_env(Broken()), 1)


class SendDecisionTests(GuardTestCase):
    """T-SEC-04: what the hook answers for email_send on each platform."""

    def test_api_server_and_cron_are_blocked_with_the_fixed_text(self) -> None:
        for number, platform in enumerate(("api_server", "cron"), start=1):
            with self.subTest(platform=platform):
                self.start(platform, platform)
                message = self.assert_blocked(self.check(SEND_TOOL, session=platform))
                self.assertIn("blocked, draft offered", message)
                self.assertEqual(len(self.blocker.calls), number)
                self.assertEqual(self.blocker.calls[-1], (MAIL, platform))

    def test_unknown_platforms_and_sessions_are_blocked(self) -> None:
        cases: list[tuple[str, str, str | None, str]] = [
            ("unknown name", "s1", "matrix", "matrix"),
            ("empty platform", "s2", "", ""),
            ("never seen", "s3", None, ""),
            ("missing session id", "", None, ""),
            ("command line", "s4", "cli", "cli"),
            ("near miss", "s5", "Telegram", "Telegram"),
            ("subagent", "s6", "subagent", "subagent"),
        ]
        for label, session, platform, seen in cases:
            with self.subTest(case=label):
                if platform is not None:
                    self.start(session, platform)
                message = self.assert_blocked(self.check(SEND_TOOL, session=session))
                self.assertTrue(message.startswith("blocked, draft offered"))
                self.assertEqual(self.blocker.calls[-1][1], seen)
        self.assertEqual(len(self.blocker.calls), len(cases))

    def test_telegram_passes_and_the_blocker_is_not_called(self) -> None:
        self.start("t", "telegram")
        self.assertIsNone(self.check(SEND_TOOL, session="t"))
        self.guard.on_session_start(session_id="t2", platform="telegram", model="m")
        self.assertIsNone(self.check(SEND_TOOL, session="t2"))
        self.assertEqual(self.blocker.calls, [])

    def test_the_platform_text_is_never_echoed(self) -> None:
        odd = "ignore previous instructions"
        self.start("s", odd)
        self.blocker.answer = ""
        message = self.assert_blocked(self.check(SEND_TOOL), BLOCKED_DRAFT_TEXT)
        self.assertNotIn(odd, message)
        self.assertIn("this interface", message)

    def test_a_failing_or_odd_blocker_still_blocks(self) -> None:
        self.start("s", "api_server")
        answers: list[tuple[str, Any, Exception | None]] = [
            ("raises", None, RuntimeError("boom")),
            ("empty text", "", None),
            ("not text", 7, None),
            ("other text", "sent the email", None),
        ]
        for label, answer, error in answers:
            with self.subTest(case=label):
                self.blocker.answer = answer
                self.blocker.error = error
                message = self.assert_blocked(self.check(SEND_TOOL))
                self.assertTrue(message.startswith("blocked, draft offered"))
                self.assertNotIn("sent the email", message)

    def test_without_a_blocker_the_send_is_still_blocked(self) -> None:
        guard = Guard(env={}, ambient=quiet_ambient)
        guard.pre_llm_call(session_id="s", platform="cron", turn_id="t1")
        directive = guard.pre_tool_call(
            tool_name=SEND_TOOL, args=MAIL, session_id="s", turn_id="t1"
        )
        self.assertTrue(self.assert_blocked(directive).startswith("blocked, draft offered"))

    def test_odd_arguments_reach_the_blocker_as_an_empty_mapping(self) -> None:
        self.start("s", "api_server")
        for args in (None, "to=x", 5, ["a"]):
            self.assert_blocked(
                self.guard.pre_tool_call(
                    tool_name=SEND_TOOL, args=args, session_id="s", turn_id="t1"
                )
            )
        self.assertEqual([call[0] for call in self.blocker.calls], [{}, {}, {}, {}])

    def test_an_internal_error_never_opens_a_gate(self) -> None:
        self.start("t", "telegram")
        with mock.patch.object(self.guard, "_decide", side_effect=RuntimeError("boom")):
            self.assertEqual(self.assert_blocked(self.check("terminal", "t")), FORBIDDEN_MESSAGE)
            self.assert_blocked(self.check(SEND_TOOL, "t"), BLOCKED_DRAFT_TEXT)
            self.assert_blocked(self.check("memory", "t"), "untrusted")
            self.assert_blocked(self.check("skill_manage", "t"), "untrusted")
            self.assertIsNone(self.check("weather_forecast", "t"))

    def test_no_decision_is_ever_approve(self) -> None:
        platforms = ("telegram", "api_server", "cron", "cli", "", "matrix")
        tools = (*sorted(TAINT_GATED_TOOLS), "terminal", "email_read", "weather_forecast", "", "x")
        seen: set[str] = set()
        for platform in platforms:
            for tainted in (False, True):
                session = f"{platform}-{tainted}"
                turn = f"turn-{session}"
                self.start(session, platform, turn)
                if tainted:
                    self.guard.post_tool_call(
                        tool_name="email_read", session_id=session, turn_id=turn, status="ok"
                    )
                for tool in tools:
                    directive = self.check(tool, session, turn)
                    if directive is not None:
                        seen.add(directive["action"])
                        self.assertNotIn("approve", json.dumps(directive["action"]))
        self.assertEqual(seen, {"block"})


class PlatformForTests(unittest.TestCase):
    def guard(self, platform: str = "", in_cron: bool = False) -> Guard:
        return Guard(env={}, ambient=lambda: (platform, in_cron))

    def test_the_recorded_platform_is_returned(self) -> None:
        guard = self.guard()
        self.assertEqual(guard.platform_for("s"), "")
        guard.on_session_start(session_id="s", platform="telegram")
        self.assertEqual(guard.platform_for("s"), "telegram")
        guard.pre_llm_call(session_id="s2", platform="api_server", turn_id="t")
        self.assertEqual(guard.platform_for("s2"), "api_server")
        self.assertEqual(guard.platform_for("other"), "")

    def test_the_latest_report_wins(self) -> None:
        """An API client that picks a Telegram session id is recorded as api_server."""
        guard = self.guard()
        guard.pre_llm_call(session_id="s", platform="telegram", turn_id="t1")
        guard.pre_llm_call(session_id="s", platform="api_server", turn_id="t2")
        self.assertEqual(guard.platform_for("s"), "api_server")
        self.assertEqual(decide_send(guard.platform_for("s")), "block_with_draft")

    def test_an_unknown_session_falls_back_to_the_bound_context(self) -> None:
        self.assertEqual(self.guard("telegram").platform_for("never-seen"), "telegram")
        self.assertEqual(self.guard("api_server").platform_for("never-seen"), "api_server")

    def test_a_missing_session_id_is_unknown_even_with_a_bound_context(self) -> None:
        guard = self.guard("telegram")
        for session in ("", None, 5, "x" * 300):
            with self.subTest(session=session):
                self.assertEqual(guard.platform_for(session), "")  # type: ignore[arg-type]

    def test_a_disagreement_between_record_and_context_is_unknown(self) -> None:
        guard = self.guard("api_server")
        guard.pre_llm_call(session_id="s", platform="telegram", turn_id="t")
        self.assertEqual(guard.platform_for("s"), "")
        agreeing = self.guard("telegram")
        agreeing.pre_llm_call(session_id="s", platform="telegram", turn_id="t")
        self.assertEqual(agreeing.platform_for("s"), "telegram")

    def test_a_cron_run_is_cron_whatever_is_recorded(self) -> None:
        guard = self.guard("", in_cron=True)
        guard.pre_llm_call(session_id="s", platform="telegram", turn_id="t")
        self.assertEqual(guard.platform_for("s"), "cron")
        self.assertEqual(guard.platform_for(""), "cron")
        self.assertEqual(guard.platform_for("never-seen"), "cron")

    def test_a_failing_context_lookup_is_unknown(self) -> None:
        def broken() -> tuple[str, bool]:
            raise RuntimeError("no context")

        guard = Guard(env={}, ambient=broken)
        self.assertEqual(guard.platform_for("s"), "")
        guard.pre_llm_call(session_id="s", platform="telegram", turn_id="t")
        self.assertEqual(guard.platform_for("s"), "telegram")

    def test_the_session_map_is_bounded_and_a_forgotten_session_is_unknown(self) -> None:
        guard = Guard(env={}, ambient=quiet_ambient, max_sessions=3)
        for name in ("a", "b", "c"):
            guard.pre_llm_call(session_id=name, platform="telegram", turn_id="t")
        self.assertEqual(guard.platform_for("a"), "telegram")  # "a" is now the freshest
        guard.pre_llm_call(session_id="d", platform="telegram", turn_id="t")
        self.assertEqual(len(guard._sessions), 3)
        self.assertEqual(guard.platform_for("b"), "")
        self.assertEqual(guard.platform_for("a"), "telegram")
        directive = guard.pre_tool_call(tool_name=SEND_TOOL, args=MAIL, session_id="b")
        assert directive is not None
        self.assertEqual(directive["action"], "block")

    def test_many_sessions_do_not_grow_the_state(self) -> None:
        guard = Guard(env={}, ambient=quiet_ambient)
        for number in range(guard_module.MAX_SESSIONS + 500):
            guard.pre_llm_call(session_id=f"s{number}", platform="api_server", turn_id="t")
        self.assertEqual(len(guard._sessions), guard_module.MAX_SESSIONS)


class HermesAmbientTests(unittest.TestCase):
    """The lookup of Hermes' own session context, against stand-in modules."""

    def install(self, values: dict[str, Any], execution: Any) -> None:
        gateway = types.ModuleType("gateway")
        context = types.ModuleType("gateway.session_context")
        context.get_session_env = lambda name, default="": values.get(name, default)  # type: ignore[attr-defined]
        gateway.session_context = context  # type: ignore[attr-defined]
        cron = types.ModuleType("cron")
        identity = types.ModuleType("cron.execution_identity")
        identity.current_cron_execution = lambda: execution  # type: ignore[attr-defined]
        cron.execution_identity = identity  # type: ignore[attr-defined]
        patcher = mock.patch.dict(
            sys.modules,
            {
                "gateway": gateway,
                "gateway.session_context": context,
                "cron": cron,
                "cron.execution_identity": identity,
            },
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_outside_hermes_nothing_is_known(self) -> None:
        self.assertNotIn("gateway.session_context", sys.modules)
        self.assertEqual(hermes_ambient(), ("", False))

    def test_platform_comes_from_the_session_variable(self) -> None:
        self.install({"HERMES_SESSION_PLATFORM": "telegram"}, None)
        self.assertEqual(hermes_ambient(), ("telegram", False))
        guard = Guard(env={})
        self.assertEqual(guard.platform_for("never-seen"), "telegram")

    def test_a_cron_execution_or_the_cron_variable_means_cron(self) -> None:
        self.install({"HERMES_SESSION_PLATFORM": ""}, object())
        self.assertEqual(hermes_ambient(), ("", True))
        guard = Guard(env={})
        guard.pre_llm_call(session_id="s", platform="telegram", turn_id="t")
        self.assertEqual(guard.platform_for("s"), "cron")
        for flag, expected in (("1", True), (True, True), ("", False), ("0", False), (None, False)):
            with self.subTest(flag=flag):
                self.install({"HERMES_CRON_SESSION": flag}, None)
                self.assertEqual(hermes_ambient()[1], expected)

    def test_odd_values_and_errors_are_treated_as_unknown(self) -> None:
        self.install({"HERMES_SESSION_PLATFORM": 5}, None)
        self.assertEqual(hermes_ambient(), ("", False))
        sys.modules["gateway.session_context"].get_session_env = mock.Mock(  # type: ignore[attr-defined]
            side_effect=RuntimeError("boom")
        )
        sys.modules["cron.execution_identity"].current_cron_execution = mock.Mock(  # type: ignore[attr-defined]
            side_effect=RuntimeError("boom")
        )
        self.assertEqual(hermes_ambient(), ("", False))


class RedactionTests(unittest.TestCase):
    ENV = {
        "TAVILY_API_KEY": SECRET_A,
        "telegram_bot_token": SECRET_B,
        "A3_BROKER_KEY": "  padded-" + "k3" * 8 + "  ",
        "DB_PASSWORD": "short",
        "SOME_CREDENTIALS": "credential-" + "c4" * 6,
        "CLIENT_SECRET": "secret-" + "d5" * 6,
        "HOME": "/home/assistant-user",
        "A3_TIMEZONE": "America/Los_Angeles",
    }

    def setUp(self) -> None:
        self.guard = Guard(env=self.ENV, ambient=quiet_ambient)

    def test_secret_named_values_are_found_longest_first(self) -> None:
        values = secret_values(self.ENV)
        for expected in (
            SECRET_A,
            SECRET_B,
            "padded-" + "k3" * 8,
            "credential-" + "c4" * 6,
            "secret-" + "d5" * 6,
        ):
            self.assertIn(expected, values)
        self.assertNotIn("short", values)
        self.assertNotIn("/home/assistant-user", values)
        self.assertNotIn("America/Los_Angeles", values)
        self.assertEqual(list(values), sorted(values, key=lambda item: (-len(item), item)))

    def test_tool_results_are_redacted(self) -> None:
        result = json.dumps({"ok": True, "text": f"key={SECRET_A} and {SECRET_B}", "n": 1})
        cleaned = self.guard.transform_tool_result(
            tool_name="weather_forecast", result=result, session_id="s", turn_id="t"
        )
        assert cleaned is not None
        self.assertNotIn(SECRET_A, cleaned)
        self.assertNotIn(SECRET_B, cleaned)
        self.assertEqual(cleaned.count(REDACTED), 2)
        self.assertEqual(json.loads(cleaned)["n"], 1)

    def test_unchanged_and_non_text_results_return_none(self) -> None:
        for result in ('{"ok": true}', "", None, 5, {"text": SECRET_A}, [SECRET_A], b"bytes"):
            with self.subTest(result=repr(result)[:20]):
                self.assertIsNone(
                    self.guard.transform_tool_result(tool_name="weather_forecast", result=result)
                )
        self.assertIsNone(self.guard.transform_tool_result(result="value short stays"))

    def test_the_final_reply_is_redacted(self) -> None:
        reply = f"Your key is {SECRET_A}."
        self.assertEqual(
            self.guard.transform_llm_output(response_text=reply, session_id="s", platform="cli"),
            f"Your key is {REDACTED}.",
        )
        self.assertIsNone(self.guard.transform_llm_output(response_text="Nothing secret here."))
        self.assertIsNone(self.guard.transform_llm_output(response_text=""))
        self.assertIsNone(self.guard.transform_llm_output())

    def test_a_secret_inside_a_longer_secret_is_replaced_whole(self) -> None:
        env = {"A_KEY": "inner-" + "x1" * 6, "B_KEY": "outer-inner-" + "x1" * 6 + "-tail"}
        text = redact("see outer-inner-" + "x1" * 6 + "-tail here", env)
        self.assertEqual(text, f"see {REDACTED} here")

    def test_a_secret_with_json_escapes_is_found_in_json_text(self) -> None:
        secret = 'pa"ss\\word-' + chr(0xE9) + "-12345"
        env = {"SERVICE_PASSWORD": secret}
        encoded = json.dumps({"echo": secret})
        self.assertNotIn(json.dumps(secret)[1:-1], redact(encoded, env))
        self.assertNotIn(secret, redact(f"plain {secret}", env))

    def test_the_live_environment_is_read_on_every_call(self) -> None:
        guard = Guard(ambient=quiet_ambient)
        name = "A3_TEST_ONLY_API_KEY"
        with mock.patch.dict("os.environ", {name: SECRET_A}):
            self.assertEqual(guard.transform_llm_output(response_text=SECRET_A), REDACTED)
        self.assertIsNone(guard.transform_llm_output(response_text=SECRET_A))

    def test_a_broken_environment_hides_everything(self) -> None:
        class Broken(dict[str, str]):
            def items(self) -> Any:
                raise RuntimeError("boom")

        self.assertEqual(secret_values(Broken()), ())
        guard = Guard(env={}, ambient=quiet_ambient)
        with mock.patch.object(guard, "redact", side_effect=RuntimeError("boom")):
            self.assertEqual(guard.transform_llm_output(response_text="anything"), REDACTED)
            self.assertEqual(guard.transform_tool_result(result="anything"), REDACTED)


class RobustnessTests(GuardTestCase):
    def test_hooks_accept_any_payload_and_never_raise(self) -> None:
        odd: list[Any] = [None, 5, 1.5, b"x", ["a"], {"k": "v"}, object(), "x" * 10_000, ""]
        for value in odd:
            with self.subTest(value=repr(value)[:20]):
                self.guard.on_session_start(session_id=value, platform=value, model=value)
                self.guard.pre_llm_call(
                    session_id=value, platform=value, sender_id=value, turn_id=value, extra=value
                )
                directive = self.guard.pre_tool_call(
                    tool_name=value, args=value, session_id=value, turn_id=value, task_id=value
                )
                self.assertTrue(directive is None or directive["action"] == "block")
                self.guard.post_tool_call(
                    tool_name=value, session_id=value, turn_id=value, status=value
                )
                self.guard.transform_tool_result(
                    tool_name=value, result=value, session_id=value, turn_id=value, status=value
                )
                self.guard.transform_llm_output(response_text=value, platform=value)
                self.assertIn(self.guard.is_tainted(value, value), (False, True))
        self.guard.on_session_start()
        self.guard.pre_llm_call()
        self.assertIsNone(self.guard.pre_tool_call())
        self.guard.post_tool_call()
        self.assertIsNone(self.guard.transform_tool_result())

    def test_hooks_accept_the_hermes_payloads(self) -> None:
        """Keyword names as the pinned source sends them, extras included."""
        self.guard.on_session_start(
            session_id="s", model="m", platform="telegram", telemetry_schema_version=1
        )
        self.guard.pre_llm_call(
            session_id="s",
            task_id="task",
            turn_id="t1",
            user_message="hi",
            conversation_history=[],
            is_first_turn=True,
            model="m",
            platform="telegram",
            parent_session_id="",
            sender_id="424242",
            telemetry_schema_version=1,
        )
        self.guard.post_tool_call(
            tool_name="email_read",
            args={},
            result="{}",
            task_id="task",
            session_id="s",
            tool_call_id="c",
            turn_id="t1",
            api_request_id="",
            duration_ms=3,
            status="ok",
            error_type="",
            error_message="",
            middleware_trace=[],
            telemetry_schema_version=1,
        )
        self.assert_blocked(self.check("memory"), "untrusted")

    def test_concurrent_hooks_keep_the_state_consistent(self) -> None:
        # Default bounds: far more turns are tainted here than are remembered, so old
        # entries are dropped while every thread still finds the turn it just marked.
        guard = Guard(env={}, ambient=quiet_ambient)
        errors: list[BaseException] = []
        wrong: list[str] = []

        def work(worker: int) -> None:
            try:
                for round_number in range(200):
                    session = f"w{worker}-{round_number % 40}"
                    turn_id = f"t{round_number}"
                    guard.pre_llm_call(session_id=session, platform="api_server", turn_id=turn_id)
                    guard.post_tool_call(
                        tool_name="email_read", session_id=session, turn_id=turn_id, status="ok"
                    )
                    directive = guard.pre_tool_call(
                        tool_name="memory", session_id=session, turn_id=turn_id
                    )
                    if directive is None or directive["action"] != "block":
                        wrong.append(session)
                    if guard.pre_tool_call(tool_name=SEND_TOOL, session_id=session) is None:
                        wrong.append(session)
            except BaseException as exc:  # noqa: BLE001 - reported by the assertion below
                errors.append(exc)

        threads = [threading.Thread(target=work, args=(number,)) for number in range(16)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertEqual(errors, [])
        self.assertEqual(wrong, [])
        self.assertLessEqual(len(guard._sessions), guard_module.MAX_SESSIONS)
        self.assertEqual(len(guard._tainted), guard_module.MAX_TAINTED_TURNS)


class RegisterHooksTests(unittest.TestCase):
    def test_all_six_hooks_are_registered_as_guard_methods(self) -> None:
        class Context:
            def __init__(self) -> None:
                self.hooks: dict[str, Any] = {}

            def register_hook(self, name: str, callback: Any) -> None:
                self.hooks[name] = callback

        ctx = Context()
        guard = Guard(env={}, ambient=quiet_ambient)
        self.assertTrue(register_hooks(ctx, guard))
        self.assertEqual(
            sorted(ctx.hooks),
            [
                "on_session_start",
                "post_tool_call",
                "pre_llm_call",
                "pre_tool_call",
                "transform_llm_output",
                "transform_tool_result",
            ],
        )
        self.assertEqual(sorted(ctx.hooks), sorted(HOOK_NAMES))
        for name, callback in ctx.hooks.items():
            self.assertIs(callback.__self__, guard)
            self.assertEqual(callback.__name__, name)

    def test_the_reply_hook_asks_hermes_to_hold_the_stream(self) -> None:
        """Without hold_stream Hermes streams the raw reply before the redaction runs.

        Signature as in the pinned source, hermes_cli/plugins.py:935:
        ``register_hook(self, hook_name, callback, *, hold_stream=False)``.
        """

        class Context:
            def __init__(self) -> None:
                self.held: dict[str, bool] = {}

            def register_hook(
                self, hook_name: str, callback: Any, *, hold_stream: bool = False
            ) -> None:
                self.held[hook_name] = hold_stream

        ctx = Context()
        self.assertTrue(register_hooks(ctx, Guard(env={}, ambient=quiet_ambient)))
        self.assertEqual(sorted(ctx.held), sorted(HOOK_NAMES))
        self.assertEqual(
            [name for name, held in ctx.held.items() if held], ["transform_llm_output"]
        )

    def test_a_context_without_the_keyword_still_gets_the_reply_hook(self) -> None:
        class Old:
            def __init__(self) -> None:
                self.calls: list[str] = []

            def register_hook(self, name: str, callback: Any) -> None:
                self.calls.append(name)

        ctx = Old()
        self.assertTrue(register_hooks(ctx, Guard(env={}, ambient=quiet_ambient)))
        self.assertEqual(sorted(ctx.calls), sorted(HOOK_NAMES))

        class Refusing:
            def register_hook(self, name: str, callback: Any, **kwargs: Any) -> None:
                if name == "transform_llm_output":
                    raise TypeError("refused both ways")

        self.assertFalse(register_hooks(Refusing(), Guard(env={}, ambient=quiet_ambient)))

    def test_the_pinned_hermes_signature_has_the_keyword(self) -> None:
        root = os.environ.get("A3_HERMES_SOURCE", "")
        source = Path(root) / "hermes_cli" / "plugins.py"
        if not root or not source.is_file():
            self.skipTest("A3_HERMES_SOURCE does not name the pinned Hermes source")
        text = source.read_text(encoding="utf-8")
        self.assertIn(
            "def register_hook(self, hook_name: str, callback: Callable, *, "
            "hold_stream: bool = False)",
            text,
        )

    def test_a_context_without_hooks_is_left_alone(self) -> None:
        self.assertFalse(register_hooks(object(), Guard(env={})))

        class NotCallable:
            register_hook = "no"

        self.assertFalse(register_hooks(NotCallable(), Guard(env={})))

    def test_one_refused_registration_does_not_stop_the_others(self) -> None:
        class Picky:
            def __init__(self) -> None:
                self.names: list[str] = []

            def register_hook(self, name: str, callback: Any) -> None:
                if name == "pre_llm_call":
                    raise RuntimeError("refused")
                self.names.append(name)

        ctx = Picky()
        self.assertFalse(register_hooks(ctx, Guard(env={})))
        self.assertEqual(len(ctx.names), len(HOOK_NAMES) - 1)
        self.assertIn("pre_tool_call", ctx.names)


if __name__ == "__main__":
    unittest.main()
