"""Tests of scripts/gate42_double_script.py: the script of the model double for T-GATE-42's Compose runner.

The module imports only the standard library. The builder's checks of its output path, and the scan that no module
under src/ or evals/ imports it, run on a bare interpreter. The body itself reaches src/ through deploy/ (the model
reader's facts and the clause reader's pool), so the class that builds it imports app_path first and is skipped,
with the reason, where the application's packages are missing. Nothing reads a database, runs Docker or calls a
model; the scan never reads a sealed path.

Checks: T-GATE-42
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

import gate42_double_script as builder  # noqa: E402

from deploy import drills  # noqa: E402

NAME = "gate42_double_script"


def python_files(top: Path) -> list[Path]:
    """The .py files under a folder, without descending into any sealed path or cache."""
    found = []
    for directory, folders, files in os.walk(top):
        folders[:] = [name for name in folders if not name.startswith("sealed") and name != "__pycache__"]
        found += [Path(directory) / name for name in files if name.endswith(".py") and not name.startswith("sealed")]
    return found


def imported_names(path: Path) -> set[str]:
    """The modules a file imports: import statements, and import_module or __import__ calls on a literal name. A
    string that only names the builder (the runner prints the builder's command) is not an import."""
    names: set[str] = set()
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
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
        inside = ASSIGNMENT_ROOT / "build" / "gate42-double-script-test.json"
        with redirect_stderr(io.StringIO()):
            status = builder.main(["--out", str(inside)])
        self.assertEqual(status, 2)
        self.assertFalse(inside.exists())


class ImportBoundaryTests(unittest.TestCase):
    def test_nothing_under_src_or_evals_imports_the_builder(self) -> None:
        for top in ("src", "evals"):
            for path in python_files(ASSIGNMENT_ROOT / top):
                with self.subTest(path=path.relative_to(ASSIGNMENT_ROOT).as_posix()):
                    self.assertFalse(any(NAME in name for name in imported_names(path)))

    def test_the_runner_imports_no_src_module(self) -> None:
        packages = {path.name for path in (ASSIGNMENT_ROOT / "src").iterdir() if path.is_dir()}
        runner = ASSIGNMENT_ROOT / "evals" / "release" / "gate42_compose.py"
        roots = {name.split(".")[0] for name in imported_names(runner)}
        self.assertEqual(roots & packages, set())
        self.assertNotIn("m6_seam", runner.read_text(encoding="utf-8"))

    def test_the_runner_names_the_builder_only_in_its_command(self) -> None:
        from evals.release import gate42_compose

        command = gate42_compose.double_script_command(Path(tempfile.gettempdir()))
        self.assertTrue(command.startswith(f"uv run --no-sync python scripts/{NAME}.py --out "))
        self.assertEqual(gate42_compose.DOUBLE_SCRIPT_COMMAND.split(" --out")[0], builder.COMMAND.split(" --out")[0])

    def test_the_builder_imports_only_the_standard_library_at_its_top(self) -> None:
        tree = ast.parse((SCRIPTS / f"{NAME}.py").read_text(encoding="utf-8"))
        top = {
            alias.name.split(".")[0]
            for node in tree.body
            if isinstance(node, ast.Import | ast.ImportFrom)
            for alias in (node.names if isinstance(node, ast.Import) else [ast.alias(node.module or "")])
        }
        self.assertLessEqual(top, set(sys.stdlib_module_names) | {"__future__"})

    def test_the_inflight_tasks_are_development_tasks(self) -> None:
        tasks = set(builder.task_ids())
        self.assertEqual(len(tasks), 120)
        self.assertLessEqual(set(builder.inflight_tasks()), tasks)
        self.assertEqual(builder.inflight_tasks()[0], drills.INDIVIDUAL_HINTS[0])


class BodyTests(unittest.TestCase):
    body: dict[str, Any]

    @classmethod
    def setUpClass(cls) -> None:
        import app_path  # noqa: F401  (skips the class on a bare interpreter, with the reason)

        cls.body = builder.build_body()

    def test_every_development_task_has_a_keyed_reply(self) -> None:
        tasks = builder.task_ids()
        self.assertEqual(builder.missing_tasks(self.body, tasks), [])
        self.assertEqual(len(self.body["keyed_replies"]), len(tasks))
        self.assertTrue(all(entry["kind"] == "intake_reader" for entry in self.body["keyed_replies"]))
        self.assertEqual(builder.missing_tasks(self.body, builder.inflight_tasks()), [])

    def test_the_body_is_the_base_script_of_m9(self) -> None:
        self.assertEqual(set(self.body), {"reviser_preferences", "clause_pool", "keyed_replies"})
        self.assertEqual(
            self.body["reviser_preferences"],
            ["vendor_dispute_unit_conversion", "vendor_dispute_shipment_quantity", "accept_observed"],
        )
        self.assertTrue(self.body["clause_pool"])
        sections = {row["id"] for row in builder.section_rows()}
        for entry in self.body["clause_pool"]:
            self.assertEqual(set(entry), {"item_prices", "payment_terms"})
            cited = {item["section_id"] for item in [*entry["item_prices"], *entry["payment_terms"]]}
            self.assertLessEqual(cited, sections)
        self.assertTrue(any(entry["payment_terms"] for entry in self.body["clause_pool"]))

    def test_main_writes_the_body_to_a_new_file(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "script.json"
            with redirect_stdout(io.StringIO()) as stdout:
                status = builder.main(["--out", str(out)])
            data = out.read_bytes()
        self.assertEqual(status, 0)
        self.assertTrue(data.isascii())
        self.assertEqual(json.loads(data), json.loads(json.dumps(self.body)))
        self.assertIn("in-flight tasks not covered: none", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
