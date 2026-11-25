"""The classes of the A-5 thin-slice gate and the label of its result (check T-EVAL-11; plan Sections 7 and 13).

Standard library only, apart from the class vocabulary of the world generator (evals/world/vocab.py).

What it reads. One result file of the harness (evals/harness/run.py, schema a4-harness-result/1) and, for each case
in it, the gold file evals/gold/<set>/<task_id>.json, whose field "class" holds the class code (C04 and so on) and
whose field "a5_subset" says whether the generator put the case in the A-5 sample. The class code is named with the
generator's vocabulary (vocab.CLASS_CODES), never with anything the result file says about the case.

Which cases are judged (--subset). "file", the default: every task of the result file, for a result file that is
the A-5 run itself. "gold-flag": only the tasks of the result file whose gold file sets a5_subset, which is the
subset that the harness's scorer counts as "a5_subset" (evals/harness/score.py); use it for a run over a whole set,
such as the baseline's run over the development set.

What passes. The judged cases' classes are exactly the five that need contract language (volume tier, superseding
amendment, early-payment discount, unit-of-measure mismatch, freight or tax not billable), each with at least 4
cases, at least 24 cases in all and 0 of another class (a case without a readable gold class counts as another
class), and the result file's "label" is "single run". The report also names every field the check needed and
did not find in the result file, compares the scorer's own a5_subset count and per-task classes with gold where
the file carries scores, and stores the SHA-256 of the result file.

The report is JSON written to a new file (an existing file is never overwritten), with paths relative to the
assignment directory, or the bare file name for a file outside it, and no clock reading.

Usage: python3 -m evals.thin_slice_classes --result FILE --report FILE [--subset file|gold-flag] [--gold-root DIR]

Exit status: 0 when the check passes, 1 when it fails, 2 when the arguments or the result file cannot be used.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from evals.world import vocab

ASSIGNMENT = Path(__file__).resolve().parent.parent
GOLD_ROOT = ASSIGNMENT / "evals" / "gold"
REPORT_SCHEMA = "a4-exit-check/1"
CHECK_ID = "T-EVAL-11"
RESULT_SCHEMA = "a4-harness-result/1"
# The five classes of the T-EVAL-11 row, in its words and order, each with the class name of the generator's
# vocabulary (SPEC 6.0) that stands for it.
EXPECTED_CLASSES: tuple[tuple[str, str], ...] = (
    ("volume tier", "volume_tier"),
    ("superseding amendment", "superseding_amendment"),
    ("early-payment discount", "early_payment_discount"),
    ("unit-of-measure mismatch", "unit_of_measure"),
    ("freight or tax not billable", "freight_or_tax_not_billable"),
)
MIN_CASES_PER_CLASS = 4
MIN_CASES = 24
LABEL = "single run"
SUBSETS = ("file", "gold-flag")
UNKNOWN_CLASS = "unknown"


class InputError(Exception):
    """The result file or an argument cannot be used; the check cannot run."""


def display_path(path: Path) -> str:
    """The path relative to the assignment directory, or the bare file name for a file outside it."""
    try:
        return path.resolve().relative_to(ASSIGNMENT).as_posix()
    except ValueError:
        return path.name


def read_result(path: Path) -> tuple[dict[str, Any], str]:
    """The result file's JSON object and the SHA-256 of its bytes."""
    try:
        data = path.read_bytes()
    except OSError as error:
        raise InputError(f"cannot read the result file {path.name}: {error.strerror or error}") from error
    try:
        value = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise InputError(f"the result file {path.name} is not JSON: {error}") from error
    if not isinstance(value, dict):
        raise InputError(f"the result file {path.name} does not hold a JSON object")
    return value, hashlib.sha256(data).hexdigest()


def class_name(code: object) -> str:
    """The generator's name of a class code such as C04, the code itself for a class without a name (C01, clean),
    and UNKNOWN_CLASS for a code the vocabulary lacks."""
    if isinstance(code, str) and code in vocab.CLASS_CODES:
        return vocab.CLASS_CODES[code] or code
    return UNKNOWN_CLASS


