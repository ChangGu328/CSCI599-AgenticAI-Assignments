"""One ``route_result`` per user turn (ADR 0034 item D1, T-ROUTE-02).

A completed reply that holds no tool call for the caller ends the turn and gets
the single ``route_result`` line with ``turnFinal`` true. Earlier calls of the
turn log ``model_call`` only. A turn that never gets such a reply is closed by
a flush line after an idle limit, or when the router stops. Everything runs
against in-process fakes on 127.0.0.1; times come from a fake clock where a
limit has to pass.
"""

from __future__ import annotations

import http.client
import io
import json
import os
import signal
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from a3_router import config, synth, upstreams
from a3_router.logs import JsonLogger
from a3_router.service import (
    FLUSH_IDLE,
    FLUSH_STOPPING,
    Reply,
    RouterService,
)
from a3_router.state import RouterState, TurnFlusher

from . import fakes
from .fakes import FakeBackend, RouterHarness

SIMPLE = "What is 12 times 9?"
REASONING = "Explain step by step why the sky is blue."
PRIVATE = "This is confidential: remind me my locker code is on a sticky note."
IDLE = 300.0


def wait_until(condition: object, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if callable(condition) and condition():
            return True
        time.sleep(0.01)
    return False


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class TurnCase(unittest.TestCase):
    def setUp(self) -> None:
        self.cloud = FakeBackend(fakes.CLOUD_SERVED, "cloud says hello")
        self.local = FakeBackend(fakes.LOCAL_SERVED, "local says hello")
        self.addCleanup(self.cloud.stop)
        self.addCleanup(self.local.stop)

    def router(self, local_up: bool = True, **env: str) -> RouterHarness:
        harness = RouterHarness(self.cloud, self.local, env, local_up)
        self.addCleanup(harness.close)
        return harness

    def loop(
        self,
        router: RouterHarness,
        text: str,
        calls: int,
        session: str = "api-0123abcd",
        stream: bool = True,
    ) -> list[fakes.Result]:
        """Post the calls of one turn; the test scripts which replies hold a tool call."""
        items = [fakes.user_item(text)]
        results = []
        for index in range(calls):
            if index:
                items += fakes.tool_round(f"call_{index}", "{}", "data")
            body = fakes.main_request(list(items), stream=stream)
            results.append(router.post(body, fakes.main_headers(session)))
        return results

    def assert_one_result_per_turn(self, router: RouterHarness) -> None:
        """Every requestId has exactly 1 route_decision and 1 route_result."""
        by_request: dict[str, list[str]] = {}
        for record in router.turn_logs():
            by_request.setdefault(str(record["requestId"]), []).append(str(record["kind"]))
        self.assertTrue(by_request)
        for request_id, kinds in by_request.items():
            with self.subTest(request_id):
                self.assertEqual(kinds.count("route_decision"), 1)
                self.assertEqual(kinds.count("route_result"), 1)
                self.assertEqual(kinds[0], "route_decision")


class DirectCase(unittest.TestCase):
    """Drives ``RouterService`` without the HTTP server, on a fake clock."""

    def setUp(self) -> None:
        self.cloud = FakeBackend(fakes.CLOUD_SERVED, "cloud says hello")
        self.local = FakeBackend(fakes.LOCAL_SERVED, "local says hello")
        self.addCleanup(self.cloud.stop)
        self.addCleanup(self.local.stop)
        self.clock = FakeClock()
        self.stream = io.StringIO()
        self.settings = config.load_settings(
            {
                "A3_CLOUD_BASE_URL": f"http://127.0.0.1:{self.cloud.port}/backend-api/codex",
                "A3_LOCAL_BASE_URL": f"http://127.0.0.1:{self.local.port}",
                "A3_LOCAL_MODEL": fakes.LOCAL_MODEL,
                "A3_CONNECT_TIMEOUT_SECONDS": "1",
                "A3_CLOUD_FIRST_BYTE_TIMEOUT_SECONDS": "0.5",
                "A3_LOCAL_REQUEST_TIMEOUT_SECONDS": "0.5",
                "A3_STREAM_IDLE_TIMEOUT_SECONDS": "2",
            }
        )
        self.state = RouterState(self.settings, clock=self.clock)
        self.state.set_local_available(True, "test")
        self.service = RouterService(self.settings, JsonLogger(self.stream), self.state)

    def logs(self, kind: str | None = None) -> list[fakes.Json]:
        records = [json.loads(line) for line in self.stream.getvalue().splitlines()]
        return [r for r in records if kind is None or r["kind"] == kind]

    def open_call(self, body: fakes.Json, headers: dict[str, str] | None = None) -> Reply:
        raw = json.dumps(body).encode()
        return self.service.handle_responses(list((headers or fakes.main_headers()).items()), raw)

    def call(self, body: fakes.Json, headers: dict[str, str] | None = None) -> bytes:
        reply = self.open_call(body, headers)
        data = b"".join(reply.chunks)
        reply.close()
        return data


class PlainTurnTest(TurnCase):
    def test_a_plain_turn_logs_one_decision_one_call_and_one_final_result(self) -> None:
        router = self.router()
        result = router.post(fakes.ask(SIMPLE))
        kinds = [r["kind"] for r in router.turn_logs()]
        self.assertEqual(kinds, ["route_decision", "model_call", "route_result"])
        self.assertEqual({r["requestId"] for r in router.turn_logs()}, {result.request_id})
        (outcome,) = router.logs("route_result")
        self.assertIs(outcome["turnFinal"], True)
        self.assertIs(outcome["succeeded"], True)
        self.assertEqual((outcome["target"], outcome["servedModel"]), ("local", fakes.LOCAL_SERVED))
        self.assertEqual((outcome["callIndex"], outcome["failover"]), (1, False))
        self.assertEqual(router.state.open_turn_count(), 0)

    def test_non_streaming_replies_end_the_turn_only_without_a_tool_call(self) -> None:
        router = self.router()
        self.cloud.script += ["tool", "tool"]
        results = self.loop(router, REASONING, 3, stream=False)
        self.assertEqual([r.headers["content-type"] for r in results], ["application/json"] * 3)
        self.assertEqual(results[0].json["output"][0]["type"], "function_call")  # type: ignore[index]
        self.assertEqual(len(router.logs("model_call")), 3)
        (outcome,) = router.logs("route_result")
        self.assertEqual((outcome["turnFinal"], outcome["callIndex"]), (True, 3))
        self.assertEqual((outcome["stream"], outcome["succeeded"]), (False, True))
        plain = router.post(fakes.ask(SIMPLE, stream=False))
        self.assertEqual(plain.text, "local says hello")
        self.assertEqual(len(router.logs("route_result")), 2)
        self.assert_one_result_per_turn(router)


class ToolLoopTest(TurnCase):
    def test_tool_loops_of_two_and_three_calls_log_one_result_at_the_end(self) -> None:
        for calls in (2, 3):
            with self.subTest(calls=calls):
                router = self.router()
                self.local.script += ["tool"] * (calls - 1)
                items = [fakes.user_item(SIMPLE)]
                for index in range(1, calls):
                    result = router.post(fakes.main_request(list(items)))
                    self.assertEqual(result.events[-1]["type"], "response.completed")
                    # A reply that holds a tool call does not end the turn.
                    self.assertEqual(router.logs("route_result"), [])
                    self.assertEqual(len(router.logs("model_call")), index)
                    self.assertEqual(router.state.open_turn_count(), 1)
                    items += fakes.tool_round(f"call_{index}", "{}", "data")
                last = router.post(fakes.main_request(list(items)))
                self.assertEqual(last.text, "local says hello")
                self.assertEqual(len(router.logs("route_decision")), 1)
                calls_logged = router.logs("model_call")
                self.assertEqual([c["callIndex"] for c in calls_logged], list(range(1, calls + 1)))
                self.assertEqual([c["succeeded"] for c in calls_logged], [True] * calls)
                (outcome,) = router.logs("route_result")
                self.assertEqual((outcome["turnFinal"], outcome["callIndex"]), (True, calls))
                self.assertIs(outcome["succeeded"], True)
                self.assertEqual({r["requestId"] for r in router.turn_logs()}, {last.request_id})
                self.assertEqual(router.state.open_turn_count(), 0)

    def test_failover_inside_a_turn_still_gives_one_result(self) -> None:
        router = self.router()
        self.local.script += ["tool", "status:500"]
        self.cloud.script += ["tool"]
        results = self.loop(router, SIMPLE, 3)
        self.assertEqual([r.target for r in results], ["local", "cloud", "cloud"])
        self.assertEqual(len(router.logs("route_decision")), 1)
        calls = router.logs("model_call")
        self.assertEqual(
            [(c["target"], c["succeeded"]) for c in calls],
            [("local", True), ("local", False), ("cloud", True), ("cloud", True)],
        )
        self.assertEqual([c.get("failover") for c in calls], [False, None, True, False])
        (outcome,) = router.logs("route_result")
        self.assertEqual((outcome["target"], outcome["servedModel"]), ("cloud", fakes.CLOUD_SERVED))
        self.assertEqual(outcome["reason"], "simple_task_local_unavailable")
        self.assertEqual((outcome["turnFinal"], outcome["failover"]), (True, True))
        self.assertEqual((outcome["callIndex"], outcome["succeeded"]), (3, True))
        self.assert_one_result_per_turn(router)

    def test_a_first_call_that_fails_over_is_final_when_it_holds_no_tool_call(self) -> None:
        router = self.router()
        self.cloud.script.append("status:500")
        result = router.post(fakes.ask(REASONING))
        self.assertEqual(result.target, "local")
        (outcome,) = router.logs("route_result")
        self.assertEqual((outcome["turnFinal"], outcome["failover"]), (True, True))
        self.assertEqual(outcome["attempt"], 2)
        self.assert_one_result_per_turn(router)


class SyntheticMessageTest(TurnCase):
    def test_a_turn_that_ends_in_the_synthetic_message_gets_its_one_result(self) -> None:
        router = self.router()
        self.cloud.mode = self.local.mode = "status:500"
        for stream in (True, False):
            with self.subTest(stream=stream):
                before = len(router.logs("route_result"))
                router.state.record_probe(True)
                result = router.post(fakes.ask(REASONING, stream=stream))
                self.assertEqual((result.target, result.text), ("held", synth.UNAVAILABLE_MESSAGE))
                (outcome,) = router.logs("route_result")[before:]
                self.assertEqual((outcome["target"], outcome["succeeded"]), ("held", False))
                self.assertEqual((outcome["turnFinal"], outcome["callIndex"]), (True, 1))
                self.assertEqual(outcome["errorKind"], "no_backend_available")
        self.assert_one_result_per_turn(router)

    def test_a_later_call_that_ends_in_the_synthetic_message_closes_the_turn(self) -> None:
        router = self.router()
        self.cloud.script.append("tool")
        items = [fakes.user_item(REASONING)]
        first = router.post(fakes.main_request(list(items)))
        self.assertEqual(router.logs("route_result"), [])
        self.cloud.mode = self.local.mode = "status:500"
        items += fakes.tool_round("call_1", "{}", "data")
        second = router.post(fakes.main_request(list(items)))
        self.assertEqual((second.target, second.request_id), ("held", first.request_id))
        (outcome,) = router.logs("route_result")
        self.assertEqual((outcome["target"], outcome["turnFinal"]), ("held", True))
        self.assertEqual((outcome["callIndex"], outcome["failover"]), (2, True))
        self.assert_one_result_per_turn(router)


class AbandonedTurnTest(DirectCase):
    def test_client_disconnect_leaves_the_turn_open_until_the_flush(self) -> None:
        reply = self.open_call(fakes.ask(REASONING))
        chunks = iter(reply.chunks)
        self.assertTrue(next(chunks))
        reply.close(client_gone=True)
        (call,) = self.logs("model_call")
        self.assertEqual((call["succeeded"], call["errorKind"]), (False, "client_disconnected"))
        self.assertEqual(self.logs("route_result"), [])
        self.clock.advance(IDLE - 1)
        self.assertEqual(self.service.flush_idle_turns(), 0)
        self.clock.advance(1)
        self.assertEqual(self.service.flush_idle_turns(), 1)
        (flush,) = self.logs("route_result")
        self.assertEqual((flush["turnFinal"], flush["succeeded"]), (False, False))
        self.assertEqual((flush["errorKind"], flush["target"]), (FLUSH_IDLE, "cloud"))
        self.assertEqual(flush["requestId"], call["requestId"])
        self.assertEqual((flush["callIndex"], flush["latencyMs"]), (1, int(IDLE * 1000)))
        self.assertEqual(self.service.flush_idle_turns(), 0)
        self.assertEqual(len(self.logs("route_result")), 1)

    def test_a_turn_that_stops_after_a_tool_call_is_flushed_once(self) -> None:
        self.cloud.script.append("tool")
        items = [fakes.user_item(REASONING)]
        self.call(fakes.main_request(list(items)))
        self.assertEqual(self.logs("route_result"), [])
        self.assertEqual(self.state.open_turn_count(), 1)
        self.clock.advance(IDLE + 1)
        self.assertEqual(self.service.flush_idle_turns(), 1)
        (flush,) = self.logs("route_result")
        self.assertEqual((flush["turnFinal"], flush["errorKind"]), (False, FLUSH_IDLE))
        self.assertEqual((flush["servedModel"], flush["reason"]),
                         (fakes.CLOUD_SERVED, "reasoning_heavy"))  # fmt: skip
        # A call of that turn that arrives after the flush adds no second result.
        items += fakes.tool_round("call_1", "{}", "data")
        self.call(fakes.main_request(list(items)))
        self.assertEqual(len(self.logs("model_call")), 2)
        self.assertEqual(len(self.logs("route_result")), 1)
        self.assertEqual(len(self.logs("route_decision")), 1)
        counters = self.state.health()["counters"]
        self.assertEqual(counters["calls_after_turn_closed"], 1)  # type: ignore[index]

    def test_a_turn_with_a_call_in_flight_is_not_flushed(self) -> None:
        reply = self.open_call(fakes.ask(REASONING))
        self.clock.advance(IDLE * 3)
        self.assertEqual(self.service.flush_idle_turns(), 0)
        b"".join(reply.chunks)
        reply.close()
        (outcome,) = self.logs("route_result")
        self.assertIs(outcome["turnFinal"], True)
        self.assertEqual(outcome["latencyMs"], int(IDLE * 3 * 1000))

    def test_a_tool_pause_shorter_than_the_limit_keeps_the_turn_open(self) -> None:
        self.cloud.script.append("tool")
        items = [fakes.user_item(REASONING)]
        self.call(fakes.main_request(list(items)))
        self.clock.advance(IDLE - 1)
        self.assertEqual(self.service.flush_idle_turns(), 0)
        items += fakes.tool_round("call_1", "{}", "data")
        self.call(fakes.main_request(list(items)))
        (outcome,) = self.logs("route_result")
        self.assertEqual((outcome["turnFinal"], outcome["callIndex"]), (True, 2))

    def test_a_new_turn_flushes_idle_turns_without_the_background_thread(self) -> None:
        self.cloud.script.append("tool")
        self.call(fakes.ask(REASONING))
        self.clock.advance(IDLE + 1)
        self.call(fakes.ask(SIMPLE), fakes.main_headers("api-other"))
        results = self.logs("route_result")
        self.assertEqual([r["turnFinal"] for r in results], [False, True])
        self.assertEqual(len({r["requestId"] for r in results}), 2)

    def test_a_call_after_a_final_reply_adds_no_second_result(self) -> None:
        # Unverified whether Hermes ever does this (retry of an empty reply, a
        # summary at the iteration limit). The router keeps exactly one result.
        items = [fakes.user_item(REASONING)]
        self.call(fakes.main_request(list(items)))
        self.assertEqual(len(self.logs("route_result")), 1)
        items += fakes.tool_round("call_1", "{}", "data")
        self.call(fakes.main_request(list(items)))
        self.assertEqual(len(self.logs("route_decision")), 1)
        self.assertEqual(len(self.logs("model_call")), 2)
        self.assertEqual(len(self.logs("route_result")), 1)
        self.assertEqual(len({r["requestId"] for r in self.logs()}), 1)
        counters = self.state.health()["counters"]
        self.assertEqual(counters["calls_after_turn_closed"], 1)  # type: ignore[index]

    def test_a_cloud_401_leaves_the_turn_open_and_the_retry_closes_it(self) -> None:
        self.cloud.script += ["tool", "status:401"]
        items = [fakes.user_item(REASONING)]
        self.call(fakes.main_request(list(items)))
        items += fakes.tool_round("call_1", "{}", "data")
        rejected = self.open_call(fakes.main_request(list(items)))
        self.assertEqual(rejected.status, 401)
        rejected.close()
        self.assertEqual(self.logs("route_result"), [])
        self.assertEqual(self.state.open_turn_count(), 1)
        # The caller refreshes its sign-in and sends the same call again.
        self.call(fakes.main_request(list(items)))
        (outcome,) = self.logs("route_result")
        self.assertEqual((outcome["turnFinal"], outcome["succeeded"]), (True, True))
        self.assertEqual(outcome["callIndex"], 3)
        self.assertEqual(len({r["requestId"] for r in self.logs()}), 1)

    def test_a_stream_that_fails_after_it_started_does_not_end_the_turn(self) -> None:
        for mode in ("late_error", "truncate"):
            with self.subTest(mode):
                before = len(self.logs("route_result"))
                self.cloud.script.append(mode)
                self.call(fakes.ask(REASONING), fakes.main_headers("api-" + mode))
                self.assertIs(self.logs("model_call")[-1]["succeeded"], False)
                self.assertEqual(len(self.logs("route_result")), before)
                self.clock.advance(IDLE)
                self.assertEqual(self.service.flush_idle_turns(), 1)
                flush = self.logs("route_result")[-1]
                self.assertEqual((flush["turnFinal"], flush["succeeded"]), (False, False))


class RepeatedFirstCallTest(DirectCase):
    """A first call that the caller sends again starts a second turn (README limit).

    These tests state what the router does today; merging the repeat into the
    open turn would be a new decision.
    """

    def test_a_cloud_401_on_a_first_call_is_closed_only_by_the_flush(self) -> None:
        self.cloud.script.append("status:401")
        rejected = self.open_call(fakes.ask(REASONING))
        self.assertEqual(rejected.status, 401)
        rejected.close()
        self.assertEqual(self.logs("route_result"), [])
        # The caller refreshes its sign-in and sends the same first call again.
        self.call(fakes.ask(REASONING))
        first, second = (d["requestId"] for d in self.logs("route_decision"))
        self.assertNotEqual(first, second)
        (answered,) = self.logs("route_result")
        self.assertEqual((answered["requestId"], answered["turnFinal"]), (second, True))
        self.assertEqual(self.state.open_turn_count(), 1)
        self.clock.advance(IDLE)
        self.assertEqual(self.service.flush_idle_turns(), 1)
        flush = self.logs("route_result")[-1]
        self.assertEqual((flush["requestId"], flush["errorKind"]), (first, FLUSH_IDLE))
        self.assertEqual((flush["turnFinal"], flush["succeeded"]), (False, False))
        self.assertEqual((flush["target"], flush["callIndex"]), ("cloud", 1))
        calls = [(c["requestId"], c["statusCode"]) for c in self.logs("model_call")]
        self.assertEqual(calls, [(first, 401), (second, 200)])

    def test_a_repeated_plain_first_call_writes_two_final_results(self) -> None:
        # What a retry of an empty reply on a one-call turn would look like.
        self.call(fakes.ask(REASONING))
        self.call(fakes.ask(REASONING))
        self.assertEqual(len({d["requestId"] for d in self.logs("route_decision")}), 2)
        results = self.logs("route_result")
        self.assertEqual([r["turnFinal"] for r in results], [True, True])
        self.assertEqual(len({r["requestId"] for r in results}), 2)
        counters = self.state.health()["counters"]
        assert isinstance(counters, dict)
        self.assertNotIn("calls_after_turn_closed", counters)


class InternalErrorTest(TurnCase):
    def test_an_internal_error_closes_the_turn_with_the_synthetic_message(self) -> None:
        router = self.router()
        with mock.patch.object(RouterService, "_relay", side_effect=RuntimeError("boom")):
            with mock.patch.object(sys, "stderr", io.StringIO()):
                result = router.post(fakes.ask(REASONING))
        self.assertEqual((result.status, result.text), (200, synth.UNAVAILABLE_MESSAGE))
        (decision,) = router.logs("route_decision")
        (outcome,) = router.logs("route_result")
        self.assertEqual(outcome["requestId"], decision["requestId"])
        self.assertEqual((outcome["turnFinal"], outcome["succeeded"]), (True, False))
        self.assertEqual((outcome["target"], outcome["errorKind"]), ("held", "internal_error"))
        self.assertEqual(router.state.open_turn_count(), 0)
        self.assertEqual(router.finished(), 1)
        self.assert_one_result_per_turn(router)

    def test_an_internal_error_on_a_later_call_closes_the_turn_once(self) -> None:
        router = self.router()
        self.cloud.script.append("tool")
        items = [fakes.user_item(REASONING)]
        router.post(fakes.main_request(list(items)))
        items += fakes.tool_round("call_1", "{}", "data")
        with mock.patch.object(RouterService, "_held", side_effect=RuntimeError("boom")):
            with mock.patch.object(RouterService, "_gate", return_value="test_gate"):
                with mock.patch.object(sys, "stderr", io.StringIO()):
                    router.post(fakes.main_request(list(items)))
        (outcome,) = router.logs("route_result")
        self.assertEqual((outcome["errorKind"], outcome["callIndex"]), ("internal_error", 2))
        self.assertEqual(router.finished(), 2)
        self.assert_one_result_per_turn(router)

    def test_an_error_after_the_turn_was_closed_does_not_end_the_call_twice(self) -> None:
        router = self.router(local_up=False)
        router.service.set_simulate_429(True)
        replies = [RuntimeError("boom"), synth.build_sse()]
        with mock.patch.object(synth, "build_sse", side_effect=replies):
            with mock.patch.object(sys, "stderr", io.StringIO()):
                result = router.post(fakes.ask(REASONING))
        self.assertEqual(result.text, synth.UNAVAILABLE_MESSAGE)
        (outcome,) = router.logs("route_result")
        self.assertEqual((outcome["errorKind"], outcome["turnFinal"]),
                         ("no_backend_available", True))  # fmt: skip
        self.assertEqual(router.finished(), 1)


class CallEndTest(DirectCase):
    def test_the_idle_limit_runs_from_the_end_of_the_last_call(self) -> None:
        self.cloud.script.append("tool")
        reply = self.open_call(fakes.ask(REASONING))
        self.clock.advance(200)  # the call itself takes 200 s
        b"".join(reply.chunks)
        reply.close()
        self.clock.advance(150)  # then the tool runs: 350 s after the call arrived
        self.assertEqual(self.service.flush_idle_turns(), 0)
        self.assertEqual(self.state.open_turn_count(), 1)
        self.clock.advance(150)
        self.assertEqual(self.service.flush_idle_turns(), 1)

    def test_a_reply_read_to_its_end_but_not_delivered_does_not_end_the_turn(self) -> None:
        reply = self.open_call(fakes.ask(REASONING))
        b"".join(reply.chunks)
        reply.close(client_gone=True)  # the last write to the caller failed
        (call,) = self.logs("model_call")
        self.assertEqual((call["succeeded"], call["errorKind"]), (False, "client_disconnected"))
        self.assertEqual(self.logs("route_result"), [])
        self.assertEqual(self.state.open_turn_count(), 1)


class _StopOnDecision(JsonLogger):
    """Stops the router right after a route_decision line was written."""

    service: RouterService | None = None

    def emit(self, kind: str, **fields: object) -> None:
        super().emit(kind, **fields)
        if kind == "route_decision" and self.service is not None:
            self.service.stop()


class StopRaceTest(DirectCase):
    def test_a_turn_registered_while_the_router_stops_still_gets_its_flush_line(self) -> None:
        logger = _StopOnDecision(self.stream)
        self.service = RouterService(self.settings, logger, self.state)
        logger.service = self.service
        reply = self.open_call(fakes.ask(REASONING))
        (decision,) = self.logs("route_decision")
        (flush,) = self.logs("route_result")
        self.assertEqual(flush["requestId"], decision["requestId"])
        self.assertEqual((flush["errorKind"], flush["turnFinal"]), (FLUSH_STOPPING, False))
        self.assertEqual(self.state.open_turn_count(), 0)
        b"".join(reply.chunks)
        reply.close()
        self.assertEqual(len(self.logs("route_result")), 1)
        self.assertEqual([r["kind"] for r in self.logs()][0], "route_decision")


class ShutdownTest(DirectCase):
    def test_stop_flushes_open_turns_and_a_call_still_in_flight(self) -> None:
        self.cloud.script.append("tool")
        self.call(fakes.ask(REASONING))
        in_flight = self.open_call(fakes.ask(SIMPLE), fakes.main_headers("api-other"))
        self.assertEqual(self.state.open_turn_count(), 2)
        self.service.stop()
        flushes = self.logs("route_result")
        self.assertEqual([f["errorKind"] for f in flushes], [FLUSH_STOPPING] * 2)
        self.assertEqual([f["turnFinal"] for f in flushes], [False, False])
        self.assertEqual(len({f["requestId"] for f in flushes}), 2)
        self.assertEqual(self.state.open_turn_count(), 0)
        # The call that was in flight ends afterwards and adds no second result.
        b"".join(in_flight.chunks)
        in_flight.close()
        self.assertEqual(len(self.logs("route_result")), 2)
        self.service.stop()
        self.assertEqual(len(self.logs("route_result")), 2)

    def test_closing_the_server_flushes_open_turns(self) -> None:
        harness = RouterHarness(self.cloud, self.local, None, True)
        try:
            self.cloud.script.append("tool")
            result = harness.post(fakes.ask(REASONING))
            self.assertEqual(harness.logs("route_result"), [])
        finally:
            harness.close()
        (flush,) = harness.logs("route_result")
        self.assertEqual((flush["errorKind"], flush["turnFinal"]), (FLUSH_STOPPING, False))
        self.assertEqual(flush["requestId"], result.request_id)


class ProcessStopTest(unittest.TestCase):
    def test_sigterm_writes_the_flush_line_of_an_open_turn(self) -> None:
        cloud = FakeBackend(fakes.CLOUD_SERVED)
        self.addCleanup(cloud.stop)
        cloud.script.append("tool")
        port = fakes.free_port()
        root = Path(__file__).resolve().parents[2]
        env = {
            "PATH": os.environ.get("PATH", ""),
            "PYTHONPATH": str(root / "src"),
            "PYTHONDONTWRITEBYTECODE": "1",
            "A3_ROUTER_PORT": str(port),
            "A3_LOCAL_BASE_URL": f"http://127.0.0.1:{fakes.free_port()}",
            "A3_CLOUD_BASE_URL": f"http://127.0.0.1:{cloud.port}/backend-api/codex",
        }
        process = subprocess.Popen(
            [sys.executable, "-m", "a3_router"], env=env, cwd=str(root),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )  # fmt: skip
        try:

            def post() -> int:
                try:
                    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    payload = json.dumps(fakes.ask(REASONING)).encode()
                    connection.request("POST", "/v1/responses", payload, fakes.main_headers())
                    response = connection.getresponse()
                    response.read()
                    connection.close()
                    return int(response.status)
                except OSError:
                    return 0

            self.assertTrue(wait_until(lambda: post() == 200, 10))
            # The reply held a tool call; give the handler time to log its end.
            time.sleep(0.2)
            process.send_signal(signal.SIGTERM)
            stdout, _ = process.communicate(timeout=10)
            self.assertEqual(process.returncode, 0)
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()
        records = [json.loads(line) for line in stdout.splitlines()]
        kinds = [r["kind"] for r in records if r["kind"] != "state_change"]
        self.assertEqual(kinds, ["route_decision", "model_call", "route_result"])
        flush = records[-1]
        self.assertEqual((flush["errorKind"], flush["turnFinal"]), (FLUSH_STOPPING, False))
        self.assertEqual(len({r["requestId"] for r in records if r["requestId"]}), 1)


class FlushThreadTest(TurnCase):
    def test_the_running_router_flushes_an_abandoned_turn_by_itself(self) -> None:
        router = self.router(A3_TURN_IDLE_FLUSH_SECONDS="0.2")
        self.cloud.script.append("tool")
        result = router.post(fakes.ask(REASONING))
        self.assertEqual(router.logs("route_result"), [])
        self.assertTrue(wait_until(lambda: len(router.logs("route_result")) == 1, timeout=2.0))
        (flush,) = router.logs("route_result")
        self.assertEqual((flush["errorKind"], flush["turnFinal"]), (FLUSH_IDLE, False))
        self.assertEqual(flush["requestId"], result.request_id)
        self.assertGreaterEqual(int(str(flush["latencyMs"])), 200)
        self.assert_one_result_per_turn(router)

    def test_the_flush_loop_survives_a_failing_flush_and_stops(self) -> None:
        waits: list[float] = []
        runs: list[int] = []

        def wait(seconds: float) -> bool:
            waits.append(seconds)
            return len(waits) > 3

        def flush() -> None:
            runs.append(len(waits))
            if len(runs) == 1:
                raise RuntimeError("flush failed")

        TurnFlusher(flush, 7.5, wait).run()
        self.assertEqual((waits, runs), ([7.5] * 4, [1, 2, 3]))

    def test_the_flush_interval_follows_the_idle_limit(self) -> None:
        for idle, interval in (("300", 5.0), ("8", 2.0), ("0.2", 0.05)):
            with self.subTest(idle=idle):
                settings = config.load_settings({"A3_TURN_IDLE_FLUSH_SECONDS": idle})
                service = RouterService(settings, JsonLogger(io.StringIO()))
                self.assertEqual(service.flush_interval_seconds(), interval)


class ConcurrentTurnsTest(TurnCase):
    def test_interleaved_turns_of_two_sessions_each_get_one_result(self) -> None:
        router = self.router()
        self.cloud.script += ["tool"] * 4
        sessions = ("api-aaaa", "api-bbbb")
        items = {s: [fakes.user_item(REASONING)] for s in sessions}
        ids: dict[str, set[str]] = {s: set() for s in sessions}
        for index in range(3):
            for session in sessions:
                if index:
                    items[session] += fakes.tool_round(f"call_{index}", "{}", "data")
                result = router.post(
                    fakes.main_request(list(items[session])), fakes.main_headers(session)
                )
                ids[session].add(result.request_id)
            if index < 2:
                self.assertEqual(router.logs("route_result"), [])
        self.assertEqual([len(v) for v in ids.values()], [1, 1])
        self.assertNotEqual(ids["api-aaaa"], ids["api-bbbb"])
        results = router.logs("route_result")
        self.assertEqual(len(results), 2)
        self.assertEqual({r["callIndex"] for r in results}, {3})
        self.assertEqual({r["turnFinal"] for r in results}, {True})
        self.assert_one_result_per_turn(router)

    def test_parallel_tool_loops_of_eight_sessions_each_get_one_result(self) -> None:
        router = self.router()
        errors: list[BaseException] = []
        # Call 1 of every loop has only the user message and gets a tool call;
        # the later call gets text. The fake decides by the request it receives.
        self.cloud.mode = "tool_until_output"

        def run(session: str) -> None:
            try:
                results = self.loop(router, REASONING, 2, session)
                assert len({r.request_id for r in results}) == 1
            except BaseException as error:  # reported by the main thread
                errors.append(error)

        threads = [threading.Thread(target=run, args=(f"api-{n:04d}",)) for n in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)
        self.assertEqual(errors, [])
        self.assertTrue(wait_until(lambda: len(router.logs("route_result")) == 8))
        self.assertEqual(len(router.logs("model_call")), 16)
        self.assertEqual(len({r["requestId"] for r in router.logs("route_result")}), 8)
        self.assert_one_result_per_turn(router)


class AuxiliaryCallTest(TurnCase):
    def test_each_helper_call_is_its_own_turn(self) -> None:
        router = self.router()
        self.cloud.script.append("tool")
        items = [fakes.user_item(REASONING)]
        main = router.post(fakes.main_request(list(items)))
        # Title generation runs while the main turn is still open.
        titles = [router.post(fakes.title_request(REASONING), fakes.title_headers())
                  for _ in range(2)]  # fmt: skip
        helper_results = router.logs("route_result")
        self.assertEqual(len(helper_results), 2)
        self.assertEqual({r["source"] for r in helper_results}, {"auxiliary"})
        self.assertEqual({r["turnFinal"] for r in helper_results}, {True})
        self.assertEqual(len({main.request_id, *(t.request_id for t in titles)}), 3)
        items += fakes.tool_round("call_1", "{}", "data")
        router.post(fakes.main_request(list(items)))
        last = router.logs("route_result")[-1]
        self.assertEqual((last["requestId"], last["callIndex"]), (main.request_id, 2))
        self.assertEqual(len(router.logs("route_decision")), 3)
        self.assert_one_result_per_turn(router)

    def test_a_small_helper_call_that_runs_out_of_time_gets_its_one_result(self) -> None:
        router = self.router(A3_HELPER_SMALL_LIMIT_SECONDS="0.3")
        self.local.script.append("slow:2")
        self.cloud.script.append("slow:2")
        result = router.post(fakes.title_request("hi"), fakes.title_headers())
        self.local.release.set()
        self.cloud.release.set()
        self.assertEqual(result.target, "held")
        (outcome,) = router.logs("route_result")
        self.assertEqual((outcome["turnFinal"], outcome["errorKind"]), (True, "deadline_exceeded"))


class TurnEndScannerTest(unittest.TestCase):
    def scan(self, chunks: list[bytes], streaming: bool = True) -> upstreams.TurnEndScanner:
        scanner = upstreams.TurnEndScanner(streaming)
        for chunk in chunks:
            scanner.feed(chunk)
        return scanner

    def test_text_reply_ends_the_turn_and_a_function_call_does_not(self) -> None:
        self.assertTrue(self.scan(fakes.ok_stream("m", "hello")).ends_turn)
        self.assertFalse(self.scan(fakes.tool_stream("m")).ends_turn)

    def test_the_verdict_does_not_depend_on_how_the_stream_is_cut(self) -> None:
        for stream, expected in ((fakes.ok_stream("m", "hello"), True),
                                 (fakes.tool_stream("m"), False)):  # fmt: skip
            whole = b"".join(stream)
            for body in (whole, whole.replace(b"\n", b"\r\n")):
                for size in (1, 7, 64, len(body)):
                    pieces = [body[i : i + size] for i in range(0, len(body), size)]
                    self.assertIs(self.scan(pieces).ends_turn, expected)

    def test_a_stream_without_event_lines_or_a_last_blank_line_is_read(self) -> None:
        data_only = b"".join(
            b"data: " + block.split(b"data: ", 1)[1] for block in fakes.tool_stream("m")
        )
        self.assertFalse(self.scan([data_only]).ends_turn)
        text = b"".join(fakes.ok_stream("m", "hello")).rstrip(b"\n")
        self.assertTrue(self.scan([text]).ends_turn)

    def test_a_reply_that_did_not_complete_does_not_end_the_turn(self) -> None:
        self.assertFalse(self.scan(fakes.ok_stream("m", "hello")[:-1]).ends_turn)
        incomplete = fakes.sse_event(
            "response.incomplete", {"response": fakes.response_object("m", "cut", "incomplete")}
        )
        self.assertFalse(self.scan([*fakes.ok_stream("m", "hello")[:-1], incomplete]).ends_turn)
        self.assertFalse(self.scan([]).ends_turn)

    def test_a_tool_call_the_backend_ran_itself_does_not_keep_the_turn_open(self) -> None:
        hosted = {"id": "ws_1", "type": "web_search_call", "status": "completed"}
        message = fakes.response_object("m", "found it", "completed")["output"]
        assert isinstance(message, list)
        response = dict(fakes.response_object("m", None, "completed"), output=[hosted, *message])
        stream = [
            fakes.sse_event("response.output_item.done", {"output_index": 0, "item": hosted}),
            fakes.sse_event("response.completed", {"response": response}),
        ]
        self.assertTrue(self.scan(stream).ends_turn)

    def test_every_caller_side_tool_call_type_keeps_the_turn_open(self) -> None:
        for item_type in sorted(upstreams.CLIENT_TOOL_CALL_TYPES):
            with self.subTest(item_type):
                item = {"id": "x_1", "type": item_type}
                added = fakes.sse_event("response.output_item.added", {"item": item})
                done = fakes.sse_event(
                    "response.completed",
                    {"response": fakes.response_object("m", "text", "completed")},
                )
                self.assertFalse(self.scan([added, done]).ends_turn)
                listed = dict(fakes.response_object("m", None, "completed"), output=[item])
                only_listed = fakes.sse_event("response.completed", {"response": listed})
                self.assertFalse(self.scan([only_listed]).ends_turn)

    def test_json_bodies(self) -> None:
        text = json.dumps(fakes.response_object("m", "hello", "completed")).encode()
        tool = json.dumps(fakes.tool_response_object("m")).encode()
        failed = json.dumps(fakes.response_object("m", None, "failed")).encode()
        self.assertTrue(self.scan([text], streaming=False).ends_turn)
        self.assertTrue(self.scan([text[:9], text[9:]], streaming=False).ends_turn)
        self.assertFalse(self.scan([tool], streaming=False).ends_turn)
        self.assertFalse(self.scan([failed], streaming=False).ends_turn)
        self.assertFalse(self.scan([b"not json"], streaming=False).ends_turn)

    def test_a_json_body_without_a_completed_status_does_not_end_the_turn(self) -> None:
        for body in (
            b'{"detail":"nope"}',
            b'{"output":[]}',
            b'{"status":"in_progress","output":[]}',
            b'{"status":null}',
            b"[]",
        ):
            with self.subTest(body):
                self.assertFalse(self.scan([body], streaming=False).ends_turn)
        self.assertTrue(self.scan([b'{"status":"completed","output":[]}'], False).ends_turn)

    def test_a_completed_event_without_a_status_field_ends_the_turn(self) -> None:
        # In a stream the event name states the completion; a JSON body has no such name.
        event = fakes.sse_event("response.completed", {"response": {"output": []}})
        self.assertTrue(self.scan([event]).ends_turn)
        failed = fakes.sse_event("response.completed", {"response": {"status": "failed"}})
        self.assertFalse(self.scan([failed]).ends_turn)

    def test_the_synthetic_message_is_a_reply_that_ends_the_turn(self) -> None:
        self.assertTrue(self.scan([synth.build_sse()]).ends_turn)
        self.assertTrue(self.scan([synth.build_json()], streaming=False).ends_turn)

    def test_an_event_above_the_size_limit_counts_as_not_final(self) -> None:
        with mock.patch.object(upstreams, "TURN_END_EVENT_LIMIT_BYTES", 64):
            scanner = self.scan([b"data: " + b"x" * 200, *fakes.ok_stream("m", "hello")])
        self.assertFalse(scanner.ends_turn)


class SettingTest(unittest.TestCase):
    def test_idle_flush_setting_default_and_bounds(self) -> None:
        self.assertEqual(config.load_settings({}).turn_idle_flush_seconds, 300.0)
        custom = config.load_settings({"A3_TURN_IDLE_FLUSH_SECONDS": "42.5"})
        self.assertEqual((custom.turn_idle_flush_seconds, custom.problems), (42.5, ()))
        for bad in ("0", "-1", "soon", "1e9"):
            with self.subTest(bad):
                settings = config.load_settings({"A3_TURN_IDLE_FLUSH_SECONDS": bad})
                self.assertEqual(settings.turn_idle_flush_seconds, 300.0)
                self.assertEqual(len(settings.problems), 1)


if __name__ == "__main__":
    unittest.main()
