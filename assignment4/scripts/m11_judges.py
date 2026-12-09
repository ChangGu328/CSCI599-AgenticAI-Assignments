"""The M11 judges over the campaign's rows files, manifest and case traces (checks T-EVAL-02, T-EVAL-07, T-GATE-57,
T-PLAN-04, T-RAG-05 and T-MEM-16; ADR 0181 names every method used).

Commands (from the assignment directory; ``--rows`` is repeatable and every file is read whole)::

    python3 scripts/m11_judges.py eval-02 --manifest M --rows R [--rows R ...] --claimed ABL-PLAN [--claimed ...] \\
        [--expect-tasks 120] [--traces DIR] --out OUT
    python3 scripts/m11_judges.py tables --manifest M --rows R ... [--subset CONFIG LABEL IDS] ... --out OUT
    python3 scripts/m11_judges.py tokens --manifest M --rows R ... [--model-calls FILE] [--expect-sessions 360] \\
        --out OUT
    python3 scripts/m11_judges.py plan-04 --rows R ... --traces DIR --gold-dir DIR --out OUT
    python3 scripts/m11_judges.py rag-05 --rows R ... --traces DIR [--configuration FULL-T] --out OUT
    python3 scripts/m11_judges.py mem-16 --manifest M --rows R ... --sequence-result F [--sequence-result F ...] \\
        [--minimum 30] --out OUT

eval-02 (T-EVAL-02, the result of record is complete): a campaign manifest (kind ``campaign``); FULL-T names the
expected number of distinct tasks (120) on the deployed topology and every FULL-T row ran deployed; BASE runs FULL-T's
tasks; BASE and each claimed ablation (``--claimed``, configuration ids) are in the manifest; every configuration of
the manifest has its passes full (each pass delivers every unit, and every session of a sequence, once); every row
belongs to a configuration, pass and unit of the manifest; every delivered row carries its build id, model id (not
for the rules-only baseline, which calls no model), run id and start time, its configuration's wiring, set label
and per-pass concurrency, and images equal to its configuration's images, all of them release-candidate images (the
build is judged by its digests; a row's revision is the serving revision's name); every delivered row but the
baseline's rests on live model calls (usage with one call or more); no run is repeated; with ``--traces``, every
delivered full-system row has a kept trace (it reached the deployed ingress).

tables (T-EVAL-07, with the spreads of T-EVAL-13): the result tables of ADR 0181 from the rows: FULL-T strict success
per pass (s of n, Wilson), the 3-of-3 share, the pooled rate (cluster_robust) with the cluster_bootstrap sensitivity
figure (10000 resamples, seed 0), per-class counts, failure kinds and fallback runs, the spread across passes; FULL-T
against BASE and each ablation on the same tasks in the same pass, each naming its mode, with any ``--subset``
(a JSON array of task ids; the primary subsets of ADR 0181 item 2); latency median and 95th percentile (nearest rank)
per pass, or of pass 1 only when the manifest gives a later pass a higher concurrency; tokens and cost per session per
pass; FULL-S per session, labelled apart; the undelivered tasks; and the rows of a build other than the release
candidate, flagged. The tables pass their own lint: every interval names a method of ADR 0181 and per-class figures
are counts with n.

tokens (T-GATE-57): tokens.session_tokens with count_failed_attempts=True, include_vendor_agents=False and
quantile_method="nearest_rank" over the delivered FULL-T sessions; every expected session (passes times FULL-T tasks,
360) is counted or listed with its reason, and the run ids are given. The model calls come from ``--model-calls`` (an
export of telemetry.model_calls rows: a JSON array, or JSON Lines when the name ends in .jsonl), whose per-case sums
must equal the rows' usage; without it they come from the rows' usage, which holds per-case sums, not per-call
records: each case becomes one aggregate record of its input and output tokens and its list-price cost (every attempt
counted, failed ones included), and each session's ``calls`` is the row's model_calls. The vendor agents' tokens are
their own line, never added to the desk's figure; FULL-S, when its rows are given, is its own block.

plan-04, rag-05: see scripts/m11_trace_judges.py, which also names every trace field they read.

mem-16 (T-MEM-16): FULL-S and ABL-MEM in the manifest, on the same sequences, at least ``--minimum`` of them; three
complete passes of each (sessions 1 and 2 of every sequence delivered once per pass) with build, model and run ids on
every delivered row; the manifest's seal event is in the ledger before the first sequence run; session-2 strict
success per pass for both (Wilson) and the difference on the same sequences in the same pass, pooled over the passes
(cluster_robust, clustered by sequence) higher with memory than without; and no ablated session-2 plan names a memory
fact id. Plans are not in the rows or the trace panel, so the last clause reads the harness's sequence results
(``--sequence-result``, schema a4-sequence-result/1, ``scores.sequences[].session_2.case_id`` and
``recall_checks.session_2_plan_names_a_memory_fact``), joined to the ABL-MEM session-2 rows by case id; a row without
a read-back fails it.

Every command writes its result JSON once to a new file and exits 0 when the check passes, 1 when it fails and 2 when
an input is unreadable or the output file exists. Standard library and the repository's own modules only; no model
call, network or database.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

SCRIPTS = Path(__file__).resolve().parent
ASSIGNMENT_ROOT = SCRIPTS.parent
for _entry in (ASSIGNMENT_ROOT, SCRIPTS):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))

import m11_inputs as inputs  # noqa: E402
import m11_trace_judges as trace_judges  # noqa: E402
from m11_inputs import InputError  # noqa: E402

from evals.harness import campaign, campaign_rows  # noqa: E402
from evals.harness.campaign_rows import CampaignRow  # noqa: E402
from evals.report import metrics, tokens  # noqa: E402

PASSES = ("1", "2", "3")
FULL_T, FULL_S, BASE, ABL_MEM = "FULL-T", "FULL-S", "BASE", "ABL-MEM"
# Identifiers every delivered row carries (the baseline names no model; a row's revision is the serving revision,
# such as a Cloud Run revision name, so the build is judged by its image digests).
IDENTIFIERS = ("build_id", "model_id", "run_id", "started_utc")
EXPECTED_TASKS = 120
EXPECTED_SESSIONS = 360
BOOTSTRAP_RESAMPLES = 10_000
BOOTSTRAP_SEED = 0
INTERVAL_METHODS = (
    "wilson",
    "cluster_robust",
    f"cluster_bootstrap(resamples={BOOTSTRAP_RESAMPLES}, seed={BOOTSTRAP_SEED})",
)
SEQUENCE_RESULT_SCHEMA = "a4-sequence-result/1"
MEMORY_MINIMUM = 30


def criterion(name: str, problems: Sequence[str], observed: object = None) -> dict[str, Any]:
    return {"name": name, "observed": observed, "problems": list(problems), "passed": not problems}


def verdict(criteria: Sequence[Mapping[str, Any]]) -> bool:
    return bool(criteria) and all(item["passed"] is True for item in criteria)


def _of(rows: Iterable[CampaignRow], configuration: str, delivered: bool = True) -> list[CampaignRow]:
    return [row for row in rows if row.configuration == configuration and row.delivered == delivered]


def _pass_problems(
    configuration: campaign.Configuration, rows: Sequence[CampaignRow]
) -> tuple[list[str], dict[str, Any]]:
    """Whether each pass of a configuration delivered every unit (and session) once, and the counts per pass."""
    expected = inputs.expected_keys(configuration)
    problems: list[str] = []
    counts: dict[str, Any] = {}
    for number in range(1, configuration.passes + 1):
        delivered = [(row.unit_id, row.session) for row in rows if row.pass_number == number and row.delivered]
        got = set(delivered)
        missing = sorted(f"{unit}#s{session}" if session else unit for unit, session in expected - got)
        extra = sorted(f"{unit}#s{session}" if session else unit for unit, session in got - expected)
        counts[str(number)] = {"expected": len(expected), "delivered": len(delivered), "missing": len(missing)}
        if missing:
            problems.append(f"{configuration.id} pass {number} lacks {len(missing)}: {inputs.named(missing)}")
        if extra:
            problems.append(
                f"{configuration.id} pass {number} ran units the manifest does not name: {inputs.named(extra)}"
            )
    return problems, counts


def _undelivered(rows: Iterable[CampaignRow]) -> list[dict[str, Any]]:
    return [
        {
            "configuration": row.configuration,
            "pass": row.pass_number,
            "unit_id": row.unit_id,
            "session": row.session,
            "run_id": row.run_id,
            "resumption": row.resumption,
        }
        for row in rows
        if not row.delivered
    ]


# T-EVAL-02 ------------------------------------------------------------------------------------------------------


def eval_02(
    manifest: campaign.Manifest,
    document: Mapping[str, Any],
    rows: Sequence[CampaignRow],
    claimed: Sequence[str],
    *,
    expect_tasks: int = EXPECTED_TASKS,
    traces: Path | None = None,
) -> dict[str, Any]:
    """The T-EVAL-02 judgment of a campaign's manifest and rows."""
    configurations = manifest.configurations
    candidate = document["release_candidate"]
    images = inputs.rc_images(document)
    criteria: list[dict[str, Any]] = []

    kind = [] if manifest.kind == "campaign" else [f"the manifest is a {manifest.kind}, not the campaign"]
    criteria.append(criterion("the manifest is the campaign's (kind campaign, the sealed set)", kind, manifest.kind))

    full = configurations.get(FULL_T)
    found: list[str] = []
    if full is None:
        found.append("the manifest has no FULL-T")
    else:
        if full.unit != "task" or len(full.unit_ids) != expect_tasks:
            found.append(f"FULL-T names {len(full.unit_ids)} {full.unit} units, not {expect_tasks} tasks")
        if full.topology != "deployed":
            found.append("FULL-T does not run on the deployed topology")
        found += [
            f"FULL-T row {row.run_id} ran on {row.topology}"
            for row in rows
            if row.configuration == FULL_T and row.topology != "deployed"
        ]
    criteria.append(criterion(f"FULL-T is {expect_tasks} distinct tasks on the deployed topology", found))

    found = []
    for config_id in (BASE, *claimed):
        if config_id not in configurations:
            found.append(f"the manifest has no {config_id}")
    base = configurations.get(BASE)
    if base is not None and full is not None and base.unit_ids != full.unit_ids:
        found.append("BASE does not run FULL-T's tasks")
    criteria.append(criterion("BASE and one ablation per claimed feature are in the manifest", found, sorted(claimed)))

    found = []
    passes: dict[str, Any] = {}
    for config_id, entry in sorted(configurations.items()):
        if entry.passes != campaign.PASSES["campaign"]:
            found.append(f"{config_id} has {entry.passes} passes")
        problems, passes[config_id] = _pass_problems(entry, _of(rows, config_id))
        found += problems
    criteria.append(criterion("every configuration has its three passes full", found, passes))

    found = []
    for row in rows:
        configuration = configurations.get(row.configuration)
        if configuration is None:
            found.append(f"row {row.run_id} names {row.configuration}, which the manifest does not have")
        elif not 1 <= row.pass_number <= configuration.passes:
            found.append(f"row {row.run_id} is of pass {row.pass_number}")
        elif row.unit_id not in configuration.unit_ids:
            found.append(f"row {row.run_id} runs {row.unit_id}, which {row.configuration} does not name")
    criteria.append(criterion("every row is of a configuration, pass and unit of the manifest", found))

    found = []
    for row in rows:
        configuration = configurations.get(row.configuration)
        if not row.delivered or configuration is None:
            continue
        expected = dict(configuration.images)
        if dict(row.images) != expected:
            found.append(f"row {row.run_id}: its images are not {row.configuration}'s")
        found += [
            f"row {row.run_id}: image {s} is not a release-candidate image"
            for s, d in row.images.items()
            if images.get(s) != d
        ]
    criteria.append(criterion("every delivered row ran its configuration's release-candidate images", found, images))

    found = []
    for row in rows:
        configuration = configurations.get(row.configuration)
        if not row.delivered or configuration is None:
            continue
        # The rules-only baseline calls no model, so its rows name no model.
        names = ("build_id", "run_id", "started_utc") if row.configuration == BASE else IDENTIFIERS
        lacking = [name for name in names if not getattr(row, name)]
        if lacking:
            found.append(f"row {row.run_id} lacks {', '.join(lacking)}")
        if row.wiring != configuration.wiring:
            found.append(f"row {row.run_id} ran wiring {row.wiring}, not {configuration.wiring}")
        if row.set_label != manifest.set_label:
            found.append(f"row {row.run_id} is of set {row.set_label}")
        within = 1 <= row.pass_number <= len(configuration.concurrency)
        if within and row.concurrency != configuration.concurrency[row.pass_number - 1]:
            found.append(f"row {row.run_id} ran at concurrency {row.concurrency}")
    criteria.append(
        criterion("every delivered row carries build, model and run ids, its date, the RC commit and its wiring", found)
    )

    found = [
        f"row {row.run_id} ({row.configuration}) records no model call"
        for row in rows
        if row.delivered and row.configuration != BASE and (row.usage is None or row.usage.model_calls < 1)
    ]
    criteria.append(criterion("every delivered row but the baseline's rests on live model calls", found))

    criteria.append(criterion("no run is repeated", inputs.repeated_runs(rows)))

    not_checked: list[str] = []
    if traces is None:
        not_checked.append("full-system rows trace to the release candidate's ingress (no --traces)")
    else:
        found = [
            f"full-system row {row.run_id} has no kept trace"
            for row in rows
            if row.delivered
            and row.configuration in campaign.FULL_SYSTEM
            and not (traces / f"{row.run_id}.json").is_file()
        ]
        criteria.append(criterion("every delivered full-system row has a kept trace from the deployed ingress", found))
    return {
        "schema": "a4-m11-eval-02/1",
        "check": "T-EVAL-02",
        "campaign_id": manifest.campaign_id,
        "manifest_sha256": manifest.sha256,
        "release_candidate": {"commit": candidate["commit"], "tag": candidate["tag"], "images": images},
        "models": dict(document["models"]),
        "claimed": sorted(claimed),
        "rows": len(rows),
        "delivered": sum(1 for row in rows if row.delivered),
        "undelivered": _undelivered(rows),
        "criteria": criteria,
        "not_checked": not_checked,
        "passed": verdict(criteria),
    }


