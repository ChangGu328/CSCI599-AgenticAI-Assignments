"""Offline tests of ``scripts/m9_performance.py`` (the M9 performance comparison tooling).

Nothing here calls the deployed agent, Ollama, gcloud or the network. The agent's web chat
API and Ollama are a TEST DOUBLE (``FakeTransport``) that answers in their shapes; routing
lines, window exports, scores and run files are synthetic, written here with invented ids
and reserved example domains. The routing proxy's own classifier and policy
(``src/a3_router``) are imported to show that every fixed prompt takes the route the report
expects. These tests show what the tool computes and refuses; they are no measurement of
the deployed agent. Secret-like values are assembled at run time, so that this file holds
none.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import re
import sys
import tempfile
import unittest
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for _entry in (str(ROOT / "src"), str(ROOT)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from a3_router.classify import (  # noqa: E402
    classify,
    has_privacy_marker,
    has_reasoning_cue,
    has_tool_task_cue,
)
from a3_router.config import load_settings  # noqa: E402
from a3_router.policy import StateSnapshot, decide  # noqa: E402

SCRIPT = ROOT / "scripts" / "m9_performance.py"
REPORT = ROOT / "PERFORMANCE_REPORT.md"
PROCEDURE = ROOT / "deploy" / "m9-performance-run.md"
EVIDENCE = ROOT / "planning" / "evidence"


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


perf: Any = _load("a3_m9_performance_under_test", SCRIPT)
workflow: Any = _load("a3_workflow_for_m9_performance", ROOT / "scripts" / "workflow.py")

# Synthetic values, assembled at run time.
KEY = "k" * 8 + "Z9" * 6
BASE = "https://agent-demo" + ".example.com"
HOST = "agent-demo" + ".example.com"
GEMMA = "gemma4-a3:e2b-mlx"
GENERAL = "gpt-5.6-sol"
REASONING = "gpt-6.1-sol"
START = datetime(2026, 11, 18, 10, 0, 0, tzinfo=UTC)


def quiet(function: Callable[[], Any]) -> tuple[Any, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        value = function()
    return value, out.getvalue(), err.getvalue()


@contextlib.contextmanager
def temp_dir() -> Iterator[Path]:
    with tempfile.TemporaryDirectory() as name:
        yield Path(name)


def ticking(start: datetime, step_seconds: float) -> Callable[[], datetime]:
    """A wall clock that moves ``step_seconds`` per reading."""
    moments = iter(start + timedelta(seconds=step_seconds * index) for index in range(10_000))
    return lambda: next(moments)


def counter(step: float) -> Callable[[], float]:
    values = iter(step * index for index in range(10_000))
    return lambda: next(values)


def health_body(local: str) -> bytes:
    return json.dumps(
        {
            "status": "ok",
            "bootId": "aaaaaaaaaaa1",
            "buildId": "0123abcd4567",
            "imageDigest": "sha256:" + "ab" * 32,
            "hermesVersion": "Hermes Agent v0.22.7 (2026.9.24) " + chr(0xB7) + " upstream",
            "uptimeSeconds": 12.5,
            "dependencies": {"local_model": {"status": local}, "google": {"status": "ok"}},
            "resources": {"rssTotalBytes": 506122240, "memoryMaxBytes": None},
            "secrets": {"api_server_key": "ok"},
        }
    ).encode()


class FakeTransport:
    """TEST DOUBLE of the network: answers /health, /v1/chat/completions and /api/chat in
    the shapes of the deployed web UI and of Ollama, and records every request."""

    def __init__(self, local: str = "ok", reply: str = "391", status: int = 200) -> None:
        self.local = local
        self.reply = reply
        self.status = status
        self.calls: list[dict[str, Any]] = []

    def __call__(
        self, method: str, url: str, body: bytes | None, headers: Mapping[str, str], timeout: float
    ) -> Any:
        self.calls.append(
            {
                "method": method,
                "url": url,
                "body": body,
                "headers": dict(headers),
                "timeout": timeout,
            }
        )
        if url.endswith("/health"):
            return perf.HttpResult(200, health_body(self.local))
        if url.endswith("/v1/chat/completions"):
            if self.status != 200:
                return perf.HttpResult(
                    self.status, b'{"error": {"message": "Missing or wrong API key."}}'
                )
            answer = {
                "choices": [
                    {
                        "message": {"role": "assistant", "content": self.reply},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 1200, "completion_tokens": 8, "total_tokens": 1208},
            }
            return perf.HttpResult(200, json.dumps(answer).encode())
        if url.endswith("/api/chat"):
            native: dict[str, Any] = {
                "model": GEMMA,
                "message": {"role": "assistant", "content": self.reply, "thinking": "t" * 40},
                "done": True,
                "done_reason": "stop",
                "total_duration": 4_200_000_000,
                "load_duration": 50_000_000,
                "prompt_eval_count": 60,
                "prompt_eval_duration": 300_000_000,
                "eval_count": 90,
                "eval_duration": 3_800_000_000,
            }
            return perf.HttpResult(200, json.dumps(native).encode())
        return perf.HttpResult(404, b"")

    def chats(self) -> list[dict[str, Any]]:
        return [
            call for call in self.calls if call["url"].endswith(("/chat/completions", "/api/chat"))
        ]


def run_cli(
    argv: Sequence[str], transport: FakeTransport, env: Mapping[str, str]
) -> tuple[int, str, str]:
    with (
        mock.patch.object(perf, "http_transport", transport),
        mock.patch.dict("os.environ", dict(env), clear=False),
    ):
        code, out, err = quiet(lambda: perf.main(list(argv)))
    return int(code), out, err


# --- The prompt set --------------------------------------------------------------------------


class PromptSetTests(unittest.TestCase):
    def test_four_types_of_ten_with_five_scored(self) -> None:
        self.assertEqual(len(perf.PROMPTS), 40)
        self.assertEqual(len({prompt.pid for prompt in perf.PROMPTS}), 40)
        for ptype in perf.TYPES:
            mine = [prompt for prompt in perf.PROMPTS if prompt.ptype == ptype]
            self.assertEqual(len(mine), 10, ptype)
            self.assertEqual(sum(1 for prompt in mine if prompt.scored), 5, ptype)
        for prompt in perf.PROMPTS:
            self.assertTrue(perf.prompt_text(prompt).isascii(), prompt.pid)
            self.assertTrue(perf.prompt_reference(prompt), prompt.pid)

    def test_run_order_interleaves_the_types(self) -> None:
        order = [prompt.pid for prompt in perf.run_order()]
        self.assertEqual(order[:8], ["S01", "R01", "P01", "L01", "S02", "R02", "P02", "L02"])
        self.assertEqual(sorted(order), sorted(prompt.pid for prompt in perf.PROMPTS))

    def test_select_prompts_narrows_and_refuses_unknown_ids(self) -> None:
        self.assertEqual([p.pid for p in perf.select_prompts("l01, s02", None)], ["L01", "S02"])
        self.assertEqual(len(perf.select_prompts(None, "privacy")), 10)
        with self.assertRaises(perf.Refused):
            perf.select_prompts("S99", None)
        with self.assertRaises(perf.Refused):
            perf.select_prompts(None, "poetry")

    def test_every_prompt_takes_the_expected_route_in_the_real_router(self) -> None:
        """The deployed router reads only user text for its cues; the instructions stand
        for the Hermes system prompt and tools, at two sizes."""
        settings = load_settings(
            {"A3_CLOUD_GENERAL_MODEL": GENERAL, "A3_CLOUD_REASONING_MODEL": REASONING}
        )
        for overhead in (6000, 15000):
            for prompt in perf.PROMPTS:
                text = perf.prompt_text(prompt)
                body = {
                    "model": GENERAL,
                    "instructions": "y" * (overhead * 4),
                    "input": [
                        {
                            "type": "message",
                            "role": "user",
                            "content": [{"type": "input_text", "text": text}],
                        }
                    ],
                    "tools": [{"type": "function", "name": "t", "parameters": {}}],
                }
                props = classify(body, {"session_id": "api-0123456789abcdef"})
                for laptop, up in (("on", True), ("off", False)):
                    state = StateSnapshot(
                        local_available=up, cloud_cooldown=False, simulate_429=False
                    )
                    decision = decide(props, state, settings)
                    with self.subTest(prompt=prompt.pid, laptop=laptop, overhead=overhead):
                        self.assertEqual(
                            (decision.target, decision.rule),
                            perf.EXPECTED_ROUTES[(prompt.ptype, laptop)],
                        )
                        if decision.target == "cloud":
                            wanted = REASONING if prompt.ptype in ("reasoning", "long") else GENERAL
                            self.assertEqual(decision.model, wanted)

    def test_cues_of_each_type(self) -> None:
        for prompt in perf.PROMPTS:
            text = perf.prompt_text(prompt)
            with self.subTest(prompt=prompt.pid):
                self.assertEqual(has_privacy_marker(text), prompt.ptype == "privacy")
                if prompt.ptype in ("simple", "reasoning", "long"):
                    self.assertFalse(has_tool_task_cue(text))
                if prompt.ptype == "reasoning":
                    self.assertTrue(has_reasoning_cue(text))


class LongDocumentTests(unittest.TestCase):
    def test_documents_are_deterministic_and_above_the_window(self) -> None:
        for prompt in perf.LONG_PROMPTS:
            first = perf.long_parts(prompt.pid)
            again = perf.long_parts(prompt.pid)
            with self.subTest(prompt=prompt.pid):
                self.assertEqual(first, again)
                self.assertGreaterEqual(perf.est_tokens(first.text), perf.DEFAULT_LONG_TOKENS)
                self.assertGreater(perf.est_tokens(first.text), perf.ROUTER_WINDOW_TOKENS)
                self.assertEqual(first.text.count(first.code), 1)
                self.assertIn(f"on day {first.repair_day}.", first.text)
                self.assertTrue(first.text.endswith(first.question))
                self.assertIn(first.code, first.reference)
                self.assertIsNone(re.search(r"\d{4,}", first.text.replace(prompt.pid, "")))

    def test_documents_differ_between_prompts(self) -> None:
        digests = {
            hashlib.sha256(perf.prompt_text(p).encode()).hexdigest() for p in perf.LONG_PROMPTS
        }
        self.assertEqual(len(digests), 10)

    def test_a_size_inside_the_window_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            perf.long_parts("L01", perf.ROUTER_WINDOW_TOKENS)
        code, _, err = quiet(lambda: perf.main(["prompts", "--long-tokens", "30000"]))
        self.assertEqual(code, perf.EXIT_USAGE)
        smaller = perf.long_parts("L01", 36000)
        self.assertGreater(perf.est_tokens(smaller.text), perf.ROUTER_WINDOW_TOKENS)
        self.assertLess(len(smaller.text), len(perf.long_parts("L01").text))


# --- Rubric and documents ----------------------------------------------------------------------


def normalized(text: str) -> str:
    return re.sub(r"\s+", " ", text)


class RubricTests(unittest.TestCase):
    def test_five_whole_point_levels(self) -> None:
        self.assertEqual([score for score, _ in perf.RUBRIC], [5, 4, 3, 2, 1])
        self.assertEqual(set(perf.OBJECTIVES), set(perf.TYPES))
        self.assertEqual(set(perf.VERDICT_RULES), {*perf.TYPES, "floor"})

    def test_report_and_procedure_quote_the_rubric_and_rules(self) -> None:
        for path in (REPORT, PROCEDURE):
            text = normalized(path.read_text(encoding="utf-8"))
            with self.subTest(path=path.name):
                self.assertIn(perf.RUBRIC_ID, text)
                for _, meaning in perf.RUBRIC:
                    self.assertIn(normalized(meaning), text)
                for rule in perf.VERDICT_RULES.values():
                    self.assertIn(normalized(rule), text)

    def test_procedure_names_the_commands_and_variables(self) -> None:
        text = PROCEDURE.read_text(encoding="utf-8")
        for needed in (
            "M8_BASE_URL",
            "M8_API_KEY",
            "scripts/m9_performance.py run --laptop on --live",
            "scripts/m9_performance.py run --laptop off --live",
            "scripts/m9_performance.py ollama --live",
            "scripts/m9_performance.py join",
            "scripts/m9_performance.py score",
            "scripts/m9_performance.py report",
        ):
            self.assertIn(needed, text)

    def test_documents_are_ascii(self) -> None:
        for path in (REPORT, PROCEDURE, SCRIPT, Path(__file__)):
            self.assertTrue(path.read_bytes().isascii(), path.name)


# --- Text safety ------------------------------------------------------------------------------


def samples_of_shapes() -> list[str]:
    """One synthetic value per shape that a reply must not keep (assembled here)."""
    word = "A1b2" * 6
    return [
        "sk" + "-" + word,
        "tvly" + "-" + word,
        "ghp" + "_" + word,
        "github" + "_pat_" + word,
        "AIza" + "B" * 35,
        "https://" + "user" + ":" + "pass" + "word" + "@" + "host.example.com/x",
        "nvapi" + "-" + word,
        "tskey" + "-" + word,
        "123456789" + ":" + "C" * 35,
        "M" + "d" * 24 + "." + "e" * 6 + "." + "f" * 27,
        "GOCSPX" + "-" + word,
        "1" + "//" + "g" * 32,
        "-----BEGIN " + "PRIVATE KEY" + "-----",
        "Bearer " + "h" * 12,
        "eyJ" + "i" * 10 + "." + "j" * 10 + "." + "k" * 10,
        "L" * 48,
    ]


class SafetyTests(unittest.TestCase):
    def test_secret_shapes_mirror_the_planning_ledger_tool(self) -> None:
        self.assertEqual(
            [pattern.pattern for pattern in perf.SECRET_SHAPES],
            [pattern.pattern for pattern in workflow.SECRET_PATTERNS],
        )

    def test_redactor_removes_every_shape_and_the_exact_values(self) -> None:
        redactor = perf.Redactor(((KEY, "[REDACTED-KEY]"), (BASE, "<base-url>"), (HOST, "<host>")))
        mail = "someone" + "@" + "example.com"
        tailnet = ".".join(["100", "101", "102", "103"])
        run_app = "agent-demo" + ".a.run" + ".app"
        text = " | ".join(
            [*samples_of_shapes(), KEY, BASE + "/v1/chat", HOST, mail, tailnet, run_app]
        )
        cleaned, count = redactor(text)
        for value in [*samples_of_shapes(), KEY, BASE, HOST, mail, tailnet, run_app]:
            self.assertNotIn(value, cleaned)
        self.assertGreaterEqual(count, len(samples_of_shapes()) + 6)
        self.assertNotIn(KEY, repr(redactor))
        perf.guard_text(cleaned, redactor)

    def test_guard_refuses_unsafe_output(self) -> None:
        redactor = perf.Redactor(((KEY, "[REDACTED-KEY]"),))
        with self.assertRaises(perf.Refused):
            perf.guard_text("caf" + chr(0xE9))
        with self.assertRaises(perf.Refused):
            perf.guard_text("value " + samples_of_shapes()[0])
        with self.assertRaises(perf.Refused):
            perf.guard_text("value " + KEY, redactor)

    def test_fold_ascii(self) -> None:
        folded = perf.fold_ascii(
            "12 " + chr(0xD7) + " 9 " + chr(0x2014) + " caf" + chr(0xE9) + chr(0x4E2D)
        )
        self.assertEqual(folded, "12 x 9 - cafe?")

    def test_addresses_are_checked_without_echo(self) -> None:
        self.assertEqual(perf.origin_from(BASE + "/", name="X", loopback_only=False), BASE)
        self.assertEqual(
            perf.origin_from("http://127.0.0.1:11434", name="X", loopback_only=True),
            "http://127.0.0.1:11434",
        )
        refused = [
            "https://" + "user" + ":" + "pw" + "@" + HOST,
            BASE + "/v1",
            BASE + "?a=1",
            "http://" + HOST,
            "ftp://" + HOST,
            "",
        ]
        for raw in refused:
            with self.subTest(raw=raw), self.assertRaises(perf.Refused) as caught:
                perf.origin_from(raw, name="M8_BASE_URL", loopback_only=False)
            if raw:
                self.assertNotIn(raw, str(caught.exception))
        with self.assertRaises(perf.Refused):
            perf.origin_from(BASE, name="--base", loopback_only=True)

    def test_short_or_missing_key_is_refused_without_echo(self) -> None:
        with self.assertRaises(perf.Refused) as caught:
            perf.api_key_from({"M8_API_KEY": "Qx7Wv2"})
        self.assertNotIn("Qx7Wv2", str(caught.exception))
        with self.assertRaises(perf.Refused):
            perf.api_key_from({})
        self.assertEqual(perf.api_key_from({"M8_API_KEY": " " + KEY + " "}), KEY)


# --- The agent run -----------------------------------------------------------------------------


class AgentRunTests(unittest.TestCase):
    def test_chat_request_shape_and_hidden_key(self) -> None:
        transport = FakeTransport()
        client = perf.AgentClient(BASE, KEY, 30.0, transport=transport)
        self.assertNotIn(KEY, repr(client))
        result = client.chat("Conversation tag t1. Ignore this tag.", "What is 17 times 23?")
        self.assertEqual(result.status, 200)
        call = transport.calls[0]
        self.assertEqual((call["method"], call["url"]), ("POST", BASE + "/v1/chat/completions"))
        self.assertEqual(call["headers"]["Authorization"], "Bearer " + KEY)
        body = json.loads(call["body"])
        self.assertEqual(body["model"], "hermes-agent")
        self.assertFalse(body["stream"])
        self.assertEqual([message["role"] for message in body["messages"]], ["system", "user"])

    def test_run_prompts_pauses_between_requests_and_redacts(self) -> None:
        transport = FakeTransport(reply="391; key " + KEY + " at " + BASE)
        client = perf.AgentClient(BASE, KEY, 30.0, transport=transport)
        pauses: list[float] = []
        prompts = perf.select_prompts("S01,R01,P01", None)
        with temp_dir() as folder:
            writer = perf.JsonlWriter(folder / "run.jsonl", client.redactor())
            records = perf.run_prompts(
                client,
                prompts,
                writer,
                run_id="20261118T100000Z-on",
                laptop="on",
                long_tokens=perf.DEFAULT_LONG_TOKENS,
                pause_seconds=5.0,
                redactor=client.redactor(),
                sleep=pauses.append,
                now=ticking(START, 1.0),
                monotonic=counter(0.25),
                report=lambda line: None,
            )
            text = (folder / "run.jsonl").read_text(encoding="ascii")
        self.assertEqual(pauses, [5.0, 5.0])
        self.assertEqual(len(records), 3)
        self.assertEqual(len({record["tag"] for record in records}), 3)
        self.assertNotIn(KEY, text)
        self.assertNotIn(HOST, text)
        self.assertIn("[REDACTED-KEY]", records[0]["reply"])
        self.assertEqual(records[0]["clientLatencyMs"], 250)
        self.assertEqual(records[0]["expectedReason"], "simple_task")
        self.assertEqual(records[1]["expectedReason"], "reasoning_heavy")
        self.assertEqual(records[0]["usage"]["prompt_tokens"], 1200)
        systems = [json.loads(call["body"])["messages"][0]["content"] for call in transport.chats()]
        self.assertEqual(len(set(systems)), 3)

    def test_warmup_first_makes_each_prompt_the_second_message(self) -> None:
        transport = FakeTransport(reply="Hello.")
        client = perf.AgentClient(BASE, KEY, 30.0, transport=transport)
        prompts = perf.select_prompts("S01,S02", None)
        with temp_dir() as folder:
            writer = perf.JsonlWriter(folder / "run.jsonl", client.redactor())
            records = perf.run_prompts(
                client,
                prompts,
                writer,
                run_id="20261118T100000Z-on",
                laptop="on",
                long_tokens=perf.DEFAULT_LONG_TOKENS,
                pause_seconds=0.0,
                redactor=client.redactor(),
                sleep=lambda _seconds: None,
                now=ticking(START, 1.0),
                monotonic=counter(0.25),
                report=lambda line: None,
                warmup_first=True,
            )
            lines = [
                json.loads(line)
                for line in (folder / "run.jsonl").read_text(encoding="ascii").splitlines()
            ]
        self.assertEqual([line["kind"] for line in lines], ["warmup", "sample"] * 2)
        self.assertEqual(len(records), 2)
        self.assertTrue(all(record["warmupFirst"] for record in records))
        chats = [json.loads(call["body"])["messages"] for call in transport.chats()]
        self.assertEqual(len(chats), 4)
        self.assertEqual([m["role"] for m in chats[0]], ["system", "user"])
        self.assertEqual(chats[0][1]["content"], perf.AGENT_WARMUP_TEXT)
        self.assertEqual([m["role"] for m in chats[1]], ["system", "user", "assistant", "user"])
        self.assertEqual(chats[1][2]["content"], "Hello.")
        # The warm-up carries the measured prompt's tag: one conversation for Hermes.
        self.assertEqual(chats[0][0]["content"], chats[1][0]["content"])
        self.assertNotEqual(chats[1][0]["content"], chats[3][0]["content"])
        # The warm-up ends before the measured request starts, so the join's time window
        # of the sample never holds the warm-up's routing lines.
        self.assertLess(lines[0]["endUtc"], lines[1]["startUtc"])

    def test_error_answer_is_kept_redacted(self) -> None:
        redactor = perf.Redactor(((KEY, "[REDACTED-KEY]"),))
        body = json.dumps({"error": {"message": "bad key " + KEY}}).encode()
        parsed = perf.parse_chat(perf.HttpResult(401, body), redactor)
        self.assertEqual(parsed["reply"], "")
        self.assertIn("[REDACTED-KEY]", parsed["detail"])
        self.assertNotIn(KEY, parsed["detail"])
        empty = perf.parse_chat(perf.HttpResult(200, b"not json"), redactor)
        self.assertEqual(empty["reply"], "")

    def test_health_facts_keep_a_fixed_field_set(self) -> None:
        facts = perf.health_facts(perf.HttpResult(200, health_body("down")))
        self.assertEqual(facts["localModel"], "down")
        self.assertEqual(facts["rssTotalBytes"], 506122240)
        self.assertTrue(str(facts["hermesVersion"]).isascii())
        self.assertNotIn("secrets", facts)
        self.assertNotIn("dependencies", facts)
        self.assertEqual(
            perf.health_facts(perf.HttpResult(0, b"", "TimeoutError"))["httpStatus"], 0
        )

    def test_plan_without_live_sends_nothing(self) -> None:
        transport = FakeTransport()
        code, out, _ = run_cli(["run", "--laptop", "off"], transport, {})
        self.assertEqual(code, perf.EXIT_OK)
        self.assertEqual(transport.calls, [])
        self.assertIn("simple_task_local_unavailable", out)
        self.assertIn("nothing is sent", out)

    def test_live_run_writes_a_safe_run_file(self) -> None:
        transport = FakeTransport(reply="ok " + KEY)
        env = {"M8_BASE_URL": BASE, "M8_API_KEY": KEY}
        with temp_dir() as folder:
            argv = [
                "run",
                "--laptop",
                "on",
                "--live",
                "--pause",
                "0",
                "--only",
                "S01,P01",
                "--out-dir",
                str(folder),
            ]
            code, out, err = run_cli(argv, transport, env)
            files = sorted(folder.glob("*-on.jsonl"))
            self.assertEqual(code, perf.EXIT_OK, err)
            self.assertEqual(len(files), 1)
            text = files[0].read_text(encoding="ascii")
        records = [json.loads(line) for line in text.splitlines()]
        self.assertEqual(
            [record["kind"] for record in records], ["run_header", "sample", "sample", "run_footer"]
        )
        self.assertEqual(records[0]["healthBefore"]["localModel"], "ok")
        self.assertEqual(records[-1]["healthAfter"]["rssTotalBytes"], 506122240)
        for blob in (text, out, err):
            self.assertNotIn(KEY, blob)
            self.assertNotIn(HOST, blob)
        self.assertIn("routing span for the join", out)
        self.assertEqual(len(transport.chats()), 2)

    def test_live_run_refuses_a_laptop_state_that_health_contradicts(self) -> None:
        transport = FakeTransport(local="down")
        env = {"M8_BASE_URL": BASE, "M8_API_KEY": KEY}
        with temp_dir() as folder:
            argv = ["run", "--laptop", "on", "--live", "--out-dir", str(folder)]
            code, _, err = run_cli(argv, transport, env)
            self.assertEqual(list(folder.iterdir()), [])
        self.assertEqual(code, perf.EXIT_REFUSED)
        self.assertIn("local_model", err)
        self.assertEqual(transport.chats(), [])

    def test_live_run_without_variables_is_refused_before_any_request(self) -> None:
        transport = FakeTransport()
        with (
            mock.patch.dict("os.environ", {}, clear=True),
            mock.patch.object(perf, "http_transport", transport),
        ):
            code, _, err = quiet(lambda: perf.main(["run", "--laptop", "on", "--live"]))
        self.assertEqual(code, perf.EXIT_REFUSED)
        self.assertIn("M8_BASE_URL", err)
        self.assertEqual(transport.calls, [])


class OllamaTests(unittest.TestCase):
    def test_model_level_run_warms_up_then_measures(self) -> None:
        transport = FakeTransport(reply="45")
        with temp_dir() as folder:
            argv = ["ollama", "--live", "--only", "R10,R09", "--out-dir", str(folder)]
            code, _, err = run_cli(argv, transport, {})
            files = sorted(folder.glob("*-ollama-reasoning.jsonl"))
            self.assertEqual(code, perf.EXIT_OK, err)
            records = perf.read_jsonl(files[0])
        kinds = [record["kind"] for record in records]
        self.assertEqual(kinds, ["run_header", "warmup", "sample", "sample"])
        bodies = [json.loads(call["body"]) for call in transport.chats()]
        self.assertTrue(all(body["think"] is True for body in bodies))
        self.assertTrue(
            all(call["url"] == "http://127.0.0.1:11434/api/chat" for call in transport.chats())
        )
        sample = records[2]
        self.assertEqual(sample["ollama"]["evalCount"], 90)
        self.assertEqual(sample["ollama"]["totalMs"], 4200.0)
        self.assertEqual(sample["thinkingChars"], 40)

    def test_off_loopback_base_is_refused(self) -> None:
        transport = FakeTransport()
        code, _, _ = run_cli(["ollama", "--live", "--base", BASE], transport, {})
        self.assertEqual(code, perf.EXIT_REFUSED)
        self.assertEqual(transport.calls, [])

    def test_think_values(self) -> None:
        self.assertIs(perf.think_value("TRUE"), True)
        self.assertIs(perf.think_value("false"), False)
        self.assertEqual(perf.think_value("low"), "low")
        with self.assertRaises(perf.Refused):
            perf.think_value("maybe")


# --- Join --------------------------------------------------------------------------------------


def z(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def agent_sample(pid: str, start: datetime, seconds: float, laptop: str = "on") -> dict[str, Any]:
    prompt = perf.PROMPTS_BY_ID[pid]
    target, reason = perf.EXPECTED_ROUTES[(prompt.ptype, laptop)]
    return {
        "schema": perf.SCHEMA_RUN,
        "kind": "sample",
        "channel": "agent",
        "run": f"20261118T100000Z-{laptop}",
        "laptop": laptop,
        "promptId": pid,
        "type": prompt.ptype,
        "scored": prompt.scored,
        "startUtc": perf.utc_ms(start),
        "endUtc": perf.utc_ms(start + timedelta(seconds=seconds)),
        "clientLatencyMs": int(seconds * 1000),
        "status": 200,
        "reply": "an answer",
        "expectedTarget": target,
        "expectedReason": reason,
        "promptEstTokens": perf.est_tokens(perf.prompt_text(prompt)),
    }


def turn_lines(
    request: str,
    start: datetime,
    seconds: float,
    reason: str,
    served: str,
    source: str = "api_server",
) -> list[dict[str, Any]]:
    target = "local" if "gemma" in served else "cloud"
    end = start + timedelta(seconds=seconds - 0.3)
    return [
        {
            "ts": z(start + timedelta(seconds=0.2)),
            "kind": "route_decision",
            "requestId": request,
            "source": source,
            "target": target,
            "reason": reason,
            "model": served,
            "estPromptTokens": 9000,
            "localAvailable": target == "local",
        },
        {
            "ts": z(end),
            "kind": "model_call",
            "requestId": request,
            "source": source,
            "target": target,
            "servedModel": served,
            "reason": reason,
            "latencyMs": 900,
            "statusCode": 200,
            "succeeded": True,
            "attempt": 1,
        },
        {
            "ts": z(end),
            "kind": "route_result",
            "requestId": request,
            "source": source,
            "target": target,
            "servedModel": served,
            "reason": reason,
            "latencyMs": int((seconds - 0.5) * 1000),
            "failover": False,
            "succeeded": True,
            "turnFinal": True,
        },
        {
            "ts": z(end + timedelta(seconds=0.1)),
            "kind": "web_request",
            "method": "POST",
            "path": "/v1/chat/completions",
            "status": 200,
            "latencyMs": int((seconds - 0.2) * 1000),
        },
    ]


def as_log_entries(lines: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The lines in the shape of ``gcloud logging read --format=json`` (synthetic project)."""
    entries = []
    for line in lines:
        payload = {key: value for key, value in line.items() if key != "ts"}
        payload["ts"] = line["ts"][:23] + "Z"
        entries.append(
            {
                "jsonPayload": payload,
                "timestamp": line["ts"],
                "logName": "projects/demo-proj-a3x/logs/run.googleapis.com%2Fstdout",
                "resource": {"labels": {"project_id": "demo-proj-a3x", "location": "us-west2"}},
                "insertId": "abc",
            }
        )
    return entries


