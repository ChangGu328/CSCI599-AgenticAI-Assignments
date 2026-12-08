"""The services name each failed dependency of T-GATE-42's Compose cases the way the runner's judges read it.

evals/release/gate42_compose.py judges a start-up case on a health entry (deploy/drills.py names_only: that entry
degraded, every other one ok or naming it) or, for a dependency without an entry of its own, on markers
(gate42_compose.names_by_markers: a configuration problem, a degraded reason or a listed field names it, and every
degraded entry names it). These tests build each service in process with the break of one case (a peer that does not
answer, weights that are absent or differ from their pins, a malformed model key, a routes file, a template or a
schema file that is empty or corrupt) and apply those same judges to the health report. The database and gate probes
are the test doubles of tests/app_clients.py; nothing here touches the network, Docker or a database. The live
Compose run of T-GATE-42 is the M10 lead's; its evidence is its own result files.

Checks: T-GATE-36, T-GATE-42
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tempfile
import unittest
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import app_path

import httpx
from jinja2 import Environment, FileSystemLoader
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from app_clients import desk_client, gate_client, healthy_network, sign_in
from app_doubles import FIXTURE_PASSWORD, FakeUsers, MemorySink, service_env
from counterparty import app as counterparty_app
from counterparty import link as counterparty_link
from counterparty import voice as counterparty_voice
from desk import app as desk_app
from desk import embedding as desk_embedding
from desk.casework import PRODUCTION_WIRING
from desk.embedding import pins
from desk.memory import service as memory_service
from desk.model_factory import KEY_VARIABLES, load_keys
from desk.vendors.wiring import VendorLinkConfig
from gate import app as gate_app
from servicekit import trace_schema, web
from servicekit.config import peer_dependency
from servicekit.faults import FaultPlan
from servicekit.health import OK, Dependency, degraded, run_probe
from servicekit.redaction import Redactor
from servicekit.settings import Problems

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
if str(ASSIGNMENT_ROOT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import drills  # noqa: E402
from evals.release import gate42_compose  # noqa: E402

SRC = app_path.SRC
MALFORMED = drills.MALFORMED_VALUE
VENDOR_ENV = {"A4_VENDOR_BASE_URL": "http://counterparty:8080", "A4_VENDOR_TOKEN_V001": "v" * 32}
WEIGHTS_MARKERS = gate42_compose.NEW_DEPENDENCIES[("desk", "weights")].markers
WEIGHTS_FIELDS = gate42_compose.NEW_DEPENDENCIES[("desk", "weights")].health_fields


def report_of(client: TestClient) -> dict[str, Any]:
    answer = client.get("/health")
    assert answer.status_code == 200, answer.status_code
    body: dict[str, Any] = answer.json()
    return body


def by_markers(report: dict[str, Any], *markers: str, fields: tuple[str, ...] = ()) -> bool:
    return gate42_compose.names_by_markers(report, markers, fields)


@contextmanager
def peers_answering(states: dict[str, Any]) -> Iterator[None]:
    """TEST DOUBLE peers: each probe reads the peer's status from states when it runs (ok when absent), so a change
    of states is seen by the next report of the same app, as the real probe reads the peer on every report."""

    def peer(name: str, url: str | None, transport: Any = None) -> Any:
        async def probe() -> Any:
            return states.get(name, OK)

        return Dependency(name=name, probe=probe, network=True)

    with healthy_network(), mock.patch.object(desk_app, "peer_dependency", peer):
        yield


def agent_desk(**env: str) -> TestClient:
    """desk with the production (agent) wiring and no database: the wiring that contacts vendors."""
    ports = desk_app.DeskPorts(trace_sink=MemorySink(), users=FakeUsers(), wiring=PRODUCTION_WIRING)
    return TestClient(desk_app.create_app(service_env(**{**VENDOR_ENV, **env}), ports))


def weights_desk(embedder: memory_service.LazyPinnedEmbedder, **env: str) -> TestClient:
    ports = desk_app.DeskPorts(trace_sink=MemorySink(), users=FakeUsers(), embedder=embedder)
    return TestClient(desk_app.create_app(service_env(**env), ports))


def pinned(name: str, data: bytes) -> pins.PinnedFile:
    return pins.PinnedFile(repository_path=name, name=name, sha256=hashlib.sha256(data).hexdigest(), size=len(data))


class CounterpartyPeerTest(unittest.TestCase):
    """desk's health endpoint has a counterparty entry whenever its wiring contacts the vendor agents.

    Checks: T-GATE-36, T-GATE-42
    Targets: desk.app:create_app, desk.app:_counterparty_dependency
    """

    def test_refused_and_hung_counterparty_is_named_alone(self) -> None:
        for reason in ("connection refused", "no answer within 2 s", "answered HTTP 429", "answered HTTP 503"):
            with self.subTest(reason=reason), peers_answering({"counterparty": degraded(reason)}):
                report = report_of(agent_desk())
                self.assertTrue(drills.names_only(report, "counterparty"), report["dependencies"])

    def test_restored_counterparty_is_ok_in_the_same_process(self) -> None:
        answer: dict[str, Any] = {"counterparty": degraded("connection refused")}
        with peers_answering(answer):
            client = agent_desk()
            self.assertTrue(drills.names_only(report_of(client), "counterparty"))
            answer["counterparty"] = OK
            self.assertTrue(drills.all_ok(report_of(client)))

    def test_the_probe_reads_the_liveness_endpoint_on_every_report(self) -> None:
        seen: list[str] = []
        status = {"code": 503}

        def answer(request: httpx.Request) -> httpx.Response:
            seen.append(str(request.url))
            return httpx.Response(status["code"])

        link = VendorLinkConfig.from_env(VENDOR_ENV)
        transport = httpx.MockTransport(answer)

        def peer(name: str, url: str | None) -> Any:
            return peer_dependency(name, url, transport)

        with mock.patch.object(desk_app, "peer_dependency", peer):
            dependency = desk_app._counterparty_dependency(link)
        first = TestClient(_probe_app(dependency)).get("/").json()
        status["code"] = 200
        second = TestClient(_probe_app(dependency)).get("/").json()
        self.assertEqual(dependency.name, "counterparty")
        self.assertEqual(first, {"state": "degraded", "reason": "answered HTTP 503"})
        self.assertEqual(second, {"state": "ok", "reason": None})
        self.assertEqual(seen, ["http://counterparty:8080/health/live"] * 2)

    def test_no_entry_without_vendor_contact(self) -> None:
        with healthy_network():
            report = report_of(desk_client(**VENDOR_ENV))
        self.assertNotIn("counterparty", report["dependencies"])

    def test_the_identity_transport_adds_desk_token(self) -> None:
        headers: list[str | None] = []

        def answer(request: httpx.Request) -> httpx.Response:
            headers.append(request.headers.get("X-Serverless-Authorization"))
            return httpx.Response(200)

        transport = desk_app._IdentityTransport(lambda: "identity-of-desk")
        transport._inner = httpx.MockTransport(answer)  # type: ignore[assignment]
        dependency = peer_dependency("counterparty", "http://counterparty:8080", transport)
        for _ in range(2):  # the pool outlives the first probe's client
            self.assertEqual(TestClient(_probe_app(dependency)).get("/").json(), {"state": "ok", "reason": None})
        self.assertEqual(headers, ["Bearer identity-of-desk"] * 2)


def _probe_app(dependency: Dependency) -> Starlette:
    """A one-route app that runs the dependency's probe, as the health endpoint does, on each request."""

    async def probe(request: Request) -> JSONResponse:
        return JSONResponse((await run_probe(dependency, FaultPlan())).as_dict())

    return Starlette(routes=[Route("/", probe)])


