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
from collections.abc import Callable
from pathlib import Path
from unittest import mock

from a3_router import classify, config, synth, upstreams
from a3_router.logs import JsonLogger
from a3_router.policy import PRIVACY_POLICY_SENTENCE
from a3_router.service import RouterService
from a3_router.state import HealthProber

from . import fakes
from .fakes import FakeBackend, FakeSocks5, RouterHarness, StallingServer

SIMPLE = "What is 12 times 9?"
REASONING = "Explain step by step why the sky is blue."
PRIVATE = "This is confidential: remind me my locker code is on a sticky note."
PRIVATE_BACK = 'This is confidential: say "back online" in three words.'
DEFAULT = "Write a limerick about routers."
TOOL_FIELDS = ("tools", "tool_choice", "parallel_tool_calls")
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

    def assert_alive(self, router: RouterHarness) -> None:
        """The proxy process still answers /health (T-ROUTE-07)."""
        health = router.get("/health")
        self.assertEqual((health.status, health.json["status"]), (200, "ok"))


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
        # ADR 0034 item T4: a simple_task turn on the local model gets no tools.
        for key in TOOL_FIELDS:
            self.assertNotIn(key, sent)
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

    def test_backend_that_declares_a_length_and_closes_is_relayed(self) -> None:
        # Found live on 2026-11-13: the socket is already closed when the idle
        # timeout is set, which used to end in an internal error and no log line.
        router = self.router()
        for backend, text in ((self.cloud, REASONING), (self.local, SIMPLE)):
            with self.subTest(backend.model):
                backend.script.append("ok_length_close")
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
        self.assertLess(result.seconds, 10)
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

    def test_auxiliary_calls_fail_over_to_the_cloud_when_the_local_model_fails_fast(self) -> None:
        """T-ROUTE-10, in part: title calls log auxiliary_task and are answered either way.

        What this shows: with local reported down no local call is made at all,
        and a local model that refuses, drops or runs into its timeout is
        followed by the cloud. The time bound checked here is the one the
        harness configures (local wait 0.5 s, cloud wait 0.5 s, connect 1 s),
        not the helper limit: these calls end before it. The limit of a small
        helper call (ADR 0034 item D5) is tested in ``HelperLimitTest``.
        """
        waits = self.router().settings
        bound = (
            2 * waits.connect_timeout_seconds
            + waits.local_request_timeout_seconds
            + waits.cloud_first_byte_timeout_seconds
            + 1.0
        )
        self.assertLess(bound, 10)
        cases = (
            ("local up", True, "ok", "local"),
            ("local reported down", False, "ok", "cloud"),
            ("local down but not yet detected", True, "drop", "cloud"),
            ("local hanging", True, "hang", "cloud"),
        )
        for name, reported_up, local_mode, target in cases:
            for stream in (True, False):
                with self.subTest(name, stream=stream):
                    router = self.router(local_up=reported_up)
                    self.local.script.append(local_mode)
                    body = dict(fakes.title_request(SIMPLE), stream=stream)
                    local_calls = len(self.local.calls())
                    result = router.post(body, fakes.title_headers())
                    self.local.script.clear()
                    self.assertLess(result.seconds, bound)
                    self.assert_route(result, target, "auxiliary_task")
                    # "Never block when local is down": a model reported down is not called.
                    made = len(self.local.calls()) - local_calls
                    self.assertEqual(made, 1 if reported_up else 0)
                    self.assertTrue(result.text)
                    logged = router.logs("route_result")[-1]
                    self.assertEqual((logged["reason"], logged["succeeded"]),
                                     ("auxiliary_task", True))  # fmt: skip
                    self.assertEqual(logged["source"], "auxiliary")
        # A laptop that is switched off: nothing listens on the local port at all.
        offline = RouterHarness(self.cloud, None, local_up=True)
        self.addCleanup(offline.close)
        result = offline.post(fakes.title_request(SIMPLE), fakes.title_headers())
        self.assertLess(result.seconds, bound)
        self.assert_route(result, "cloud", "auxiliary_task")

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


class SimpleLocalNoToolsTest(RouterTestCase):
    """ADR 0034 item T4 option A part (3): no tool definitions on local simple_task turns."""

    def function_tools(self, call: fakes.Recorded) -> list[str]:
        tools = call.json.get("tools", [])
        assert isinstance(tools, list)
        return [str(tool["name"]) for tool in tools]

    def assert_no_tool_fields(self, call: fakes.Recorded) -> None:
        for key in TOOL_FIELDS:
            self.assertNotIn(key, call.json)

    def assert_local_tools_kept(self, call: fakes.Recorded) -> None:
        self.assertEqual(self.function_tools(call), ["read_file", "web_fetch"])
        self.assertEqual(call.json["tool_choice"], "auto")
        self.assertEqual(call.json["parallel_tool_calls"], True)

    def test_a_simple_turn_on_the_local_model_is_sent_without_tool_fields(self) -> None:
        router = self.router()
        result = router.post(fakes.ask(SIMPLE))
        self.assert_route(result, "local", "simple_task")
        (call,) = self.local.calls()
        self.assert_no_tool_fields(call)
        # Everything else of the local body is as before.
        expected = fakes.ask(SIMPLE)
        for key in ("instructions", "input", "stream", "store", "include", "prompt_cache_key"):
            self.assertEqual(call.json[key], expected[key])
        # The decision still counts the tools the caller sent.
        (decision,) = router.logs("route_decision")
        self.assertEqual(
            decision["estPromptTokens"], classify.estimate_prompt_tokens(fakes.ask(SIMPLE))
        )

    def test_a_simple_turn_that_goes_to_the_cloud_keeps_its_tools(self) -> None:
        router = self.router(local_up=False)
        body = fakes.ask(SIMPLE)
        result = router.post(body)
        self.assert_route(result, "cloud", "simple_task_local_unavailable")
        (call,) = self.cloud.calls()
        self.assertEqual(call.body, json.dumps(body).encode())

    def test_a_simple_turn_that_fails_over_to_the_cloud_keeps_its_tools(self) -> None:
        router = self.router()
        self.local.mode = "status:500"
        body = fakes.ask(SIMPLE)
        result = router.post(body)
        self.assertEqual((result.status, result.target), (200, "cloud"))
        self.assert_no_tool_fields(self.local.calls()[0])
        (call,) = self.cloud.calls()
        self.assertEqual(call.json["tools"], body["tools"])
        self.assertEqual(call.json["tool_choice"], "auto")
        self.assertEqual(call.json["parallel_tool_calls"], True)

    def test_other_reasons_that_reach_the_local_model_keep_their_tools(self) -> None:
        router = self.router()
        self.assert_route(router.post(fakes.ask(PRIVATE)), "local", "privacy_sensitive")
        self.assert_local_tools_kept(self.local.calls()[-1])
        # A simple question in a conversation with a marker logs the privacy reason.
        items = [fakes.user_item(PRIVATE), fakes.assistant_item("ok"), fakes.user_item(SIMPLE)]
        self.assert_route(router.post(fakes.main_request(items)), "local", "privacy_sensitive")
        self.assert_local_tools_kept(self.local.calls()[-1])
        # Cloud-bound work redirected by the rate-limit rule, a simple turn included.
        router.state.set_simulate_429(True)
        for text in (REASONING, DEFAULT, SIMPLE):
            result = router.post(fakes.ask(text))
            self.assertEqual(result.target, "local")
            if text == SIMPLE:
                self.assertEqual(result.rule, "simple_task")
                self.assert_no_tool_fields(self.local.calls()[-1])
            else:
                self.assertEqual(result.rule, "rate_limit_simulated")
                self.assert_local_tools_kept(self.local.calls()[-1])

    def test_a_cloud_turn_that_fails_over_to_the_local_model_keeps_its_tools(self) -> None:
        router = self.router()
        self.cloud.mode = "status:500"
        result = router.post(fakes.ask(DEFAULT))
        self.assertEqual((result.status, result.target), (200, "local"))
        self.assert_local_tools_kept(self.local.calls()[-1])

    def test_a_request_that_holds_tool_call_items_keeps_its_tools(self) -> None:
        router = self.router()
        # A later call of a simple turn whose route is not remembered is decided
        # again as simple_task; its input holds tool call items.
        items = [fakes.user_item(SIMPLE), *fakes.tool_round("c1", "{}", "data")]
        first = router.post(fakes.main_request(list(items)))
        self.assert_route(first, "local", "simple_task")
        self.assert_local_tools_kept(self.local.calls()[-1])
        # The pinned later call of the same turn.
        items += fakes.tool_round("c2", "{}", "data")
        self.assert_route(router.post(fakes.main_request(list(items))), "local", "simple_task")
        self.assert_local_tools_kept(self.local.calls()[-1])
        # A new simple turn of a conversation whose earlier turn used a tool.
        items += [fakes.assistant_item("108"), fakes.user_item("What is 7 plus 5?")]
        third = router.post(fakes.main_request(list(items)))
        self.assert_route(third, "local", "simple_task")
        self.assertNotEqual(third.request_id, first.request_id)
        self.assert_local_tools_kept(self.local.calls()[-1])
        # The same new turn without tool call items in the conversation.
        plain = [fakes.user_item(SIMPLE), fakes.assistant_item("108")]
        plain.append(fakes.user_item("What is 7 plus 5?"))
        self.assert_route(router.post(fakes.main_request(plain)), "local", "simple_task")
        self.assert_no_tool_fields(self.local.calls()[-1])

    def test_a_helper_call_is_unchanged(self) -> None:
        router = self.router()
        result = router.post(fakes.title_request("hi"), fakes.title_headers())
        self.assert_route(result, "local", "auxiliary_task")
        self.assert_no_tool_fields(self.local.calls()[-1])
        self.assertEqual(self.local.calls()[-1].json["input"], fakes.title_request("hi")["input"])


class TurnPinningTest(RouterTestCase):
    def tool_loop(self, router: RouterHarness, first: str, calls: int = 5) -> list[fakes.Result]:
        """One turn of ``calls`` calls: every reply but the last holds a tool call."""
        items = [fakes.user_item(first)]
        results = []
        for index in range(calls):
            if index:
                # A privacy marker and reasoning cues in tool output must not matter.
                output = f"confidential password; explain step by step {index}"
                items += fakes.tool_round(f"call_{index}", "{}", output, fakes.LOCAL_REASONING)
            self.local.mode = self.cloud.mode = "tool" if index < calls - 1 else "ok"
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
        calls_logged = router.logs("model_call")
        self.assertEqual([c["callIndex"] for c in calls_logged], [1, 2, 3, 4, 5])
        self.assertEqual([c["pinned"] for c in calls_logged], [False, True, True, True, True])
        # ADR 0034 item D1: one route_result for the turn, written by its last call.
        (outcome,) = router.logs("route_result")
        self.assertEqual((outcome["callIndex"], outcome["pinned"]), (5, True))
        self.assertIs(outcome["turnFinal"], True)
        self.assertEqual(router.turn_logs()[-1], outcome)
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
        # Every reply but the fifth holds a tool call, so the turn runs on.
        self.local.script += ["tool", "tool"]
        self.cloud.script += ["tool", "tool"]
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
        served = [m for m in router.logs("model_call") if m["succeeded"]]
        self.assertEqual([m["failover"] for m in served], [False, False, True, False, False])
        (outcome,) = router.logs("route_result")
        self.assertEqual(
            (outcome["target"], outcome["reason"], outcome["failover"]),
            ("cloud", "simple_task_local_unavailable", True),
        )
        self.assertEqual((outcome["turnFinal"], outcome["callIndex"]), (True, 5))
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