# Shared figures -------------------------------------------------------------------------------------------------


def task_tables(runs: Sequence[metrics.TaskRun], passes: int = 3) -> dict[str, Any]:
    """Strict success per pass (Wilson), the every-pass share, the pooled rate with both clustered intervals,
    per-class counts, failure kinds and the spread across passes (ADR 0181 items 3 to 7 and 13)."""
    if not runs:
        return {"runs": 0}
    by_pass = metrics.strict_success_by_pass(runs)
    outcomes = metrics.outcomes_by_task(runs)
    rates = {pass_id: share.rate for pass_id, share in by_pass.items() if share.rate is not None}
    return {
        "runs": len(runs),
        "strict_success_by_pass": {pass_id: share.as_json() for pass_id, share in by_pass.items()},
        "all_passes_share": metrics.all_runs_share(outcomes, passes).as_json(),
        "pooled": {
            "primary": metrics.clustered_rate(outcomes, method="cluster_robust").as_json(),
            "sensitivity": {
                "label": "sensitivity figure, not the primary interval (ADR 0181 item 5)",
                **metrics.clustered_rate(
                    outcomes, method="cluster_bootstrap", resamples=BOOTSTRAP_RESAMPLES, seed=BOOTSTRAP_SEED
                ).as_json(),
            },
        },
        "per_class": metrics.per_class_counts(runs),
        "failure_kinds": metrics.failure_kinds(runs),
        "spread": metrics.spread(rates) if rates else None,
    }