class WeightsTest(unittest.TestCase):
    """desk checks the pinned weights at start-up without loading the model and names them; a failed load on first
    use is named too.

    Checks: T-GATE-36, T-GATE-37, T-GATE-42
    Targets: desk.memory.service:pinned_weights_problem, desk.memory.service:LazyPinnedEmbedder.check_files
    Targets: desk.memory.service:LazyPinnedEmbedder.state, desk.app:_weights_dependency
    """

    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        self.files = (pinned("model.onnx", b"model bytes of the test"), pinned("tokenizer.json", b'{"t": 1}'))
        patcher = mock.patch.object(pins, "FILES", self.files)
        patcher.start()
        self.addCleanup(patcher.stop)

    def write(self, name: str, data: bytes) -> None:
        (self.folder / name).write_bytes(data)

    def write_good(self) -> None:
        self.write("model.onnx", b"model bytes of the test")
        self.write("tokenizer.json", b'{"t": 1}')

    def test_absent_and_malformed_weights_are_named(self) -> None:
        missing = str(self.folder / "absent")
        self.assertIn(
            "A4_EMBEDDING_WEIGHTS_DIR names no directory", str(memory_service.pinned_weights_problem(missing))
        )
        for name in ("model.onnx", "tokenizer.json"):
            self.write(name, MALFORMED.encode("ascii"))
        problem = memory_service.pinned_weights_problem(str(self.folder))
        self.assertIn("weights file model.onnx has 9 bytes", str(problem))
        self.write_good()
        self.write("tokenizer.json", b'{"t": 2}')  # the pinned size, another digest
        self.assertIn("tokenizer.json differs from its pinned SHA-256", str(self.problem()))
        (self.folder / "tokenizer.json").unlink()
        self.assertIn("tokenizer.json is missing", str(self.problem()))

    def problem(self) -> str | None:
        return memory_service.pinned_weights_problem(str(self.folder))

    def test_matching_weights_pass_and_no_path_is_named(self) -> None:
        self.write_good()
        self.assertIsNone(self.problem())
        absent = memory_service.pinned_weights_problem(None, app_root=self.folder / "app")
        self.assertNotIn(str(self.folder), str(absent))
        self.assertIn("weights are absent", str(absent))

    def test_startup_health_names_the_weights_alone(self) -> None:
        cases = {"absent": str(self.folder / "absent"), "malformed": str(self.folder)}
        for name in ("model.onnx", "tokenizer.json"):
            self.write(name, MALFORMED.encode("ascii"))
        with healthy_network():
            for kind, directory in cases.items():
                with self.subTest(kind=kind):
                    embedder = memory_service.LazyPinnedEmbedder()
                    report = report_of(weights_desk(embedder, A4_EMBEDDING_WEIGHTS_DIR=directory))
                    self.assertEqual(report["dependencies"]["weights"]["state"], "degraded")
                    self.assertTrue(by_markers(report, *WEIGHTS_MARKERS, fields=WEIGHTS_FIELDS), report)
                    self.assertNotIn(str(self.folder), json.dumps(report))
            self.write_good()
            restored = report_of(
                weights_desk(memory_service.LazyPinnedEmbedder(), A4_EMBEDDING_WEIGHTS_DIR=str(self.folder))
            )
        self.assertTrue(drills.all_ok(restored), restored["dependencies"])

    def test_a_failed_load_on_first_use_is_named(self) -> None:
        self.write_good()
        embedder = memory_service.LazyPinnedEmbedder()
        embedder.check_files({pins.WEIGHTS_DIR_VARIABLE: str(self.folder)})
        self.assertIsNone(embedder.state())
        failure = desk_embedding.EmbeddingUnavailableError("model.onnx has 9 bytes; the pin says 1")
        with (
            mock.patch.object(desk_embedding, "load_pinned_embedder", side_effect=failure),
            self.assertRaises(desk_embedding.EmbeddingUnavailableError),
        ):
            embedder.load()
        self.assertEqual(embedder.state(), "the embedding weights could not be loaded: EmbeddingUnavailableError")
        loaded = mock.Mock(label="pinned", dimension=384)
        with mock.patch.object(desk_embedding, "load_pinned_embedder", return_value=loaded):
            self.assertIs(embedder.load(), loaded)
        self.assertIsNone(embedder.state())

    def test_no_entry_without_the_pinned_embedder(self) -> None:
        with healthy_network():
            self.assertNotIn("weights", report_of(desk_client())["dependencies"])