class EarlierCueTest(RouterTestCase):
    """T-ROUTE-05: reasoning, tool-task and simple cues count in the latest user message only."""

    WEATHER = "What is the weather in Paris?"

    def test_cues_that_are_only_in_earlier_user_messages_do_not_route_the_turn(self) -> None:
        cases: tuple[tuple[tuple[str, ...], str, str, str, set[str]], ...] = (
            # (earlier user messages, latest user message, target, rule, flags that must be set)
            ((REASONING, self.WEATHER), SIMPLE, "local", "simple_task", {"simple"}),
            ((SIMPLE, REASONING, self.WEATHER), DEFAULT, "cloud", "default_cloud", set()),
            ((SIMPLE, self.WEATHER), REASONING, "cloud", "reasoning_heavy", {"reasoningHeavy"}),
            # The weather question is also a one-line fact question; tool_task ranks first.
            ((SIMPLE, REASONING), self.WEATHER, "cloud", "tool_task", {"toolTask", "simple"}),
        )
        for earlier, latest, target, rule, flags in cases:
            with self.subTest(latest=latest, earlier=earlier):
                router = self.router()
                items: list[fakes.Json] = []
                for text in earlier:
                    items += [fakes.user_item(text), fakes.assistant_item("Done.")]
                items.append(fakes.user_item(latest))
                self.assert_route(router.post(fakes.main_request(items)), target, rule)
                (decision,) = router.logs("route_decision")
                for flag in ("reasoningHeavy", "toolTask", "simple"):
                    self.assertIs(decision[flag], flag in flags, flag)
                self.assertIs(decision["privacy"], False)
                self.assertIs(decision["privacyInHistory"], False)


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
                self.assert_alive(router)
        # None of these is a rate limit, so no cooldown started.
        self.assertFalse(router.state.snapshot().cloud_cooldown)
        self.assertEqual(router.get("/health").status, 200)

    def test_non_streaming_cloud_failure_inside_a_200_falls_back(self) -> None:
        router = self.router()
        self.cloud.script.append("json_failed")
        result = router.post(fakes.ask(REASONING, stream=False))
        self.assertEqual((result.target, result.text), ("local", "local says hello"))
        self.assertEqual(router.logs("model_call")[0]["errorKind"], "error_in_stream")
        self.assertIs(router.logs("model_call")[0]["succeeded"], False)
        self.assert_alive(router)

    def test_cloud_429_starts_a_cooldown_without_tight_retries_then_recovers(self) -> None:
        router = self.router(A3_CLOUD_COOLDOWN_SECONDS="0.6")
        self.cloud.script.append("status:429")
        first = router.post(fakes.ask(REASONING))
        self.assert_route(first, "local", "reasoning_heavy")
        self.assertEqual(router.logs("model_call")[0]["errorKind"], "rate_limited")
        self.assertEqual(router.logs("model_call")[0]["statusCode"], 429)
        self.assertIs(router.logs("model_call")[0]["succeeded"], False)
        self.assertEqual(router.logs("model_call")[0]["target"], "cloud")
        self.assert_alive(router)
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
        self.assert_alive(router)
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
                self.assertIs(failed["succeeded"], False)
                self.assert_alive(router)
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
        self.assertIs(failed["succeeded"], False)
        self.assertFalse(router.state.snapshot().local_available)
        self.assert_alive(router)

    def test_cloud_401_is_returned_to_the_caller_and_never_answered_locally(self) -> None:
        # The caller (Hermes) owns the sign-in and refreshes it when it sees a 401.
        router = self.router()
        self.cloud.script.append("status:401")
        result = router.post(fakes.ask(REASONING))
        self.assertEqual(result.status, 401)
        self.assertEqual(len(self.local.calls()), 0)
        failed = router.logs("model_call")[-1]
        self.assertEqual((failed["target"], failed["statusCode"]), ("cloud", 401))
        self.assertIs(failed["succeeded"], False)
        self.assert_alive(router)
        # A 401 is not a reply that ends the turn (ADR 0034 item D1): the caller
        # signs in again and repeats the call. The turn stays open for a flush.
        self.assertEqual(router.logs("route_result"), [])
        self.assertEqual(router.state.open_turn_count(), 1)
        counters = router.get("/health").json["counters"]
        self.assertEqual(counters["cloud_auth_rejected_total"], 1)  # type: ignore[index]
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
                self.assertEqual((call["succeeded"], call["errorKind"]), (False, kind))
                self.assertEqual((call["target"], call["failover"]), ("cloud", False))
                self.assertEqual(call["servedModel"], fakes.CLOUD_SERVED)
                # A broken reply does not end the turn; no route_result yet.
                self.assertEqual(router.logs("route_result"), [])
                self.assert_alive(router)

    def test_client_that_disconnects_mid_stream_does_not_break_the_server(self) -> None:
        router = self.router()
        self.cloud.script.append("hang")
        connection = __import__("http.client").client.HTTPConnection("127.0.0.1", router.port)
        payload = json.dumps(fakes.ask(REASONING)).encode()
        connection.request("POST", "/v1/responses", payload, fakes.main_headers())
        connection.close()
        self.assertTrue(wait_until(lambda: router.finished() == 1))
        # The reply could not be delivered, so at most the flush closes that turn.
        self.assertLessEqual(len(router.logs("route_result")), 1)
        self.assert_alive(router)
        self.assert_route(router.request("POST", "/v1/responses", payload, fakes.main_headers()),
                          "cloud", "reasoning_heavy")  # fmt: skip
        self.assertTrue(wait_until(lambda: router.finished() == 2))
        self.assertIs(router.logs("route_result")[-1]["turnFinal"], True)


class TotalDeadlineTest(RouterTestCase):
    """T-REL-07: one deadline of at most 100 s covers a call chain, failover included."""

    DEADLINE = 1.2
    SLACK = 0.5

    def deadline_router(self, cloud_wait: str = "4", **env: str) -> RouterHarness:
        # The per-backend timeouts are longer than the deadline, so only the
        # deadline can end a slow attempt unless a case shortens the cloud wait.
        settings = {
            "A3_TOTAL_DEADLINE_SECONDS": str(self.DEADLINE),
            "A3_CLOUD_FIRST_BYTE_TIMEOUT_SECONDS": cloud_wait,
            "A3_LOCAL_REQUEST_TIMEOUT_SECONDS": "4",
            # A non-streamed cloud call waits for the larger of the two cloud values.
            "A3_STREAM_IDLE_TIMEOUT_SECONDS": cloud_wait,
        }
        settings.update(env)
        harness = RouterHarness(self.cloud, self.local, settings)
        self.addCleanup(harness.close)
        return harness

    def test_default_deadline_is_at_most_100_seconds_and_a_larger_one_is_refused(self) -> None:
        name = "A3_TOTAL_DEADLINE_SECONDS"
        defaults = config.load_settings({})
        self.assertLessEqual(defaults.total_deadline_seconds, 100)
        self.assertLessEqual(config.MAX_TOTAL_DEADLINE_SECONDS, 100)
        self.assertEqual(config.load_settings({name: "100"}).total_deadline_seconds, 100)
        self.assertEqual(config.load_settings({name: "30"}).total_deadline_seconds, 30)
        for value in ("100.5", "120", "600", "inf", "0", "-5", "soon"):
            with self.subTest(value):
                settings = config.load_settings({name: value})
                self.assertEqual(settings.total_deadline_seconds, defaults.total_deadline_seconds)
                self.assertTrue(settings.problems[0].startswith(name + ":"))

    def test_slow_backends_and_failover_end_at_the_deadline_with_a_clean_reply(self) -> None:
        # (name, prompt, cloud mode, local mode, cloud first-byte wait, attempts, skipped)
        cases = (
            ("first backend hangs for the whole deadline", SIMPLE, "ok", "hang", "4", 1,
             ["cloud:deadline_exceeded"]),
            ("cloud times out, then the local failover hangs", REASONING, "hang", "hang", "0.4",
             2, None),
            ("cloud times out, then the local failover is too slow", REASONING, "hang",
             "slow:2.5", "0.4", 2, None),
            ("both backends hang past their share", PRIVATE, "hang", "hang", "4", 1,
             ["cloud:deadline_exceeded"]),
        )  # fmt: skip
        for name, prompt, cloud_mode, local_mode, cloud_wait, attempts, skipped in cases:
            for stream in (True, False):
                with self.subTest(name, stream=stream):
                    router = self.deadline_router(cloud_wait)
                    self.cloud.mode, self.local.mode = cloud_mode, local_mode
                    result = router.post(fakes.ask(prompt, stream=stream))
                    self.cloud.mode = self.local.mode = "ok"
                    # The whole chain ended at the deadline, not at the sum of the timeouts.
                    self.assertGreaterEqual(result.seconds, self.DEADLINE - 0.1)
                    self.assertLess(result.seconds, self.DEADLINE + self.SLACK)
                    # The caller gets a normal assistant message, not an HTTP error.
                    self.assertEqual(result.status, 200)
                    self.assertEqual(result.target, "held")
                    self.assertEqual(result.text, synth.UNAVAILABLE_MESSAGE)
                    if stream:
                        self.assertEqual(result.events[-1]["type"], "response.completed")
                    # Failure log lines: one per attempt, and the result of the chain.
                    calls = router.logs("model_call")
                    self.assertEqual(len(calls), attempts)
                    for call in calls:
                        self.assertIs(call["succeeded"], False)
                        self.assertEqual(call["errorKind"], "timeout")
                    outcome = router.logs("route_result")[-1]
                    self.assertIs(outcome["succeeded"], False)
                    self.assertEqual(outcome["errorKind"], "deadline_exceeded")
                    self.assertEqual(outcome["target"], "held")
                    self.assertEqual(outcome["attempt"], attempts)
                    self.assertEqual(outcome["skipped"], skipped)
                    self.assertLess(int(str(outcome["latencyMs"])),
                                    (self.DEADLINE + self.SLACK) * 1000)  # fmt: skip
                    # The process stays up and counts the event.
                    self.assert_alive(router)
                    counters = router.get("/health").json["counters"]
                    assert isinstance(counters, dict)
                    self.assertEqual(counters["deadline_exceeded_total"], 1)

    def test_a_reply_that_arrives_in_small_pieces_is_cut_at_the_deadline(self) -> None:
        # No single read is slow, so only a deadline that is re-checked before
        # every read can end this attempt.
        router = self.deadline_router()
        self.cloud.mode = "drip:0.05"
        result = router.post(fakes.ask(REASONING, stream=False))
        self.cloud.mode = "ok"
        self.assertLess(result.seconds, self.DEADLINE + self.SLACK)
        self.assertEqual((result.status, result.target), (200, "held"))
        self.assertEqual(result.text, synth.UNAVAILABLE_MESSAGE)
        (call,) = router.logs("model_call")
        self.assertEqual((call["succeeded"], call["errorKind"]), (False, "timeout"))
        self.assertEqual(router.logs("route_result")[-1]["errorKind"], "deadline_exceeded")
        self.assert_alive(router)

    def test_a_failover_attempt_cut_by_the_deadline_does_not_report_local_down(self) -> None:
        # The cloud uses up part of the deadline; the healthy local model then gets
        # less time than it needs and is cut. That is no evidence against it: it
        # stays available, and the next private turn is answered locally.
        router = self.deadline_router("0.4")
        self.cloud.mode, self.local.mode = "hang", "slow:2.5"
        result = router.post(fakes.ask(REASONING))
        self.cloud.mode = self.local.mode = "ok"
        self.assertEqual((result.status, result.target), (200, "held"))
        cloud_call, local_call = router.logs("model_call")
        self.assertEqual((cloud_call["target"], cloud_call["errorKind"]), ("cloud", "timeout"))
        self.assertEqual((local_call["target"], local_call["errorKind"]), ("local", "timeout"))
        self.assertIs(local_call["succeeded"], False)
        # The local attempt ended at the deadline, well before its own 4 s timeout.
        self.assertLess(int(str(local_call["latencyMs"])), 1500)
        self.assertTrue(router.state.snapshot().local_available)
        changes = [r for r in router.logs("state_change") if r["event"] == "local_availability"]
        self.assertEqual([r["cause"] for r in changes], ["test"])
        cloud_before = len(self.cloud.requests)
        self.assert_route(router.post(fakes.ask(PRIVATE)), "local", "privacy_sensitive")
        self.assertEqual(len(self.cloud.requests), cloud_before)
        self.assert_alive(router)

    def test_a_local_call_that_really_fails_still_reports_local_down_at_once(self) -> None:
        # (name, prompt, cloud mode, local mode, cloud first-byte wait)
        cases = (
            ("first attempt, local hangs for the whole deadline", SIMPLE, "ok", "hang", "4"),
            ("failover attempt, local answers with an error", REASONING, "hang", "status:500",
             "0.4"),
            ("failover attempt, local runs into its own timeout", REASONING, "hang", "hang",
             "0.2"),
        )  # fmt: skip
        for name, prompt, cloud_mode, local_mode, cloud_wait in cases:
            with self.subTest(name):
                env = {"A3_LOCAL_REQUEST_TIMEOUT_SECONDS": "0.3"} if "own timeout" in name else {}
                router = self.deadline_router(cloud_wait, **env)
                self.cloud.mode, self.local.mode = cloud_mode, local_mode
                result = router.post(fakes.ask(prompt))
                self.cloud.mode = self.local.mode = "ok"
                self.assertEqual(result.target, "held")
                self.assertFalse(router.state.snapshot().local_available)
                self.assert_alive(router)

    def test_a_reply_head_that_arrives_line_by_line_is_cut_at_the_deadline(self) -> None:
        # Every single read is answered in time: a status line at once, then one
        # header line every 0.1 s without end. Only a deadline that does not depend
        # on the per-read timeout can end this attempt.
        dripping = StallingServer([(0.0, b"HTTP/1.1 200 OK\r\n")], drip=(0.1, b"X-Pad: 1\r\n"))
        self.addCleanup(dripping.stop)
        router = self.deadline_router(
            A3_CLOUD_BASE_URL=f"http://127.0.0.1:{dripping.port}/backend-api/codex"
        )
        self.local.mode = "hang"
        for stream in (True, False):
            with self.subTest(stream=stream):
                result = router.post(fakes.ask(REASONING, stream=stream))
                self.assertLess(result.seconds, self.DEADLINE + self.SLACK)
                self.assertEqual((result.status, result.target), (200, "held"))
                self.assertEqual(result.text, synth.UNAVAILABLE_MESSAGE)
                call = router.logs("model_call")[-1]
                self.assertEqual((call["target"], call["succeeded"], call["errorKind"]),
                                 ("cloud", False, "timeout"))  # fmt: skip
                outcome = router.logs("route_result")[-1]
                self.assertEqual(outcome["errorKind"], "deadline_exceeded")
                self.assertEqual(outcome["skipped"], ["local:deadline_exceeded"])
                self.assert_alive(router)
        self.local.mode = "ok"
        self.assertEqual(dripping.connections, 2)

    def test_failover_that_fits_inside_the_deadline_still_answers(self) -> None:
        router = self.deadline_router("0.3")
        self.cloud.mode, self.local.mode = "slow:2.5", "slow:0.3"
        result = router.post(fakes.ask(REASONING))
        self.cloud.mode = self.local.mode = "ok"
        self.assertLess(result.seconds, self.DEADLINE)
        self.assert_route(result, "local", "reasoning_heavy")
        self.assertEqual(result.text, "local says hello")
        failed, served = router.logs("model_call")
        self.assertEqual((failed["target"], failed["succeeded"], failed["errorKind"]),
                         ("cloud", False, "timeout"))  # fmt: skip
        self.assertEqual((served["target"], served["succeeded"]), ("local", True))
        outcome = router.logs("route_result")[-1]
        self.assertEqual((outcome["succeeded"], outcome["failover"]), (True, True))
        self.assert_alive(router)

    def test_total_failure_before_the_deadline_is_not_reported_as_a_deadline(self) -> None:
        router = self.deadline_router()
        self.cloud.script.append("status:500")
        self.local.script.append("status:500")
        result = router.post(fakes.ask(REASONING))
        self.assertEqual(result.target, "held")
        self.assertEqual(router.logs("route_result")[-1]["errorKind"], "no_backend_available")
        counters = router.get("/health").json["counters"]
        assert isinstance(counters, dict)
        self.assertNotIn("deadline_exceeded_total", counters)
        self.assert_alive(router)


