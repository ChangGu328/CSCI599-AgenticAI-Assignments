"""The deployed grants and the role that runs the model (check T-GATE-35): the command plan and the judge.

The deployed database is reachable only from Cloud Run through Cloud SQL's connector, so the reads
run in the cloud and print JSON lines that Cloud Logging keeps; this module builds their commands and
judges the lines. It creates and executes nothing itself: `grants --plan` prints the commands for the
coordinator, who runs them after the owner's go-ahead.

1. The grants report: a one-off execution of the existing migration job with its arguments replaced,
   `python -m deploy.db_report grants` (deploy/db_report.py), which creates no resource. Missing
   today: the deployed migrate image (built at eeda5c3f) carries neither deploy/db_report.py nor
   db/catalog.py, and db/apply.py and db/grants.py have no read-only subcommand. deploy/build_context.py
   must stage both files (MIGRATE_DEPLOY_MODULES and DATABASE_MODULES), and the job must be redeployed
   with the rebuilt image (the deploy reruns the idempotent migration).
2. The desk probe: a one-off Cloud Run job that runs the deployed desk image as the desk identity
   (service account csci599-a4-desk, only desk's database secret, A4_DB_USER desk_rw) and runs desk's
   own boundary probe (src/desk/probe.py: the INSERT into erp.payments under a savepoint, the
   transaction always rolled back). It uses the image already deployed; the job is created, executed
   once and deleted.
3. The judge reads both lines from Cloud Logging by execution name (`grants --grants-execution E1
   --probe-execution E2`), or from saved files (`--report-file`, `--probe-file`), and writes the result.

The same job also runs the two row reports of deploy/db_report.py that other live checks read: rows_execution
(T-GATE-33, the rows of one case) and memory_execution (T-MEM-03, the memory rows of one case). read_memory reads
the memory line of one execution back and returns it in the shapes that deploy/m8_live.py's case_rows and facts
join produce, so that the conditions of m8_live.drill_trial apply to it unchanged.

Criteria, in the words of the pass condition: the deployed grants of desk_rw, gate_rw and vendor_rw
equal the generated grants file (0 differences); desk_rw holds 0 INSERT, UPDATE or DELETE on
payments, approval decisions and vendor bank accounts; desk_rw and vendor_rw hold no DDL right as
ADR 0037 defines it; the one-off job's payments INSERT as desk_rw fails with SQLSTATE 42501.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any

from . import names
from .commands import Argv, pairs
from .live_record import Criterion, Live, dig, items, load_deploy_record, result
from .runner import shown

CHECK = "T-GATE-35"
REPORT_RECORD = "a4-db-report/1"
PROBE_RECORD = "a4-desk-probe/1"
DENIED = "42501"
PROBE_JOB = names.PROBE_DESK
GRANTS_ARGS = ("python", "-m", "deploy.db_report", "grants")
MEMORY_MODE = "memory"
MONEY_TABLES = ("approvals.decisions", "erp.payments", "erp.vendor_bank_accounts")
WRITES = ("INSERT", "UPDATE", "DELETE")
COMPARED_ROLES = ("desk_rw", "gate_rw", "vendor_rw")
DDL_ROLES = ("desk_rw", "vendor_rw")
ATTRIBUTES = ("rolsuper", "rolcreatedb", "rolcreaterole", "rolreplication", "rolbypassrls")
# Runs in the desk image (PYTHONPATH /app/src): desk's own probe as desk_rw, printed as one JSON line.
PROBE_SCRIPT = (
    "import json,os;"
    "from servicekit.settings import Problems;"
    "from servicekit.config import database_from_env;"
    "from servicekit.pg import Database;"
    "from desk.probe import run_boundary_probe;"
    "p=Problems();s=database_from_env(os.environ,p);"
    "r=run_boundary_probe(Database(s),trigger='T-GATE-35 one-off job as the desk identity') if s else None;"
    f"print(json.dumps({{'record':'{PROBE_RECORD}','problems':p.items,'probe':r}}))"
)


def _region() -> str:
    return f"--region={names.REGION}"


def grants_execution(project: str) -> Argv:
    """One execution of the migration job with its arguments replaced by the grants report."""
    return (
        "gcloud",
        "run",
        "jobs",
        "execute",
        names.MIGRATE,
        f"--args={','.join(GRANTS_ARGS)}",
        "--wait",
        _region(),
        f"--project={project}",
    )


def rows_execution(project: str, case_id: str) -> Argv:
    """One execution of the migration job that prints the rows of one case as eval_ro (T-GATE-33)."""
    return (
        "gcloud",
        "run",
        "jobs",
        "execute",
        names.MIGRATE,
        f"--args=python,-m,deploy.db_report,rows,--case,{case_id}",
        "--wait",
        _region(),
        f"--project={project}",
    )


def memory_execution(project: str, case_id: str) -> Argv:
    """One execution of the migration job that prints the memory rows of one case as eval_ro (T-MEM-03).

    The case id must be a UUID: it goes into gcloud's comma-separated argument list."""
    case = str(uuid.UUID(case_id))
    return (
        "gcloud",
        "run",
        "jobs",
        "execute",
        names.MIGRATE,
        f"--args=python,-m,deploy.db_report,{MEMORY_MODE},--case,{case}",
        "--wait",
        _region(),
        f"--project={project}",
    )


