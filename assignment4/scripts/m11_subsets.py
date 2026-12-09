"""Write the task subsets of ADR 0181 item 2 for the M11 tables judge (scripts/m11_judges.py tables --subset).

    python3 scripts/m11_subsets.py [--world-dir DIR] [--closing-record FILE] --out-dir DIR

ADR 0181 item 2 fixes, inside three ablations' class groups, the subsets that the comparisons report. Each is written
as a sorted JSON array of task ids, the IDS file of ``m11_judges.py tables --subset CONFIG LABEL IDS``:

- plan-needs-revision.json, ABL-PLAN's primary subset (label needs-revision): the tasks of classes C05, C09 and C10
  whose gold ``needs_revision`` is true. It is the field and the test of T-PLAN-04: scripts/m11_trace_judges.py
  (plan_04) reads gold's needs_revision, which must be a boolean, and evals/report/plan_checks.py (pass_verdict)
  takes the runs whose needs_revision is true as the cohort; M4 chose its development cohort by the same field
  (deploy/m4_checks.py, dev_inputs with revision_only). None of them returns the ids of a world, so the test is
  applied here as they apply it.
- rag-multi-hop.json, ABL-RAG's reported subset (label multi-hop): deploy.m5_checks.multi_hop_ids, the multi-hop
  tasks of T-RAG-02 (gold ``hop_class`` "multi"), over the tasks of the five contract-language classes,
  evals.checks.spec.CONTRACT_LANGUAGE_CLASSES (C04, C05, C07, C10 and C12; specification 5.5 and 6.0).
- a2a-vendor-record.json, ABL-A2A's primary subset (label vendor-record): the tasks of classes C09 and C10 whose
  metadata flag ``flags.needs_vendor_records`` is true. Specification 4.2 puts that flag in the metadata, not in gold;
  the seal's SECTION-10 check (evals/checks/seal.py, check_section_10) and the set counts of C-17
  (evals/checks/checks_set.py, check_set_counts, through evals.checks.loader.meta_flag) count "the 7 vendor-record
  tasks" by it, and the campaign runner's flag= selector tests a flag the same way (evals/harness/campaign_run.py,
  unit_ids_for). M7 has no function to import: deploy/m7_live.py lists its development tasks as a constant (TASKS),
  which the tests compare with this rule's result on the development world.

The class groups are ADR 0181 item 2's. A task's class is its metadata ``class``, which the campaign runner's
classes= selector reads (unit_ids_for), so each subset lies inside its configuration's tasks; gold's ``class`` must
agree, and so must the metadata flags ``needs_revision`` and ``hop_class`` with gold's fields, else the input is
refused. The sessions of the sequences are not tasks (their class is null and their files lie elsewhere), so every
subset holds single-session tasks only (specification 13.9).

--world-dir (default evals/worlds/dev, the development world) is one of:

- a world folder, which holds manifest.json (a4-world-manifest/1): the gold and metadata files are the entries of its
  ``files`` list that lie in a gold/ or meta/ folder (paths relative to the world folder, as the generator writes
  them; the batch plan is not read), and each file's SHA-256 must equal the manifest's;
- a gold folder, which holds no manifest.json: its <task id>.json files (a4-gold/1), with the metadata files of the
  same names in the metadata folder of the repository layout, <gold folder>/../../meta/<its name>
  (evals.checks.loader.set_directories).

The held-out set is read only after the campaign. A --world-dir with a path part that starts with "sealed" (checked
before anything is read), and a world whose gold or metadata names a set other than the development or the demo set,
needs --closing-record: the campaign's closing record (schema a4-campaign-closing/1 of evals/harness/campaign.py,
written by ``evals.harness.campaign_run close``). A named closing record must exist and carry that schema, in every
mode; otherwise nothing is written.

--out-dir must not exist. The four files are written into a temporary folder beside it, which is then renamed, so
either all of them are written or none. subsets.json (schema a4-m11-subsets/1) holds, per subset, its file,
configuration, label, classes, count, the number of tasks of its classes, the counts that specification 5.5 and
6.0 give for the world's classes (evals.checks.spec.expected_counts and variants_of), the rule and its source; and
the path (relative to --world-dir) and SHA-256 of every input file read, and the closing record's name and SHA-256.

Standard output carries the count of each subset only: never a task id or a path, and no message names a task file.
Exit status: 0 when the files are written, 2 when nothing is written (a refusal or an unreadable input). Standard
library and the repository's own modules only; no model call, network or database.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

SCRIPTS = Path(__file__).resolve().parent
ASSIGNMENT_ROOT = SCRIPTS.parent
for _entry in (ASSIGNMENT_ROOT, SCRIPTS):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))

from m11_inputs import InputError  # noqa: E402

from deploy import m5_checks  # noqa: E402
from evals.checks import loader, spec  # noqa: E402
from evals.harness import campaign  # noqa: E402
from evals.world import vocab  # noqa: E402

SCHEMA = "a4-m11-subsets/1"
DEFAULT_WORLD = ASSIGNMENT_ROOT / "evals" / "worlds" / "dev"
WORLD_MANIFEST = "manifest.json"
BATCH_PLAN = "batches.json"
RECORD = "subsets.json"
# The sets whose subsets may be written before the campaign closes (vocab.SET_LABELS): development and demo.
OPEN_SETS = (vocab.SET_LABELS["dev"], vocab.SET_LABELS["demo"])
HOP_CLASSES = ("single", "multi")
# ADR 0181 item 2: the class groups of ABL-PLAN and ABL-A2A (ABL-RAG's are the contract-language classes).
ABL_PLAN_CLASSES = ("C05", "C09", "C10")
ABL_A2A_CLASSES = ("C09", "C10")

type Entry = tuple[str, Path, str | None]  # the path shown (relative to --world-dir), the file, the manifest's digest


class RefusalError(Exception):
    """The command refuses before writing anything (exit status 2)."""


@dataclass(frozen=True)
class Task:
    """One single-session task: its id, set label, metadata class, gold and metadata documents."""

    task_id: str
    set_label: str
    class_id: str | None
    gold: Mapping[str, Any]
    meta: Mapping[str, Any]


@dataclass(frozen=True)
class World:
    """The tasks of a world and the digest of every file read for them."""

    form: str
    tasks: Mapping[str, Task]
    inputs: Sequence[Mapping[str, str]]


def needs_revision_ids(tasks: Mapping[str, Task]) -> list[str]:
    """T-PLAN-04's tasks by gold: needs_revision true (m11_trace_judges.plan_04, plan_checks.pass_verdict)."""
    return sorted(task_id for task_id, task in tasks.items() if task.gold["needs_revision"] is True)


