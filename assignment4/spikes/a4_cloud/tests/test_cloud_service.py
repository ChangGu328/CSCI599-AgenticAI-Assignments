"""The two services: every answer names its role, revision and process; each role serves its own
endpoints, none on a path that Cloud Run reserves; a service without its database starts and reports
what is missing; the hold of spike A-4 reports the backends it held at once and counts the sessions
while all of them are held; desk's database checks try a connection as desk_rw, gate's do not."""

from __future__ import annotations

import functools
import unittest
from typing import Any, cast
from unittest import mock

from cloudspike import names
from cloudspike.database import Database
from cloudspike.db_roles import probe as db_probe
from cloudspike.db_roles.checks import ConnectionAttempt, attempt_connection
from cloudspike.service import Dependencies, base_url, create_app
from cloudspike.settings import DatabaseSettings, ServiceSettings, is_service_url
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.routing import Route
from starlette.testclient import TestClient

from .fakes import DESK_URL, GATE_URL, FakeDatabase, FakeEngine, FakePool, SessionTracker, reserved_by_cloud_run


def app_for(role: str) -> TestClient:
    settings = ServiceSettings.from_env({"SPIKE_ROLE": role, "K_REVISION": f"{role}-rev-1", "K_SERVICE": f"svc-{role}"})
    return TestClient(create_app(settings, Dependencies()))


class HealthTests(unittest.TestCase):
    def test_names_role_revision_and_process_and_counts_requests(self) -> None:
        with app_for("desk") as client:
            first = client.get(names.HEALTH_PATH)
            second = client.get(names.HEALTH_PATH)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.headers["x-spike-service"], "desk")
        self.assertEqual(first.headers["x-spike-revision"], "desk-rev-1")
        self.assertEqual(first.headers["x-spike-process"], second.headers["x-spike-process"])
        body = first.json()
        self.assertEqual(body["requests_before"], 0)
        self.assertEqual(second.json()["requests_before"], 1)
        self.assertEqual(body["database"], "not configured")
        self.assertEqual(body["a2a_sdk_version"], "1.3.1")
        self.assertIsInstance(body["uptime_seconds"], float)
        self.assertTrue(body["problems"])

    def test_gate_without_its_database_names_its_in_memory_store(self) -> None:
        settings = ServiceSettings.from_env({"SPIKE_ROLE": "gate"})
        with TestClient(create_app(settings)) as client:
            body = client.get(names.HEALTH_PATH).json()
        self.assertEqual(body["task_store"], "InMemoryTaskStore")

    def test_no_route_is_a_path_that_cloud_run_answers_itself(self) -> None:
        # The first live run: the front end answered GET /healthz itself, so no sample reached a container.
        self.assertEqual(names.HEALTH_PATH, "/health")
        for role in ("desk", "gate", "vendor"):
            settings = ServiceSettings.from_env({"SPIKE_ROLE": role})
            paths = [route.path for route in create_app(settings, Dependencies()).routes if isinstance(route, Route)]
            with self.subTest(role=role):
                self.assertIn(names.HEALTH_PATH, paths)
                self.assertEqual([path for path in paths if reserved_by_cloud_run(path)], [])


class RouteTests(unittest.TestCase):
    def test_each_role_serves_its_own_edges(self) -> None:
        with app_for("desk") as desk, app_for("gate") as gate:
            self.assertEqual(desk.post("/edge/tick").json()["edge_target"], "desk")
            self.assertEqual(desk.post("/edge/resume").status_code, 200)
            self.assertEqual(gate.post("/edge/tick").json()["edge_target"], "gate")
            self.assertEqual(gate.post("/edge/resume").status_code, 404)
            self.assertEqual(desk.post("/probe/edge-calls", json={}).status_code, 404)
            self.assertEqual(gate.post("/probe/a2a", json={}).status_code, 404)

    def test_database_probes_degrade_without_a_database(self) -> None:
        with app_for("gate") as gate:
            for method, path in (
                ("POST", "/probe/database"),
                ("POST", "/probe/db-hold"),
                ("GET", "/probe/db-connections"),
            ):
                answer = gate.request(method, path)
                self.assertEqual(answer.status_code, 503, path)
                self.assertIn("not configured", answer.json()["error"])
            self.assertEqual(gate.get("/probe/task-row").status_code, 400)
            self.assertEqual(gate.get("/probe/task-row?task_id=abc").status_code, 503)

    def test_an_unknown_role_still_answers_its_health(self) -> None:
        with app_for("vendor") as client:
            body = client.get(names.HEALTH_PATH).json()
            self.assertEqual(client.post("/edge/resume").status_code, 404)
        self.assertEqual(body["role"], "unknown")
        self.assertTrue(any("SPIKE_ROLE" in problem for problem in body["problems"]))


