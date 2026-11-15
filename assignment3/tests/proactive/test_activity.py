"""Activity capture tests (T-PRO-02, T-PRO-10): one turn record per user turn, built from hook
calls, holding no message text.

``HermesTurn`` is a test double of the Hermes hook dispatch: it calls the recorder with the
keyword arguments that Hermes v0.22.7 passes (listed in the docstring of ``activity.py``),
message text included, so that the tests can show that none of it is stored. A real ``Ledger``
in a temporary directory with a fixed clock (``FixedClock``, a test double) stores the
records. Nothing here is live evidence.
"""

from __future__ import annotations

import enum
import hashlib
import json
import tempfile
import unittest
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from a3_assistant import activity, ledger
from a3_assistant.activity import (
    ROUTER_UNAVAILABLE_MODEL,
    TOOL_CATEGORIES,
    ActivityRecorder,
    channel_for,
    cron_trigger,
    make_label,
    platform_name,
    route_for,
    session_hash,
)
from a3_assistant.ledger import KIND_FIELDS, LABEL_MAX_CHARS, STREAM_ACTIVITY, Ledger

ZONE = ZoneInfo("America/Los_Angeles")
NOW = datetime(2026, 11, 14, 17, 0, tzinfo=UTC)
DAY = date(2026, 11, 14)
LOCAL_MODEL = "gemma4-a3:e2b-mlx"
CLOUD_MODEL = "gpt-5.1-codex"

# Invented words that only the message text of the turns below contains.
SECRET_WORDS = (
    "Lanternfish",
    "kelpforest",
    "Marrowby",
    "sandpiper",
    "barnacle",
    "Tidewater",
    "brineshrimp",
    "periwinkle",
)


class FixedClock:
    """Test double of the system clock."""

    def __init__(self, now: datetime) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now


class Platform(enum.Enum):
    """Stand-in for the platform enum of the Hermes gateway."""

    TELEGRAM = "telegram"


class HermesTurn:
    """Test double of the Hermes hook dispatch for one turn of one session."""

    def __init__(
        self,
        recorder: ActivityRecorder,
        session_id: str = "session-a",
        platform: object = "telegram",
        turn_id: str | None = None,
    ) -> None:
        self.recorder = recorder
        self.session_id = session_id
        self.platform = platform
        self.turn_id = turn_id if turn_id is not None else f"{session_id}:task:0001"
        self.history = [{"role": "user", "content": "Earlier: the brineshrimp tank needs care."}]

    def start(self, message: str = "Plan my Saturday around the Lanternfish meetup.") -> None:
        self.recorder.on_pre_llm_call(
            session_id=self.session_id,
            task_id="task",
            turn_id=self.turn_id,
            user_message=message,
            conversation_history=self.history,
            is_first_turn=False,
            model="a3-routed",
            platform=self.platform,
            parent_session_id="",
            sender_id="owner-1",
        )

    def tool(self, name: str, result: object, *, status: str = "ok", **args: object) -> None:
        self.recorder.on_post_tool_call(
            tool_name=name,
            args=args,
            result=result,
            task_id="task",
            session_id=self.session_id,
            tool_call_id="call-1",
            turn_id=self.turn_id,
            api_request_id="request-1",
            duration_ms=12,
            status=status,
            error_type=None,
            error_message=None,
            middleware_trace=[],
        )

    def served_by(self, model: str | None) -> None:
        self.recorder.on_post_api_request(
            task_id="task",
            turn_id=self.turn_id,
            api_request_id="request-1",
            session_id=self.session_id,
            platform=self.platform,
            model="a3-routed",
            provider="custom",
            api_mode="codex_responses",
            api_call_count=1,
            api_duration=0.4,
            started_at=0.0,
            ended_at=0.4,
            first_chunk_at=None,
            finish_reason="stop",
            message_count=3,
            response_model=model,
            response={"assistant_message": {"content": "The periwinkle survey is at noon."}},
            usage=None,
            context_length=None,
            assistant_message=None,
            assistant_content_chars=33,
            assistant_tool_call_count=0,
            moa_references=None,
        )

    def finish(self, reply: str = "Done: the Tidewater plan is ready.") -> None:
        self.recorder.on_post_llm_call(
            session_id=self.session_id,
            task_id="task",
            turn_id=self.turn_id,
            user_message="Plan my Saturday around the Lanternfish meetup.",
            assistant_response=reply,
            conversation_history=self.history,
            model="a3-routed",
            platform=self.platform,
            side_question_token=None,
        )

    def end(self, *, completed: bool = True, interrupted: bool = False) -> None:
        """The ``on_session_end`` call that closes every turn (agent/turn_finalizer.py)."""
        self.recorder.on_session_end(
            session_id=self.session_id,
            task_id="task",
            turn_id=self.turn_id,
            completed=completed,
            failed=False,
            interrupted=interrupted,
            turn_exit_reason="text_response(stop)" if completed else "interrupted",
            model="a3-routed",
            platform=self.platform,
        )


