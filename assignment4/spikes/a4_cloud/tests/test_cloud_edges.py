"""Spike A-8 offline (supports T-GATE-31): calls with and without the caller's identity token are
classified by who answered, against a fake platform that denies unauthenticated calls."""

from __future__ import annotations

import contextlib
import io
import json
import unittest
from typing import Any

import httpx
from cloudspike import names
from cloudspike.edge_identity import probe, sched
from cloudspike.edge_identity.calls import (
    EDGES,
    GATE_TO_DESK,
    SCHEDULER_TO_GATE,
    CallOutcome,
    Minter,
    edge_passed,
    exercise,
)
from cloudspike.probing import ProbeContext, ProbeError
from cloudspike.service import Dependencies, create_app
from cloudspike.settings import ServiceSettings
from starlette.testclient import TestClient

from .fakes import (
    DESK_URL,
    GATE_URL,
    PROJECT,
    PROJECT_NUMBER,
    FakeRunner,
    failed,
    fake_minter,
    platform_handler,
    starts,
)


def wrong_audience(audience: str) -> str:
    return fake_minter("https://elsewhere.run.app")


def no_metadata_server(audience: str) -> str:
    raise OSError("no metadata server")


class ClassificationTests(unittest.TestCase):
    def test_who_answered_decides(self) -> None:
        self.assertTrue(CallOutcome(403, None).refused())
        self.assertTrue(CallOutcome(401, None).refused())
        self.assertFalse(CallOutcome(403, "desk").refused())  # the container refused, not the platform
        self.assertFalse(CallOutcome(0, None).refused())  # no answer at all
        self.assertTrue(CallOutcome(200, "desk").accepted_by("desk"))
        self.assertFalse(CallOutcome(200, "gate").accepted_by("desk"))
        self.assertFalse(CallOutcome(200, None).accepted_by("desk"))


class ExerciseTests(unittest.IsolatedAsyncioTestCase):
    async def run_edge(self, minter: Minter) -> dict[str, Any]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(platform_handler)) as http:
            return await exercise(http, GATE_TO_DESK, DESK_URL, 10, minter)

    async def test_refused_without_and_accepted_with_the_token(self) -> None:
        summary = await self.run_edge(fake_minter)
        self.assertEqual(
            summary["without_identity"], {"statuses": [403] * 10, "refused": 10, "answered_by_container": 0}
        )
        self.assertEqual(summary["with_identity"], {"statuses": [200] * 10, "accepted": 10})
        self.assertTrue(edge_passed(summary, 10, 10))

    async def test_a_token_for_another_audience_is_not_accepted(self) -> None:
        summary = await self.run_edge(wrong_audience)
        self.assertEqual(summary["with_identity"], {"statuses": [403] * 10, "accepted": 0})
        self.assertFalse(edge_passed(summary, 10, 10))

    async def test_a_minter_failure_is_recorded(self) -> None:
        summary = await self.run_edge(no_metadata_server)
        self.assertEqual(summary["with_identity"]["accepted"], 0)
        self.assertIn("no identity token", str(summary["with_identity"]["error"]))
        self.assertFalse(edge_passed(summary, 10, 10))


class SchedulerJobTests(unittest.TestCase):
    def run_job(self, env: dict[str, str]) -> tuple[int, dict[str, Any]]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            status = sched.main(env, fake_minter, httpx.MockTransport(platform_handler))
        return status, json.loads(out.getvalue())

    def test_calls_desk_and_gate_and_prints_one_record(self) -> None:
        env = {
            "SPIKE_TARGET_DESK_URL": DESK_URL,
            "SPIKE_TARGET_GATE_URL": GATE_URL,
            "SPIKE_EDGE_CALLS": "10",
            "SPIKE_RUN_ID": "run-1",
        }
        status, record = self.run_job(env)
        self.assertEqual(status, 0)
        self.assertEqual(record["spike_record"], "a8-scheduler-edges")
        self.assertEqual(record["run_id"], "run-1")
        edges = record["edges"]
        assert isinstance(edges, list)
        self.assertEqual([edge["edge"] for edge in edges], ["scheduler-to-desk", SCHEDULER_TO_GATE.name])
        self.assertTrue(all(edge_passed(edge, 10, 10) for edge in edges))

    def test_refuses_targets_that_are_not_the_spike_services(self) -> None:
        status, record = self.run_job({"SPIKE_TARGET_DESK_URL": "https://example.org", "SPIKE_EDGE_CALLS": "500"})
        self.assertEqual(status, 2)
        problems = record["problems"]
        assert isinstance(problems, list)
        self.assertEqual(len(problems), 3)


