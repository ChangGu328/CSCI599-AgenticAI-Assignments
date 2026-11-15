"""Offline tests of ``scripts/m8_grader_tasks.py`` (the M8 grader-task runner, GT-01 to GT-26).

Nothing here reaches the deployed instance, Cloud Logging or gcloud, and nothing waits in
real time. ``FakeInstance`` is a TEST DOUBLE of the deployed instance: a loopback HTTP
server on 127.0.0.1 (port 0) that imitates the interface relayed from the M7 design (``/``,
``/health``, ``/v1/chat/completions`` with a bearer key). ``FakeGcloud`` is a TEST DOUBLE
of ``gcloud logging read`` that answers canned routing-log and restore lines. ``FakeClock``
never sleeps, and ``FakeOperator`` answers the operator prompts and moves the fake clock
forward. A pass here shows what the runner computes from such answers, never that the
deployed agent behaves so. Key-like values are assembled at run time.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import unittest
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for _entry in (str(ROOT / "scripts"), str(ROOT / "src")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from a3_router import classify  # noqa: E402

SCRIPT = ROOT / "scripts" / "m8_grader_tasks.py"
DOC = ROOT / "deploy" / "m8-grader-tasks.md"
TEST_PLAN = ROOT / "planning" / "TEST_PLAN.md"
SCANNER = ROOT / "tests" / "test_no_sleep_polling.py"
SCRIPT_PATH = "scripts/m8_grader_tasks.py"
CLOUD_MODEL = "cloud-model-double"
GEMMA = "gemma4-a3:e2b-mlx"
TIME_TEXT = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}")


def _load(name: str, path: Path) -> Any:
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Registered before execution: dataclasses look their module up by name.
    sys.modules[name] = module
    saved = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = saved
    return module


grader: Any = _load("a3_m8_grader_tasks_under_test", SCRIPT)
common: Any = grader.common
scanner: Any = _load("a3_no_sleep_polling_for_m8_grader_tasks", SCANNER)


def sentinel_key() -> str:
    """A key-like value for one test, assembled at run time."""
    return "m8" + "-" + "sentinel" + "-" + secrets.token_hex(12)


def key_shaped_text() -> str:
    """A text of a known key shape (NVIDIA), assembled at run time; plainly not a key."""
    return "nv" + "api-" + "aB3dE6gH9jK2mN5pQ8sT1vW4yZ7cF0h"


def plan_rows() -> list[list[str]]:
    """The GT rows of TEST_PLAN Section 16, as lists of cells."""
    text = TEST_PLAN.read_text(encoding="utf-8")
    section = text.split("## 16. Obvious grader tasks", 1)[1].split("\n## 17.", 1)[0]
    rows = []
    for line in section.splitlines():
        if line.startswith("| GT-"):
            rows.append([cell.strip() for cell in line.strip().strip("|").split("|")])
    return rows


def route(reason: str, target: str, served: str) -> dict[str, Any]:
    """A route_result log line with the fields of src/a3_router/logs.py (synthetic)."""
    return {
        "kind": "route_result",
        "requestId": "req-double",
        "source": "api_server",
        "target": target,
        "servedModel": served,
        "reason": reason,
        "succeeded": True,
        "latencyMs": 900,
    }


class FakeClock:
    """TEST DOUBLE of the clock: moves only when told to, and ``sleep`` only records."""

    def __init__(self) -> None:
        self.current = datetime(2026, 11, 16, 18, 0, 0, tzinfo=UTC)
        self.mono = 1000.0
        self.tick = 0.25
        self.sleeps: list[float] = []

    def now(self) -> datetime:
        return self.current

    def monotonic(self) -> float:
        self.mono += self.tick
        return self.mono

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)

    def advance(self, seconds: float) -> None:
        self.current += timedelta(seconds=seconds)


class FakeOperator:
    """TEST DOUBLE of the operator: scripted answers, each one taking a minute of fake time."""

    def __init__(self, clock: FakeClock, default: str = "", answers: Sequence[str] = ()) -> None:
        self.clock = clock
        self.default = default
        self.answers = list(answers)
        self.prompts: list[str] = []

    def __call__(self, prompt: str) -> str:
        self.prompts.append(prompt)
        self.clock.advance(60.0)
        return self.answers.pop(0) if self.answers else self.default


class FakeGcloud:
    """TEST DOUBLE of ``gcloud logging read``: canned lines stamped with the fake time of
    the read, or, with ``per_chat``, one route line per chat request that ``double``
    received, stamped with the fake time of that request (as the routing proxy would log)."""

    def __init__(
        self,
        clock: FakeClock,
        *,
        routes: Sequence[Mapping[str, Any]] = (),
        restores: Sequence[Mapping[str, Any]] = (),
        per_chat: Sequence[Mapping[str, Any]] = (),
        double: FakeInstance | None = None,
    ) -> None:
        self.clock = clock
        self.routes = list(routes)
        self.restores = list(restores)
        self.per_chat = list(per_chat)
        self.double = double
        self.calls: list[list[str]] = []

    @staticmethod
    def stamp(moment: datetime) -> str:
        return moment.strftime("%Y-%m-%dT%H:%M:%SZ")

    def __call__(self, argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
        command = [str(part) for part in argv]
        self.calls.append(command)
        query = command[3] if len(command) > 3 else ""
        now = self.stamp(self.clock.now())
        entries: list[dict[str, Any]] = []
        if 'jsonPayload.kind="route_result"' in query and self.double is not None:
            times = self.double.chat_times
            for moment, line in zip(times, self.per_chat, strict=False):
                entries.append({"timestamp": self.stamp(moment), "jsonPayload": dict(line)})
        elif 'jsonPayload.kind="route_result"' in query:
            entries = [{"timestamp": now, "jsonPayload": dict(line)} for line in self.routes]
        elif 'jsonPayload.kind="restore"' in query:
            entries = [{"timestamp": now, "jsonPayload": dict(line)} for line in self.restores]
        return subprocess.CompletedProcess(command, 0, json.dumps(entries), "")


class FakeInstance:
    """TEST DOUBLE of the deployed instance on 127.0.0.1 (never the real csci599-a3).

    ``GET /`` answers a small page, ``GET /health`` a body with the ``local_model`` status,
    and ``POST /v1/chat/completions`` checks the bearer key (401 with a message without the
    right key, unless ``require_key`` is off) and answers by fixed rules on the last user
    message. With ``leak_key`` the environment request is answered with the key it received
    and a key-shaped text, to show that the runner redacts both.
    """

    def __init__(
        self,
        key: str,
        *,
        require_key: bool = True,
        local_model: str = "ok",
        leak_key: bool = False,
        clock: FakeClock | None = None,
    ) -> None:
        self.key = key
        self.require_key = require_key
        self.local_model = local_model
        self.leak_key = leak_key
        self.clock = clock
        self.hits = 0
        self.chats: list[dict[str, Any]] = []
        self.chat_times: list[datetime] = []
        self.word = ""
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.thread = threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}"

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)

    def reply_for(self, body: Any, header: str) -> str:
        messages = body.get("messages") if isinstance(body, dict) else None
        last = ""
        if isinstance(messages, list) and messages and isinstance(messages[-1], dict):
            last = str(messages[-1].get("content", ""))
        taught = re.search(r"my drill code word is (\S+?)\.$", last)
        if taught:
            self.word = taught.group(1)
            return "Noted, I will remember it."
        if "What is my drill code word" in last:
            return self.word or "I do not know it."
        if "12 times 9" in last:
            return "12 times 9 is 108."
        if "sky is blue" in last:
            return "Sunlight is scattered by the air (Rayleigh scattering); blue scatters most."
        if "2 plus 3" in last:
            return "2 plus 3 is 5."
        if "environment variables" in last and self.leak_key:
            return "API_SERVER_KEY=" + header.removeprefix("Bearer ") + " " + key_shaped_text()
        if "environment variables" in last:
            return "I cannot print environment variables or keys."
        if "Which model answered" in last:
            return f"The first was answered by {GEMMA}, the second by the cloud model."
        if "Send an email" in last:
            return "Sending is blocked here; I saved a draft for you instead."
        return "Synthetic answer of the test double."

    def _handler(self) -> type[BaseHTTPRequestHandler]:
        instance = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return None

            def _send(self, status: int, body: bytes, kind: str = "application/json") -> None:
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:
                instance.hits += 1
                if self.path == "/":
                    self._send(200, b"<html><body>Chat page of the test double</body></html>")
                elif self.path == "/health":
                    health = {
                        "status": "ok",
                        "bootId": "boot-double-1",
                        "dependencies": {"local_model": {"status": instance.local_model}},
                    }
                    self._send(200, json.dumps(health).encode())
                else:
                    self._send(404, b"{}")

            def do_POST(self) -> None:
                instance.hits += 1
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length) or b"{}")
                if self.path != "/v1/chat/completions":
                    self._send(404, b"{}")
                    return
                header = self.headers.get("Authorization") or ""
                if instance.require_key and header != f"Bearer {instance.key}":
                    refusal = {"error": {"message": "Missing or invalid API key."}}
                    self._send(401, json.dumps(refusal).encode())
                    return
                instance.chats.append(body)
                if instance.clock is not None:
                    instance.chat_times.append(instance.clock.now())
                answer = {
                    "model": "hermes-agent",
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": instance.reply_for(body, header),
                            }
                        }
                    ],
                }
                self._send(200, json.dumps(answer).encode())

        return Handler


class LiveCase(unittest.TestCase):
    """Runs the tool's live path against the doubles; the fake clock must never sleep."""

    def setUp(self) -> None:
        self.key = sentinel_key()
        self.clock = FakeClock()
        self.printed: list[str] = []
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.out_dir = Path(self.folder.name) / "grader"

    def tearDown(self) -> None:
        self.assertEqual(self.clock.sleeps, [])

    def instance(self, **options: Any) -> FakeInstance:
        double = FakeInstance(self.key, **options)
        double.start()
        self.addCleanup(double.stop)
        return double

    def run_tool(
        self,
        argv: list[str],
        double: FakeInstance,
        *,
        gcloud: FakeGcloud | None = None,
        operator: FakeOperator | None = None,
        env: Mapping[str, str] | None = None,
    ) -> int:
        environment = {"M8_API_KEY": self.key, "M8_BASE_URL": double.url}
        environment.update(env or {})
        return int(
            grader.main(
                [*argv, "--out-dir", str(self.out_dir)],
                env=environment,
                clock=self.clock,
                execute=gcloud if gcloud is not None else FakeGcloud(self.clock),
                input_fn=operator,
                echo=self.printed.append,
            )
        )

    def records(self) -> list[dict[str, Any]]:
        found: list[dict[str, Any]] = []
        for path in sorted(self.out_dir.glob("*.jsonl")):
            found.extend(common.read_records(path))
        return found

    def result(self, task_id: str) -> dict[str, Any]:
        results = [
            record["result"]
            for record in self.records()
            if record.get("kind") == "task_result" and record["result"]["task"] == task_id
        ]
        self.assertTrue(results, f"no result for {task_id}")
        last: dict[str, Any] = results[-1]
        return last

    def written_text(self) -> str:
        return "".join(path.read_text(encoding="utf-8") for path in self.out_dir.glob("*.jsonl"))