def multi_hop_ids(tasks: Mapping[str, Task]) -> list[str]:
    """T-RAG-02's multi-hop tasks, by deploy.m5_checks.multi_hop_ids over the tasks' gold."""
    return m5_checks.multi_hop_ids({task_id: dict(task.gold) for task_id, task in tasks.items()})


def vendor_record_ids(tasks: Mapping[str, Task]) -> list[str]:
    """The vendor-record tasks: metadata flags.needs_vendor_records true (specification 4.2; SECTION-10, C-17)."""
    return sorted(task_id for task_id, task in tasks.items() if task.meta["flags"]["needs_vendor_records"] is True)


@dataclass(frozen=True)
class Subset:
    """One subset of ADR 0181 item 2: its file, the tables judge's configuration and label, classes and rule."""

    file: str
    configuration: str
    label: str
    classes: tuple[str, ...]
    rule: str
    source: str
    specification_flag: str
    select: Callable[[Mapping[str, Task]], list[str]]


SUBSETS = (
    Subset(
        "plan-needs-revision.json",
        "ABL-PLAN",
        "needs-revision",
        ABL_PLAN_CLASSES,
        "metadata class in C05, C09, C10 and gold needs_revision is true",
        "scripts/m11_trace_judges.py plan_04 and evals/report/plan_checks.py pass_verdict (T-PLAN-04); "
        "deploy/m4_checks.py dev_inputs (M4's development cohort)",
        "needs_revision",
        needs_revision_ids,
    ),
    Subset(
        "rag-multi-hop.json",
        "ABL-RAG",
        "multi-hop",
        spec.CONTRACT_LANGUAGE_CLASSES,
        "metadata class in the contract-language classes and gold hop_class is multi",
        "deploy/m5_checks.py multi_hop_ids (T-RAG-02); evals/checks/spec.py CONTRACT_LANGUAGE_CLASSES",
        "multi_hop",
        multi_hop_ids,
    ),
    Subset(
        "a2a-vendor-record.json",
        "ABL-A2A",
        "vendor-record",
        ABL_A2A_CLASSES,
        "metadata class in C09, C10 and metadata flags.needs_vendor_records is true",
        "specification 4.2; evals/checks/seal.py check_section_10 and evals/checks/checks_set.py check_set_counts "
        "(flag needs_vendor_records); deploy/m7_live.py TASKS on the development world (T-A2A-14)",
        "vendor_records",
        vendor_record_ids,
    ),
)