def json_result(**fields: object) -> str:
    return json.dumps(fields)


DRAFT_SAVED = json_result(
    ok=True,
    draft_id="draft-7",
    status="draft_saved_not_sent",
    sent=False,
    to=["marrowby@example.org"],
    subject="Lanternfish survey notes",
)
SEND_FILED = json_result(
    ok=True,
    status="approval_required",
    sent=False,
    code="QX7P2",
    to=["harbour@example.net"],
    subject="Kelpforest permit",
)
SEND_HELD = json_result(
    ok=False,
    status="blocked_draft_offered",
    draft_id="draft-8",
    error={"code": "send_blocked", "message": "blocked, draft offered"},
)


class RecorderCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "data"
        self.ledger = Ledger(self.root, ZONE, FixedClock(NOW))
        self.recorder = ActivityRecorder(lambda: self.ledger, env={})

    def records(self) -> list[dict[str, object]]:
        return self.ledger.read_day(STREAM_ACTIVITY, DAY)

    def turn_records(self) -> list[dict[str, object]]:
        return [record for record in self.records() if record["kind"] == "turn"]

    def run_turn(self, turn: HermesTurn, *tools: str, model: str | None = None) -> None:
        """One whole turn in the order Hermes calls the hooks."""
        turn.start()
        for name in tools:
            turn.tool(name, json_result(ok=True))
        turn.served_by(model)
        turn.finish()
        turn.end()


