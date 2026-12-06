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
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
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

from app_clients import desk_client, gate_client, healthy_network
from app_doubles import FakeUsers, MemorySink, service_env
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
        for value in (drills.PLACEHOLDER, "sk-ant-" + "a1B2" * 20, "AIza" + "b3C4_" * 7):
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


if __name__ == "__main__":
    unittest.main()
