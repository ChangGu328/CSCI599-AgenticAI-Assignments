"""The local probe client of spike A-4 (check T-DEP-01; T-DEP-02 and T-GATE-30 also read its record).

It records the service and job descriptions and the creation time of each resource, takes one
cold-start sample per service, has each service run the database checks as its own role, has each
service hold its pools at their ceiling while the connection census counts every session of the
instance, and evaluates the numeric gate of plan Section 13: the vector extension exists;
migrations and checkpointer setup ran as the migration role in a one-off job and desk_rw holds no
DDL right; the connections of three services at the planned concurrency, from the measured
per-instance ceilings, stay under max_connections minus the reserved slots; INSERT into payments is
refused (42501) as desk_rw and allowed as gate_rw; cold start is measured and recorded.

The census runs with the rights of the migration role. When that role reads all statistics, the
count of client sessions is exact; otherwise a session whose type it may not see is counted as a
client session, so the count is an upper bound and the record says so. Nothing is left out.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from .. import commands, names
from ..evidence import utc_now
from ..probing import Answer, Condition, ProbeContext, context_plan, describe_services, dig, gate, mapping
from ..runner import shown
from .checks import SUCCEEDED

CHECK_IDS = ("T-DEP-01",)
INSUFFICIENT_PRIVILEGE = "42501"
CHECKPOINT_TABLES = {"checkpoint_blobs", "checkpoint_migrations", "checkpoint_writes", "checkpoints"}
# A sample is cold when the process started during the request: its uptime when it answered is at
# most the request's latency (plus this margin) and it had served no request before.
COLD_MARGIN_SECONDS = 0.5
# The migration job holds one connection while it runs; the budget counts it as a one-off client.
ONE_OFF_CONNECTIONS = 1
CLIENT_BACKEND = "client backend"
SPIKE_ROLES = (names.ROLE_DESK, names.ROLE_GATE, names.ROLE_MIGRATE)
COUNTERPARTY = "counterparty (planned; modelled on gate)"


def plan(project: str) -> list[str]:
    """What a live run does, for the dry run."""
    return [
        *context_plan(project),
        f"read: {shown(commands.describe_job(project, names.MIGRATE))}",
        f"read: {shown(commands.job_executions(project, names.MIGRATE))}",
        f"read: {shown(commands.describe_job(project, names.SCHED))}",
        f"read: {shown(commands.describe_sql_instance(project))}",
        *(f"read: {shown(commands.describe_secret(project, secret))}" for secret in names.SECRET_BY_ROLE.values()),
        f"read: {shown(commands.describe_repository(project))}",
        "optionally wait --idle-minutes, then GET /healthz on desk and on gate (the cold-start samples)",
        "POST /probe/database on desk (as desk_rw) and on gate (as gate_rw)",
        "POST /probe/db-hold on desk, then on gate: each holds its pools at their ceiling and runs the "
        "connection census on a held connection",
    ]


def migrate_job_summary(job: Any, executions: Any) -> dict[str, Any]:
    runs = executions if isinstance(executions, list) else []
    return {
        "name": dig(job, "metadata", "name"),
        "created_at": dig(job, "metadata", "creationTimestamp"),
        "service_account": dig(job, "spec", "template", "spec", "template", "spec", "serviceAccountName"),
        "executions": [
            {
                "name": dig(run, "metadata", "name"),
                "created_at": dig(run, "metadata", "creationTimestamp"),
                "succeeded": dig(run, "status", "succeededCount") or 0,
                "failed": dig(run, "status", "failedCount") or 0,
                "completed_at": dig(run, "status", "completionTime"),
            }
            for run in runs
        ],
    }


def resource_inventory(
    ctx: ProbeContext, services: Sequence[Mapping[str, Any]], job: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """Each approved resource with its creation time where the API reports one (for T-GATE-30)."""
    inventory: list[dict[str, Any]] = [
        {"type": "Cloud Run service", "name": service["name"], "created_at": service["created_at"]}
        for service in services
    ]
    inventory.append({"type": "Cloud Run job", "name": job["name"], "created_at": job["created_at"]})
    sched = ctx.gcloud_json(commands.describe_job(ctx.project, names.SCHED))
    inventory.append(
        {"type": "Cloud Run job", "name": names.SCHED, "created_at": dig(sched, "metadata", "creationTimestamp")}
    )
    sql = ctx.gcloud_json(commands.describe_sql_instance(ctx.project))
    inventory.append({"type": "Cloud SQL instance", "name": names.SQL_INSTANCE, "created_at": dig(sql, "createTime")})
    for secret in names.SECRET_BY_ROLE.values():
        described = ctx.gcloud_json(commands.describe_secret(ctx.project, secret))
        inventory.append({"type": "Secret Manager secret", "name": secret, "created_at": dig(described, "createTime")})
    repository = ctx.gcloud_json(commands.describe_repository(ctx.project))
    inventory.append(
        {"type": "Artifact Registry repository", "name": names.REPOSITORY, "created_at": dig(repository, "createTime")}
    )
    inventory += [
        {"type": "Service account", "name": account, "created_at": None, "note": "the IAM API reports no creation time"}
        for account in names.SERVICE_ACCOUNTS
    ]
    return inventory


def cold_sample(service: str, answer: Answer) -> dict[str, Any]:
    body = answer.body if isinstance(answer.body, Mapping) else {}
    uptime = body.get("uptime_seconds")
    requests_before = body.get("requests_before")
    cold = (
        answer.status == 200
        and requests_before == 0
        and isinstance(uptime, int | float)
        and uptime <= answer.elapsed_ms / 1000 + COLD_MARGIN_SECONDS
    )
    return {
        "service": service,
        "status": answer.status,
        "latency_ms": answer.elapsed_ms,
        "uptime_seconds": uptime,
        "requests_before": requests_before,
        "revision": answer.revision,
        "cold": cold,
    }


def held_connections(ctx: ProbeContext) -> dict[str, Any]:
    """Each service holds its pools at their ceiling and counts the sessions while they are held."""
    results: dict[str, Any] = {}
    for service in names.SERVICES:
        answer = ctx.call(service, "POST", "/probe/db-hold", {})
        results[service] = {"status": answer.status, "body": answer.body, "revision": answer.revision}
    return results


def _rows(value: Any) -> list[Mapping[str, Any]]:
    return [row for row in value if isinstance(row, Mapping)] if isinstance(value, list) else []


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def summarize_census(rows: Any) -> dict[str, Any]:
    """Client sessions per role and database from the census rows.

    A session of a visible type counts when it is a client backend. A session whose type the
    observer may not see (session_type null) counts as a client session when it has a role, so the
    count is an upper bound rather than a silent undercount; a row without a role is a server
    process, which takes no connection slot."""
    census = _rows(rows)
    clients: dict[tuple[str, str], int] = {}
    hidden: dict[tuple[str, str], int] = {}
    for row in census:
        role = str(row.get("role_name") or "")
        if not role:
            continue
        key = (str(row.get("database_name") or ""), role)
        clients.setdefault(key, 0)
        hidden.setdefault(key, 0)
        kind = row.get("session_type")
        if kind is None:
            hidden[key] += _count(row.get("sessions"))
        elif kind == CLIENT_BACKEND:
            clients[key] += _count(row.get("sessions"))
    sessions = [
        {
            "database_name": database,
            "role_name": role,
            "client_sessions": clients[(database, role)],
            "hidden_sessions": hidden[(database, role)],
            "counted": clients[(database, role)] + hidden[(database, role)],
        }
        for database, role in sorted(clients)
    ]
    observers = sorted({str(row.get("observer")) for row in census})
    reads_all = bool(census) and all(row.get("observer_reads_all_stats") is True for row in census)
    others = sum(clients[key] + hidden[key] for key in clients if key[1] not in SPIKE_ROLES)
    exact = reads_all and not any(hidden.values())
    return {
        "rows": len(census),
        "observer": observers[0] if len(observers) == 1 else observers,
        "observer_reads_all_stats": reads_all,
        "count_basis": "exact" if exact else "upper bound (sessions of hidden type counted as client sessions)",
        "sessions": sessions,
        "other_roles_sessions": others,
    }


def hold_measurement(service: str, held: Mapping[str, Any]) -> dict[str, Any]:
    """What one service's hold showed: whether its pools reached the configured ceiling at once
    (distinct backend process ids while the census ran), and whether the census counted them."""
    status = held.get("status")
    body = mapping(held.get("body"))
    configured = _count(dig(body, "configured", "ceiling"))
    distinct = _count(body.get("distinct_backend_pids"))
    census = summarize_census(body.get("census"))
    role = commands.DB_ROLE_OF_SERVICE[service]
    counted = sum(
        _count(item.get("counted"))
        for item in _rows(census["sessions"])
        if item.get("role_name") == role and item.get("database_name") == names.DATABASE
    )
    reached = (
        status == 200 and configured > 0 and distinct == configured and body.get("census_taken_while_all_held") is True
    )
    return {
        "service": service,
        "status": status,
        "error": body.get("error"),
        "configured_ceiling": configured,
        "distinct_backend_pids": distinct,
        "reached_ceiling_at_once": reached,
        "role": role,
        "role_sessions_counted": counted,
        "measured": reached and census["rows"] > 0 and counted >= distinct,
        "census": census,
    }


def _setting(rows: Any, name: str) -> int:
    for row in _rows(rows):
        if row.get("name") == name:
            try:
                return int(str(row.get("setting", "")))
            except ValueError:
                return 0
    return 0


def _instances(value: Any) -> int | None:
    try:
        number = int(str(value))
    except ValueError:
        return None
    return number if number > 0 else None


def connection_budget(
    services: Sequence[Mapping[str, Any]], measurements: Mapping[str, Mapping[str, Any]], settings_rows: Any
) -> dict[str, Any]:
    """The projected peak of three services (desk, gate, and the planned counterparty, modelled on
    gate, which hosts the A2A task store in this spike) from the measured per-instance ceilings at
    the maximum instances of their descriptions, plus the migration job and every other role's
    sessions counted by the census, against max_connections minus the reserved slots. A missing
    measurement or a missing maximum makes the budget fail, never a default."""
    by_name = {service.get("name"): service for service in services}
    planned: list[dict[str, Any]] = []
    for service, label in ((names.DESK, names.DESK), (names.GATE, names.GATE), (names.GATE, COUNTERPARTY)):
        measured = measurements.get(service, {})
        planned.append(
            {
                "service": label,
                "max_instances": _instances(by_name.get(service, {}).get("max_scale")),
                "per_instance_measured": _count(measured.get("distinct_backend_pids"))
                if measured.get("measured")
                else 0,
                "per_instance_configured": measured.get("configured_ceiling"),
            }
        )
    valid = all(item["max_instances"] and item["per_instance_measured"] > 0 for item in planned)
    service_peak = sum((item["max_instances"] or 0) * item["per_instance_measured"] for item in planned)
    other_roles = max(
        (_count(dig(item, "census", "other_roles_sessions")) for item in measurements.values()), default=0
    )
    peak = service_peak + ONE_OFF_CONNECTIONS + other_roles
    maximum = _setting(settings_rows, "max_connections")
    superuser_reserved = _setting(settings_rows, "superuser_reserved_connections")
    reserved = superuser_reserved + _setting(settings_rows, "reserved_connections")
    bases = sorted({str(dig(item, "census", "count_basis")) for item in measurements.values()})
    return {
        "basis": "measured per-instance ceilings; sessions of other roles from the census taken during the holds",
        "count_basis": bases,
        "services": planned,
        "service_peak": service_peak,
        "one_off_connections": ONE_OFF_CONNECTIONS,
        "other_roles_sessions": other_roles,
        "projected_peak": peak,
        "max_connections": maximum,
        "reserved": reserved,
        "usable": maximum - reserved,
        "measurements_valid": valid,
        "under_limit": valid and maximum > 0 and peak < maximum - reserved,
    }


def _latest_outcomes(desk: Mapping[str, Any]) -> Mapping[str, Any]:
    runs = _rows(desk.get("migration_runs"))
    return mapping(runs[0].get("outcomes")) if runs else {}


def _desk_holds_no_ddl(desk: Mapping[str, Any]) -> Condition:
    databases = _rows(desk.get("database_rights"))
    schemas = _rows(desk.get("schema_rights"))
    attempts = mapping(desk.get("ddl_attempts"))
    attributes = mapping(desk.get("attributes"))
    current = dig(desk, "identity", "database_name")
    measured = [str(row.get("database_name")) for row in databases]

    def holding(rows: list[Mapping[str, Any]], key: str, right: str) -> list[str]:
        """The names whose right is anything but a plain false: a missing answer counts as a right."""
        return [str(row.get(key)) for row in rows if row.get(right) is not False]

    observed = {
        "databases_measured": measured,
        "databases_with_create": holding(databases, "database_name", "can_create"),
        "databases_with_temporary": holding(databases, "database_name", "can_use_temporary"),
        # Not a DDL right, and recorded as what is left: the databases desk_rw can still connect to.
        "databases_it_can_connect_to": [str(row.get("database_name")) for row in databases if row.get("can_connect")],
        "schemas_measured": len(schemas),
        "schemas_with_create": holding(schemas, "schema_name", "can_create"),
        "ddl_attempts": attempts,
        "attributes": attributes,
        "cloudsqlsuperuser_member": desk.get("cloudsqlsuperuser_member"),
        "public_rights_left_by_the_migration": _latest_outcomes(desk).get("public_database_rights"),
    }
    passed = (
        bool(databases)
        and current in measured
        and not observed["databases_with_create"]
        and not observed["databases_with_temporary"]
        and bool(schemas)
        and not observed["schemas_with_create"]
        and bool(attempts)
        and all(state == INSUFFICIENT_PRIVILEGE for state in attempts.values())
        and bool(attributes)
        and not any(attributes.values())
        and desk.get("cloudsqlsuperuser_member") is not True
    )
    return Condition(
        "desk-holds-no-ddl-right",
        "desk_rw holds no CREATE and no TEMPORARY right on any database that accepts connections and no "
        "CREATE right on any schema of the spike database, has no role attribute and is not a member of "
        "cloudsqlsuperuser, and its CREATE TABLE, CREATE TEMPORARY TABLE and CREATE SCHEMA attempts in the "
        "spike database are refused with 42501; the databases it can still connect to are recorded",
        passed,
        observed,
    )


def _migration_ran_as_migrate(desk: Mapping[str, Any], job: Mapping[str, Any]) -> Condition:
    runs = _rows(desk.get("migration_runs"))
    in_job = [
        run
        for run in runs
        if run.get("executed_as") == names.ROLE_MIGRATE
        and run.get("session_role") == names.ROLE_MIGRATE
        and str(run.get("execution", "")).startswith(names.MIGRATE)
    ]
    executions = _rows(job.get("executions"))
    succeeded = sum(int(run.get("succeeded") or 0) for run in executions)
    account = str(job.get("service_account") or "")
    passed = bool(in_job) and succeeded >= 1 and account.startswith(f"{names.MIGRATE}@")
    observed = {
        "runs_as_migrate_in_job": len(in_job),
        "succeeded_executions": succeeded,
        "job_service_account": account,
    }
    return Condition(
        "migration-ran-as-migration-role-in-job",
        "migrations and checkpointer setup ran as the migration role in a one-off Cloud Run job",
        passed,
        observed,
    )


def _migration_owns_objects(desk: Mapping[str, Any]) -> Condition:
    tables = _rows(desk.get("table_owners"))
    owners = sorted({str(row.get("owner")) for row in tables})
    present = {(str(row.get("schema_name")), str(row.get("table_name"))) for row in tables}
    checkpoint = {table for schema, table in present if schema == "checkpoint"}
    passed = (
        owners == [names.ROLE_MIGRATE]
        and CHECKPOINT_TABLES.issubset(checkpoint)
        and ("vendor", names.TASK_TABLE) in present
        and ("erp", "payments") in present
    )
    observed = {"owners": owners, "checkpoint_tables": sorted(checkpoint), "tables": len(tables)}
    return Condition(
        "migration-role-owns-every-table",
        "the checkpoint tables, the A2A task table and payments exist and the migration role owns them",
        passed,
        observed,
    )


def _pools_measured(measurements: Mapping[str, Mapping[str, Any]]) -> Condition:
    per_service = [measurements.get(service, {}) for service in names.SERVICES]
    observed = {
        str(item.get("service")): {
            key: item.get(key)
            for key in ("status", "error", "configured_ceiling", "distinct_backend_pids", "role_sessions_counted")
        }
        | {"count_basis": dig(item, "census", "count_basis")}
        for item in per_service
        if item
    }
    return Condition(
        "pools-reach-their-ceiling-and-are-counted",
        "desk and gate each hold their pools at the configured per-instance ceiling at once (as many "
        "distinct backend process ids), and the connection census, taken on a held connection with the "
        "rights of the migration role, counts at least that many sessions of the service's role in the "
        "spike database",
        bool(per_service) and all(item.get("measured") is True for item in per_service),
        observed,
    )


def evaluate(record: Mapping[str, Any]) -> list[Condition]:
    desk = mapping(record.get("desk_database"))
    gate_db = mapping(record.get("gate_database"))
    budget = mapping(record.get("connection_budget"))
    measurements = mapping(record.get("connection_measurements"))
    extension = _rows(desk.get("vector_extension"))
    conditions = [
        Condition(
            "vector-extension", "the vector extension is created in the spike database", bool(extension), extension
        ),
        _migration_ran_as_migrate(desk, mapping(record.get("migrate_job"))),
        _migration_owns_objects(desk),
        _desk_holds_no_ddl(desk),
        Condition(
            "payments-insert-refused-to-desk",
            "INSERT into erp.payments as desk_rw is refused with SQLSTATE 42501",
            desk.get("payment_insert") == INSUFFICIENT_PRIVILEGE,
            desk.get("payment_insert"),
        ),
        Condition(
            "payments-insert-allowed-to-gate",
            "INSERT into erp.payments as gate_rw succeeds (in a transaction that is rolled back)",
            gate_db.get("payment_insert") == SUCCEEDED,
            gate_db.get("payment_insert"),
        ),
        _pools_measured(measurements),
        Condition(
            "connections-under-limit",
            "the projected peak (the measured per-instance ceilings of desk, gate and the counterparty, "
            "modelled on gate, at their maximum instances, plus the migration job and the sessions of every "
            "other role that the census counted) stays under max_connections minus the reserved slots",
            bool(budget.get("under_limit")),
            {
                key: budget.get(key)
                for key in (
                    "projected_peak",
                    "service_peak",
                    "one_off_connections",
                    "other_roles_sessions",
                    "max_connections",
                    "reserved",
                    "usable",
                    "count_basis",
                )
            },
        ),
    ]
    samples = [sample for sample in record.get("cold_starts", []) if isinstance(sample, Mapping)]
    conditions += [
        Condition(
            f"cold-start-measured-{sample['service']}",
            "a cold start of the service is measured and recorded",
            bool(sample.get("cold")),
            sample.get("latency_ms"),
        )
        for sample in samples
    ]
    return conditions


def run(ctx: ProbeContext, record: dict[str, Any], *, idle_minutes: float = 0.0) -> None:
    """Fills the record step by step, so that a probe that stops keeps what it measured."""
    services = describe_services(ctx)
    record["service_descriptions"] = services
    job = migrate_job_summary(
        ctx.gcloud_json(commands.describe_job(ctx.project, names.MIGRATE)),
        ctx.gcloud_json(commands.job_executions(ctx.project, names.MIGRATE)),
    )
    record["migrate_job"] = job
    record["resource_inventory"] = resource_inventory(ctx, services, job)
    if idle_minutes > 0:
        ctx.say(f"waiting {idle_minutes} minutes without calling the services, so that they scale to zero")
        ctx.sleep(idle_minutes * 60)
    record["cold_starts"] = [cold_sample(service, ctx.call(service, "GET", "/healthz")) for service in names.SERVICES]
    health = {service: ctx.call(service, "GET", "/healthz").body for service in names.SERVICES}
    record["service_health"] = health
    for service, key in ((names.DESK, "desk_database"), (names.GATE, "gate_database")):
        answer = ctx.call(service, "POST", "/probe/database")
        record[key] = answer.body if answer.status == 200 else {"status": answer.status, "body": answer.body}
    held = held_connections(ctx)
    record["held_connections"] = held
    measurements = {service: hold_measurement(service, mapping(held.get(service))) for service in names.SERVICES}
    record["connection_measurements"] = measurements
    settings_rows = dig(record, "desk_database", "connection_settings")
    record["connection_budget"] = connection_budget(services, measurements, settings_rows)
    record["gate"] = gate(evaluate(record))
    record["finished_at_utc"] = utc_now()