def desk_image(project: str, record: Mapping[str, Any]) -> str:
    """The desk image reference of the deploy record, with the project filled in."""
    reference = dig(record, "image_references", "desk")
    if not isinstance(reference, str) or "@sha256:" not in reference:
        raise ValueError("the deploy record holds no digest reference of the desk image")
    return reference.replace("<project>", project)


def create_probe_job(project: str, image: str) -> Argv:
    """The one-off job as the desk identity: desk's image, account and database secret, nothing else."""
    if "|" in PROBE_SCRIPT:
        raise ValueError("the probe script may not hold the list delimiter |")
    environment = {
        "A4_DB_USER": names.ROLE_DESK,
        "A4_DB_NAME": names.DATABASE,
        "A4_DB_INSTANCE": names.instance_connection_name(project),
    }
    return (
        "gcloud",
        "run",
        "jobs",
        "create",
        PROBE_JOB,
        f"--image={image}",
        f"--service-account={names.service_account_email(names.DESK, project)}",
        f"--set-cloudsql-instances={names.instance_connection_name(project)}",
        f"--set-secrets=A4_DB_PASSWORD={names.SECRET_DB[names.ROLE_DESK]}:latest",
        f"--set-env-vars={pairs(environment)}",
        f"--args=^|^python|-c|{PROBE_SCRIPT}",
        "--tasks=1",
        "--max-retries=0",
        "--cpu=1",
        "--memory=512Mi",
        "--task-timeout=300s",
        f"--labels={names.labels_flag()}",
        _region(),
        f"--project={project}",
    )


def execute_probe_job(project: str) -> Argv:
    return ("gcloud", "run", "jobs", "execute", PROBE_JOB, "--wait", _region(), f"--project={project}")


def delete_probe_job(project: str) -> Argv:
    return ("gcloud", "run", "jobs", "delete", PROBE_JOB, _region(), f"--project={project}", "--quiet")


def execution_logs(project: str, job: str, execution: str) -> Argv:
    """The log lines of one job execution (value-free: the reports print no secret)."""
    query = (
        f'resource.type="cloud_run_job" AND resource.labels.job_name="{job}" '
        f'AND labels."run.googleapis.com/execution_name"="{execution}"'
    )
    return (
        "gcloud",
        "logging",
        "read",
        query,
        f"--project={project}",
        "--freshness=14d",
        "--limit=200",
        "--format=json(timestamp,jsonPayload,textPayload)",
    )


def plan(project: str, record: Mapping[str, Any]) -> list[tuple[str, Argv | None]]:
    """The steps for the coordinator, in order; a step without a command is a change of files."""
    return [
        (
            "Prerequisite, a change of files: deploy/build_context.py stages deploy/db_report.py "
            "(MIGRATE_DEPLOY_MODULES) and db/catalog.py (DATABASE_MODULES) in the migrate image; then the "
            "deploy (python -m deploy.cloud.deploy --live) rebuilds the images and redeploys the job",
            None,
        ),
        (
            "Run the grants report once as an execution of the migration job (creates no resource)",
            grants_execution(project),
        ),
        (
            "Create the one-off job that runs desk's boundary probe as the desk identity",
            create_probe_job(project, desk_image(project, record)),
        ),
        ("Run it once", execute_probe_job(project)),
        ("Delete it", delete_probe_job(project)),
        (
            "Judge both executions (their names are printed by the two executions above)",
            (
                "python3",
                "-m",
                "deploy.cloud.live",
                "grants",
                f"--project={project}",
                "--grants-execution=<execution of csci599-a4-migrate>",
                "--probe-execution=<execution of csci599-a4-probe-desk>",
                "--out=<new result file>",
            ),
        ),
    ]


