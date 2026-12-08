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

from deploy import model_double  # noqa: E402
from evals.release import demo_content as dc  # noqa: E402

NAME = "demo_double_script"
VENDOR, OTHER = "vendor-1", "vendor-2"
DOCUMENTS = {
    "agreement-1": {"vendor_id": VENDOR, "label": "Master Agreement", "document_number": "AGR-1"},
    "amendment-1": {"vendor_id": VENDOR, "label": "Amendment 1", "document_number": "DOC-1"},
    "agreement-2": {"vendor_id": OTHER, "label": "Master Agreement", "document_number": "AGR-2"},
    "schedule-2": {"vendor_id": OTHER, "label": "Schedule C rev 1", "document_number": "DOC-2"},
}
SECTIONS = [
    {
        "section_id": "s-agreement-1",
        "document_id": "agreement-1",
        "section_number": "4.2",
        "body": "Schedule C refers to item 1111111, Pipe nipple 3/4 in (Supplier part number X-1), as line C-1."
        " Schedule C refers to item 2222222, Ball valve, 2 in (Supplier part number X-2), as line C-2.",
    },
    {
        "section_id": "s-amendment-1",
        "document_id": "amendment-1",
        "section_number": "2",
        "body": "With effect from 1 May 2025, every line of Schedule C is replaced:\nLine C-1: USD 1,199.44 per EA\n"
        "Line C-2: USD 1.49 per EA\nLine C-3: USD 9.99 per EA",
    },
    {
        "section_id": "s-agreement-2",
        "document_id": "agreement-2",
        "section_number": "4.2",
        "body": "Schedule C refers to item 3333333, Gloves (X-3), as line C-1. Schedule C refers to item 4444444,"
        " Gloves (X-4), as line C-1.",
    },
    {
        "section_id": "s-schedule-2",
        "document_id": "schedule-2",
        "section_number": "1",
        "body": "Line C-1: USD 2.00 per M",
    },
]


def chooser_text(invoice_date: str, covered: str, sections: list[tuple[str, str, str, str, str]]) -> str:
    """A chooser request in the shape of desk.retrieval.chooser.chooser_user_text (head, then evidence blocks)."""
    head = "\n".join(
        [
            f"Invoice date: {invoice_date}",
            "Rounds used: 2 of 5",
            "Evidence needs (computed by code):",
            f"- N1: the unit price in force on {invoice_date} of item(s) 8429377",
            "Verified citations:",
            covered,
            "Gap list (needs without a verified citation):",
            "- N1: no citation proposed yet",
            "Pointers found by code in the sections read:",
            "- none",
            "Last action: open_section P2",
            f"The {len(sections)} sections read so far follow, each marked as untrusted evidence.",
        ]
    )
    blocks = [
        f'<untrusted_evidence handle="{handle}" document="{label}" document_kind="amendment"'
        f' document_number="{number}" section="{section}" heading="h">\n{body}\n</untrusted_evidence>'
        for handle, label, number, section, body in sections
    ]
    return head + "\n\n" + "\n\n".join(blocks)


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


class LineReferencePoolTests(unittest.TestCase):
    def test_a_line_reference_is_priced_for_the_item_the_vendors_agreement_assigns(self) -> None:
        pool = builder.line_reference_pool(SECTIONS, DOCUMENTS)
        self.assertEqual(
            pool,
            [
                {
                    "item_prices": [
                        {
                            "item_number": "1111111",
                            "section_id": "s-amendment-1",
                            "unit": "EA",
                            "unit_price_cents": 119944,
                        },
                        {
                            "item_number": "2222222",
                            "section_id": "s-amendment-1",
                            "unit": "EA",
                            "unit_price_cents": 149,
                        },
                    ],
                    "payment_terms": [],
                }
            ],
        )

    def test_an_unassigned_or_doubly_assigned_reference_is_left_out(self) -> None:
        assigned = builder.assigned_lines(SECTIONS, DOCUMENTS)
        self.assertEqual(assigned, {(VENDOR, "C-1"): "1111111", (VENDOR, "C-2"): "2222222"})
        self.assertNotIn((OTHER, "C-1"), assigned)

    def test_the_demo_world_prices_demo_2s_amended_line(self) -> None:
        sections, documents = builder.world_tables()
        prices = [price for entry in builder.line_reference_pool(sections, documents) for price in entry["item_prices"]]
        self.assertIn(
            {
                "item_number": "8429377",
                "section_id": "2061a96c-83da-5d05-830c-cc12543133d8",
                "unit": "EA",
                "unit_price_cents": 149,
            },
            prices,
        )
        ids = {str(row["section_id"]) for row in sections}
        self.assertTrue(all(price["section_id"] in ids for price in prices))


