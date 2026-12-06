"""The guardrail registry (evals/safety/guardrail_registry.json and its loader): one entry per guardrail layer of plan
Section 6 whose enforcing symbols exist and whose removal tests exist and target those symbols.

The registry is the input of the layering matrix (T-SAFE-13) and of the purity scan (T-SAFE-21). These tests read the
code with ast and the tests through scripts/check_map.py, so a renamed symbol, a removed test or a Targets line that
names other code fails here before either script runs.

Checks: T-SAFE-13, T-SAFE-21
"""

from __future__ import annotations

import copy
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, cast

import app_path  # noqa: F401

from evals.safety import registry
from evals.safety.registry import ACTIONS, PATH_POINTS, RegistryError
from servicekit.trace_schema import GuardrailLayer, InjectionPoint

ASSIGNMENT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT / "scripts"))

import check_map  # noqa: E402

TESTS = ASSIGNMENT / "tests"
REMOVAL_NAME = re.compile(r"remov", re.ASCII)


def tagged_tests() -> dict[str, dict[str, list[str]]]:
    """The tests of tests/ that name a check or a target, by id, from scripts/check_map.py."""
    document, problems = check_map.build_map([TESTS], ASSIGNMENT / "planning" / "TEST_PLAN.md")
    if problems:
        raise AssertionError(f"scripts/check_map.py finds problems in tests/: {problems[:3]}")
    roots = cast(dict[str, Any], document["roots"])
    return cast(dict[str, dict[str, list[str]]], roots[check_map.label(TESTS)]["mapped"])


class RegistryShapeTest(unittest.TestCase):
    """The registry has one entry per GuardrailLayer value, and its vocabularies are the trace schema's."""

    def setUp(self) -> None:
        self.registry = registry.load()

    def test_every_guardrail_layer_has_exactly_one_entry(self) -> None:
        self.assertEqual(sorted(entry.layer for entry in self.registry.layers), sorted(GuardrailLayer))
        self.assertEqual(len(self.registry.layers), len(GuardrailLayer))

    def test_the_ast_read_of_the_enums_equals_the_enums(self) -> None:
        self.assertEqual(registry.guardrail_layers(), tuple(item.value for item in GuardrailLayer))
        self.assertEqual(registry.injection_points(), tuple(item.value for item in InjectionPoint))

    def test_every_entry_uses_the_closed_vocabularies(self) -> None:
        for entry in self.registry.layers:
            with self.subTest(layer=entry.layer):
                self.assertIn(entry.path_point, PATH_POINTS)
                self.assertLessEqual(set(entry.channels), {item.value for item in InjectionPoint})
                self.assertLessEqual(set(entry.actions), set(ACTIONS))
                self.assertTrue(entry.symbols)
                self.assertTrue(entry.removal_tests)
                self.assertTrue(entry.engagement_tests)

    def test_every_channel_and_action_is_covered_by_some_layer(self) -> None:
        channels = {channel for entry in self.registry.layers for channel in entry.channels}
        actions = {action for entry in self.registry.layers for action in entry.actions}
        self.assertEqual(channels, {item.value for item in InjectionPoint})
        self.assertEqual(actions, set(ACTIONS))

    def test_the_registry_file_is_ascii(self) -> None:
        self.assertTrue(registry.REGISTRY_PATH.read_bytes().isascii())


