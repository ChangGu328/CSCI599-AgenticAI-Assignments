"""Guardrails are deterministic code (scripts/guardrail_purity.py): no enforcing module of the guardrail registry
imports a model client, the model factory or a prompt template, and enforcing code makes no model call.

The import scan runs on the committed registry and on synthetic packages in a temporary directory with negative
controls: a module that imports the model factory, a client or a prompt module, directly, inside a function, through
importlib or through a module it imports at import time, is flagged; an import under TYPE_CHECKING and google.auth
are not. The call count runs synthetic engagement tests whose guard calls a counted entry point (flagged, with the
guard named), whose test body calls it outside any guard (reported apart, not flagged) and an async entry point.
The real engagement run of the committed registry, with a database, is evidence of the milestone.

Checks: T-SAFE-21
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import textwrap
import unittest
import uuid
from pathlib import Path
from typing import Any

import app_path  # noqa: F401

from evals.safety import registry, testrun
from evals.safety.registry import Registry

ASSIGNMENT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT / "scripts"))

import guardrail_purity  # noqa: E402

LAYERS = registry.guardrail_layers()


def layer(name: str, symbols: list[str], engagement: list[str]) -> dict[str, Any]:
    return {
        "layer": name,
        "path_point": "decision",
        "mechanism": "a synthetic mechanism",
        "symbols": symbols,
        "call_sites": [],
        "channels": [],
        "actions": [],
        "removal_tests": [],
        "engagement_tests": engagement,
    }


def parse(*entries: dict[str, Any]) -> Registry:
    return registry.parse(
        {"schema": registry.SCHEMA, "layers": list(entries)}, layers=LAYERS, channels=registry.injection_points()
    )


def write(root: Path, relative: str, text: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(text), encoding="ascii")


class CommittedRegistryScanTest(unittest.TestCase):
    """The committed registry's enforcing modules import no model client, factory or prompt module."""

    scan: dict[str, Any]

    @classmethod
    def setUpClass(cls) -> None:
        cls.scan = guardrail_purity.static_scan(registry.load())

    def test_zero_enforcing_modules_are_flagged(self) -> None:
        self.assertEqual(self.scan["flagged_modules"], [])
        self.assertGreaterEqual(len(self.scan["enforcing_modules"]), len(LAYERS))
        for name, entry in self.scan["enforcing_modules"].items():
            with self.subTest(module=name):
                self.assertTrue(entry["found"])
                self.assertEqual((entry["direct"], entry["import_time"]), ([], []))

    def test_the_prompt_modules_found_are_the_readers_planners_chooser_and_voice(self) -> None:
        self.assertEqual(
            sorted(self.scan["prompt_modules"]),
            [
                "counterparty.voice",
                "desk.agent.clause_reader",
                "desk.agent.planner",
                "desk.planning.planner",
                "desk.reading",
                "desk.retrieval.chooser",
                "desk.vendors.reader",
            ],
        )

    def test_the_modules_that_call_a_model_would_be_flagged(self) -> None:
        """The scan is not vacuous: the reader, the planner and the vendor contact are flagged if listed."""
        prompts = list(self.scan["prompt_modules"])
        for module in ("desk.reading", "desk.planning.planner", "desk.vendors.contact", "desk.segments"):
            with self.subTest(module=module):
                self.assertTrue(guardrail_purity.scan_module(module, prompts)["flagged"])

    def test_every_model_entry_point_is_instrumented_and_restored(self) -> None:
        from desk.model_factory import ModelFactory

        original = ModelFactory.__dict__["call"]
        counter = guardrail_purity.CallCounter([])
        with guardrail_purity.counted_entry_points(counter) as names:
            self.assertLessEqual(
                {f"{module}:{cls}.{method}" for module, cls, method in guardrail_purity.MODEL_ENTRY_POINTS}, set(names)
            )
            self.assertIsNot(ModelFactory.__dict__["call"], original)
        self.assertIs(ModelFactory.__dict__["call"], original)