def comparison(
    full: Sequence[metrics.TaskRun], other: Sequence[metrics.TaskRun], only: frozenset[str] | None = None
) -> dict[str, Any]:
    """The full system against another configuration on the tasks both ran in the same pass (ADR 0181 item 8)."""
    by_pass: dict[str, Any] = {}
    for pass_id in sorted({run.pass_id for run in other}):
        mine = {run.task_id: run for run in full if run.pass_id == pass_id}
        theirs = {run.task_id: run for run in other if run.pass_id == pass_id}
        shared = sorted(set(mine) & set(theirs) & (only if only is not None else set(theirs)))
        first = metrics.proportion(sum(mine[task].success for task in shared), len(shared))
        second = metrics.proportion(sum(theirs[task].success for task in shared), len(shared))
        by_pass[pass_id] = {
            "tasks": len(shared),
            "full": first.as_json(),
            "other": second.as_json(),
            "difference": metrics.rate_difference(first, second),
            "other_without_full_run": sorted(set(theirs) - set(mine)),
        }
    differences = {p: item["difference"] for p, item in by_pass.items() if item["difference"] is not None}
    return {"by_pass": by_pass, "difference_spread": metrics.spread(differences) if differences else None}


def mode_of(configuration: campaign.Configuration | None, config_id: str) -> str:
    if configuration is None:
        return f"{config_id} (not in the manifest)"
    kind = "full system, live" if config_id in campaign.FULL_SYSTEM else "baseline" if config_id == BASE else "ablation"
    return f"{kind}: wiring {configuration.wiring}, topology {configuration.topology}"