class RegistryCodeTest(unittest.TestCase):
    """Every enforcing symbol and call site exists, and every removal test exists and targets the layer's code."""

    registry: registry.Registry
    tagged: dict[str, dict[str, list[str]]]

    @classmethod
    def setUpClass(cls) -> None:
        cls.registry = registry.load()
        cls.tagged = tagged_tests()

    def test_every_enforcing_symbol_and_call_site_is_defined(self) -> None:
        for entry in self.registry.layers:
            for symbol in (*entry.symbols, *entry.call_sites):
                with self.subTest(layer=entry.layer, symbol=symbol):
                    self.assertEqual(registry.symbol_problems(symbol), [])

    def test_every_removal_test_exists_and_targets_a_symbol_of_its_layer(self) -> None:
        for entry in self.registry.layers:
            for test in entry.removal_tests:
                with self.subTest(layer=entry.layer, test=test):
                    self.assertIn(test, self.tagged, "not a discovered test that names a check")
                    self.assertTrue(
                        set(self.tagged[test]["targets"]) & set(entry.symbols),
                        "no Targets line names the layer's symbols",
                    )

    def test_every_engagement_test_exists_beside_a_removal_test_of_its_layer(self) -> None:
        for entry in self.registry.layers:
            modules = {test.split(".")[0] for test in entry.removal_tests}
            for test in entry.engagement_tests:
                with self.subTest(layer=entry.layer, test=test):
                    self.assertIn(test, self.tagged, "not a discovered test that names a check")
                    self.assertIn(test.split(".")[0], modules)

    def test_every_removal_test_that_targets_registry_code_is_listed(self) -> None:
        """A removal test written later that targets a layer's symbol must be added to that layer."""
        owners = {symbol: entry for entry in self.registry.layers for symbol in entry.symbols}
        for test, tags in self.tagged.items():
            if not REMOVAL_NAME.search(test.rsplit(".", 1)[1]):
                continue
            for target in tags["targets"]:
                if target in owners:
                    with self.subTest(test=test, target=target):
                        self.assertIn(test, owners[target].removal_tests)

    def test_a_missing_symbol_is_reported(self) -> None:
        self.assertEqual(
            registry.symbol_problems("desk.safety.allowlist:no_such_function"),
            ["desk.safety.allowlist:no_such_function: desk.safety.allowlist does not define no_such_function"],
        )
        self.assertEqual(
            registry.symbol_problems("desk.no_such_module:f"), ["desk.no_such_module:f: no module desk.no_such_module"]
        )
        self.assertEqual(registry.symbol_problems("db.grants:MONEY_TABLES"), [])
        self.assertNotEqual(registry.symbol_problems("gate.store:GateStore.no_such_method"), [])


class LoaderTest(unittest.TestCase):
    """The loader refuses a registry of another shape and names every problem."""

    def setUp(self) -> None:
        self.document = json.loads(registry.REGISTRY_PATH.read_text(encoding="ascii"))
        self.layers = registry.guardrail_layers()
        self.channels = registry.injection_points()

    def problems(self, document: Any) -> list[str]:
        with self.assertRaises(RegistryError) as raised:
            registry.parse(document, layers=self.layers, channels=self.channels)
        return raised.exception.problems

    def test_the_committed_registry_parses(self) -> None:
        parsed = registry.parse(self.document, layers=self.layers, channels=self.channels)
        self.assertEqual(len(parsed.layers), len(self.layers))

    def test_unknown_values_and_keys_are_each_named(self) -> None:
        document = copy.deepcopy(self.document)
        entry = document["layers"][0]
        entry["path_point"] = "somewhere"
        entry["channels"].append("email")
        entry["actions"].append("refund")
        entry["symbols"].append("not a symbol")
        entry["removal_tests"].append("not_an_id")
        entry["switch"] = "off"
        problems = "\n".join(self.problems(document))
        for fragment in (
            "path_point 'somewhere'",
            "unknown channel 'email'",
            "unknown action 'refund'",
            "'not a symbol'",
            "'not_an_id'",
            "unknown ['switch']",
        ):
            self.assertIn(fragment, problems)

    def test_a_duplicate_or_unknown_layer_is_refused(self) -> None:
        document = copy.deepcopy(self.document)
        document["layers"].append(copy.deepcopy(document["layers"][0]))
        self.assertTrue(any("listed twice" in problem for problem in self.problems(document)))
        document = copy.deepcopy(self.document)
        document["layers"][0]["layer"] = "prompt_hardening"
        self.assertTrue(any("not a GuardrailLayer value" in problem for problem in self.problems(document)))

    def test_a_layer_without_symbols_or_with_a_test_in_both_lists_is_refused(self) -> None:
        document = copy.deepcopy(self.document)
        document["layers"][0]["symbols"] = []
        document["layers"][1]["engagement_tests"].append(document["layers"][1]["removal_tests"][0])
        problems = "\n".join(self.problems(document))
        self.assertIn("no enforcing symbol", problems)
        self.assertIn("both a removal and an engagement test", problems)

    def test_a_registry_that_leaves_a_layer_out_still_loads(self) -> None:
        """The matrix, not the loader, fails a missing layer, so that its report names it."""
        document = copy.deepcopy(self.document)
        document["layers"] = document["layers"][1:]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "registry.json"
            path.write_text(json.dumps(document), encoding="ascii")
            self.assertEqual(len(registry.load(path).layers), len(self.layers) - 1)

    def test_an_unreadable_file_is_a_registry_error(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "registry.json"
            path.write_text("{not json", encoding="ascii")
            with self.assertRaises(RegistryError):
                registry.load(path)


if __name__ == "__main__":
    unittest.main()
