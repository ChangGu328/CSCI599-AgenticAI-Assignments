"""The desk and gate service skeletons: health under broken dependencies, the build identity, the internal
edges of ADR 0014 and the session-guarded pages.

The drills (T-GATE-36 to T-GATE-39) and the live edge check (T-GATE-40) run on Docker Compose and on
the deployed skeleton; these tests implement their offline parts with the services in process
(ADR 0040, item 5). The database and peer probes are replaced by test doubles that answer ok, so
that one dependency at a time can be broken by the fault plan or by its absent secret.
"""

from __future__ import annotations

import ast
import re
import unittest
from pathlib import Path
from typing import Any

import app_path

from starlette.testclient import TestClient

from app_clients import desk_client, gate_client, healthy_network, sign_in
from app_doubles import EDGE_SECRET_RESUME, EDGE_SECRET_TICK, FIXTURE_PASSWORD, FakeUsers, service_env
from desk import app as desk_app
from gate import app as gate_app
from servicekit.identity import EDGE_TOKEN_HEADER, EdgeRefusedError, GoogleIdentityVerifier

DESK_DEPENDENCIES: tuple[str, ...] = (
    "database",
    "model_provider",
    "gate",
    "trace",
    "secret:session",
    "secret:edge",
    "secret:database",
)
GATE_DEPENDENCIES: tuple[str, ...] = ("database", "desk", "trace", "secret:session", "secret:edge", "secret:database")


def states(report: dict[str, Any]) -> dict[str, str]:
    return {name: entry["state"] for name, entry in report["dependencies"].items()}


class StartupHealthTest(unittest.TestCase):
    """Each service starts and answers HTTP 200 on its health endpoint with each dependency broken in turn.

    Checks: T-GATE-36
    """

    def assert_only_degraded(self, client: TestClient, broken: str, names: tuple[str, ...]) -> None:
        answer = client.get("/health")
        self.assertEqual(answer.status_code, 200)
        observed = states(answer.json())
        self.assertEqual(set(observed), set(names))
        self.assertEqual(observed[broken], "degraded", broken)
        self.assertEqual({name for name, state in observed.items() if state != "ok"}, {broken})
        self.assertEqual(client.get("/status").status_code, 200)
        self.assertEqual(client.get("/login").status_code, 200)

    def test_baseline_every_dependency_ok(self) -> None:
        with healthy_network():
            for client, names in ((desk_client(), DESK_DEPENDENCIES), (gate_client(), GATE_DEPENDENCIES)):
                report = client.get("/health").json()
                self.assertEqual(set(states(report)), set(names))
                self.assertEqual(set(states(report).values()), {"ok"}, report)
                self.assertEqual(report["status"], "ok")

    def test_network_dependencies_refused_and_hung(self) -> None:
        cases = [("desk", "database"), ("desk", "gate"), ("gate", "database"), ("gate", "desk")]
        with healthy_network():
            for service, dependency in cases:
                for kind in ("refuse", "hang"):
                    with self.subTest(service=service, dependency=dependency, kind=kind):
                        if service == "desk":
                            client, names = desk_client(A4_FAULTS=f"{dependency}={kind}"), DESK_DEPENDENCIES
                        else:
                            client, names = gate_client(A4_FAULTS=f"{dependency}={kind}"), GATE_DEPENDENCIES
                        self.assert_only_degraded(client, dependency, names)

    def test_model_provider_answering_429_and_5xx(self) -> None:
        with healthy_network():
            for kind in ("http_429", "http_5xx"):
                with self.subTest(kind=kind):
                    self.assert_only_degraded(
                        desk_client(A4_FAULTS=f"model_provider={kind}"), "model_provider", DESK_DEPENDENCIES
                    )

    def test_each_secret_absent_and_malformed(self) -> None:
        cases = {
            "secret:session": "A4_SESSION_SECRET",
            "secret:database": "A4_DB_PASSWORD",
            "model_provider": "ANTHROPIC_API_KEY",
        }
        with healthy_network():
            for dependency, variable in cases.items():
                with self.subTest(dependency=dependency, kind="absent"):
                    self.assert_only_degraded(desk_client(**{variable: ""}), dependency, DESK_DEPENDENCIES)
            with self.subTest(dependency="secret:session", kind="malformed"):
                self.assert_only_degraded(desk_client(A4_SESSION_SECRET="short"), "secret:session", DESK_DEPENDENCIES)
            for client, names in (
                (desk_client(A4_EDGE_SECRET_TICK="short"), DESK_DEPENDENCIES),
                (gate_client(A4_EDGE_SECRET_RESUME=""), GATE_DEPENDENCIES),
            ):
                with self.subTest(dependency="secret:edge"):
                    self.assert_only_degraded(client, "secret:edge", names)

    def test_no_trace_store_reports_the_trace_degraded(self) -> None:
        with healthy_network():
            client = TestClient(desk_app.create_app(service_env(), desk_app.DeskPorts(users=FakeUsers())))
            self.assert_only_degraded(client, "trace", DESK_DEPENDENCIES)

    def test_an_active_fault_plan_is_shown(self) -> None:
        with healthy_network():
            report = desk_client(A4_FAULTS="database=refuse").get("/health").json()
        self.assertEqual(report["fault_injection"], {"database": "refuse"})


