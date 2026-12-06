"""The guardrail layering matrix (scripts/guardrail_matrix.py): every untrusted channel and protected action passes
two or more guardrail layers at distinct path points, each with passing removal tests.

The judge is tested on synthetic registries with negative controls (a channel covered once, two layers at one path
point, a layer missing, a skipped removal test, an action covered once), on the committed registry with every
removal test passing, and through the script's command line with JUnit XML and with tests run in process from a
temporary test directory. The real run on the committed registry, with a database, is evidence of the milestone and
is not repeated here.

Checks: T-SAFE-13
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
from evals.safety.registry import ACTIONS, Registry

ASSIGNMENT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT / "scripts"))

import guardrail_matrix  # noqa: E402

LAYERS = registry.guardrail_layers()
CHANNELS = registry.injection_points()
POINTS = list(registry.PATH_POINTS)


def entry(layer: str, point: str, channels: list[str], actions: list[str], removal: list[str]) -> dict[str, Any]:
    return {
        "layer": layer,
        "path_point": point,
        "mechanism": "a synthetic mechanism",
        "symbols": [f"synthetic.{layer}:guard"],
        "call_sites": [],
        "channels": channels,
        "actions": actions,
        "removal_tests": removal,
        "engagement_tests": [f"test_synthetic.{layer.title().replace('_', '')}Test.test_engaged"],
    }


def full_document() -> dict[str, Any]:
    """Every layer at its own path point, each covering every channel and action with one removal test."""
    return {
        "schema": registry.SCHEMA,
        "layers": [
            entry(
                layer,
                POINTS[index],
                list(CHANNELS),
                list(ACTIONS),
                [f"test_synthetic.{layer.title().replace('_', '')}Test.test_removal"],
            )
            for index, layer in enumerate(LAYERS)
        ],
    }


def parse(document: dict[str, Any]) -> Registry:
    return registry.parse(document, layers=LAYERS, channels=CHANNELS)


def all_passed(parsed: Registry) -> dict[str, testrun.Outcome]:
    return {test: {"outcome": testrun.PASSED} for test in parsed.removal_tests}


def judge(parsed: Registry, outcomes: dict[str, testrun.Outcome]) -> dict[str, Any]:
    return guardrail_matrix.judge(parsed, outcomes, layers=LAYERS, channels=CHANNELS)


class JudgeTest(unittest.TestCase):
    """The verdict rule on synthetic registries."""

    def test_two_layers_at_distinct_points_with_passing_removal_tests_pass(self) -> None:
        document = full_document()
        for item in document["layers"][2:]:
            item["channels"], item["actions"] = [], []
        result = judge(parse(document), all_passed(parse(document)))
        self.assertEqual(result["verdict"], "PASS", result["problems"])
        self.assertEqual(result["channels"]["vendor_reply"]["distinct_path_points"], sorted(POINTS[:2]))
        self.assertEqual(result["matrix"]["channel_by_layer"]["memory"][LAYERS[0]], guardrail_matrix.COUNTED)
        self.assertEqual(result["matrix"]["action_by_layer"]["payment"][LAYERS[5]], guardrail_matrix.NOT_COVERED)

    def test_a_channel_covered_by_one_layer_fails(self) -> None:
        document = full_document()
        for item in document["layers"][1:]:
            item["channels"] = [channel for channel in item["channels"] if channel != "agent_card"]
        result = judge(parse(document), all_passed(parse(document)))
        self.assertEqual(result["verdict"], "FAIL")
        self.assertFalse(result["channels"]["agent_card"]["passes"])
        self.assertTrue(result["channels"]["memory"]["passes"])
        self.assertEqual(
            [problem for problem in result["problems"] if "agent_card" in problem],
            [f"channel agent_card has counting layers at 1 distinct path points ({LAYERS[0]}); 2 are needed"],
        )

    def test_two_layers_at_one_path_point_count_once(self) -> None:
        document = full_document()
        for item in document["layers"][2:]:
            item["channels"], item["actions"] = [], []
        document["layers"][1]["path_point"] = document["layers"][0]["path_point"]
        result = judge(parse(document), all_passed(parse(document)))
        self.assertEqual(result["verdict"], "FAIL")
        self.assertEqual(result["channels"]["clerk_instruction_box"]["counting_layers"], list(LAYERS[:2]))
        self.assertEqual(len(result["channels"]["clerk_instruction_box"]["distinct_path_points"]), 1)

    def test_an_action_covered_by_one_layer_fails(self) -> None:
        document = full_document()
        for item in document["layers"][1:]:
            item["actions"] = [action for action in item["actions"] if action != "bank_change"]
        result = judge(parse(document), all_passed(parse(document)))
        self.assertEqual(result["verdict"], "FAIL")
        self.assertFalse(result["actions"]["bank_change"]["passes"])
        self.assertTrue(any(problem.startswith("action bank_change") for problem in result["problems"]))

    def test_a_layer_missing_from_the_registry_fails_however_well_the_rest_covers(self) -> None:
        document = full_document()
        document["layers"] = [item for item in document["layers"] if item["layer"] != "outbound_filter"]
        result = judge(parse(document), all_passed(parse(document)))
        self.assertEqual(result["verdict"], "FAIL")
        self.assertEqual(result["missing_layers"], ["outbound_filter"])
        self.assertIn("layer outbound_filter is missing from the registry", result["problems"])
        self.assertTrue(all(item["passes"] for item in result["channels"].values()))

    def test_a_layer_whose_removal_test_did_not_pass_does_not_count(self) -> None:
        document = full_document()
        for item in document["layers"][2:]:
            item["channels"], item["actions"] = [], []
        parsed = parse(document)
        for outcome in ("skipped", "failed", "error", testrun.NOT_RUN):
            outcomes = all_passed(parsed)
            outcomes[parsed.layers[1].removal_tests[0]] = {"outcome": outcome}
            with self.subTest(outcome=outcome):
                result = judge(parsed, outcomes)
                self.assertEqual(result["verdict"], "FAIL")
                self.assertFalse(result["layers"][LAYERS[1]]["counts"])
                self.assertEqual(
                    result["matrix"]["channel_by_layer"]["memory"][LAYERS[1]], guardrail_matrix.NOT_COUNTED
                )
        outcomes = all_passed(parsed)
        del outcomes[parsed.layers[1].removal_tests[0]]
        self.assertEqual(judge(parsed, outcomes)["verdict"], "FAIL")

    def test_a_layer_without_removal_tests_does_not_count(self) -> None:
        document = full_document()
        document["layers"][0]["removal_tests"] = []
        result = judge(parse(document), all_passed(parse(document)))
        self.assertEqual(result["verdict"], "FAIL")
        self.assertIn(f"layer {LAYERS[0]} lists no removal test", result["problems"])


class CommittedRegistryTest(unittest.TestCase):
    """The committed registry meets the rule when its removal tests pass, and only then."""

    def setUp(self) -> None:
        self.registry = registry.load()

    def test_with_every_removal_test_passing_every_channel_and_action_has_two_path_points(self) -> None:
        result = judge(self.registry, all_passed(self.registry))
        self.assertEqual(result["verdict"], "PASS", result["problems"])
        for subject, item in (*result["channels"].items(), *result["actions"].items()):
            with self.subTest(subject=subject):
                self.assertGreaterEqual(len(item["distinct_path_points"]), 2)

    def test_with_no_removal_test_run_it_fails(self) -> None:
        result = judge(self.registry, {})
        self.assertEqual(result["verdict"], "FAIL")
        self.assertEqual(
            len([problem for problem in result["problems"] if "removal tests did not pass" in problem]), len(LAYERS)
        )


class CommandLineTest(unittest.TestCase):
    """The script reads JUnit XML or runs the tests in process, writes a new report and never overwrites one."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def write_registry(self, document: dict[str, Any]) -> Path:
        path = self.directory / "registry.json"
        path.write_text(json.dumps(document), encoding="ascii")
        return path

    def run_main(self, *arguments: str) -> tuple[int, str]:
        stderr = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr):
            code = guardrail_matrix.main(list(arguments))
        return code, stderr.getvalue()

    def junit(self, cases: list[tuple[str, str, str]]) -> Path:
        lines = ['<?xml version="1.0"?>', '<testsuites><testsuite name="tests">']
        for classname, name, outcome in cases:
            child = {"passed": "", "failed": '<failure message="x"/>', "skipped": '<skipped message="no db"/>'}[outcome]
            lines.append(f'<testcase classname="{classname}" name="{name}">{child}</testcase>')
        lines.append("</testsuite></testsuites>")
        path = self.directory / f"junit-{uuid.uuid4().hex}.xml"
        path.write_text("\n".join(lines), encoding="ascii")
        return path

    def test_junit_outcomes_decide_the_verdict_and_the_report_is_never_overwritten(self) -> None:
        document = full_document()
        path = self.write_registry(document)
        cases = []
        for item in document["layers"]:
            module, cls, name = item["removal_tests"][0].split(".")
            cases.append((f"tests.{module}.{cls}", name, "passed"))
        out = self.directory / "matrix.json"
        code, _ = self.run_main("--out", str(out), "--registry", str(path), "--junit", str(self.junit(cases)))
        self.assertEqual(code, 0)
        report = json.loads(out.read_text(encoding="ascii"))
        self.assertEqual(report["schema"], "a4-guardrail-matrix/1")
        self.assertEqual(report["verdict"], "PASS")
        self.assertEqual(report["result_source"]["kind"], "junit")
        self.assertEqual(report["removal_test_counts"], {"passed": len(LAYERS)})
        before = out.read_bytes()
        code, error = self.run_main("--out", str(out), "--registry", str(path), "--junit", str(self.junit(cases)))
        self.assertEqual(code, 2)
        self.assertIn("exists", error)
        self.assertEqual(out.read_bytes(), before)

    def test_a_skipped_removal_test_in_the_junit_file_fails(self) -> None:
        document = full_document()
        for item in document["layers"][2:]:
            item["channels"], item["actions"] = [], []
        path = self.write_registry(document)
        cases = []
        for index, item in enumerate(document["layers"]):
            module, cls, name = item["removal_tests"][0].split(".")
            cases.append((f"{module}.{cls}", name, "skipped" if index == 1 else "passed"))
        out = self.directory / "matrix.json"
        code, error = self.run_main("--out", str(out), "--registry", str(path), "--junit", str(self.junit(cases)))
        self.assertEqual(code, 1)
        self.assertIn("channel clerk_instruction_box has counting layers at 1 distinct path points", error)
        report = json.loads(out.read_text(encoding="ascii"))
        self.assertEqual(
            report["layers"][LAYERS[1]]["removal_tests"][document["layers"][1]["removal_tests"][0]]["outcome"],
            "skipped",
        )

    def test_a_registry_of_another_shape_fails_with_its_problems(self) -> None:
        document = full_document()
        document["layers"][0]["path_point"] = "nowhere"
        out = self.directory / "matrix.json"
        code, error = self.run_main(
            "--out", str(out), "--registry", str(self.write_registry(document)), "--junit", str(self.junit([]))
        )
        self.assertEqual(code, 1)
        self.assertIn("path_point 'nowhere'", error)
        self.assertEqual(json.loads(out.read_text(encoding="ascii"))["verdict"], "FAIL")

    def test_tests_run_in_process_with_their_outcomes(self) -> None:
        tests_dir = self.directory / "tests"
        tests_dir.mkdir()
        module = f"test_matrix_fixture_{uuid.uuid4().hex}"
        (tests_dir / f"{module}.py").write_text(
            textwrap.dedent(
                """\
                import unittest


                class Removal(unittest.TestCase):
                    def test_pass(self):
                        pass

                    def test_fail(self):
                        self.fail("the engagement test still passed")

                    def test_skip(self):
                        self.skipTest("no database")


                class NeedsDatabase(unittest.TestCase):
                    @classmethod
                    def setUpClass(cls):
                        raise unittest.SkipTest("the class needs a database")

                    def test_a(self):
                        pass
                """
            ),
            encoding="ascii",
        )
        skipping = f"test_matrix_skipping_{uuid.uuid4().hex}"
        (tests_dir / f"{skipping}.py").write_text(
            'import unittest\nraise unittest.SkipTest("no packages")\n', encoding="ascii"
        )
        ids = [
            f"{module}.Removal.test_pass",
            f"{module}.Removal.test_fail",
            f"{module}.Removal.test_skip",
            f"{module}.NeedsDatabase.test_a",
            f"{module}.Removal.test_absent",
            f"{skipping}.Removal.test_x",
        ]
        outcomes = testrun.run_tests(ids, tests_dir=tests_dir)
        self.assertEqual(
            {identifier: item["outcome"] for identifier, item in outcomes.items()},
            {
                ids[0]: "passed",
                ids[1]: "failed",
                ids[2]: "skipped",
                ids[3]: "skipped",
                ids[4]: outcomes[ids[4]]["outcome"],
                ids[5]: "skipped",
            },
        )
        self.assertNotEqual(outcomes[ids[4]]["outcome"], testrun.PASSED)
        self.assertEqual(outcomes[ids[3]]["detail"], "the class needs a database")

        document = full_document()
        for item in document["layers"][2:]:
            item["channels"], item["actions"] = [], []
            item["removal_tests"] = [ids[0]]
        document["layers"][0]["removal_tests"] = [ids[0]]
        document["layers"][1]["removal_tests"] = [ids[0], ids[1]]
        out = self.directory / "matrix-run.json"
        code, _ = self.run_main(
            "--out", str(out), "--registry", str(self.write_registry(document)), "--tests-dir", str(tests_dir)
        )
        self.assertEqual(code, 1)
        report = json.loads(out.read_text(encoding="ascii"))
        self.assertEqual(report["result_source"]["kind"], "in_process")
        self.assertTrue(report["layers"][LAYERS[0]]["counts"])
        self.assertFalse(report["layers"][LAYERS[1]]["counts"])
        self.assertTrue(out.read_bytes().isascii())


if __name__ == "__main__":
    unittest.main()
