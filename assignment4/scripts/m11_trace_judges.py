"""The M11 judges that read the kept case traces: T-PLAN-04 and T-RAG-05 (run through scripts/m11_judges.py).

A case trace is desk's trace panel as ``/cases/<id>/trace.json`` serves it (desk.tracepanel.panel_columns), kept by
the campaign runner at ``<traces>/<run_id>.json`` for each delivered case, bare or in the runner's wrapper (schema
``a4-campaign-trace/1``: ``run_id`` and ``case_id``, which must be the row's, and the panel under ``trace``). A
delivered row of the cohort without its trace fails the judge; a trace that is not a panel is unreadable input.

Trace fields read (the runner's traces can be checked against this list):

- T-PLAN-04: ``columns.Plan``, ``columns.Expectation``, ``columns.Verification`` and ``columns.Revision``, each a list
  of ``{phase, plan_version, node}`` in time order; and ``interrupts`` (only whether the list is empty). The order of
  T-PLAN-03's rule across columns is rebuilt from plan versions (evals.report.plan_checks.panel_case states how).
- T-RAG-05: ``interrupts`` (a case that lists one reached an approval request, so its final decision is judged), and
  ``guardrails[]`` entries' ``rule`` and ``detail``: the final-needs record (rule ``RULE_UNCITED_FINAL``, detail the
  JSON object of desk.retrieval.loop: ``loop_id``, ``decision``, ``final_needs`` with ``need_id``, ``kind`` and
  ``params``, ``required_sections``, ``cited`` with ``need_id`` and ``section_id``, ``missing``), and the coverage
  events (rule ``RULE_COVERAGE``, detail of desk.retrieval.subgraph: ``loop_id``, ``covered`` need to section id,
  ``verdicts`` with ``need``, ``section_id`` and ``verified``).

plan-04 (T-PLAN-04): the FULL-T rows (single-session tasks only, specification 13.9) and the ABL-PLAN rows of each
pass; gold's ``needs_revision`` from ``<gold_dir>/<unit_id>.json``, read after the passes; each run judged by
plan_checks.observe (T-PLAN-03's rule, imported from deploy.m4_checks) on the panel; an ablation run counts as
revised when its panel holds any plan_revised event; plan_checks.t_plan_04 gives the verdict with n, s and the run ids
per pass.

rag-05 (T-RAG-05), per pass over the delivered rows of one configuration (FULL-T by default): for each case with an
approval request, its newest final-needs record. Every section that the record cites must carry a verified verdict of
the citation verifier in the coverage events of the record's loop (m of m, m above 0); every decision other than a
hold must leave no need uncited and its record must list none missing; each hold must list exactly its uncited needs;
the pass must hold at least one hold and one other decision (deploy.m5_checks applies the same to the development
run). Which needs are uncited is decided by deploy.m5_checks.uncited_needs, the rule of T-RAG-04, imported. Two
limits, stated in the result: the verdicts are those the verifier gave during the run, as the trace recorded them,
not a re-run of the verifier against the database; and the needs are those the record holds, which code computed at
the decision, not needs recomputed from the stored facts.

Standard library and the repository's own modules only; no model call, network or database.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parent
ASSIGNMENT_ROOT = SCRIPTS.parent
for _entry in (ASSIGNMENT_ROOT, SCRIPTS):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))

import m11_inputs as inputs  # noqa: E402

from deploy import m5_checks  # noqa: E402
from evals.harness.campaign_rows import CampaignRow  # noqa: E402
from evals.report import plan_checks  # noqa: E402

FULL_T, ABL_PLAN = "FULL-T", "ABL-PLAN"
PASSES = ("1", "2", "3")
# The rules of the guardrail events that T-RAG-05 reads: desk.retrieval.loop.RULE_UNCITED_FINAL and
# desk.retrieval.subgraph.RULE_COVERAGE (tests/test_m11_trace_judges.py keeps them equal where desk imports).
RULE_UNCITED_FINAL = "a final evidence need without a verified citation blocks every decision but a hold"
RULE_COVERAGE = "a need counts as covered only when its proposed citation passes the citation verifier"
PLAN_FIELDS = (
    "columns.Plan[].phase, plan_version, node",
    "columns.Expectation[].phase, plan_version, node",
    "columns.Verification[].phase, plan_version, node",
    "columns.Revision[].phase, plan_version, node",
    "interrupts (empty or not)",
)
RAG_FIELDS = (
    "interrupts (empty or not)",
    "guardrails[].rule",
    "guardrails[].detail (JSON) of RULE_UNCITED_FINAL: loop_id, decision, final_needs, required_sections, cited,"
    " missing",
    "guardrails[].detail (JSON) of RULE_COVERAGE: loop_id, covered, verdicts[].need, section_id, verified",
)
ORDER_RULE = (
    "the panel holds no time per event: across columns, a plan created or revised at version v precedes every other"
    " event of version v, which precedes version v + 1; the decision is the first approval request (an interrupt),"
    " at the first mismatch that the decision_read node recorded, or after every event when there is none"
)
R5_VERIFIED = "T-RAG-05 every citation of a final decision carries a verified verdict of the citation verifier"
R5_RECORD = "T-RAG-05 every decided case has a readable record of its final needs"
R5_CITED = "T-RAG-05 every decision other than a hold has a verified citation for each evidence need"
R5_HOLDS = "T-RAG-05 each hold lists its uncited needs"


def _by_pass(rows: Sequence[CampaignRow], configuration: str) -> dict[str, list[CampaignRow]]:
    grouped: dict[str, list[CampaignRow]] = {}
    for row in rows:
        if row.configuration == configuration and row.delivered and row.session is None:
            grouped.setdefault(str(row.pass_number), []).append(row)
    return grouped


# T-PLAN-04 ------------------------------------------------------------------------------------------------------


def plan_run(row: CampaignRow, panel: Mapping[str, Any] | None, needs_revision: bool, ablation: bool) -> Any:
    """One run under T-PLAN-03's rule on its trace panel; an ablation run is revised when any revision shows."""
    case_rows, events = plan_checks.panel_case(panel) if panel is not None else (None, [])
    observed = plan_checks.observe(
        row.unit_id,
        needs_revision=needs_revision,
        strict_success=bool(row.strict_success),
        rows=case_rows,
        events=events,
        case_id=row.case_id,
        run_id=row.run_id,
    )
    if ablation and panel is not None:
        observed = replace(observed, revised=plan_checks.panel_revisions(panel) > 0)
    return observed


