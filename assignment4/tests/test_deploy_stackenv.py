"""The project name and host ports of a local Compose stack come from the environment (deploy/stackenv.py, ADR 0081).

Standard library only.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ASSIGNMENT_ROOT))

from deploy import stackenv  # noqa: E402

COMPOSE = ASSIGNMENT_ROOT / "deploy" / "compose" / "compose.yaml"
EVAL = ASSIGNMENT_ROOT / "deploy" / "compose" / "compose.eval.yaml"


class StackEnvironmentTest(unittest.TestCase):
    def test_the_defaults_are_the_m3_values(self) -> None:
        self.assertEqual(stackenv.project({}), "csci599-a4")
        self.assertEqual(stackenv.desk_url({}), "http://127.0.0.1:8080")
        self.assertEqual(stackenv.gate_url({}), "http://127.0.0.1:8081")
        self.assertEqual(stackenv.counterparty_url({}), "http://127.0.0.1:8082")
        self.assertEqual(stackenv.eval_db_port({}), 55434)
        self.assertEqual(stackenv.container({}, "desk"), "csci599-a4-desk-1")

    def test_a_stack_beside_another_names_its_own_project_and_ports(self) -> None:
        env = {
            "A4_COMPOSE_PROJECT": "csci599-a4-m6",
            "A4_DESK_HOST_PORT": "18680",
            "A4_GATE_HOST_PORT": "18681",
            "A4_COUNTERPARTY_HOST_PORT": "18682",
            "A4_EVAL_DB_HOST_PORT": "55446",
        }
        self.assertEqual(stackenv.project(env), "csci599-a4-m6")
        self.assertEqual(stackenv.desk_url(env), "http://127.0.0.1:18680")
        self.assertEqual(stackenv.gate_url(env), "http://127.0.0.1:18681")
        self.assertEqual(stackenv.counterparty_url(env), "http://127.0.0.1:18682")
        self.assertEqual(stackenv.eval_db_port(env), 55446)
        self.assertEqual(stackenv.container(env, "tick"), "csci599-a4-m6-tick-1")

    def test_a_malformed_value_is_refused_never_replaced_by_the_default(self) -> None:
        for env in (
            {"A4_COMPOSE_PROJECT": "Upper Case"},
            {"A4_COMPOSE_PROJECT": "-leading-dash"},
        ):
            with self.subTest(env=env), self.assertRaises(stackenv.StackSettingError):
                stackenv.project(env)
        for value in ("80", "70000", "8o80", "-1"):
            with self.subTest(value=value), self.assertRaises(stackenv.StackSettingError):
                stackenv.desk_url({"A4_DESK_HOST_PORT": value})

    def test_the_compose_files_read_the_port_variables_with_the_m3_defaults(self) -> None:
        compose = COMPOSE.read_text(encoding="utf-8")
        for variable, default in (
            ("A4_DESK_HOST_PORT", 8080),
            ("A4_GATE_HOST_PORT", 8081),
            ("A4_COUNTERPARTY_HOST_PORT", 8082),
        ):
            self.assertIn(f'"127.0.0.1:${{{variable}:-{default}}}:8080"', compose)
        self.assertIn('"127.0.0.1:${A4_EVAL_DB_HOST_PORT:-55434}:5432"', EVAL.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