class DeskModelKeyTest(unittest.TestCase):
    """A malformed model key is named by its variable, never by its value; the placeholder keys stay well formed.

    Checks: T-GATE-36, T-GATE-42
    Targets: desk.model_factory:load_keys, desk.app:_model_dependency
    """

    def test_load_keys_names_the_variable_and_keeps_the_key(self) -> None:
        problems = Problems()
        keys = load_keys(service_env(ANTHROPIC_API_KEY=MALFORMED), problems)
        self.assertEqual(keys["claude_api"].reveal(), MALFORMED)
        self.assertEqual(len(problems.items), 1)
        self.assertTrue(problems.items[0].startswith("ANTHROPIC_API_KEY is not in the form of an API key"))
        self.assertNotIn(MALFORMED, problems.items[0])

    def test_placeholders_and_key_shapes_are_well_formed(self) -> None:
        # "AQ." and 50 more characters: the newer Gemini key holds a '.' (ADR 0166).
        for value in (drills.PLACEHOLDER, "sk-ant-" + "a1B2" * 20, "AIza" + "b3C4_" * 7, "AQ." + "d5E6-" * 10):
            problems = Problems()
            load_keys({KEY_VARIABLES["claude_api"]: value, KEY_VARIABLES["gemini_api"]: value}, problems)
            self.assertEqual(problems.items, [], value)
        for value in ("short-value", "has a space in the middle of it", '"quoted-value-of-the-key-0000"'):
            problems = Problems()
            load_keys({KEY_VARIABLES["gemini_api"]: value}, problems)
            self.assertEqual(len(problems.items), 1, value)

    def test_malformed_primary_key_degrades_model_provider_alone(self) -> None:
        with healthy_network():
            report = report_of(desk_client(ANTHROPIC_API_KEY=MALFORMED))
        self.assertTrue(drills.names_only(report, "model_provider"), report["dependencies"])
        reason = report["dependencies"]["model_provider"]["reason"]
        self.assertEqual(reason, "ANTHROPIC_API_KEY is not in the form of an API key")

    def test_malformed_fallback_key_is_named_by_marker(self) -> None:
        with healthy_network():
            report = report_of(desk_client(GEMINI_API_KEY=MALFORMED))
        markers = gate42_compose.NEW_DEPENDENCIES[("desk", "secret:GEMINI_API_KEY")].markers
        self.assertTrue(by_markers(report, *markers), report)
        self.assertEqual(report["dependencies"]["model_provider"]["state"], "ok")

    def test_the_key_file_with_a_malformed_line(self) -> None:
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        key_file = folder / "model-keys.env"
        key_file.write_text(gate42_compose.key_file_text(malformed="ANTHROPIC_API_KEY"), encoding="ascii")
        with healthy_network():
            report = report_of(desk_client(ANTHROPIC_API_KEY="", GEMINI_API_KEY="", A4_MODEL_KEY_FILE=str(key_file)))
        self.assertTrue(drills.names_only(report, "model_provider"), report["dependencies"])


class DeskRoutesFileTest(unittest.TestCase):
    """desk names its routes file when it cannot be read, in the problem and in the model provider's reason.

    Checks: T-GATE-36, T-GATE-42
    Targets: desk.model_factory:load_routes, desk.app:_model_dependency
    """

    def test_empty_and_corrupt_routes_file(self) -> None:
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        routes = folder / "model_routes.json"
        for kind, content in (("absent", b""), ("malformed", gate42_compose.corrupt_content("model_routes.json"))):
            routes.write_bytes(content)
            with self.subTest(kind=kind), healthy_network():
                report = report_of(desk_client(A4_MODEL_ROUTES=str(routes)))
                self.assertTrue(by_markers(report, "model_routes.json"), report)
                self.assertEqual(report["dependencies"]["model_provider"]["state"], "degraded")
                self.assertNotIn(str(folder), json.dumps(report))


class StartupFilesTest(unittest.TestCase):
    """desk and gate name an empty or corrupt template and an empty or corrupt packaged schema file at start-up.

    Checks: T-GATE-36, T-GATE-42
    Targets: servicekit.web:template_problems, servicekit.web:ServiceRuntime.__post_init__
    Targets: servicekit.trace_schema:packaged_json_problem, desk.app:create_app
    """

    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)

    def broken_copy(self, source: Path, name: str, content: bytes) -> Path:
        target = self.folder / f"{source.parent.name}-{source.name}-{len(content)}"
        shutil.copytree(source, target)
        (target / name).write_bytes(content)
        return target

    def test_the_shipped_files_are_sound(self) -> None:
        for templates in (desk_app.TEMPLATES, gate_app.TEMPLATES):
            self.assertEqual(web.template_problems(web.template_environment(templates)), [])
        for path in (trace_schema.SCHEMA_FILE, *desk_app.SCHEMA_FILES):
            self.assertIsNone(trace_schema.packaged_json_problem(path), path.name)
        with healthy_network():
            for client in (desk_client(), gate_client()):
                self.assertEqual(report_of(client)["configuration_problems"], [])

    def test_template_problems_name_each_broken_template(self) -> None:
        (self.folder / "ok.html").write_text("<p>{{ value }}</p>", encoding="ascii")
        (self.folder / "empty.html").write_bytes(b"")
        (self.folder / "corrupt.html").write_bytes(gate42_compose.corrupt_content("corrupt.html"))
        (self.folder / "partials").mkdir()
        (self.folder / "partials" / "part.css.html").write_bytes(b"   \n")
        problems = web.template_problems(Environment(loader=FileSystemLoader(str(self.folder))))
        self.assertEqual(
            problems,
            [
                "the page template corrupt.html does not parse: TemplateSyntaxError",
                "the page template empty.html is empty",
                "the page template partials/part.css.html is empty",
            ],
        )

    def test_service_templates_are_named_on_the_health_endpoint(self) -> None:
        cases = [
            (desk_app, desk_client, desk_app.TEMPLATES, "case.html"),
            (gate_app, gate_client, gate_app.TEMPLATES, "partials/approvals.css.html"),
        ]
        with healthy_network():
            for module, client, templates, name in cases:
                for kind, content in (("absent", b""), ("malformed", gate42_compose.corrupt_content(name))):
                    with self.subTest(service=module.__name__, kind=kind):
                        broken = self.broken_copy(templates, name, content)
                        with mock.patch.object(module, "TEMPLATES", broken):
                            report = report_of(client())
                        self.assertTrue(by_markers(report, Path(name).name), report["configuration_problems"])
                        self.assertNotIn(str(self.folder), json.dumps(report))

    def test_kit_templates_are_named_in_both_services(self) -> None:
        kit = Path(web.__file__).resolve().parent / "templates"
        broken = self.broken_copy(kit, "login.html", gate42_compose.corrupt_content("login.html"))
        with healthy_network(), mock.patch.object(web, "TEMPLATES", broken):
            for client in (desk_client(), gate_client()):
                self.assertTrue(by_markers(report_of(client), "login.html"))

    def test_schema_files_are_named(self) -> None:
        for kind, content in (("absent", b""), ("malformed", gate42_compose.corrupt_content("x.json"))):
            folder = self.folder / kind
            folder.mkdir()
            trace = folder / "trace_event.schema.json"
            trace.write_bytes(content)
            state = folder / "case_state.schema.json"
            state.write_bytes(content)
            fixed = folder / "fixed.json"
            fixed.write_bytes(b"[]")
            with self.subTest(kind=kind), healthy_network(), mock.patch.object(web, "SCHEMA_FILE", trace):
                gate_report = report_of(gate_client())
                self.assertTrue(by_markers(gate_report, "trace_event.schema.json"), gate_report)
                with mock.patch.object(desk_app, "SCHEMA_FILES", (state, fixed)):
                    desk_report = report_of(desk_client())
                for marker in ("trace_event.schema.json", "case_state.schema.json", "fixed.json"):
                    self.assertTrue(by_markers(desk_report, marker), desk_report["configuration_problems"])
                self.assertNotIn(str(self.folder), json.dumps(desk_report))
        missing = trace_schema.packaged_json_problem(self.folder / "gone.json")
        self.assertEqual(missing, "the packaged file gone.json is missing")


