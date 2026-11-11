"""Unit tests for configuration, state, logging, synthetic replies and rewrites."""

from __future__ import annotations

import contextlib
import io
import json
import re
import tempfile
import unittest
from pathlib import Path

from a3_router import config, logs, rewrite, synth, upstreams
from a3_router.policy import StateSnapshot
from a3_router.server import admin_allowed, is_loopback_address
from a3_router.state import HealthProber, RouterState

from . import fakes

SRC = Path(__file__).resolve().parents[2] / "src" / "a3_router"


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class ConfigTest(unittest.TestCase):
    def test_defaults_load_without_problems(self) -> None:
        settings = config.load_settings({})
        self.assertEqual(settings.problems, ())
        self.assertEqual(settings.host, "127.0.0.1")
        self.assertEqual(settings.probe_interval_seconds, 30.0)
        self.assertLessEqual(settings.probe_timeout_seconds, 5.0)
        self.assertIsNone(settings.local_socks5)
        self.assertEqual(settings.cloud_min_reasoning_effort, "low")
        self.assertEqual(settings.cloud_base_url, "https://chatgpt.com/backend-api/codex")
        self.assertFalse(settings.simulate_429)

    def test_every_variable_is_read(self) -> None:
        env = {
            "A3_ROUTER_HOST": "127.0.0.2",
            "A3_ROUTER_PORT": "9001",
            "A3_CLOUD_BASE_URL": "http://127.0.0.1:9002/base/",
            "A3_CLOUD_GENERAL_MODEL": "general-x",
            "A3_CLOUD_REASONING_MODEL": "reasoning-x",
            "A3_CLOUD_MIN_REASONING_EFFORT": "Medium",
            "A3_LOCAL_BASE_URL": "http://laptop.example:11434/v1",
            "A3_LOCAL_MODEL": "some-model:tag",
            "A3_LOCAL_SOCKS5": "socks5h://127.0.0.1:1055",
            "A3_LOCAL_CONTEXT_TOKENS": "9000",
            "A3_LOCAL_PROMPT_BUDGET_TOKENS": "7000",
            "A3_PROBE_INTERVAL_SECONDS": "12",
            "A3_PROBE_TIMEOUT_SECONDS": "3",
            "A3_LOCAL_REQUEST_TIMEOUT_SECONDS": "90",
            "A3_CLOUD_COOLDOWN_SECONDS": "45",
            "A3_SIMULATE_429": "true",
            "A3_SIMULATE_429_FLAG_FILE": "/tmp/flag",
            "A3_BUILD_ID": "abc123",
        }
        settings = config.load_settings(env)
        self.assertEqual(settings.problems, ())
        self.assertEqual((settings.host, settings.port), ("127.0.0.2", 9001))
        self.assertEqual(settings.cloud_base_url, "http://127.0.0.1:9002/base")
        self.assertEqual(settings.cloud_min_reasoning_effort, "medium")
        self.assertEqual(settings.local_base_url, "http://laptop.example:11434")
        self.assertEqual(settings.local_socks5, ("127.0.0.1", 1055))
        self.assertEqual(settings.local_model, "some-model:tag")
        self.assertEqual(settings.local_context_tokens, 9000)
        self.assertEqual(settings.local_prompt_budget_tokens, 7000)
        self.assertEqual(settings.probe_interval_seconds, 12.0)
        self.assertEqual(settings.probe_timeout_seconds, 3.0)
        self.assertEqual(settings.local_request_timeout_seconds, 90.0)
        self.assertEqual(settings.cloud_cooldown_seconds, 45.0)
        self.assertTrue(settings.simulate_429)
        self.assertEqual(settings.simulate_429_flag_file, "/tmp/flag")
        self.assertEqual(settings.build_id, "abc123")
        self.assertEqual(set(env) - set(config.DEFAULTS), set())

    def test_bad_values_fall_back_with_a_clear_problem_and_no_exception(self) -> None:
        marker = "BADVALUE-" + "MARKER"
        env = {
            "A3_ROUTER_PORT": marker,
            "A3_CLOUD_BASE_URL": "ftp://" + marker,
            "A3_LOCAL_BASE_URL": marker,
            "A3_LOCAL_SOCKS5": marker,
            "A3_PROBE_TIMEOUT_SECONDS": "60",
            "A3_PROBE_INTERVAL_SECONDS": "-1",
            "A3_CLOUD_MIN_REASONING_EFFORT": marker,
            "A3_LOCAL_PROMPT_BUDGET_TOKENS": "999999",
            "A3_SIMULATE_429": marker,
            "A3_LOCAL_MODEL": " ",
            "A3_CLOUD_COOLDOWN_SECONDS": "nan",
        }
        settings = config.load_settings(env)
        self.assertEqual(len(settings.problems), len(env))
        for name in env:
            self.assertTrue(any(p.startswith(name + ":") for p in settings.problems), name)
        self.assertNotIn(marker, " ".join(settings.problems))
        defaults = config.load_settings({})
        self.assertEqual(settings.port, defaults.port)
        self.assertEqual(settings.cloud_base_url, defaults.cloud_base_url)
        self.assertEqual(settings.local_base_url, defaults.local_base_url)
        self.assertEqual(settings.probe_timeout_seconds, 5.0)
        self.assertEqual(settings.probe_interval_seconds, 30.0)
        self.assertEqual(settings.local_prompt_budget_tokens, settings.local_context_tokens)
        self.assertEqual(settings.local_model, defaults.local_model)
        self.assertFalse(settings.simulate_429)

    def test_model_tags_and_proxy_variables_stay_out_of_the_code(self) -> None:
        """T-ROUTE-11: the model tag comes from configuration; no proxy or API-key variables."""
        default_tag = config.DEFAULTS["A3_LOCAL_MODEL"]
        forbidden = ("ALL_PROXY", "HTTP_PROXY", "HTTPS_PROXY", "OPENAI_API_KEY", "urllib.request")
        for path in sorted(SRC.glob("*.py")):
            text = path.read_text(encoding="ascii")
            for word in forbidden:
                self.assertNotIn(word, text.replace("``ALL_PROXY``", ""), f"{path.name}: {word}")
            if path.name != "config.py":
                self.assertNotIn(default_tag, text, path.name)
                self.assertIsNone(re.search(r"gemma\d|gpt-\d", text, re.IGNORECASE), path.name)