class FirstAttemptLimitTest(RouterTestCase):
    """ADR 0034 item D10: the first attempt leaves time for the other backend.

    On a turn without a privacy marker the first attempt ends after
    ``A3_FIRST_ATTEMPT_MAX_SECONDS``; a turn with a marker keeps the whole deadline.
    """

    DEADLINE = 2.0
    LIMIT = 0.5
    SLACK = 0.4

    def limit_router(self, local_up: bool = True, **env: str) -> RouterHarness:
        # The per-backend timeouts are longer than the deadline, so only the
        # limit of the first attempt or the deadline can end a slow attempt.
        settings = {
            "A3_TOTAL_DEADLINE_SECONDS": str(self.DEADLINE),
            "A3_FIRST_ATTEMPT_MAX_SECONDS": str(self.LIMIT),
            "A3_CLOUD_FIRST_BYTE_TIMEOUT_SECONDS": "4",
            "A3_LOCAL_REQUEST_TIMEOUT_SECONDS": "4",
            "A3_STREAM_IDLE_TIMEOUT_SECONDS": "4",
        }
        settings.update(env)
        harness = RouterHarness(self.cloud, self.local, settings, local_up)
        self.addCleanup(harness.close)
        self.assertEqual(harness.settings.problems, ())
        self.assertEqual(harness.settings.first_attempt_max_seconds, self.LIMIT)
        return harness

    def assert_failover_at_the_limit(
        self, router: RouterHarness, result: fakes.Result, first: str, second: str
    ) -> None:
        self.assertEqual(result.status, 200)
        self.assertEqual(result.target, second)
        self.assertEqual(result.text, f"{second} says hello")
        # The other backend answered just after the limit, long before the deadline.
        self.assertGreaterEqual(result.seconds, self.LIMIT - 0.1)
        self.assertLess(result.seconds, self.LIMIT + self.SLACK)
        failed, served = router.logs("model_call")
        self.assertEqual(
            (failed["target"], failed["succeeded"], failed["errorKind"], failed["attempt"]),
            (first, False, "timeout", 1),
        )
        self.assertLess(int(str(failed["latencyMs"])), (self.LIMIT + self.SLACK) * 1000)
        self.assertEqual((served["target"], served["succeeded"]), (second, True))
        outcome = router.logs("route_result")[-1]
        self.assertEqual((outcome["succeeded"], outcome["failover"]), (True, True))
        self.assertEqual(outcome["target"], second)
        self.assert_alive(router)

    def test_a_hung_local_first_attempt_on_a_simple_turn_ends_in_a_cloud_answer(self) -> None:
        for stream in (True, False):
            with self.subTest(stream=stream):
                router = self.limit_router()
                self.local.mode = "hang"
                result = router.post(fakes.ask(SIMPLE, stream=stream))
                self.local.mode = "ok"
                self.assert_failover_at_the_limit(router, result, "local", "cloud")
                self.assertEqual(result.rule, "simple_task")
                # The limit, not the local model's own timeout or the deadline,
                # ended the attempt: that says nothing about the local model, so
                # local stays reported available and the probe keeps the say.
                self.assertTrue(router.state.snapshot().local_available)

    def test_a_hung_cloud_first_attempt_ends_in_a_local_answer(self) -> None:
        for stream in (True, False):
            with self.subTest(stream=stream):
                router = self.limit_router()
                self.cloud.mode = "hang"
                result = router.post(fakes.ask(REASONING, stream=stream))
                self.cloud.mode = "ok"
                self.assert_failover_at_the_limit(router, result, "cloud", "local")
                self.assertEqual(result.rule, "reasoning_heavy")

    def test_a_turn_with_a_privacy_marker_keeps_the_whole_deadline(self) -> None:
        history = [fakes.user_item(PRIVATE), fakes.assistant_item("Done."), fakes.user_item(SIMPLE)]
        cases = (
            ("marker in the latest message", fakes.ask(PRIVATE)),
            ("marker in an earlier message", fakes.main_request(history)),
        )
        for name, request in cases:
            with self.subTest(name):
                router = self.limit_router()
                cloud_before = len(self.cloud.requests)
                self.local.mode = "hang"
                result = router.post(request)
                self.local.mode = "ok"
                self.assertEqual(result.rule, "privacy_sensitive")
                # The local attempt had the whole deadline; nothing was sent to the cloud.
                self.assertGreaterEqual(result.seconds, self.DEADLINE - 0.1)
                self.assertLess(result.seconds, self.DEADLINE + self.SLACK)
                self.assertEqual((result.status, result.target), (200, "held"))
                self.assertEqual(len(self.cloud.requests), cloud_before)
                (call,) = router.logs("model_call")
                self.assertEqual((call["target"], call["errorKind"]), ("local", "timeout"))
                self.assertGreaterEqual(int(str(call["latencyMs"])), (self.DEADLINE - 0.1) * 1000)
                outcome = router.logs("route_result")[-1]
                self.assertEqual(outcome["errorKind"], "deadline_exceeded")
                self.assertEqual(outcome["skipped"], ["cloud:deadline_exceeded"])
                # Unchanged: a first local attempt that used up the whole deadline
                # reports local unavailable.
                self.assertFalse(router.state.snapshot().local_available)
                self.assert_alive(router)

    def test_a_marked_turn_sent_to_the_cloud_first_gives_a_silent_cloud_the_whole_deadline(
        self,
    ) -> None:
        """A limit of the rule of ADR 0034 item D3, stated in the README.

        Every turn with a marker is exempt from the first-attempt limit, also the
        one whose first attempt is the cloud because its prompt is above the
        working window. A cloud that accepts the call and never starts to answer
        then uses the whole deadline, and the local model is not tried. The
        same prompt without a marker (``long_context``) is answered locally.
        """
        window = {"A3_LOCAL_CONTEXT_TOKENS": "2000", "A3_LOCAL_PROMPT_BUDGET_TOKENS": "1500"}
        filler = "lorem ipsum " * 800
        for stream in (True, False):
            with self.subTest("marked", stream=stream):
                router = self.limit_router(True, **window)
                local_before = len(self.local.calls())
                self.cloud.mode = "hang"
                result = router.post(fakes.ask("This is confidential. " + filler, stream=stream))
                self.cloud.mode = "ok"
                self.assertEqual(result.rule, "privacy_sensitive_exceeds_local_window")
                self.assertEqual((result.status, result.target), (200, "held"))
                self.assertGreaterEqual(result.seconds, self.DEADLINE - 0.1)
                self.assertLess(result.seconds, self.DEADLINE + self.SLACK)
                (call,) = router.logs("model_call")
                self.assertEqual((call["target"], call["errorKind"]), ("cloud", "timeout"))
                outcome = router.logs("route_result")[-1]
                self.assertEqual(outcome["errorKind"], "deadline_exceeded")
                self.assertEqual(outcome["skipped"], ["local:deadline_exceeded"])
                self.assertEqual(len(self.local.calls()), local_before)
                self.assert_alive(router)
            with self.subTest("unmarked", stream=stream):
                router = self.limit_router(True, **window)
                self.cloud.mode = "hang"
                result = router.post(fakes.ask("Please note this. " + filler, stream=stream))
                self.cloud.mode = "ok"
                self.assert_failover_at_the_limit(router, result, "cloud", "local")
                self.assertEqual(result.rule, "long_context")

    def test_a_local_attempt_cut_by_the_limit_keeps_the_next_private_turn_local(self) -> None:
        """The limit must not move the moment at which private text may leave.

        A healthy local model that needs longer than the limit, but less than the
        deadline, is cut on a simple turn. Local must stay reported available, so
        that the private turn that follows is still answered locally and the cloud
        receives none of its text.
        """
        for stream in (True, False):
            with self.subTest(stream=stream):
                router = self.limit_router()
                self.local.mode = f"slow:{self.LIMIT * 2}"
                result = router.post(fakes.ask(SIMPLE, stream=stream))
                self.local.mode = "ok"
                self.assert_failover_at_the_limit(router, result, "local", "cloud")
                self.assertTrue(router.state.snapshot().local_available)
                changes = [
                    line for line in router.logs("state_change")
                    if line.get("event") == "local_availability" and line.get("available") is False
                ]  # fmt: skip
                self.assertEqual(changes, [])
                cloud_before = len(self.cloud.requests)
                private = router.post(fakes.ask(PRIVATE, stream=stream))
                self.assert_route(private, "local", "privacy_sensitive")
                self.assertEqual(private.text, "local says hello")
                self.assertEqual(len(self.cloud.requests), cloud_before)
                for call in self.cloud.requests:
                    self.assertNotIn(b"locker code", call.body)

    def test_a_local_timeout_of_its_own_inside_the_limit_still_reports_local_unavailable(
        self,
    ) -> None:
        # The local model's own timeout fires before the limit: a backend failure.
        router = self.limit_router(A3_LOCAL_REQUEST_TIMEOUT_SECONDS=str(self.LIMIT / 2))
        self.local.mode = "hang"
        result = router.post(fakes.ask(SIMPLE))
        self.local.mode = "ok"
        self.assert_route(result, "cloud", "simple_task")
        self.assertLess(result.seconds, self.LIMIT)
        self.assertFalse(router.state.snapshot().local_available)

    def test_helper_calls_follow_the_same_rule(self) -> None:
        with self.subTest("no marker: the limit applies"):
            for stream in (True, False):
                router = self.limit_router()
                self.local.mode = "hang"
                body = dict(fakes.title_request(SIMPLE), stream=stream)
                result = router.post(body, fakes.title_headers())
                self.local.mode = "ok"
                self.assert_failover_at_the_limit(router, result, "local", "cloud")
                self.assertEqual(result.rule, "auxiliary_task")
                self.assertTrue(router.state.snapshot().local_available)
        with self.subTest("marker: the whole deadline, nothing sent to the cloud"):
            router = self.limit_router()
            cloud_before = len(self.cloud.requests)
            self.local.mode = "hang"
            result = router.post(fakes.title_request(PRIVATE), fakes.title_headers())
            self.local.mode = "ok"
            self.assertEqual(result.rule, "auxiliary_task")
            self.assertEqual((result.status, result.target), (200, "held"))
            self.assertGreaterEqual(result.seconds, self.DEADLINE - 0.1)
            self.assertEqual(len(self.cloud.requests), cloud_before)
            (call,) = router.logs("model_call")
            self.assertEqual((call["target"], call["errorKind"]), ("local", "timeout"))
            self.assertEqual(router.logs("route_result")[-1]["source"], "auxiliary")

    def test_a_later_call_of_a_pinned_turn_follows_the_same_rule(self) -> None:
        with self.subTest("no marker: the limit applies to the continuation call"):
            router = self.limit_router()
            items = [fakes.user_item(SIMPLE)]
            first = router.post(fakes.main_request(list(items)))
            self.assert_route(first, "local", "simple_task")
            items += fakes.tool_round("call_1", "{}", "data", fakes.LOCAL_REASONING)
            self.local.mode = "hang"
            second = router.post(fakes.main_request(list(items)))
            self.local.mode = "ok"
            self.assertEqual((second.status, second.target), (200, "cloud"))
            self.assertEqual(second.request_id, first.request_id)
            self.assertGreaterEqual(second.seconds, self.LIMIT - 0.1)
            self.assertLess(second.seconds, self.LIMIT + self.SLACK)
            served = router.logs("model_call")[-1]
            self.assertEqual((served["pinned"], served["failover"]), (True, True))
            self.assertTrue(router.state.snapshot().local_available)
        with self.subTest("marker: the continuation call keeps the whole deadline"):
            router = self.limit_router()
            items = [fakes.user_item(PRIVATE)]
            first = router.post(fakes.main_request(list(items)))
            self.assert_route(first, "local", "privacy_sensitive")
            items += fakes.tool_round("call_1", "{}", "data", fakes.LOCAL_REASONING)
            cloud_before = len(self.cloud.requests)
            self.local.mode = "hang"
            second = router.post(fakes.main_request(list(items)))
            self.local.mode = "ok"
            self.assertEqual((second.status, second.target), (200, "held"))
            self.assertEqual(second.request_id, first.request_id)
            self.assertGreaterEqual(second.seconds, self.DEADLINE - 0.1)
            self.assertEqual(len(self.cloud.requests), cloud_before)

    def test_no_time_is_reserved_when_the_other_backend_cannot_be_called(self) -> None:
        slow = f"slow:{self.LIMIT * 2}"
        with self.subTest("cloud first, local reported unavailable"):
            router = self.limit_router(local_up=False)
            self.cloud.mode = slow
            result = router.post(fakes.ask(REASONING))
            self.cloud.mode = "ok"
            self.assert_route(result, "cloud", "reasoning_heavy")
            self.assertEqual(result.text, "cloud says hello")
            self.assertGreaterEqual(result.seconds, self.LIMIT * 2 - 0.1)
            self.assertEqual(len(router.logs("model_call")), 1)
        with self.subTest("local first, cloud refused by the rate-limit simulation"):
            router = self.limit_router(A3_SIMULATE_429="1")
            self.local.mode = slow
            result = router.post(fakes.ask(REASONING))
            self.local.mode = "ok"
            self.assert_route(result, "local", "rate_limit_simulated")
            self.assertEqual(result.text, "local says hello")
            self.assertGreaterEqual(result.seconds, self.LIMIT * 2 - 0.1)
            self.assertEqual(len(router.logs("model_call")), 1)

    def test_a_first_attempt_that_answers_inside_the_limit_is_not_touched(self) -> None:
        router = self.limit_router()
        self.local.mode = f"slow:{self.LIMIT / 2}"
        result = router.post(fakes.ask(SIMPLE))
        self.local.mode = "ok"
        self.assert_route(result, "local", "simple_task")
        self.assertEqual(result.text, "local says hello")
        (call,) = router.logs("model_call")
        self.assertIs(call["succeeded"], True)
        self.assertTrue(router.state.snapshot().local_available)

    def test_with_default_settings_the_limit_is_60_seconds(self) -> None:
        defaults = config.load_settings({})
        self.assertEqual(defaults.first_attempt_max_seconds, 60.0)
        self.assertLess(defaults.first_attempt_max_seconds, defaults.total_deadline_seconds)