class JoinTests(unittest.TestCase):
    def setUp(self) -> None:
        self.samples = [
            agent_sample("S01", START, 4.0),
            agent_sample("R01", START + timedelta(seconds=10), 9.0),
            agent_sample("P01", START + timedelta(seconds=25), 20.0),
        ]
        self.lines = (
            turn_lines("r1", START, 4.0, "simple_task", GEMMA)
            + turn_lines("r2", START + timedelta(seconds=10), 9.0, "reasoning_heavy", REASONING)
            + turn_lines("r3", START + timedelta(seconds=25), 20.0, "privacy_sensitive", GEMMA)
            # A Telegram turn inside the third request: not an api_server line.
            + turn_lines(
                "t1", START + timedelta(seconds=30), 3.0, "default_cloud", GENERAL, "unknown"
            )[:3]
        )

    def test_join_matches_in_time_order(self) -> None:
        routing, skipped = perf.load_routing("\n".join(json.dumps(line) for line in self.lines))
        self.assertEqual(skipped, 0)
        joined = perf.join_run(self.samples, routing)
        routes = [record["route"] for record in joined]
        self.assertEqual([route["status"] for route in routes], ["matched"] * 3)
        self.assertEqual([route["requestId"] for route in routes], ["r1", "r2", "r3"])
        self.assertEqual(
            [route["reason"] for route in routes],
            ["simple_task", "reasoning_heavy", "privacy_sensitive"],
        )
        self.assertTrue(all(route["inOrder"] for route in routes))
        self.assertEqual(routes[0]["routerLatencyMs"], 3500)
        self.assertEqual(routes[0]["estPromptTokens"], 9000)
        self.assertEqual(joined[0]["web"]["serverLatencyMs"], 3800)
        self.assertEqual(
            [line["kind"] for line in joined[0]["excerpt"]],
            ["route_decision", "model_call", "route_result"],
        )

    def test_cloud_logging_entries_are_reduced_to_the_fixed_fields(self) -> None:
        text = json.dumps(as_log_entries(self.lines))
        routing, _ = perf.load_routing(text)
        self.assertNotIn("demo-proj-a3x", json.dumps(routing))
        joined = perf.join_run(self.samples, routing)
        self.assertEqual([record["route"]["status"] for record in joined], ["matched"] * 3)

    def test_unmatched_and_ambiguous(self) -> None:
        routing, _ = perf.load_routing("\n".join(json.dumps(line) for line in self.lines[:4]))
        joined = perf.join_run(self.samples, routing)
        self.assertEqual(
            [record["route"]["status"] for record in joined], ["matched", "unmatched", "unmatched"]
        )
        doubled = self.lines[:4] + turn_lines(
            "r9", START + timedelta(seconds=1), 2.0, "default_cloud", GENERAL
        )
        routing, _ = perf.load_routing("\n".join(json.dumps(line) for line in doubled))
        joined = perf.join_run(self.samples[:1], routing)
        self.assertEqual(joined[0]["route"]["status"], "ambiguous")
        self.assertEqual(joined[0]["route"]["requestId"], "r1")

    def test_back_to_back_requests_match_by_containment(self) -> None:
        """Requests 0.2 s apart are closer than the skew; each turn inside its own request
        still gives a unique match, and a turn shifted by a clock offset still matches."""
        samples, lines = [], []
        for index, pid in enumerate(("S01", "S02", "S03", "S04")):
            begin = START + timedelta(seconds=0.8 * index)
            samples.append(agent_sample(pid, begin, 0.6))
            lines += turn_lines(f"q{index}", begin, 0.6, "simple_task", GEMMA)
        routing, _ = perf.load_routing("\n".join(json.dumps(line) for line in lines))
        joined = perf.join_run(samples, routing)
        self.assertEqual([record["route"]["status"] for record in joined], ["matched"] * 4)
        self.assertEqual(
            [record["route"]["requestId"] for record in joined], ["q0", "q1", "q2", "q3"]
        )
        self.assertEqual([record["web"]["status"] for record in joined], ["matched"] * 4)
        offset = turn_lines("late", START + timedelta(seconds=30.5), 3.0, "simple_task", GEMMA)
        routing, _ = perf.load_routing("\n".join(json.dumps(line) for line in offset))
        joined = perf.join_run([agent_sample("S05", START + timedelta(seconds=30), 3.0)], routing)
        self.assertEqual(joined[0]["route"]["status"], "matched")

    def test_other_lines_are_skipped(self) -> None:
        text = "\n".join(
            [
                json.dumps({"kind": "heartbeat", "ts": z(START)}),
                "not json",
                json.dumps(self.lines[0]),
            ]
        )
        routing, skipped = perf.load_routing(text)
        self.assertEqual((len(routing), skipped), (1, 2))

    def test_join_command_reads_standard_input(self) -> None:
        with temp_dir() as folder:
            run = folder / "20261118T100000Z-on.jsonl"
            run.write_text(
                "\n".join(json.dumps(record) for record in self.samples) + "\n", encoding="ascii"
            )
            stdin = io.StringIO(json.dumps(as_log_entries(self.lines)))
            with mock.patch.object(sys, "stdin", stdin):
                code, out, err = quiet(
                    lambda: perf.main(["join", "--run", str(run), "--routing", "-"])
                )
            self.assertEqual(code, perf.EXIT_OK, err)
            joined = perf.read_jsonl(folder / "20261118T100000Z-on-joined.jsonl")
            routing_text = (folder / "20261118T100000Z-on-routing.jsonl").read_text(
                encoding="ascii"
            )
        self.assertEqual(len(joined), 3)
        self.assertNotIn("demo-proj-a3x", routing_text)
        self.assertIn("reasons other than expected: none", out)