def read_gold(gold_root: Path, set_name: str, task_id: str) -> tuple[dict[str, Any] | None, str | None]:
    """The gold object of one task, or None with the reason it cannot be read."""
    if "/" in task_id or "\\" in task_id or task_id.startswith("."):
        return None, f"task id {task_id!r} is not a file name"
    path = gold_root / set_name / f"{task_id}.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        return None, f"{task_id}: no readable gold file ({type(error).__name__})"
    if not isinstance(value, dict):
        return None, f"{task_id}: the gold file does not hold a JSON object"
    return value, None


def result_tasks(result: Mapping[str, Any], missing: list[str]) -> list[str]:
    """The task ids of the result file, in its order; each field the check needs and lacks goes to missing."""
    tasks = result.get("tasks")
    if not isinstance(tasks, list):
        missing.append("tasks: a list of objects, each with task_id")
        return []
    ids: list[str] = []
    for index, row in enumerate(tasks):
        task_id = row.get("task_id") if isinstance(row, dict) else None
        if isinstance(task_id, str) and task_id:
            ids.append(task_id)
        else:
            missing.append(f"tasks[{index}].task_id")
    return ids


def scorer_comparison(result: Mapping[str, Any], cases: Sequence[Mapping[str, Any]], flagged: int) -> dict[str, Any]:
    """The scorer's own a5_subset count and per-task classes, compared with gold (information, not a criterion)."""
    scores = result.get("scores")
    if not isinstance(scores, dict):
        return {"scores_present": False}
    subset = scores.get("a5_subset")
    reported = subset.get("of") if isinstance(subset, dict) else None
    per_task = scores.get("tasks") if isinstance(scores.get("tasks"), dict) else {}
    disagreements = []
    for case in cases:
        entry = per_task.get(case["task_id"]) if isinstance(per_task, dict) else None
        if isinstance(entry, dict) and "class" in entry and entry["class"] != case["class_code"]:
            disagreements.append({"task_id": case["task_id"], "scores": entry["class"], "gold": case["class_code"]})
    return {
        "scores_present": True,
        "scores_a5_subset_of": reported,
        "gold_flagged_cases_in_file": flagged,
        "a5_count_agrees": reported == flagged,
        "class_disagreements": disagreements,
    }