class HelperLimitTest(RouterTestCase):
    """ADR 0034 item D5: a small helper call has a short limit of its own.

    A helper (auxiliary) call whose estimated prompt is below
    ``A3_HELPER_SMALL_PROMPT_TOKENS`` must start to answer within
    ``A3_HELPER_SMALL_LIMIT_SECONDS``; otherwise the caller gets the synthetic
    message. A larger helper call keeps the total deadline. The backends here
    are fakes; the limit is scaled down from the default 9 s.
    """

    DEADLINE = 2.0
    FIRST_ATTEMPT = 1.6
    LIMIT = 0.5
    SLACK = 0.4
    # Longer than the helper limit, shorter than every other bound.
    LATE = 1.0

    def helper_router(self, local_up: bool = True, **env: str) -> RouterHarness:
        # The per-backend timeouts are longer than the deadline, so only the
        # helper limit, the first-attempt limit or the deadline can end a wait.
        settings = {
            "A3_TOTAL_DEADLINE_SECONDS": str(self.DEADLINE),
            "A3_FIRST_ATTEMPT_MAX_SECONDS": str(self.FIRST_ATTEMPT),
            "A3_HELPER_SMALL_LIMIT_SECONDS": str(self.LIMIT),
            "A3_CLOUD_FIRST_BYTE_TIMEOUT_SECONDS": "4",
            "A3_LOCAL_REQUEST_TIMEOUT_SECONDS": "4",
            "A3_STREAM_IDLE_TIMEOUT_SECONDS": "4",
        }
        settings.update(env)
        harness = RouterHarness(self.cloud, self.local, settings, local_up)
        self.addCleanup(harness.close)
        self.assertEqual(harness.settings.problems, ())
        self.assertEqual(harness.settings.helper_small_limit_seconds, self.LIMIT)
        return harness

    @staticmethod
    def large_title(threshold: int) -> fakes.Json:
        """A helper call whose estimated prompt is at or above ``threshold`` tokens."""
        body = fakes.title_request("summarize this history " + "word " * threshold)
        assert classify.is_auxiliary_call(body)
        assert classify.estimate_prompt_tokens(body) >= threshold
        return body

    def assert_synthetic_at_the_limit(self, router: RouterHarness, result: fakes.Result) -> None:
        self.assertEqual((result.status, result.target), (200, "held"))
        self.assertEqual(result.rule, "auxiliary_task")
        self.assertEqual(result.text, synth.UNAVAILABLE_MESSAGE)
        self.assertGreaterEqual(result.seconds, self.LIMIT - 0.1)
        self.assertLess(result.seconds, self.LIMIT + self.SLACK)
        outcome = router.logs("route_result")[-1]
        self.assertEqual(
            (outcome["target"], outcome["succeeded"], outcome["errorKind"]),
            ("held", False, "deadline_exceeded"),
        )
        self.assertEqual((outcome["reason"], outcome["source"]), ("auxiliary_task", "auxiliary"))
        self.assert_alive(router)

    def test_the_fixture_title_call_is_a_small_helper_call(self) -> None:
        body = fakes.title_request(SIMPLE)
        self.assertTrue(classify.is_auxiliary_call(body))
        threshold = config.load_settings({}).helper_small_prompt_tokens
        self.assertLess(classify.estimate_prompt_tokens(body), threshold)

    def test_a_small_helper_call_answered_inside_the_limit_is_not_touched(self) -> None:
        for stream in (True, False):
            with self.subTest(stream=stream):
                router = self.helper_router()
                self.local.mode = f"slow:{self.LIMIT / 2}"
                body = dict(fakes.title_request(SIMPLE), stream=stream)
                result = router.post(body, fakes.title_headers())
                self.local.mode = "ok"
                self.assert_route(result, "local", "auxiliary_task")
                self.assertEqual(result.text, "local says hello")
                self.assertLess(result.seconds, self.LIMIT + self.SLACK)

    def test_a_small_helper_call_on_a_slow_local_model_ends_in_the_synthetic_message(self) -> None:
        for stream in (True, False):
            with self.subTest(stream=stream):
                router = self.helper_router()
                cloud_before = len(self.cloud.requests)
                self.local.mode = f"slow:{self.LATE}"
                body = dict(fakes.title_request(SIMPLE), stream=stream)
                result = router.post(body, fakes.title_headers())
                self.local.mode = "ok"
                self.assert_synthetic_at_the_limit(router, result)
                # No new path to the cloud: the limit does not start a cloud call.
                self.assertEqual(len(self.cloud.requests), cloud_before)
                (call,) = router.logs("model_call")
                self.assertEqual(
                    (call["target"], call["succeeded"], call["errorKind"]),
                    ("local", False, "timeout"),
                )
                outcome = router.logs("route_result")[-1]
                self.assertEqual(outcome["skipped"], ["cloud:deadline_exceeded"])
                # The cut says nothing about the local model: it stays reported
                # available, so a later private turn is not sent to the cloud.
                self.assertTrue(router.state.snapshot().local_available)

    def test_a_small_helper_call_never_blocks_when_local_is_down(self) -> None:
        """Local reported unavailable: the cloud is asked, and it has the same limit."""
        for stream in (True, False):
            with self.subTest(stream=stream):
                router = self.helper_router(local_up=False)
                local_before = len(self.local.calls())
                body = dict(fakes.title_request(SIMPLE), stream=stream)
                result = router.post(body, fakes.title_headers())
                self.assert_route(result, "cloud", "auxiliary_task")
                self.assertEqual(result.text, "cloud says hello")
                self.assertLess(result.seconds, self.LIMIT)
                self.cloud.mode = f"slow:{self.LATE}"
                result = router.post(body, fakes.title_headers())
                self.cloud.mode = "ok"
                self.assert_synthetic_at_the_limit(router, result)
                self.assertEqual(len(self.local.calls()), local_before)

    def test_a_small_helper_call_with_the_laptop_off_is_answered_by_the_cloud(self) -> None:
        """Nothing listens on the local port and the probe has not reported it yet.

        This is the failover that existed before the limit; the limit only
        bounds the time both attempts have together.
        """
        settings = {
            "A3_HELPER_SMALL_LIMIT_SECONDS": str(self.LIMIT),
            "A3_CLOUD_FIRST_BYTE_TIMEOUT_SECONDS": "4",
            "A3_STREAM_IDLE_TIMEOUT_SECONDS": "4",
        }
        offline = RouterHarness(self.cloud, None, settings, local_up=True)
        self.addCleanup(offline.close)
        result = offline.post(fakes.title_request(SIMPLE), fakes.title_headers())
        self.assert_route(result, "cloud", "auxiliary_task")
        self.assertLess(result.seconds, self.LIMIT)
        self.cloud.mode = f"slow:{self.LATE}"
        result = offline.post(fakes.title_request(SIMPLE), fakes.title_headers())
        self.cloud.mode = "ok"
        self.assert_synthetic_at_the_limit(offline, result)

    def test_a_large_helper_call_keeps_the_total_deadline(self) -> None:
        threshold = config.load_settings({}).helper_small_prompt_tokens
        for stream in (True, False):
            with self.subTest(stream=stream):
                router = self.helper_router()
                self.assertEqual(router.settings.helper_small_prompt_tokens, threshold)
                self.local.mode = f"slow:{self.LATE}"
                body = dict(self.large_title(threshold), stream=stream)
                result = router.post(body, fakes.title_headers())
                self.local.mode = "ok"
                self.assert_route(result, "local", "auxiliary_task")
                self.assertEqual(result.text, "local says hello")
                self.assertGreaterEqual(result.seconds, self.LATE - 0.1)

    def test_a_large_helper_call_with_local_down_goes_to_the_cloud_without_the_limit(self) -> None:
        threshold = config.load_settings({}).helper_small_prompt_tokens
        router = self.helper_router(local_up=False)
        self.cloud.mode = f"slow:{self.LATE}"
        result = router.post(self.large_title(threshold), fakes.title_headers())
        self.cloud.mode = "ok"
        self.assert_route(result, "cloud", "auxiliary_task")
        self.assertEqual(result.text, "cloud says hello")
        self.assertGreaterEqual(result.seconds, self.LATE - 0.1)
        self.assertEqual(len(self.local.calls()), 0)

    def test_the_threshold_is_exclusive_and_is_a_setting(self) -> None:
        body = fakes.title_request(SIMPLE)
        estimate = classify.estimate_prompt_tokens(body)
        cases = (("at the threshold", estimate, "local"), ("below it", estimate + 1, "held"))
        for name, threshold, target in cases:
            with self.subTest(name):
                router = self.helper_router(A3_HELPER_SMALL_PROMPT_TOKENS=str(threshold))
                self.local.mode = f"slow:{self.LATE}"
                result = router.post(body, fakes.title_headers())
                self.local.mode = "ok"
                self.assertEqual((result.status, result.target), (200, target))
        # 0 turns the helper limit off: no estimate is below it.
        router = self.helper_router(A3_HELPER_SMALL_PROMPT_TOKENS="0")
        self.local.mode = f"slow:{self.LATE}"
        result = router.post(body, fakes.title_headers())
        self.local.mode = "ok"
        self.assert_route(result, "local", "auxiliary_task")

    def test_a_user_turn_of_the_same_size_is_not_given_the_helper_limit(self) -> None:
        router = self.helper_router()
        self.local.mode = f"slow:{self.LATE}"
        result = router.post(fakes.ask(SIMPLE))
        self.local.mode = "ok"
        self.assert_route(result, "local", "simple_task")
        self.assertEqual(result.text, "local says hello")
        self.assertGreaterEqual(result.seconds, self.LATE - 0.1)

    def test_with_default_settings_the_limit_is_9_seconds_below_2000_tokens(self) -> None:
        defaults = config.load_settings({})
        self.assertEqual(defaults.helper_small_limit_seconds, 9.0)
        self.assertEqual(defaults.helper_small_prompt_tokens, 2000)
        self.assertLess(defaults.helper_small_limit_seconds, 10.0)
        # The measured calls of 2026-11-13 sit on the expected sides (ADR 0034).
        for measured in (274, 270):
            self.assertLess(measured, defaults.helper_small_prompt_tokens)
        for measured in (5292, 6817):
            self.assertGreaterEqual(measured, defaults.helper_small_prompt_tokens)