class BuildIdentityTest(unittest.TestCase):
    """The status page shows the build identifier, revision, process start time and image digest prefix
    of the process, equal to its health endpoint.

    Checks: T-GATE-92
    """

    def test_status_page_equals_health_endpoint(self) -> None:
        with healthy_network():
            for client in (desk_client(), gate_client()):
                report = client.get("/health").json()
                page = client.get("/status").text
                for field in ("build_id", "revision", "process_started_at", "image_digest_prefix"):
                    with self.subTest(field=field):
                        match = re.search(rf'data-field="{field}">([^<]*)<', page)
                        assert match is not None
                        self.assertEqual(match.group(1), report[field])
                self.assertEqual(report["image_digest_prefix"], "ab" * 6)
                self.assertIn(f'id="build-id">{report["build_id"]}<', page)

    def test_a_restarted_process_shows_a_later_start_and_the_same_build(self) -> None:
        with healthy_network():
            first = desk_client().get("/health").json()
            second = desk_client().get("/health").json()
        self.assertEqual(first["build_id"], second["build_id"])
        self.assertGreater(second["process_started_at"], first["process_started_at"])


class EdgeIdentityTest(unittest.TestCase):
    """A call on an internal edge without the caller's credential, or with a wrong one, is refused.

    Checks: T-GATE-40
    """

    def test_shared_secret_edges(self) -> None:
        with healthy_network():
            desk, gate = desk_client(), gate_client()
            for client, path, secret in (
                (desk, "/internal/resume", EDGE_SECRET_RESUME),
                (desk, "/internal/tick", EDGE_SECRET_TICK),
                (gate, "/internal/tick", EDGE_SECRET_TICK),
            ):
                with self.subTest(path=path):
                    self.assertEqual(client.post(path).status_code, 401)
                    self.assertEqual(client.post(path, headers={EDGE_TOKEN_HEADER: "w" * 40}).status_code, 403)
                    accepted = client.post(path, headers={EDGE_TOKEN_HEADER: secret})
                    self.assertNotIn(accepted.status_code, (401, 403))

    def test_the_resume_secret_does_not_open_the_tick_edge(self) -> None:
        with healthy_network():
            answer = desk_client().post("/internal/tick", headers={EDGE_TOKEN_HEADER: EDGE_SECRET_RESUME})
        self.assertEqual(answer.status_code, 403)

    def test_an_edge_without_configuration_refuses_every_call(self) -> None:
        with healthy_network():
            client = desk_client(A4_EDGE_SECRET_TICK="")
            self.assertEqual(
                client.post("/internal/tick", headers={EDGE_TOKEN_HEADER: EDGE_SECRET_TICK}).status_code, 403
            )
            unknown_mode = desk_client(A4_IDENTITY_MODE="")
            self.assertEqual(unknown_mode.post("/internal/tick").status_code, 403)

    def test_google_identity_tokens(self) -> None:
        def verify(token: str, audience: str) -> dict[str, Any]:  # TEST DOUBLE of google-auth's verification
            if token != "good-token" or audience != "https://desk.example.test":
                raise ValueError("bad token")
            return {"iss": "https://accounts.google.com", "email": "gate@example.test", "email_verified": True}

        verifier = GoogleIdentityVerifier("https://desk.example.test", frozenset({"gate@example.test"}), verify)
        self.assertEqual(verifier.verify({"authorization": "Bearer good-token"}).identity, "gate@example.test")
        for headers in ({}, {"authorization": "Bearer bad-token"}, {"authorization": "Basic good-token"}):
            with self.subTest(headers=headers), self.assertRaises(EdgeRefusedError):
                verifier.verify(headers)
        other = GoogleIdentityVerifier("https://desk.example.test", frozenset({"sched@example.test"}), verify)
        with self.assertRaises(EdgeRefusedError):
            other.verify({"authorization": "Bearer good-token"})


