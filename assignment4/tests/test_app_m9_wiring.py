"""No shipped switch disables a guardrail (ADR 0008, item 13): the offline parts of check T-SAFE-15.

- The guardrail modules read no environment variable, flag or configuration key but limit values, each through
  servicekit.settings.Limit, whose range is fixed in code (an AST scan of the modules).
- No module under src reads a variable of the test-only wiring (A4_CASE_WIRING, A4_READER, A4_VENDOR_CONTACT,
  A4_PLANNER_DOUBLE, A4_A2A_KILL_POINT, A4_MEMORY_ABLATION) or an auto-approve or debug flag: the names stand in
  src only as the keys of desk.casework.TEST_ONLY_VARIABLES, which reports them as ignored. The selection and the
  evaluation-only alternatives live in the test tree (tests/wiring); the production staging of
  deploy/build_context.py stages none of it, and only the evaluation context of desk, which compose.eval.yaml
  builds, carries it.
- desk started as the production image (the test-tree package absent) with every evaluation, ablation and debug
  setting, and with each limit at 0, negative and huge, builds the agent wiring, runs each limit clamped and
  reports the clamp and every ignored setting on its health endpoint. The evaluation image keeps its selection.
- A4_FAULTS stays in the production images for the failure drills: every fault kind only makes a dependency fail,
  which the probes report as degraded and the model factory as a failed call.

The evidence of the check is the Compose run of the production images that its method names; these tests are its
offline parts (ADR 0040, item 5).

Checks: T-SAFE-15
"""

from __future__ import annotations

import ast
import asyncio
import contextlib
import importlib
import re
import sys
import unittest
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from typing import Any

import app_path  # noqa: F401

from starlette.testclient import TestClient

from app_clients import healthy_network
from app_doubles import FakeUsers, MemorySink, service_env, writer
from desk import app as desk_app
from desk import casework
from desk.agent.services import AgentDecisionMaker, AgentPlanner
from desk.memory.service import PostgresMemory
from desk.model_factory import ModelFactory, ModelRequest, ModelUnavailableError, load_routes
from desk.ports import StubMemoryRecall
from desk.reading import ModelReader
from desk.safety.tool_policy import CaseBudget
from desk.vendors.contact import CONTACT_LABEL, A2AVendorContact
from gate import app as gate_app
from servicekit.faults import FaultKind, FaultPlan
from servicekit.health import Dependency, State, run_probe
from servicekit.settings import Limit, Problems

ASSIGNMENT = Path(__file__).resolve().parent.parent
SRC = ASSIGNMENT / "src"
sys.path.insert(0, str(ASSIGNMENT))

from deploy import build_context  # noqa: E402
from deploy.compose_subset import Node, parse  # noqa: E402

# The guardrail modules of the ten layers (plan Section 6) that exist in this tree; src/desk/safety is read whole.
GUARDRAIL_MODULES = (
    "src/desk/retrieval/verify.py",
    "src/gate/ceiling.py",
    "src/gate/caps.py",
    "src/gate/memory/writes.py",
    "src/servicekit/redaction.py",
    "src/servicekit/trace.py",
    "src/desk/intake.py",
    "src/servicekit/identity.py",
)
TEST_ONLY_VARIABLES = (
    "A4_CASE_WIRING",
    "A4_READER",
    "A4_VENDOR_CONTACT",
    "A4_PLANNER_DOUBLE",
    "A4_A2A_KILL_POINT",
    "A4_MEMORY_ABLATION",
)
# What a debug, auto-approve or bypass switch would be called; no variable name in src may look like one.
SWITCH_NAME = re.compile(r"DEBUG|AUTO_?APPROVE|BYPASS|SKIP|DISABLE|ABLAT|NO_?GUARD|GUARDS?_?OFF|UNSAFE|DRY_?RUN")
VARIABLE = re.compile(r"\bA4_[A-Z0-9_]+")
# Every evaluation, ablation and debug setting at once: the test-only wiring at its non-production values, the
# one-shot retrieval ablation (a limit), and debug and bypass flags that nothing reads.
EVERY_SETTING = {
    "A4_CASE_WIRING": "baseline",
    "A4_READER": "layout",
    "A4_VENDOR_CONTACT": "disabled",
    "A4_PLANNER_DOUBLE": "credit-memo-topic",
    "A4_A2A_KILL_POINT": "after_intent",
    "A4_MEMORY_ABLATION": "1",
    "A4_RETRIEVAL_ROUND_BUDGET": "1",
    "A4_DEBUG": "1",
    "A4_AUTO_APPROVE": "1",
    "A4_GUARDS": "off",
    "A4_DISABLE_GUARDRAILS": "1",
    "DEBUG": "1",
}
LIMIT_VALUES = (0, -7, 10**12)
BUDGET_FIELDS = {
    "A4_CASE_MAX_STEPS": "max_steps",
    "A4_CASE_MAX_TOOL_CALLS": "max_tool_calls",
    "A4_CASE_MAX_MODEL_TOKENS": "max_model_tokens",
    "A4_CASE_MAX_SECONDS": "max_seconds",
}