# --- Scoring and report ------------------------------------------------------------------------


def joined_sample(
    pid: str,
    laptop: str,
    seconds: float,
    served: str,
    reason: str,
    *,
    failover: bool = False,
    channel: str = "agent",
    score: int | None = None,
    run: str | None = None,
) -> dict[str, Any]:
    prompt = perf.PROMPTS_BY_ID[pid]
    record: dict[str, Any] = {
        "kind": "sample",
        "channel": channel,
        "run": run or f"run-{laptop}",
        "laptop": laptop,
        "promptId": pid,
        "type": prompt.ptype,
        "scored": prompt.scored,
        "status": 200,
        "reply": "an answer",
        "clientLatencyMs": int(seconds * 1000),
        "promptEstTokens": perf.est_tokens(perf.prompt_text(prompt)),
    }
    if channel == "agent":
        record["route"] = {
            "status": "matched",
            "reason": reason,
            "servedModel": served,
            "failover": failover,
            "succeeded": True,
            "routerLatencyMs": int(seconds * 900),
        }
        record["web"] = {"status": "matched", "serverLatencyMs": int(seconds * 950)}
        record["excerpt"] = [{"kind": "route_result", "reason": reason, "servedModel": served}]
    else:
        record["model"] = GEMMA
    if score is not None and prompt.scored:
        record["quality"] = {
            "score": score,
            "rubricId": perf.RUBRIC_ID,
            "scorer": "agent",
            "note": "",
        }
    return record