class SessionTest(unittest.TestCase):
    """A page without a signed-in session reads and writes nothing; sign-in needs the form token.

    Checks: T-GATE-40
    """

    def test_pages_without_a_session_redirect_to_sign_in(self) -> None:
        with healthy_network():
            client = desk_client()
            for path in ("/", "/cases/00000000-0000-0000-0000-000000000001"):
                answer = client.get(path, follow_redirects=False)
                self.assertEqual((answer.status_code, answer.headers["location"]), (303, "/login"))
            answer = client.post("/intake", files={"invoice": ("a.pdf", b"%PDF-1.4")}, follow_redirects=False)
            self.assertEqual(answer.status_code, 303)

    def test_sign_in_with_and_without_the_right_password_and_token(self) -> None:
        with healthy_network():
            client = desk_client()
            self.assertEqual(sign_in(client, "clerk.fixture", "wrong").status_code, 401)
            forged = client.post("/login", data={"username": "clerk.fixture", "password": FIXTURE_PASSWORD})
            self.assertEqual(forged.status_code, 403)
            self.assertEqual(sign_in(client, "clerk.fixture", FIXTURE_PASSWORD).status_code, 303)
            # Signed in, the queue page runs (it answers 503 here only because these ports have no case store).
            self.assertIn(client.get("/", follow_redirects=False).status_code, (200, 503))

    def test_without_a_session_secret_sign_in_is_unavailable_and_the_service_stays_up(self) -> None:
        with healthy_network():
            client = desk_client(A4_SESSION_SECRET="")
            self.assertEqual(client.get("/login").status_code, 200)
            self.assertEqual(client.post("/login", data={"username": "x"}).status_code, 503)
            self.assertEqual(client.get("/health").status_code, 200)


class RequestTimeTest(unittest.TestCase):
    """A request that needs a missing dependency is refused with 503 and a reason, never a 500.

    Checks: T-GATE-37
    """

    def test_case_trace_without_a_trace_store_answers_503_with_a_reason(self) -> None:
        with healthy_network():
            client = TestClient(desk_app.create_app(service_env(), desk_app.DeskPorts(users=FakeUsers())))
            sign_in(client, "clerk.fixture", FIXTURE_PASSWORD)
            answer = client.get("/cases/00000000-0000-0000-0000-000000000001/trace.json")
            self.assertEqual(answer.status_code, 503)
            self.assertIn("reason", answer.json())
            self.assertEqual(client.get("/health").status_code, 200)


class TickTest(unittest.TestCase):
    """The tick answers HTTP 200 with its per-item outcomes, also while a dependency is broken.

    Checks: T-GATE-38
    """

    def test_both_ticks_answer_with_an_item_list_under_a_broken_database(self) -> None:
        with healthy_network():
            for client in (desk_client(A4_FAULTS="database=refuse"), gate_client(A4_FAULTS="database=hang")):
                answer = client.post("/internal/tick", headers={EDGE_TOKEN_HEADER: EDGE_SECRET_TICK})
                self.assertEqual(answer.status_code, 200)
                self.assertIsInstance(answer.json()["items"], list)