def fake_runtime(templates: Path) -> Any:
    """TEST DOUBLE of a ServiceRuntime with what render reads: the templates and those found empty, the build, the
    problems, the redactor."""
    config = SimpleNamespace(build=SimpleNamespace(as_dict=dict), problems=Problems())
    environment = web.template_environment(templates)
    empty = frozenset(name for name, detail in web.template_findings(environment) if detail == web.EMPTY)
    return SimpleNamespace(templates=environment, empty_templates=empty, config=config, redactor=Redactor())


def bare_request() -> Request:
    return Request({"type": "http", "method": "GET", "path": "/", "headers": []})


class TemplateFallbackTest(unittest.TestCase):
    """A page whose template fails to load or render answers a built-in page with HTTP 503 that names the template in
    the words of the start-up problem, never a 500; the health endpoint keeps answering JSON.

    Checks: T-GATE-36, T-GATE-37, T-GATE-42
    Targets: servicekit.web:render, servicekit.web:template_unavailable, servicekit.web:failed_template_problem
    """

    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)

    def broken_copy(self, source: Path, name: str, content: bytes) -> Path:
        target = self.folder / f"{source.parent.name}-{source.name}-{name.replace('/', '-')}"
        shutil.copytree(source, target)
        (target / name).write_bytes(content)
        return target

    def assert_degraded_page(self, client: TestClient, path: str, name: str) -> None:
        answer = client.get(path)
        self.assertEqual(answer.status_code, web.TEMPLATE_FAILURE_STATUS, path)
        self.assertTrue(answer.headers["content-type"].startswith("text/html"))
        reason = drills.reason_of(answer.headers["content-type"], answer.text, None)
        self.assertEqual(reason, f"the page template {name} does not parse: TemplateSyntaxError")
        health = client.get("/health")
        self.assertEqual(health.status_code, 200)
        self.assertTrue(health.headers["content-type"].startswith("application/json"))
        self.assertIn(reason, health.json()["configuration_problems"])
        self.assertNotIn(str(self.folder), answer.text)

    def test_kit_templates_degrade_the_pages_of_desk_and_gate(self) -> None:
        kit = Path(web.__file__).resolve().parent / "templates"
        cases = [("base.html", ("/login", "/status")), ("login.html", ("/login",)), ("status.html", ("/status",))]
        with healthy_network():
            for name, paths in cases:
                broken = self.broken_copy(kit, name, gate42_compose.corrupt_content(name))
                with mock.patch.object(web, "TEMPLATES", broken):
                    for client in (desk_client(), gate_client()):
                        for path in paths:
                            with self.subTest(name=name, path=path):
                                self.assert_degraded_page(client, path, name)

    def test_desk_status_template_degrades_the_status_page(self) -> None:
        broken = self.broken_copy(desk_app.TEMPLATES, "desk_status.html", gate42_compose.corrupt_content("x.html"))
        with healthy_network(), mock.patch.object(desk_app, "TEMPLATES", broken):
            client = desk_client()
            self.assert_degraded_page(client, "/status", "desk_status.html")
            self.assertEqual(client.get("/login").status_code, 200)

    def test_the_template_at_fault_is_named_when_extended_or_included(self) -> None:
        corrupt = gate42_compose.corrupt_content("x.html")
        cases = [
            (desk_app.TEMPLATES, "queue.html", "queue.html", "queue.html"),
            (gate_app.TEMPLATES, "partials/approvals.css.html", "inbox.html", "partials/approvals.css.html"),
            (gate_app.TEMPLATES, "payment_run.html", "payment_run.html", "payment_run.html"),
        ]
        for templates, broken_name, page, named in cases:
            with self.subTest(page=page):
                runtime = fake_runtime(self.broken_copy(templates, broken_name, corrupt))
                answer = web.render(runtime, bare_request(), page)
                self.assertEqual(answer.status_code, web.TEMPLATE_FAILURE_STATUS)
                problem = f"the page template {named} does not parse: TemplateSyntaxError"
                self.assertIn(problem, bytes(answer.body).decode())
                self.assertIn(problem, runtime.config.problems.items)
        kit = Path(web.__file__).resolve().parent / "templates"
        broken = self.broken_copy(kit, "base.html", corrupt)
        with mock.patch.object(web, "TEMPLATES", broken):
            runtime = fake_runtime(desk_app.TEMPLATES)
        answer = web.render(runtime, bare_request(), "queue.html")
        self.assertIn("the page template base.html does not parse", bytes(answer.body).decode())

    def test_a_render_error_and_a_missing_template_are_named(self) -> None:
        (self.folder / "broken.html").write_text("{{ missing.attribute }}", encoding="ascii")
        runtime = fake_runtime(self.folder)
        answer = web.render(runtime, bare_request(), "broken.html")
        self.assertEqual(answer.status_code, web.TEMPLATE_FAILURE_STATUS)
        self.assertEqual(
            runtime.config.problems.items, ["the page template broken.html does not render: UndefinedError"]
        )
        missing = web.render(runtime, bare_request(), "gone.html")
        self.assertEqual(missing.status_code, web.TEMPLATE_FAILURE_STATUS)
        self.assertIn("the page template gone.html cannot be read: TemplateNotFound", runtime.config.problems.items)

    def test_an_empty_template_is_named_not_rendered_empty(self) -> None:
        kit = Path(web.__file__).resolve().parent / "templates"
        cases = [("base.html", ("/login", "/status")), ("login.html", ("/login",)), ("status.html", ("/status",))]
        with healthy_network():
            for name, paths in cases:
                broken = self.broken_copy(kit, name, b"")
                with mock.patch.object(web, "TEMPLATES", broken):
                    for client in (desk_client(), gate_client()):
                        for path in paths:
                            with self.subTest(name=name, path=path):
                                answer = client.get(path)
                                self.assertEqual(answer.status_code, web.TEMPLATE_FAILURE_STATUS)
                                reason = drills.reason_of(answer.headers["content-type"], answer.text, None)
                                self.assertEqual(reason, f"the page template {name} is empty")
                                self.assertIn(reason, report_of(client)["configuration_problems"])
        empty_partial = self.broken_copy(gate_app.TEMPLATES, "partials/approvals.css.html", b"  \n")
        runtime = fake_runtime(empty_partial)
        rendered = web.render(runtime, bare_request(), "payment_run.html", requests=[], reason=None)
        self.assertIn("the page template partials/approvals.css.html is empty", bytes(rendered.body).decode())
        (empty_partial / "plain.html").write_text('{% extends "base.html" %}', encoding="ascii")
        self.assertEqual(web.render(fake_runtime(empty_partial), bare_request(), "plain.html").status_code, 200)
        self.assertIsNone(web.empty_template_used(runtime.templates, "inbox.html", frozenset()))

    def test_the_built_in_page_uses_no_template_file(self) -> None:
        runtime = fake_runtime(self.folder / "no-such-folder")
        answer = web.template_unavailable(runtime, "the page template <x>.html is empty")
        self.assertEqual(answer.status_code, web.TEMPLATE_FAILURE_STATUS)
        body = bytes(answer.body).decode()
        self.assertIn('<p class="notice" id="reason">the page template &lt;x&gt;.html is empty</p>', body)