class StateTest(unittest.TestCase):
    def make(
        self, **env: str
    ) -> tuple[RouterState, FakeClock, list[tuple[str, dict[str, object]]]]:
        clock = FakeClock()
        events: list[tuple[str, dict[str, object]]] = []
        settings = config.load_settings(env)
        state = RouterState(settings, lambda e, f: events.append((e, f)), clock=clock)
        return state, clock, events

    def test_local_starts_down_and_follows_probe_and_request_failures(self) -> None:
        state, _, events = self.make()
        self.assertFalse(state.snapshot().local_available)
        self.assertTrue(state.record_probe(True))
        self.assertFalse(state.record_probe(True))
        self.assertTrue(state.snapshot().local_available)
        self.assertTrue(state.mark_local_down())
        self.assertFalse(state.snapshot().local_available)
        self.assertTrue(state.record_probe(True))
        changes = [f["available"] for e, f in events if e == "local_availability"]
        self.assertEqual(changes, [True, False, True])
        health = state.health()
        self.assertEqual(health["local"], {**dict(health["local"]), "available": True})  # type: ignore[call-overload]
        self.assertEqual(health["counters"], {"probe_ok": 3})

    def test_cooldown_expires(self) -> None:
        state, clock, events = self.make(A3_CLOUD_COOLDOWN_SECONDS="10")
        self.assertFalse(state.snapshot().cloud_cooldown)
        state.start_cloud_cooldown()
        self.assertTrue(state.snapshot().cloud_cooldown)
        clock.now += 9.5
        self.assertAlmostEqual(state.cloud_cooldown_remaining(), 0.5)
        clock.now += 1
        self.assertFalse(state.snapshot().cloud_cooldown)
        actives = [f["active"] for e, f in events if e == "cloud_cooldown"]
        self.assertEqual(actives, [True, False])

    def test_simulation_switch_sources(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            flag = Path(folder) / "simulate-429"
            state, _, events = self.make(A3_SIMULATE_429_FLAG_FILE=str(flag))
            self.assertEqual(state.simulate_429_sources(), [])
            flag.write_text("", encoding="ascii")
            self.assertEqual(state.simulate_429_sources(), ["flag_file"])
            state.set_simulate_429(True)
            self.assertEqual(state.simulate_429_sources(), ["switch", "flag_file"])
            flag.unlink()
            state.set_simulate_429(False)
            self.assertEqual(
                state.snapshot(),
                StateSnapshot(local_available=False, cloud_cooldown=False, simulate_429=False),
            )
            self.assertEqual([f["on"] for e, f in events if e == "simulate_429"], [True, False])
        env_on, _, _ = self.make(A3_SIMULATE_429="1")
        self.assertEqual(env_on.simulate_429_sources(), ["switch"])
        env_on.set_simulate_429(False)
        self.assertFalse(env_on.snapshot().simulate_429)

    def test_pins_expire_are_bounded_and_can_be_moved(self) -> None:
        state, clock, _ = self.make(A3_TURN_PIN_TTL_SECONDS="60", A3_TURN_PIN_MAX_ENTRIES="3")
        self.assertIsNone(state.get_pin("a"))
        for key in "abcd":
            state.put_pin(key, "id-" + key, "local", "simple_task", "m", "cli")
        self.assertEqual(state.pin_count(), 3)
        self.assertIsNone(state.get_pin("a"))
        pin = state.get_pin("b")
        assert pin is not None
        self.assertEqual((pin.request_id, pin.target, pin.calls), ("id-b", "local", 2))
        state.repin("b", "cloud", "cloud-model", "simple_task_local_unavailable")
        again = state.get_pin("b")
        assert again is not None
        self.assertEqual((again.target, again.model, again.calls), ("cloud", "cloud-model", 3))
        self.assertEqual(again.rule, "simple_task_local_unavailable")
        clock.now += 61
        self.assertIsNone(state.get_pin("b"))
        state.put_pin("e", "id-e", "cloud", "default_cloud", "m", "cli")
        self.assertEqual(state.pin_count(), 1)

    def test_prober_records_results_and_survives_a_raising_probe(self) -> None:
        state, _, _ = self.make()
        results = iter([True, False])

        def probe() -> bool:
            try:
                return next(results)
            except StopIteration:
                raise RuntimeError("probe broke") from None

        prober = HealthProber(state, probe, 60)
        self.assertTrue(prober.probe_once())
        self.assertTrue(state.snapshot().local_available)
        self.assertFalse(prober.probe_once())
        self.assertFalse(prober.probe_once())
        self.assertFalse(state.snapshot().local_available)


class LogsTest(unittest.TestCase):
    def test_default_stream_is_stdout_and_each_record_is_one_json_line(self) -> None:
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured):
            logs.JsonLogger().emit("model_call", requestId="abc", target="local", succeeded=True)
        lines = captured.getvalue().splitlines()
        self.assertEqual(len(lines), 1)
        record = json.loads(lines[0])
        self.assertEqual(record["component"], "a3-router")
        self.assertEqual(record["kind"], "model_call")
        for name in logs.BASE_FIELDS:
            self.assertIn(name, record)
        self.assertRegex(record["ts"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")

    def test_schema_has_no_content_field_and_unknown_fields_are_dropped(self) -> None:
        for name in ("content", "text", "message", "prompt", "input", "instructions", "headers",
                     "authorization", "arguments", "output", "body", "error"):  # fmt: skip
            self.assertNotIn(name, logs.ALLOWED_FIELDS)
        stream = io.StringIO()
        logs.JsonLogger(stream).emit("route_result", requestId="r", content="LEAK", text="LEAK")
        self.assertNotIn("LEAK", stream.getvalue())

    def test_values_are_reduced_to_safe_scalars(self) -> None:
        stream = io.StringIO()
        logs.JsonLogger(stream).emit(
            "route_decision",
            servedModel='model "x"\nwith spaces ' + "y" * 300,
            skipped=["cloud:rate limit", {"a": 1}],
            errorType=ValueError("LEAK"),
            latencyMs=1.23456,
        )
        record = json.loads(stream.getvalue())
        self.assertLessEqual(len(record["servedModel"]), logs.MAX_STRING_CHARS)
        self.assertIsNone(re.search(r"[\s\"]", record["servedModel"]))
        self.assertEqual(record["skipped"][0], "cloud:rate_limit")
        self.assertEqual(record["errorType"], "ValueError")
        self.assertEqual(record["latencyMs"], 1.235)
        self.assertNotIn("LEAK", stream.getvalue())

    def test_unknown_kind_is_rejected_and_a_closed_stream_is_tolerated(self) -> None:
        with self.assertRaises(ValueError):
            logs.JsonLogger(io.StringIO()).emit("chat_text")
        closed = io.StringIO()
        closed.close()
        logs.JsonLogger(closed).emit("model_call")


class SynthTest(unittest.TestCase):
    EXPECTED_ORDER = [
        "response.created",
        "response.in_progress",
        "response.output_item.added",
        "response.content_part.added",
        "response.output_text.delta",
        "response.output_text.done",
        "response.content_part.done",
        "response.output_item.done",
        "response.completed",
    ]

    def test_stream_has_the_event_order_of_a_real_text_reply(self) -> None:
        body = synth.build_sse()
        self.assertTrue(body.isascii())
        blocks = [block for block in body.decode().split("\n\n") if block]
        names = [block.splitlines()[0].removeprefix("event: ") for block in blocks]
        events = fakes.parse_sse(body)
        self.assertEqual(names, self.EXPECTED_ORDER)
        self.assertEqual([e["type"] for e in events], self.EXPECTED_ORDER)
        self.assertEqual([e["sequence_number"] for e in events], list(range(9)))
        self.assertEqual(fakes.stream_text(events), synth.UNAVAILABLE_MESSAGE)
        final = events[-1]["response"]
        assert isinstance(final, dict)
        self.assertEqual(final["status"], "completed")
        self.assertEqual(final["output"][0]["content"][0]["text"], synth.UNAVAILABLE_MESSAGE)
        self.assertEqual(final["output"][0]["role"], "assistant")
        created = events[0]["response"]
        assert isinstance(created, dict)
        self.assertEqual((created["status"], created["output"]), ("in_progress", []))
        self.assertEqual(created["id"], final["id"])
        # The head of the synthetic stream passes the router's own inspection.
        self.assertEqual(
            upstreams.inspect_event(body.split(b"\n\n")[0]),
            ("response.created", synth.SYNTHETIC_MODEL),
        )

    def test_json_reply_is_a_completed_response_object(self) -> None:
        payload = json.loads(synth.build_json("custom text"))
        self.assertEqual(payload["object"], "response")
        self.assertEqual(payload["status"], "completed")
        self.assertEqual(payload["output"][0]["content"][0]["text"], "custom text")
        self.assertEqual(
            upstreams.inspect_json_body(synth.build_json()), (False, synth.SYNTHETIC_MODEL)
        )


class RewriteTest(unittest.TestCase):
    def items(self) -> list[fakes.Json]:
        return [
            fakes.user_item("Read note.txt"),
            *fakes.tool_round("call_1", "{}", "data", fakes.OPAQUE_REASONING),
            *fakes.tool_round("call_2", "{}", "data", fakes.LOCAL_REASONING),
        ]

    def test_local_body_changes_model_effort_tools_and_keeps_the_rest(self) -> None:
        body = fakes.main_request(self.items())
        out = json.loads(rewrite.build_local_body(body, "local-model"))
        self.assertEqual(out["model"], "local-model")
        self.assertEqual(out["reasoning"], {"effort": "low", "summary": "auto"})
        self.assertEqual([tool["type"] for tool in out["tools"]], ["function", "function"])
        self.assertEqual(out["instructions"], body["instructions"])
        self.assertEqual(out["stream"], True)
        # Cloud reasoning is useless to the local model; its own reasoning stays.
        kept = [i["encrypted_content"] for i in out["input"] if i["type"] == "reasoning"]
        self.assertEqual(kept, [fakes.LOCAL_REASONING])
        self.assertEqual(len(out["input"]), len(self.items()) - 1)
        # The caller's parsed body is not modified.
        self.assertEqual(body["model"], fakes.CALLER_MODEL)
        self.assertEqual(len(fakes.tools()), 3)

    def test_local_body_without_function_tools_drops_the_tool_fields(self) -> None:
        body = dict(fakes.ask("hi"), tools=[{"type": "web_search"}])
        out = json.loads(rewrite.build_local_body(body, "local-model"))
        for key in ("tools", "tool_choice", "parallel_tool_calls"):
            self.assertNotIn(key, out)
        title = json.loads(rewrite.build_local_body(fakes.title_request("hi"), "local-model"))
        self.assertEqual(title["reasoning"], {"effort": "low"})

    def test_cloud_body_is_byte_identical_when_nothing_must_change(self) -> None:
        body = fakes.main_request([fakes.user_item("hi"), *self.items()[1:3]])
        raw = json.dumps(body, indent=2).encode()
        for model in ("", fakes.CALLER_MODEL):
            self.assertIs(rewrite.build_cloud_body(raw, body, model, False, "low"), raw)

    def test_cloud_body_rewrites_model_and_drops_local_reasoning(self) -> None:
        body = fakes.main_request(self.items())
        raw = json.dumps(body).encode()
        out = json.loads(rewrite.build_cloud_body(raw, body, "cloud-x", False, "low"))
        self.assertEqual(out["model"], "cloud-x")
        kept = [i["encrypted_content"] for i in out["input"] if i["type"] == "reasoning"]
        self.assertEqual(kept, [fakes.OPAQUE_REASONING])
        self.assertEqual(len(out["tools"]), 3)
        self.assertEqual(out["reasoning"], {"effort": "medium", "summary": "auto"})

    def test_crossing_targets_drops_every_encrypted_reasoning_item(self) -> None:
        body = fakes.main_request(self.items())
        raw = json.dumps(body).encode()
        cloud = json.loads(rewrite.build_cloud_body(raw, body, "", False, "low", True))
        local = json.loads(rewrite.build_local_body(body, "local-model", True))
        for out in (cloud, local):
            self.assertEqual([i["type"] for i in out["input"]].count("reasoning"), 0)
            self.assertEqual([i["type"] for i in out["input"]].count("function_call"), 2)

    def test_auxiliary_effort_none_becomes_the_cloud_minimum(self) -> None:
        body = fakes.title_request("hi")
        raw = json.dumps(body).encode()
        out = json.loads(rewrite.build_cloud_body(raw, body, "", True, "low"))
        self.assertEqual(out["reasoning"], {"effort": "low"})
        # Only auxiliary calls are touched.
        self.assertIs(rewrite.build_cloud_body(raw, body, "", False, "low"), raw)

    def test_opaque_token_shape(self) -> None:
        self.assertTrue(rewrite.is_opaque_token(fakes.OPAQUE_REASONING))
        self.assertFalse(rewrite.is_opaque_token(fakes.LOCAL_REASONING))
        self.assertFalse(rewrite.is_opaque_token("short"))
        self.assertFalse(rewrite.is_opaque_token(None))


class UpstreamHelpersTest(unittest.TestCase):
    def test_forward_headers(self) -> None:
        caller = [
            ("Host", "127.0.0.1:1"), ("Connection", "keep-alive"), ("Content-Length", "5"),
            ("Accept-Encoding", "gzip"), ("Authorization", "Bearer x"), ("session_id", "api-1"),
            ("ChatGPT-Account-ID", "acct"), ("originator", "codex_cli_rs"), ("X-Other", "1"),
        ]  # fmt: skip
        cloud = dict(upstreams.forward_headers(caller, local=False))
        self.assertEqual(
            cloud,
            {"Authorization": "Bearer x", "session_id": "api-1", "ChatGPT-Account-ID": "acct",
             "originator": "codex_cli_rs", "X-Other": "1"},
        )  # fmt: skip
        local = dict(upstreams.forward_headers(caller, local=True))
        self.assertEqual(local, {"session_id": "api-1", "X-Other": "1"})

    def test_endpoint_parsing(self) -> None:
        cloud = upstreams.Endpoint.parse("https://chatgpt.com/backend-api/codex")
        self.assertEqual((cloud.scheme, cloud.host, cloud.port), ("https", "chatgpt.com", 443))
        self.assertEqual(
            (cloud.base_path, cloud.host_header), ("/backend-api/codex", "chatgpt.com")
        )
        local = upstreams.local_endpoint(config.load_settings({}))
        self.assertEqual(
            (local.port, local.base_path, local.host_header), (11434, "", "127.0.0.1:11434")
        )

    def test_tags_must_list_the_configured_model(self) -> None:
        body = json.dumps({"models": [{"name": "a:1", "model": "a:1"}, {"name": "b:latest"}]})
        self.assertTrue(upstreams.tags_list_model(body.encode(), "a:1"))
        self.assertTrue(upstreams.tags_list_model(body.encode(), "b"))
        self.assertFalse(upstreams.tags_list_model(body.encode(), "a:2"))
        self.assertFalse(upstreams.tags_list_model(b"not json", "a:1"))
        self.assertFalse(upstreams.tags_list_model(b"[]", "a:1"))
        self.assertFalse(upstreams.tags_list_model(b'{"models": 5}', "a:1"))

    def test_event_and_body_inspection(self) -> None:
        created = fakes.ok_stream("m-1", "hi")[0]
        self.assertEqual(upstreams.inspect_event(created), ("response.created", "m-1"))
        self.assertEqual(upstreams.inspect_event(b"event: error\ndata: not json"), ("error", ""))
        self.assertEqual(upstreams.inspect_event(b": comment"), ("", ""))
        self.assertEqual(upstreams.inspect_json_body(b'{"model":"m","error":null}'), (False, "m"))
        self.assertEqual(upstreams.inspect_json_body(b'{"error":{"code":"x"}}'), (True, ""))
        self.assertEqual(upstreams.inspect_json_body(b"<html>"), (True, ""))

    def test_failure_scanner_finds_a_marker_split_across_chunks(self) -> None:
        scanner = upstreams.FailureScanner()
        scanner.feed(b"event: response.output_text.delta\ndata: {}\n\nevent: respon")
        self.assertFalse(scanner.failed)
        scanner.feed(b"se.failed\ndata: {}\n\n")
        self.assertTrue(scanner.failed)

    def test_error_text_holds_kind_status_and_type_only(self) -> None:
        error = upstreams.UpstreamError("http_status", 503, OSError("LEAK detail"))
        self.assertEqual(str(error), "http_status status=503 cause=OSError")
        self.assertNotIn("LEAK", repr(error))


class AdminAddressTest(unittest.TestCase):
    def test_only_loopback_addresses_pass(self) -> None:
        for address in ("127.0.0.1", "127.8.9.10", "::1", "::ffff:127.0.0.1"):
            self.assertTrue(is_loopback_address(address), address)
        for address in ("10.0.0.5", "192.168.1.2", "100.64.0.1", "8.8.8.8", "::ffff:10.0.0.1",
                        "fe80::1%en0", "2001:db8::1", "", "localhost", "0.0.0.0"):  # fmt: skip
            self.assertFalse(is_loopback_address(address), address)

    def test_forwarded_requests_are_refused_even_from_loopback(self) -> None:
        self.assertTrue(admin_allowed("127.0.0.1", ["Host", "Content-Type"]))
        self.assertFalse(admin_allowed("127.0.0.1", ["Host", "X-Forwarded-For"]))
        self.assertFalse(admin_allowed("127.0.0.1", ["forwarded"]))
        self.assertFalse(admin_allowed("10.1.2.3", ["Host"]))


if __name__ == "__main__":
    unittest.main()