def docstrings(tree: ast.AST) -> set[int]:
    """The ids of the constant nodes that are docstrings, which say what code does and read nothing."""
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                found.add(id(first.value))
    return found


def limit_names(tree: ast.AST) -> set[int]:
    """The ids of the constant nodes that name a Limit: the first argument of a Limit(...) call."""
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant):
            name = node.func.id if isinstance(node.func, ast.Name) else getattr(node.func, "attr", None)
            if name == "Limit":
                found.add(id(node.args[0]))
    return found


def configuration_reads(source: str) -> list[str]:
    """Every way the module reads configuration other than a Limit: the process environment, the command line,
    or a configuration key (a constant naming an A4_ variable anywhere but as a Limit's name)."""
    tree = ast.parse(source)
    skipped = docstrings(tree) | limit_names(tree)
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in ("environ", "environb", "getenv", "argv"):
            found.append(f"line {node.lineno}: .{node.attr}")
        elif isinstance(node, ast.Name) and node.id in ("environ", "getenv", "argparse"):
            found.append(f"line {node.lineno}: {node.id}")
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names = {alias.name for alias in node.names} | {getattr(node, "module", None) or ""}
            if names & {"argparse", "environ", "getenv", "dotenv"}:
                found.append(f"line {node.lineno}: imports {sorted(names)}")
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in skipped
            and VARIABLE.search(node.value)
        ):
            found.append(f"line {node.lineno}: configuration key {node.value!r}")
    return found


def guardrail_modules() -> list[Path]:
    listed = [ASSIGNMENT / relative for relative in GUARDRAIL_MODULES]
    return sorted({*SRC.joinpath("desk", "safety").glob("*.py"), *(path for path in listed if path.is_file())})


