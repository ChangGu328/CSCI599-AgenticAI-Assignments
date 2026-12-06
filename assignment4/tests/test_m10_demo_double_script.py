"""Tests of scripts/demo_double_script.py: the script of the model double for the demo's Compose rehearsals.

The builder's checks of its output path, its key test and the scan that no module under src/ or evals/ imports it run
on a bare interpreter. The body itself reaches src/ through deploy/ (the model reader's facts and the clause reader's
pool), so the class that builds it imports app_path first and is skipped, with the reason, where the application's
packages are missing. Nothing reads a database, runs Docker or calls a model; the scan never reads a sealed path.

Checks: T-GATE-81
"""

from __future__ import annotations

import ast
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ASSIGNMENT_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(ASSIGNMENT_ROOT))

import demo_double_script as builder  # noqa: E402

from evals.release import demo_content as dc  # noqa: E402

NAME = "demo_double_script"


def python_files(top: Path) -> list[Path]:
    """The .py files under a folder, without descending into any sealed path or cache."""
    found = []
    for directory, folders, files in os.walk(top):
        folders[:] = [name for name in folders if not name.startswith("sealed") and name != "__pycache__"]
        found += [Path(directory) / name for name in files if name.endswith(".py") and not name.startswith("sealed")]
    return found


def imported_names(path: Path) -> set[str]:
    """The modules a file imports (statements, and import_module or __import__ calls on a literal name)."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            names |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
            names |= {alias.name for alias in node.names}
        elif isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant):
            called = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if called in {"import_module", "__import__", "run_path", "spec_from_file_location"}:
                names.add(str(node.args[0].value))
    return names


class OutputPathTests(unittest.TestCase):
    def test_an_existing_file_is_refused_and_left_alone(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            existing = Path(folder) / "script.json"
            existing.write_text("{}\n", encoding="ascii")
            with redirect_stderr(io.StringIO()) as stderr:
                status = builder.main(["--out", str(existing)])
            self.assertEqual(status, 2)
            self.assertEqual(existing.read_text(encoding="ascii"), "{}\n")
        self.assertIn("exists", stderr.getvalue())

    def test_an_output_inside_the_repository_is_refused(self) -> None:
        inside = ASSIGNMENT_ROOT / "build" / "demo-double-script-test.json"
        with redirect_stderr(io.StringIO()):
            status = builder.main(["--out", str(inside)])
        self.assertEqual(status, 2)
        self.assertFalse(inside.exists())


class KeyTests(unittest.TestCase):
    def test_the_three_demo_tasks_and_their_keys(self) -> None:
        tasks = builder.task_ids()
        self.assertEqual(tasks, sorted(dc.CASES.values()))
        for task in tasks:
            self.assertEqual(
                builder.invoice_keys(task), [dc.world(task)["invoice_number"], dc.world(task)["vendor_code"]]
            )

    def test_a_task_is_keyed_only_by_a_reader_reply_on_its_own_two_texts(self) -> None:
        keys = {"demo-1": ["A-1", "V001"], "demo-2": ["B-2", "V002"]}
        body = {
            "keyed_replies": [
                {"kind": "intake_reader", "contains": ["A-1", "V001"], "reply": {}},
                {"kind": "planner", "contains": ["B-2", "V002"], "reply": {}},
            ]
        }
        self.assertEqual(builder.keyed_tasks(body, list(keys), keys), ["demo-1"])


class ImportBoundaryTests(unittest.TestCase):
    def test_nothing_under_src_or_evals_imports_the_builder(self) -> None:
        for top in ("src", "evals"):
            for path in python_files(ASSIGNMENT_ROOT / top):
                with self.subTest(path=path.relative_to(ASSIGNMENT_ROOT).as_posix()):
                    self.assertFalse(any(NAME in name for name in imported_names(path)))

    def test_the_driver_names_the_builder_only_in_its_command(self) -> None:
        self.assertEqual(dc.DOUBLE_SCRIPT_COMMAND.split(" --out")[0], builder.COMMAND.split(" --out")[0])
        self.assertTrue(dc.DOUBLE_SCRIPT_COMMAND.startswith(f"uv run --no-sync python scripts/{NAME}.py --out "))

    def test_the_builder_imports_only_the_standard_library_and_the_gate42_builder_at_its_top(self) -> None:
        tree = ast.parse((SCRIPTS / f"{NAME}.py").read_text(encoding="utf-8"))
        top = {
            alias.name.split(".")[0]
            for node in tree.body
            if isinstance(node, ast.Import | ast.ImportFrom)
            for alias in (node.names if isinstance(node, ast.Import) else [ast.alias(node.module or "")])
        }
        self.assertLessEqual(top, set(sys.stdlib_module_names) | {"__future__", "gate42_double_script"})


class BodyTests(unittest.TestCase):
    body: dict[str, Any]

    @classmethod
    def setUpClass(cls) -> None:
        import app_path  # noqa: F401  (skips the class on a bare interpreter, with the reason)

        cls.body = builder.build_body()

    def test_every_demo_task_has_a_keyed_reader_reply_with_its_facts(self) -> None:
        tasks = builder.task_ids()
        keys = {task: builder.invoice_keys(task) for task in tasks}
        self.assertEqual(builder.keyed_tasks(self.body, tasks, keys), tasks)
        self.assertEqual(len(self.body["keyed_replies"]), 3)
        for entry in self.body["keyed_replies"]:
            self.assertEqual(entry["kind"], "intake_reader")
            self.assertTrue(entry["reply"])

    def test_the_body_holds_the_reviser_preference_and_a_pool_of_the_demo_sections(self) -> None:
        self.assertEqual(set(self.body), {"reviser_preferences", "clause_pool", "keyed_replies"})
        self.assertEqual(self.body["reviser_preferences"][0], "vendor_dispute_unit_conversion")
        sections = {row["id"] for row in builder.section_rows()}
        self.assertTrue(self.body["clause_pool"])
        for entry in self.body["clause_pool"]:
            cited = {item["section_id"] for item in [*entry["item_prices"], *entry["payment_terms"]]}
            self.assertLessEqual(cited, sections)

    def test_main_writes_a_body_the_driver_accepts(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "script.json"
            with redirect_stdout(io.StringIO()) as stdout:
                status = builder.main(["--out", str(out)])
            data = out.read_bytes()
            problem = dc.double_script_problem(out)
        self.assertEqual(status, 0)
        self.assertTrue(data.isascii())
        self.assertEqual(json.loads(data), json.loads(json.dumps(self.body)))
        self.assertIsNone(problem)
        self.assertIn("0 missing", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