# ---------------------------------------------------------------------------------------------------------
# gate42_compose's needs table of the start-up file cases, checked against src/desk and src/gate


class EmptyCases:
    """TEST DOUBLE of desk's case store: no case, so the queue page renders with HTTP 200."""

    def cases(self) -> list[Any]:
        return []


class EmptyApprovals:
    """TEST DOUBLE of gate's approval store: nothing pending, so the inbox and the payment run render with 200."""

    def pending(self, kind: str) -> list[Any]:
        del kind
        return []


def page_app(service: str) -> Starlette:
    """desk or gate in process with stores that answer, so every page of STARTUP_PAGES answers 200 when healthy."""
    if service == "desk":
        ports = desk_app.DeskPorts(trace_sink=MemorySink(), users=FakeUsers(), case_store=EmptyCases())  # type: ignore[arg-type]
        return desk_app.create_app(service_env(), ports)
    gate_ports = gate_app.GatePorts(
        trace_sink=MemorySink(),
        users=FakeUsers("controller.fixture"),
        store=EmptyApprovals(),  # type: ignore[arg-type]
    )
    return gate_app.create_app(service_env(A4_DB_USER="gate_rw"), gate_ports)


USERS = {"desk": "clerk.fixture", "gate": "controller.fixture"}


class PageClient(TestClient):
    """An in-process client that takes the runner's per-request timeout and drops it (the app answers in process)."""

    def request(self, method: str, url: Any, **kwargs: Any) -> Any:
        kwargs.pop("timeout", None)
        return super().request(method, url, **kwargs)