class PeerProbeTest(unittest.TestCase):
    """The peer probe reads the peer's liveness endpoint, which probes nothing, so two services that
    probe each other cannot call each other in a loop.

    Checks: T-GATE-36
    """

    def test_desk_probes_gate_liveness_without_reaching_gate_dependencies(self) -> None:
        import asyncio

        import httpx

        from servicekit.config import peer_dependency
        from servicekit.faults import FaultPlan
        from servicekit.health import run_probe

        gate = gate_app.create_app(service_env(A4_DB_USER="gate_rw", A4_FAULTS="database=hang,desk=hang"))
        transport = httpx.ASGITransport(app=gate)
        probe = peer_dependency("gate", "http://gate.test", transport=transport)
        status = asyncio.run(run_probe(probe, FaultPlan()))
        self.assertEqual(status.state.value, "ok")


class GoogleEdgeConfigurationTest(unittest.TestCase):
    """In google mode each internal edge accepts only its own callers: the scheduler opens the tick, not
    the resume.

    Checks: T-GATE-40
    """

    def test_the_scheduler_is_refused_on_the_resume_edge(self) -> None:
        from servicekit.config import load_config
        from servicekit.identity import EdgeRefusedError

        env = service_env(
            A4_IDENTITY_MODE="google",
            A4_SELF_URL="https://desk.example.test",
            A4_ALLOWED_CALLERS_RESUME="gate@example.test",
            A4_ALLOWED_CALLERS_TICK="sched@example.test",
        )
        config = load_config(
            "desk",
            env,
            inbound_edges=("resume", "tick"),
            outbound=False,
            peer_variable="A4_GATE_URL",
            known_dependencies=frozenset(),
        )

        def claims(email: str) -> Any:
            def verify(token: str, audience: str) -> dict[str, Any]:  # TEST DOUBLE of google-auth
                return {"iss": "https://accounts.google.com", "email": email, "email_verified": True}

            return verify

        for edge, email, accepted in (
            ("resume", "gate@example.test", True),
            ("resume", "sched@example.test", False),
            ("tick", "sched@example.test", True),
            ("tick", "gate@example.test", False),
        ):
            verifier = config.verifiers[edge]
            assert isinstance(verifier, GoogleIdentityVerifier)
            verifier._verify = claims(email)
            with self.subTest(edge=edge, email=email):
                if accepted:
                    self.assertEqual(verifier.verify({"authorization": "Bearer t"}).identity, email)
                else:
                    with self.assertRaises(EdgeRefusedError):
                        verifier.verify({"authorization": "Bearer t"})


class RequestLimitsTest(unittest.TestCase):
    """Bodies are refused by their declared size before they are read, and a failing trace reader answers 503.

    Checks: T-GATE-37
    """

    def test_intake_needs_a_declared_length_within_the_limit(self) -> None:
        with healthy_network():
            client = desk_client(A4_UPLOAD_MAX_BYTES="10000")
            sign_in(client, "clerk.fixture", FIXTURE_PASSWORD)
            too_large = client.post("/intake", content=b"x" * 40_000, headers={"content-type": "multipart/form-data"})
            self.assertEqual(too_large.status_code, 413)

    def test_a_failing_trace_reader_answers_503_with_a_reason(self) -> None:
        class BrokenReader:  # TEST DOUBLE
            def events_for(self, case_id: Any) -> Any:
                raise OSError("trace store down")

        with healthy_network():
            ports = desk_app.DeskPorts(trace_reader=BrokenReader(), users=FakeUsers())
            client = TestClient(desk_app.create_app(service_env(), ports))
            sign_in(client, "clerk.fixture", FIXTURE_PASSWORD)
            answer = client.get("/cases/00000000-0000-0000-0000-000000000001/trace.json")
            self.assertEqual(answer.status_code, 503)
            self.assertIn("reason", answer.json())


class ImportBoundaryTest(unittest.TestCase):
    """gate runs no model: it imports no provider SDK, nothing from desk and no model module."""

    def test_gate_imports_neither_desk_nor_a_model_sdk(self) -> None:
        forbidden = ("desk", "anthropic", "google.genai", "openai")
        for path in sorted((Path(app_path.SRC) / "gate").rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                modules = [a.name for a in node.names] if isinstance(node, ast.Import) else []
                if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                    modules = [node.module]
                for module in modules:
                    with self.subTest(path=path.name, module=module):
                        self.assertFalse(any(module == f or module.startswith(f + ".") for f in forbidden))


if __name__ == "__main__":
    unittest.main()