class GateEndpointTests(unittest.TestCase):
    def test_gate_calls_desk_with_and_without_its_token(self) -> None:
        def factory(headers: object, hooks: object) -> httpx.AsyncClient:
            return httpx.AsyncClient(transport=httpx.MockTransport(platform_handler))

        settings = ServiceSettings(role="gate", service="csci599-a4-spike-gate", revision="r1", database=None)
        app = create_app(settings, Dependencies(minter=fake_minter, http_factory=factory))
        with TestClient(app) as client:
            answer = client.post("/probe/edge-calls", json={"target_url": DESK_URL, "calls": 10})
            refused = client.post("/probe/edge-calls", json={"target_url": GATE_URL, "calls": 10})
            too_many = client.post("/probe/edge-calls", json={"target_url": DESK_URL, "calls": 51})
        self.assertEqual(answer.status_code, 200)
        self.assertTrue(edge_passed(answer.json(), 10, 10))
        self.assertEqual(refused.status_code, 400)
        self.assertEqual(too_many.status_code, 400)


class GateEvaluationTests(unittest.TestCase):
    def summary(self, edge: str, refused: int, accepted: int, calls: int = 10) -> dict[str, Any]:
        return {
            "edge": edge,
            "calls_each_way": calls,
            "without_identity": {"statuses": [403] * refused + [200] * (calls - refused), "refused": refused},
            "with_identity": {"statuses": [200] * accepted, "accepted": accepted},
        }

    def test_all_three_edges_must_pass_ten_of_ten(self) -> None:
        passing = [self.summary(edge.name, 10, 10) for edge in EDGES]
        self.assertTrue(all(condition.passed for condition in probe.evaluate(passing)))
        one_short = [self.summary(EDGES[0].name, 9, 10), *passing[1:]]
        self.assertEqual([c.passed for c in probe.evaluate(one_short)], [False, True, True])
        self.assertEqual([c.passed for c in probe.evaluate(passing[:2])], [True, True, False])

    def test_the_threshold_is_fixed_at_ten_of_ten_whatever_the_number_of_calls(self) -> None:
        three = [self.summary(edge.name, 3, 3, calls=3) for edge in EDGES]
        conditions = probe.evaluate(three, 3)
        self.assertFalse(any(condition.passed for condition in conditions))  # 3 of 3 is not a T-GATE-31 pass
        self.assertEqual(conditions[0].observed["required_calls_each_way"], 10)
        self.assertIn("at least 10 of 10", conditions[0].description)

    def test_more_calls_still_need_every_call_to_behave(self) -> None:
        twelve = [self.summary(edge.name, 12, 12, calls=12) for edge in EDGES]
        self.assertTrue(all(condition.passed for condition in probe.evaluate(twelve, 12)))
        one_short = [self.summary(EDGES[0].name, 11, 12, calls=12), *twelve[1:]]
        self.assertEqual([c.passed for c in probe.evaluate(one_short, 12)], [False, True, True])
        # A summary with fewer calls than requested does not pass either.
        self.assertFalse(probe.evaluate(twelve, 13)[0].passed)

    def test_gate_to_desk_results_are_kept_when_the_scheduler_step_fails(self) -> None:
        summary = self.summary(GATE_TO_DESK.name, 10, 10)

        def services(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/probe/edge-calls":
                return httpx.Response(200, json=summary)
            return httpx.Response(404)

        runner = FakeRunner().when(starts("gcloud", "run", "jobs", "execute"), failed(stderr="ERROR: execution failed"))
        record: dict[str, Any] = {}
        with httpx.Client(transport=httpx.MockTransport(services)) as http:
            ctx = ProbeContext(
                project=PROJECT,
                runner=runner,
                http=http,
                token="unused",
                urls={names.DESK: DESK_URL, names.GATE: GATE_URL},
                project_number=PROJECT_NUMBER,
                out=io.StringIO(),
                sleep=lambda seconds: None,
            )
            with self.assertRaises(ProbeError):
                probe.run(ctx, record)
        self.assertEqual(record["edges"], [summary])  # measured before the failure, so it stays

    def test_finds_the_scheduler_record_by_its_run_id(self) -> None:
        entries = [{"jsonPayload": {"run_id": "other"}}, {"jsonPayload": {"run_id": "run-9", "edges": []}}]
        self.assertEqual(probe.find_sched_record(entries, "run-9"), {"run_id": "run-9", "edges": []})
        self.assertIsNone(probe.find_sched_record(entries, "run-0"))
        self.assertIsNone(probe.find_sched_record(None, "run-9"))


if __name__ == "__main__":
    unittest.main()