class TurnRecordTest(RecorderCase):
    def test_a_turn_becomes_one_turn_record(self) -> None:
        turn = HermesTurn(self.recorder)
        self.run_turn(
            turn, "weather_forecast", "calendar_list_events", "weather_forecast", model=LOCAL_MODEL
        )
        (record,) = self.records()
        self.assertEqual(list(record), ["v", "ts", "kind", "id", *KIND_FIELDS["turn"]])
        self.assertEqual(record["channel"], "telegram")
        self.assertEqual(record["session"], hashlib.sha256(b"session-a").hexdigest()[:16])
        self.assertEqual(record["label"], "calendar, weather")
        self.assertEqual(record["tools"], ["weather_forecast", "calendar_list_events"])
        self.assertEqual(record["route"], "local")
        self.assertEqual(record["outcome"], "ok")
        self.assertEqual(self.recorder.failures, 0)

    def test_the_platform_names_the_channel(self) -> None:
        cases: list[tuple[object, str]] = [
            ("telegram", "telegram"),
            ("api_server", "web_ui"),
            ("cli", "cli"),
            ("discord", "unknown"),
            ("", "unknown"),
            (Platform.TELEGRAM, "telegram"),
        ]
        for index, (platform, _) in enumerate(cases):
            self.run_turn(HermesTurn(self.recorder, f"session-{index}", platform))
        channels = [channel for _, channel in cases]
        self.assertEqual([record["channel"] for record in self.records()], channels)
        self.assertEqual(channel_for(" API_SERVER "), "web_ui")
        self.assertEqual(platform_name(7), "")

    def test_a_cron_run_is_not_recorded(self) -> None:
        cron = HermesTurn(self.recorder, "cron-session", "cron")
        cron.start("Run the a3-watcher check.")
        cron.tool("email_create_draft", DRAFT_SAVED)
        cron.served_by(CLOUD_MODEL)
        cron.finish("[SILENT] Nothing new to report since the last check.")
        self.assertEqual(self.records(), [])
        self.assertFalse(self.ledger.day_file(STREAM_ACTIVITY, DAY).exists())

    def test_a_delegated_child_agent_is_not_a_user_turn(self) -> None:
        # T-PRO-11: a child agent (Hermes platform "subagent") is auxiliary work of the turn
        # that started it; only that parent turn is a request from the user.
        parent = HermesTurn(self.recorder, "session-a", "telegram", turn_id="session-a:task:1")
        parent.start()
        child = HermesTurn(self.recorder, "child-session", "subagent", turn_id="child:task:1")
        child.start("Look up the Lanternfish survey dates.")
        child.tool("calendar_list_events", json_result(ok=True))
        child.served_by(CLOUD_MODEL)
        child.finish()
        parent.tool("delegate_task", json_result(ok=True))
        parent.served_by(LOCAL_MODEL)
        parent.finish()
        (record,) = self.records()
        self.assertEqual(
            (record["channel"], record["tools"], record["route"]),
            ("telegram", ["delegate_task"], "local"),
        )

    def test_the_route_follows_the_model_that_served_the_turn(self) -> None:
        cases = [
            (LOCAL_MODEL, "local", "ok"),
            ("Gemma-4-E2B", "local", "ok"),
            (CLOUD_MODEL, "cloud", "ok"),
            (None, "unknown", "ok"),
            (ROUTER_UNAVAILABLE_MODEL, "unknown", "error"),
        ]
        for index, (model, _, _) in enumerate(cases):
            self.run_turn(HermesTurn(self.recorder, f"session-{index}"), model=model)
        found = [(record["route"], record["outcome"]) for record in self.records()]
        self.assertEqual(found, [(route, outcome) for _, route, outcome in cases])

    def test_the_last_served_model_wins_and_a_named_local_model_is_local(self) -> None:
        turn = HermesTurn(self.recorder)
        turn.start()
        turn.served_by(CLOUD_MODEL)
        turn.served_by(LOCAL_MODEL)
        turn.served_by(None)
        turn.finish()
        self.assertEqual(self.records()[0]["route"], "local")
        self.assertEqual(
            route_for("tidepool-local:7b", {"A3_LOCAL_MODEL": "tidepool-local:7b"}), "local"
        )
        self.assertEqual(route_for("tidepool-local:7b", {}), "cloud")

    def test_router_unavailable_name_matches_the_routing_proxy(self) -> None:
        from a3_router.synth import SYNTHETIC_MODEL

        self.assertEqual(ROUTER_UNAVAILABLE_MODEL, SYNTHETIC_MODEL)


class LabelTest(RecorderCase):
    def test_labels_are_built_from_tool_categories_only(self) -> None:
        self.assertEqual(make_label(set()), "conversation")
        self.assertEqual(make_label({"weather", "calendar"}), "calendar, weather")
        everything = set(activity.CATEGORY_ORDER)
        label = make_label(everything)
        self.assertLessEqual(len(label), LABEL_MAX_CHARS)
        self.assertTrue(label.startswith("calendar, inbox"))
        self.assertRegex(label, r" \+\d+ more\Z")

    def test_a_turn_without_tools_is_a_conversation_and_unknown_tools_are_other(self) -> None:
        self.run_turn(HermesTurn(self.recorder, "session-1"))
        self.run_turn(HermesTurn(self.recorder, "session-2"), "skill_view", "deadline_list")
        labels = [record["label"] for record in self.records()]
        self.assertEqual(labels, ["conversation", "deadlines, other"])

    def test_every_label_the_recorder_builds_is_stored_unchanged(self) -> None:
        # The ledger accepts category names only; every subset of categories (4096 of them)
        # gives a label that it keeps exactly as built, within 40 characters.
        categories = activity.CATEGORY_ORDER
        self.assertEqual(categories, ledger.TASK_CATEGORIES)
        for mask in range(1 << len(categories)):
            chosen = {name for bit, name in enumerate(categories) if mask >> bit & 1}
            label = make_label(chosen)
            self.assertLessEqual(len(label), LABEL_MAX_CHARS)
            self.assertEqual(ledger._check_label(label), label, label)

    def test_every_tool_of_the_plugin_has_a_category(self) -> None:
        from a3_assistant import ledger_tools, manifest

        names = [tool.name for tool in manifest.all_tools()]
        names += [tool.name for tool in ledger_tools.LEDGER_TOOLS]
        names += ["calendar_conflicts", "calendar_suggest_slot", "meeting_prep", "memory_sources"]
        self.assertEqual([name for name in names if name not in TOOL_CATEGORIES], [])
        self.assertEqual(set(TOOL_CATEGORIES.values()) - set(activity.CATEGORY_ORDER), set())