class HardDeadlineTest(unittest.TestCase):
    """The deadline of one upstream call, and the timeout of one probe, are hard bounds.

    A socket timeout bounds a single read. The servers here answer every single
    read in time and never finish, so only the watchdog can end the exchange.
    """

    SLACK = 0.4
    PATH = "/backend-api/codex/responses"

    def server(
        self, steps: list[tuple[float, bytes]], drip: tuple[float, bytes] | None = None
    ) -> upstreams.Endpoint:
        stalling = StallingServer(steps, drip)
        self.addCleanup(stalling.stop)
        return upstreams.Endpoint("http", "127.0.0.1", stalling.port, "")

    def open_and_fail(
        self, endpoint: upstreams.Endpoint, timeouts: upstreams.Timeouts, deadline_seconds: float
    ) -> tuple[upstreams.UpstreamError, float]:
        started = time.monotonic()
        with self.assertRaises(upstreams.UpstreamError) as caught:
            upstreams.open_upstream(
                endpoint, "POST", self.PATH, [], b"{}", timeouts, None, started + deadline_seconds
            )
        return caught.exception, time.monotonic() - started

    def test_status_line_just_before_the_deadline_then_silence(self) -> None:
        # Without the watchdog the wait armed before the status line (1.0 s) starts
        # again for the header lines: 0.8 s + 1.0 s.
        endpoint = self.server([(0.8, b"HTTP/1.1 200 OK\r\n")])
        error, seconds = self.open_and_fail(endpoint, upstreams.Timeouts(1, 4, 4), 1.0)
        self.assertEqual((error.kind, error.deadline_cut), (upstreams.KIND_TIMEOUT, True))
        self.assertGreaterEqual(seconds, 0.95)
        self.assertLess(seconds, 1.0 + self.SLACK)

    def test_header_lines_without_end(self) -> None:
        endpoint = self.server([(0.0, b"HTTP/1.1 200 OK\r\n")], drip=(0.1, b"X-Pad: 1\r\n"))
        error, seconds = self.open_and_fail(endpoint, upstreams.Timeouts(1, 4, 4), 1.0)
        self.assertEqual((error.kind, error.deadline_cut), (upstreams.KIND_TIMEOUT, True))
        self.assertLess(seconds, 1.0 + self.SLACK)

    def test_stream_events_that_never_complete(self) -> None:
        head = b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n"
        endpoint = self.server([(0.0, head)], drip=(0.1, b"event: response.created\n"))
        error, seconds = self.open_and_fail(endpoint, upstreams.Timeouts(1, 4, 4), 1.0)
        self.assertEqual((error.kind, error.deadline_cut), (upstreams.KIND_TIMEOUT, True))
        self.assertLess(seconds, 1.0 + self.SLACK)

    def test_a_backend_that_runs_into_its_own_timeout_is_not_a_deadline_cut(self) -> None:
        endpoint = self.server([])
        error, seconds = self.open_and_fail(endpoint, upstreams.Timeouts(1, 0.3, 0.3), 5.0)
        self.assertEqual((error.kind, error.deadline_cut), (upstreams.KIND_TIMEOUT, False))
        self.assertLess(seconds, 0.3 + self.SLACK)

    def test_a_status_the_backend_sent_is_reported_as_such_and_not_as_a_deadline(self) -> None:
        reply = b"HTTP/1.1 429 Too Many Requests\r\nContent-Length: 0\r\n\r\n"
        endpoint = self.server([(0.0, reply)])
        error, _ = self.open_and_fail(endpoint, upstreams.Timeouts(1, 4, 4), 5.0)
        self.assertEqual((error.kind, error.status, error.deadline_cut),
                         (upstreams.KIND_RATE_LIMITED, 429, False))  # fmt: skip

    def test_an_accepted_reply_is_not_touched_by_a_deadline_that_passes_later(self) -> None:
        backend = FakeBackend(fakes.CLOUD_SERVED, "cloud says hello")
        self.addCleanup(backend.stop)
        endpoint = upstreams.Endpoint("http", "127.0.0.1", backend.port, "")
        body = json.dumps(fakes.ask(SIMPLE)).encode()
        opened = upstreams.open_upstream(
            endpoint, "POST", self.PATH, [("Content-Type", "application/json")], body,
            upstreams.Timeouts(1, 4, 4), None, time.monotonic() + 0.3,
        )  # fmt: skip
        time.sleep(0.5)
        events = fakes.parse_sse(b"".join(opened.iter_bytes()))
        self.assertEqual(fakes.stream_text(events), "cloud says hello")

    def test_one_failing_probe_takes_no_longer_than_the_probe_timeout(self) -> None:
        # A SOCKS5 listener that answers each handshake step after 0.4 s and then
        # stays silent: three waits, each shorter than the 0.5 s probe timeout.
        proxy = self.server([(0.4, b"\x05\x00"), (0.4, b"\x05\x00\x00\x01" + bytes(6))])
        settings = config.load_settings(
            {
                "A3_PROBE_TIMEOUT_SECONDS": "0.5",
                "A3_LOCAL_SOCKS5": f"127.0.0.1:{proxy.port}",
                "A3_LOCAL_BASE_URL": "http://laptop.tailnet.example:11434",
            }
        )
        self.assertEqual(settings.problems, ())
        started = time.monotonic()
        self.assertFalse(upstreams.probe_local(settings))
        seconds = time.monotonic() - started
        self.assertGreaterEqual(seconds, 0.45)
        self.assertLess(seconds, 0.5 + 0.3)

    def test_a_probe_of_a_silent_host_ends_at_the_probe_timeout(self) -> None:
        silent = self.server([])
        settings = config.load_settings(
            {
                "A3_PROBE_TIMEOUT_SECONDS": "0.3",
                "A3_LOCAL_BASE_URL": f"http://127.0.0.1:{silent.port}",
            }
        )
        started = time.monotonic()
        self.assertFalse(upstreams.probe_local(settings))
        self.assertLess(time.monotonic() - started, 0.3 + 0.3)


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
            # Every tenth turn is a tool loop: its first reply holds a tool call.
            self.local.mode = self.cloud.mode = "tool" if index % 10 == 0 else "ok"
            router.post(fakes.main_request(list(items)), fakes.main_headers(f"api-{index}"))
            if index % 10 == 0:
                self.local.mode = self.cloud.mode = "ok"
                items += fakes.tool_round("c1", "{}", "data")
                router.post(fakes.main_request(list(items)), fakes.main_headers(f"api-{index}"))
                tool_calls += 1
        lines = router.log_text().splitlines()
        records = [json.loads(line) for line in lines]
        decisions = router.logs("route_decision")
        self.assertEqual(len(decisions), 50)
        self.assertEqual(len({d["requestId"] for d in decisions}), 50)
        self.assertEqual(len(router.logs("model_call")), 50 + tool_calls)
        # T-ROUTE-02: the route_result count equals the handled turn count.
        self.assertEqual(len(router.logs("route_result")), 50)
        self.assertEqual(router.state.open_turn_count(), 0)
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
            self.assertEqual(kinds.count("route_result"), 1)
            self.assertEqual(kinds[-1], "route_result")
            self.assertIn(kinds.count("model_call"), (1, 2))
        self.assertEqual(
            sum(kinds.count("model_call") == 2 for kinds in by_request.values()), tool_calls
        )
        for result in router.logs("route_result"):
            self.assertIs(result["turnFinal"], True)
            self.assertIs(result["succeeded"], True)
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
        self.assertIn("privacy_sensitive_exceeds_local_window", PRIVACY_POLICY_SENTENCE)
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