def hold_client(
    role: str,
    pool_pids: list[int],
    *,
    pool_max: int,
    task_store_pool: int = 0,
    engine_pids: list[int] | None = None,
    census_sqlstate: str | None = None,
    timeout: float = 2.0,
    attempt: ConnectionAttempt | None = None,
) -> TestClient:
    """A service whose database and task store engine are pool doubles (see fakes.FakePool)."""
    db_role = names.ROLE_DESK if role == "desk" else names.ROLE_GATE
    tracker = SessionTracker(role=db_role, census_sqlstate=census_sqlstate)
    settings = DatabaseSettings(
        user=db_role, password="value-for-tests", pool_max=pool_max, task_store_pool=task_store_pool
    )
    database = FakeDatabase(settings, FakePool(pool_pids, tracker))
    engine = FakeEngine(FakePool(engine_pids, tracker)) if engine_pids is not None else None
    dependencies = Dependencies(
        database=cast(Database, database),
        task_store_engine=cast(AsyncEngine, engine) if engine is not None else None,
        hold_timeout=timeout,
        attempt=attempt,
    )
    service = ServiceSettings(role=role, service=f"svc-{role}", revision="r1", database=settings)
    return TestClient(create_app(service, dependencies))


class ConnectionAttemptWiringTests(unittest.TestCase):
    """Spike A-4: desk's rights check tries a connection as desk_rw; gate's does not.

    Checks: T-DEP-01
    """

    def test_only_desk_gets_a_connection_attempt_bound_to_its_own_settings(self) -> None:
        def environment(role: str, user: str) -> dict[str, str]:
            return {"SPIKE_ROLE": role, "SPIKE_DB_USER": user, "SPIKE_DB_PASSWORD": "value-for-tests"}

        desk_settings = ServiceSettings.from_env(environment("desk", names.ROLE_DESK))
        desk = Dependencies.from_settings(desk_settings)
        gate = Dependencies.from_settings(ServiceSettings.from_env(environment("gate", names.ROLE_GATE)))
        attempt = desk.attempt
        self.assertIsInstance(attempt, functools.partial)
        assert isinstance(attempt, functools.partial)
        self.assertIs(attempt.func, attempt_connection)
        self.assertEqual(attempt.args, (desk_settings.database,))
        self.assertIsNone(gate.attempt)

    def test_the_database_checks_hand_the_services_attempt_to_the_report(self) -> None:
        async def attempt(dbname: str) -> dict[str, Any]:
            return {"outcome": "accepted"}

        for role, given in (("desk", attempt), ("gate", None)):
            client = hold_client(role, [101], pool_max=1, attempt=given)
            report = mock.AsyncMock(return_value={})
            with (
                mock.patch("cloudspike.service.database_report", new=report),
                mock.patch("cloudspike.service.checkpointer_report", new=mock.AsyncMock(return_value={})),
                client,
            ):
                answer = client.post("/probe/database")
            with self.subTest(role=role):
                self.assertEqual(answer.status_code, 200)
                self.assertIsNotNone(report.await_args)
                assert report.await_args is not None
                self.assertIs(report.await_args.kwargs["attempt"], given)


