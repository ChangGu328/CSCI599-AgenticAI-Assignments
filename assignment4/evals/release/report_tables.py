"""The report-table regeneration command: the tables of the evaluation report rebuilt from harness result files
(check T-GATE-54, "the regeneration command builds its tables"; later the offline parts of T-EVAL-10 and T-REP-02).

    python3 -m evals.release.report_tables --result FILE [--result FILE ...] --out FILE \
        [--expect-tasks N] [--rc-build BUILD_ID]

Inputs: one or more scored result files of evals/harness/run.py (schema a4-harness-result/1), one per pass; the pass
of a file is its run id, so two files with one run id are refused. Every figure is computed by the metric library of
evals/report (metrics: strict success with the Wilson interval, per-class counts, failure kinds, the task-clustered
rate and the every-run share across passes, quantile summaries, spreads), never restated here, so the regenerated
tables and the M11 judges compute every number the same way.

Tables (the output's ``tables``, each naming its source files and run ids):

- strict_success: strict success of each pass with its Wilson interval;
- per_class: successes and runs per class and pass;
- failure_kinds: failed runs per pass by kind (parked:<reason>, oracle fail, no snapshot, intake failed) and the runs
  the fallback route answered (fallback_runs, from the usage report's fallback_answers). A run ended by an
  infrastructure failure (a rate limit after the bounded retries, a timeout, a provider error) parks with its reason
  and counts as a failure of its task; no run is repeated, and a second row of a task in one pass is refused (ADR 0181
  item 13);
- result_rows: per pass, the rows with an oracle verdict or a park reason, the rows that carry the build id, the model
  id and the run id, the build and model ids seen, and the harness errors (the clause of T-GATE-54);
- across_passes (two or more passes): the clustered rate (cluster_robust), the share of tasks that succeeded in every
  pass and the spread of strict success;
- intake_seconds: the intake time per pass (nearest-rank quantiles);
- pacing: the measured peak requests per minute of each identity against the pace of the run (M11's request 4);
- budget_use: per case, the share of each case budget used (steps from the trace panel, tool calls and model tokens
  from the usage report, the intake seconds), and the cases above two thirds of a budget (M11's request 5; ADR 0126);
- spend: per pass, the deployed spend guard's ceiling and the spend of the run: the window total of every model call
  since the run's start (desk, gate, the vendor agents, pickups), with its start, its breakdowns by writer role and
  run-id class, the run id's own share, the dearest per-case window cost and why the guard stopped, if it did (list
  prices from the services' meters, not a provider bill).

The tokens-per-session table (evals/report/tokens.py) needs exported model-call rows, which a harness result does not
hold; it is not built here. The output holds no clock reading, so the same inputs give the same bytes. --expect-tasks N
judges the T-GATE-54 clause on each file: N tasks, N rows with an oracle verdict or a park reason, every row with its
build id, model id and run id, and 0 harness errors. --rc-build flags every file whose build id differs.

Output: a new JSON file (schema a4-report-tables/1; an existing file is refused) and a short summary on standard
output (strict success, budget flags, pacing peaks, the T-GATE-54 verdict). Standard library only; no model call,
network or database, and no src/ import. Exit status: 0 the tables were built (and, with --expect-tasks, every clause
passed), 1 a clause failed, 2 bad input. Not run on a rehearsal result yet: the rehearsal has not run.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parents[2]
if str(ASSIGNMENT) not in sys.path:
    sys.path.insert(0, str(ASSIGNMENT))

from evals.report import metrics  # noqa: E402

SCHEMA = "a4-report-tables/1"
RESULT_SCHEMA = "a4-harness-result/1"
QUANTILE_METHOD = "nearest_rank"
CLUSTER_METHOD = "cluster_robust"
ROW_IDS = ("build_id", "model_id", "run_id")


class InputError(ValueError):
    """A result file the tables cannot be built from."""


def load_result(path: Path) -> tuple[dict[str, Any], dict[str, str]]:
    """A scored harness result and its source entry (path as given when relative, else the file name; SHA-256)."""
    try:
        data = path.read_bytes()
        result = json.loads(data.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise InputError(f"{path.name} cannot be read as JSON: {type(error).__name__}") from error
    if not isinstance(result, dict) or result.get("schema") != RESULT_SCHEMA:
        raise InputError(f"{path.name} is not a {RESULT_SCHEMA} file")
    if not isinstance(result.get("tasks"), list) or not isinstance(result.get("scores"), Mapping):
        raise InputError(f"{path.name} has no scored task rows")
    if not isinstance(result.get("run_id"), str) or not result["run_id"]:
        raise InputError(f"{path.name} names no run id")
    shown = path.as_posix() if not path.is_absolute() else path.name
    return result, {"path": shown, "sha256": hashlib.sha256(data).hexdigest()}


def _verdicts(result: Mapping[str, Any]) -> Mapping[str, Any]:
    tasks = result["scores"].get("tasks")
    return tasks if isinstance(tasks, Mapping) else {}


def _unread(result: Mapping[str, Any]) -> Mapping[str, Any]:
    export = result["scores"].get("export")
    unread = export.get("unread") if isinstance(export, Mapping) else None
    return unread if isinstance(unread, Mapping) else {}


def failure_kind(row: Mapping[str, Any], verdict: Mapping[str, Any] | None, unread: Mapping[str, Any]) -> str | None:
    """The kind of a failed run, or None for a strict success."""
    if verdict is not None and verdict.get("strict_success") is True:
        return None
    if not row.get("case_id"):
        return "intake failed"
    if row.get("park_reason"):
        return f"parked:{row['park_reason']}"
    if verdict is None or row.get("task_id") in unread:
        return "no snapshot"
    return "oracle fail"


def fallback_run(row: Mapping[str, Any]) -> bool:
    """Whether the fallback route answered one or more of the case's model calls (the usage report's
    fallback_answers): such a run is scored on its outcome and counted as a fallback run (ADR 0181 item 13)."""
    usage = row.get("usage")
    answers = usage.get("fallback_answers") if isinstance(usage, Mapping) else None
    return isinstance(answers, int) and not isinstance(answers, bool) and answers > 0


def task_runs(result: Mapping[str, Any]) -> list[metrics.TaskRun]:
    """One TaskRun per row of a result: its pass is the run id."""
    verdicts, unread = _verdicts(result), _unread(result)
    runs = []
    for row in result["tasks"]:
        task_id = str(row.get("task_id"))
        verdict = verdicts.get(task_id)
        verdict = verdict if isinstance(verdict, Mapping) else None
        kind = failure_kind(row, verdict, unread)
        task_class = verdict.get("class") if verdict is not None else None
        runs.append(
            metrics.TaskRun(
                task_id,
                str(result["run_id"]),
                kind is None,
                task_class if task_class else None,
                kind,
                fallback=fallback_run(row),
            )
        )
    return runs


def result_rows(result: Mapping[str, Any]) -> dict[str, Any]:
    """The T-GATE-54 counts of one result: rows with a verdict or a park reason, rows with their ids, errors."""
    verdicts = _verdicts(result)
    rows = result["tasks"]
    with_result = [
        row
        for row in rows
        if row.get("oracle_verdict") in ("pass", "fail") or row.get("park_reason") or row.get("task_id") in verdicts
    ]
    with_ids = [row for row in rows if all(row.get(name) for name in ROW_IDS)]
    errors = result.get("harness_errors")
    return {
        "run_id": result["run_id"],
        "topology": result.get("topology", "compose"),
        "tasks": len(rows),
        "rows_with_result": len(with_result),
        "rows_with_build_model_run_ids": len(with_ids),
        "build_ids": sorted({str(row["build_id"]) for row in rows if row.get("build_id")}),
        "model_ids": sorted({str(row["model_id"]) for row in rows if row.get("model_id")}),
        "harness_errors": len(errors) if isinstance(errors, list) else None,
        "refused": len((result.get("admission") or {}).get("refused") or []),
    }


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def budget_table(results: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    cases = []
    for result in results:
        for row in result["tasks"]:
            use = row.get("budget_use")
            if not isinstance(use, Mapping):
                continue
            budgets = _mapping(use.get("budgets"))
            cases.append(
                {
                    "run_id": result["run_id"],
                    "task_id": row.get("task_id"),
                    "shares": {name: entry.get("share") for name, entry in sorted(budgets.items())},
                    "above_two_thirds": list(use.get("above_two_thirds") or []),
                }
            )
    return {"cases": cases, "flagged": [case for case in cases if case["above_two_thirds"]]}


def pacing_table(results: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    entries = []
    for result in results:
        pacing = result.get("pacing")
        if not isinstance(pacing, Mapping):
            continue
        limit = pacing.get("limit_per_minute")
        peaks = _mapping(pacing.get("peak_per_minute"))
        entries.append(
            {
                "run_id": result["run_id"],
                "limit_per_minute": limit,
                "peak_per_minute": dict(sorted(peaks.items())),
                "within_limit": isinstance(limit, int) and all(int(peak) <= limit for peak in peaks.values()),
            }
        )
    return entries


def spend_table(results: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    entries = []
    for result in results:
        spend = result.get("spend")
        if not isinstance(spend, Mapping):
            continue
        keys = (
            "ceiling_usd",
            "since",
            "window_total_usd",
            "run_id_spent_usd",
            "dearest_case_usd",
            "window_by_writer",
            "window_by_run_class",
            "stopped",
        )
        entries.append(
            {
                "run_id": result["run_id"],
                **{key: spend.get(key) for key in keys},
                "usage_reads": len(spend.get("readings") or []),
            }
        )
    return entries


def gate_54(rows: Sequence[Mapping[str, Any]], expected: int) -> dict[str, Any]:
    """The T-GATE-54 clause on each pass: N rows with a result and their ids, and 0 harness errors."""
    per_pass = []
    for entry in rows:
        clauses = {
            f"{expected} tasks": entry["tasks"] == expected,
            f"{expected} rows with an oracle verdict or a park reason": entry["rows_with_result"] == expected,
            "every row carries its build id, model id and run id": entry["rows_with_build_model_run_ids"] == expected,
            "0 harness errors": entry["harness_errors"] == 0,
            "the deployed topology": entry["topology"] == "deployed",
        }
        per_pass.append({"run_id": entry["run_id"], "clauses": clauses, "passed": all(clauses.values())})
    return {
        "expected_tasks": expected,
        "passes": per_pass,
        "passed": bool(per_pass) and all(p["passed"] for p in per_pass),
    }


def build(results: Sequence[Mapping[str, Any]], sources: Sequence[Mapping[str, str]]) -> dict[str, Any]:
    """Every table of the module docstring from the loaded results."""
    run_ids = [str(result["run_id"]) for result in results]
    if len(set(run_ids)) != len(run_ids):
        raise InputError("two result files share a run id; each pass runs once")
    runs = [run for result in results for run in task_runs(result)]
    named = {"sources": list(sources), "run_ids": run_ids}
    by_pass = metrics.strict_success_by_pass(runs)
    tables: list[dict[str, Any]] = [
        {"id": "strict_success", **named, "by_pass": {key: value.as_json() for key, value in by_pass.items()}},
        {"id": "per_class", **named, "counts": metrics.per_class_counts(runs)},
        {"id": "failure_kinds", **named, "kinds": metrics.failure_kinds(runs)},
        {"id": "result_rows", **named, "passes": [result_rows(result) for result in results]},
    ]
    if len(results) >= 2:
        outcomes = metrics.outcomes_by_task(runs)
        rates = {key: value.rate for key, value in by_pass.items() if value.rate is not None}
        tables.append(
            {
                "id": "across_passes",
                **named,
                "clustered_rate": metrics.clustered_rate(outcomes, method=CLUSTER_METHOD).as_json(),
                "all_runs_share": metrics.all_runs_share(outcomes, runs_per_task=len(results)).as_json(),
                "strict_success_spread": metrics.spread(rates) if rates else None,
            }
        )
    seconds = {
        str(result["run_id"]): metrics.summary(
            [
                float(row["intake_seconds"])
                for row in result["tasks"]
                if isinstance(row.get("intake_seconds"), int | float)
            ],
            QUANTILE_METHOD,
        )
        for result in results
    }
    tables += [
        {"id": "intake_seconds", **named, "by_pass": seconds},
        {"id": "pacing", **named, "passes": pacing_table(results)},
        {"id": "budget_use", **named, **budget_table(results)},
        {"id": "spend", **named, "passes": spend_table(results)},
    ]
    return {"schema": SCHEMA, "sources": list(sources), "tables": tables}


def summary_lines(record: Mapping[str, Any]) -> list[str]:
    tables = {table["id"]: table for table in record["tables"]}
    lines = []
    for run_id, cell in tables["strict_success"]["by_pass"].items():
        lines.append(f"strict success {run_id}: {cell['successes']} of {cell['n']}")
    for entry in tables["pacing"]["passes"]:
        lines.append(f"pacing {entry['run_id']}: peak {entry['peak_per_minute']} of {entry['limit_per_minute']}/min")
    for entry in tables["spend"]["passes"]:
        stopped = f"; stopped: {entry['stopped']}" if entry["stopped"] else ""
        spent = f"{entry['window_total_usd']} of {entry['ceiling_usd']} USD"
        lines.append(f"spend {entry['run_id']}: window total {spent} since {entry['since']}{stopped}")
    flagged = tables["budget_use"]["flagged"]
    lines.append(f"budget use: {len(flagged)} case(s) above two thirds of a budget")
    lines += [f"  {case['run_id']} {case['task_id']}: {', '.join(case['above_two_thirds'])}" for case in flagged]
    if "t_gate_54" in record:
        lines.append(f"T-GATE-54 clause: {'passed' if record['t_gate_54']['passed'] else 'did not pass'}")
    return lines


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m evals.release.report_tables", description=__doc__.splitlines()[0])
    parser.add_argument("--result", type=Path, action="append", required=True, help="a scored harness result file")
    parser.add_argument("--out", type=Path, required=True, help="the new JSON file of the tables")
    parser.add_argument("--expect-tasks", type=int, help="judge the T-GATE-54 clause for this many tasks per pass")
    parser.add_argument("--rc-build", help="the release candidate's build id: other builds are flagged")
    args = parser.parse_args(argv)
    if args.out.exists():
        print("the output file exists; give a new path", file=sys.stderr)
        return 2
    try:
        loaded = [load_result(path) for path in args.result]
        record = build([result for result, _ in loaded], [source for _, source in loaded])
    except (InputError, metrics.MetricError) as error:
        print(f"the tables cannot be built: {error}", file=sys.stderr)
        return 2
    if args.rc_build:
        record["other_builds"] = [
            {"source": source["path"], "build_id": result.get("build_id")}
            for result, source in loaded
            if result.get("build_id") != args.rc_build
        ]
    if args.expect_tasks is not None:
        rows = next(table for table in record["tables"] if table["id"] == "result_rows")["passes"]
        record["t_gate_54"] = gate_54(rows, args.expect_tasks)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="ascii") as handle:
        handle.write(json.dumps(record, indent=2, sort_keys=True, ensure_ascii=True) + "\n")
    print("\n".join(summary_lines(record)))
    return 1 if "t_gate_54" in record and not record["t_gate_54"]["passed"] else 0


if __name__ == "__main__":
    sys.exit(main())