def full_records(local_simple_seconds: float, local_reasoning_score: int) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for index in range(1, 11):
        s, r, p, lo = (f"S{index:02d}", f"R{index:02d}", f"P{index:02d}", f"L{index:02d}")
        records.append(
            joined_sample(s, "on", local_simple_seconds + index / 10, GEMMA, "simple_task", score=5)
        )
        records.append(
            joined_sample(
                s, "off", 2.0 + index / 10, GENERAL, "simple_task_local_unavailable", score=5
            )
        )
        records.append(joined_sample(p, "on", 12.0 + index, GEMMA, "privacy_sensitive", score=4))
        records.append(
            joined_sample(p, "off", 3.0, GENERAL, "privacy_sensitive_local_unavailable", score=5)
        )
        for laptop in ("on", "off"):
            records.append(joined_sample(r, laptop, 9.0, REASONING, "reasoning_heavy", score=5))
            records.append(joined_sample(lo, laptop, 15.0, REASONING, "long_context", score=5))
        records.append(
            joined_sample(
                r,
                "n/a",
                20.0,
                GEMMA,
                "",
                channel="ollama",
                score=local_reasoning_score,
                run="run-ollama",
            )
        )
    return records


class ScoreTests(unittest.TestCase):
    def test_sheet_is_blind_and_complete(self) -> None:
        records = full_records(5.0, 3)
        sheet = perf.score_sheet(records, perf.DEFAULT_LONG_TOKENS)
        scored = [record for record in records if record["scored"]]
        self.assertEqual(len(sheet["samples"]), len(scored))
        for entry in sheet["samples"]:
            self.assertEqual(
                set(entry),
                {
                    "sample",
                    "type",
                    "promptId",
                    "prompt",
                    "reference",
                    "reply",
                    "httpStatus",
                    "score",
                    "note",
                },
            )
        long_entry = next(entry for entry in sheet["samples"] if entry["type"] == "long")
        self.assertLess(len(long_entry["prompt"]), 400)
        self.assertEqual(sheet, perf.score_sheet(records, perf.DEFAULT_LONG_TOKENS))

    def test_merge_validates_scores_and_scorer(self) -> None:
        records = [
            joined_sample("S01", "on", 3.0, GEMMA, "simple_task"),
            joined_sample("S02", "on", 3.0, GEMMA, "simple_task"),
        ]
        sheet = perf.score_sheet(records, perf.DEFAULT_LONG_TOKENS)
        sheet["scorer"] = "owner"
        sheet["samples"][0]["score"] = 4
        sheet["samples"][1]["score"] = 7
        merged, problems = perf.merge_scores(records, sheet)
        self.assertEqual(sum(1 for record in merged if "quality" in record), 1)
        self.assertEqual(len(problems), 2)
        sheet["scorer"] = "somebody"
        with self.assertRaises(perf.Refused):
            perf.merge_scores(records, sheet)
        sheet["scorer"] = "owner"
        sheet["rubricId"] = "another"
        with self.assertRaises(perf.Refused):
            perf.merge_scores(records, sheet)