# Reading ---------------------------------------------------------------------------------------------------------


def load(path: Path, what: str) -> tuple[Any, str]:
    """A JSON file's document and the SHA-256 of the bytes it was parsed from."""
    try:
        data = path.read_bytes()
    except OSError as error:
        raise InputError(f"{what} cannot be read: {type(error).__name__}") from error
    try:
        return json.loads(data.decode("utf-8")), hashlib.sha256(data).hexdigest()
    except (UnicodeDecodeError, ValueError) as error:
        raise InputError(f"{what} is not readable JSON: {type(error).__name__}") from error


def held_out_path(world_dir: Path) -> bool:
    """Whether the path names the sealed set (a part that starts with "sealed", as scripts/feature_reach.py)."""
    return any(part.casefold().startswith(campaign.SEALED) for part in world_dir.resolve().parts)


def read_closing_record(path: Path) -> dict[str, str]:
    """The closing record's name and SHA-256; a missing file or another schema is refused."""
    if not path.is_file():
        raise RefusalError("the closing record does not exist; the subsets wait for the campaign to close")
    document, digest = load(path, "the closing record")
    if not isinstance(document, Mapping) or document.get("schema") != campaign.CLOSING_SCHEMA:
        raise RefusalError(f"the closing record is not of schema {campaign.CLOSING_SCHEMA}")
    return {"name": path.name, "sha256": digest}


def manifest_entries(world_dir: Path) -> tuple[list[Entry], list[Entry], dict[str, str]]:
    """The gold and metadata entries of a world folder's manifest, and the manifest's own digest."""
    manifest, digest = load(world_dir / WORLD_MANIFEST, "the world manifest")
    if not isinstance(manifest, Mapping) or manifest.get("schema") != loader.WORLD_MANIFEST_SCHEMA:
        raise InputError(f"the world manifest is not of schema {loader.WORLD_MANIFEST_SCHEMA}")
    files = manifest.get("files")
    if not isinstance(files, list) or not all(
        isinstance(item, Mapping) and isinstance(item.get("path"), str) and isinstance(item.get("sha256"), str)
        for item in files
    ):
        raise InputError("the world manifest's files are not a list of path and sha256 objects")
    gold: list[Entry] = []
    meta: list[Entry] = []
    for item in files:
        shown = PurePosixPath(item["path"])
        if len(shown.parts) < 3 or shown.suffix != ".json" or shown.name == BATCH_PLAN:
            continue
        entry = (str(shown), world_dir / shown, str(item["sha256"]))
        if shown.parts[-3] == "gold":
            gold.append(entry)
        elif shown.parts[-3] == "meta":
            meta.append(entry)
    return gold, meta, {"path": WORLD_MANIFEST, "sha256": digest}


def folder_entries(gold_dir: Path) -> tuple[list[Entry], list[Entry]]:
    """The gold files of a gold folder and the metadata files of its sibling metadata folder."""
    meta_dir = gold_dir.parent.parent / "meta" / gold_dir.name
    if not gold_dir.is_dir() or not meta_dir.is_dir():
        raise InputError("--world-dir is neither a world folder nor a gold folder with its metadata folder")
    gold: list[Entry] = [(path.name, path, None) for path in sorted(gold_dir.glob("*.json")) if path.is_file()]
    meta: list[Entry] = [
        (f"../../meta/{gold_dir.name}/{path.name}", path, None)
        for path in sorted(meta_dir.glob("*.json"))
        if path.is_file() and path.name != BATCH_PLAN
    ]
    return gold, meta