def check(
    result: Mapping[str, Any],
    *,
    result_path: str,
    result_sha256: str,
    gold_root: Path = GOLD_ROOT,
    subset: str = "file",
) -> dict[str, Any]:
    """The T-EVAL-11 report for one result file."""
    if subset not in SUBSETS:
        raise InputError(f"--subset must be one of {', '.join(SUBSETS)}")
    missing: list[str] = []
    set_name = result.get("set")
    if not isinstance(set_name, str) or not set_name or "/" in set_name or set_name.startswith("."):
        missing.append("set: the name of the task set, such as dev")
        set_name = None
    if "label" not in result:
        missing.append("label: the string 'single run'")
    task_ids = result_tasks(result, missing)
    gold_problems: list[str] = []
    all_cases: list[dict[str, Any]] = []
    for task_id in task_ids:
        gold, reason = read_gold(gold_root, set_name, task_id) if set_name else (None, "no set name")
        if gold is None:
            gold_problems.append(reason or f"{task_id}: no gold")
            all_cases.append({"task_id": task_id, "class_code": None, "class": UNKNOWN_CLASS, "gold_a5_subset": None})
            continue
        code = gold.get("class")
        all_cases.append(
            {
                "task_id": task_id,
                "class_code": code,
                "class": class_name(code),
                "gold_a5_subset": gold.get("a5_subset") is True,
            }
        )
    judged = [case for case in all_cases if subset == "file" or case["gold_a5_subset"]]
    counts: Counter[str] = Counter(case["class"] for case in judged)
    expected = [name for _, name in EXPECTED_CLASSES]
    observed = sorted(counts)
    others = {name: count for name, count in sorted(counts.items()) if name not in expected}
    checks: list[dict[str, Any]] = []

    def add(name: str, problems: list[str], **detail: Any) -> None:
        checks.append({"name": name, "passed": not problems, "problems": problems, **detail})

    add(
        "the judged cases' classes are exactly the five classes that need contract language",
        [f"class {name} has no judged case" for name in expected if counts[name] == 0]
        + [f"class {name} is not one of the five" for name in others],
        expected=expected,
        observed=observed,
    )
    add(
        f"each of the five classes has at least {MIN_CASES_PER_CLASS} cases",
        [
            f"{label} ({name}): {counts[name]} cases, fewer than {MIN_CASES_PER_CLASS}"
            for label, name in EXPECTED_CLASSES
            if counts[name] < MIN_CASES_PER_CLASS
        ],
        cases_per_class={name: counts[name] for name in expected},
    )
    add(
        f"at least {MIN_CASES} cases in all",
        [] if len(judged) >= MIN_CASES else [f"{len(judged)} judged cases, fewer than {MIN_CASES}"],
        cases=len(judged),
    )
    add(
        "0 cases of another class",
        [f"{count} case(s) of {name}" for name, count in others.items()],
        cases_of_another_class=sum(others.values()),
        by_other_class=others,
    )
    label = result.get("label")
    add(
        f"the result file carries the label {LABEL!r}",
        [] if label == LABEL else [f"label is {label!r}, not {LABEL!r}"],
        label=label,
    )
    if missing or gold_problems:
        add("the result file and gold hold what the check reads", missing + gold_problems)
    flagged = sum(1 for case in all_cases if case["gold_a5_subset"])
    return {
        "schema": REPORT_SCHEMA,
        "check_id": CHECK_ID,
        "passed": all(entry["passed"] for entry in checks),
        "inputs": {
            "result_file": result_path,
            "result_sha256": result_sha256,
            "gold": display_path(gold_root / set_name) if set_name else None,
            "subset": subset,
            "subset_rule": (
                "every task of the result file"
                if subset == "file"
                else "the tasks of the result file whose gold file sets a5_subset (the scorer's a5_subset)"
            ),
        },
        "result_file": {
            name: result.get(name) for name in ("schema", "set", "run_id", "case_wiring", "build_id", "date_utc")
        },
        "expected_classes": [{"row_name": label, "class": name} for label, name in EXPECTED_CLASSES],
        "language_classes_of_the_generator": [class_name(code) for code in vocab.LANGUAGE_CLASSES],
        "tasks_in_file": len(all_cases),
        "tasks_in_file_by_class": dict(sorted(Counter(case["class"] for case in all_cases).items())),
        "judged_cases": judged,
        "fields_the_harness_must_add": missing,
        "scorer_comparison": scorer_comparison(result, all_cases, flagged),
        "checks": checks,
    }


def report_bytes(report: Mapping[str, Any]) -> bytes:
    return (json.dumps(report, indent=1, sort_keys=True, ensure_ascii=True) + "\n").encode("ascii")


def write_new(path: Path, data: bytes) -> None:
    """Write data to a file that must not exist yet."""
    with path.open("xb") as handle:
        handle.write(data)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python3 -m evals.thin_slice_classes", description=__doc__.splitlines()[0])
    parser.add_argument("--result", type=Path, required=True, help="the harness result file of the A-5 run")
    parser.add_argument("--report", type=Path, required=True, help="the JSON report, a new file")
    parser.add_argument("--subset", choices=SUBSETS, default="file", help="which tasks of the file are judged")
    parser.add_argument("--gold-root", type=Path, default=GOLD_ROOT, help="the directory that holds <set>/<id>.json")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    arguments = build_parser().parse_args(argv)
    try:
        result, digest = read_result(arguments.result)
        if result.get("schema") not in (None, RESULT_SCHEMA):
            print(f"note: the result file's schema is {result.get('schema')!r}, not {RESULT_SCHEMA}", file=sys.stderr)
        report = check(
            result,
            result_path=display_path(arguments.result),
            result_sha256=digest,
            gold_root=arguments.gold_root,
            subset=arguments.subset,
        )
        write_new(arguments.report, report_bytes(report))
    except FileExistsError:
        print(f"error: the report {arguments.report.name} exists; reports are written to a new file", file=sys.stderr)
        return 2
    except (InputError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    for entry in report["checks"]:
        print(f"{CHECK_ID} {'pass' if entry['passed'] else 'FAIL'}  {entry['name']}")
        for problem in entry["problems"][:5]:
            print(f"    {problem}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