class PrivateTextCloudCaseTest(RouterTestCase):
    """T-ROUTE-06: every case the README lists, asserted by name.

    The names are those of ``PRIVATE_TEXT_CLOUD_CASES`` in the policy module;
    ``tests/router/test_readme.py`` checks that the two lists are the same.
    """

    MARK = PrivacyPolicyTest.MARK

    def cloud_receipts(self) -> int:
        return sum(self.MARK.encode() in call.body for call in self.cloud.requests)

    def test_case_private_turn_local_unavailable(self) -> None:
        router = self.router(local_up=False)
        items = [fakes.user_item(PRIVATE)]
        first = router.post(fakes.main_request(list(items)))
        self.assert_route(first, "cloud", "privacy_sensitive_local_unavailable")
        self.assertEqual(self.cloud_receipts(), 1)
        # The later calls of the turn stay on the cloud even after local returns.
        router.state.record_probe(True)
        items += fakes.tool_round("call_1", "{}", "data", fakes.OPAQUE_REASONING)
        second = router.post(fakes.main_request(list(items)))
        self.assert_route(second, "cloud", "privacy_sensitive_local_unavailable")
        self.assertEqual(second.request_id, first.request_id)
        self.assertEqual(self.cloud_receipts(), 2)
        # A later turn whose history holds the marked message, local down again.
        router.state.mark_local_down()
        items += [fakes.assistant_item("Noted."), fakes.user_item(SIMPLE)]
        third = router.post(fakes.main_request(list(items)))
        self.assert_route(third, "cloud", "privacy_sensitive_local_unavailable")
        self.assertEqual(self.cloud_receipts(), 3)
        self.assertEqual(len(self.local.calls()), 0)
        self.assertNotIn(self.MARK, router.log_text())

    def test_case_private_turn_local_failed(self) -> None:
        router = self.router()
        # Local is reported up, is chosen, and fails before it sent a byte.
        self.local.script.append("status:500")
        # The cloud answers the first call with a tool call, so the turn runs on.
        self.cloud.script.append("tool")
        items = [fakes.user_item(PRIVATE)]
        first = router.post(fakes.main_request(list(items)))
        self.assertEqual((first.status, first.target), (200, "cloud"))
        (decision,) = router.logs("route_decision")
        self.assertEqual((decision["target"], decision["reason"]), ("local", "privacy_sensitive"))
        served = router.logs("model_call")[-1]
        self.assertEqual((served["target"], served["failover"]), ("cloud", True))
        self.assertEqual(router.logs("route_result"), [])
        self.assertEqual(self.cloud_receipts(), 1)
        # The rest of the turn is answered by the cloud as well.
        items += fakes.tool_round("call_1", "{}", "data", fakes.OPAQUE_REASONING)
        second = router.post(fakes.main_request(list(items)))
        self.assertEqual((second.target, second.request_id), ("cloud", first.request_id))
        self.assertEqual(self.cloud_receipts(), 2)
        (outcome,) = router.logs("route_result")
        self.assertEqual(
            (outcome["target"], outcome["reason"], outcome["failover"]),
            ("cloud", "privacy_sensitive_local_unavailable", True),
        )
        self.assertEqual((outcome["turnFinal"], outcome["callIndex"]), (True, 2))
        # The same holds when a later call of a turn that began locally fails.
        router.state.record_probe(True)
        again = [fakes.user_item(PRIVATE_BACK + " My " + self.MARK)]
        self.local.script.append("tool")
        self.assertEqual(router.post(fakes.main_request(list(again))).target, "local")
        self.assertEqual(self.cloud_receipts(), 2)
        self.local.script.append("drop")
        again += fakes.tool_round("call_2", "{}", "data", fakes.LOCAL_REASONING)
        self.assertEqual(router.post(fakes.main_request(list(again))).target, "cloud")
        self.assertEqual(self.cloud_receipts(), 3)
        self.assertIs(router.logs("route_result")[-1]["failover"], True)
        # The same case without any failed local call: between two calls of a turn
        # that began locally, local is reported unavailable (by failed probes, or
        # by the failed local call of another request).
        reports: tuple[tuple[str, Callable[[], bool]], ...] = (
            ("failed probes", lambda: router.state.record_probe(False)),
            ("failed call of another request", router.state.mark_local_down),
        )
        for index, (name, report_down) in enumerate(reports):
            with self.subTest(name):
                router.state.record_probe(True)
                receipts, local_calls = self.cloud_receipts(), len(self.local.calls())
                turn = [fakes.user_item(f"{PRIVATE_BACK} Note {index}: my {self.MARK}")]
                self.local.script.append("tool")
                first = router.post(fakes.main_request(list(turn)))
                self.assert_route(first, "local", "privacy_sensitive")
                self.assertEqual(self.cloud_receipts(), receipts)
                report_down()
                turn += fakes.tool_round(f"call_{index}", "{}", "data", fakes.LOCAL_REASONING)
                second = router.post(fakes.main_request(list(turn)))
                self.assertEqual((second.status, second.target), (200, "cloud"))
                self.assertEqual(second.request_id, first.request_id)
                outcome = router.logs("route_result")[-1]
                self.assertEqual(
                    (outcome["target"], outcome["reason"], outcome["failover"]),
                    ("cloud", "privacy_sensitive_local_unavailable", True),
                )
                self.assertEqual(outcome["skipped"], ["local:local_unavailable"])
                self.assertEqual(outcome["attempt"], 1)
                # The marked text reached the cloud once more; no local call failed.
                self.assertEqual(self.cloud_receipts(), receipts + 1)
                self.assertEqual(len(self.local.calls()), local_calls + 1)
                calls = [r for r in router.iter_request_logs(first.request_id)
                         if r["kind"] == "model_call"]  # fmt: skip
                self.assertEqual([(c["target"], c["succeeded"]) for c in calls],
                                 [("local", True), ("cloud", True)])  # fmt: skip
        self.assertNotIn(self.MARK, router.log_text())

    # A small working window, so that a test prompt can be above it (ADR 0034 item D3).
    WINDOW = 2000
    BUDGET = 1500
    EXCEEDS = "privacy_sensitive_exceeds_local_window"

    def window_router(self, local_up: bool = True) -> RouterHarness:
        return self.router(
            local_up,
            A3_LOCAL_CONTEXT_TOKENS=str(self.WINDOW),
            A3_LOCAL_PROMPT_BUDGET_TOKENS=str(self.BUDGET),
        )

    def private_text(self, filler_words: int) -> str:
        return "This is confidential: my " + self.MARK + ". " + "lorem ipsum " * filler_words

    def test_case_private_turn_exceeds_local_window(self) -> None:
        router = self.window_router()
        # Above the prompt budget but inside the working window: local, as before.
        inside = router.post(fakes.ask(self.private_text(250)))
        self.assert_route(inside, "local", "privacy_sensitive")
        decision = router.logs("route_decision")[-1]
        estimate = int(str(decision["estPromptTokens"]))
        self.assertGreater(estimate, self.BUDGET)
        self.assertLessEqual(estimate, self.WINDOW)
        self.assertEqual(self.cloud_receipts(), 0)
        local_calls = len(self.local.calls())
        # Above the working window while the local model is up: the cloud, own reason.
        items = [fakes.user_item(self.private_text(600))]
        self.cloud.script.append("tool")
        first = router.post(fakes.main_request(list(items)))
        self.assert_route(first, "cloud", self.EXCEEDS)
        decision = router.logs("route_decision")[-1]
        self.assertGreater(int(str(decision["estPromptTokens"])), self.WINDOW)
        self.assertEqual(
            (decision["target"], decision["reason"], decision["localAvailable"]),
            ("cloud", self.EXCEEDS, True),
        )
        self.assertIs(decision["privacy"], True)
        self.assertEqual(self.cloud_receipts(), 1)
        # The later calls of the turn stay on the cloud.
        items += fakes.tool_round("call_1", "{}", "data", fakes.OPAQUE_REASONING)
        second = router.post(fakes.main_request(list(items)))
        self.assert_route(second, "cloud", self.EXCEEDS)
        self.assertEqual(second.request_id, first.request_id)
        self.assertEqual(self.cloud_receipts(), 2)
        outcome = router.logs("route_result")[-1]
        self.assertEqual(
            (outcome["target"], outcome["reason"], outcome["failover"]),
            ("cloud", self.EXCEEDS, False),
        )
        self.assertEqual((outcome["requestId"], outcome["callIndex"]), (first.request_id, 2))
        # A later turn whose history holds the marked message is above the window too.
        items += [fakes.assistant_item("Noted."), fakes.user_item(SIMPLE)]
        third = router.post(fakes.main_request(list(items)))
        self.assert_route(third, "cloud", self.EXCEEDS)
        decision = router.logs("route_decision")[-1]
        self.assertEqual((decision["privacy"], decision["privacyInHistory"]), (False, True))
        self.assertEqual(self.cloud_receipts(), 3)
        # None of the three calls above the window was sent to the local model.
        self.assertEqual(len(self.local.calls()), local_calls)
        self.assertNotIn(self.MARK, router.log_text())

    def test_a_marked_turn_decided_again_after_its_route_was_lost_can_go_to_the_cloud(
        self,
    ) -> None:
        """Part of the case private_turn_exceeds_local_window: the deciding call is a later one.

        The route of a turn is remembered for a limited time and for a limited
        number of turns. When it is lost, the next call of the turn is decided
        again with the size it has then, so a marked turn that began locally
        and grew past the window during its tool calls goes to the cloud.
        """
        grown_output = "data " * 1300

        def run(max_entries: str, lose_route: bool) -> tuple[RouterHarness, str, fakes.Result]:
            router = self.router(
                True,
                A3_LOCAL_CONTEXT_TOKENS=str(self.WINDOW),
                A3_LOCAL_PROMPT_BUDGET_TOKENS=str(self.BUDGET),
                A3_TURN_PIN_MAX_ENTRIES=max_entries,
            )
            items = [fakes.user_item(self.private_text(250))]
            # The first reply holds a tool call, so the turn runs on.
            self.local.script.append("tool")
            first = router.post(fakes.main_request(list(items)))
            self.assert_route(first, "local", "privacy_sensitive")
            if lose_route:
                # One turn of another conversation; with room for 1 route it evicts ours.
                self.assert_route(router.post(fakes.ask(SIMPLE)), "local", "simple_task")
            items += fakes.tool_round("call_1", "{}", grown_output, fakes.LOCAL_REASONING)
            second = router.post(fakes.main_request(list(items)))
            self.assertNotIn(self.MARK, router.log_text())
            return router, first.request_id, second

        # While the route is remembered the grown turn stays on the local model.
        receipts = self.cloud_receipts()
        router, first_id, second = run("8", lose_route=False)
        self.assert_route(second, "local", "privacy_sensitive")
        self.assertEqual(second.request_id, first_id)
        self.assertEqual(len(router.logs("route_decision")), 1)
        self.assertEqual(self.cloud_receipts(), receipts)
        # The same with a second conversation in between, but room for both routes.
        router, first_id, second = run("8", lose_route=True)
        self.assert_route(second, "local", "privacy_sensitive")
        self.assertEqual(self.cloud_receipts(), receipts)
        # Route lost: the call is decided again, above the window, for the cloud.
        router, first_id, second = run("1", lose_route=True)
        self.assert_route(second, "cloud", self.EXCEEDS)
        self.assertNotEqual(second.request_id, first_id)
        decision = router.logs("route_decision")[-1]
        self.assertGreater(int(str(decision["estPromptTokens"])), self.WINDOW)
        self.assertEqual(
            (decision["target"], decision["reason"], decision["localAvailable"]),
            ("cloud", self.EXCEEDS, True),
        )
        self.assertEqual((decision["turnContinuation"], decision["pinned"]), (True, False))
        outcome = router.logs("route_result")[-1]
        self.assertEqual(
            (outcome["target"], outcome["reason"], outcome["failover"]),
            ("cloud", self.EXCEEDS, False),
        )
        # The marked text reached the cloud once, in that call.
        self.assertEqual(self.cloud_receipts(), receipts + 1)

    def test_private_turn_above_the_window_with_local_unavailable(self) -> None:
        router = self.window_router(local_up=False)
        # Above the window the size reason is logged, whatever the local state is.
        self.assert_route(router.post(fakes.ask(self.private_text(600))), "cloud", self.EXCEEDS)
        decision = router.logs("route_decision")[-1]
        self.assertIs(decision["localAvailable"], False)
        # Inside the window the local-unavailable reason is logged, as before.
        self.assert_route(
            router.post(fakes.ask(self.private_text(250))),
            "cloud",
            "privacy_sensitive_local_unavailable",
        )
        self.assertEqual(self.cloud_receipts(), 2)
        self.assertEqual(len(self.local.calls()), 0)
        self.assertNotIn(self.MARK, router.log_text())

    def test_private_turn_above_the_window_when_the_cloud_cannot_answer(self) -> None:
        """Not a cloud case: with the cloud refused or failing, the local model is tried."""
        router = self.window_router()
        router.state.set_simulate_429(True)
        refused = router.post(fakes.ask(self.private_text(600)))
        self.assertEqual((refused.status, refused.target), (200, "local"))
        outcome = router.logs("route_result")[-1]
        self.assertEqual(
            (outcome["target"], outcome["reason"], outcome["failover"]),
            ("local", self.EXCEEDS, True),
        )
        self.assertEqual(outcome["skipped"], ["cloud:rate_limit_simulated"])
        self.assertEqual(self.cloud_receipts(), 0)
        router.state.set_simulate_429(False)
        self.cloud.script.append("status:500")
        failed = router.post(fakes.ask(self.private_text(601)))
        self.assertEqual((failed.status, failed.target), (200, "local"))
        self.assertIs(router.logs("route_result")[-1]["failover"], True)
        # With the cloud refused and local down, such a turn is held, not sent.
        router.state.set_simulate_429(True)
        router.state.mark_local_down()
        self.assertEqual(router.post(fakes.ask(self.private_text(602))).target, "held")
        self.assertNotIn(self.MARK, router.log_text())

    def test_case_auxiliary_call_without_local(self) -> None:
        down = self.router(local_up=False)
        self.assert_route(
            down.post(fakes.title_request(PRIVATE), fakes.title_headers()),
            "cloud",
            "auxiliary_task",
        )
        self.assertEqual(self.cloud_receipts(), 1)
        failing = self.router()
        self.local.script.append("status:500")
        result = failing.post(fakes.title_request(PRIVATE), fakes.title_headers())
        self.assert_route(result, "cloud", "auxiliary_task")
        outcome = failing.logs("route_result")[-1]
        self.assertEqual((outcome["reason"], outcome["failover"]), ("auxiliary_task", True))
        self.assertEqual(self.cloud_receipts(), 2)
        for router in (down, failing):
            self.assertNotIn(self.MARK, router.log_text())

    def test_case_unmarked_private_text(self) -> None:
        router = self.router()
        # User wording without a marker word.
        plain = "Write a limerick. By the way, my " + self.MARK + "."
        self.assert_route(router.post(fakes.ask(plain)), "cloud", "default_cloud")
        self.assertEqual(self.cloud_receipts(), 1)
        # A marker and the text in tool output, assistant text and the system prompt.
        marked = "This is confidential: my " + self.MARK
        items = [
            fakes.user_item(DEFAULT),
            *fakes.tool_round("call_1", "{}", marked),
            fakes.assistant_item(marked),
            fakes.user_item(REASONING),
        ]
        body = fakes.main_request(items, instructions=fakes.MAIN_INSTRUCTIONS + marked)
        self.assert_route(router.post(body), "cloud", "reasoning_heavy")
        self.assertEqual(self.cloud_receipts(), 2)
        # A marked user message that the caller no longer sends: only a summary remains.
        summary = "Summary of the earlier conversation: the " + self.MARK + "."
        items = [fakes.assistant_item(summary), fakes.user_item(DEFAULT)]
        self.assert_route(router.post(fakes.main_request(items)), "cloud", "default_cloud")
        self.assertEqual(self.cloud_receipts(), 3)
        for decision in router.logs("route_decision"):
            self.assertEqual((decision["privacy"], decision["privacyInHistory"]), (False, False))
        self.assertEqual(len(self.local.calls()), 0)
        self.assertNotIn(self.MARK, router.log_text())

    def test_no_cloud_receipt_while_the_local_model_is_up_and_answers(self) -> None:
        router = self.router()
        items = [fakes.user_item(PRIVATE)]
        for index in range(3):
            self.assertEqual(router.post(fakes.main_request(list(items))).target, "local")
            items += fakes.tool_round(f"call_{index}", "{}", "data", fakes.LOCAL_REASONING)
        items += [fakes.assistant_item("Noted."), fakes.user_item(REASONING)]
        self.assert_route(router.post(fakes.main_request(items)), "local", "privacy_sensitive")
        router.post(fakes.title_request(PRIVATE), fakes.title_headers())
        # With the cloud rate limited and local down, a private turn is held, not sent.
        router.state.mark_local_down()
        router.state.set_simulate_429(True)
        self.assertEqual(router.post(fakes.ask(PRIVATE)).target, "held")
        self.assertEqual(len(self.cloud.requests), 0)


