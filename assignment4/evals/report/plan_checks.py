"""The planning loop on a pass of the result of record, and against the no-replan ablation (check T-PLAN-04).

T-PLAN-04 repeats T-PLAN-03 on the sealed set: in each of the three passes, at least 80 percent of the runs on the
tasks that need a revision by gold record a mismatch followed by a plan revision before the decision; s >= 1 and all
s successful runs on those tasks hold a plan-revised event before the decision; and the full system's strict success
on those tasks exceeds the no-replan ablation's; n and s per pass are stored with run ids.

The rule of one run is T-PLAN-03's, imported from ``deploy.m4_checks`` (``engaged`` and ``ENGAGEMENT_FLOOR``), never
rewritten: ``observe`` applies it to a case's exported rows and trace events, in the shapes ``case_rows`` and
``case_events`` of that module return. Gold's ``needs_revision`` is read only after the passes, as the scoring does
(the caller passes it). ``from_m4_pass`` and ``from_m4_ablation`` read the per-task rows of the M4 development reports,
the only evidence these functions are checked against before the campaign. The tasks counted are the single-session
tasks the caller passes (specification 13.9: T-PLAN-04 counts the 120 single-session tasks only).

Pure functions: no database, model, network or file access. ``deploy.m4_checks`` imports only the standard library
and ``evals``/``deploy`` helpers at module level, and nothing under src/.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from deploy.m4_checks import ENGAGEMENT_FLOOR, engaged

PASSES = 3


@dataclass(frozen=True)
class PlanRun:
    """One run of one task: gold's needs_revision, strict success, and what its trace shows before the decision."""

    task_id: str
    needs_revision: bool
    strict_success: bool
    engaged: bool
    revised: bool
    case_id: str | None = None
    run_id: str | None = None


def observe(
    task_id: str,
    *,
    needs_revision: bool,
    strict_success: bool,
    rows: Mapping[str, Any] | None,
    events: Sequence[Mapping[str, Any]],
    case_id: str | None = None,
    run_id: str | None = None,
) -> PlanRun:
    """The run of one task under T-PLAN-03's rule; a task with no case (rows None) engaged nothing."""
    if rows is None:
        return PlanRun(task_id, needs_revision, strict_success, False, False, case_id, run_id)
    after_mismatch, revised = engaged(rows, events)
    return PlanRun(task_id, needs_revision, strict_success, after_mismatch, revised, case_id, run_id)


def pass_verdict(runs: Sequence[PlanRun], floor: float = ENGAGEMENT_FLOOR) -> dict[str, object]:
    """The T-PLAN-04 conditions of one pass on its tasks that need a revision."""
    cohort = [run for run in runs if run.needs_revision]
    ids = [run.task_id for run in cohort]
    if len(set(ids)) != len(ids):
        raise ValueError("a task runs twice in one pass")
    engaged_runs = sum(1 for run in cohort if run.engaged)
    successes = [run for run in cohort if run.strict_success]
    engagement = engaged_runs / len(cohort) if cohort else 0.0
    return {
        "n": len(cohort),
        "runs_engaged": engaged_runs,
        "engagement": engagement,
        "engagement_floor": floor,
        "s": len(successes),
        "successes": [
            {"task": run.task_id, "revision_before_decision": run.revised, "run_id": run.run_id} for run in successes
        ],
        "run_ids": sorted({run.run_id for run in cohort if run.run_id}),
        "passed": bool(cohort) and engagement >= floor and bool(successes) and all(run.revised for run in successes),
    }


def ablation_verdict(full: Sequence[PlanRun], ablation: Sequence[PlanRun]) -> dict[str, object]:
    """Strict success of the full system against the no-replan ablation on the same tasks that need a revision."""
    full_cohort = {run.task_id: run for run in full if run.needs_revision}
    ablation_cohort = {run.task_id: run for run in ablation if run.needs_revision}
    problems: list[str] = []
    if set(full_cohort) != set(ablation_cohort):
        problems.append("the ablation did not run exactly the full system's tasks that need a revision")
    shared = sorted(set(full_cohort) & set(ablation_cohort))
    full_successes = sum(1 for task in shared if full_cohort[task].strict_success)
    ablation_successes = sum(1 for task in shared if ablation_cohort[task].strict_success)
    revised_in_ablation = [task for task in shared if ablation_cohort[task].revised]
    if revised_in_ablation:
        problems.append("an ablation run holds a plan revision: " + ", ".join(revised_in_ablation))
    return {
        "tasks": len(shared),
        "full_strict_successes": full_successes,
        "ablation_strict_successes": ablation_successes,
        "problems": problems,
        "passed": bool(shared) and not problems and full_successes > ablation_successes,
    }


def t_plan_04(
    passes: Mapping[str, Sequence[PlanRun]],
    ablation_passes: Mapping[str, Sequence[PlanRun]],
    expected_passes: int = PASSES,
    floor: float = ENGAGEMENT_FLOOR,
) -> dict[str, object]:
    """Every condition of T-PLAN-04 over the passes of the full system, each paired with the ablation's same pass."""
    by_pass: dict[str, object] = {}
    passed = len(passes) == expected_passes and set(passes) == set(ablation_passes)
    for pass_id in sorted(passes):
        verdict = pass_verdict(passes[pass_id], floor)
        comparison = ablation_verdict(passes[pass_id], ablation_passes[pass_id]) if pass_id in ablation_passes else None
        by_pass[pass_id] = {"loop": verdict, "against_ablation": comparison}
        passed = passed and bool(verdict["passed"]) and comparison is not None and bool(comparison["passed"])
    return {
        "check": "T-PLAN-04",
        "expected_passes": expected_passes,
        "passes": by_pass,
        "passed": passed,
    }


def from_m4_pass(report: Mapping[str, Any], run_id: str | None = None) -> list[PlanRun]:
    """The runs of an M4 exit-pass report (its per-task rows and its T-PLAN-03 successes), development evidence."""
    revised_by_task = {
        item["task"]: bool(item["revision_before_decision"]) for item in report["checks"]["T-PLAN-03"]["successes"]
    }
    runs: list[PlanRun] = []
    for row in report["tasks"]:
        needs = bool(row.get("needs_revision"))
        engaged_run = bool(row.get("engaged"))
        task = str(row["task"])
        runs.append(
            PlanRun(
                task,
                needs,
                bool(row.get("strict_success")),
                engaged_run,
                revised_by_task.get(task, engaged_run),
                row.get("case"),
                run_id,
            )
        )
    return runs


def from_m4_ablation(report: Mapping[str, Any], run_id: str | None = None) -> list[PlanRun]:
    """The runs of an M4 ablation report: every task there needs a revision; a plan-revised event counts as revised."""
    return [
        PlanRun(
            str(row["task"]),
            True,
            bool(row["strict_success"]),
            False,
            int(row.get("plan_revised_events", 0)) > 0,
            row.get("case"),
            run_id,
        )
        for row in report["tasks"]
    ]