def latency(rows: Sequence[CampaignRow], configuration: campaign.Configuration | None) -> dict[str, Any]:
    """End-to-end latency per pass (nearest rank), or of pass 1 only when a later pass ran at a higher concurrency."""
    concurrency = configuration.concurrency if configuration is not None else ()
    pass_one_only = bool(concurrency) and any(value > concurrency[0] for value in concurrency[1:])
    numbers = sorted({row.pass_number for row in rows})
    used = [n for n in numbers if not pass_one_only or n == 1]
    by_pass: dict[str, Any] = {}
    for number in used:
        listed = [row for row in rows if row.pass_number == number]
        values = [row.latency_seconds for row in listed if row.latency_seconds is not None]
        by_pass[str(number)] = {
            **metrics.summary(values, inputs.QUANTILE_METHOD),
            "runs_without_final_decision": len(listed) - len(values),
            "concurrency_of_rows": sorted({row.concurrency for row in listed}),
        }
    medians = {p: item["median"] for p, item in by_pass.items() if item["median"] is not None}
    p95 = {p: item["quantiles"][1]["value"] for p, item in by_pass.items() if item["median"] is not None}
    return {
        "definition": "end-to-end seconds per session, intake to the final decision (ADR 0181 item 9)",
        "quantile_method": inputs.QUANTILE_METHOD,
        "concurrency_by_pass": {str(i + 1): value for i, value in enumerate(concurrency)},
        "pass_1_only": pass_one_only,
        "by_pass": by_pass,
        "median_spread": metrics.spread(medians) if len(medians) > 1 else None,
        "p95_spread": metrics.spread(p95) if len(p95) > 1 else None,
    }


# Tokens ---------------------------------------------------------------------------------------------------------

ROW_USAGE_NOTE = (
    "the rows' usage holds per-case sums, not per-call records: each case is one aggregate record of its input and"
    " output tokens and list-price cost, every attempt counted, failed ones included; calls is the row's model_calls"
)


def _sessions(rows: Iterable[CampaignRow]) -> list[dict[str, str]]:
    return [
        {"case_id": str(row.case_id), "run_id": row.run_id, "task_id": row.unit_id, "pass_id": str(row.pass_number)}
        for row in rows
    ]


def usage_records(rows: Iterable[CampaignRow]) -> list[dict[str, Any]]:
    """One aggregate model-call record per case with a call, from its row's usage (the documented adaptation)."""
    return [
        {
            "case_id": row.case_id,
            "run_id": row.run_id,
            "payload": {
                "input_tokens": row.usage.input_tokens,
                "output_tokens": row.usage.output_tokens,
                "cost_usd": row.usage.cost_usd,
                "outcome": "aggregate",
            },
        }
        for row in rows
        if row.usage is not None and row.usage.model_calls > 0
    ]


def _listed(value: object) -> list[dict[str, Any]]:
    """A list of objects that tokens.session_tokens returns (its result is typed as plain objects)."""
    assert isinstance(value, list)
    return value


def session_figures(
    rows: Sequence[CampaignRow], calls: Sequence[Mapping[str, Any]] | None
) -> tuple[dict[str, Any], list[str]]:
    """tokens.session_tokens on delivered rows with the choices of ADR 0181 item 10, and the problems of the
    cross-check of model-call records against the rows' usage."""
    counted = [row for row in rows if row.case_id]
    problems: list[str] = []
    if calls is None:
        exclusions = {str(row.case_id): "the row holds no usage" for row in counted if row.usage is None}
        figures = tokens.session_tokens(
            _sessions(counted),
            usage_records(counted),
            count_failed_attempts=True,
            include_vendor_agents=False,
            quantile_method=inputs.QUANTILE_METHOD,
            exclusions=exclusions,
        )
        by_case = {str(row.case_id): row for row in counted}
        for session in _listed(figures["sessions"]):
            usage = by_case[session["case_id"]].usage
            assert usage is not None
            session["calls"] = usage.model_calls
            session["failed_attempts"] = usage.failed_attempts
        figures["sessions_without_model_calls"] = [s["case_id"] for s in _listed(figures["sessions"]) if not s["calls"]]
        figures["source"] = {"model_calls": "row usage", "note": ROW_USAGE_NOTE}
    else:
        figures = tokens.session_tokens(
            _sessions(counted),
            calls,
            count_failed_attempts=True,
            include_vendor_agents=False,
            quantile_method=inputs.QUANTILE_METHOD,
        )
        figures["source"] = {"model_calls": "exported model-call records (telemetry.model_calls)"}
        by_case = {str(row.case_id): row for row in counted}
        for session in _listed(figures["sessions"]):
            usage = by_case[session["case_id"]].usage
            if usage is None:
                continue
            if (session["input_tokens"], session["output_tokens"]) != (usage.input_tokens, usage.output_tokens):
                problems.append(f"case {session['case_id']}: the model-call records do not sum to the row's usage")
            if Decimal(session["cost_usd"]) != Decimal(usage.cost_usd):
                problems.append(f"case {session['case_id']}: the model-call costs do not sum to the row's usage")
    return figures, problems