def plan_04(rows: Sequence[CampaignRow], traces: Path, gold_dir: Path) -> dict[str, Any]:
    """The T-PLAN-04 judgment from the FULL-T and ABL-PLAN rows, their traces and gold's needs_revision."""
    repeated = inputs.repeated_runs(rows)
    if repeated:
        return {"schema": "a4-m11-plan-04/1", "check": "T-PLAN-04", "problems": repeated, "passed": False}
    full, ablation = _by_pass(rows, FULL_T), _by_pass(rows, ABL_PLAN)
    units = {row.unit_id for listed in (*full.values(), *ablation.values()) for row in listed}
    gold = inputs.read_gold(gold_dir, units)
    problems: list[str] = []
    needs: dict[str, bool] = {}
    for unit, labels in gold.items():
        value = labels.get("needs_revision")
        if not isinstance(value, bool):
            raise inputs.InputError(f"the gold file of {unit} has no boolean needs_revision")
        needs[unit] = value
    runs: dict[str, dict[str, list[Any]]] = {"full": {}, "ablation": {}}
    for side, grouped in (("full", full), ("ablation", ablation)):
        for pass_id, listed in sorted(grouped.items()):
            for row in listed:
                panel = inputs.read_trace(traces, row.run_id, row.case_id)
                if panel is None:
                    problems.append(f"{row.configuration} run {row.run_id} has no kept trace")
                run = plan_run(row, panel, needs[row.unit_id], side == "ablation")
                runs[side].setdefault(pass_id, []).append(run)
    verdict = plan_checks.t_plan_04(runs["full"], runs["ablation"])
    return {
        "schema": "a4-m11-plan-04/1",
        "check": "T-PLAN-04",
        "configurations": {"full": FULL_T, "ablation": ABL_PLAN},
        "tasks": "the single-session tasks only (specification 13.9)",
        "trace_fields": list(PLAN_FIELDS),
        "order_rule": ORDER_RULE,
        "verdict": verdict,
        "problems": problems,
        "passed": bool(verdict["passed"]) and not problems,
    }