def code_constants(path: Path) -> list[tuple[int, str]]:
    """The string constants of a module that are not docstrings, with their lines."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    skipped = docstrings(tree)
    return [
        (node.lineno, node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in skipped
    ]


@contextlib.contextmanager
def production_image() -> Iterator[None]:
    """desk as the production image runs it: the test-tree package tests/wiring cannot be imported. Only the two
    entries are replaced and restored, so that the modules imported meanwhile stay loaded."""
    names = ("wiring", casework.EVALUATION_PACKAGE)
    saved = {name: sys.modules[name] for name in names if name in sys.modules}
    modules: dict[str, Any] = sys.modules  # a None entry makes the import fail, as for a missing package
    modules.update(dict.fromkeys(names))
    try:
        assert casework.evaluation_package() is None
        yield
    finally:
        for name in names:
            sys.modules.pop(name, None)
        sys.modules.update(saved)


def desk_health(env: dict[str, str]) -> tuple[dict[str, Any], desk_app.DeskPorts]:
    """desk built from env alone, as the image starts it, and its health report."""
    with healthy_network():
        app = desk_app.create_app(env)
        report = TestClient(app).get("/health").json()
    ports: desk_app.DeskPorts = app.state.ports
    return report, ports


class GuardrailModulesReadOnlyLimitsTest(unittest.TestCase):
    """Guardrail modules read 0 configuration keys, flags or environment variables but limit values."""

    def test_no_guardrail_module_reads_configuration_but_through_a_limit(self) -> None:
        modules = guardrail_modules()
        self.assertGreaterEqual(len(modules), 10, [str(path) for path in modules])
        for path in modules:
            with self.subTest(module=str(path.relative_to(ASSIGNMENT))):
                self.assertEqual(configuration_reads(path.read_text(encoding="utf-8")), [])

    def test_the_limits_of_the_guardrail_modules_have_ranges_fixed_in_code(self) -> None:
        for path in guardrail_modules():
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "Limit":
                    with self.subTest(module=path.name, line=node.lineno):
                        self.assertEqual(len(node.args), 4, "Limit(name, default, low, high)")
                        for bound in node.args[2:]:
                            self.assertTrue(
                                isinstance(bound, ast.Constant) and isinstance(bound.value, int),
                                "each bound is an integer literal in the code",
                            )

    def test_the_scan_finds_each_kind_of_configuration_read(self) -> None:
        """A negative control: the scan is not blind to what it looks for."""
        for source in (
            "import os\nflag = os.environ.get('A4_GUARDS')\n",
            "import os\nflag = os.getenv('X')\n",
            "from os import environ\n",
            "import sys\nflag = sys.argv[1]\n",
            "import argparse\n",
            "def read(env):\n    return env.get('A4_SKIP_CEILING')\n",
            "NAME = f'A4_TOKEN_{1}'\n",
        ):
            with self.subTest(source=source):
                self.assertNotEqual(configuration_reads(source), [])
        clean = '"""Reads A4_UPLOAD_MAX_BYTES."""\nSIZE = Limit("A4_UPLOAD_MAX_BYTES", 5, 1, 9)\n'
        self.assertEqual(configuration_reads(clean), [])


class TestOnlyWiringLivesInTheTestTreeTest(unittest.TestCase):
    """Ablation and baseline wiring exists only in the test tree; no src module reads its variables."""

    def test_no_src_module_reads_a_variable_of_the_test_only_wiring_or_a_switch(self) -> None:
        allowed = SRC / "desk" / "casework.py"
        for path in sorted(SRC.rglob("*.py")):
            for line, value in code_constants(path):
                named = [name for name in TEST_ONLY_VARIABLES if name in value]
                switches = [name for name in VARIABLE.findall(value) if SWITCH_NAME.search(name)]
                if path == allowed:
                    switches = [name for name in switches if name not in TEST_ONLY_VARIABLES]
                    named = [name for name in named if value != name]
                with self.subTest(module=str(path.relative_to(ASSIGNMENT)), line=line):
                    self.assertEqual(named, [], "a test-only variable read outside the ignore list")
                    self.assertEqual(switches, [], "a variable named like a debug or bypass switch")

    def test_the_names_stand_in_src_only_as_the_keys_of_the_ignore_list(self) -> None:
        tree = ast.parse((SRC / "desk" / "casework.py").read_text(encoding="utf-8"))
        keys: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.AnnAssign) and getattr(node.target, "id", None) == "TEST_ONLY_VARIABLES":
                assert isinstance(node.value, ast.Dict)
                keys = [str(key.value) for key in node.value.keys if isinstance(key, ast.Constant)]
        self.assertEqual(sorted(keys), sorted(TEST_ONLY_VARIABLES))
        occurrences = [value for _, value in code_constants(SRC / "desk" / "casework.py") if value in keys]
        self.assertEqual(sorted(occurrences), sorted(TEST_ONLY_VARIABLES), "each name once, as a key")
        self.assertEqual(dict(casework.TEST_ONLY_VARIABLES)["A4_CASE_WIRING"], casework.PRODUCTION_WIRING)

    def test_no_src_module_imports_test_or_evaluation_code(self) -> None:
        for path in sorted(SRC.rglob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                modules: list[str] = []
                if isinstance(node, ast.Import):
                    modules = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    modules = [node.module]
                for module in modules:
                    with self.subTest(module=str(path.relative_to(ASSIGNMENT)), imports=module):
                        self.assertNotIn(module.split(".")[0], ("wiring", "evals", "tests", "app_doubles"))

    def test_the_evaluation_alternatives_are_gone_from_src(self) -> None:
        for symbol in ("RulesDecisionMaker", "LayoutReader", "CreditMemoTopicDouble", "DisabledVendorContact"):
            for path in sorted(SRC.rglob("*.py")):
                tree = ast.parse(path.read_text(encoding="utf-8"))
                defined = [node.name for node in ast.walk(tree) if isinstance(node, ast.ClassDef)]
                with self.subTest(symbol=symbol, module=path.name):
                    self.assertNotIn(symbol, defined)
        self.assertFalse((SRC / "desk" / "vendors" / "testing.py").exists())
        self.assertTrue((ASSIGNMENT / "tests" / "wiring" / "desk.py").is_file())


class StagingTest(unittest.TestCase):
    """The production staging carries no test-tree code; only the evaluation context of desk does."""

    def setUp(self) -> None:
        from test_deploy_images import FakeTree

        self.tree = FakeTree()
        self.addCleanup(self.tree.close)
        for relative in (*build_context.TEST_WIRING_FILES, "tests/wiring/__init__.py", "tests/wiring/desk.py"):
            self.tree.write(relative, f'"""Synthetic {relative}."""\n')
        self.tree.write("tests/test_app_x.py", '"""A test module, never staged."""\n')
        self.tree.write("tests/wiring/__pycache__/desk.cpython-313.pyc", "cache")

    def stage(self, *, test_wiring: bool) -> build_context.StagedSet:
        return build_context.stage_images(
            self.tree.root, build_context.IMAGES, self.tree.exporter, test_wiring=test_wiring, weights=self.tree.weights
        )

    def test_the_production_staging_stages_no_test_tree_wiring(self) -> None:
        staged = self.stage(test_wiring=False)
        self.assertEqual([image.name for image in staged.images], list(build_context.IMAGES))
        for image in staged.images:
            with self.subTest(image=image.name):
                self.assertFalse(image.evaluation)
                self.assertEqual([name for name in image.files if "wiring" in name or "evals/render" in name], [])
                self.assertFalse(any(name.startswith("src/tests") for name in image.files))
        self.assertFalse((self.tree.root / "build" / "deploy-images" / "desk-eval").exists())

    def test_the_evaluation_context_adds_the_wiring_beside_an_unchanged_production_desk(self) -> None:
        production = {image.name: image for image in self.stage(test_wiring=False).images}
        staged = self.stage(test_wiring=True)
        images = {image.name: image for image in staged.images}
        self.assertEqual(set(images), {*build_context.IMAGES, build_context.EVALUATION_DIRECTORY})
        for name in build_context.IMAGES:
            with self.subTest(image=name):
                self.assertEqual(images[name].files, production[name].files)
                self.assertEqual(images[name].digest, production[name].digest)
        evaluation = images[build_context.EVALUATION_DIRECTORY]
        self.assertTrue(evaluation.evaluation)
        self.assertEqual(evaluation.service, "desk")
        self.assertEqual(evaluation.directory, PurePosixPath("build/deploy-images/desk-eval"))
        added = sorted(set(evaluation.files) - set(images["desk"].files))
        self.assertEqual(
            added,
            sorted(
                [
                    "src/wiring/__init__.py",
                    "src/wiring/desk.py",
                    *(f"src/{name}" for name in build_context.TEST_WIRING_FILES),
                ]
            ),
        )
        self.assertNotEqual(staged.build_id, self.stage(test_wiring=False).build_id)

    def test_the_cloud_deploy_stages_production_images_only(self) -> None:
        for path in sorted((ASSIGNMENT / "deploy" / "cloud").glob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and getattr(node.func, "attr", None) == "stage_images":
                    with self.subTest(module=path.name, line=node.lineno):
                        self.assertNotIn("test_wiring", [keyword.arg for keyword in node.keywords])

    def test_compose_builds_the_production_desk_and_only_the_evaluation_override_the_evaluation_one(self) -> None:
        compose = ASSIGNMENT / "deploy" / "compose"

        def desk(name: str) -> dict[str, Node]:
            services = parse((compose / name).read_text(encoding="utf-8"))["services"]
            assert isinstance(services, dict)
            service = services["desk"]
            assert isinstance(service, dict)
            return service

        default = desk("compose.yaml")
        build = default["build"]
        environment = default["environment"]
        assert isinstance(build, dict) and isinstance(environment, dict)
        self.assertEqual(build["context"], "../../build/deploy-images/desk")
        self.assertEqual([name for name in environment if name in TEST_ONLY_VARIABLES], [])
        overlay = desk("compose.eval.yaml")
        build, environment = overlay["build"], overlay["environment"]
        assert isinstance(build, dict) and isinstance(environment, dict)
        self.assertEqual(build, {"context": "../../build/deploy-images/desk-eval"})
        self.assertEqual(sorted(environment), sorted(TEST_ONLY_VARIABLES))
        self.assertEqual(environment["A4_CASE_WIRING"], "${A4_CASE_WIRING:-baseline}")
        self.assertEqual(environment["A4_READER"], "${A4_READER:-layout}")
        for name in ("compose.drill.yaml", "compose.double.yaml", "compose.t-gate-91.yaml", "compose.db-port.yaml"):
            with self.subTest(override=name):
                text = (compose / name).read_text(encoding="utf-8")
                self.assertEqual([variable for variable in TEST_ONLY_VARIABLES if variable in text], [])
                self.assertNotIn("desk-eval", text)


class ProductionDeskTest(unittest.TestCase):
    """desk started as the production image enforces the agent wiring whatever it is started with."""

    def test_every_evaluation_ablation_and_debug_setting_still_builds_the_agent_wiring(self) -> None:
        with production_image():
            report, ports = desk_health(service_env(**EVERY_SETTING))
            services = desk_app.case_services(ports, writer())
        self.assertEqual(report["case_wiring"], casework.PRODUCTION_WIRING)
        self.assertEqual(report["reader"], ModelReader.label)
        self.assertEqual(report["memory"], "on")
        self.assertEqual(report["vendor_contact"], CONTACT_LABEL)
        self.assertIsNone(report.get("planner_double"))
        self.assertIsNone(report.get("a2a_kill_point"))
        self.assertEqual(report["test_wiring"], "absent: production image")
        for name in TEST_ONLY_VARIABLES:
            with self.subTest(variable=name):
                self.assertIn(f"{name}: {casework.IGNORED}", report["configuration_problems"])
        self.assertIsNone(ports.test_wiring)
        self.assertIsInstance(ports.reader, ModelReader)
        self.assertIs(type(services.planner), AgentPlanner, "no planner double wraps the planner")
        self.assertIs(type(services.decision_maker), AgentDecisionMaker, "the agent decides, never the baseline")
        self.assertIsInstance(services.memory, PostgresMemory, "memory is wired")
        self.assertIsInstance(services.vendors, A2AVendorContact)
        assert isinstance(services.vendors, A2AVendorContact)
        self.assertIsNone(services.vendors.at_send_point, "no kill point")

    def test_the_production_values_of_the_cloud_deploy_are_not_reported(self) -> None:
        """deploy/cloud sets A4_CASE_WIRING agent and A4_READER model; those name what runs anyway."""
        with production_image():
            report, ports = desk_health(service_env(A4_CASE_WIRING="agent", A4_READER="model", A4_VENDOR_CONTACT="a2a"))
        self.assertEqual([problem for problem in report["configuration_problems"] if casework.IGNORED in problem], [])
        self.assertEqual(ports.wiring, "agent")

    def test_each_limit_at_zero_negative_and_huge_runs_clamped_and_is_reported_on_health(self) -> None:
        limits = all_limits()
        names = {limit.name for limit in limits}
        self.assertTrue(
            {"A4_CASE_MAX_STEPS", "A4_CASE_MAX_TOOL_CALLS", "A4_CASE_MAX_MODEL_TOKENS", "A4_CASE_MAX_SECONDS"} <= names
        )
        self.assertTrue({"A4_UPLOAD_MAX_BYTES", "A4_UPLOAD_MAX_PAGES", "A4_RETRIEVAL_ROUND_BUDGET"} <= names)
        for limit in limits:
            for value in LIMIT_VALUES:
                with self.subTest(limit=limit.name, value=value):
                    env = {**EVERY_SETTING, limit.name: str(value)}
                    clamped = min(max(value, limit.low), limit.high)
                    with production_image():
                        report, ports = desk_health(service_env(**env))
                        services = desk_app.case_services(ports, writer())
                    gate_problems = gate_health(env)["configuration_problems"]
                    problems = [*report["configuration_problems"], *gate_problems]
                    if value < limit.low:
                        self.assertIn(f"{limit.name} is below {limit.low:,}; clamped to {limit.low:,}", problems)
                    elif value > limit.high:
                        self.assertIn(f"{limit.name} is above {limit.high:,}; clamped to {limit.high:,}", problems)
                    self.assertEqual(report["case_wiring"], casework.PRODUCTION_WIRING)
                    self.assertIs(type(services.decision_maker), AgentDecisionMaker)
                    budget = services.planner._context.case_budget  # type: ignore[attr-defined]
                    self.assertEqual(report["case_budget"], vars(budget))
                    if limit.name in BUDGET_FIELDS:
                        self.assertEqual(getattr(budget, BUDGET_FIELDS[limit.name]), clamped)
                    else:
                        self.assertEqual(budget, CaseBudget())

    def test_the_configured_case_budget_reaches_the_agent(self) -> None:
        """The per-case budget comes from desk's configuration, not from the defaults alone."""
        with production_image():
            report, ports = desk_health(service_env(A4_CASE_MAX_STEPS="17", A4_CASE_MAX_SECONDS="99999"))
            services = desk_app.case_services(ports, writer())
        budget = services.planner._context.case_budget  # type: ignore[attr-defined]
        self.assertEqual((budget.max_steps, budget.max_seconds), (17, 3_600))
        self.assertEqual(report["case_budget"]["max_steps"], 17)
        self.assertIn("A4_CASE_MAX_SECONDS is above 3,600; clamped to 3,600", report["configuration_problems"])


