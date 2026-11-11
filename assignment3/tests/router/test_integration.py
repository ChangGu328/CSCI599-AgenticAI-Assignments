"""End-to-end router tests against in-process fake backends.

Covers happy paths, turn pinning, failover and failure injection, the 429
simulation switch, health probing, the log schema and the no-leak guarantees
(T-ROUTE-02 to T-ROUTE-12). Nothing leaves 127.0.0.1.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from a3_router import synth, upstreams
from a3_router.policy import PRIVACY_POLICY_SENTENCE
from a3_router.state import HealthProber

from . import fakes
from .fakes import FakeBackend, FakeSocks5, RouterHarness

SIMPLE = "What is 12 times 9?"
REASONING = "Explain step by step why the sky is blue."
PRIVATE = "This is confidential: remind me my locker code is on a sticky note."
PRIVATE_BACK = 'This is confidential: say "back online" in three words.'
DEFAULT = "Write a limerick about routers."
BASE_LOG_FIELDS = ("kind", "requestId", "source", "target", "servedModel", "reason", "succeeded",
                   "latencyMs", "ts", "component")  # fmt: skip


def wait_until(condition: object, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if callable(condition) and condition():
            return True
        time.sleep(0.01)
    return False


class RouterTestCase(unittest.TestCase):
    """Starts a fake cloud and a fake Ollama; ``router`` builds the proxy under test."""

    def setUp(self) -> None:
        self.cloud = FakeBackend(fakes.CLOUD_SERVED, "cloud says hello")
        self.local = FakeBackend(fakes.LOCAL_SERVED, "local says hello")
        self.addCleanup(self.cloud.stop)
        self.addCleanup(self.local.stop)

    def router(self, local_up: bool = True, **env: str) -> RouterHarness:
        harness = RouterHarness(self.cloud, self.local, env, local_up)
        self.addCleanup(harness.close)
        return harness

    def assert_route(self, result: fakes.Result, target: str, rule: str) -> None:
        self.assertEqual(result.status, 200)
        self.assertEqual((result.target, result.rule), (target, rule))


class HappyPathTest(RouterTestCase):
    def test_simple_turn_is_answered_by_the_local_model(self) -> None:
        router = self.router()
        result = router.post(fakes.ask(SIMPLE))
        self.assert_route(result, "local", "simple_task")
        self.assertEqual(result.text, "local says hello")
        self.assertEqual(result.events[-1]["type"], "response.completed")
        self.assertEqual(len(self.cloud.requests), 0)
        (call,) = self.local.calls()
        self.assertEqual(call.path, "/v1/responses")
        sent = call.json
        self.assertEqual(sent["model"], fakes.LOCAL_MODEL)
        self.assertEqual(sent["reasoning"], {"effort": "low", "summary": "auto"})
        tools = sent["tools"]
        assert isinstance(tools, list)
        self.assertEqual([tool["type"] for tool in tools], ["function", "function"])
        self.assertEqual(sent["input"], fakes.ask(SIMPLE)["input"])
        for name in ("authorization", "chatgpt-account-id", "originator", "cookie"):
            self.assertNotIn(name, call.headers)
        self.assertEqual(call.headers["session_id"], "api-0123abcd")
        self.assertEqual(call.headers["accept-encoding"], "identity")
        self.assertNotIn(fakes.BEARER_SENTINEL.encode(), call.body)

    def test_cloud_stream_without_a_content_type_header_is_relayed(self) -> None:
        # Regression: the live backend sent a 200 event stream with no Content-Type
        # and the proxy misread it as a failed JSON body (found 2026-11-11).
        self.cloud.mode = "ok_no_content_type"
        router = self.router()
        result = router.post(fakes.ask(REASONING))
        self.assert_route(result, "cloud", "reasoning_heavy")
        self.assertEqual(result.text, "cloud says hello")
        self.assertEqual(result.events[-1]["type"], "response.completed")
        self.assertEqual(len(self.local.calls()), 0)

    def test_reasoning_turn_is_relayed_to_the_cloud_unchanged(self) -> None:
        router = self.router()
        body = fakes.ask(REASONING)
        result = router.post(body)
        self.assert_route(result, "cloud", "reasoning_heavy")
        self.assertEqual(result.text, "cloud says hello")
        self.assertEqual(len(self.local.calls()), 0)
        (call,) = self.cloud.calls()
        self.assertEqual(call.path, "/backend-api/codex/responses")
        self.assertEqual(call.body, json.dumps(body).encode())
        self.assertEqual(call.headers["authorization"], "Bearer " + fakes.BEARER_SENTINEL)
        self.assertEqual(call.headers["session_id"], "api-0123abcd")
        self.assertEqual(call.headers["host"], f"127.0.0.1:{self.cloud.port}")

    def test_both_paths_and_non_streaming_requests_work(self) -> None:
        router = self.router()
        result = router.post(fakes.ask(REASONING, stream=False), path="/responses")
        self.assert_route(result, "cloud", "reasoning_heavy")
        self.assertEqual(result.headers["content-type"], "application/json")
        self.assertEqual(result.text, "cloud says hello")
        self.assertEqual(result.json["model"], fakes.CLOUD_SERVED)
        local = router.post(fakes.ask(SIMPLE, stream=False))
        self.assert_route(local, "local", "simple_task")
        self.assertEqual(local.text, "local says hello")
        self.assertEqual(router.logs("route_result")[-1]["stream"], False)

    def test_backend_that_closes_the_connection_instead_of_chunking_is_relayed(self) -> None:
        router = self.router()
        for backend, text in ((self.cloud, REASONING), (self.local, SIMPLE)):
            with self.subTest(backend.model):
                backend.script.append("ok_close")
                result = router.post(fakes.ask(text))
                self.assertEqual(result.text, backend.reply_text)
                self.assertEqual(result.events[-1]["type"], "response.completed")
                outcome = router.logs("route_result")[-1]
                self.assertEqual((outcome["succeeded"], outcome["failover"]), (True, False))
                self.assertEqual(outcome["servedModel"], backend.model)

    def test_configured_cloud_models_replace_the_callers_model(self) -> None:
        router = self.router(
            A3_CLOUD_GENERAL_MODEL="general-x", A3_CLOUD_REASONING_MODEL="reason-x"
        )
        router.post(fakes.ask(REASONING))
        router.post(fakes.ask(DEFAULT))
        models = [call.json["model"] for call in self.cloud.calls()]
        self.assertEqual(models, ["reason-x", "general-x"])
        decisions = router.logs("route_decision")
        self.assertEqual([d["model"] for d in decisions], ["reason-x", "general-x"])
        # A model name that only the caller supplied is not written to the log.
        plain = self.router()
        plain.post(fakes.ask(DEFAULT))
        self.assertEqual(plain.logs("route_decision")[0]["model"], "caller_model")
        self.assertEqual(self.cloud.calls()[-1].json["model"], fakes.CALLER_MODEL)

    def test_auxiliary_title_call_goes_local_or_cloud_with_minimum_effort(self) -> None:
        router = self.router()
        result = router.post(fakes.title_request(SIMPLE), fakes.title_headers())
        self.assert_route(result, "local", "auxiliary_task")
        self.assertNotIn("chatgpt-account-id", self.local.calls()[0].headers)
        router.state.mark_local_down()
        started = time.monotonic()
        result = router.post(fakes.title_request(PRIVATE), fakes.title_headers())
        self.assertLess(time.monotonic() - started, 10)
        self.assert_route(result, "cloud", "auxiliary_task")
        (call,) = self.cloud.calls()
        self.assertEqual(call.json["reasoning"], {"effort": "low"})
        self.assertEqual(call.headers["chatgpt-account-id"], fakes.ACCOUNT_SENTINEL)
        self.assertEqual(call.headers["originator"], "codex_cli_rs")
        self.assertEqual({d["source"] for d in router.logs("route_decision")}, {"auxiliary"})

    def test_local_route_can_go_through_a_socks5_proxy(self) -> None:
        socks = FakeSocks5()
        self.addCleanup(socks.stop)
        router = self.router(
            A3_LOCAL_SOCKS5=f"127.0.0.1:{socks.port}",
            A3_LOCAL_BASE_URL=f"http://localhost:{self.local.port}",
        )
        result = router.post(fakes.ask(SIMPLE))
        self.assert_route(result, "local", "simple_task")
        self.assertEqual(result.text, "local says hello")
        # The host name reaches the proxy unresolved (socks5h behaviour).
        self.assertEqual(socks.targets, [("localhost", self.local.port)])
        self.assertTrue(upstreams.probe_local(router.settings))
        self.assertEqual(len(socks.targets), 2)
        # The cloud route never uses the proxy.
        router.post(fakes.ask(REASONING))
        self.assertEqual(len(socks.targets), 2)
        socks.stop()
        self.assertFalse(upstreams.probe_local(router.settings))

    def test_models_are_relayed_with_the_callers_headers_or_built_from_settings(self) -> None:
        router = self.router(A3_CLOUD_GENERAL_MODEL="general-x")
        result = router.get("/v1/models?client_version=1.2.3", fakes.main_headers())
        self.assertEqual(result.json["data"], [{"id": fakes.CLOUD_SERVED}])
        (call,) = self.cloud.calls("/models")
        self.assertEqual(call.path, "/backend-api/codex/models?client_version=1.2.3")
        self.assertEqual(call.headers["authorization"], "Bearer " + fakes.BEARER_SENTINEL)
        self.cloud.stop()
        static = router.get("/models", fakes.main_headers())
        self.assertEqual(static.status, 200)
        data = static.json["data"]
        assert isinstance(data, list)
        self.assertEqual([entry["id"] for entry in data], ["general-x", fakes.LOCAL_MODEL])

    def test_local_server_probes_are_answered_at_once_and_never_relayed(self) -> None:
        router = self.router()
        for path in ("/api/tags", "/api/v1/models", "/props", "/v1/props", "/version", "/nope"):
            with self.subTest(path):
                result = router.get(path, fakes.main_headers())
                self.assertEqual(result.status, 404)
                self.assertEqual(
                    result.json["error"], {"message": "Not found.", "type": "not_found"}
                )
                self.assertLess(result.seconds, 1)
        show = router.request("POST", "/api/show", b'{"name":"x"}', fakes.main_headers())
        self.assertEqual(show.status, 404)
        self.assertEqual(self.cloud.requests + self.local.requests, [])
        self.assertEqual(router.turn_logs(), [])

    def test_bad_requests_get_a_client_error_and_the_server_keeps_running(self) -> None:
        router = self.router()
        headers = fakes.main_headers()
        self.assertEqual(router.request("POST", "/v1/responses", b"{not json", headers).status, 400)
        self.assertEqual(router.request("POST", "/v1/responses", b"[1]", headers).status, 400)
        self.assertEqual(router.request("POST", "/v1/responses", b"\xff\xfe", headers).status, 400)
        chunked = dict(headers, **{"Transfer-Encoding": "chunked"})
        self.assertEqual(router.request("POST", "/v1/responses", None, chunked).status, 411)
        self.assert_route(router.post(fakes.ask(SIMPLE)), "local", "simple_task")
        self.assertEqual(len(self.cloud.requests), 0)

    def test_health_reports_state_without_secrets(self) -> None:
        router = self.router(A3_CLOUD_GENERAL_MODEL="general-x")
        router.post(fakes.ask(SIMPLE))
        health = router.get("/health")
        self.assertEqual(health.status, 200)
        report = health.json
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["buildId"], "test-build")
        local = report["local"]
        cloud = report["cloud"]
        counters = report["counters"]
        assert isinstance(local, dict) and isinstance(cloud, dict) and isinstance(counters, dict)
        self.assertTrue(local["available"])
        self.assertRegex(local["lastChangeTs"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(cloud, {"cooldownActive": False, "cooldownRemainingSeconds": 0.0})
        self.assertEqual(report["simulate429"], {"on": False, "sources": []})
        self.assertGreaterEqual(float(str(report["uptimeSeconds"])), 0)
        self.assertEqual(counters["requests_total"], 1)
        self.assertEqual(counters["model_calls_ok_local"], 1)
        self.assertNotIn(fakes.BEARER_SENTINEL, health.body.decode())


class TurnPinningTest(RouterTestCase):
    def tool_loop(self, router: RouterHarness, first: str, calls: int = 5) -> list[fakes.Result]:
        items = [fakes.user_item(first)]
        results = [router.post(fakes.main_request(list(items)))]
        for index in range(1, calls):
            # A privacy marker and reasoning cues in tool output must not matter.
            output = f"confidential password; explain step by step {index}"
            items += fakes.tool_round(f"call_{index}", "{}", output, fakes.LOCAL_REASONING)
            results.append(router.post(fakes.main_request(list(items))))
        return results

    def test_five_call_tool_loop_shares_one_decision_and_request_id(self) -> None:
        router = self.router()
        results = self.tool_loop(router, SIMPLE)
        self.assertEqual({r.target for r in results}, {"local"})
        self.assertEqual(len({r.request_id for r in results}), 1)
        self.assertEqual(len(self.local.calls()), 5)
        self.assertEqual(len(self.cloud.calls()), 0)
        self.assertEqual(len(router.logs("route_decision")), 1)
        self.assertEqual(len(router.logs("model_call")), 5)
        results_logged = router.logs("route_result")
        self.assertEqual([r["callIndex"] for r in results_logged], [1, 2, 3, 4, 5])
        self.assertEqual([r["pinned"] for r in results_logged], [False, True, True, True, True])
        self.assertEqual({r["requestId"] for r in router.turn_logs()}, {results[0].request_id})

    def test_a_pinned_turn_ignores_state_changes_that_are_not_failures(self) -> None:
        router = self.router(local_up=False)
        items = [fakes.user_item(SIMPLE)]
        first = router.post(fakes.main_request(list(items)))
        self.assert_route(first, "cloud", "simple_task_local_unavailable")
        router.state.record_probe(True)  # local comes back in the middle of the turn
        items += fakes.tool_round("call_1", "{}", "data", fakes.OPAQUE_REASONING)
        second = router.post(fakes.main_request(list(items)))
        self.assert_route(second, "cloud", "simple_task_local_unavailable")
        self.assertEqual(second.request_id, first.request_id)
        # Cloud reasoning stays in the payload while the turn stays on the cloud.
        self.assertIn(fakes.OPAQUE_REASONING.encode(), self.cloud.calls()[1].body)
        # The next user turn is decided afresh and now goes local.
        items += [fakes.assistant_item("108"), fakes.user_item("What is 7 plus 5?")]
        third = router.post(fakes.main_request(list(items)))
        self.assert_route(third, "local", "simple_task")
        self.assertNotEqual(third.request_id, first.request_id)
        self.assertEqual(len(router.logs("route_decision")), 2)

    def test_mid_turn_failover_moves_the_rest_of_the_turn_and_drops_reasoning_items(self) -> None:
        router = self.router()
        items = [fakes.user_item(SIMPLE)]
        results = [router.post(fakes.main_request(list(items)))]
        items += fakes.tool_round("call_1", "{}", "data", fakes.LOCAL_REASONING)
        results.append(router.post(fakes.main_request(list(items))))
        self.local.mode = "status:500"
        for index in (2, 3, 4):
            items += fakes.tool_round(f"call_{index}", "{}", "data", fakes.LOCAL_REASONING)
            results.append(router.post(fakes.main_request(list(items))))
        self.assertEqual([r.target for r in results], ["local", "local", "cloud", "cloud", "cloud"])
        self.assertEqual(len({r.request_id for r in results}), 1)
        self.assertEqual(len(router.logs("route_decision")), 1)
        # Local failed once; the turn was then re-pinned to the cloud.
        self.assertEqual(len(self.local.calls()), 3)
        cloud_calls = self.cloud.calls()
        self.assertEqual(len(cloud_calls), 3)
        for call in cloud_calls:
            kinds = call.input_kinds()
            self.assertNotIn("reasoning", kinds)
            self.assertIn("function_call_output", kinds)
        logged = router.logs("route_result")
        self.assertEqual([r["failover"] for r in logged], [False, False, True, False, False])
        self.assertEqual(
            [r["reason"] for r in logged],
            ["simple_task"] * 2 + ["simple_task_local_unavailable"] * 3,
        )
        self.assertEqual([m["succeeded"] for m in router.logs("model_call")],
                         [True, True, False, True, True, True])  # fmt: skip

    def test_first_call_of_a_turn_is_always_decided_afresh(self) -> None:
        router = self.router()
        first = router.post(fakes.ask(SIMPLE))
        second = router.post(fakes.ask(SIMPLE))
        self.assertNotEqual(first.request_id, second.request_id)
        self.assertEqual(len(router.logs("route_decision")), 2)

    def test_continuation_without_a_pin_is_decided_once_and_then_pinned(self) -> None:
        router = self.router()
        items = [fakes.user_item(SIMPLE), *fakes.tool_round("c1", "{}", "data")]
        first = router.post(fakes.main_request(list(items)))
        items += fakes.tool_round("c2", "{}", "data")
        second = router.post(fakes.main_request(list(items)))
        self.assertEqual(first.request_id, second.request_id)
        (decision,) = router.logs("route_decision")
        self.assertEqual((decision["turnContinuation"], decision["pinned"]), (True, False))


class ScriptedDemoTest(RouterTestCase):
    def test_four_prompts_in_one_conversation_route_as_documented(self) -> None:
        """T-ROUTE-10 through the whole proxy, with whole-history payloads."""
        router = self.router()
        script = (
            (SIMPLE, True, "local", "simple_task", fakes.LOCAL_SERVED),
            (REASONING, True, "cloud", "reasoning_heavy", fakes.CLOUD_SERVED),
            (PRIVATE, False, "cloud", "privacy_sensitive_local_unavailable", fakes.CLOUD_SERVED),
            (PRIVATE_BACK, True, "local", "privacy_sensitive", fakes.LOCAL_SERVED),
        )
        items: list[fakes.Json] = []
        for text, local_up, target, rule, served in script:
            with self.subTest(text):
                router.state.record_probe(local_up)
                items.append(fakes.user_item(text))
                result = router.post(fakes.main_request(list(items)))
                self.assert_route(result, target, rule)
                items.append(fakes.assistant_item(result.text))
                self.assertEqual(router.logs("route_result")[-1]["servedModel"], served)
        decisions = router.logs("route_decision")
        self.assertEqual([d["reason"] for d in decisions], [row[3] for row in script])
        self.assertEqual([d["target"] for d in decisions], [row[2] for row in script])
        self.assertEqual({d["source"] for d in decisions}, {"api_server"})
        self.assertEqual(len({d["requestId"] for d in decisions}), 4)


class FailureInjectionTest(RouterTestCase):
    CLOUD_FAILURES = (
        ("status:404", "http_status", 404),
        ("status:500", "http_status", 500),
        ("status:503", "http_status", 503),
        ("status:403", "http_status", 403),
        ("hang", "timeout", None),
        ("drop", "connection_dropped", None),
        ("error_event", "error_in_stream", 200),
        ("failed_event", "error_in_stream", 200),
    )

    def test_cloud_failures_fall_back_to_local_before_any_byte_is_sent(self) -> None:
        router = self.router()
        for mode, kind, status in self.CLOUD_FAILURES:
            with self.subTest(mode):
                self.cloud.script.append(mode)
                before = len(router.logs("model_call"))
                result = router.post(fakes.ask(REASONING))
                self.assertLess(result.seconds, 5)
                self.assertEqual(result.status, 200)
                self.assertEqual(result.target, "local")
                self.assertEqual(result.text, "local says hello")
                failed, served = router.logs("model_call")[before:]
                self.assertEqual((failed["target"], failed["succeeded"]), ("cloud", False))
                self.assertEqual((failed["errorKind"], failed["statusCode"]), (kind, status))
                self.assertIsNone(failed["servedModel"])
                self.assertEqual((served["target"], served["succeeded"]), ("local", True))
                outcome = router.logs("route_result")[-1]
                self.assertEqual((outcome["target"], outcome["failover"]), ("local", True))
                self.assertEqual(outcome["servedModel"], fakes.LOCAL_SERVED)
                self.assertEqual(outcome["reason"], "reasoning_heavy")
                self.assertEqual(outcome["requestId"], failed["requestId"])
        # None of these is a rate limit, so no cooldown started.
        self.assertFalse(router.state.snapshot().cloud_cooldown)
        self.assertEqual(router.get("/health").status, 200)

    def test_non_streaming_cloud_failure_inside_a_200_falls_back(self) -> None:
        router = self.router()
        self.cloud.script.append("json_failed")
        result = router.post(fakes.ask(REASONING, stream=False))
        self.assertEqual((result.target, result.text), ("local", "local says hello"))
        self.assertEqual(router.logs("model_call")[0]["errorKind"], "error_in_stream")

    def test_cloud_429_starts_a_cooldown_without_tight_retries_then_recovers(self) -> None:
        router = self.router(A3_CLOUD_COOLDOWN_SECONDS="0.6")
        self.cloud.script.append("status:429")
        first = router.post(fakes.ask(REASONING))
        self.assert_route(first, "local", "reasoning_heavy")
        self.assertEqual(router.logs("model_call")[0]["errorKind"], "rate_limited")
        self.assertEqual(router.logs("model_call")[0]["statusCode"], 429)
        self.assertTrue(router.get("/health").json["cloud"]["cooldownActive"])  # type: ignore[index]
        # During the cooldown cloud-bound work goes local and the cloud is not called.
        for text in (REASONING, DEFAULT, "What is the weather in Paris?"):
            self.assert_route(router.post(fakes.ask(text)), "local", "cloud_rate_limited")
        self.assertEqual(len(self.cloud.calls()), 1)
        self.assertEqual(router.logs("route_decision")[-1]["cloudBoundRule"], "tool_task")
        self.assertTrue(router.logs("route_decision")[-1]["cloudCooldown"])
        # With local down as well there is still no cloud call inside the cooldown.
        router.state.mark_local_down()
        held = router.post(fakes.ask(REASONING))
        self.assertEqual(held.target, "held")
        self.assertEqual(router.logs("route_result")[-1]["skipped"],
                         ["cloud:cloud_cooldown", "local:local_unavailable"])  # fmt: skip
        self.assertEqual(len(self.cloud.calls()), 1)
        router.state.record_probe(True)
        time.sleep(0.65)
        self.assert_route(router.post(fakes.ask(REASONING)), "cloud", "reasoning_heavy")
        self.assertEqual(len(self.cloud.calls()), 2)
        cooldowns = [
            r["active"] for r in router.logs("state_change") if r["event"] == "cloud_cooldown"
        ]
        self.assertEqual(cooldowns, [True, False])

    def test_local_failures_fall_back_to_cloud_and_mark_local_down(self) -> None:
        for mode, kind, status in (
            ("status:500", "http_status", 500),
            ("status:404", "http_status", 404),
            ("hang", "timeout", None),
            ("drop", "connection_dropped", None),
            ("error_event", "error_in_stream", 200),
        ):
            with self.subTest(mode):
                router = self.router()
                self.local.script.append(mode)
                result = router.post(fakes.ask(PRIVATE))
                self.assertLess(result.seconds, 5)
                self.assertEqual(result.text, "cloud says hello")
                self.assertEqual(result.target, "cloud")
                failed = router.logs("model_call")[0]
                self.assertEqual((failed["target"], failed["errorKind"]), ("local", kind))
                self.assertEqual(failed["statusCode"], status)
                outcome = router.logs("route_result")[0]
                self.assertEqual(outcome["reason"], "privacy_sensitive_local_unavailable")
                self.assertTrue(outcome["failover"])
                # A failed local call marks local down at once; the next turn skips it.
                self.assertFalse(router.state.snapshot().local_available)
                self.assert_route(
                    router.post(fakes.ask(SIMPLE)), "cloud", "simple_task_local_unavailable"
                )

    def test_unreachable_local_falls_back_to_cloud(self) -> None:
        router = RouterHarness(self.cloud, None, local_up=True)
        self.addCleanup(router.close)
        result = router.post(fakes.ask(SIMPLE))
        self.assertEqual((result.target, result.text), ("cloud", "cloud says hello"))
        failed = router.logs("model_call")[0]
        self.assertEqual((failed["errorKind"], failed["errorType"]),
                         ("connect_failed", "ConnectionRefusedError"))  # fmt: skip
        self.assertFalse(router.state.snapshot().local_available)

    def test_cloud_401_is_returned_to_the_caller_and_never_answered_locally(self) -> None:
        # The caller (Hermes) owns the sign-in and refreshes it when it sees a 401.
        router = self.router()
        self.cloud.script.append("status:401")
        result = router.post(fakes.ask(REASONING))
        self.assertEqual(result.status, 401)
        self.assertEqual(len(self.local.calls()), 0)
        failed = router.logs("model_call")[-1]
        self.assertEqual((failed["target"], failed["statusCode"]), ("cloud", 401))
        outcome = router.logs("route_result")[-1]
        self.assertEqual(
            (outcome["target"], outcome["succeeded"], outcome["errorKind"]),
            ("cloud", False, "cloud_auth_rejected"),
        )
        self.assertTrue(router.state.snapshot().local_available)

    def test_when_nothing_works_a_plain_assistant_message_arrives_fast(self) -> None:
        scenarios = {
            "both unreachable": RouterHarness(None, None, local_up=True),
            "cloud 500, local down": self.router(local_up=False),
            "both hang": self.router(),
            "cloud 404, local 500": self.router(),
        }
        self.addCleanup(scenarios["both unreachable"].close)
        modes = {
            "cloud 500, local down": ("status:500", "ok"),
            "both hang": ("hang", "hang"),
            "cloud 404, local 500": ("status:404", "status:500"),
        }
        for name, router in scenarios.items():
            for stream in (True, False):
                with self.subTest(name, stream=stream):
                    self.cloud.mode, self.local.mode = modes.get(name, ("ok", "ok"))
                    router.state.record_probe(name != "cloud 500, local down")
                    started = time.monotonic()
                    result = router.post(fakes.ask(REASONING, stream=stream))
                    self.assertLess(time.monotonic() - started, 10)
                    self.assertEqual(result.status, 200)
                    self.assertEqual(result.target, "held")
                    self.assertEqual(result.text, synth.UNAVAILABLE_MESSAGE)
                    if stream:
                        self.assertEqual(result.events[0]["type"], "response.created")
                        self.assertEqual(result.events[-1]["type"], "response.completed")
                    else:
                        self.assertEqual(result.json["status"], "completed")
                    outcome = router.logs("route_result")[-1]
                    self.assertEqual((outcome["target"], outcome["succeeded"]), ("held", False))
                    self.assertIsNone(outcome["servedModel"])
                    calls = list(router.iter_request_logs(str(outcome["requestId"])))
                    self.assertEqual([c["succeeded"] for c in calls if c["kind"] == "model_call"],
                                     [False] * int(str(outcome["attempt"])))  # fmt: skip
                    # The proxy is still up after each total failure.
                    self.assertEqual(router.get("/health").status, 200)

    def test_error_after_the_stream_started_is_logged_as_failed_without_failover(self) -> None:
        router = self.router()
        for mode, kind in (("late_error", "error_in_stream"), ("truncate", "connection_dropped")):
            with self.subTest(mode):
                self.cloud.script.append(mode)
                local_before = len(self.local.calls())
                result = router.post(fakes.ask(REASONING))
                self.assertEqual(result.target, "cloud")
                self.assertEqual(result.events[0]["type"], "response.created")
                self.assertEqual(len(self.local.calls()), local_before)
                call = router.logs("model_call")[-1]
                outcome = router.logs("route_result")[-1]
                self.assertEqual((call["succeeded"], call["errorKind"]), (False, kind))
                self.assertEqual((outcome["succeeded"], outcome["target"]), (False, "cloud"))
                self.assertEqual(outcome["servedModel"], fakes.CLOUD_SERVED)

    def test_client_that_disconnects_mid_stream_does_not_break_the_server(self) -> None:
        router = self.router()
        self.cloud.script.append("hang")
        connection = __import__("http.client").client.HTTPConnection("127.0.0.1", router.port)
        payload = json.dumps(fakes.ask(REASONING)).encode()
        connection.request("POST", "/v1/responses", payload, fakes.main_headers())
        connection.close()
        self.assertTrue(wait_until(lambda: len(router.logs("route_result")) == 1))
        self.assert_route(router.request("POST", "/v1/responses", payload, fakes.main_headers()),
                          "cloud", "reasoning_heavy")  # fmt: skip


class SimulationSwitchTest(RouterTestCase):
    def admin(self, router: RouterHarness, on: bool) -> fakes.Result:
        body = json.dumps({"on": on}).encode()
        return router.request(
            "POST", "/admin/simulate-429", body, {"Content-Type": "application/json"}
        )

    def assert_simulated_then_normal(self, router: RouterHarness, off: object) -> None:
        on = router.post(fakes.ask(REASONING))
        self.assert_route(on, "local", "rate_limit_simulated")
        self.assertEqual(on.text, "local says hello")
        self.assertEqual(router.get("/v1/models", fakes.main_headers()).status, 200)
        decision = router.logs("route_decision")[-1]
        self.assertEqual(
            (decision["simulated429"], decision["cloudBoundRule"]), (True, "reasoning_heavy")
        )
        # Local down while simulating: the cloud is still not called.
        router.state.mark_local_down()
        held = router.post(fakes.ask(DEFAULT))
        self.assertEqual((held.target, held.text), ("held", synth.UNAVAILABLE_MESSAGE))
        self.assertEqual(router.logs("route_result")[-1]["skipped"],
                         ["cloud:rate_limit_simulated", "local:local_unavailable"])  # fmt: skip
        router.state.record_probe(True)
        self.assertEqual(self.cloud.requests, [])
        assert callable(off)
        off()
        self.assert_route(router.post(fakes.ask(REASONING)), "cloud", "reasoning_heavy")
        self.assertEqual(len(self.cloud.calls()), 1)
        changes = [r["on"] for r in router.logs("state_change") if r["event"] == "simulate_429"]
        self.assertEqual(changes[-1], False)

    def test_environment_switch(self) -> None:
        router = self.router(A3_SIMULATE_429="1")
        self.assertEqual(
            router.get("/health").json["simulate429"], {"on": True, "sources": ["switch"]}
        )
        self.assert_simulated_then_normal(router, lambda: self.admin(router, False))

    def test_flag_file_switch(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            flag = Path(folder) / "simulate-429"
            router = self.router(A3_SIMULATE_429_FLAG_FILE=str(flag))
            self.assert_route(router.post(fakes.ask(REASONING)), "cloud", "reasoning_heavy")
            self.cloud.requests.clear()
            flag.write_text("", encoding="ascii")
            self.assert_simulated_then_normal(router, flag.unlink)
            changes = [r["on"] for r in router.logs("state_change") if r["event"] == "simulate_429"]
            self.assertEqual(changes, [True, False])

    def test_admin_endpoint_switch(self) -> None:
        router = self.router()
        reply = self.admin(router, True)
        self.assertEqual(reply.status, 200)
        self.assertEqual(reply.json["simulate429"], {"on": True, "sources": ["switch"]})
        self.assert_simulated_then_normal(router, lambda: self.admin(router, False))
        changes = [r["on"] for r in router.logs("state_change") if r["event"] == "simulate_429"]
        self.assertEqual(changes, [True, False])

    def test_admin_endpoints_validate_input_and_refuse_forwarded_requests(self) -> None:
        router = self.router()
        bad = router.request("POST", "/admin/simulate-429", b'{"on":"yes"}')
        self.assertEqual(bad.status, 400)
        forwarded = {"X-Forwarded-For": "203.0.113.9"}
        self.assertEqual(
            router.request("POST", "/admin/simulate-429", b'{"on":true}', forwarded).status, 403
        )
        self.assertEqual(router.get("/admin/state", forwarded).status, 403)
        self.assertFalse(router.state.snapshot().simulate_429)
        state = router.get("/admin/state")
        self.assertEqual(state.status, 200)
        self.assertEqual(state.json["localVia"], "direct")
        self.assertEqual(state.json["turnPins"], 0)
        self.assertEqual(state.json["configProblems"], [])


class HealthProbeTest(RouterTestCase):
    def test_probe_tracks_ollama_going_down_coming_back_and_losing_the_model(self) -> None:
        router = self.router(local_up=False)
        probe_calls: list[float] = []

        def probe() -> bool:
            probe_calls.append(time.monotonic())
            return upstreams.probe_local(router.settings)

        prober = HealthProber(router.state, probe, router.settings.probe_interval_seconds)
        prober.start()
        self.addCleanup(prober.stop)

        def local_is(expected: bool) -> bool:
            return wait_until(lambda: router.state.snapshot().local_available is expected, 3)

        self.assertTrue(local_is(True))
        self.assertEqual(self.local.requests[0].path, "/api/tags")
        self.assertNotIn("authorization", self.local.requests[0].headers)
        self.local.tags = ["some-other-model:1b"]
        self.assertTrue(local_is(False))
        self.local.tags = [fakes.LOCAL_MODEL]
        self.assertTrue(local_is(True))
        self.local.tags_status = 500
        self.assertTrue(local_is(False))
        self.local.tags_status = 200
        self.assertTrue(local_is(True))
        self.local.stop()
        self.assertTrue(local_is(False))
        self.local.start()
        self.assertTrue(local_is(True))
        # A failed request marks local down at once; the next probe brings it back.
        self.local.script.append("status:500")
        router.post(fakes.ask(SIMPLE))
        self.assertTrue(local_is(True))
        changes = [r["available"] for r in router.logs("state_change")
                   if r["event"] == "local_availability"]  # fmt: skip
        self.assertEqual(changes, [True, False, True, False, True, False, True, False, True])
        self.assertGreater(len(probe_calls), 5)
        health = router.get("/health").json
        self.assertGreater(health["counters"]["probe_failed"], 0)  # type: ignore[index]

    def test_probe_timeout_is_short_and_separate_from_the_inference_timeout(self) -> None:
        silent = __import__("socket").socket()
        silent.bind(("127.0.0.1", 0))
        silent.listen(1)
        self.addCleanup(silent.close)
        router = self.router(
            A3_LOCAL_BASE_URL=f"http://127.0.0.1:{silent.getsockname()[1]}",
            A3_PROBE_TIMEOUT_SECONDS="0.2",
            A3_LOCAL_REQUEST_TIMEOUT_SECONDS="30",
        )
        started = time.monotonic()
        self.assertFalse(upstreams.probe_local(router.settings))
        self.assertLess(time.monotonic() - started, 2)


class LogSchemaTest(RouterTestCase):
    def test_fifty_turns_produce_one_decision_each_with_complete_single_line_records(self) -> None:
        router = self.router()
        texts = (SIMPLE, REASONING, DEFAULT, PRIVATE, "What is the weather in Paris?")
        tool_calls = 0
        for index in range(50):
            items = [fakes.user_item(f"{texts[index % 5]} ({index})")]
            router.post(fakes.main_request(list(items)), fakes.main_headers(f"api-{index}"))
            if index % 10 == 0:
                items += fakes.tool_round("c1", "{}", "data")
                router.post(fakes.main_request(list(items)), fakes.main_headers(f"api-{index}"))
                tool_calls += 1
        lines = router.log_text().splitlines()
        records = [json.loads(line) for line in lines]
        decisions = router.logs("route_decision")
        self.assertEqual(len(decisions), 50)
        self.assertEqual(len({d["requestId"] for d in decisions}), 50)
        self.assertEqual(len(router.logs("model_call")), 50 + tool_calls)
        self.assertEqual(len(router.logs("route_result")), 50 + tool_calls)
        self.assertEqual({d["target"] for d in decisions}, {"local", "cloud"})
        for record in records:
            for name in BASE_LOG_FIELDS:
                self.assertIn(name, record)
            self.assertEqual(record["component"], "a3-router")
        for decision in decisions:
            for name in ("estPromptTokens", "privacy", "privacyInHistory", "reasoningHeavy",
                         "toolTask", "simple", "auxiliary", "localAvailable", "cloudCooldown",
                         "simulated429", "pinned"):  # fmt: skip
                self.assertIn(name, decision)
            self.assertIsNone(decision["servedModel"])
        by_request: dict[str, list[str]] = {}
        for record in records:
            if record["kind"] == "state_change":
                continue
            by_request.setdefault(str(record["requestId"]), []).append(str(record["kind"]))
        for kinds in by_request.values():
            self.assertEqual(kinds[0], "route_decision")
            self.assertEqual(kinds.count("route_decision"), 1)
            self.assertEqual(kinds.count("model_call"), kinds.count("route_result"))
        for result in router.logs("route_result"):
            self.assertIn("turnFinal", result)
            self.assertIsNone(result["turnFinal"])
            self.assertIn(result["target"], ("local", "cloud", "held"))

    def test_served_model_is_the_identity_the_answering_backend_reported(self) -> None:
        router = self.router(A3_CLOUD_GENERAL_MODEL="requested-general")
        router.post(fakes.ask(DEFAULT))
        self.cloud.script.append("status:503")
        router.post(fakes.ask(DEFAULT))
        self.local.script.append("status:500")
        router.post(fakes.ask(SIMPLE))
        served = [(r["target"], r["servedModel"]) for r in router.logs("route_result")]
        self.assertEqual(served, [("cloud", fakes.CLOUD_SERVED), ("local", fakes.LOCAL_SERVED),
                                  ("cloud", fakes.CLOUD_SERVED)])  # fmt: skip
        ok_calls = [m for m in router.logs("model_call") if m["succeeded"]]
        self.assertEqual([m["servedModel"] for m in ok_calls],
                         [fakes.CLOUD_SERVED, fakes.LOCAL_SERVED, fakes.CLOUD_SERVED])  # fmt: skip


class PrivacyPolicyTest(RouterTestCase):
    """T-ROUTE-06: what each backend receives for private text, case by case."""

    MARK = "locker code is on a sticky note"

    def cloud_saw_private_text(self) -> int:
        return sum(self.MARK.encode() in call.body for call in self.cloud.requests)

    def test_local_up_private_turn_never_reaches_the_cloud(self) -> None:
        router = self.router()
        self.assert_route(router.post(fakes.ask(PRIVATE)), "local", "privacy_sensitive")
        self.assert_route(
            router.post(fakes.title_request(PRIVATE), fakes.title_headers()),
            "local",
            "auxiliary_task",
        )
        self.assertEqual(self.cloud_saw_private_text(), 0)
        self.assertEqual(len(self.cloud.requests), 0)

    def test_local_up_later_turn_with_private_history_stays_local(self) -> None:
        router = self.router()
        items = [
            fakes.user_item(PRIVATE),
            fakes.assistant_item("Noted."),
            fakes.user_item(REASONING),
        ]
        self.assert_route(router.post(fakes.main_request(items)), "local", "privacy_sensitive")
        decision = router.logs("route_decision")[0]
        self.assertEqual((decision["privacy"], decision["privacyInHistory"]), (False, True))
        self.assertEqual(self.cloud_saw_private_text(), 0)

    def test_documented_cases_in_which_private_text_reaches_the_cloud(self) -> None:
        self.assertIn("privacy_sensitive_local_unavailable", PRIVACY_POLICY_SENTENCE)
        router = self.router(local_up=False)
        # Case "private turn, local down".
        self.assert_route(
            router.post(fakes.ask(PRIVATE)), "cloud", "privacy_sensitive_local_unavailable"
        )
        self.assertEqual(self.cloud_saw_private_text(), 1)
        # Case "later turn whose history holds the private text, local down".
        items = [fakes.user_item(PRIVATE), fakes.assistant_item("Noted."), fakes.user_item(SIMPLE)]
        self.assert_route(
            router.post(fakes.main_request(items)), "cloud", "privacy_sensitive_local_unavailable"
        )
        self.assertEqual(self.cloud_saw_private_text(), 2)
        # Case "auxiliary call on a private conversation, local down".
        self.assert_route(
            router.post(fakes.title_request(PRIVATE), fakes.title_headers()),
            "cloud",
            "auxiliary_task",
        )
        self.assertEqual(self.cloud_saw_private_text(), 3)
        self.assertNotIn(self.MARK, router.log_text())


class NoLeakTest(RouterTestCase):
    """T-ROUTE-03 and T-ROUTE-12: no text and no credential in logs or errors."""

    SENTINELS = {
        "prompt": "SENTINEL-" + "PROMPT-7421",
        "tool arguments": "SENTINEL-" + "TOOLARG-7421",
        "tool output": "SENTINEL-" + "TOOLOUT-7421",
        "instructions": "SENTINEL-" + "SYSTEM-7421",
        "reply": "SENTINEL-" + "REPLY-7421",
        "upstream error": "SENTINEL-" + "UPSTREAMERR-7421",
        "title": "SENTINEL-" + "TITLE-7421",
        "bearer": fakes.BEARER_SENTINEL,
        "account": fakes.ACCOUNT_SENTINEL,
    }

    def test_hundred_turns_leave_no_sentinel_in_stdout_stderr_logs_or_errors(self) -> None:
        s = self.SENTINELS
        for backend in (self.cloud, self.local):
            backend.reply_text = s["reply"]
            backend.error_text = s["upstream error"]
        stdout, stderr = io.StringIO(), io.StringIO()
        modes = (
            "ok",
            "status:500",
            "status:429",
            "error_event",
            "drop",
            "status:401",
            "late_error",
        )
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            router = self.router(A3_CLOUD_COOLDOWN_SECONDS="0.01")
            for index in range(100):
                self.cloud.script.append(modes[index % len(modes)])
                self.local.script.append(modes[(index // 2) % len(modes)])
                router.state.record_probe(index % 9 != 0)
                text = (SIMPLE, REASONING, PRIVATE, DEFAULT)[index % 4] + " " + s["prompt"]
                items = [fakes.user_item(text)]
                if index % 3 == 0:
                    arguments = json.dumps({"path": s["tool arguments"]})
                    items += fakes.tool_round("c1", arguments, s["tool output"], s["tool output"])
                body = fakes.main_request(
                    items, instructions=fakes.MAIN_INSTRUCTIONS + s["instructions"]
                )
                body["model"] = "model " + s["prompt"]
                router.post(body, fakes.main_headers(f"api-{s['prompt']}-{index}"))
                if index % 10 == 0:
                    router.post(fakes.title_request(s["title"]), fakes.title_headers())
            router.request(
                "POST",
                "/v1/responses",
                b'{"broken": "' + s["prompt"].encode(),
                fakes.main_headers(),
            )
            router.get("/v1/models?x=" + s["prompt"], fakes.main_headers())
            exposed = [router.log_text(), router.get("/health").body.decode(),
                       router.get("/admin/state").body.decode()]  # fmt: skip
        exposed += [stdout.getvalue(), stderr.getvalue()]
        self.assertEqual(len(router.logs("route_result")), 110)
        self.assertGreater(len([m for m in router.logs("model_call") if not m["succeeded"]]), 20)
        for name, sentinel in s.items():
            for blob in exposed:
                self.assertNotIn(sentinel, blob, name)
        # The credential did reach the cloud unchanged, and never the local model.
        self.assertTrue(self.cloud.calls() and self.local.calls())
        for call in self.cloud.requests:
            self.assertEqual(call.headers["authorization"], "Bearer " + s["bearer"])
        for call in self.local.requests:
            flat = json.dumps(call.headers) + call.body.decode()
            self.assertNotIn(s["bearer"], flat)
            self.assertNotIn(s["account"], flat)

    def test_upstream_error_text_never_carries_request_or_response_content(self) -> None:
        s = self.SENTINELS
        self.cloud.error_text = s["upstream error"]
        endpoint = upstreams.Endpoint.parse(f"http://127.0.0.1:{self.cloud.port}/backend-api/codex")
        dead = upstreams.Endpoint.parse(f"http://127.0.0.1:{fakes.free_port()}")
        timeouts = upstreams.Timeouts(1, 0.3, 1)
        headers = [("Authorization", "Bearer " + s["bearer"]), ("Content-Type", "application/json")]
        body = json.dumps(fakes.ask(s["prompt"])).encode()
        texts: list[str] = []
        for mode in ("status:500", "status:429", "error_event", "failed_event", "drop", "hang"):
            self.cloud.script.append(mode)
            with self.assertRaises(upstreams.UpstreamError) as caught:
                upstreams.open_upstream(
                    endpoint, "POST", endpoint.base_path + "/responses", headers, body, timeouts
                )
            texts += [
                str(caught.exception),
                repr(caught.exception),
                repr(caught.exception.__dict__),
            ]
            self.assertIsNone(caught.exception.__cause__)
        with self.assertRaises(upstreams.UpstreamError) as caught:
            upstreams.open_upstream(dead, "POST", "/v1/responses", headers, body, timeouts)
        texts.append(str(caught.exception))
        for text in texts:
            for sentinel in s.values():
                self.assertNotIn(sentinel, text)


class ProcessTest(unittest.TestCase):
    def test_module_starts_serves_health_and_stops_promptly_on_sigterm(self) -> None:
        port = fakes.free_port()
        root = Path(__file__).resolve().parents[2]
        env = {
            "PATH": os.environ.get("PATH", ""),
            "PYTHONPATH": str(root / "src"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "A3_ROUTER_PORT": str(port),
            "A3_LOCAL_BASE_URL": f"http://127.0.0.1:{fakes.free_port()}",
            "A3_CLOUD_BASE_URL": f"http://127.0.0.1:{fakes.free_port()}/codex",
            "A3_PROBE_INTERVAL_SECONDS": "not-a-number",
        }
        process = subprocess.Popen(
            [sys.executable, "-m", "a3_router"], env=env, cwd=str(root),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )  # fmt: skip
        try:
            connection = __import__("http.client").client.HTTPConnection

            def healthy() -> bool:
                try:
                    probe = connection("127.0.0.1", port, timeout=1)
                    probe.request("GET", "/health")
                    return bool(probe.getresponse().status == 200)
                except OSError:
                    return False

            self.assertTrue(wait_until(healthy, 10))
            started = time.monotonic()
            process.send_signal(signal.SIGTERM)
            stdout, stderr = process.communicate(timeout=10)
            self.assertLess(time.monotonic() - started, 5)
            self.assertEqual(process.returncode, 0)
            # A bad setting is reported and replaced; it does not stop the start.
            self.assertIn("A3_PROBE_INTERVAL_SECONDS", stderr)
            for line in stdout.splitlines():
                self.assertEqual(json.loads(line)["component"], "a3-router")
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()


if __name__ == "__main__":
    unittest.main()