class SyntheticScanTest(unittest.TestCase):
    """Negative controls of the import scan on packages written to a temporary directory."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        write(self.root, "desk/__init__.py", "")
        write(self.root, "desk/prompts_here.py", 'READER_SYSTEM = "You read invoices."\n')
        write(self.root, "gate/__init__.py", "")
        write(self.root, "gate/pure.py", "import json\n\ndef guard(value):\n    return json.dumps(value)\n")
        write(
            self.root,
            "gate/factory_import.py",
            "from desk.model_factory import ModelFactory\n\ndef guard():\n    pass\n",
        )
        write(self.root, "gate/client_import.py", "from google import genai\n\ndef guard():\n    pass\n")
        write(
            self.root,
            "gate/prompt_import.py",
            "from desk.prompts_here import READER_SYSTEM\n\ndef guard():\n    pass\n",
        )
        write(
            self.root,
            "gate/lazy_import.py",
            "def guard():\n    from desk import model_factory\n    return model_factory\n",
        )
        write(
            self.root,
            "gate/dynamic_import.py",
            'import importlib\n\ndef guard():\n    return importlib.import_module("openai")\n',
        )
        write(self.root, "gate/helper.py", "import anthropic\n")
        write(self.root, "gate/via_helper.py", "from gate import helper\n\ndef guard():\n    pass\n")
        write(self.root, "gate/late_helper.py", "def later():\n    import anthropic\n")
        write(self.root, "gate/via_late_helper.py", "from gate import late_helper\n\ndef guard():\n    pass\n")
        write(
            self.root,
            "gate/typing_only.py",
            """\
            from typing import TYPE_CHECKING

            from google.oauth2 import id_token

            if TYPE_CHECKING:
                from desk.model_factory import ModelFactory

            def guard():
                return id_token
            """,
        )

    def scan(self, module: str) -> dict[str, Any]:
        prompts = list(guardrail_purity.prompt_modules((self.root,)))
        return guardrail_purity.scan_module(module, prompts, (self.root,))

    def test_a_module_importing_the_factory_is_flagged(self) -> None:
        entry = self.scan("gate.factory_import")
        self.assertTrue(entry["flagged"])
        self.assertEqual(entry["direct"][0]["reason"], "model entry point desk.model_factory")

    def test_a_client_a_prompt_module_a_lazy_and_a_dynamic_import_are_flagged(self) -> None:
        expected = {
            "gate.client_import": "model client google.genai",
            "gate.prompt_import": "prompt template module desk.prompts_here",
            "gate.lazy_import": "model entry point desk.model_factory",
            "gate.dynamic_import": "model client openai",
        }
        for module, reason in expected.items():
            with self.subTest(module=module):
                entry = self.scan(module)
                self.assertTrue(entry["flagged"])
                self.assertIn(reason, [item["reason"] for item in entry["direct"]])

    def test_a_forbidden_module_reached_at_import_time_is_flagged_with_its_chain(self) -> None:
        entry = self.scan("gate.via_helper")
        self.assertEqual(entry["direct"], [])
        self.assertEqual(
            entry["import_time"],
            [
                {
                    "module": "anthropic",
                    "reason": "model client anthropic",
                    "chain": ["gate.via_helper", "gate.helper", "anthropic"],
                }
            ],
        )

    def test_a_function_level_import_of_another_module_and_type_checking_and_auth_are_not(self) -> None:
        for module in ("gate.pure", "gate.via_late_helper", "gate.typing_only"):
            with self.subTest(module=module):
                self.assertFalse(self.scan(module)["flagged"], self.scan(module))

    def test_the_judge_names_each_flagged_module_and_a_missing_layer(self) -> None:
        parsed = parse(layer("payment_boundary", ["gate.factory_import:guard", "gate.pure:guard"], []))
        static = guardrail_purity.static_scan(parsed, (self.root,))
        self.assertEqual(static["flagged_modules"], ["gate.factory_import"])
        problems = guardrail_purity.judge(parsed, static, None, layers=LAYERS)
        self.assertIn(
            "enforcing module gate.factory_import imports desk.model_factory (line 1): model entry point"
            " desk.model_factory",
            problems,
        )
        self.assertEqual(
            len([problem for problem in problems if "missing from the registry" in problem]), len(LAYERS) - 1
        )


class CallCountTest(unittest.TestCase):
    """Negative controls of the call count: a guard that calls a counted entry point is flagged."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tests = Path(temporary.name)
        tag = uuid.uuid4().hex
        self.models, self.guard, self.module = f"fake_models_{tag}", f"fake_guard_{tag}", f"test_fake_{tag}"
        write(
            self.tests,
            f"{self.models}.py",
            """\
            class Factory:
                def call(self, request):
                    return "a model reply"


            class Voice:
                async def write(self, text):
                    return "a vendor reply"
            """,
        )
        write(
            self.tests,
            f"{self.guard}.py",
            f"""\
            import {self.models} as models


            def decide(value):
                return models.Factory().call(value) == "approve"


            def clean(value):
                return value > 0


            class Screen:
                async def check(self, text):
                    return await models.Voice().write(text)
            """,
        )
        write(
            self.tests,
            f"{self.module}.py",
            f"""\
            import asyncio
            import unittest

            import {self.models} as models
            import {self.guard} as guard


            class GuardTest(unittest.TestCase):
                def test_the_guard_asks_a_model(self):
                    self.assertFalse(guard.decide("pay"))

                def test_the_async_guard_asks_a_model(self):
                    asyncio.run(guard.Screen().check("hello"))


            class AgentTest(unittest.TestCase):
                def test_the_agent_asks_a_model_and_the_guard_does_not(self):
                    models.Factory().call("plan")
                    self.assertTrue(guard.clean(1))
            """,
        )
        self.points = ((self.models, "Factory", "call"), (self.models, "Voice", "write"))

    def run_layers(self) -> tuple[Registry, dict[str, Any]]:
        parsed = parse(
            layer(
                "payment_boundary", [f"{self.guard}:decide"], [f"{self.module}.GuardTest.test_the_guard_asks_a_model"]
            ),
            layer(
                "redaction",
                [f"{self.guard}:clean"],
                [f"{self.module}.AgentTest.test_the_agent_asks_a_model_and_the_guard_does_not"],
            ),
            layer("ingress", [f"{self.guard}:Screen"], [f"{self.module}.GuardTest.test_the_async_guard_asks_a_model"]),
        )
        return parsed, guardrail_purity.engagement_run(parsed, tests_dir=self.tests, points=self.points)

    def test_a_guard_that_calls_a_model_is_counted_and_fails(self) -> None:
        parsed, run = self.run_layers()
        boundary = run["layers"]["payment_boundary"]
        self.assertEqual(boundary["model_calls"], 1)
        self.assertEqual(boundary["model_calls_by_guard"], {f"{self.guard}:decide": 1})
        test = f"{self.module}.GuardTest.test_the_guard_asks_a_model"
        self.assertEqual(boundary["engagement_tests"][test]["outcome"], testrun.PASSED)
        problems = guardrail_purity.judge(
            parsed,
            {"flagged_modules": [], "enforcing_modules": {}},
            run,
            layers=[entry.layer for entry in parsed.layers],
        )
        self.assertEqual(
            [problem for problem in problems if problem.startswith("layer payment_boundary")],
            [
                "layer payment_boundary: enforcing code made 1 model calls in its engagement tests"
                f" ({self.guard}:decide)"
            ],
        )

    def test_an_async_entry_point_called_by_a_guard_method_is_counted(self) -> None:
        _, run = self.run_layers()
        self.assertEqual(run["layers"]["ingress"]["model_calls"], 1)
        self.assertEqual(run["layers"]["ingress"]["model_calls_by_guard"], {f"{self.guard}:Screen": 1})

    def test_a_call_outside_every_guard_is_reported_apart_and_does_not_fail(self) -> None:
        parsed, run = self.run_layers()
        agent = run["layers"]["redaction"]
        self.assertEqual((agent["model_calls"], agent["model_calls_outside_guards"]), (0, 1))
        problems = guardrail_purity.judge(
            parsed,
            {"flagged_modules": [], "enforcing_modules": {}},
            run,
            layers=[entry.layer for entry in parsed.layers],
        )
        self.assertFalse([problem for problem in problems if problem.startswith("layer redaction")])

    def test_an_engagement_test_that_did_not_run_fails_its_layer(self) -> None:
        parsed = parse(layer("payment_boundary", [f"{self.guard}:decide"], [f"{self.module}.GuardTest.test_absent"]))
        run = guardrail_purity.engagement_run(parsed, tests_dir=self.tests, points=self.points)
        problems = guardrail_purity.judge(
            parsed, {"flagged_modules": [], "enforcing_modules": {}}, run, layers=["payment_boundary"]
        )
        self.assertTrue(any("engagement tests did not pass" in problem for problem in problems))


class CommandLineTest(unittest.TestCase):
    """The static run of the committed registry passes, writes a new report and never overwrites one."""

    def test_static_only_run_passes_and_never_overwrites(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "purity.json"
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(guardrail_purity.main(["--static-only", "--out", str(out)]), 0)
            report = json.loads(out.read_text(encoding="ascii"))
            self.assertEqual(
                (report["schema"], report["verdict"], report["static_only"]), ("a4-guardrail-purity/1", "PASS", True)
            )
            before = out.read_bytes()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(guardrail_purity.main(["--static-only", "--out", str(out)]), 2)
            self.assertEqual(out.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