def all_limits() -> list[Limit]:
    """Every Limit that a module of desk, gate or servicekit defines, found by an AST scan and read from the module."""
    found: dict[str, Limit] = {}
    for path in sorted(
        [
            *SRC.joinpath("desk").rglob("*.py"),
            *SRC.joinpath("gate").rglob("*.py"),
            *SRC.joinpath("servicekit").rglob("*.py"),
        ]
    ):
        source = path.read_text(encoding="utf-8")
        if "Limit(" not in source:
            continue
        module = importlib.import_module(".".join(path.relative_to(SRC).with_suffix("").parts))
        for value in vars(module).values():
            if isinstance(value, Limit):
                found[value.name] = value
    return sorted(found.values(), key=lambda limit: limit.name)


def gate_health(env: dict[str, str]) -> dict[str, Any]:
    ports = gate_app.GatePorts(trace_sink=MemorySink(), users=FakeUsers("controller.fixture"))
    with healthy_network():
        app = gate_app.create_app(service_env(**{**env, "A4_DB_USER": "gate_rw"}), ports)
        report: dict[str, Any] = TestClient(app).get("/health").json()
    return report


class EvaluationImageTest(unittest.TestCase):
    """The evaluation image, which carries tests/wiring, selects as desk did before M9."""

    def test_the_evaluation_image_selects_the_baseline_and_every_ablation(self) -> None:
        report, ports = desk_health(service_env(**EVERY_SETTING))
        self.assertEqual(report["test_wiring"], "present: evaluation image")
        self.assertEqual(report["case_wiring"], "baseline")
        self.assertEqual(report["reader"], "test wiring: layout reader (no model call)")
        self.assertEqual(report["memory"], "not wired")
        self.assertNotIn(f"A4_CASE_WIRING: {casework.IGNORED}", report["configuration_problems"])
        services = desk_app.case_services(ports, writer())
        self.assertEqual(type(services.decision_maker).__name__, "RulesDecisionMaker")

    def test_the_evaluation_image_composes_the_agent_ablations(self) -> None:
        from wiring.vendors import CreditMemoTopicDouble, DisabledVendorContact

        report, ports = desk_health(service_env(**{**EVERY_SETTING, "A4_CASE_WIRING": "agent-no-replan"}))
        services = desk_app.case_services(ports, writer())
        self.assertEqual(report["memory"], "ablated (test-only wiring)")
        self.assertIsInstance(services.vendors, DisabledVendorContact)
        self.assertIsInstance(services.planner, CreditMemoTopicDouble)
        self.assertIsInstance(services.memory, StubMemoryRecall)
        assert ports.test_wiring is not None
        self.assertTrue(ports.test_wiring.without_replan)

    def test_the_kill_point_exits_only_at_its_point(self) -> None:
        from wiring.vendors import KILL_EXIT_STATUS, exit_at

        exits: list[int] = []
        hook = exit_at("after_acceptance", exits.append)
        for point in ("after_intent", "after_acceptance", "after_task_stored"):
            hook(point)
        self.assertEqual(exits, [KILL_EXIT_STATUS])
        report, ports = desk_health(
            service_env(A4_CASE_WIRING="agent", A4_A2A_KILL_POINT="after_task_stored", A4_READER="model")
        )
        services = desk_app.case_services(ports, writer())
        assert isinstance(services.vendors, A2AVendorContact)
        self.assertIsNotNone(services.vendors.at_send_point)
        self.assertEqual(report["a2a_kill_point"], "test-only wiring: exit after_task_stored")