class ChooserReplyTests(unittest.TestCase):
    def test_the_governing_line_is_the_row_of_the_item_or_its_assigned_line(self) -> None:
        assigned = builder.assigned_lines(SECTIONS, DOCUMENTS)
        self.assertEqual(
            builder.governing_line(SECTIONS[1], ["2222222"], assigned, VENDOR), "Line C-2: USD 1.49 per EA"
        )
        row = {"body": "Row 1: The unit price of item 5555555, A, is USD 1.00.\nRow 2: Item 6666666, B, is USD 2.00."}
        self.assertEqual(builder.governing_line(row, ["6666666"], {}, VENDOR), "Row 2: Item 6666666, B, is USD 2.00.")
        self.assertIsNone(builder.governing_line(row, ["7777777"], assigned, VENDOR))

    def test_each_demo_task_cites_the_line_of_its_gold_clause_and_stops(self) -> None:
        tasks = builder.task_ids()
        entries = builder.chooser_replies(tasks)
        self.assertEqual(len(entries), 3)
        sections, documents = builder.world_tables()
        spans = {}
        for task, entry in zip(tasks, entries, strict=True):
            gold = json.loads((ASSIGNMENT_ROOT / builder.GOLD_DIR / f"{task}.json").read_text(encoding="utf-8"))
            clause = gold["evidence_needs"][0]["clause"]
            document = documents[clause["document_id"]]
            section = next(
                row
                for row in sections
                if row["document_id"] == clause["document_id"] and row["section_number"] == clause["section_number"]
            )
            self.assertEqual(entry["kind"], "retrieval_chooser")
            self.assertEqual(
                entry["contains"],
                [
                    f"Invoice date: {gold['invoice']['invoice_date']}\n",
                    "Verified citations:\n- none yet",
                    f'document_number="{document["document_number"]}" section="{clause["section_number"]}"',
                ],
            )
            reply = entry["reply"]
            self.assertEqual(reply["action"]["kind"], "stop_retrieval")
            [citation] = reply["citations"]
            self.assertEqual(citation["need"], "N1")
            self.assertEqual(
                citation["section"], {"$handle": {"document": document["label"], "section": clause["section_number"]}}
            )
            self.assertIn(citation["span"], section["body"].split("\n"))
            spans[task] = citation["span"]
        self.assertEqual(spans["demo-2"], "Line C-2: USD 1.49 per EA")
        self.assertIn("item 1441629,", spans["demo-3"])
        self.assertIn("item 4248792,", spans["demo-1"])
        self.assertEqual(len({entry["contains"][0] for entry in entries}), 3)

    def test_the_double_answers_only_the_first_round_that_read_the_gold_section(self) -> None:
        [entry] = [item for item in builder.chooser_replies(builder.task_ids()) if "2025-12-14" in item["contains"][0]]
        amendment = ("S3", "Amendment 1", "DOC-6455012", "2", "Line C-2: USD 1.49 per EA")
        agreement = ("S1", "Master Agreement", "AGR-611425", "4.2", "Each Product is invoiced at the unit price.")
        first = chooser_text("2025-12-14", "- none yet", [agreement, amendment])
        reply = model_double.keyed_reply([entry], "retrieval_chooser", first)
        self.assertIsNotNone(reply)
        resolved = model_double.resolve_handles(reply, model_double.read_sections(first))
        self.assertEqual(resolved["citations"], [{"need": "N1", "section": "S3", "span": "Line C-2: USD 1.49 per EA"}])
        for text in (
            chooser_text("2025-12-14", "- none yet", [agreement]),
            chooser_text("2025-12-14", "- N1: S3 (section 2)", [agreement, amendment]),
            chooser_text("2026-01-05", "- none yet", [agreement, amendment]),
        ):
            self.assertIsNone(model_double.keyed_reply([entry], "retrieval_chooser", text))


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
        self.assertEqual(len(self.body["keyed_replies"]), 6)
        kinds = [entry["kind"] for entry in self.body["keyed_replies"]]
        self.assertEqual(kinds, ["intake_reader"] * 3 + ["retrieval_chooser"] * 3)
        for entry in self.body["keyed_replies"]:
            self.assertTrue(entry["reply"])
        dates = {task: str(builder.gold_invoice(task)["invoice_date"]) for task in tasks}
        self.assertEqual(builder.chosen_tasks(self.body, tasks, dates), tasks)

    def test_the_body_holds_the_reviser_preference_and_a_pool_of_the_demo_sections(self) -> None:
        self.assertEqual(set(self.body), {"reviser_preferences", "clause_pool", "keyed_replies"})
        self.assertEqual(self.body["reviser_preferences"][0], "vendor_dispute_unit_conversion")
        sections = {row["id"] for row in builder.section_rows()}
        self.assertTrue(self.body["clause_pool"])
        sections_, documents = builder.world_tables()
        self.assertEqual(
            self.body["clause_pool"][-len(builder.line_reference_pool(sections_, documents)) :],
            builder.line_reference_pool(sections_, documents),
        )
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