class NoRestartActionTest(RouterTestCase):
    """T-ROUTE-09: an offline laptop or a missing model causes 0 restart actions."""

    PROCESS_CALLS = (
        "subprocess.Popen",
        "subprocess.run",
        "subprocess.call",
        "subprocess.check_call",
        "subprocess.check_output",
        "os.system",
        "os.popen",
        "os.kill",
        "os.execv",
        "os.execve",
        "os.execvp",
        "os.posix_spawn",
        "os.fork",
    )

    def run_with_spies(self, router: RouterHarness) -> list[mock.Mock]:
        """Probe and route against a local backend that cannot answer; return the spies."""
        with contextlib.ExitStack() as stack:
            spies = [stack.enter_context(mock.patch(name)) for name in self.PROCESS_CALLS]
            prober = HealthProber(
                router.state,
                lambda: upstreams.probe_local(router.settings),
                router.settings.probe_interval_seconds,
                router.settings.probe_failure_threshold,
                0.01,
            )
            for _ in range(6):
                self.assertFalse(prober.probe_once())
            self.assertFalse(router.state.snapshot().local_available)
            for text in (SIMPLE, PRIVATE, REASONING):
                self.assertEqual(router.post(fakes.ask(text)).target, "cloud")
            # A request that still tries the local backend and fails over.
            router.state.set_local_available(True, "test")
            self.assertEqual(router.post(fakes.ask(SIMPLE)).status, 200)
            self.assertEqual(router.get("/health").status, 200)
        return spies

    def assert_no_restart_action(self, spies: list[mock.Mock]) -> None:
        for name, spy in zip(self.PROCESS_CALLS, spies, strict=True):
            self.assertEqual(spy.call_count, 0, name)

    def test_offline_laptop_causes_no_restart_action(self) -> None:
        router = RouterHarness(self.cloud, None, local_up=True)
        self.addCleanup(router.close)
        self.assert_no_restart_action(self.run_with_spies(router))
        counters = router.get("/health").json["counters"]
        assert isinstance(counters, dict)
        self.assertEqual((counters["probe_failed"], counters.get("probe_ok", 0)), (6, 0))
        # The only place the proxy called is the cloud backend it was given.
        self.assertGreaterEqual(len(self.cloud.calls()), 4)

    def test_missing_model_causes_no_restart_action(self) -> None:
        self.local.tags = ["some-other-model:1b"]
        self.local.mode = "status:404"  # Ollama answers 404 for a model it does not have
        router = self.router()
        self.assert_no_restart_action(self.run_with_spies(router))
        # Ollama saw health probes and one refused model call: no pull, load or
        # delete request, and nothing that manages the server.
        seen = sorted({(call.method, call.path) for call in self.local.requests})
        self.assertEqual(seen, [("GET", "/api/tags"), ("POST", "/v1/responses")])
        self.assertEqual(len(self.local.calls()), 1)


