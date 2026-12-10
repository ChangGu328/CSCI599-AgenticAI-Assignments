"""Tests of scripts/m11_subsets.py: the task subsets of ADR 0181 item 2 on the development world, and the refusals.

The development world (evals/worlds/dev, evals/gold/dev, evals/meta/dev) gives 19 needs-revision tasks among C05,
C09 and C10, 22 multi-hop tasks among the contract-language classes and 7 vendor-record tasks among C09 and C10. The
same sets are those of the milestones' own code (deploy.m4_checks.dev_inputs, deploy.m5_checks.multi_hop_ids,
deploy.m7_live.TASKS) and of the M4, M5 and M7 evidence. The small worlds and closing records built here are TEST
DOUBLES copied from development tasks; no test reads the sealed set or anything under build/. Standard library only.

Checks: T-EVAL-07
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import sys
import tempfile
import unittest
from collections.abc import Callable
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any, ClassVar

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
for _entry in (ASSIGNMENT_ROOT, ASSIGNMENT_ROOT / "scripts"):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))

import m11_subsets as subsets  # noqa: E402

from deploy import m4_checks, m5_checks, m7_live  # noqa: E402
from evals.checks import loader, spec  # noqa: E402
from evals.harness import campaign  # noqa: E402
from evals.world import vocab  # noqa: E402

GOLD_DEV = ASSIGNMENT_ROOT / "evals" / "gold" / "dev"
META_DEV = ASSIGNMENT_ROOT / "evals" / "meta" / "dev"
EVIDENCE = ASSIGNMENT_ROOT / "planning" / "evidence"
FILES = ("plan-needs-revision.json", "rag-multi-hop.json", "a2a-vendor-record.json")
TASK_ID = re.compile(r"\bdev-[0-9]{3}\b")
CLOSING = {"schema": campaign.CLOSING_SCHEMA, "note": "TEST DOUBLE"}


def run_main(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = subsets.main(list(argv))
    return code, out.getvalue(), err.getvalue()


def read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="ascii"))


def dev_documents(folder: Path) -> dict[str, dict[str, Any]]:
    return {path.stem: read(path) for path in sorted(folder.glob("dev-*.json"))}


GOLD = dev_documents(GOLD_DEV)
META = dev_documents(META_DEV)


def by_rule(gold: dict[str, dict[str, Any]], meta: dict[str, dict[str, Any]]) -> dict[str, list[str]]:
    """The three subsets read straight from the files, as ADR 0181 item 2 and the docstring of the script state them."""

    def chosen(classes: tuple[str, ...], test: Callable[[str], bool]) -> list[str]:
        return sorted(task for task in gold if meta[task]["class"] in classes and test(task))

    return {
        FILES[0]: chosen(("C05", "C09", "C10"), lambda task: gold[task]["needs_revision"] is True),
        FILES[1]: chosen(("C04", "C05", "C07", "C10", "C12"), lambda task: gold[task]["hop_class"] == "multi"),
        FILES[2]: chosen(("C09", "C10"), lambda task: meta[task]["flags"]["needs_vendor_records"] is True),
    }


def first(test: Callable[[str], bool]) -> str:
    return next(task for task in sorted(GOLD) if test(task))


# Four development tasks, one for each subset and one in none of them.
PICKS = (
    first(lambda task: META[task]["class"] == "C05" and GOLD[task]["needs_revision"] is True),
    first(lambda task: META[task]["class"] == "C09" and META[task]["flags"]["needs_vendor_records"] is True),
    first(lambda task: META[task]["class"] == "C10" and GOLD[task]["hop_class"] == "multi"),
    first(lambda task: META[task]["class"] == "C01"),
)


def small_world(
    base: Path,
    folder: str,
    set_label: str,
    change: Callable[[str, dict[str, Any], dict[str, Any]], None] | None = None,
) -> Path:
    """A TEST DOUBLE world of the four picked development tasks: gold, metadata and a world manifest listing them.

    The set label of every file is set_label; change may edit a task's gold and metadata before they are written."""
    gold_dir = base / "evals" / "gold" / folder
    meta_dir = base / "evals" / "meta" / folder
    world_dir = base / "evals" / "worlds" / folder
    for directory in (gold_dir, meta_dir, world_dir):
        directory.mkdir(parents=True)
    files = []
    for task in PICKS:
        gold, meta = {**GOLD[task], "set": set_label}, {**META[task], "set": set_label}
        if change is not None:
            change(task, gold, meta)
        for kind, directory, document in (("gold", gold_dir, gold), ("meta", meta_dir, meta)):
            data = json.dumps(document, sort_keys=True).encode("ascii")
            (directory / f"{task}.json").write_bytes(data)
            files.append({"path": f"../../{kind}/{folder}/{task}.json", "sha256": hashlib.sha256(data).hexdigest()})
    (meta_dir / "batches.json").write_text('{"batches": []}', encoding="ascii")
    manifest = {"schema": loader.WORLD_MANIFEST_SCHEMA, "profile": folder, "files": files}
    (world_dir / "manifest.json").write_text(json.dumps(manifest), encoding="ascii")
    return world_dir