class NoMessageTextTest(RecorderCase):
    def test_activity_records_hold_no_message_text(self) -> None:
        turn = HermesTurn(self.recorder)
        turn.start("Please ask Marrowby whether the Lanternfish kelpforest survey moved.")
        turn.tool(
            "email_read",
            json_result(ok=True, untrusted_content={"body": "The sandpiper and barnacle count."}),
            message_id="m-1",
        )
        turn.tool(
            "email_create_draft",
            DRAFT_SAVED,
            to="marrowby@example.org",
            subject="Lanternfish survey notes",
            body="The kelpforest transect starts at the Tidewater pier.",
        )
        turn.tool("email_send", SEND_FILED, subject="Kelpforest permit", body="periwinkle plan")
        turn.served_by(CLOUD_MODEL)
        turn.finish("Saved the Tidewater draft; the brineshrimp note is filed.")
        kinds = [record["kind"] for record in self.records()]
        self.assertEqual(kinds, ["draft_created", "approval_requested", "turn"])
        stored = b"".join(path.read_bytes() for path in self.root.rglob("*") if path.is_file())
        self.assertTrue(stored)
        for word in SECRET_WORDS:
            self.assertNotIn(word.lower().encode(), stored.lower(), word)
        self.assertNotIn(b"example.org", stored)
        self.assertNotIn(b"QX7P2", stored)


class MailToolTest(RecorderCase):
    def test_saved_drafts_and_filed_send_requests_are_recorded(self) -> None:
        turn = HermesTurn(self.recorder)
        turn.start()
        turn.tool("email_create_draft", DRAFT_SAVED)
        turn.tool("email_create_draft", json_result(ok=False, error={"code": "bad_argument"}))
        turn.tool("email_create_draft", DRAFT_SAVED, status="error")
        turn.tool("email_create_draft", "not json at all")
        turn.tool("email_send", SEND_FILED)
        turn.finish()
        records = self.records()
        self.assertEqual(
            [record["kind"] for record in records], ["draft_created", "approval_requested", "turn"]
        )
        session = session_hash("session-a")
        for record in records[:2]:
            self.assertEqual((record["channel"], record["session"]), ("telegram", session))
        self.assertEqual(records[2]["label"], "email draft, send request")
        self.assertEqual(records[2]["outcome"], "ok")

    def test_a_send_held_back_marks_the_turn_held_and_files_nothing(self) -> None:
        turn = HermesTurn(self.recorder, platform="api_server")
        turn.start()
        turn.tool("email_send", SEND_HELD)
        turn.finish()
        (record,) = self.records()
        self.assertEqual((record["channel"], record["outcome"]), ("web_ui", "held"))

    def test_a_tool_call_blocked_by_a_hook_marks_the_turn_held(self) -> None:
        turn = HermesTurn(self.recorder)
        turn.start()
        turn.tool("terminal", json_result(error="Tool blocked by policy"), status="blocked")
        turn.finish()
        (record,) = self.records()
        self.assertEqual(
            (record["outcome"], record["label"], record["tools"]), ("held", "other", ["terminal"])
        )


