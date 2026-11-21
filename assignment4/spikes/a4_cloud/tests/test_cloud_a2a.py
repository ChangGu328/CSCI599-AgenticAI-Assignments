"""Spike A-1 offline (supports T-GATE-10): the SDK's server and client run in process over an ASGI
transport. A test double replaces only the database task store (an in-memory store shared by two
app instances stands in for the database row across a new revision) and the identity tokens."""

from __future__ import annotations

import logging
import unittest
from collections.abc import Callable, Mapping
from typing import Any

import httpx
from a2a.server.tasks import InMemoryTaskStore
from cloudspike.a2a_link.capture import WireCapture
from cloudspike.a2a_link.client import CANCELED, COMPLETED, INPUT_REQUIRED, run_scenario
from cloudspike.service import Dependencies, create_app
from cloudspike.settings import ServiceSettings
from starlette.applications import Starlette
from starlette.testclient import TestClient

from .fakes import DESK_URL, GATE_URL, PROJECT_NUMBER, fake_minter


def setUpModule() -> None:
    # The SDK logs expected warnings here: the version mismatch that one test provokes, and the
    # event queues of parked tasks closing at cancel and at teardown. The assertions check the states.
    logging.getLogger("a2a").setLevel(logging.ERROR)


def tearDownModule() -> None:
    logging.getLogger("a2a").setLevel(logging.NOTSET)


def gate_app(store: InMemoryTaskStore, revision: str) -> tuple[Starlette, Dependencies]:
    settings = ServiceSettings(role="gate", service="csci599-a4-spike-gate", revision=revision, database=None)
    dependencies = Dependencies(task_store=store, minter=fake_minter)
    return create_app(settings, dependencies), dependencies


def client_for(app: Starlette, capture: WireCapture) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), event_hooks=capture.hooks())


def rpc_methods(exchanges: list[dict[str, Any]]) -> list[str]:
    return [exchange["method"] for exchange in exchanges if not exchange["method"].startswith("GET ")]


class ScenarioTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.store = InMemoryTaskStore()
        self.app, self.deps = gate_app(self.store, "rev-1")

    async def asyncTearDown(self) -> None:
        await self.deps.close()

    async def test_round_trip_parks_in_input_required_then_completes(self) -> None:
        capture = WireCapture()
        async with client_for(self.app, capture) as http:
            result = await run_scenario("round-trip", GATE_URL, http, capture)
        self.assertTrue(result.passed, result.error)
        self.assertEqual(result.states, [INPUT_REQUIRED, COMPLETED, COMPLETED])
        self.assertEqual(result.exchanges[0]["method"], "GET /.well-known/agent-card.json")
        self.assertEqual(rpc_methods(result.exchanges), ["SendMessage", "SendMessage", "GetTask"])
        self.assertEqual({exchange["a2a_version"] for exchange in result.exchanges[1:]}, {"1.0"})
        self.assertEqual({exchange["revision"] for exchange in result.exchanges}, {"rev-1"})

    async def test_cancel_of_a_parked_task(self) -> None:
        capture = WireCapture()
        async with client_for(self.app, capture) as http:
            result = await run_scenario("cancel", GATE_URL, http, capture)
        self.assertTrue(result.passed, result.error)
        self.assertEqual(result.states, [INPUT_REQUIRED, CANCELED, CANCELED])
        self.assertIn("CancelTask", rpc_methods(result.exchanges))

    async def test_a_parked_task_is_read_back_and_completed_by_a_new_revision(self) -> None:
        capture = WireCapture()
        async with client_for(self.app, capture) as http:
            parked = await run_scenario("park", GATE_URL, http, capture)
        self.assertTrue(parked.passed, parked.error)
        assert parked.task_id is not None and parked.context_id is not None
        new_app, new_deps = gate_app(self.store, "rev-2")
        try:
            after = WireCapture()
            async with client_for(new_app, after) as http:
                resumed = await run_scenario(
                    "resume", GATE_URL, http, after, task_id=parked.task_id, context_id=parked.context_id
                )
        finally:
            await new_deps.close()
        self.assertTrue(resumed.passed, resumed.error)
        self.assertEqual(resumed.states, [INPUT_REQUIRED, COMPLETED, COMPLETED])
        get_after = next(exchange for exchange in resumed.exchanges if exchange["method"] == "GetTask")
        self.assertEqual(get_after["revision"], "rev-2")

    async def test_the_card_names_the_url_the_caller_reached(self) -> None:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app)) as http:
            card = (await http.get(f"{GATE_URL}/.well-known/agent-card.json")).json()
        interface = card["supportedInterfaces"][0]
        self.assertEqual(interface["url"], f"{GATE_URL}/a2a")
        self.assertEqual(interface["protocolVersion"], "1.0")
        self.assertEqual(interface["protocolBinding"], "JSONRPC")

    async def test_a_request_without_the_version_header_is_refused(self) -> None:
        payload = {"jsonrpc": "2.0", "id": "1", "method": "GetTask", "params": {"id": "missing"}}
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app)) as http:
            answer = (await http.post(f"{GATE_URL}/a2a", json=payload)).json()
        self.assertIn("error", answer)
        self.assertNotIn("result", answer)
        self.assertIn("1.0", answer["error"]["message"])

    async def test_an_unknown_scenario_fails_without_raising(self) -> None:
        capture = WireCapture()
        async with client_for(self.app, capture) as http:
            result = await run_scenario("teleport", GATE_URL, http, capture)
        self.assertFalse(result.passed)
        self.assertIn("unknown scenario", str(result.error))

    async def test_a_long_error_is_kept_whole_for_the_probe_to_redact(self) -> None:
        # Only the local probe knows every identifier, so desk never cuts an error: a cut made before
        # the probe's redaction could leave part of an identifier in the record.
        name = "x" * 400 + PROJECT_NUMBER
        capture = WireCapture()
        async with client_for(self.app, capture) as http:
            result = await run_scenario(name, GATE_URL, http, capture)
        self.assertFalse(result.passed)
        self.assertEqual(result.error, f"ScenarioError: unknown scenario {name!r}")


class DeskEndpointTests(unittest.TestCase):
    """desk's /probe/a2a runs a scenario against gate with desk's identity token on every request."""

    def setUp(self) -> None:
        self.gate, self.gate_deps = gate_app(InMemoryTaskStore(), "rev-1")
        self.seen: list[str] = []

        def factory(headers: Mapping[str, str], hooks: Mapping[str, list[Callable[..., Any]]]) -> httpx.AsyncClient:
            async def remember(request: httpx.Request) -> None:
                self.seen.append(request.headers.get("Authorization", ""))

            all_hooks = {"request": [*hooks.get("request", []), remember], "response": list(hooks.get("response", []))}
            return httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.gate), headers=dict(headers), event_hooks=all_hooks
            )

        settings = ServiceSettings(role="desk", service="csci599-a4-spike-desk", revision="desk-rev", database=None)
        self.desk = create_app(settings, Dependencies(minter=fake_minter, http_factory=factory))

    def test_round_trip_through_the_desk_endpoint(self) -> None:
        with TestClient(self.desk) as client:
            answer = client.post("/probe/a2a", json={"scenario": "round-trip", "gate_url": GATE_URL})
        self.assertEqual(answer.status_code, 200)
        body = answer.json()
        self.assertTrue(body["passed"], body["error"])
        self.assertEqual(body["client_sdk_version"], "1.3.1")
        self.assertTrue(self.seen)
        self.assertEqual(set(self.seen), {f"Bearer good:{GATE_URL}"})

    def test_a_url_that_is_not_gate_is_refused(self) -> None:
        with TestClient(self.desk) as client:
            for url in (DESK_URL, "https://example.org", "http://csci599-a4-spike-gate-x.a.run.app"):
                answer = client.post("/probe/a2a", json={"scenario": "round-trip", "gate_url": url})
                self.assertEqual(answer.status_code, 400, url)
        self.assertEqual(self.seen, [])


if __name__ == "__main__":
    unittest.main()