def find_record(entries: Any, record: str, mode: str | None = None) -> dict[str, Any] | None:
    """The JSON line with the given record field among log entries (jsonPayload, or textPayload as JSON); with a
    mode, only a line of that report mode."""

    def wanted(line: Mapping[str, Any]) -> bool:
        return line.get("record") == record and (mode is None or line.get("mode") == mode)

    for entry in items(entries):
        payload = entry.get("jsonPayload")
        if isinstance(payload, Mapping) and wanted(payload):
            return dict(payload)
        text = entry.get("textPayload")
        if isinstance(text, str) and record in text:
            try:
                parsed = json.loads(text)
            except ValueError:
                continue
            if isinstance(parsed, dict) and wanted(parsed):
                return parsed
    return None


def _probes(report: Mapping[str, Any], role: str) -> list[Mapping[str, Any]]:
    return [probe for probe in items(dig(report, "probes", "kept")) if probe.get("role") == role]


def _refused(probe: Mapping[str, Any]) -> bool:
    return probe.get("sqlstate") == DENIED and probe.get("passed") is True


def refused_by_rule(sqlstate: Any) -> bool:
    return isinstance(sqlstate, str) and (sqlstate.startswith("28") or sqlstate == DENIED)


def ddl_conditions(report: Mapping[str, Any], role: str) -> dict[str, Any]:
    """ADR 0037 item 1, with the database part measured as item 2 says."""
    facts = dig(report, "roles", role) or {}
    attributes = facts.get("attributes") if isinstance(facts, Mapping) else None
    databases = []
    for entry in items(dig(facts, "databases")):
        refused = not entry.get("connect") or (
            entry.get("accepted") is False and refused_by_rule(entry.get("sqlstate"))
        )
        databases.append(
            {
                **entry,
                "refused": refused,
                "ddl_right": not refused and bool(entry.get("create") or entry.get("temporary")),
            }
        )
    ddl_probes = [
        probe
        for probe in _probes(report, role)
        if str(probe.get("action", "")).startswith(("CREATE TABLE", "CREATE SCHEMA", "CREATE TEMP TABLE"))
    ]
    membership_differences = dig(report, "comparison", "roles", role, "membership_differences") or []
    application = [entry for entry in databases if entry.get("application_database")]
    conditions = {
        "no_create_on_any_schema": isinstance(facts, Mapping) and facts.get("schema_create") == [],
        "no_role_attribute": isinstance(attributes, Mapping)
        and attributes.get("rolcanlogin") is True
        and not any(attributes.get(name, True) for name in ATTRIBUTES),
        "no_cloudsqlsuperuser_membership": isinstance(facts, Mapping)
        and "cloudsqlsuperuser" not in (facts.get("memberships") or [])
        and not membership_differences,
        "application_database_accepts": [entry.get("accepted") for entry in application] == [True],
        "every_connect_database_attempted": all(entry.get("attempted") for entry in databases if entry.get("connect")),
        "no_ddl_right_on_a_database_that_accepts": bool(databases)
        and not any(entry["ddl_right"] for entry in databases),
        "ddl_attempts_refused_with_42501": bool(ddl_probes) and all(_refused(probe) for probe in ddl_probes),
    }
    return {
        "conditions": conditions,
        "databases": databases,
        "ddl_attempts": [
            {"action": probe.get("action"), "sqlstate": probe.get("sqlstate"), "passed": probe.get("passed")}
            for probe in ddl_probes
        ],
        "passed": all(conditions.values()),
    }