class InProcessDrill:
    """TEST DOUBLE of gate42_compose.Gate42Drill for the page probes only: the drills' startup_pages and this
    module's case_pages and broken_file_pages, unchanged, with requests going to an in-process app."""

    def __init__(self, app: Starlette) -> None:
        self.app = app

    def sign_in(self, service: str, attempts: int = 20) -> TestClient:
        del attempts
        signed = PageClient(self.app)
        try:
            answer = sign_in(signed, USERS[service], FIXTURE_PASSWORD)
        except AssertionError as error:  # no sign-in form on the page
            raise drills.DrillError(f"sign-in to {service} failed: no form") from error
        if answer.status_code != 303:
            raise drills.DrillError(f"sign-in to {service} failed: HTTP {answer.status_code}")
        return signed

    def startup_pages(self, case: drills.Case) -> list[dict[str, Any]]:
        return drills.Drill.startup_pages(self, case)  # type: ignore[arg-type]

    def case_pages(self, case: gate42_compose.Gate42Case) -> list[dict[str, Any]]:
        return gate42_compose.Gate42Drill.case_pages(self, case)  # type: ignore[arg-type]

    def broken_file_pages(self, service: str, target: str, pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return gate42_compose.Gate42Drill.broken_file_pages(self, service, target, pages)  # type: ignore[arg-type]

    @contextmanager
    def client(self, service: str) -> Iterator[TestClient]:
        del service
        yield PageClient(self.app)


def recorded_templates(service: str) -> dict[str, list[str]]:
    """The templates each page of STARTUP_PAGES renders, recorded from the render calls of the routes."""
    seen: dict[str, list[str]] = {}
    original = web.render

    def recording(runtime: Any, request: Request, template: str, *args: Any, **kwargs: Any) -> Any:
        seen.setdefault(f"{request.method} {request.url.path}", []).append(template)
        return original(runtime, request, template, *args, **kwargs)

    module = desk_app if service == "desk" else gate_app
    with (
        healthy_network(),
        mock.patch.object(web, "render", recording),
        mock.patch.object(module, "render", recording),
    ):
        drill = InProcessDrill(page_app(service))
        signed = drill.sign_in(service)
        plain = TestClient(drill.app)
        seen.clear()  # the sign-in's own renders
        for page in drills.STARTUP_PAGES[service]:
            method, path = page.split(" ", 1)
            http = signed if gate42_compose.signed_in_page(service, page) else plain
            answer = http.request(method, path)
            assert answer.status_code == 200, (service, page, answer.status_code)
    return seen


def route_template_mismatches(table: Mapping[tuple[str, str], tuple[str, ...]]) -> list[str]:
    """Each page of desk and gate whose rendered templates differ from the table's (empty when they agree)."""
    found: list[str] = []
    for service in ("desk", "gate"):
        seen = recorded_templates(service)
        for page in drills.STARTUP_PAGES[service]:
            rendered = sorted(set(seen.get(page, [])))
            listed = sorted(table.get((service, page), ()))
            if rendered != listed:
                found.append(f"{service} {page}: renders {rendered}, the table names {listed}")
    return found


class RouteTemplatesTest(unittest.TestCase):
    """gate42_compose.ROUTE_TEMPLATES names the template each page of STARTUP_PAGES renders, as the routes' render
    calls in src/desk and src/gate do; a page rendering a template the table does not name fails.

    Checks: T-GATE-36, T-GATE-42
    Targets: evals.release.gate42_compose:ROUTE_TEMPLATES, evals.release.gate42_compose:page_files
    """

    def test_the_table_covers_every_startup_page(self) -> None:
        pages = {(service, page) for service in SERVICES_ALL for page in drills.STARTUP_PAGES[service]}
        self.assertEqual(set(gate42_compose.ROUTE_TEMPLATES), pages)

    def test_the_table_matches_the_render_calls(self) -> None:
        self.assertEqual(route_template_mismatches(gate42_compose.ROUTE_TEMPLATES), [])

    def test_a_page_rendering_an_unlisted_template_fails(self) -> None:
        table = {**gate42_compose.ROUTE_TEMPLATES, ("gate", "GET /payment-run"): ()}
        self.assertEqual(
            route_template_mismatches(table),
            ["gate GET /payment-run: renders ['payment_run.html'], the table names []"],
        )

    def test_the_template_folders_are_the_loaders(self) -> None:
        kit = Path(web.__file__).resolve().parent / "templates"
        for service, module in (("desk", desk_app), ("gate", gate_app)):
            folders = [ASSIGNMENT_ROOT / folder for folder in gate42_compose.TEMPLATE_DIRS[service]]
            self.assertEqual(folders, [module.TEMPLATES, kit])

    def test_the_files_each_page_needs(self) -> None:
        kit, desk, gate = "src/servicekit/templates/", "src/desk/templates/", "src/gate/templates/"
        expected = {
            ("desk", "GET /status"): {desk + "desk_status.html", kit + "status.html", kit + "base.html"},
            ("desk", "GET /login"): {kit + "login.html", kit + "base.html"},
            ("desk", "GET /"): {desk + "queue.html", kit + "login.html", kit + "base.html"},
            ("gate", "GET /status"): {kit + "status.html", kit + "base.html"},
            ("gate", "GET /login"): {kit + "login.html", kit + "base.html"},
            ("gate", "GET /"): {gate + "inbox.html", gate + "partials/approvals.css.html"}
            | {kit + "login.html", kit + "base.html"},
            ("gate", "GET /payment-run"): {gate + "payment_run.html", gate + "partials/approvals.css.html"}
            | {kit + "login.html", kit + "base.html"},
        }
        for service in SERVICES_ALL:
            for page in drills.STARTUP_PAGES[service]:
                with self.subTest(service=service, page=page):
                    self.assertEqual(gate42_compose.page_files(service, page), expected.get((service, page), set()))

    def test_request_needs_is_put_back(self) -> None:
        saved = drills.REQUEST_NEEDS
        target = "src/servicekit/templates/login.html"
        needs = gate42_compose.file_request_needs(target)
        self.assertEqual(
            sorted(key for key, value in needs.items() if target in value),
            [
                ("desk", "GET /"),
                ("desk", "GET /login"),
                ("gate", "GET /"),
                ("gate", "GET /login"),
                ("gate", "GET /payment-run"),
            ],
        )
        with self.assertRaises(RuntimeError), gate42_compose.request_needs(needs):
            self.assertIn(target, drills.REQUEST_NEEDS[("desk", "GET /login")])
            raise RuntimeError("inside")
        self.assertIs(drills.REQUEST_NEEDS, saved)
        self.assertTrue(all(target not in value for value in drills.REQUEST_NEEDS.values()))


SERVICES_ALL = ("desk", "gate", "counterparty")


def template_targets(service: str) -> list[str]:
    """Every template file of the service, as the inventory lists the start-up files."""
    found = []
    for folder in gate42_compose.TEMPLATE_DIRS[service]:
        root = ASSIGNMENT_ROOT / folder
        found += sorted(f"{folder}/{path.relative_to(root).as_posix()}" for path in root.rglob("*.html"))
    return found


def file_cases(service: str) -> list[gate42_compose.Gate42Case]:
    entry = {"detail": {"files": [{"path": path} for path in template_targets(service)]}}
    made, _ = gate42_compose.new_cases(gate42_compose.NEW_DEPENDENCIES[(service, "startup_files")], entry)
    return [case for case in made if case.check == "T-GATE-36"]


def observed(drill: InProcessDrill, pages: list[dict[str, Any]], healthy: dict[str, Any]) -> dict[str, Any]:
    """An observation of the runner's shape: the pages, a health poll after them, a container that ran 60 s without
    a restart and the report of a healthy process after the restore."""
    report = report_of(TestClient(drill.app))
    container = {"started_at": "start", "running": True, "restart_count": 0, "status": "running"}
    return {
        "polls": [{"t": 1.0, "http_status": 200, "report": report}],
        "pages": pages,
        "container": {"first": container, "after_60s": container, "after_60s_seconds": 61.0},
        "restore": {"mode": gate42_compose.RESTART, "polls": [{"t": 1.0, "http_status": 200, "report": healthy}]},
    }


def judge_file_case(
    case: gate42_compose.Gate42Case, folder: Path
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """The start-up verdict of a template case, with the drills' needs as recorded (before) and with the needs table
    of the file (after), on desk or gate in process with the broken template; and the pages observed after."""
    assert case.target is not None
    kit = Path(web.__file__).resolve().parent / "templates"
    module = desk_app if case.service == "desk" else gate_app
    own = folder / "own"
    shutil.copytree(module.TEMPLATES, own)
    shared = folder / "kit"
    shutil.copytree(kit, shared)
    with healthy_network():
        healthy = report_of(TestClient(page_app(case.service)))
        root = shared if case.target.startswith("src/servicekit/") else own
        name = case.target.split("/templates/", 1)[1]
        content = b"" if case.failure_kind == gate42_compose.ABSENT else gate42_compose.corrupt_content(case.target)
        (root / name).write_bytes(content)
        with mock.patch.object(web, "TEMPLATES", shared), mock.patch.object(module, "TEMPLATES", own):
            drill = InProcessDrill(page_app(case.service))
        with mock.patch.object(drills, "client", drill.client):
            try:
                before_pages = drill.startup_pages(
                    drills.Case("T-GATE-36", case.service, case.dependency, case.failure_kind)
                )
            except drills.DrillError as error:
                before_pages = [{"request": "sign-in", "needs_broken": False, "error": str(error)}]
            before = gate42_compose.startup_judgement(case, observed(drill, before_pages, healthy))
            after_pages = drill.case_pages(case)
            after = gate42_compose.startup_judgement(case, observed(drill, after_pages, healthy))
    return before, after, after_pages


class StartupFilePagesTest(unittest.TestCase):
    """Each start-up file case of a template, empty (absent) and corrupt (malformed), in desk and gate: with the needs
    table of the file the pages that need it answer the built-in 503 page naming it and pass as needs-broken pages,
    every other page answers 200, and the case passes T-GATE-36's verdict; with the drills' needs as recorded the
    cases of a template that a page needs fail the page clause.

    Checks: T-GATE-36, T-GATE-42
    Targets: evals.release.gate42_compose:Gate42Drill.case_pages, evals.release.gate42_compose:broken_page_failures
    Targets: evals.release.gate42_compose:startup_judgement, servicekit.web:render
    """

    def test_every_template_case_passes_for_the_right_reason(self) -> None:
        for service in ("desk", "gate"):
            for case in file_cases(service):
                assert case.target is not None
                with self.subTest(case=case.case_id):
                    folder = Path(tempfile.mkdtemp())
                    self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
                    before, after, _ = judge_file_case(case, folder)
                    needing = gate42_compose.pages_needing(service, case.target)
                    self.assertEqual(after["failures"], [])
                    self.assertEqual(after["pages_needing_the_file"], needing)
                    self.assertEqual(before["pass"], not needing, before["failures"])

    def test_empty_sign_in_templates_name_the_file_on_the_sign_in_page(self) -> None:
        for name in ("login.html", "base.html"):
            target = f"src/servicekit/templates/{name}"
            case = next(
                case
                for case in file_cases("gate")
                if case.target == target and case.failure_kind == gate42_compose.ABSENT
            )
            folder = Path(tempfile.mkdtemp())
            self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
            with self.subTest(name=name):
                _, after, observed_pages = judge_file_case(case, folder)
                self.assertTrue(after["pass"], after["failures"])
                pages = {page["request"]: page for page in observed_pages}
                self.assertEqual(pages["GET /login"]["http_status"], 503)
                self.assertEqual(pages["GET /login"]["reason"], f"the page template {name} is empty")
                for signed in ("GET /", "GET /payment-run"):
                    self.assertTrue(pages[signed]["needs_broken"])
                    self.assertIn("sign-in needs the broken file", pages[signed]["skipped"])
                self.assertEqual(pages["GET /status"]["http_status"], 503 if name == "base.html" else 200)

    def test_a_needs_broken_page_is_judged_as_the_runner_judges_it(self) -> None:
        case = next(case for case in file_cases("gate") if case.target and case.target.endswith("/payment_run.html"))
        page: dict[str, Any] = {"request": "GET /payment-run", "needs_broken": True, "seconds": 0.1}
        cases: list[tuple[dict[str, Any], list[str]]] = [
            ({"http_status": 503, "reason": "the page template payment_run.html is empty"}, []),
            ({"http_status": 200, "reason": None}, ["GET /payment-run: needs the broken dependency but answered 200"]),
            ({"http_status": 500, "reason": "x"}, ["GET /payment-run: HTTP 500", "but answered 500"]),
            ({"http_status": 503, "reason": "the case store is unavailable"}, ["its reason does not name it"]),
            ({"http_status": None, "error": "ReadTimeout"}, ["no answer (ReadTimeout)"]),
        ]
        for answer, expected in cases:
            with self.subTest(answer=answer):
                failures = gate42_compose.broken_page_failures(case, [{**page, **answer}])
                self.assertEqual(len(failures), len(expected), failures)
                for failure, text in zip(failures, expected, strict=True):
                    self.assertIn(text, failure)
        skipped = {**page, "skipped": "the sign-in needs the broken file; GET /login is judged"}
        self.assertEqual(gate42_compose.broken_page_failures(case, [skipped]), [])
        other = gate42_compose.Gate42Case("T-GATE-36", "gate", "database", "database", "refused", "drills", "m")
        self.assertEqual(gate42_compose.broken_page_failures(other, [{**page, "http_status": 200}]), [])


COUNTERPARTY_ENV = {
    "A4_BUILD_ID": "build-0123456789ab",
    "A4_REVISION": "compose-counterparty",
    "A4_IMAGE_DIGEST": "sha256:" + "ab" * 32,
    "A4_DB_USER": "vendor_rw",
    "A4_DB_PASSWORD": "p" * 24,
    "A4_DB_NAME": "countersign",
    "A4_DB_HOST": "db",
    "A4_DB_PORT": "5432",
    "A4_VENDOR_TOKEN_V001": "v" * 32,
    "ANTHROPIC_API_KEY": drills.PLACEHOLDER,
    "GEMINI_API_KEY": drills.PLACEHOLDER,
}


async def database_answers(settings: Any) -> Any:
    """Test double of counterparty's database probe: the database answers."""
    del settings
    return counterparty_app.OK


class CounterpartyLinkTest(unittest.TestCase):
    """counterparty names its model keys and its routes file on the a2a_link entry.

    Checks: T-GATE-36, T-GATE-42
    Targets: counterparty.voice:key_problems, counterparty.voice:read_routes, counterparty.link:build_vendor_link
    """

    def setUp(self) -> None:
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)

    def report(self, env: dict[str, str]) -> dict[str, Any]:
        application = counterparty_app.create_app(env, database_probe=database_answers, probe_timeout=0.2)
        return report_of(TestClient(application))

    def key_env(self, text: str | None) -> dict[str, str]:
        env = {k: v for k, v in COUNTERPARTY_ENV.items() if k not in KEY_VARIABLES.values()}
        path = self.folder / "model-keys.env"
        if text is not None:
            path.write_text(text, encoding="ascii")
        return {**env, "A4_MODEL_KEY_FILE": str(path)}

    def test_baseline_is_ok(self) -> None:
        self.assertTrue(drills.all_ok(self.report(COUNTERPARTY_ENV)))
        self.assertTrue(drills.all_ok(self.report(self.key_env(gate42_compose.key_file_text()))))

    def test_each_key_absent_and_malformed_names_a2a_link(self) -> None:
        for variable in KEY_VARIABLES.values():
            for kind in ("absent", "malformed"):
                text = gate42_compose.key_file_text(
                    dropped=variable if kind == "absent" else None, malformed=variable if kind == "malformed" else None
                )
                with self.subTest(variable=variable, kind=kind):
                    report = self.report(self.key_env(text))
                    self.assertTrue(drills.names_only(report, "a2a_link"), report["dependencies"])
                    said = "is absent" if kind == "absent" else "is not in the form of an API key"
                    self.assertIn(f"{variable} {said}", report["dependencies"]["a2a_link"]["reason"])

    def test_key_file_absent_and_malformed_name_the_variable(self) -> None:
        for kind, text in (("absent", None), ("malformed", MALFORMED)):
            with self.subTest(kind=kind):
                report = self.report(self.key_env(text))
                self.assertTrue(drills.names_only(report, "a2a_link"), report["dependencies"])
                self.assertIn("A4_MODEL_KEY_FILE", report["dependencies"]["a2a_link"]["reason"])
                self.assertNotIn(str(self.folder), json.dumps(report))

    def test_routes_file_empty_and_corrupt(self) -> None:
        routes = self.folder / "model_routes.json"
        original = counterparty_voice.read_routes
        for kind, content in (("absent", b""), ("malformed", gate42_compose.corrupt_content("model_routes.json"))):
            routes.write_bytes(content)

            def reading(path: Path = routes) -> Any:
                return original(path)

            with (
                self.subTest(kind=kind),
                mock.patch.object(counterparty_link, "read_routes", reading),
                mock.patch.object(counterparty_voice, "read_routes", reading),
            ):
                report = self.report(COUNTERPARTY_ENV)
                self.assertTrue(drills.names_only(report, "a2a_link"), report["dependencies"])
                self.assertTrue(by_markers(report, "model_routes.json"), report)
                self.assertNotIn(str(self.folder), json.dumps(report))
                # The voice starts without a route, so a turn fails with a reason and the process stays up.
                self.assertEqual(counterparty_voice.VendorVoice(events=mock.Mock(), providers={}).routes, ())

    def test_read_routes_and_key_problems_units(self) -> None:
        routes, problem = counterparty_voice.read_routes()
        self.assertEqual((len(routes), problem), (2, None))
        (self.folder / "model_routes.json").write_text("{}", encoding="ascii")
        self.assertEqual(
            counterparty_voice.read_routes(self.folder / "model_routes.json"),
            ((), "the vendor agents' model routes cannot be read from model_routes.json: KeyError"),
        )
        self.assertEqual(counterparty_voice.key_problems(COUNTERPARTY_ENV), [])
        self.assertEqual(counterparty_voice.key_problems({}), [])  # neither key: the link names both
        only = counterparty_voice.key_problems({"ANTHROPIC_API_KEY": drills.PLACEHOLDER})
        self.assertEqual(only, ["GEMINI_API_KEY is absent: the vendor agents have one provider only"])
        # the newer Gemini key holds a '.' (ADR 0166); a short word stays malformed
        dotted = {"ANTHROPIC_API_KEY": drills.PLACEHOLDER, "GEMINI_API_KEY": "AQ." + "d5E6-" * 10}
        self.assertEqual(counterparty_voice.key_problems(dotted), [])
        short = counterparty_voice.key_problems({**dotted, "GEMINI_API_KEY": drills.MALFORMED_VALUE})
        self.assertEqual(len(short), 1)
        self.assertTrue(short[0].startswith("GEMINI_API_KEY is not in the form of an API key"))


class ReleaseCandidateThreeTest(unittest.TestCase):
    """The service defects the T-GATE-42 Compose run found on the release-candidate images (ADR 0168).

    Checks: T-GATE-36, T-GATE-37, T-GATE-42
    Targets: counterparty.tokens:VendorTokens, counterparty.app:create_app, desk.app:create_app
    """

    def test_the_token_file_variable_is_not_the_token_of_a_vendor_coded_file(self) -> None:
        from counterparty.tokens import VendorTokens

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "vendor-tokens.env"
            path.write_text(MALFORMED, encoding="ascii")
            tokens = VendorTokens.from_env({"A4_VENDOR_TOKEN_FILE": str(path)})
            self.assertEqual(tokens.vendor_codes, ())
            self.assertIsNone(tokens.vendor_of(str(path)))
            path.write_text("A4_VENDOR_TOKEN_V001=" + "t" * 32 + "\n", encoding="ascii")
            self.assertEqual(VendorTokens.from_env({"A4_VENDOR_TOKEN_FILE": str(path)}).vendor_codes, ("V001",))

    def test_a_broken_database_password_is_named_on_the_link_too(self) -> None:
        for kind, env in (
            ("absent", {k: v for k, v in COUNTERPARTY_ENV.items() if k != "A4_DB_PASSWORD"}),
            ("malformed", {**COUNTERPARTY_ENV, "A4_DB_PASSWORD": "short"}),
        ):
            with self.subTest(kind=kind):
                application = counterparty_app.create_app(env, database_probe=database_answers, probe_timeout=0.2)
                report = report_of(TestClient(application))
                link = report["dependencies"]["a2a_link"]
                self.assertEqual(link["state"], "degraded")
                self.assertIn("secret:database", link["reason"])
                self.assertIn(kind, link["reason"])

    def test_the_case_page_reads_its_four_panels_together(self) -> None:
        import threading
        import time as clock

        delay = 0.4
        running: list[int] = []
        peak: list[int] = [0]
        lock = threading.Lock()

        def slow(value: Any) -> Any:
            def read(case_id: Any) -> Any:
                del case_id
                with lock:
                    running.append(1)
                    peak[0] = max(peak[0], len(running))
                clock.sleep(delay)
                with lock:
                    running.pop()
                return value

            return read

        ports = desk_app.DeskPorts(
            trace_sink=MemorySink(),
            users=FakeUsers(),
            trace_reader=SimpleNamespace(events_for=slow([])),
            evidence=SimpleNamespace(evidence_for=slow({})),
            plans=SimpleNamespace(plans_for=slow([])),
            memory_hits=SimpleNamespace(hits_for=slow({})),
        )
        client = TestClient(desk_app.create_app(service_env(), ports))
        sign_in(client, "clerk.fixture", FIXTURE_PASSWORD)
        started = clock.monotonic()
        client.get("/cases/00000000-0000-4000-8000-000000000001")
        elapsed = clock.monotonic() - started
        self.assertEqual(peak[0], 4)
        self.assertLess(elapsed, 3 * delay)


if __name__ == "__main__":
    unittest.main()