class TurnLifecycleTest(RecorderCase):
    def test_a_turn_without_a_reply_is_written_as_error_at_its_own_end(self) -> None:
        # Hermes skips post_llm_call for an empty or interrupted reply, but on_session_end
        # closes every turn: the turn is written then, with the time and day of its end,
        # not hours later when the session's next turn starts.
        clock = FixedClock(datetime(2026, 11, 15, 7, 50, tzinfo=UTC))  # 23:50 local, 11-14
        book = Ledger(self.root, ZONE, clock)
        recorder = ActivityRecorder(lambda: book, env={})
        turn = HermesTurn(recorder, turn_id="session-a:task:0001")
        turn.start()
        turn.tool("calendar_list_events", json_result(ok=True))
        turn.served_by(CLOUD_MODEL)
        turn.end(completed=False, interrupted=True)
        (record,) = book.read_day(STREAM_ACTIVITY, DAY)
        self.assertEqual(record["ts"], "2026-11-15T07:50:00Z")
        self.assertEqual(
            (record["label"], record["route"], record["outcome"]), ("calendar", "cloud", "error")
        )
        clock.now = datetime(2026, 11, 15, 16, 0, tzinfo=UTC)  # the next morning
        self.run_turn(HermesTurn(recorder, turn_id="session-a:task:0002"), model=LOCAL_MODEL)
        (morning,) = book.read_day(STREAM_ACTIVITY, date(2026, 11, 15))
        self.assertEqual(morning["outcome"], "ok")
        self.assertEqual(len(book.read_day(STREAM_ACTIVITY, DAY)), 1)

    def test_a_finished_turn_is_not_written_again_at_its_end(self) -> None:
        turn = HermesTurn(self.recorder)
        self.run_turn(turn, "weather_forecast")
        turn.end()
        (record,) = self.records()
        self.assertEqual(record["outcome"], "ok")

    def test_the_command_line_end_of_a_cut_short_run_closes_its_turn(self) -> None:
        # hermes_cli/cli_shutdown.py fires on_session_end without a turn id.
        turn = HermesTurn(self.recorder, "cli-session", "cli", turn_id="cli-session:task:1")
        turn.start()
        self.recorder.on_session_end(
            session_id="cli-session",
            completed=False,
            interrupted=True,
            model="a3-routed",
            platform="cli",
            reason="keyboard_interrupt",
        )
        (record,) = self.records()
        self.assertEqual((record["channel"], record["outcome"]), ("cli", "error"))
        self.recorder.on_session_end(session_id="unknown-session")
        self.assertEqual(len(self.records()), 1)
        self.assertEqual(self.recorder.failures, 0)

    def test_a_turn_without_post_llm_call_is_written_as_error_when_the_next_starts(self) -> None:
        first = HermesTurn(self.recorder, turn_id="session-a:task:0001")
        first.start()
        first.tool("calendar_list_events", json_result(ok=True))
        second = HermesTurn(self.recorder, turn_id="session-a:task:0002")
        second.start()
        second.finish()
        records = self.records()
        self.assertEqual(
            [(record["label"], record["outcome"]) for record in records],
            [("calendar", "error"), ("conversation", "ok")],
        )

    def test_the_oldest_running_turns_are_written_when_the_table_is_full(self) -> None:
        recorder = ActivityRecorder(lambda: self.ledger, env={}, max_open_turns=2)
        for index in range(3):
            HermesTurn(recorder, f"session-{index}").start()
        (record,) = self.records()
        self.assertEqual(
            (record["session"], record["outcome"]), (session_hash("session-0"), "error")
        )

    def test_the_turn_id_keeps_a_turn_across_a_session_rotation(self) -> None:
        before = HermesTurn(self.recorder, "session-a", turn_id="session-a:task:0009")
        before.start()
        after = HermesTurn(self.recorder, "session-b", turn_id="session-a:task:0009")
        after.tool("deadline_due_soon", json_result(ok=True))
        after.served_by(LOCAL_MODEL)
        after.finish()
        (record,) = self.records()
        self.assertEqual(record["session"], session_hash("session-a"))
        self.assertEqual((record["label"], record["route"]), ("deadlines", "local"))

    def test_hook_calls_without_a_turn_id_find_the_turn_of_their_session(self) -> None:
        turn = HermesTurn(self.recorder, turn_id="")
        turn.start()
        turn.tool("weather_forecast", json_result(ok=True))
        turn.finish()
        (record,) = self.records()
        self.assertEqual(record["label"], "weather")

    def test_calls_outside_a_running_turn_are_ignored(self) -> None:
        stray = HermesTurn(self.recorder, "session-z")
        stray.tool("email_create_draft", DRAFT_SAVED)
        stray.served_by(CLOUD_MODEL)
        stray.finish()
        other = HermesTurn(self.recorder, "session-y", turn_id="session-y:task:1")
        other.start()
        HermesTurn(self.recorder, "session-y", turn_id="another-turn").tool("memory", "{}")
        other.finish()
        (record,) = self.records()
        self.assertEqual(record["label"], "conversation")