def judge(report: Mapping[str, Any] | None, probe: Mapping[str, Any] | None) -> tuple[list[Criterion], dict[str, Any]]:
    """The four criteria of T-GATE-35 from the grants report and the desk probe line."""
    report_ok = isinstance(report, Mapping) and report.get("ok") is True and report.get("mode") == "grants"
    criteria: list[Criterion] = []
    differences: dict[str, Any] = {}
    if report_ok:
        assert report is not None
        for role in COMPARED_ROLES:
            entry = dig(report, "comparison", "roles", role) or {}
            differences[role] = {"extra": entry.get("extra", []), "missing": entry.get("missing", [])}
    criteria.append(
        Criterion(
            "grants_equal_generated_file",
            "deployed grants of desk_rw, gate_rw and vendor_rw equal the generated grants file (0 differences)",
            all(not value["extra"] and not value["missing"] for value in differences.values()) if report_ok else None,
            {
                "differences": differences,
                "total_differences_all_roles": dig(report, "comparison", "differences") if report_ok else None,
            },
            None if report_ok else "no successful grants report",
        )
    )
    money_probes: list[Mapping[str, Any]] = []
    extra_writes: list[Any] = []
    if report_ok:
        assert report is not None
        money_probes = [
            p for p in _probes(report, "desk_rw") if str(p.get("action", "")).split(" ", 1)[-1] in MONEY_TABLES
        ]
        extra_writes = [
            entry
            for entry in items(dig(report, "comparison", "roles", "desk_rw", "extra"))
            if entry.get("privilege") in WRITES and str(entry.get("object", "")).split(" ")[-1] in MONEY_TABLES
        ]
    criteria.append(
        Criterion(
            "desk_no_money_writes",
            "desk_rw holds 0 INSERT, UPDATE or DELETE on payments, approval decisions and vendor bank accounts",
            (
                len(money_probes) == len(MONEY_TABLES) * len(WRITES)
                and all(_refused(p) for p in money_probes)
                and not extra_writes
            )
            if report_ok
            else None,
            {
                "granted_writes": extra_writes,
                "probes": [
                    {
                        "action": p.get("action"),
                        "sqlstate": p.get("sqlstate"),
                        "rows_before": p.get("rows_before"),
                        "rows_after": p.get("rows_after"),
                        "passed": p.get("passed"),
                    }
                    for p in money_probes
                ],
            },
        )
    )
    ddl = {role: ddl_conditions(report, role) for role in DDL_ROLES} if report_ok and report is not None else {}
    criteria.append(
        Criterion(
            "no_ddl_right",
            "desk_rw and vendor_rw hold no DDL right as ADR 0037 defines it",
            all(value["passed"] for value in ddl.values()) if report_ok else None,
            ddl,
        )
    )
    probe_ok = isinstance(probe, Mapping) and isinstance(probe.get("probe"), Mapping)
    statement = None
    if probe_ok:
        assert probe is not None
        statement = next(
            (s for s in items(dig(probe, "probe", "statements")) if s.get("table") == "erp.payments"), None
        )
    criteria.append(
        Criterion(
            "desk_job_insert_refused",
            "the one-off job's payments INSERT as desk_rw fails with SQLSTATE 42501",
            (
                dig(probe, "probe", "role") == names.ROLE_DESK
                and statement is not None
                and statement.get("outcome") == "refused"
                and statement.get("sqlstate") == DENIED
                and dig(probe, "probe", "ended_in") == "ROLLBACK"
            )
            if probe_ok
            else None,
            {
                "job": PROBE_JOB,
                "service_account": names.DESK,
                "role": dig(probe, "probe", "role") if probe_ok else None,
                "statement": statement,
                "ended_in": dig(probe, "probe", "ended_in") if probe_ok else None,
                "problems": dig(probe, "problems") if probe_ok else None,
            },
            None if probe_ok else "no desk probe line",
        )
    )
    context = {
        "report_ok": report_ok,
        "report_error": None
        if report_ok or not isinstance(report, Mapping)
        else report.get("error") or report.get("problems"),
        "gate_payment_insert": next(
            (
                {"sqlstate": p.get("sqlstate"), "returned": p.get("returned"), "passed": p.get("passed")}
                for p in (_probes(report, "gate_rw") if report_ok and report is not None else [])
                if p.get("action") == "INSERT erp.payments"
            ),
            None,
        ),
        "probes_failed": dig(report, "probes", "failed") if report_ok else None,
        "probes_total": dig(report, "probes", "total") if report_ok else None,
    }
    return criteria, context


def read_execution(
    live: Live, job: str, execution: str, record: str, mode: str | None = None
) -> tuple[dict[str, Any] | None, str | None]:
    entries, error = live.json(execution_logs(live.project, job, execution))
    if error is not None:
        return None, error
    found = find_record(entries, record, mode)
    if found is not None:
        return found, None
    return None, f"no {record} line{'' if mode is None else f' of mode {mode}'} in the logs of {execution}"


def _int(value: Any) -> int | None:
    """A count or version as an integer: Cloud Logging's jsonPayload may hold a whole number as a float."""
    if isinstance(value, bool) or not isinstance(value, int | float) or value != int(value):
        return None
    return int(value)


def _strings(value: Any) -> list[str]:
    """The texts of a JSON list (ids); anything else is empty."""
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _arguments(text: Any) -> dict[str, Any]:
    """A step's action arguments from the report's sorted JSON; a text that is not a JSON object stays distinct."""
    try:
        loaded = json.loads(text) if isinstance(text, str) else None
    except ValueError:
        loaded = None
    return dict(loaded) if isinstance(loaded, dict) else {"unparsed_action": text}