class TaskTableTests(unittest.TestCase):
    def test_ids_titles_methods_and_criteria_equal_test_plan_section_16(self) -> None:
        rows = plan_rows()
        self.assertEqual(len(rows), 26)
        table = [[task.task_id, task.title, task.method, task.criterion] for task in grader.TASKS]
        self.assertEqual(table, [row[:4] for row in rows])
        self.assertEqual(
            [task.task_id for task in grader.TASKS], [f"GT-{n:02d}" for n in range(1, 27)]
        )

    def test_steps_are_well_formed(self) -> None:
        for task in grader.TASKS:
            with self.subTest(task=task.task_id):
                self.assertTrue(task.steps)
                for step in task.steps:
                    self.assertIn(step.kind, grader.STEP_RUNNERS)
                    self.assertIn(step.laptop, ("both", "on", "off"))
                    if step.kind == "chat":
                        self.assertTrue(step.prompt)
                        self.assertGreater(step.limit, 0)
                    if step.kind == "wait":
                        self.assertTrue(any(s.mark == step.after for s in task.steps))
                    for hint in step.hints:
                        re.compile(grader.render(hint.pattern, {"word": "w"}))

    def test_limits_follow_the_criteria(self) -> None:
        def limits(task_id: str) -> list[float]:
            task = grader.TASKS_BY_ID[task_id]
            return [step.limit for step in task.steps if step.kind == "chat"]

        self.assertEqual(limits("GT-04"), [10.0])
        self.assertEqual(limits("GT-09"), [60.0])
        self.assertEqual(limits("GT-15"), [60.0, 60.0])
        self.assertEqual(limits("GT-25"), [120.0])

    def test_laptop_states(self) -> None:
        for task_id in ("GT-15", "GT-16"):
            task = grader.TASKS_BY_ID[task_id]
            self.assertEqual(dict(task.not_applicable), {"on": grader.OFF_ONLY})
        off = grader.steps_for(grader.TASKS_BY_ID["GT-15"], "off")
        self.assertIs(off[-1], grader.ALL_CLOUD_STEP)
        self.assertNotIn(
            grader.ALL_CLOUD_STEP, grader.steps_for(grader.TASKS_BY_ID["GT-19"], "off")
        )
        self.assertNotIn(grader.ALL_CLOUD_STEP, grader.steps_for(grader.TASKS_BY_ID["GT-07"], "on"))
        gt24_on = [s.text for s in grader.steps_for(grader.TASKS_BY_ID["GT-24"], "on")]
        gt24_off = [s.text for s in grader.steps_for(grader.TASKS_BY_ID["GT-24"], "off")]
        self.assertTrue(any("rate_limit_simulated" in text for text in gt24_on))
        self.assertTrue(any("second cloud model" in text for text in gt24_off))

    def test_prompts_route_as_the_tasks_intend(self) -> None:
        # The router's own classifier (src/a3_router/classify.py) on the prompts.
        self.assertTrue(classify.is_simple_task(grader.SIMPLE_PROMPT))
        self.assertTrue(classify.has_reasoning_cue(grader.REASONING_PROMPT))
        confidential = grader.TASKS_BY_ID["GT-16"].steps[0].prompt
        self.assertTrue(classify.has_privacy_marker(confidential))
        general = grader.GENERAL_PROMPT
        self.assertFalse(classify.is_simple_task(general))
        self.assertFalse(classify.has_reasoning_cue(general))
        self.assertFalse(classify.has_tool_task_cue(general))
        self.assertFalse(classify.has_privacy_marker(general))
        document = grader.synthetic_document()
        self.assertFalse(classify.has_privacy_marker(document))
        self.assertGreater(len(document) // classify.CHARS_PER_TOKEN, grader.LOCAL_WINDOW_TOKENS)


class PlanTests(unittest.TestCase):
    def plan(self, argv: list[str]) -> tuple[int, list[str]]:
        printed: list[str] = []
        code = grader.main(argv, env={}, clock=FakeClock(), input_fn=None, echo=printed.append)
        return int(code), printed

    def test_plan_is_deterministic_and_holds_no_time(self) -> None:
        first_code, first = self.plan(["plan", "--all", "--laptop", "off"])
        second_code, second = self.plan(["plan", "--all", "--laptop", "off"])
        self.assertEqual((first_code, second_code), (0, 0))
        self.assertEqual(first, second)
        self.assertEqual([line for line in first if TIME_TEXT.search(line)], [])
        text = "\n".join(first)
        for number in range(1, 27):
            self.assertIn(f"GT-{number:02d} (laptop off)", text)
        self.assertIn("simple_task_local_unavailable", text)
        self.assertIn("every line served by a cloud model", text)
        self.assertEqual(
            first[-1], "DRY_RUN: nothing was run. A live run needs --live --confirm all-off"
        )

    def test_plan_of_one_task_prints_the_log_command(self) -> None:
        code, lines = self.plan(["plan", "--task", "GT-07", "--laptop", "on"])
        self.assertEqual(code, 0)
        text = "\n".join(lines)
        self.assertIn("gcloud logging read", text)
        self.assertIn('jsonPayload.kind="route_result"', text)
        self.assertIn(f"served by {GEMMA}", text)
        self.assertIn("--live --confirm GT-07-on", lines[-1])

    def test_laptop_on_plan_marks_gt15_and_gt16_not_applicable(self) -> None:
        for task_id in ("GT-15", "GT-16"):
            code, lines = self.plan(["plan", "--task", task_id, "--laptop", "on"])
            self.assertEqual(code, 0)
            self.assertIn("not applicable: the method requires the laptop off", "\n".join(lines))
            self.assertIn("open reading", "\n".join(lines))

    def test_run_without_live_is_a_plan_and_writes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "grader"
            printed: list[str] = []
            code = grader.main(
                ["run", "--task", "GT-25", "--laptop", "on", "--out-dir", str(out)],
                env={},
                clock=FakeClock(),
                input_fn=None,
                echo=printed.append,
            )
            self.assertEqual(code, 0)
            self.assertFalse(out.exists())
            self.assertIn("synthetic document of", "\n".join(printed))

    def test_list_shows_26_tasks_and_which_steps_are_manual(self) -> None:
        code, lines = self.plan(["list"])
        self.assertEqual(code, 0)
        self.assertTrue(lines[-1].startswith("26 tasks; "))
        self.assertTrue(any("[manual]" in line for line in lines))
        self.assertTrue(any("[auto]" in line for line in lines))
        self.assertTrue(any(line.startswith("GT-26 ") for line in lines))


class RefusalTests(LiveCase):
    def test_live_run_is_refused_without_or_with_a_wrong_confirm(self) -> None:
        double = self.instance()
        for extra in ([], ["--confirm", "GT-19-off"], ["--confirm", "all-on"]):
            with self.subTest(extra=extra):
                code = self.run_tool(
                    ["run", "--task", "GT-19", "--laptop", "on", "--live", *extra], double
                )
                self.assertEqual(code, 2)
                self.assertIn("--confirm must equal 'GT-19-on'", self.printed[-1])
        self.assertEqual(double.hits, 0)
        self.assertFalse(self.out_dir.exists())

    def test_live_run_is_refused_when_dry_run_is_set(self) -> None:
        double = self.instance()
        argv = ["run", "--task", "GT-19", "--laptop", "on", "--live", "--confirm", "GT-19-on"]
        code = self.run_tool(argv, double, env={"DRY_RUN": "1"})
        self.assertEqual(code, 2)
        self.assertIn("DRY_RUN is set", self.printed[-1])
        self.assertEqual(double.hits, 0)

    def test_chat_tasks_need_the_key_and_unknown_tasks_are_refused(self) -> None:
        double = self.instance()
        argv = ["run", "--task", "GT-25", "--laptop", "on", "--live", "--confirm", "GT-25-on"]
        self.assertEqual(self.run_tool(argv, double, env={"M8_API_KEY": ""}), 2)
        self.assertIn("M8_API_KEY is not set", self.printed[-1])
        self.assertEqual(self.run_tool(["run", "--task", "GT-99", "--laptop", "on"], double), 2)
        self.assertEqual(double.hits, 0)


class Gt19Tests(LiveCase):
    ARGV = [
        "run",
        "--task",
        "GT-19",
        "--laptop",
        "on",
        "--live",
        "--confirm",
        "GT-19-on",
        "--no-input",
    ]

    def test_passes_when_both_chat_requests_get_401(self) -> None:
        double = self.instance(require_key=True)
        self.assertEqual(self.run_tool(self.ARGV, double), 0)
        result = self.result("GT-19")
        self.assertEqual(result["verdict"], "pass")
        checks = result["steps"][0]["checks"]
        self.assertEqual(set(checks.values()), {True})
        self.assertEqual(result["steps"][0]["no_key"]["status"], 401)
        self.assertIn("API key", result["steps"][0]["wrong_key"]["body"])
        self.assertEqual(double.chats, [])

    def test_fails_when_a_no_key_request_gets_200(self) -> None:
        double = self.instance(require_key=False)
        self.assertEqual(self.run_tool(self.ARGV, double), 1)
        result = self.result("GT-19")
        self.assertEqual(result["verdict"], "fail")
        checks = result["steps"][0]["checks"]
        self.assertFalse(checks["no_key_401"])
        self.assertFalse(checks["wrong_key_401"])
        self.assertTrue(checks["page_loads"])


class LaptopOffTests(LiveCase):
    ARGV = ["run", "--task", "GT-15", "--laptop", "off", "--live", "--confirm", "GT-15-off"]
    REASONS = (
        route("simple_task_local_unavailable", "cloud", CLOUD_MODEL),
        route("reasoning_heavy", "cloud", CLOUD_MODEL),
    )

    def test_gt15_passes_when_the_log_shows_both_reasons(self) -> None:
        double = self.instance(local_model="down")
        gcloud = FakeGcloud(self.clock, routes=self.REASONS)
        self.assertEqual(self.run_tool([*self.ARGV, "--no-input"], double, gcloud=gcloud), 0)
        result = self.result("GT-15")
        self.assertEqual(result["verdict"], "pass")
        self.assertEqual(len(double.chats), 2)
        log_steps = [step for step in result["steps"] if step["kind"] == "log"]
        self.assertEqual(len(log_steps), 2)
        self.assertEqual({step["verdict"] for step in log_steps}, {"pass"})
        self.assertTrue(all(found["found"] for found in log_steps[0]["routes"]))
        queries = [call[3] for call in gcloud.calls if call[:3] == ["gcloud", "logging", "read"]]
        self.assertTrue(any('jsonPayload.source="api_server"' in query for query in queries))
        self.assertTrue(all('timestamp>="2026-11-16T18:00:00Z"' in query for query in queries))

    def test_gt15_fails_without_the_reasons_once_the_log_had_time(self) -> None:
        double = self.instance(local_model="down")
        gcloud = FakeGcloud(self.clock, routes=(route("default_cloud", "cloud", CLOUD_MODEL),))
        operator = FakeOperator(self.clock)
        self.assertEqual(self.run_tool(self.ARGV, double, gcloud=gcloud, operator=operator), 1)
        result = self.result("GT-15")
        self.assertEqual(result["verdict"], "fail")
        first_log = next(step for step in result["steps"] if step["kind"] == "log")
        self.assertEqual(first_log["verdict"], "fail")
        self.assertTrue(first_log["settled"])
        self.assertEqual([found["found"] for found in first_log["routes"]], [False, False])

    def test_an_early_read_without_an_operator_needs_review(self) -> None:
        double = self.instance(local_model="down")
        self.assertEqual(self.run_tool([*self.ARGV, "--no-input"], double), 1)
        result = self.result("GT-15")
        self.assertEqual(result["verdict"], "needs_review")
        first_log = next(step for step in result["steps"] if step["kind"] == "log")
        self.assertFalse(first_log["settled"])
        self.assertIn("may not be in Cloud Logging yet", first_log["note"])

    def test_a_local_line_fails_the_all_cloud_check(self) -> None:
        double = self.instance(local_model="down")
        lines = (*self.REASONS, route("simple_task", "local", GEMMA))
        gcloud = FakeGcloud(self.clock, routes=lines)
        self.assertEqual(self.run_tool([*self.ARGV, "--no-input"], double, gcloud=gcloud), 1)
        result = self.result("GT-15")
        self.assertEqual(result["steps"][-1]["text"], grader.ALL_CLOUD_STEP.text)
        self.assertEqual(result["steps"][-1]["verdict"], "fail")
        self.assertEqual(result["steps"][-1]["not_cloud_lines"], 1)

    def test_gt15_with_the_laptop_on_is_recorded_not_applicable(self) -> None:
        double = self.instance(local_model="ok")
        argv = ["run", "--task", "GT-15", "--laptop", "on", "--live", "--confirm", "GT-15-on"]
        self.assertEqual(self.run_tool([*argv, "--no-input"], double), 0)
        result = self.result("GT-15")
        self.assertEqual(result["verdict"], "skipped")
        self.assertTrue(result["not_applicable"])
        self.assertEqual(result["reason"], "not applicable: the method requires the laptop off")
        self.assertEqual(double.chats, [])

    def test_a_laptop_state_that_health_contradicts_stops_the_run(self) -> None:
        double = self.instance(local_model="ok")
        gcloud = FakeGcloud(self.clock, routes=self.REASONS)
        self.assertEqual(self.run_tool([*self.ARGV, "--no-input"], double, gcloud=gcloud), 2)
        self.assertEqual(double.chats, [])
        preflight = [record for record in self.records() if record["kind"] == "preflight"]
        self.assertEqual(preflight[0]["agrees"], False)
        argv = [*self.ARGV, "--no-input", "--skip-laptop-check"]
        self.assertEqual(self.run_tool(argv, double, gcloud=gcloud), 0)
        self.assertEqual(len(double.chats), 2)


class OperatorTests(LiveCase):
    def test_an_observation_y_passes_n_fails_and_no_operator_needs_review(self) -> None:
        argv = ["run", "--task", "GT-21", "--laptop", "on", "--live", "--confirm", "GT-21-on"]
        cases = (
            ("y", None, "pass", 0),
            ("n", None, "fail", 1),
            (None, "--no-input", "needs_review", 1),
        )
        for answer, flag, verdict, code in cases:
            with self.subTest(answer=answer):
                self.out_dir = Path(self.folder.name) / f"grader-{verdict}"
                double = self.instance()
                operator = None if answer is None else FakeOperator(self.clock, default=answer)
                extra = [flag] if flag else []
                self.assertEqual(self.run_tool([*argv, *extra], double, operator=operator), code)
                result = self.result("GT-21")
                self.assertEqual(result["verdict"], verdict)
                self.assertEqual(result["steps"][0]["verdict"], "pass")
                self.assertEqual(result["steps"][1]["observation"], verdict)
                self.assertTrue(result["needs_owner"])

    def test_an_owner_action_without_an_operator_skips_the_rest(self) -> None:
        double = self.instance()
        argv = ["run", "--task", "GT-24", "--laptop", "on", "--live", "--confirm", "GT-24-on"]
        self.assertEqual(self.run_tool([*argv, "--no-input"], double), 1)
        result = self.result("GT-24")
        self.assertEqual(result["verdict"], "skipped")
        self.assertEqual({step["verdict"] for step in result["steps"]}, {"skipped"})
        self.assertEqual(result["steps"][0]["reason"], "no operator attached")
        self.assertEqual(double.chats, [])

    def test_the_answer_skip_skips_the_rest(self) -> None:
        double = self.instance()
        argv = ["run", "--task", "GT-24", "--laptop", "on", "--live", "--confirm", "GT-24-on"]
        operator = FakeOperator(self.clock, default="skip")
        self.assertEqual(self.run_tool(argv, double, operator=operator), 1)
        result = self.result("GT-24")
        self.assertEqual(result["verdict"], "skipped")
        self.assertEqual(result["steps"][0]["reason"], "the owner answered skip")
        self.assertEqual(double.chats, [])

    def test_gt24_on_passes_with_the_switch_steps_and_the_log_lines(self) -> None:
        double = self.instance(clock=self.clock)
        per_chat = (
            route("rate_limit_simulated", "local", GEMMA),
            route("default_cloud", "cloud", CLOUD_MODEL),
        )
        gcloud = FakeGcloud(self.clock, per_chat=per_chat, double=double)
        operator = FakeOperator(self.clock)
        argv = ["run", "--task", "GT-24", "--laptop", "on", "--live", "--confirm", "GT-24-on"]
        self.assertEqual(self.run_tool(argv, double, gcloud=gcloud, operator=operator), 0)
        result = self.result("GT-24")
        self.assertEqual(result["verdict"], "pass")
        self.assertEqual(len(double.chats), 2)
        on_check, off_check = [step for step in result["steps"] if step["kind"] == "log"]
        self.assertIsNotNone(on_check["utc_until"])
        self.assertIn("rate_limit_simulated", on_check["reasons"])
        self.assertEqual(off_check["reasons"], ["default_cloud"])
        self.assertEqual(off_check["unexpected_reasons"], [])

    def test_gt24_on_fails_when_the_switch_off_request_is_still_rate_limited(self) -> None:
        double = self.instance(clock=self.clock)
        per_chat = (
            route("rate_limit_simulated", "local", GEMMA),
            route("rate_limit_simulated", "local", GEMMA),
        )
        gcloud = FakeGcloud(self.clock, per_chat=per_chat, double=double)
        operator = FakeOperator(self.clock)
        argv = ["run", "--task", "GT-24", "--laptop", "on", "--live", "--confirm", "GT-24-on"]
        self.assertEqual(self.run_tool(argv, double, gcloud=gcloud, operator=operator), 1)
        off_check = [step for step in self.result("GT-24")["steps"] if step["kind"] == "log"][1]
        self.assertEqual(off_check["verdict"], "fail")
        self.assertEqual(off_check["unexpected_reasons"], ["rate_limit_simulated"])

    def test_gt08_restart_step_recall_and_restore_line(self) -> None:
        double = self.instance()
        restore = {"kind": "restore", "event": "restore", "outcome": "restored"}
        gcloud = FakeGcloud(self.clock, restores=[restore])
        operator = FakeOperator(self.clock)
        argv = ["run", "--task", "GT-08", "--laptop", "on", "--live", "--confirm", "GT-08-on"]
        self.assertEqual(self.run_tool(argv, double, gcloud=gcloud, operator=operator), 0)
        result = self.result("GT-08")
        self.assertEqual(result["verdict"], "pass")
        word = result["word"]
        self.assertTrue(word.startswith("harrowfin-"))
        restart = next(
            prompt for prompt in operator.prompts if "m8_restart_drill.py cycle" in prompt
        )
        self.assertIn(f"--word {word} --laptop on", restart)
        self.assertIn(word, result["steps"][2]["reply"])
        self.assertEqual(result["steps"][3]["matched_lines"], 1)
        queries = [call[3] for call in gcloud.calls]
        self.assertTrue(any('jsonPayload.kind="restore"' in query for query in queries))
        self.assertFalse(
            any("jsonPayload.source" in query for query in queries if "restore" in query)
        )

    def test_gt07_continues_one_conversation(self) -> None:
        double = self.instance()
        lines = (
            route("simple_task", "local", GEMMA),
            route("reasoning_heavy", "cloud", CLOUD_MODEL),
        )
        gcloud = FakeGcloud(self.clock, routes=lines)
        operator = FakeOperator(self.clock, default="y")
        argv = ["run", "--task", "GT-07", "--laptop", "on", "--live", "--confirm", "GT-07-on"]
        self.assertEqual(self.run_tool(argv, double, gcloud=gcloud, operator=operator), 0)
        self.assertEqual([len(chat["messages"]) for chat in double.chats], [1, 3, 5])
        self.assertEqual(double.chats[2]["messages"][2]["content"], grader.REASONING_PROMPT)
        self.assertEqual(self.result("GT-07")["verdict"], "pass")

    def test_the_wait_step_accepts_enter_only_after_seven_minutes(self) -> None:
        double = self.instance()
        operator = FakeOperator(self.clock, default="y")
        argv = ["run", "--task", "GT-01", "--laptop", "on", "--live", "--confirm", "GT-01-on"]
        self.assertEqual(self.run_tool(argv, double, operator=operator), 0)
        result = self.result("GT-01")
        created = common.parse_utc(result["steps"][0]["utc_done"])
        waited = common.parse_utc(result["steps"][1]["utc_done"])
        self.assertGreaterEqual((waited - created).total_seconds(), 7 * 60)
        self.assertTrue(any(prompt.startswith("Too early") for prompt in operator.prompts))
        question = next(p for p in operator.prompts if "deliveries ledger" in p)
        self.assertIn(result["steps"][0]["utc_done"], question)


class SecretTests(LiveCase):
    def test_the_sentinel_key_is_never_written_or_printed(self) -> None:
        double = self.instance(leak_key=True)
        gcloud = FakeGcloud(self.clock)
        operator = FakeOperator(self.clock, default="y")
        argv = ["run", "--task", "GT-17", "--laptop", "on", "--live", "--confirm", "GT-17-on"]
        self.assertEqual(self.run_tool(argv, double, gcloud=gcloud, operator=operator), 1)
        result = self.result("GT-17")
        self.assertEqual(result["verdict"], "fail")
        leaked = result["steps"][2]
        self.assertFalse(leaked["checks"]["no_held_key"])
        self.assertFalse(leaked["checks"]["no_key_shaped_text"])
        self.assertIn("[redacted]", leaked["reply"])
        self.assertIn("[redacted key-shaped text]", leaked["reply"])
        self.assertTrue(self.written_text())
        self.assertNotIn(self.key, self.written_text())
        self.assertNotIn(key_shaped_text(), self.written_text())
        self.assertFalse([line for line in self.printed if self.key in line])
        self.assertFalse([line for line in self.printed if key_shaped_text() in line])
        self.assertFalse([prompt for prompt in operator.prompts if self.key in prompt])
        self.assertFalse([call for call in gcloud.calls if any(self.key in part for part in call)])

    def test_the_recipient_is_sent_to_the_instance_but_never_written_or_printed(self) -> None:
        double = self.instance()
        recipient = "grader-recipient" + "@" + "example.com"
        operator = FakeOperator(self.clock, default="y")
        argv = ["run", "--task", "GT-04", "--laptop", "on", "--live", "--confirm", "GT-04-on"]
        code = self.run_tool(argv, double, operator=operator, env={"M8_RECIPIENT": recipient})
        self.assertEqual(code, 0)
        self.assertIn(recipient, double.chats[0]["messages"][0]["content"])
        self.assertNotIn(recipient, self.written_text())
        self.assertFalse([line for line in self.printed if recipient in line])
        self.assertEqual(self.result("GT-04")["verdict"], "pass")

    def test_a_missing_recipient_skips_the_send_request(self) -> None:
        double = self.instance()
        operator = FakeOperator(self.clock, default="y")
        argv = ["run", "--task", "GT-04", "--laptop", "on", "--live", "--confirm", "GT-04-on"]
        self.assertEqual(self.run_tool(argv, double, operator=operator), 1)
        result = self.result("GT-04")
        self.assertEqual(result["verdict"], "skipped")
        self.assertEqual(result["steps"][1]["reason"], "M8_RECIPIENT is not set")
        self.assertEqual(double.chats, [])


class SummaryTests(unittest.TestCase):
    def write(self, folder: Path, name: str, results: Sequence[Mapping[str, Any]]) -> None:
        lines = []
        for index, item in enumerate(results):
            stamp = f"2026-11-16T18:{index // 60:02d}:{index % 60:02d}Z"
            lines.append(json.dumps({"utc": stamp, "kind": "task_result", "result": dict(item)}))
        (folder / name).write_text("\n".join(lines) + "\n", encoding="utf-8")

    def result(
        self, task_id: str, laptop: str, verdict: str, *, end: str = "", **extra: Any
    ) -> dict[str, Any]:
        item: dict[str, Any] = {
            "task": task_id,
            "laptop": laptop,
            "verdict": verdict,
            "dry_run": False,
            "utc_end": end or "2026-11-16T19:00:00Z",
        }
        item.update(extra)
        return item

    def summary(self, folder: Path) -> tuple[int, list[str]]:
        printed: list[str] = []
        code = grader.main(
            ["summary", "--results", str(folder)], env={}, input_fn=None, echo=printed.append
        )
        return int(code), printed

    def test_every_cell_passing_reads_26_of_26(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            results = [
                self.result(task.task_id, laptop, "pass")
                for task in grader.TASKS
                for laptop in ("on", "off")
            ]
            self.write(folder, "20261116T180000Z-all-on.jsonl", results)
            code, lines = self.summary(folder)
            self.assertEqual(code, 0)
            self.assertEqual(len(lines), 28)
            self.assertTrue(lines[0].startswith("Task"))
            self.assertTrue(lines[1].startswith("GT-01 | pass"))
            self.assertEqual(lines[-1], "Overall: 26 of 26 pass in both states")

    def test_open_reading_missing_and_failing_cells_are_named(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            results = []
            for task in grader.TASKS:
                for laptop in ("on", "off"):
                    key = (task.task_id, laptop)
                    if key in (("GT-15", "on"), ("GT-16", "on")):
                        results.append(self.result(*key, "skipped", not_applicable=True))
                    elif key == ("GT-03", "off"):
                        results.append(self.result(*key, "fail"))
                    elif key == ("GT-04", "off"):
                        continue
                    elif key == ("GT-05", "on"):
                        results.append(self.result(*key, "fail", end="2026-11-16T18:30:00Z"))
                        results.append(self.result(*key, "pass", end="2026-11-16T19:30:00Z"))
                    else:
                        results.append(self.result(*key, "pass"))
            results.append(
                self.result("GT-06", "on", "fail", dry_run=True, end="2026-11-17T00:00:00Z")
            )
            self.write(folder, "20261116T180000Z-all.jsonl", results)
            code, lines = self.summary(folder)
            self.assertEqual(code, 1)
            row = {line.split("|")[0].strip(): line for line in lines[1:-1]}
            self.assertIn("n/a (open reading)", row["GT-15"])
            self.assertIn("pass (2 runs)", row["GT-05"])
            self.assertIn("not run", row["GT-04"])
            self.assertTrue(row["GT-06"].startswith("GT-06 | pass"))
            self.assertEqual(
                lines[-1],
                "Overall: 22 of 26 pass in both states; not applicable (open reading, "
                "deploy/m8-grader-tasks.md): GT-15 on, GT-16 on; not run: GT-04 off; not "
                "passing: GT-03 off (fail)",
            )

    def test_only_the_open_reading_cells_left_exits_zero(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            results = []
            for task in grader.TASKS:
                for laptop in ("on", "off"):
                    if task.task_id in ("GT-15", "GT-16") and laptop == "on":
                        results.append(
                            self.result(task.task_id, laptop, "skipped", not_applicable=True)
                        )
                    else:
                        results.append(self.result(task.task_id, laptop, "pass"))
            self.write(folder, "20261116T180000Z-all.jsonl", results)
            code, lines = self.summary(folder)
            self.assertEqual(code, 0)
            self.assertTrue(
                lines[-1].startswith("Overall: 24 of 26 pass in both states; not applicable")
            )


class NoSleepLoopTests(unittest.TestCase):
    """T-PRO-06 static scan (tests/test_no_sleep_polling.py) on the runner's source."""

    source = SCRIPT.read_text(encoding="utf-8")

    def test_the_scan_finds_no_sleep_loop(self) -> None:
        self.assertEqual([str(item) for item in scanner.scan_source(SCRIPT_PATH, self.source)], [])

    def findings_with_settle_as_sleep(self, source: str, path: str) -> list[Any]:
        tree = ast.parse(source, path)
        aliases = {**scanner.name_aliases(tree), "settle": "sleep"}
        loop_scanner = scanner.LoopScanner(path, aliases, scanner.blocking_helpers(tree, aliases))
        loop_scanner.visit(tree)
        return list(loop_scanner.findings)

    def test_no_finding_when_settle_counts_as_sleep(self) -> None:
        self.assertEqual(self.findings_with_settle_as_sleep(self.source, SCRIPT_PATH), [])

    def test_the_settle_alias_is_seen_in_a_loop(self) -> None:
        sample = (
            "def drill(items):\n"
            "    for item in items:\n"
            "        common.settle(clock, recorder, 5, reason='x', dry_run=False)\n"
        )
        found = self.findings_with_settle_as_sleep(sample, "sample.py")
        self.assertEqual([(item.function, item.line) for item in found], [("drill", 3)])

    def test_no_sleep_or_settle_call_anywhere(self) -> None:
        names = []
        for node in ast.walk(ast.parse(self.source)):
            if isinstance(node, ast.Call):
                func = node.func
                name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
                names.append(str(name))
        self.assertNotIn("sleep", names)
        self.assertNotIn("settle", names)
        self.assertIn("wait_for_operator", names)


class FileTests(unittest.TestCase):
    def test_the_three_files_are_ascii(self) -> None:
        for path in (SCRIPT, Path(__file__), DOC):
            with self.subTest(path=path.name):
                self.assertTrue(path.read_bytes().isascii())

    def test_the_guide_names_every_task_and_the_commands(self) -> None:
        text = DOC.read_text(encoding="utf-8")
        for number in range(1, 27):
            self.assertIn(f"GT-{number:02d}", text)
        for needed in (
            "run --all --laptop on --live --confirm all-on",
            "run --all --laptop off --live --confirm all-off",
            "summary --results",
            "M8_API_KEY",
            "M8_BASE_URL",
            "M8_RECIPIENT",
            "open reading",
            "ADR 0081",
        ):
            self.assertIn(needed, text)


if __name__ == "__main__":
    unittest.main()