def documents(
    entries: Sequence[Entry], schema: str, what: str
) -> tuple[dict[str, dict[str, Any]], list[dict[str, str]]]:
    """The documents by task id and the digests read; a digest that differs from the manifest's is refused."""
    found: dict[str, dict[str, Any]] = {}
    digests: list[dict[str, str]] = []
    differing = 0
    for shown, path, expected in entries:
        document, digest = load(path, f"a {what} file")
        digests.append({"path": shown, "sha256": digest})
        if expected is not None and digest != expected:
            differing += 1
        if not isinstance(document, dict) or document.get("schema") != schema:
            raise InputError(f"a {what} file is not of schema {schema}")
        task_id = document.get("task_id")
        if not isinstance(task_id, str) or not campaign.UNIT_ID.fullmatch(task_id) or path.stem != task_id:
            raise InputError(f"a {what} file's task id is not a plain identifier equal to its file name")
        if task_id in found:
            raise InputError(f"two {what} files name one task")
        found[task_id] = document
    if differing:
        raise InputError(f"{differing} {what} files differ from the world manifest's digests")
    return found, digests


def disagreements(gold: Mapping[str, Any], meta: Mapping[str, Any]) -> list[str]:
    """The fields of one task that are missing, malformed, or differ between gold and metadata."""
    flags = meta.get("flags")
    if not isinstance(flags, Mapping):
        return ["metadata flags"]
    found: list[str] = []
    if not isinstance(gold.get("set"), str) or gold.get("set") != meta.get("set"):
        found.append("set label")
    if gold.get("class") != meta.get("class") or not isinstance(meta.get("class"), str | None):
        found.append("class")
    if not isinstance(gold.get("needs_revision"), bool) or flags.get("needs_revision") != gold["needs_revision"]:
        found.append("needs_revision")
    if gold.get("hop_class") not in HOP_CLASSES or flags.get("hop_class") != gold["hop_class"]:
        found.append("hop_class")
    if not isinstance(flags.get("needs_vendor_records"), bool):
        found.append("metadata needs_vendor_records")
    return found


def read_world(world_dir: Path) -> World:
    """The world's tasks, each with its gold and metadata in agreement; raises InputError."""
    inputs: list[dict[str, str]] = []
    if (world_dir / WORLD_MANIFEST).is_file():
        form = "world folder"
        gold_entries, meta_entries, manifest = manifest_entries(world_dir)
        inputs.append(manifest)
    else:
        form = "gold folder"
        gold_entries, meta_entries = folder_entries(world_dir)
    gold, gold_digests = documents(gold_entries, loader.GOLD_SCHEMA, "gold")
    meta, meta_digests = documents(meta_entries, loader.META_SCHEMA, "metadata")
    inputs += gold_digests + meta_digests
    if not gold:
        raise InputError("the world holds no gold file")
    unpaired = set(gold) ^ set(meta)
    if unpaired:
        raise InputError(f"{len(unpaired)} tasks have gold without metadata or metadata without gold")
    counted: dict[str, int] = {}
    for task_id in gold:
        for field in disagreements(gold[task_id], meta[task_id]):
            counted[field] = counted.get(field, 0) + 1
    if counted:
        listed = "; ".join(f"{field} on {n} tasks" for field, n in sorted(counted.items()))
        raise InputError(f"gold and metadata are missing or disagree: {listed}")
    tasks = {
        task_id: Task(task_id, str(gold[task_id]["set"]), meta[task_id]["class"], gold[task_id], meta[task_id])
        for task_id in sorted(gold)
    }
    return World(form, tasks, sorted(inputs, key=lambda item: item["path"]))


# The subsets -----------------------------------------------------------------------------------------------------