class HoldTests(unittest.TestCase):
    """Spike A-4: the pools reach their ceiling at once and are counted meanwhile.

    Checks: T-DEP-01
    """

    def hold(self, client: TestClient) -> tuple[int, dict[str, Any]]:
        with client:
            answer = client.post("/probe/db-hold", json={})
        return answer.status_code, answer.json()

    def test_desk_holds_three_distinct_backends_and_counts_them_while_held(self) -> None:
        status, body = self.hold(hold_client("desk", [101, 102, 103], pool_max=3))
        self.assertEqual(status, 200, body)
        self.assertEqual(body["configured"]["ceiling"], 3)
        self.assertEqual(body["distinct_backend_pids"], 3)
        self.assertEqual(sorted(entry["backend_pid"] for entry in body["held"]), [101, 102, 103])
        self.assertTrue(body["census_taken_while_all_held"])
        desk_rows = [row for row in body["census"] if row["role_name"] == names.ROLE_DESK]
        self.assertEqual(desk_rows[0]["sessions"], 3)  # the census ran while all three were checked out
        measured = db_probe.hold_measurement(names.DESK, {"status": status, "body": body})
        self.assertTrue(measured["measured"])
        self.assertEqual(measured["role_sessions_counted"], 3)

    def test_gate_holds_its_pool_and_its_task_store_connections(self) -> None:
        client = hold_client("gate", [201], pool_max=1, task_store_pool=2, engine_pids=[301, 302])
        status, body = self.hold(client)
        self.assertEqual(status, 200, body)
        self.assertEqual(sorted(entry["source"] for entry in body["held"]), ["pool", "task_store", "task_store"])
        self.assertEqual(body["distinct_backend_pids"], 3)
        gate_rows = [row for row in body["census"] if row["role_name"] == names.ROLE_GATE]
        self.assertEqual(gate_rows[0]["sessions"], 3)

    def test_a_pool_that_queues_on_one_connection_never_passes(self) -> None:
        # Three holders, one real connection: the second holder waits for the first one's connection.
        status, body = self.hold(hold_client("desk", [101], pool_max=3, timeout=0.3))
        self.assertEqual(status, 503)
        self.assertIn("did not reach their ceiling at once", body["error"])
        self.assertEqual(len(body["held"]), 1)
        self.assertFalse(db_probe.hold_measurement(names.DESK, {"status": status, "body": body})["measured"])

    def test_a_census_refused_by_the_database_is_reported_with_its_sqlstate(self) -> None:
        status, body = self.hold(hold_client("desk", [101, 102, 103], pool_max=3, census_sqlstate="42883"))
        self.assertEqual(status, 503)
        self.assertIn("SQLSTATE 42883", body["error"])

    def test_the_census_endpoint_reads_through_the_census_function(self) -> None:
        with hold_client("gate", [201], pool_max=1) as client:
            answer = client.get("/probe/db-connections")
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.json()["census"][0]["observer"], "migrate")


class SettingsTests(unittest.TestCase):
    def test_reads_the_deployed_environment(self) -> None:
        settings = ServiceSettings.from_env(
            {
                "SPIKE_ROLE": "gate",
                "SPIKE_DB_INSTANCE": "proj:us-central1:csci599-a4-spike-sql",
                "SPIKE_DB_USER": names.ROLE_GATE,
                "SPIKE_DB_PASSWORD": "value-for-tests",
                "SPIKE_POOL_MAX": "1",
                "SPIKE_TASK_STORE_POOL": "2",
            }
        )
        database = settings.database
        assert database is not None
        self.assertEqual(database.host, "/cloudsql/proj:us-central1:csci599-a4-spike-sql")
        self.assertTrue(database.uses_socket)
        self.assertEqual(database.per_instance_ceiling, 3)
        self.assertEqual(settings.problems, ())
        self.assertNotIn("value-for-tests", repr(settings))

    def test_malformed_numbers_fall_back_and_are_reported(self) -> None:
        settings = ServiceSettings.from_env(
            {"SPIKE_ROLE": "desk", "SPIKE_DB_USER": "desk_rw", "SPIKE_DB_PASSWORD": "x", "SPIKE_POOL_MAX": "three"}
        )
        assert settings.database is not None
        self.assertEqual(settings.database.pool_max, 3)
        self.assertEqual(settings.database.search_path, "checkpoint")
        self.assertTrue(any("SPIKE_POOL_MAX" in problem for problem in settings.problems))

    def test_service_urls_in_both_cloud_run_forms(self) -> None:
        self.assertTrue(is_service_url(GATE_URL, names.GATE))
        self.assertTrue(is_service_url("https://csci599-a4-spike-gate-123456789012.us-central1.run.app", names.GATE))
        self.assertFalse(is_service_url(DESK_URL, names.GATE))
        self.assertFalse(is_service_url("https://csci599-a4-spike-gate-x.run.app.example.org", names.GATE))
        self.assertFalse(is_service_url(GATE_URL.replace("https", "http"), names.GATE))

    def test_base_url_follows_the_forwarded_scheme(self) -> None:
        scope = {
            "type": "http",
            "scheme": "http",
            "headers": [(b"host", b"svc.run.app"), (b"x-forwarded-proto", b"https")],
        }
        self.assertEqual(base_url(scope), "https://svc.run.app")
        self.assertEqual(base_url({"type": "http", "headers": []}), "")


if __name__ == "__main__":
    unittest.main()