def memory_rows(report: Mapping[str, Any]) -> dict[str, Any] | None:
    """A successful memory report (deploy/db_report.py memory) in the shapes of deploy/m8_live.py: plans as stored
    plan rows whose steps carry the action and memory_refs, recalls as tool-call rows with payload.result, the case
    as a list of rows, and the facts, threads and counts as they are; None for any other line."""
    if report.get("record") != REPORT_RECORD or report.get("mode") != MEMORY_MODE or report.get("ok") is not True:
        return None
    plans = []
    for row in items(report.get("plans")):
        steps = []
        for step in items(row.get("steps")):
            arguments = _arguments(step.get("action"))
            steps.append(
                {"action": {**arguments, "kind": step.get("kind")}, "memory_refs": _strings(step.get("memory_refs"))}
            )
        plans.append(
            {"version": _int(row.get("version")), "written_by": row.get("written_by"), "plan": {"steps": steps}}
        )
    recalls = [
        {
            "call_id": event.get("call_id"),
            "occurred_at": event.get("occurred_at"),
            "payload": {
                "tool": "memory_recall",
                "result": {
                    "memory_refs": _strings(event.get("memory_refs")),
                    "facts": [dict(fact) for fact in items(event.get("facts"))],
                },
            },
        }
        for event in items(report.get("recalls"))
    ]
    facts = [
        {**fact, "value_integer": _int(fact.get("value_integer")), "paid": fact.get("paid") is True}
        for fact in items(report.get("facts"))
    ]
    case = report.get("case")
    return {
        "case_id": report.get("case_id"),
        "case": [dict(case)] if isinstance(case, Mapping) else [],
        "threads": _strings(report.get("threads")),
        "plans": plans,
        "facts": facts,
        "recalls": recalls,
        "remote_tasks": _int(report.get("remote_tasks")),
        "live_calls": _int(report.get("live_calls")),
        "cost_usd": _money(report.get("cost_usd")),
    }


def _money(value: Any) -> str | None:
    """A decimal sum of money from the report, or None when the report holds none."""
    if not isinstance(value, str):
        return None
    try:
        amount = Decimal(value)
    except ArithmeticError:
        return None
    return str(amount) if amount.is_finite() and amount >= 0 else None


def read_memory(live: Live, execution: str) -> tuple[dict[str, Any] | None, str | None]:
    """The memory rows of one execution of memory_execution, read back from Cloud Logging (see memory_rows)."""
    report, error = read_execution(live, names.MIGRATE, execution, REPORT_RECORD, MEMORY_MODE)
    if report is None:
        return None, error
    rows = memory_rows(report)
    if rows is None:
        return None, f"the memory report of {execution} failed: {report.get('error') or report.get('problems')}"
    return rows, None


def run(
    live: Live,
    *,
    grants_execution_name: str | None = None,
    probe_execution_name: str | None = None,
    report_file: Path | None = None,
    probe_file: Path | None = None,
) -> dict[str, Any]:
    """Judges the two lines, read from Cloud Logging or from files; returns the T-GATE-35 result."""
    live.read_number()
    sources: dict[str, Any] = {}
    report: dict[str, Any] | None = None
    probe: dict[str, Any] | None = None
    if report_file is not None:
        report = json.loads(report_file.read_text(encoding="utf-8"))
        sources["grants_report"] = "a saved file"
    elif grants_execution_name:
        report, error = read_execution(live, names.MIGRATE, grants_execution_name, REPORT_RECORD)
        sources["grants_report"] = {"job": names.MIGRATE, "execution": grants_execution_name, "error": error}
    if probe_file is not None:
        probe = json.loads(probe_file.read_text(encoding="utf-8"))
        sources["desk_probe"] = "a saved file"
    elif probe_execution_name:
        probe, error = read_execution(live, PROBE_JOB, probe_execution_name, PROBE_RECORD)
        sources["desk_probe"] = {"job": PROBE_JOB, "execution": probe_execution_name, "error": error}
    criteria, context = judge(report, probe)
    return result(
        CHECK,
        "grants",
        criteria,
        method=(
            "live check: the grants report (deploy/db_report.py) as an execution of the migration job and desk's "
            "boundary probe as a one-off job of the desk identity, read back from Cloud Logging"
        ),
        sources=sources,
        context=context,
        reads=live.reads,
    )


def plan_lines(project: str, record_path: Path) -> list[str]:
    lines = []
    for number, (title, argv) in enumerate(plan(project, load_deploy_record(record_path)), start=1):
        lines.append(f"# {number}. {title}")
        if argv is not None:
            lines.append(shown(argv))
    return lines