def vendor_line(rows: Sequence[CampaignRow], summaries: Sequence[Mapping[str, Any]] | None = None) -> dict[str, Any]:
    """The vendor agents' (counterparty) tokens and cost, their own line, never part of the desk's figure.

    The deployed usage read gives no per-case vendor figure, so its rows hold 0. When no row holds a vendor call and
    the runner's summaries are given, the line is the sum of their vendor_window figures (every vendor-agent model
    call in each invocation's window), labelled as such; per-session figures are then not available."""
    used = [row.usage for row in rows if row.usage is not None]
    if summaries and not any(u.vendor_model_calls for u in used):
        windows = [summary.get("vendor_window") or {} for summary in summaries]
        return {
            "label": "vendor agents (counterparty): not part of the desk's figure (ADR 0181 item 10)",
            "source": "the runner summaries' vendor_window (every vendor-agent model call in each invocation's"
            " window); the deployed usage read gives no per-case vendor figure",
            "invocations": len(windows),
            "calls": sum(int(w.get("model_calls", 0)) for w in windows),
            "input_tokens": sum(int(w.get("input_tokens", 0)) for w in windows),
            "output_tokens": sum(int(w.get("output_tokens", 0)) for w in windows),
            "tokens": None,
            "total_cost_usd": str(sum((Decimal(str(w.get("cost_usd", "0"))) for w in windows), Decimal())),
        }
    values = [float(u.vendor_input_tokens + u.vendor_output_tokens) for u in used]
    return {
        "label": "vendor agents (counterparty): not part of the desk's figure (ADR 0181 item 10)",
        "source": "the rows' vendor usage; a usage read that gives no per-case vendor figure leaves 0 in every row",
        "sessions": len(used),
        "calls": sum(u.vendor_model_calls for u in used),
        "tokens": metrics.summary(values, inputs.QUANTILE_METHOD),
        "total_cost_usd": str(sum((Decimal(u.vendor_cost_usd) for u in used), Decimal())),
    }


