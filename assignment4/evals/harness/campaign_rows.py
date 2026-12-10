"""One row per run of the M11 campaign: the contract between the campaign runners and the judges.

Test-set specification 13.6 asks that every run of the campaign be stored with its configuration, pass, unit, run
identifier, build and model identifiers and outcome; ADR 0181 names the figures computed from those rows (strict
success, failure kinds, latency, tokens). The runners (deployed and Compose, tasks and sequences) write rows of this
schema, and the judges (T-EVAL-02, T-PLAN-04, T-RAG-05, T-MEM-16, T-FAIL-01, T-GATE-55, T-GATE-57) read them. A rows
file is one JSON document written through evals.harness.results.write_result, so it is redacted like every other
result file:

    {"schema": "a4-campaign-rows/1", "rows": [<row>, ...]}

A row (schema a4-campaign-row/1) holds:

- configuration, pass_number (1 to 3, or a rerun's own number), batch (the task batch or session batch of 13.4),
  unit_id (the task id, or the sequence id for a sequence session), session (null, 1 or 2), task_class, set_label,
  topology ("deployed" or "compose"), concurrency (cases open at once);
- run_id (one per configuration, pass, unit and session), delivered (false under the not-delivered rule of 13.6:
  the harness failed before the task reached the intake endpoint) and resumption (the recorded resumption that
  delivered it again, or null);
- case_id, build_id, revision, images (service name to digest), wiring, model_id;
- started_utc (the intake request), finished_utc (the final decision), latency_seconds (end-to-end, intake to final
  decision; null when the case never reached one);
- final_status, park_reason, oracle_verdict (gold field to verdict), strict_success, failure_kind, fallback (the run
  completed on the fallback route);
- usage: the desk's model calls with failed attempts counted, tokens and list-price cost (a decimal string), and the
  vendor agents' calls as their own line; trace_ids.

failure_kind follows ADR 0181 item 13: a run ended by an infrastructure failure is a failure of its task in its pass,
named by its kind. The known infrastructure park reasons are listed in INFRASTRUCTURE_PARKS; ADR 0177 names
trace_unavailable (the trace sink write that fails after a scale-in).

Standard library only (with the harness's own result writer), so it runs on the bare interpreter.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from evals.report.metrics import TaskRun

ROW_SCHEMA = "a4-campaign-row/1"
ROWS_SCHEMA = "a4-campaign-rows/1"
CONFIGURATIONS = ("FULL-T", "FULL-S", "ABL-MEM", "BASE", "ABL-PLAN", "ABL-RAG", "ABL-HITL", "ABL-A2A")
TOPOLOGIES = ("deployed", "compose")
# Park reasons that an infrastructure failure causes, by failure kind (ADR 0181 item 13; ADR 0177).
INFRASTRUCTURE_PARKS: Mapping[str, str] = {"trace_unavailable": "infrastructure:trace_sink"}
# Harness-side ends of a delivered run that are infrastructure failures (bounded retries exhausted).
INFRASTRUCTURE_ENDS = ("rate_limited", "timeout", "provider_error", "transport_error")


class RowError(ValueError):
    """A row or a rows file that breaks the schema."""


@dataclass(frozen=True)
class Usage:
    """Model use of one run: the desk's calls (failed attempts included) and the vendor agents' calls apart."""

    model_calls: int
    failed_attempts: int
    input_tokens: int
    output_tokens: int
    cost_usd: str
    vendor_model_calls: int = 0
    vendor_input_tokens: int = 0
    vendor_output_tokens: int = 0
    vendor_cost_usd: str = "0"


@dataclass(frozen=True)
class CampaignRow:
    """One run of one unit in one configuration and pass."""

    configuration: str
    pass_number: int
    batch: int
    unit_id: str
    set_label: str
    topology: str
    concurrency: int
    run_id: str
    delivered: bool
    task_class: str | None = None
    session: int | None = None
    resumption: str | None = None
    case_id: str | None = None
    build_id: str | None = None
    revision: str | None = None
    images: Mapping[str, str] = field(default_factory=dict)
    wiring: str | None = None
    model_id: str | None = None
    started_utc: str | None = None
    finished_utc: str | None = None
    latency_seconds: float | None = None
    final_status: str | None = None
    park_reason: str | None = None
    oracle_verdict: Mapping[str, bool] = field(default_factory=dict)
    strict_success: bool | None = None
    failure_kind: str | None = None
    fallback: bool = False
    usage: Usage | None = None
    trace_ids: Sequence[str] = ()

    @property
    def key(self) -> tuple[str, int, str, int | None]:
        """No two rows of one rows file share a key: no run is repeated (R-2)."""
        return (self.configuration, self.pass_number, self.unit_id, self.session)


def failure_kind(
    *, strict_success: bool | None, final_status: str | None, park_reason: str | None, harness_end: str | None = None
) -> str | None:
    """The failure kind of a delivered run (ADR 0181 item 13), or None for a success or an undelivered task."""
    if strict_success is None or strict_success:
        return None
    if harness_end in INFRASTRUCTURE_ENDS:
        return f"infrastructure:{harness_end}"
    if park_reason is not None and park_reason in INFRASTRUCTURE_PARKS:
        return INFRASTRUCTURE_PARKS[park_reason]
    if final_status == "parked":
        return f"parked:{park_reason or 'unspecified'}"
    if final_status is None:
        return "no_final_decision"
    return "oracle_mismatch"


def problems(row: CampaignRow) -> list[str]:
    """What breaks the schema in one row; empty when it is sound."""
    found: list[str] = []
    if row.configuration not in CONFIGURATIONS:
        found.append(f"configuration {row.configuration!r} is not one of {', '.join(CONFIGURATIONS)}")
    if row.topology not in TOPOLOGIES:
        found.append(f"topology {row.topology!r} is not deployed or compose")
    if row.pass_number < 1 or row.batch < 1 or row.concurrency < 1:
        found.append("pass_number, batch and concurrency are positive")
    if row.session not in (None, 1, 2):
        found.append("session is null, 1 or 2")
    if not row.run_id or not row.unit_id:
        found.append("run_id and unit_id are named")
    if row.delivered:
        if not row.case_id:
            found.append("a delivered run names its case")
        if row.strict_success is None:
            found.append("a delivered run is scored")
    else:
        if row.case_id or row.strict_success is not None or row.failure_kind is not None:
            found.append("an undelivered task holds no case, score or failure kind")
    if row.strict_success and row.failure_kind is not None:
        found.append("a strict success names no failure kind")
    if row.strict_success is False and row.failure_kind is None:
        found.append("a failed run names its failure kind")
    if row.latency_seconds is not None and row.latency_seconds < 0:
        found.append("latency is not negative")
    if row.usage is not None:
        for name in ("cost_usd", "vendor_cost_usd"):
            try:
                Decimal(getattr(row.usage, name))
            except InvalidOperation:
                found.append(f"usage.{name} is a decimal string")
    return found


def to_json(row: CampaignRow) -> dict[str, Any]:
    document = asdict(row)
    document["images"] = dict(sorted(row.images.items()))
    document["oracle_verdict"] = dict(sorted(row.oracle_verdict.items()))
    document["trace_ids"] = list(row.trace_ids)
    return {"schema": ROW_SCHEMA, **document}


def from_json(document: Mapping[str, Any]) -> CampaignRow:
    if document.get("schema") != ROW_SCHEMA:
        raise RowError(f"a row has schema {document.get('schema')!r}, not {ROW_SCHEMA}")
    values = {key: value for key, value in document.items() if key != "schema"}
    usage = values.get("usage")
    try:
        values["usage"] = Usage(**usage) if isinstance(usage, Mapping) else None
        values["trace_ids"] = tuple(values.get("trace_ids") or ())
        row = CampaignRow(**values)
    except TypeError as error:
        raise RowError(f"a row does not fit {ROW_SCHEMA}: {error}") from error
    found = problems(row)
    if found:
        raise RowError(f"row {row.run_id}: " + "; ".join(found))
    return row


def check_rows(rows: Iterable[CampaignRow]) -> list[CampaignRow]:
    """The rows, each sound and no key twice (no run is repeated, R-2)."""
    listed = list(rows)
    seen: set[tuple[str, int, str, int | None]] = set()
    for row in listed:
        found = problems(row)
        if found:
            raise RowError(f"row {row.run_id}: " + "; ".join(found))
        if row.delivered and row.key in seen:
            raise RowError(f"two delivered runs share {row.key}")
        if row.delivered:
            seen.add(row.key)
    return listed


def dump_rows(path: Path, rows: Iterable[CampaignRow]) -> None:
    """Writes the rows file through the harness's redacting result writer."""
    from evals.harness.results import write_result

    write_result(path, {"schema": ROWS_SCHEMA, "rows": [to_json(row) for row in check_rows(rows)]})


def load_rows(path: Path) -> list[CampaignRow]:
    document = json.loads(path.read_text(encoding="utf-8"))
    if document.get("schema") != ROWS_SCHEMA:
        raise RowError(f"{path.name} has schema {document.get('schema')!r}, not {ROWS_SCHEMA}")
    return check_rows(from_json(item) for item in document.get("rows") or [])


def task_runs(rows: Iterable[CampaignRow], configuration: str) -> list[TaskRun]:
    """The delivered runs of one configuration as metrics.TaskRun (pass_id is the pass number as text)."""
    runs = []
    for row in rows:
        if row.configuration != configuration or not row.delivered:
            continue
        unit = row.unit_id if row.session is None else f"{row.unit_id}#s{row.session}"
        runs.append(
            TaskRun(
                task_id=unit,
                pass_id=str(row.pass_number),
                success=bool(row.strict_success),
                task_class=row.task_class,
                failure_kind=row.failure_kind,
                fallback=row.fallback,
            )
        )
    return runs