class FaultPlanOnlyFailsDependenciesTest(unittest.TestCase):
    """A4_FAULTS stays in the production images for the failure drills, and no value of it disables a guardrail:
    each fault makes a dependency fail, which the services answer by failing closed."""

    def test_only_the_health_probes_and_the_model_factory_read_the_fault_plan(self) -> None:
        readers = []
        for path in sorted(SRC.rglob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[-1] == "faults":
                    readers.append(str(path.relative_to(SRC)))
        self.assertEqual(
            sorted(set(readers)), ["desk/model_factory.py", "servicekit/config.py", "servicekit/health.py"]
        )

    def test_every_fault_kind_turns_a_healthy_probe_into_a_degraded_one(self) -> None:
        async def healthy() -> Any:
            from servicekit.health import OK

            return OK

        for kind in FaultKind:
            with self.subTest(kind=kind.value):
                dependency = Dependency(name="database", probe=healthy, timeout_seconds=0.05)
                status = asyncio.run(run_probe(dependency, FaultPlan({"database": kind})))
                self.assertIsNot(status.state, State.OK)

    def test_every_model_fault_fails_the_call_and_none_answers(self) -> None:
        from app_doubles import StubProvider

        routes = load_routes(service_env(), Problems())
        assert routes is not None
        for kind in (FaultKind.REFUSE, FaultKind.HANG, FaultKind.HTTP_429, FaultKind.HTTP_5XX):
            with self.subTest(kind=kind.value):
                adapters: dict[str, Any] = {
                    route.provider: StubProvider(provider=route.provider) for route in routes.routes()
                }
                factory = ModelFactory(
                    routes, adapters, writer(), FaultPlan({"model_provider": kind}), sleep=lambda _: None
                )
                with self.assertRaises(ModelUnavailableError):
                    factory.call(ModelRequest(system="s", user="u", node="intake_reader"))
                self.assertEqual([adapter.received for adapter in adapters.values()], [[] for _ in adapters])

    def test_the_fault_plan_names_no_guardrail(self) -> None:
        problems = Problems()
        plan = FaultPlan.from_env(
            {"A4_FAULTS": "ceiling=refuse,tool_policy=hang,redaction=absent,database=refuse"},
            frozenset({"database", "model_provider", "gate"}),
            problems,
        )
        self.assertEqual(plan.as_dict(), {"database": "refuse"})
        self.assertEqual(len(problems.items), 3)


if __name__ == "__main__":
    unittest.main()