def tokens_check(
    manifest: campaign.Manifest,
    rows: Sequence[CampaignRow],
    calls: Sequence[Mapping[str, Any]] | None,
    *,
    expect_sessions: int = EXPECTED_SESSIONS,
    summaries: Sequence[Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """The T-GATE-57 judgment: tokens per session over the FULL-T sessions of the three passes."""
    repeated = inputs.repeated_runs(rows)
    if repeated:
        return {"schema": "a4-m11-tokens/1", "check": "T-GATE-57", "problems": repeated, "passed": False}
    problems: list[str] = []
    configuration = manifest.configurations.get(FULL_T)
    if configuration is None:
        problems.append("the manifest has no FULL-T")
        expected: set[tuple[str, int]] = set()
    else:
        expected = {(unit, n) for unit in configuration.unit_ids for n in range(1, configuration.passes + 1)}
    if len(expected) != expect_sessions:
        problems.append(f"the manifest gives {len(expected)} FULL-T sessions, not {expect_sessions}")
    delivered = _of(rows, FULL_T)
    figures, cross = session_figures(delivered, calls)
    problems += cross
    seen = {(row.unit_id, row.pass_number) for row in delivered}
    resumed = {(row.unit_id, row.pass_number): row for row in _of(rows, FULL_T, delivered=False)}
    not_sessions = [
        {
            "task_id": unit,
            "pass_id": str(number),
            "reason": f"not delivered (resumption {resumed[(unit, number)].resumption})"
            if (unit, number) in resumed
            else "no row",
        }
        for unit, number in sorted(expected - seen)
    ]
    missing = [entry for entry in not_sessions if entry["reason"] == "no row"]
    if missing:
        # A session the campaign never delivered is not accounted for by listing it (rehearsal of 2026-12-09).
        problems.append(f"{len(missing)} expected FULL-T sessions have no row")
    accounted = figures["n"] + len(figures["exclusions"]) + len(not_sessions)
    if accounted != len(expected):
        problems.append(f"{accounted} sessions are counted or listed, not the {len(expected)} expected")
    if figures["n"] == 0:
        problems.append("no FULL-T session is counted")
    stray = sorted(f"{unit} pass {number}" for unit, number in seen - expected)
    if stray:
        problems.append(f"FULL-T rows outside the manifest: {inputs.named(stray)}")
    result: dict[str, Any] = {
        "schema": "a4-m11-tokens/1",
        "check": "T-GATE-57",
        "configuration": FULL_T,
        "expected_sessions": len(expected),
        "not_sessions": not_sessions,
        **figures,
        "vendor_agents": vendor_line(delivered, summaries),
    }
    sequences = _of(rows, FULL_S)
    if sequences:
        full_s, _ = session_figures(sequences, None)
        result["full_s"] = {"label": "FULL-S sessions, labelled apart from FULL-T (ADR 0181 item 10)", **full_s}
    result["problems"] = problems
    result["passed"] = not problems
    return result


# T-EVAL-07 tables -----------------------------------------------------------------------------------------------


def _intervals(value: object) -> Iterable[Mapping[str, Any]]:
    if isinstance(value, Mapping):
        interval = value.get("interval")
        if isinstance(interval, Mapping):
            yield interval
        for key, item in value.items():
            if key != "interval":
                yield from _intervals(item)
    elif isinstance(value, list):
        for item in value:
            yield from _intervals(item)


def lint(tables: Mapping[str, Any]) -> list[str]:
    """Every interval names a method of ADR 0181, and per-class figures are counts with n, never percentages."""
    found = [
        f"an interval names the method {interval.get('method')!r}"
        for interval in _intervals(tables)
        if interval.get("method") not in INTERVAL_METHODS
    ]
    for section in ("full_t", "sequences"):
        for block in _blocks(tables.get(section)):
            for name, by_pass in (block.get("per_class") or {}).items():
                for pass_id, cell in by_pass.items():
                    if set(cell) != {"successes", "n"}:
                        found.append(f"class {name} pass {pass_id} is not a count with n")
    return found


def _blocks(value: object) -> Iterable[Mapping[str, Any]]:
    if isinstance(value, Mapping):
        if "per_class" in value:
            yield value
        for item in value.values():
            yield from _blocks(item)


def session_runs(rows: Iterable[CampaignRow], configuration: str, session: int) -> list[metrics.TaskRun]:
    return campaign_rows.task_runs([row for row in rows if row.session == session], configuration)


def tables(
    manifest: campaign.Manifest,
    document: Mapping[str, Any],
    rows: Sequence[CampaignRow],
    subsets: Mapping[str, Mapping[str, frozenset[str]]] | None = None,
) -> dict[str, Any]:
    """The result tables of ADR 0181 from the campaign rows (T-EVAL-07; spreads for T-EVAL-13)."""
    problems = inputs.repeated_runs(rows)
    if problems:
        return {"schema": "a4-m11-result-tables/1", "check": "T-EVAL-07", "problems": problems, "passed": False}
    configurations = manifest.configurations
    full_config = configurations.get(FULL_T)
    passes = full_config.passes if full_config is not None else 3
    full_runs = campaign_rows.task_runs(rows, FULL_T)
    result: dict[str, Any] = {
        "schema": "a4-m11-result-tables/1",
        "check": "T-EVAL-07",
        "campaign_id": manifest.campaign_id,
        "manifest_sha256": manifest.sha256,
        "label": "single run" if manifest.kind == "rerun" else "result of record, three passes",
        "primary_metric": "strict success: the oracle verdict holds for every gold field (ADR 0181 item 1)",
        "full_t": {"mode": mode_of(full_config, FULL_T), **task_tables(full_runs, passes)},
    }
    compared: dict[str, Any] = {}
    for config_id, configuration in sorted(configurations.items()):
        if config_id in (FULL_T, FULL_S, ABL_MEM) or configuration.unit != "task":
            continue
        other = campaign_rows.task_runs(rows, config_id)
        entry: dict[str, Any] = {"mode": mode_of(configuration, config_id), **comparison(full_runs, other)}
        for label, ids in sorted((subsets or {}).get(config_id, {}).items()):
            entry.setdefault("subsets", {})[label] = comparison(full_runs, other, ids)
        if config_id == "ABL-HITL":
            entry["note"] = "the payments that the approval step stopped are not in the rows; they are reported apart"
        compared[config_id] = entry
    result["comparisons"] = compared
    result["latency"] = {FULL_T: latency(_of(rows, FULL_T), full_config)}
    by_pass = {
        str(n): session_figures([row for row in _of(rows, FULL_T) if row.pass_number == n], None)[0]
        for n in sorted({row.pass_number for row in _of(rows, FULL_T)})
    }
    means = {p: item["tokens"]["mean"] for p, item in by_pass.items() if item["tokens"]["mean"] is not None}
    costs = {p: float(Decimal(item["total_cost_usd"])) / item["n"] for p, item in by_pass.items() if item["n"]}
    result["tokens"] = {
        "configuration": FULL_T,
        "by_pass": {
            p: {key: item[key] for key in ("n", "tokens", "cost_usd", "total_cost_usd", "exclusions", "source")}
            for p, item in by_pass.items()
        },
        "mean_tokens_spread": metrics.spread(means) if means else None,
        "mean_cost_usd_spread": metrics.spread(costs) if costs else None,
    }
    sequences_config = configurations.get(FULL_S)
    if sequences_config is not None or _of(rows, FULL_S):
        sequences: dict[str, Any] = {"label": "FULL-S sequences (specification 7.2), apart from FULL-T"}
        for session in (1, 2):
            sequences[f"session_{session}"] = {
                "mode": mode_of(sequences_config, FULL_S),
                **task_tables(session_runs(rows, FULL_S, session), passes),
            }
        if configurations.get(ABL_MEM) is not None:
            sequences["session_2_against_ABL-MEM"] = {
                "mode": mode_of(configurations.get(ABL_MEM), ABL_MEM),
                **comparison(session_runs(rows, FULL_S, 2), session_runs(rows, ABL_MEM, 2)),
            }
        result["sequences"] = sequences
        result["latency"][FULL_S] = {
            "label": "FULL-S, apart from FULL-T",
            **latency(_of(rows, FULL_S), sequences_config),
        }
    result["not_delivered"] = _undelivered(rows)
    images = inputs.rc_images(document)
    result["build_flags"] = [
        {"run_id": row.run_id, "configuration": row.configuration, "build_id": row.build_id}
        for row in rows
        if row.delivered and any(images.get(s) != d for s, d in row.images.items())
    ]
    found = lint(result)
    found += [
        f"a subset names {config_id}, which is not compared" for config_id in sorted(set(subsets or {}) - set(compared))
    ]
    if not full_runs:
        found.append("no FULL-T run")
    elif len(result["full_t"]["strict_success_by_pass"]) != passes:
        found.append(f"FULL-T has {len(result['full_t']['strict_success_by_pass'])} passes, not {passes}")
    result["interval_methods"] = list(INTERVAL_METHODS)
    result["problems"] = found
    result["passed"] = not found
    return result


# T-MEM-16 -------------------------------------------------------------------------------------------------------


def plan_memory_flags(results: Sequence[Mapping[str, Any]]) -> dict[str, bool]:
    """Case id of each session-2 case to whether its stored plans name a memory fact, from sequence results."""
    flags: dict[str, bool] = {}
    for result in results:
        for item in (result.get("scores") or {}).get("sequences") or []:
            case = (item.get("session_2") or {}).get("case_id")
            named = (item.get("recall_checks") or {}).get("session_2_plan_names_a_memory_fact")
            if isinstance(case, str) and case and isinstance(named, bool):
                flags[case] = named
    return flags


def _seal_problems(root: Path, document: Mapping[str, Any], rows: Sequence[CampaignRow]) -> tuple[list[str], Any]:
    event_id = str(document["seal"]["event"])
    path = root / "planning" / "events" / f"{event_id}.json"
    if not path.is_file():
        return [f"the seal event {event_id} is not in the ledger"], {"event": event_id}
    event = inputs.read_json(path)
    sealed_at = _time(event.get("recorded_at_utc") if isinstance(event, Mapping) else None)
    starts = [moment for moment in (_time(row.started_utc) for row in rows) if moment is not None]
    first = min(starts) if starts else None
    observed = {
        "event": event_id,
        "recorded_at_utc": sealed_at and sealed_at.isoformat(),
        "first_run": first and first.isoformat(),
    }
    if sealed_at is None:
        return [f"the seal event {event_id} has no time"], observed
    if first is not None and not sealed_at < first:
        return ["the seal event does not precede the first sequence run"], observed
    return [], observed


def _time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment.astimezone(UTC) if moment.tzinfo else None


def mem_16(
    manifest: campaign.Manifest,
    document: Mapping[str, Any],
    rows: Sequence[CampaignRow],
    sequence_results: Sequence[Mapping[str, Any]],
    *,
    root: Path = ASSIGNMENT_ROOT,
    minimum: int = MEMORY_MINIMUM,
) -> dict[str, Any]:
    """The T-MEM-16 judgment: the memory comparison of the result of record."""
    configurations = manifest.configurations
    criteria: list[dict[str, Any]] = []
    full, ablated = configurations.get(FULL_S), configurations.get(ABL_MEM)
    found: list[str] = []
    for config_id, configuration in ((FULL_S, full), (ABL_MEM, ablated)):
        if configuration is None:
            found.append(f"the manifest has no {config_id}")
        elif configuration.unit != "sequence" or len(configuration.unit_ids) < minimum:
            found.append(
                f"{config_id} names {len(configuration.unit_ids)} {configuration.unit} units,"
                f" not {minimum} sequences or more"
            )
    if full is not None and ablated is not None and full.unit_ids != ablated.unit_ids:
        found.append("FULL-S and ABL-MEM do not run the same sequences")
    criteria.append(
        criterion(f"at least {minimum} sequences, the same for both", found, len(full.unit_ids) if full else 0)
    )
    sequence_rows = [row for row in rows if row.configuration in (FULL_S, ABL_MEM)]
    seal, sealed = _seal_problems(root, document, sequence_rows)
    criteria.append(criterion("the sequences' seal event precedes their first run", seal, sealed))

    found = list(inputs.repeated_runs(sequence_rows))
    counts: dict[str, Any] = {}
    for config_id, configuration in ((FULL_S, full), (ABL_MEM, ablated)):
        if configuration is None:
            continue
        problems, counts[config_id] = _pass_problems(configuration, _of(rows, config_id))
        found += problems
        if configuration.passes != campaign.PASSES["campaign"]:
            found.append(f"{config_id} has {configuration.passes} passes")
        found += [
            f"row {row.run_id} lacks its build, model or run id"
            for row in _of(rows, config_id)
            if not (row.build_id and row.run_id and (row.model_id or config_id == BASE))
        ]
    criteria.append(criterion("three complete passes of each, with build, model and run ids", found, counts))

    first, second = session_runs(rows, FULL_S, 2), session_runs(rows, ABL_MEM, 2)
    # Both sides are pooled over the passes both ran, so the difference compares like with like (rehearsal of
    # 2026-12-09: one side pooled over passes the other had not run yet).
    common = {run.pass_id for run in first} & {run.pass_id for run in second}
    first = [run for run in first if run.pass_id in common]
    second = [run for run in second if run.pass_id in common]
    found = []
    if inputs.repeated_runs(sequence_rows) or not first or not second:
        found.append("session 2 has no comparable runs")
        compared: dict[str, Any] = {}
    else:
        pooled_full = metrics.clustered_rate(metrics.outcomes_by_task(first), method="cluster_robust")
        pooled_ablated = metrics.clustered_rate(metrics.outcomes_by_task(second), method="cluster_robust")
        compared = {
            "with_memory": {
                "mode": mode_of(full, FULL_S),
                "by_pass": {p: s.as_json() for p, s in metrics.strict_success_by_pass(first).items()},
                "pooled": pooled_full.as_json(),
            },
            "without_memory": {
                "mode": mode_of(ablated, ABL_MEM),
                "by_pass": {p: s.as_json() for p, s in metrics.strict_success_by_pass(second).items()},
                "pooled": pooled_ablated.as_json(),
            },
            "same_sequences_same_pass": comparison(first, second),
            "pooled_difference": metrics.rate_difference(pooled_full, pooled_ablated),
        }
        difference = compared["pooled_difference"]
        if difference is None or difference <= 0:
            found.append("session-2 strict success pooled over the passes is not higher with memory")
    criteria.append(criterion("session-2 strict success pooled higher with memory than without", found, compared))

    flags = plan_memory_flags(sequence_results)
    ablated_rows = [row for row in _of(rows, ABL_MEM) if row.session == 2]
    holding = sorted(row.run_id for row in ablated_rows if flags.get(str(row.case_id)) is True)
    unread = sorted(row.run_id for row in ablated_rows if str(row.case_id) not in flags)
    found = [f"ablated session-2 plans name a memory fact id: {inputs.named(holding)}"] if holding else []
    if unread:
        found.append(f"no plan read-back for ablated session-2 runs: {inputs.named(unread)}")
    if not ablated_rows:
        found.append("no ablated session-2 run")
    criteria.append(
        criterion(
            "0 ablated session-2 plans hold a memory fact id",
            found,
            {"ablated_session_2_runs": len(ablated_rows), "holding": len(holding), "without_read_back": len(unread)},
        )
    )
    return {
        "schema": "a4-m11-mem-16/1",
        "check": "T-MEM-16",
        "campaign_id": manifest.campaign_id,
        "manifest_sha256": manifest.sha256,
        "run_ids": sorted(row.run_id for row in sequence_rows if row.delivered),
        "undelivered": _undelivered(sequence_rows),
        "criteria": criteria,
        "passed": verdict(criteria),
    }


# The command line -----------------------------------------------------------------------------------------------


def read_records(path: Path) -> list[dict[str, Any]]:
    """The objects of a JSON array file, or of a JSON Lines file when the name ends in .jsonl."""
    if path.suffix == ".jsonl":
        try:
            text = path.read_text(encoding="utf-8")
            items: object = [json.loads(line) for line in text.splitlines() if line.strip()]
        except (OSError, UnicodeDecodeError, ValueError) as error:
            raise InputError(f"{path.name} is not readable JSON Lines: {type(error).__name__}") from error
    else:
        items = inputs.read_json(path)
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise InputError(f"{path.name} does not hold a list of objects")
    return list(items)


def read_ids(path: Path) -> frozenset[str]:
    loaded = inputs.read_json(path)
    if not isinstance(loaded, list) or not all(isinstance(item, str) and item for item in loaded):
        raise InputError(f"{path.name} is not a JSON array of task ids")
    return frozenset(loaded)


def read_sequence_results(paths: Sequence[Path]) -> list[dict[str, Any]]:
    results = []
    for path in paths:
        document = inputs.read_json(path)
        if not isinstance(document, dict) or document.get("schema") != SEQUENCE_RESULT_SCHEMA:
            raise InputError(f"{path.name} is not a sequence result of schema {SEQUENCE_RESULT_SCHEMA}")
        results.append(document)
    return results


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    commands = top.add_subparsers(dest="command", required=True)
    for name in ("eval-02", "tables", "tokens", "plan-04", "rag-05", "mem-16"):
        command = commands.add_parser(name)
        command.add_argument("--rows", type=Path, action="append", required=True, help="a campaign rows file")
        command.add_argument("--out", type=Path, required=True, help="the result file, which must not exist")
        if name in ("eval-02", "tables", "tokens", "mem-16"):
            command.add_argument("--manifest", type=Path, required=True)
        if name in ("eval-02", "plan-04", "rag-05"):
            command.add_argument("--traces", type=Path, required=name != "eval-02", help="the kept case traces")
    commands.choices["eval-02"].add_argument("--claimed", action="append", required=True, help="an ablation id")
    commands.choices["eval-02"].add_argument("--expect-tasks", type=int, default=EXPECTED_TASKS)
    commands.choices["tables"].add_argument(
        "--subset", nargs=3, action="append", default=[], metavar=("CONFIG", "LABEL", "IDS"), help="a task subset"
    )
    commands.choices["tokens"].add_argument("--model-calls", type=Path, help="exported telemetry.model_calls rows")
    commands.choices["tokens"].add_argument("--expect-sessions", type=int, default=EXPECTED_SESSIONS)
    commands.choices["tokens"].add_argument(
        "--summary", type=Path, action="append", default=[], help="a FULL-T runner summary, for the vendor line"
    )
    commands.choices["plan-04"].add_argument("--gold-dir", type=Path, required=True)
    commands.choices["rag-05"].add_argument("--configuration", default=FULL_T)
    commands.choices["mem-16"].add_argument("--sequence-result", type=Path, action="append", default=[])
    commands.choices["mem-16"].add_argument("--minimum", type=int, default=MEMORY_MINIMUM)
    commands.choices["mem-16"].add_argument("--root", type=Path, default=ASSIGNMENT_ROOT, help=argparse.SUPPRESS)
    return top


def judge(arguments: argparse.Namespace) -> dict[str, Any]:
    """The result of the command, from its inputs; raises InputError on unreadable input."""
    rows = inputs.read_rows(arguments.rows)
    named_inputs: dict[str, Any] = {"rows": [inputs.digest(path) for path in arguments.rows]}
    command = arguments.command
    if command in ("plan-04", "rag-05"):
        handlers: dict[str, Callable[[], dict[str, Any]]] = {
            "plan-04": lambda: trace_judges.plan_04(rows, arguments.traces, arguments.gold_dir),
            "rag-05": lambda: trace_judges.rag_05(rows, arguments.traces, arguments.configuration),
        }
        result = handlers[command]()
    else:
        manifest, document = inputs.read_manifest(arguments.manifest)
        named_inputs["manifest"] = inputs.digest(arguments.manifest)
        if command == "eval-02":
            result = eval_02(
                manifest,
                document,
                rows,
                arguments.claimed,
                expect_tasks=arguments.expect_tasks,
                traces=arguments.traces,
            )
        elif command == "tables":
            subsets: dict[str, dict[str, frozenset[str]]] = {}
            for config_id, label, path in arguments.subset:
                subsets.setdefault(config_id, {})[label] = read_ids(Path(path))
                named_inputs.setdefault("subsets", []).append(
                    {"configuration": config_id, "label": label, **inputs.digest(Path(path))}
                )
            result = tables(manifest, document, rows, subsets)
        elif command == "tokens":
            calls = read_records(arguments.model_calls) if arguments.model_calls else None
            if arguments.model_calls:
                named_inputs["model_calls"] = inputs.digest(arguments.model_calls)
            summaries = [json.loads(path.read_text(encoding="utf-8")) for path in arguments.summary]
            named_inputs["summaries"] = [inputs.digest(path) for path in arguments.summary]
            result = tokens_check(manifest, rows, calls, expect_sessions=arguments.expect_sessions, summaries=summaries)
        else:
            results = read_sequence_results(arguments.sequence_result)
            named_inputs["sequence_results"] = [inputs.digest(path) for path in arguments.sequence_result]
            result = mem_16(manifest, document, rows, results, root=arguments.root, minimum=arguments.minimum)
    result["inputs"] = named_inputs
    return result


def main(argv: Sequence[str] | None = None) -> int:
    arguments = parser().parse_args(argv)
    if arguments.out.exists():
        print(f"m11_judges: {arguments.out.name} exists; nothing was written", file=sys.stderr)
        return 2
    try:
        result = judge(arguments)
    except (InputError, metrics.MetricError) as error:
        print(f"m11_judges: {error}", file=sys.stderr)
        return 2
    if not inputs.write_once(arguments.out, result):
        print(f"m11_judges: {arguments.out.name} exists; nothing was written", file=sys.stderr)
        return 2
    for item in result.get("criteria") or []:
        if not item["passed"]:
            print(f"m11_judges: FAIL {item['name']}: {'; '.join(item['problems'][:3])}")
    for problem in result.get("problems") or []:
        print(f"m11_judges: {problem}")
    print(f"m11_judges: {result.get('check')} {'passed' if result['passed'] else 'failed'}")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