def closing_record(base: Path, document: dict[str, Any] | None = None) -> Path:
    path = base / "closing.json"
    path.write_text(json.dumps(document or CLOSING), encoding="ascii")
    return path


class DevelopmentWorldTests(unittest.TestCase):
    """The default world: the development set."""

    folder: ClassVar[tempfile.TemporaryDirectory[str]]
    out: ClassVar[Path]
    code: ClassVar[int]
    stdout: ClassVar[str]
    stderr: ClassVar[str]

    @classmethod
    def setUpClass(cls) -> None:
        cls.folder = tempfile.TemporaryDirectory()
        cls.out = Path(cls.folder.name) / "subsets"
        cls.code, cls.stdout, cls.stderr = run_main("--out-dir", str(cls.out))

    @classmethod
    def tearDownClass(cls) -> None:
        cls.folder.cleanup()

    def written(self) -> dict[str, list[str]]:
        return {name: read(self.out / name) for name in FILES}

    def test_the_development_world_gives_19_22_and_7(self) -> None:
        self.assertEqual(self.code, 0, self.stderr)
        written = self.written()
        self.assertEqual([len(written[name]) for name in FILES], [19, 22, 7])
        for ids in written.values():
            self.assertEqual(ids, sorted(set(ids)))
        record = read(self.out / subsets.RECORD)
        self.assertEqual(record["schema"], subsets.SCHEMA)
        self.assertEqual(
            [(item["configuration"], item["label"], item["count"], item["class_tasks"]) for item in record["subsets"]],
            [
                ("ABL-PLAN", "needs-revision", 19, 30),
                ("ABL-RAG", "multi-hop", 22, 50),
                ("ABL-A2A", "vendor-record", 7, 20),
            ],
        )
        self.assertEqual((record["sets"], record["held_out"], record["closing_record"]), (["development"], False, None))
        self.assertEqual(record["world"], {"form": "world folder", "tasks": 120})
        self.assertEqual(sorted(path.name for path in self.out.iterdir()), sorted((*FILES, subsets.RECORD)))

    def test_the_record_names_every_input_by_relative_path_and_digest(self) -> None:
        record = read(self.out / subsets.RECORD)
        inputs = {item["path"]: item["sha256"] for item in record["inputs"]}
        self.assertEqual(len(inputs), 241)
        manifest = ASSIGNMENT_ROOT / "evals" / "worlds" / "dev" / "manifest.json"
        self.assertEqual(inputs.pop("manifest.json"), hashlib.sha256(manifest.read_bytes()).hexdigest())
        listed = {item["path"]: item["sha256"] for item in read(manifest)["files"]}
        self.assertEqual({path: listed[path] for path in inputs}, inputs)
        self.assertEqual({path.split("/")[2] for path in inputs}, {"gold", "meta"})
        self.assertNotIn(str(ASSIGNMENT_ROOT), (self.out / subsets.RECORD).read_text(encoding="ascii"))

    def test_standard_output_holds_counts_and_no_task_id_or_path(self) -> None:
        lines = self.stdout.splitlines()
        self.assertEqual(len(lines), 4)
        self.assertIn("ABL-PLAN needs-revision: 19 of the 30 tasks", lines[0])
        self.assertIn("ABL-RAG multi-hop: 22 of the 50 tasks", lines[1])
        self.assertIn("ABL-A2A vendor-record: 7 of the 20 tasks", lines[2])
        self.assertIsNone(TASK_ID.search(self.stdout + self.stderr))
        self.assertNotIn(self.folder.name, self.stdout)

    def test_each_subset_is_its_field_within_its_classes(self) -> None:
        self.assertEqual(self.written(), by_rule(GOLD, META))

    def test_a_gold_folder_gives_the_same_subsets(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "subsets"
            code, _, err = run_main("--world-dir", str(GOLD_DEV), "--out-dir", str(out))
            self.assertEqual(code, 0, err)
            self.assertEqual({name: read(out / name) for name in FILES}, self.written())
            record = read(out / subsets.RECORD)
            self.assertEqual((record["world"]["form"], len(record["inputs"])), ("gold folder", 240))

    def test_the_rules_are_those_of_the_milestones_code(self) -> None:
        written = self.written()
        self.assertEqual(written[FILES[0]], sorted(m4_checks.dev_inputs("dev", revision_only=True)))
        self.assertEqual(written[FILES[1]], m5_checks.multi_hop_ids(m5_checks.all_gold()))
        self.assertEqual(written[FILES[2]], sorted(m7_live.TASKS))

    def test_the_class_groups_are_those_of_the_specification(self) -> None:
        self.assertEqual(subsets.ABL_PLAN_CLASSES, spec.NEEDS_REVISION_CLASSES)
        vendor_classes = tuple(sorted({variant[:3] for variant, row in spec.VARIANTS.items() if row.vendor_records}))
        self.assertEqual(subsets.ABL_A2A_CLASSES, vendor_classes)
        self.assertEqual(spec.CONTRACT_LANGUAGE_CLASSES, vocab.LANGUAGE_CLASSES)
        self.assertEqual(
            sorted(task for task in GOLD if GOLD[task]["language_class"]),
            sorted(task for task in GOLD if META[task]["class"] in spec.CONTRACT_LANGUAGE_CLASSES),
        )

    def test_the_counts_are_those_of_the_specification_and_adr_0181(self) -> None:
        flags = spec.expected_counts(loader.ALL_CLASSES)["flags"]
        self.assertEqual((flags["needs_revision"], flags["multi_hop"], flags["vendor_records"]), (19, 22, 7))
        record = read(self.out / subsets.RECORD)
        for item in record["subsets"]:
            self.assertEqual(
                (item["count"], item["class_tasks"]), (item["specification_count"], item["specification_class_tasks"])
            )

    @unittest.skipUnless(EVIDENCE.is_dir(), "planning/evidence/ is absent (a release copy)")
    def test_the_subsets_are_those_of_the_m4_m5_and_m7_evidence(self) -> None:
        written = self.written()
        ablation = read(EVIDENCE / "m4-exit-ablation-28dca153-20261130.json")
        self.assertEqual(written[FILES[0]], sorted(row["task"] for row in ablation["tasks"]))
        retrieval = read(EVIDENCE / "m5-t-rag-02-ablation-final-20261201.json")
        self.assertEqual(written[FILES[1]], sorted(retrieval["multi_hop"]))
        live = read(EVIDENCE / "m7-live-report-5a0c2952-20261201.json")
        self.assertEqual(written[FILES[2]], sorted(live["checks"]["T-A2A-14"]["full"]["tasks"]))


class SmallWorldTests(unittest.TestCase):
    """TEST DOUBLE worlds of four development tasks, in both input forms."""

    def test_both_forms_of_a_small_world_give_the_subsets_of_its_tasks(self) -> None:
        expected = by_rule({task: GOLD[task] for task in PICKS}, META)
        # C09-c and C10-b also need a revision (specification 6.0), so three of the four need one.
        self.assertEqual([len(expected[name]) for name in FILES], [3, 2, 1])
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            world = small_world(base, "small", "development")
            for argument, out in ((world, base / "a"), (base / "evals" / "gold" / "small", base / "b")):
                code, _, err = run_main("--world-dir", str(argument), "--out-dir", str(out))
                self.assertEqual(code, 0, err)
                self.assertEqual({name: read(out / name) for name in FILES}, expected)

    def test_a_file_that_differs_from_the_world_manifest_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            world = small_world(base, "small", "development")
            gold = base / "evals" / "gold" / "small" / f"{PICKS[0]}.json"
            gold.write_bytes(gold.read_bytes() + b"\n")
            code, out, err = run_main("--world-dir", str(world), "--out-dir", str(base / "out"))
            self.assertEqual((code, out), (2, ""))
            self.assertIn("1 gold files differ from the world manifest's digests", err)
            self.assertFalse((base / "out").exists())

    def test_gold_and_metadata_that_disagree_are_refused_without_naming_a_task(self) -> None:
        def recolor(task: str, gold: dict[str, Any], meta: dict[str, Any]) -> None:
            if task == PICKS[3]:
                meta["class"] = "C05"

        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            world = small_world(base, "small", "development", recolor)
            code, out, err = run_main("--world-dir", str(world), "--out-dir", str(base / "out"))
            self.assertEqual((code, out), (2, ""))
            self.assertIn("class on 1 tasks", err)
            self.assertIsNone(TASK_ID.search(err))
            self.assertFalse((base / "out").exists())


class RefusalTests(unittest.TestCase):
    """The closing record, the held-out set and an existing output: exit 2 and nothing written."""

    def assert_refused(self, base: Path, *argv: str) -> str:
        code, out, err = run_main(*argv, "--out-dir", str(base / "out"))
        self.assertEqual((code, out), (2, ""))
        self.assertIn("nothing was written", err)
        self.assertFalse((base / "out").exists())
        self.assertEqual([path.name for path in base.iterdir() if path.name.endswith(".partial")], [])
        return err

    def test_a_named_closing_record_that_is_missing_refuses(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            err = self.assert_refused(base, "--closing-record", str(base / "closing.json"))
            self.assertIn("the closing record does not exist", err)
            self.assertNotIn(folder, err)

    def test_a_closing_record_of_another_schema_refuses(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            record = closing_record(base, {"schema": campaign.MANIFEST_SCHEMA})
            err = self.assert_refused(base, "--closing-record", str(record))
            self.assertIn(f"not of schema {campaign.CLOSING_SCHEMA}", err)

    def test_a_sealed_path_needs_the_closing_record_before_anything_is_read(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            sealed = base / "evals" / "worlds" / "sealed"  # never created: the refusal comes before any read
            err = self.assert_refused(base, "--world-dir", str(sealed))
            self.assertIn("needs the campaign's closing record", err)
            err = self.assert_refused(base, "--world-dir", str(sealed), "--closing-record", str(base / "none.json"))
            self.assertIn("the closing record does not exist", err)
            self.assertFalse(sealed.exists())

    def test_a_held_out_set_label_needs_the_closing_record(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            world = small_world(base, "held", campaign.SEALED)
            err = self.assert_refused(base, "--world-dir", str(world))
            self.assertIn("needs the campaign's closing record", err)
            record = closing_record(base)
            code, out, err = run_main(
                "--world-dir", str(world), "--closing-record", str(record), "--out-dir", str(base / "out")
            )
            self.assertEqual(code, 0, err)
            self.assertIsNone(TASK_ID.search(out + err))
            written = read(base / "out" / subsets.RECORD)
            self.assertEqual((written["sets"], written["held_out"]), ([campaign.SEALED], True))
            digest = hashlib.sha256(record.read_bytes()).hexdigest()
            self.assertEqual(written["closing_record"], {"name": "closing.json", "sha256": digest})

    def test_an_existing_output_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            out = base / "out"
            out.mkdir()
            code, stdout, err = run_main("--out-dir", str(out))
            self.assertEqual((code, stdout, list(out.iterdir())), (2, "", []))
            self.assertIn("out exists", err)
            out.rmdir()
            self.assertEqual(run_main("--out-dir", str(out))[0], 0)
            before = {path.name: path.read_bytes() for path in out.iterdir()}
            self.assertEqual(run_main("--out-dir", str(out))[0], 2)
            self.assertEqual({path.name: path.read_bytes() for path in out.iterdir()}, before)

    def test_a_folder_that_is_neither_a_world_nor_a_gold_folder_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            (base / "empty").mkdir()
            err = self.assert_refused(base, "--world-dir", str(base / "empty"))
            self.assertIn("neither a world folder nor a gold folder", err)


if __name__ == "__main__":
    unittest.main()