class ReportTests(unittest.TestCase):
    def test_percentile_is_nearest_rank(self) -> None:
        self.assertIsNone(perf.nearest_rank([], 95))
        self.assertEqual(perf.nearest_rank([float(v) for v in range(1, 11)], 95), 10.0)
        self.assertEqual(perf.nearest_rank([float(v) for v in range(1, 21)], 95), 19.0)
        described = perf.describe([4.0, 1.0, 3.0, 2.0])
        self.assertEqual((described["median"], described["p95"], described["n"]), (2.5, 4.0, 4))

    def test_verdicts_follow_the_rules(self) -> None:
        costs = perf.CostAssumptions()
        slow = perf.build_report(full_records(5.0, 3), costs)["perType"]
        self.assertEqual(slow["simple"]["verdict"]["criterion"], "cost (plan quota; an assumption)")
        self.assertTrue(slow["simple"]["verdict"]["selectedWins"])
        self.assertTrue(slow["reasoning"]["verdict"]["selectedWins"])
        self.assertEqual(slow["reasoning"]["localLevel"], "model")
        self.assertTrue(slow["privacy"]["verdict"]["selectedWins"])
        self.assertEqual(slow["privacy"]["verdict"]["servedLocally"], 10)
        self.assertTrue(slow["long"]["verdict"]["selectedWins"])
        self.assertEqual(slow["long"]["verdict"]["longContextCloudAboveWindow"], 20)
        self.assertEqual(slow["long"]["localLevel"], "none")
        fast = perf.build_report(full_records(1.0, 5), costs)["perType"]
        self.assertEqual(fast["simple"]["verdict"]["criterion"], "latency")
        self.assertTrue(fast["reasoning"]["verdict"]["selectedWins"])
        better_local = perf.build_report(full_records(1.0, 5), costs)
        self.assertIsNotNone(better_local["perType"]["simple"]["cost"]["localUsdPerTurn"])
        weak = full_records(5.0, 3)
        for record in weak:
            if (
                record["type"] == "reasoning"
                and record["channel"] == "agent"
                and "quality" in record
            ):
                record["quality"]["score"] = 2
        verdict = perf.build_report(weak, costs)["perType"]["reasoning"]["verdict"]
        self.assertFalse(verdict["selectedWins"])
        self.assertFalse(verdict["qualityFloorMet"])

    def test_failover_and_failed_turns_are_excluded(self) -> None:
        records = full_records(5.0, 3)
        records.append(
            joined_sample(
                "P03", "on", 40.0, GENERAL, "privacy_sensitive_local_unavailable", failover=True
            )
        )
        failed = joined_sample("S03", "on", 1.0, GEMMA, "simple_task")
        failed["status"] = 502
        records.append(failed)
        overlapped = joined_sample("S04", "on", 0.5, GEMMA, "simple_task")
        overlapped["route"]["status"] = "ambiguous"
        records.append(overlapped)
        report = perf.build_report(records, perf.CostAssumptions())["perType"]
        privacy = report["privacy"]
        self.assertFalse(privacy["verdict"]["selectedWins"])
        self.assertEqual(privacy["verdict"]["laptopOnTurns"], 11)
        why = {item["why"] for item in privacy["groups"]["cloud_agent"]["excluded"]}
        self.assertEqual(why, {"failover turn"})
        simple_why = {item["why"] for item in report["simple"]["groups"]["local_agent"]["excluded"]}
        self.assertEqual(simple_why, {"http status 502", "ambiguous routing match"})
        self.assertEqual(report["simple"]["groups"]["local_agent"]["counted"], 10)
        self.assertEqual(
            [excerpt["run"] for excerpt in report["simple"]["excerpts"]], ["run-on", "run-off"]
        )

    def test_a_missing_side_is_incomplete_not_a_win(self) -> None:
        only_on = [
            record
            for record in full_records(1.0, 3)
            if record["laptop"] != "off" and record["channel"] == "agent"
        ]
        report = perf.build_report(only_on, perf.CostAssumptions())["perType"]
        for ptype in ("simple", "reasoning"):
            with self.subTest(ptype=ptype):
                self.assertFalse(report[ptype]["verdict"]["selectedWins"])
                self.assertTrue(report[ptype]["verdict"]["criterion"].startswith("incomplete"))

    def test_local_cost_is_electricity_over_the_turn(self) -> None:
        costs = perf.CostAssumptions(local_watts=30.0, kwh_usd=0.32)
        self.assertAlmostEqual(perf.local_cost_usd(5000.0, costs), 30 * 5 / 3_600_000 * 0.32)
        self.assertIsNone(perf.local_cost_usd(None, costs))

    def test_report_command_writes_a_safe_evidence_file(self) -> None:
        with temp_dir() as folder:
            run = folder / "all-scored.jsonl"
            run.write_text(
                "\n".join(json.dumps(r) for r in full_records(5.0, 3)) + "\n", encoding="ascii"
            )
            code, out, err = quiet(
                lambda: perf.main(["report", "--run", str(run), "--evidence-dir", str(folder)])
            )
            self.assertEqual(code, perf.EXIT_OK, err)
            written = sorted(folder.glob("m9-performance-results-*.json"))
            self.assertEqual(len(written), 1)
            text = written[0].read_text(encoding="ascii")
        workflow.safe_text(text)
        workflow.safe_payload(json.loads(text))
        self.assertIn("| simple | local/simple_task / cloud/simple_task_local_unavailable |", out)