def derive(world: World) -> list[tuple[Subset, list[str], dict[str, Any]]]:
    """Each subset's ids and its entry of the record."""
    declared = tuple(sorted({task.class_id for task in world.tasks.values() if task.class_id is not None}))
    expected = spec.expected_counts(declared)["flags"]
    derived = []
    for subset in SUBSETS:
        members = {task_id: task for task_id, task in world.tasks.items() if task.class_id in subset.classes}
        ids = sorted(subset.select(members))
        entry = {
            "file": subset.file,
            "configuration": subset.configuration,
            "label": subset.label,
            "classes": list(subset.classes),
            "class_tasks": len(members),
            "count": len(ids),
            "specification_class_tasks": sum(
                row.quota for row in spec.variants_of(tuple(c for c in subset.classes if c in declared)).values()
            ),
            "specification_count": expected[subset.specification_flag],
            "rule": subset.rule,
            "source": subset.source,
        }
        derived.append((subset, ids, entry))
    return derived


def text_of(value: object) -> str:
    return json.dumps(value, indent=2, sort_keys=True, ensure_ascii=True) + "\n"


def write_all(out_dir: Path, files: Mapping[str, object]) -> None:
    """Writes every file into a temporary folder beside out_dir and renames it; nothing stays on a failure."""
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=f".{out_dir.name}.", suffix=".partial", dir=out_dir.parent))
    try:
        for name, value in files.items():
            with (staging / name).open("x", encoding="ascii") as handle:
                handle.write(text_of(value))
        if out_dir.exists():
            raise FileExistsError(out_dir.name)
        staging.rename(out_dir)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    top.add_argument("--world-dir", type=Path, default=DEFAULT_WORLD, help="a world folder or a gold folder")
    top.add_argument("--closing-record", type=Path, help="the campaign's closing record (needed for a held-out set)")
    top.add_argument("--out-dir", type=Path, required=True, help="the folder to write, which must not exist")
    return top


def run(arguments: argparse.Namespace) -> tuple[list[tuple[Subset, list[str], dict[str, Any]]], dict[str, Any]]:
    """The subsets and the record; raises RefusalError or InputError before anything is written."""
    if arguments.out_dir.exists():
        raise RefusalError(f"{arguments.out_dir.name} exists")
    closing = read_closing_record(arguments.closing_record) if arguments.closing_record is not None else None
    if closing is None and held_out_path(arguments.world_dir):
        raise RefusalError("a held-out world needs the campaign's closing record (--closing-record)")
    world = read_world(arguments.world_dir)
    labels = sorted({task.set_label for task in world.tasks.values()})
    held_out = any(label not in OPEN_SETS for label in labels) or held_out_path(arguments.world_dir)
    if held_out and closing is None:
        raise RefusalError("a held-out world needs the campaign's closing record (--closing-record)")
    derived = derive(world)
    record = {
        "schema": SCHEMA,
        "analysis_plan": "ADR 0181 item 2",
        "sets": labels,
        "held_out": held_out,
        "world": {"form": world.form, "tasks": len(world.tasks)},
        "class_rule": "a task's class is its metadata class, as the campaign runner's classes= selector reads it "
        "(evals/harness/campaign_run.py unit_ids_for); gold's class agrees",
        "closing_record": closing,
        "subsets": [entry for _, _, entry in derived],
        "inputs": list(world.inputs),
    }
    return derived, record


def main(argv: Sequence[str] | None = None) -> int:
    arguments = parser().parse_args(argv)
    try:
        derived, record = run(arguments)
    except (RefusalError, InputError) as error:
        print(f"m11_subsets: {error}; nothing was written", file=sys.stderr)
        return 2
    files: dict[str, object] = {subset.file: ids for subset, ids, _ in derived}
    files[RECORD] = record
    try:
        write_all(arguments.out_dir, files)
    except OSError as error:
        print(
            f"m11_subsets: the files cannot be written ({type(error).__name__}); nothing was written", file=sys.stderr
        )
        return 2
    for _, ids, entry in derived:
        print(
            f"m11_subsets: {entry['configuration']} {entry['label']}: {len(ids)} of the {entry['class_tasks']} tasks "
            f"of {', '.join(entry['classes'])} (specification 5.5: {entry['specification_count']} of "
            f"{entry['specification_class_tasks']})"
        )
    print(f"m11_subsets: wrote {', '.join(files)} into {arguments.out_dir.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