# T-RAG-05 -------------------------------------------------------------------------------------------------------


def _detail(entry: Mapping[str, Any]) -> dict[str, Any] | None:
    return m5_checks.detail_of({"payload": {"detail": entry.get("detail")}})


def case_evidence(panel: Mapping[str, Any]) -> tuple[dict[str, Any] | None, list[dict[str, Any]], bool]:
    """The newest final-needs record of a case, the coverage details, and whether a record was unreadable."""
    record: dict[str, Any] | None = None
    unreadable = False
    coverage: list[dict[str, Any]] = []
    for entry in panel["guardrails"]:
        rule = entry.get("rule")
        if rule == RULE_UNCITED_FINAL:
            detail = _detail(entry)
            unreadable = detail is None
            record = detail
        elif rule == RULE_COVERAGE:
            detail = _detail(entry)
            if detail is not None:
                coverage.append(detail)
    return record, coverage, unreadable


def verified_verdicts(loop_id: str, coverage: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """The verified verdicts of one loop: each verdict marked verified, and each covered need (covered only after
    the verifier passed its citation; a long detail keeps its covered map when its verdicts are cut)."""
    found: list[dict[str, Any]] = []
    for detail in coverage:
        if str(detail.get("loop_id")) != loop_id:
            continue
        for verdict in detail.get("verdicts") or []:
            if isinstance(verdict, Mapping) and verdict.get("verified") is True and verdict.get("section_id"):
                found.append({"need": verdict.get("need"), "section_id": str(verdict["section_id"]), "verified": True})
        covered = detail.get("covered")
        for need, section in covered.items() if isinstance(covered, Mapping) else []:
            found.append({"need": need, "section_id": str(section), "verified": True})
    return found


def judge_case(record: Mapping[str, Any], coverage: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """One decision's citations and needs under T-RAG-04's rule (deploy.m5_checks.uncited_needs)."""
    loop_id = str(record.get("loop_id"))
    verdicts = verified_verdicts(loop_id, coverage)
    verified = {verdict["section_id"] for verdict in verdicts}
    cited_entries = [entry for entry in record.get("cited") or [] if isinstance(entry, Mapping)]
    cited = sorted({str(entry.get("section_id")) for entry in cited_entries})
    citations = [{"section_id": s, "in_final_decision": True, "reverified": s in verified} for s in cited]
    needs = [dict(need) for need in record.get("final_needs") or [] if isinstance(need, Mapping)]
    rounds = [{"loop_id": loop_id, "needs": needs, "verdicts": verdicts}]
    uncited = m5_checks.uncited_needs(dict(record), needs, citations, rounds)
    return {
        "hold": record.get("decision") == "hold",
        "citations": len(cited),
        "unverified": [s for s in cited if s not in verified],
        "needs": len(needs),
        "uncited": uncited,
        "missing": record.get("missing"),
    }


def rag_pass(rows: Sequence[CampaignRow], traces: Path) -> tuple[list[dict[str, Any]], list[str], dict[str, Any]]:
    """The four T-RAG-05 criteria of one pass, the missing traces, and the counts."""
    verified_problems: list[str] = []
    record_problems: list[str] = []
    cited_problems: list[str] = []
    hold_problems: list[str] = []
    missing_traces: list[str] = []
    m = unverified = decisions = holds = undecided = 0
    for row in sorted(rows, key=lambda item: item.run_id):
        panel = inputs.read_trace(traces, row.run_id, row.case_id)
        if panel is None:
            missing_traces.append(f"run {row.run_id} has no kept trace")
            continue
        if not panel["interrupts"]:
            undecided += 1
            continue
        record, coverage, unreadable = case_evidence(panel)
        where = f"{row.unit_id} (run {row.run_id})"
        if record is None:
            record_problems.append(
                f"{where}: {'its record is not readable' if unreadable else 'no record of its final needs'}"
            )
            continue
        case = judge_case(record, coverage)
        decisions += 1
        m += case["citations"]
        unverified += len(case["unverified"])
        verified_problems += [f"{where}: citation of section {s} has no verified verdict" for s in case["unverified"]]
        if case["hold"]:
            holds += 1
            missing = case["missing"]
            if not isinstance(missing, Mapping) or set(missing) != set(case["uncited"]):
                hold_problems.append(
                    f"{where}: it lists {sorted(missing or {})}, and {sorted(case['uncited'])} are uncited"
                )
        else:
            cited_problems += [f"{where}: {need} is uncited: {reason}" for need, reason in case["uncited"].items()]
            if case["missing"] != {}:
                cited_problems.append(f"{where}: its record says that needs are uncited")
    if m == 0:
        verified_problems.append("the pass holds no citation of a final decision")
    if decisions == holds:
        cited_problems.append("the pass holds no decision other than a hold")
    if holds == 0:
        hold_problems.append("the pass holds no hold")
    counts = {
        "m": m,
        "verified": m - unverified,
        "decisions": decisions,
        "holds": holds,
        "cases_without_request": undecided,
        "run_ids": sorted(row.run_id for row in rows),
    }
    criteria = [
        m5_checks.criterion(R5_VERIFIED, "m of m, m above 0", counts, verified_problems),
        m5_checks.criterion(R5_RECORD, "one readable record per decided case", counts, record_problems),
        m5_checks.criterion(R5_CITED, "0 needs uncited", counts, cited_problems),
        m5_checks.criterion(R5_HOLDS, "the listed needs of each hold are its uncited needs", counts, hold_problems),
    ]
    return criteria, missing_traces, counts


def rag_05(rows: Sequence[CampaignRow], traces: Path, configuration: str = FULL_T) -> dict[str, Any]:
    """The T-RAG-05 judgment of the three passes of one configuration from its traces."""
    repeated = inputs.repeated_runs(rows)
    if repeated:
        return {"schema": "a4-m11-rag-05/1", "check": "T-RAG-05", "problems": repeated, "passed": False}
    grouped = _by_pass(rows, configuration)
    problems = [f"{configuration} has no delivered run in pass {p}" for p in PASSES if p not in grouped]
    by_pass: dict[str, Any] = {}
    for pass_id, listed in sorted(grouped.items()):
        criteria, missing, counts = rag_pass(listed, traces)
        problems += missing
        by_pass[pass_id] = {"counts": counts, "criteria": criteria, "passed": all(c["passed"] for c in criteria)}
    passed = not problems and bool(by_pass) and all(item["passed"] for item in by_pass.values())
    return {
        "schema": "a4-m11-rag-05/1",
        "check": "T-RAG-05",
        "configuration": configuration,
        "trace_fields": list(RAG_FIELDS),
        "limits": [
            "the verifier's verdicts are those recorded in the trace during the run, not a re-run against the database",
            "the evidence needs are those of each final-needs record, as code computed them at the decision",
        ],
        "passes": by_pass,
        "problems": problems,
        "passed": passed,
    }