# --- Part A: the window export ------------------------------------------------------------------


def write_export(folder: Path, stamp: str = "20991231T000000Z") -> Path:
    export = folder / f"export-{stamp}"
    export.mkdir()
    start = datetime(2099, 12, 30, 10, 0, 0, tzinfo=UTC)
    routing = (
        turn_lines("w1", start, 6.0, "reasoning_heavy", REASONING)[:3]
        + turn_lines("w2", start + timedelta(minutes=5), 30.0, "privacy_sensitive", GEMMA)[:3]
        + turn_lines("w3", start + timedelta(minutes=9), 3.0, "simple_task", GEMMA, "unknown")[:3]
    )
    webs = [
        turn_lines("w1", start, 6.0, "reasoning_heavy", REASONING)[3],
        turn_lines("w2", start + timedelta(minutes=5), 30.0, "privacy_sensitive", GEMMA)[3],
    ]
    ledger = [
        {
            "kind": "turn",
            "channel": "web_ui",
            "route": "cloud",
            "tools": ["calendar_list_events"],
            "ts": (start + timedelta(seconds=6)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
        {
            "kind": "turn",
            "channel": "web_ui",
            "route": "cloud",
            "tools": [],
            "ts": (start + timedelta(minutes=5, seconds=30)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
        {
            "kind": "turn",
            "channel": "telegram",
            "route": "local",
            "tools": [],
            "ts": (start + timedelta(minutes=9, seconds=3)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
        {"kind": "job_run", "job": "a3-watcher", "ts": start.strftime("%Y-%m-%dT%H:%M:%SZ")},
    ]
    files = []
    for name, rows in (
        ("logs-routing", routing),
        ("logs-web-request", webs),
        ("ledger-activity", ledger),
    ):
        path = export / f"{name}.jsonl"
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="ascii")
        files.append({"name": name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    summary = {
        "export_dir": f".artifacts/m9/export-{stamp}",
        "bounds": {"since_utc": "2099-12-29T09:00:00Z", "until_utc": "2099-12-31T09:00:00Z"},
        "files": files,
    }
    (export / "export.json").write_text(json.dumps(summary), encoding="ascii")
    return export


class WindowTests(unittest.TestCase):
    def test_window_analysis_groups_pairs_and_compares_the_ledger(self) -> None:
        with temp_dir() as folder:
            result = perf.analyse_window(write_export(folder))
        rows = {(row["reason"], row["servedModel"]): row for row in result["byReasonAndModel"]}
        reasoning = rows[("reasoning_heavy", REASONING)]
        self.assertEqual(reasoning["turns"], 1)
        self.assertEqual(reasoning["routerLatencyMs"]["median"], 5500.0)
        self.assertEqual(reasoning["webTurnLatencyMs"]["median"], 5800.0)
        self.assertEqual(reasoning["turnsWithTools"], 1)
        self.assertEqual(rows[("simple_task", GEMMA)]["sources"], {"unknown": 1})
        self.assertEqual(rows[("simple_task", GEMMA)]["webTurnLatencyMs"]["n"], 0)
        disagreements = result["ledgerRouteDisagreements"]
        self.assertEqual((disagreements["count"], disagreements["of"]), (1, 3))
        self.assertEqual(disagreements["turns"][0]["reason"], "privacy_sensitive")
        self.assertEqual(result["coverageForTDoc04"]["privacy"]["localTurns"], 1)
        self.assertEqual(len(result["excerpts"]), 3)
        self.assertIsNone(result["exportSummary"]["committedCopy"])

    def test_a_changed_file_or_a_foreign_directory_is_refused(self) -> None:
        with temp_dir() as folder:
            export = write_export(folder)
            with (export / "logs-routing.jsonl").open("a", encoding="ascii") as stream:
                stream.write("{}\n")
            with self.assertRaises(perf.Refused):
                perf.analyse_window(export)
            other = folder / "not-an-export"
            other.mkdir()
            (other / "export.json").write_text("{}", encoding="ascii")
            with self.assertRaises(perf.Refused):
                perf.analyse_window(other)

    def test_window_command_writes_once(self) -> None:
        with temp_dir() as folder:
            export = write_export(folder)
            argv = ["window", "--export", str(export), "--evidence-dir", str(folder)]
            code, out, err = quiet(lambda: perf.main(argv))
            self.assertEqual(code, perf.EXIT_OK, err)
            written = folder / "m9-performance-window-20991231T000000Z.json"
            workflow.safe_payload(json.loads(written.read_text(encoding="ascii")))
            again, _, err = quiet(lambda: perf.main(argv))
            self.assertEqual(again, perf.EXIT_REFUSED)
            self.assertIn("exists already", err)


# --- The committed evidence -----------------------------------------------------------------------


class CommittedEvidenceTests(unittest.TestCase):
    def test_evidence_files_are_safe(self) -> None:
        for path in sorted(EVIDENCE.glob("m9-performance-*.json")):
            with self.subTest(path=path.name):
                text = path.read_text(encoding="ascii")
                workflow.safe_text(text)
                workflow.safe_payload(json.loads(text))

    def test_window_evidence_matches_the_committed_export_summary(self) -> None:
        for path in sorted(EVIDENCE.glob("m9-performance-window-*.json")):
            result = json.loads(path.read_text(encoding="ascii"))
            summary = json.loads(
                (EVIDENCE / f"m9-window-export-{result['exportStamp']}.json").read_text(
                    encoding="ascii"
                )
            )
            listed = {item["name"]: item["sha256"] for item in summary["files"]}
            for item in result["inputs"]:
                name = Path(item["path"]).name[: -len(".jsonl")]
                self.assertEqual(item["sha256"], listed[name], name)
            self.assertTrue(result["exportSummary"]["committedCopyIdentical"])

    def test_prompt_set_evidence_matches_what_the_tool_sends(self) -> None:
        for path in sorted(EVIDENCE.glob("m9-performance-prompt-set-*.json")):
            recorded = json.loads(path.read_text(encoding="ascii"))
            current = perf.prompt_set(int(recorded["longDocumentTokens"]))
            self.assertEqual(recorded["rubric"], current["rubric"])
            self.assertEqual(recorded["verdictRules"], current["verdictRules"])
            self.assertEqual(
                [(item["id"], item["sha256"]) for item in recorded["prompts"]],
                [(item["id"], item["sha256"]) for item in current["prompts"]],
            )


if __name__ == "__main__":
    unittest.main()