class RobustnessTest(RecorderCase):
    def test_callbacks_never_raise_and_count_failures(self) -> None:
        def broken() -> Ledger | None:
            raise RuntimeError("the ledger factory failed")

        recorder = ActivityRecorder(broken, env={})
        with self.assertLogs("a3_assistant.activity", "WARNING") as logs:
            self.run_turn(HermesTurn(recorder), "weather_forecast")
        self.assertEqual(recorder.failures, 1)
        self.assertIn("RuntimeError", logs.output[0])
        odd: dict[str, Any] = {
            "session_id": 12,
            "turn_id": ["x"],
            "platform": object(),
            "tool_name": None,
            "result": b"\xff\xfe",
            "status": 5,
            "response_model": 3.5,
        }
        for _, callback in self.recorder.callbacks():
            callback("positional", **odd)
        self.recorder.on_post_tool_call(tool_name="email_send", result=bytearray(b"{"))
        self.assertEqual(self.recorder.failures, 0)

    def test_a_missing_ledger_is_counted_and_reported(self) -> None:
        recorder = ActivityRecorder(lambda: None, env={})
        with self.assertLogs("a3_assistant.activity", "WARNING") as logs:
            self.run_turn(HermesTurn(recorder))
        self.assertEqual(recorder.failures, 1)
        self.assertIn("no ledger directory", logs.output[0])

    def test_callbacks_cover_the_five_hooks(self) -> None:
        names = [name for name, _ in self.recorder.callbacks()]
        self.assertEqual(
            names,
            [
                "pre_llm_call",
                "post_tool_call",
                "post_api_request",
                "post_llm_call",
                "on_session_end",
            ],
        )


class HelperTest(unittest.TestCase):
    def test_session_hash(self) -> None:
        self.assertEqual(session_hash(""), "")
        self.assertEqual(session_hash("abc"), hashlib.sha256(b"abc").hexdigest()[:16])

    def test_cron_trigger_gives_the_trigger_and_the_operator_path(self) -> None:
        # SPEC section 1: a scheduled instant of None means run_now, anything else schedule.
        self.assertEqual(cron_trigger("builtin", "2026-11-14T16:00:00+00:00"), ("schedule", ""))
        # A run queued by Hermes trigger_job for the next tick: the operator endpoint and the
        # Hermes command line ("hermes cron run") look the same to the run, so the value
        # names the trigger_job path, not the endpoint alone (the docstring says so).
        self.assertEqual(cron_trigger("builtin", None), ("run_now", "api_jobs_run"))
        doc = cron_trigger.__doc__ or ""
        self.assertIn("hermes cron run", doc)
        self.assertIn("does not prove that the operator endpoint was used", " ".join(doc.split()))
        self.assertEqual(cron_trigger("direct", None), ("run_now", "direct"))
        self.assertEqual(cron_trigger("builtin", ""), ("schedule", ""))


if __name__ == "__main__":
    unittest.main()