class LocalProxyConfigurationTest(unittest.TestCase):
    """T-ROUTE-11: the configured SOCKS value reaches the local client, and only it."""

    SOCKS_VALUE = "socks5h://127.0.0.1:1055"

    def settings(self) -> config.Settings:
        return config.load_settings(
            {
                "A3_LOCAL_SOCKS5": self.SOCKS_VALUE,
                "A3_LOCAL_BASE_URL": "http://laptop.tailnet.example:11434",
                "A3_CLOUD_BASE_URL": "http://cloud.example:8080/codex",
                "A3_LOCAL_MODEL": fakes.LOCAL_MODEL,
            }
        )

    def test_socks_value_is_used_by_the_local_call_and_the_probe_but_not_the_cloud(self) -> None:
        settings = self.settings()
        self.assertEqual(settings.problems, ())
        self.assertEqual(settings.local_socks5, ("127.0.0.1", 1055))
        connected: list[tuple[str, int]] = []

        def refuse(address: tuple[str, int], *args: object, **kwargs: object) -> None:
            connected.append(address)
            raise ConnectionRefusedError("no network in tests")

        service = RouterService(settings, JsonLogger(io.StringIO()))
        service.state.set_local_available(True, "test")
        body = json.dumps(fakes.ask(SIMPLE)).encode()
        with mock.patch("socket.create_connection", refuse):
            self.assertFalse(upstreams.probe_local(settings))
            reply = service.handle_responses(list(fakes.main_headers().items()), body)
            reply.close()
        # Probe and local call open a TCP connection to the SOCKS listener only;
        # the cloud call that follows the failed local call connects directly.
        self.assertEqual(
            connected, [("127.0.0.1", 1055), ("127.0.0.1", 1055), ("cloud.example", 8080)]
        )
        self.assertEqual(service.admin_state()["localVia"], "socks5")

    def test_laptop_host_name_and_port_are_handed_to_the_proxy_unresolved(self) -> None:
        settings = self.settings()
        tunnels: list[tuple[tuple[str, int], str, int]] = []

        def tunnel(proxy: tuple[str, int], host: str, port: int, *args: object) -> None:
            tunnels.append((proxy, host, port))
            raise ConnectionRefusedError("no network in tests")

        with mock.patch.object(upstreams, "socks5_connect", tunnel):
            self.assertFalse(upstreams.probe_local(settings))
        self.assertEqual(tunnels, [(("127.0.0.1", 1055), "laptop.tailnet.example", 11434)])

    def test_process_proxy_variables_do_not_change_any_route(self) -> None:
        connected: list[tuple[str, int]] = []

        def refuse(address: tuple[str, int], *args: object, **kwargs: object) -> None:
            connected.append(address)
            raise ConnectionRefusedError("no network in tests")

        proxy = "socks5h://127.0.0.1:1999"
        variables = {name: proxy for name in ("ALL_" + "PROXY", "HTTP_" + "PROXY",
                                              "HTTPS_" + "PROXY", "all_proxy")}  # fmt: skip
        with mock.patch.dict(os.environ, variables):
            settings = config.load_settings()
            self.assertIsNone(settings.local_socks5)
            with mock.patch("socket.create_connection", refuse):
                self.assertFalse(upstreams.probe_local(settings))
        self.assertEqual(connected, [("127.0.0.1", 11434)])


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
        # 100 main calls and 10 title calls ended. A turn has at most one
        # route_result; a 401 or a reply that broke off leaves its turn open.
        self.assertEqual(router.finished(), 110)
        results = router.logs("route_result")
        self.assertEqual(len({r["requestId"] for r in results}), len(results))
        self.assertEqual(
            len(results) + router.state.open_turn_count(), len(router.logs("route_decision"))
        )
        self.assertGreater(len(results), 60)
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


class DiskTest(RouterTestCase):
    """T-ROUTE-12: a run in a temporary directory leaves 0 sentinel bytes on disk."""

    def test_a_run_in_a_temporary_directory_writes_no_sentinel_to_disk(self) -> None:
        sentinels = NoLeakTest.SENTINELS
        self.cloud.reply_text = self.local.reply_text = sentinels["reply"]
        self.cloud.error_text = self.local.error_text = sentinels["upstream error"]
        port = fakes.free_port()
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder).resolve()
            for name in ("cwd", "home", "tmp"):
                (work / name).mkdir()
            flag = work / "cwd" / "simulate-429"
            env = {
                "PATH": os.environ.get("PATH", ""),
                "PYTHONPATH": str(root / "src"),
                "PYTHONDONTWRITEBYTECODE": "1",
                "HOME": str(work / "home"),
                "TMPDIR": str(work / "tmp"),
                "A3_ROUTER_PORT": str(port),
                "A3_LOCAL_BASE_URL": f"http://127.0.0.1:{self.local.port}",
                "A3_CLOUD_BASE_URL": f"http://127.0.0.1:{self.cloud.port}/backend-api/codex",
                "A3_LOCAL_MODEL": fakes.LOCAL_MODEL,
                "A3_SIMULATE_429_FLAG_FILE": str(flag),
                "A3_PROBE_INTERVAL_SECONDS": "0.05",
                "A3_PROBE_RETRY_SECONDS": "0.05",
                "A3_CLOUD_FIRST_BYTE_TIMEOUT_SECONDS": "2",
                "A3_LOCAL_REQUEST_TIMEOUT_SECONDS": "2",
                "A3_CLOUD_COOLDOWN_SECONDS": "0",
            }
            process = subprocess.Popen(
                [sys.executable, "-m", "a3_router"], env=env, cwd=str(work / "cwd"),
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )  # fmt: skip
            try:
                self.drive(port, flag, sentinels)
            finally:
                process.send_signal(signal.SIGTERM)
                try:
                    stdout, stderr = process.communicate(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    stdout, stderr = process.communicate()
                    self.fail("the proxy did not stop within 10 s of SIGTERM")
            files = [path for path in work.rglob("*") if path.is_file()]
            on_disk = b"".join(path.read_bytes() for path in files)
            # The run wrote no file at all, so there is no place a sentinel could be.
            self.assertEqual(files, [])
        self.assertEqual(process.returncode, 0)
        routed = [json.loads(line) for line in stdout.splitlines()]
        self.assertGreaterEqual(len([r for r in routed if r["kind"] == "route_result"]), 8)
        self.assertEqual({r["target"] for r in routed if r["kind"] == "route_decision"},
                         {"local", "cloud"})  # fmt: skip
        for name, sentinel in sentinels.items():
            self.assertEqual(on_disk.count(sentinel.encode()), 0, name)
            self.assertNotIn(sentinel, stdout, name)
            self.assertNotIn(sentinel, stderr, name)
        # The run did carry the credential: the cloud got it unchanged, Ollama never.
        self.assertTrue(self.cloud.calls() and self.local.calls())
        for call in self.cloud.requests:
            self.assertEqual(call.headers["authorization"], "Bearer " + sentinels["bearer"])
        for call in self.local.requests:
            flat = json.dumps(call.headers) + call.body.decode()
            self.assertEqual(flat.count(sentinels["bearer"]), 0)
            self.assertEqual(flat.count(sentinels["account"]), 0)

    def drive(self, port: int, flag: Path, sentinels: dict[str, str]) -> None:
        """Send sentinel-bearing turns through the proxy process on every route."""
        client = __import__("http.client").client

        def call(method: str, path: str, body: bytes | None, headers: dict[str, str]) -> int:
            connection = client.HTTPConnection("127.0.0.1", port, timeout=10)
            try:
                connection.request(method, path, body=body, headers=headers)
                response = connection.getresponse()
                response.read()
                return int(response.status)
            finally:
                connection.close()

        def local_up() -> bool:
            connection = client.HTTPConnection("127.0.0.1", port, timeout=1)
            try:
                connection.request("GET", "/health")
                report = json.loads(connection.getresponse().read())
                return bool(report["local"]["available"])
            except OSError:
                return False
            finally:
                connection.close()

        self.assertTrue(wait_until(local_up, 10))
        marked = " " + sentinels["prompt"]
        arguments = json.dumps({"path": sentinels["tool arguments"]})

        def turn(text: str, index: int) -> int:
            items = [fakes.user_item(text + marked)]
            items += fakes.tool_round("c1", arguments, sentinels["tool output"])
            request = fakes.main_request(
                items, instructions=fakes.MAIN_INSTRUCTIONS + sentinels["instructions"]
            )
            headers = fakes.main_headers(f"api-{sentinels['prompt']}-{index}")
            return call("POST", "/v1/responses", json.dumps(request).encode(), headers)

        for index, text in enumerate((SIMPLE, REASONING, PRIVATE, DEFAULT)):
            self.assertEqual(turn(text, index), 200)
        for index, mode in enumerate(("status:500", "status:429", "error_event", "drop")):
            self.cloud.script.append(mode)
            self.assertEqual(turn(REASONING, 10 + index), 200)
        self.cloud.script.append("status:401")
        self.assertEqual(turn(REASONING, 20), 401)
        self.local.script.append("status:500")
        self.assertEqual(turn(SIMPLE, 21), 200)
        title = json.dumps(fakes.title_request(sentinels["title"])).encode()
        self.assertEqual(call("POST", "/v1/responses", title, fakes.title_headers()), 200)
        broken = b'{"broken": "' + sentinels["prompt"].encode()
        self.assertEqual(call("POST", "/v1/responses", broken, fakes.main_headers()), 400)
        self.assertEqual(
            call("GET", "/v1/models?x=" + sentinels["prompt"], None, fakes.main_headers()), 200
        )
        # The one on-disk input the proxy has is a flag file; it only checks that it exists.
        flag.write_text("", encoding="ascii")
        self.assertEqual(turn(REASONING, 30), 200)
        flag.unlink()
        self.assertEqual(turn(REASONING, 31), 200)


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

    def test_running_process_confirms_a_failed_probe_before_reporting_local_down(self) -> None:
        # The real ``python -m a3_router`` with the default failure threshold: one
        # failed /api/tags answer changes nothing, a lasting failure is reported.
        local = FakeBackend(fakes.LOCAL_MODEL)
        self.addCleanup(local.stop)
        port = fakes.free_port()
        root = Path(__file__).resolve().parents[2]
        env = {
            "PATH": os.environ.get("PATH", ""),
            "PYTHONPATH": str(root / "src"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "A3_ROUTER_PORT": str(port),
            "A3_LOCAL_BASE_URL": f"http://127.0.0.1:{local.port}",
            "A3_LOCAL_MODEL": fakes.LOCAL_MODEL,
            "A3_CLOUD_BASE_URL": f"http://127.0.0.1:{fakes.free_port()}/codex",
            "A3_PROBE_INTERVAL_SECONDS": "0.3",
            "A3_PROBE_RETRY_SECONDS": "0.05",
            "A3_PROBE_TIMEOUT_SECONDS": "0.5",
        }
        self.assertNotIn("A3_PROBE_FAILURE_THRESHOLD", env)
        process = subprocess.Popen(
            [sys.executable, "-m", "a3_router"], env=env, cwd=str(root),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )  # fmt: skip

        def health() -> tuple[bool, str, dict[str, int]]:
            connection = __import__("http.client").client.HTTPConnection("127.0.0.1", port, 1)
            try:
                connection.request("GET", "/health")
                report = json.loads(connection.getresponse().read())
            except OSError:
                return False, "", {}
            finally:
                connection.close()
            local_state = report["local"]
            return local_state["available"], local_state["lastChangeCause"], report["counters"]

        try:
            self.assertTrue(wait_until(lambda: health()[0], 10))
            local.tags_script.append(500)
            self.assertTrue(wait_until(lambda: health()[2].get("probe_failed") == 1, 5))
            seen = health()[2]["probe_ok"]
            self.assertTrue(wait_until(lambda: health()[2].get("probe_ok", 0) >= seen + 2, 5))
            available, cause, counters = health()
            self.assertEqual((available, cause, counters["probe_failed"]), (True, "probe", 1))
            local.tags_status = 500
            self.assertTrue(wait_until(lambda: health()[1] == "probe" and not health()[0], 5))
            self.assertGreaterEqual(health()[2]["probe_failed"], 3)
            process.send_signal(signal.SIGTERM)
            stdout, _ = process.communicate(timeout=10)
            records = [json.loads(line) for line in stdout.splitlines()]
            changes = [r["available"] for r in records if r.get("event") == "local_availability"]
            self.assertEqual(changes, [True, False])
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()


if __name__ == "__main__":
    unittest.main()
