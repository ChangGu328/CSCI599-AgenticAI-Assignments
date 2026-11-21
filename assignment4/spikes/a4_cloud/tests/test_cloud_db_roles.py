"""Spike A-4 offline (supports T-DEP-01): the migration SQL gives desk_rw no DDL right and no payment
insert, the census counts every session through a function with the migration role's rights, the
in-service checks report what they find, and the probe's gate evaluates a record from measurements."""

from __future__ import annotations

import copy
import unittest
from collections.abc import Callable, Sequence
from typing import Any, cast

import psycopg
from cloudspike import names
from cloudspike.db_roles import checks, migrate, probe, schema
from cloudspike.db_roles.checks import SUCCEEDED, QueryError, database_report
from cloudspike.probing import Answer

DESK = names.ROLE_DESK
GATE = names.ROLE_GATE
SETTINGS = [
    {"name": "max_connections", "setting": "25"},
    {"name": "superuser_reserved_connections", "setting": "3"},
    {"name": "reserved_connections", "setting": "0"},
]
SERVICES = [{"name": names.DESK, "max_scale": "2"}, {"name": names.GATE, "max_scale": "2"}]


class SchemaTests(unittest.TestCase):
    def test_desk_never_receives_a_write_on_payments_or_any_create(self) -> None:
        for grant in schema.GRANTS:
            if grant.endswith(f"TO {DESK}") or f" {DESK}," in grant:
                self.assertFalse("erp.payments" in grant and "INSERT" in grant, grant)
            self.assertNotIn("CREATE", grant)
        self.assertIn(f"GRANT SELECT, INSERT ON erp.payments TO {GATE}", schema.GRANTS)
        self.assertIn(f"GRANT SELECT ON erp.payments TO {DESK}", schema.GRANTS)

    def test_public_loses_its_default_rights_and_the_services_may_only_connect(self) -> None:
        rendered = [statement.as_string(None) for statement in schema.database_statements("spike")]
        self.assertIn('REVOKE ALL ON DATABASE "spike" FROM PUBLIC', rendered)
        self.assertIn(f'GRANT CONNECT ON DATABASE "spike" TO "{DESK}", "{GATE}"', rendered)
        self.assertIn("REVOKE CREATE ON SCHEMA public FROM PUBLIC", rendered)
        for name in schema.SCHEMAS:
            self.assertIn(f'CREATE SCHEMA IF NOT EXISTS "{name}"', rendered)
        other = schema.revoke_public_database_rights("postgres").as_string(None)
        self.assertEqual(other, 'REVOKE CONNECT, TEMPORARY ON DATABASE "postgres" FROM PUBLIC')

    def test_role_statements_name_no_attribute_but_login(self) -> None:
        for exists, verb in ((False, "CREATE"), (True, "ALTER")):
            text = schema.role_statement(DESK, "value-for-tests", exists=exists).as_string(None)
            self.assertEqual(text, f"{verb} ROLE \"{DESK}\" WITH LOGIN PASSWORD 'value-for-tests'")

    def test_the_payments_table_and_the_migration_log_exist(self) -> None:
        joined = "\n".join(schema.TABLES)
        self.assertIn("CREATE TABLE IF NOT EXISTS erp.payments", joined)
        self.assertIn("CREATE TABLE IF NOT EXISTS spike_meta.migration_runs", joined)
        self.assertIn("DEFAULT current_user", joined)
        self.assertIn("ADD COLUMN IF NOT EXISTS outcomes jsonb", joined)

    def test_the_census_runs_with_the_migration_roles_rights_and_returns_counts_only(self) -> None:
        function = schema.CENSUS_FUNCTION_SQL
        self.assertIn("SECURITY DEFINER", function)
        self.assertIn("SET search_path = pg_catalog, pg_temp", function)
        self.assertIn("FROM pg_stat_activity", function)
        self.assertIn("pg_has_role(current_user, 'pg_read_all_stats', 'USAGE')", function)
        self.assertNotIn("query", function.split("AS $census$")[1])  # never a query text
        self.assertEqual(schema.FUNCTIONS[1], f"REVOKE ALL ON FUNCTION {schema.CENSUS_FUNCTION}() FROM PUBLIC")
        self.assertIn(f"GRANT EXECUTE ON FUNCTION {schema.CENSUS_FUNCTION}() TO {DESK}, {GATE}", schema.GRANTS)

    def test_the_services_count_through_the_function_not_through_pg_stat_activity(self) -> None:
        # As desk_rw or gate_rw, pg_stat_activity hides the backend type of the other role's sessions.
        self.assertIn(f"FROM {schema.CENSUS_FUNCTION}()", checks.CENSUS_SQL)
        self.assertNotIn("pg_stat_activity", checks.CENSUS_SQL)


class FakeSession:
    """Answers queries by a fragment of their text; a fragment in `failing` raises QueryError."""

    def __init__(self, rows: dict[str, list[dict[str, Any]]], attempts: dict[str, str], failing: Sequence[str] = ()):
        self._rows = rows
        self._attempts = attempts
        self._failing = failing
        self.queries: list[str] = []

    async def rows(self, query: str, params: Sequence[object] = ()) -> list[dict[str, Any]]:
        self.queries.append(query)
        for fragment in self._failing:
            if fragment in query:
                raise QueryError("42P01")
        for fragment, rows in self._rows.items():
            if fragment in query:
                return rows
        return []

    async def attempt(self, query: str, params: Sequence[object] = ()) -> str:
        for fragment, outcome in self._attempts.items():
            if fragment in query:
                return outcome
        return SUCCEEDED


DATABASES = [
    {"database_name": "postgres", "can_connect": False, "can_create": False, "can_use_temporary": False},
    {"database_name": "spike", "can_connect": True, "can_create": False, "can_use_temporary": False},
    {"database_name": "template1", "can_connect": False, "can_create": False, "can_use_temporary": False},
]


class CheckTests(unittest.IsolatedAsyncioTestCase):
    async def test_reports_refusals_rights_and_failed_sections(self) -> None:
        session = FakeSession(
            rows={
                "current_user AS role_name": [{"role_name": DESK, "session_role": DESK, "database_name": "spike"}],
                "FROM pg_roles WHERE rolname = current_user": [{"rolsuper": False, "rolcreatedb": False}],
                "rolname = 'cloudsqlsuperuser'": [{"present": True}],
                "pg_has_role": [{"member": False}],
            },
            attempts={"CREATE": "42501", "INSERT INTO erp.payments": "42501"},
            failing=["spike_meta.migration_runs"],
        )
        report = await database_report(session)
        self.assertEqual(report["identity"]["role_name"], DESK)
        self.assertIs(report["cloudsqlsuperuser_member"], False)
        self.assertEqual(set(report["ddl_attempts"].values()), {"42501"})
        self.assertEqual(report["payment_insert"], "42501")
        self.assertEqual(report["migration_runs"], {"failed_with_sqlstate": "42P01"})

    async def test_rights_are_read_for_every_connectable_database_and_every_schema(self) -> None:
        schemas = [{"schema_name": "extra", "can_create": True, "can_use": True}]
        session = FakeSession(
            rows={"FROM pg_database WHERE datallowconn": DATABASES, "FROM pg_namespace": schemas}, attempts={}
        )
        report = await database_report(session)
        self.assertEqual(report["database_rights"], DATABASES)  # every database, not only the current one
        self.assertEqual(report["schema_rights"], schemas)  # every schema, not a fixed list
        rights_query = next(query for query in session.queries if "has_database_privilege" in query)
        self.assertNotIn("current_database()", rights_query)
        self.assertIn("'CONNECT'", rights_query)
        schema_query = next(query for query in session.queries if "FROM pg_namespace" in query)
        self.assertNotIn("ANY(", schema_query)

    async def test_the_report_reads_the_census_and_the_migration_outcomes(self) -> None:
        census = [{"observer": "migrate", "role_name": DESK, "session_type": "client backend", "sessions": 1}]
        session = FakeSession(rows={"client_sessions()": census}, attempts={})
        report = await database_report(session)
        self.assertEqual(report["connections"], census)
        runs_query = next(query for query in session.queries if "spike_meta.migration_runs" in query)
        self.assertIn("outcomes", runs_query)

    async def test_without_the_cloudsqlsuperuser_group_membership_is_unknown(self) -> None:
        report = await database_report(
            FakeSession(rows={"rolname = 'cloudsqlsuperuser'": [{"present": False}]}, attempts={})
        )
        self.assertIsNone(report["cloudsqlsuperuser_member"])


class FakeResult:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    def fetchone(self) -> dict[str, Any] | None:
        return self.rows[0] if self.rows else None

    def fetchall(self) -> list[dict[str, Any]]:
        return self.rows


class FakeMigrationConnection:
    """A double of the migration's psycopg connection: database ACLs as sets of PUBLIC's rights, and
    the role's statistics privileges. Statements named in `refused` raise insufficient privilege."""

    def __init__(self, public: dict[str, set[str]], *, reads_stats: bool, grant_allowed: bool, refused: set[str]):
        self.public = public
        self.reads_stats = reads_stats
        self.grant_allowed = grant_allowed
        self.refused = refused
        self.statements: list[str] = []

    def execute(self, query: Any, params: Sequence[Any] = ()) -> FakeResult:
        text = query if isinstance(query, str) else query.as_string(None)
        self.statements.append(text)
        if text in self.refused:
            raise psycopg.errors.InsufficientPrivilege("permission denied (double)")
        if text == schema.CONNECTABLE_DATABASES_SQL:
            return FakeResult([{"datname": name} for name in self.public])
        if text == schema.PUBLIC_DATABASE_RIGHTS_SQL:
            return FakeResult([{"kept": sorted(self.public[str(params[0])])}])
        if text.startswith("REVOKE CONNECT, TEMPORARY ON DATABASE"):
            self.public[text.split('"')[1]] -= {"CONNECT", "TEMPORARY"}
            return FakeResult([])
        if text == schema.READS_ALL_STATS_SQL:
            return FakeResult([{"reads_all_stats": self.reads_stats}])
        if text == schema.GRANT_READ_ALL_STATS:
            if not self.grant_allowed:
                raise psycopg.errors.InsufficientPrivilege("permission denied to grant role (double)")
            self.reads_stats = True
            return FakeResult([])
        raise AssertionError(f"the double does not answer: {text}")


def migration_connection(**kwargs: Any) -> tuple[FakeMigrationConnection, psycopg.Connection[Any]]:
    fake = FakeMigrationConnection(**kwargs)
    return fake, cast(psycopg.Connection[Any], fake)


class MigrationOutcomeTests(unittest.TestCase):
    def test_public_rights_are_revoked_where_allowed_and_what_is_left_is_recorded(self) -> None:
        public = {
            "cloudsqladmin": set(),
            "postgres": {"CONNECT", "TEMPORARY"},
            "spike": set(),
            "template1": {"CONNECT", "TEMPORARY"},
        }
        refused = {'REVOKE CONNECT, TEMPORARY ON DATABASE "template1" FROM PUBLIC'}
        fake, conn = migration_connection(public=public, reads_stats=True, grant_allowed=False, refused=refused)
        outcomes = {item["database"]: item for item in migrate.restrict_public_database_rights(conn, "spike")}
        self.assertEqual(outcomes["postgres"], {"database": "postgres", "revoke": "ok", "public_keeps": []})
        self.assertEqual(outcomes["template1"]["revoke"], "42501")
        self.assertEqual(outcomes["template1"]["public_keeps"], ["CONNECT", "TEMPORARY"])  # left, and recorded
        self.assertEqual(outcomes["spike"]["revoke"], "REVOKE ALL ran in an earlier step")
        self.assertNotIn('REVOKE CONNECT, TEMPORARY ON DATABASE "spike" FROM PUBLIC', fake.statements)

    def test_the_census_observer_is_granted_pg_read_all_stats_only_when_needed(self) -> None:
        _, conn = migration_connection(public={}, reads_stats=True, grant_allowed=True, refused=set())
        self.assertEqual(migrate.ensure_census_observer(conn)["grant_pg_read_all_stats"], "not needed")
        fake, conn = migration_connection(public={}, reads_stats=False, grant_allowed=True, refused=set())
        granted = migrate.ensure_census_observer(conn)
        self.assertEqual((granted["grant_pg_read_all_stats"], granted["reads_all_stats"]), ("ok", True))
        self.assertIn(schema.GRANT_READ_ALL_STATS, fake.statements)

    def test_a_refused_grant_is_recorded_and_does_not_stop_the_migration(self) -> None:
        _, conn = migration_connection(public={}, reads_stats=False, grant_allowed=False, refused=set())
        outcome = migrate.ensure_census_observer(conn)
        self.assertEqual(outcome["grant_pg_read_all_stats"], "42501")
        self.assertFalse(outcome["reads_all_stats"])


def census_rows(role: str, sessions: int, *, reads_all: bool = True, others: int = 0) -> list[dict[str, Any]]:
    """Census rows as the function returns them; without pg_read_all_stats every type is hidden (null)."""
    observer = {"observer": "migrate", "observer_reads_all_stats": reads_all}
    kind = "client backend" if reads_all else None
    rows = [{**observer, "database_name": "spike", "role_name": role, "session_type": kind, "sessions": sessions}]
    if others:
        rows.append(
            {**observer, "database_name": "postgres", "role_name": "cloudsqladmin", "session_type": kind}
            | {"sessions": others}
        )
    rows.append({**observer, "database_name": "", "role_name": "", "session_type": None, "sessions": 6})
    return rows


def hold(
    role: str,
    *,
    status: int = 200,
    ceiling: int = 3,
    distinct: int = 3,
    counted: int | None = None,
    reads_all: bool = True,
    others: int = 0,
) -> dict[str, Any]:
    """The answer of POST /probe/db-hold as the probe records it; a failed hold answers 503 with the
    configured ceiling and what was held, as the service does."""
    if status != 200:
        failure = {"error": "a holder failed: PoolTimeout", "held": [], "configured": {"ceiling": ceiling}}
        return {"status": status, "body": failure}
    body = {
        "configured": {"ceiling": ceiling},
        "distinct_backend_pids": distinct,
        "census_taken_while_all_held": True,
        "census": census_rows(role, distinct if counted is None else counted, reads_all=reads_all, others=others),
    }
    return {"status": status, "body": body}


def with_holds(record: dict[str, Any], desk: dict[str, Any], gate: dict[str, Any], services: Any = None) -> None:
    held = {names.DESK: desk, names.GATE: gate}
    measurements = {service: probe.hold_measurement(service, held[service]) for service in names.SERVICES}
    record["held_connections"] = held
    record["connection_measurements"] = measurements
    record["connection_budget"] = probe.connection_budget(services or SERVICES, measurements, SETTINGS)


def passing_record() -> dict[str, Any]:
    owners = [
        {"schema_name": "checkpoint", "table_name": table, "owner": "migrate"}
        for table in sorted(probe.CHECKPOINT_TABLES)
    ]
    owners += [
        {"schema_name": "vendor", "table_name": names.TASK_TABLE, "owner": "migrate"},
        {"schema_name": "erp", "table_name": "payments", "owner": "migrate"},
        {"schema_name": "spike_meta", "table_name": "migration_runs", "owner": "migrate"},
    ]
    desk = {
        "identity": {"role_name": DESK, "session_role": DESK, "database_name": "spike"},
        "vector_extension": [{"version": "0.8.5"}],
        "migration_runs": [
            {"executed_as": "migrate", "session_role": "migrate", "execution": "csci599-a4-spike-migrate-x1"}
        ],
        "table_owners": owners,
        "database_rights": copy.deepcopy(DATABASES),
        "schema_rights": [
            {"schema_name": name, "can_create": False, "can_use": True}
            for name in ("information_schema", "pg_catalog", "public", *schema.SCHEMAS)
        ],
        "ddl_attempts": {"create_table": "42501", "create_temporary_table": "42501", "create_schema": "42501"},
        "attributes": {"rolsuper": False, "rolcreaterole": False, "rolcreatedb": False, "rolreplication": False},
        "cloudsqlsuperuser_member": False,
        "payment_insert": "42501",
    }
    record: dict[str, Any] = {
        "desk_database": desk,
        "gate_database": {"payment_insert": SUCCEEDED},
        "migrate_job": {
            "service_account": "csci599-a4-spike-migrate@<project>.iam.gserviceaccount.com",
            "executions": [{"succeeded": 1, "failed": 0}],
        },
        "cold_starts": [
            {"service": names.DESK, "cold": True, "latency_ms": 2100.0},
            {"service": names.GATE, "cold": True},
        ],
    }
    with_holds(record, hold(DESK), hold(GATE))
    return record


def failing(record: dict[str, Any]) -> list[str]:
    return [condition.name for condition in probe.evaluate(record) if not condition.passed]


POOLS = "pools-reach-their-ceiling-and-are-counted"
UNDER_LIMIT = "connections-under-limit"


class GateTests(unittest.TestCase):
    def test_a_passing_record_passes_every_condition(self) -> None:
        conditions = probe.evaluate(passing_record())
        self.assertEqual([c.name for c in conditions if not c.passed], [])
        self.assertEqual(len(conditions), 10)
        budget = passing_record()["connection_budget"]
        self.assertEqual((budget["projected_peak"], budget["usable"]), (19, 22))

    def test_each_broken_fact_fails_its_condition(self) -> None:
        breakages: dict[str, Callable[[dict[str, Any]], None]] = {
            "payments-insert-refused-to-desk": lambda r: r["desk_database"].update(payment_insert=SUCCEEDED),
            "payments-insert-allowed-to-gate": lambda r: r["gate_database"].update(payment_insert="42501"),
            "desk-holds-no-ddl-right": lambda r: r["desk_database"]["database_rights"][1].update(
                can_use_temporary=True
            ),
            "vector-extension": lambda r: r["desk_database"].update(vector_extension=[]),
            "migration-ran-as-migration-role-in-job": lambda r: r["desk_database"]["migration_runs"][0].update(
                execution="local"
            ),
            "migration-role-owns-every-table": lambda r: r["desk_database"]["table_owners"][0].update(owner=DESK),
            f"cold-start-measured-{names.GATE}": lambda r: r["cold_starts"][1].update(cold=False),
        }
        for name, breakage in breakages.items():
            record = copy.deepcopy(passing_record())
            breakage(record)
            self.assertEqual(failing(record), [name], name)

    def test_an_empty_record_passes_nothing(self) -> None:
        self.assertFalse(any(condition.passed for condition in probe.evaluate({})))


class ConnectionGateTests(unittest.TestCase):
    """The connection conditions follow the measurement, never the configuration alone."""

    def broken(self, desk: dict[str, Any], gate: dict[str, Any], services: Any = None) -> list[str]:
        record = passing_record()
        with_holds(record, desk, gate, services)
        return failing(record)

    def test_a_hold_that_failed_fails_both_connection_conditions(self) -> None:
        self.assertEqual(self.broken(hold(DESK, status=503), hold(GATE)), [POOLS, UNDER_LIMIT])

    def test_a_pool_short_of_its_ceiling_fails(self) -> None:
        self.assertEqual(self.broken(hold(DESK), hold(GATE, distinct=2)), [POOLS, UNDER_LIMIT])

    def test_a_census_that_does_not_see_the_held_sessions_fails(self) -> None:
        self.assertEqual(self.broken(hold(DESK, counted=1), hold(GATE)), [POOLS, UNDER_LIMIT])

    def test_sessions_of_other_roles_count_against_the_limit(self) -> None:
        # 18 service connections, the migration job and 3 sessions of another role: 22, not under 22.
        self.assertEqual(self.broken(hold(DESK, others=3), hold(GATE)), [UNDER_LIMIT])
        self.assertEqual(self.broken(hold(DESK, others=2), hold(GATE)), [])

    def test_a_missing_maximum_of_instances_fails_instead_of_assuming_one(self) -> None:
        services = [{"name": names.DESK, "max_scale": None}, {"name": names.GATE, "max_scale": "2"}]
        self.assertEqual(self.broken(hold(DESK), hold(GATE), services), [UNDER_LIMIT])

    def test_hidden_session_types_are_counted_as_an_upper_bound(self) -> None:
        record = passing_record()
        with_holds(record, hold(DESK, reads_all=False, others=1), hold(GATE, reads_all=False))
        self.assertEqual(failing(record), [])
        budget = record["connection_budget"]
        self.assertEqual(budget["other_roles_sessions"], 1)
        self.assertEqual(budget["projected_peak"], 20)
        self.assertTrue(all(basis.startswith("upper bound") for basis in budget["count_basis"]))


class CensusTests(unittest.TestCase):
    def test_client_sessions_per_role_and_database(self) -> None:
        rows = census_rows(DESK, 3, others=2)
        rows.append(
            {
                "observer": "migrate",
                "observer_reads_all_stats": True,
                "database_name": "spike",
                "role_name": GATE,
                "session_type": "parallel worker",
                "sessions": 4,
            }
        )
        summary = probe.summarize_census(rows)
        by_role = {item["role_name"]: item for item in summary["sessions"]}
        self.assertEqual(by_role[DESK]["client_sessions"], 3)
        self.assertEqual(by_role[GATE]["counted"], 0)  # a parallel worker takes no connection slot
        self.assertNotIn("", by_role)  # server processes have no role
        self.assertEqual(summary["other_roles_sessions"], 2)
        self.assertEqual(summary["count_basis"], "exact")

    def test_an_observer_without_pg_read_all_stats_never_undercounts(self) -> None:
        summary = probe.summarize_census(census_rows(DESK, 3, reads_all=False, others=2))
        by_role = {item["role_name"]: item for item in summary["sessions"]}
        self.assertEqual((by_role[DESK]["hidden_sessions"], by_role[DESK]["counted"]), (3, 3))
        self.assertEqual(summary["other_roles_sessions"], 2)
        self.assertFalse(summary["observer_reads_all_stats"])
        self.assertTrue(summary["count_basis"].startswith("upper bound"))


class DdlConditionTests(unittest.TestCase):
    def condition(self, record: dict[str, Any]) -> Any:
        return next(c for c in probe.evaluate(record) if c.name == "desk-holds-no-ddl-right")

    def test_a_temporary_right_on_another_database_fails_and_is_named(self) -> None:
        record = passing_record()
        record["desk_database"]["database_rights"][0].update(can_connect=True, can_use_temporary=True)
        condition = self.condition(record)
        self.assertFalse(condition.passed)
        self.assertEqual(condition.observed["databases_with_temporary"], ["postgres"])
        self.assertEqual(condition.observed["databases_it_can_connect_to"], ["postgres", "spike"])

    def test_create_on_any_schema_fails(self) -> None:
        record = passing_record()
        record["desk_database"]["schema_rights"].append({"schema_name": "extra", "can_create": True})
        self.assertFalse(self.condition(record).passed)

    def test_a_missing_answer_counts_as_a_right_and_is_named(self) -> None:
        # A null or absent answer is no proof that the right is missing, so the condition fails.
        def null(rows: str, index: int, right: str) -> Callable[[dict[str, Any]], None]:
            return lambda desk: desk[rows][index].update({right: None})

        def absent(rows: str, index: int, right: str) -> Callable[[dict[str, Any]], None]:
            return lambda desk: desk[rows][index].pop(right)

        cases = [
            (null("database_rights", 1, "can_use_temporary"), "databases_with_temporary", ["spike"]),
            (absent("database_rights", 1, "can_use_temporary"), "databases_with_temporary", ["spike"]),
            (null("database_rights", 2, "can_create"), "databases_with_create", ["template1"]),
            (absent("database_rights", 0, "can_create"), "databases_with_create", ["postgres"]),
            (null("schema_rights", 2, "can_create"), "schemas_with_create", ["public"]),
            (absent("schema_rights", 0, "can_create"), "schemas_with_create", ["information_schema"]),
        ]
        for change, observed, named in cases:
            record = passing_record()
            change(record["desk_database"])
            condition = self.condition(record)
            with self.subTest(observed=observed, named=named):
                self.assertFalse(condition.passed)
                self.assertEqual(condition.observed[observed], named)

    def test_the_spike_database_must_be_among_the_measured_ones(self) -> None:
        record = passing_record()
        record["desk_database"]["database_rights"] = [DATABASES[0]]
        self.assertFalse(self.condition(record).passed)

    def test_the_statement_says_what_is_measured(self) -> None:
        description = self.condition(passing_record()).description
        self.assertIn("any database that accepts connections", description)
        self.assertIn("any schema of the spike database", description)


class MeasurementTests(unittest.TestCase):
    def test_cold_sample_needs_a_fresh_process(self) -> None:
        body = {"uptime_seconds": 1.8, "requests_before": 0}
        self.assertTrue(probe.cold_sample(names.DESK, Answer(200, body, 2300.0, "desk", "rev-1"))["cold"])
        warm = {"uptime_seconds": 600.0, "requests_before": 0}
        self.assertFalse(probe.cold_sample(names.DESK, Answer(200, warm, 80.0, "desk", "rev-1"))["cold"])
        served = {"uptime_seconds": 1.0, "requests_before": 3}
        self.assertFalse(probe.cold_sample(names.DESK, Answer(200, served, 2000.0, "desk", "rev-1"))["cold"])

    def test_connection_budget_of_three_services_from_the_measurements(self) -> None:
        measurements = {
            names.DESK: probe.hold_measurement(names.DESK, hold(DESK)),
            names.GATE: probe.hold_measurement(names.GATE, hold(GATE)),
        }
        budget = probe.connection_budget(SERVICES, measurements, SETTINGS)
        self.assertEqual(budget["projected_peak"], 19)
        self.assertEqual(budget["usable"], 22)
        self.assertTrue(budget["under_limit"])
        self.assertEqual(len(budget["services"]), 3)
        self.assertFalse(probe.connection_budget(SERVICES, {}, SETTINGS)["under_limit"])

    def test_migrate_job_summary_reads_the_template_account_and_the_executions(self) -> None:
        job = {
            "metadata": {"name": names.MIGRATE, "creationTimestamp": "2026-11-21T00:00:00Z"},
            "spec": {"template": {"spec": {"template": {"spec": {"serviceAccountName": "migrate-account"}}}}},
        }
        executions = [{"metadata": {"name": "run-1"}, "status": {"succeededCount": 1}}]
        summary = probe.migrate_job_summary(job, executions)
        self.assertEqual(summary["service_account"], "migrate-account")
        self.assertEqual(summary["executions"][0]["succeeded"], 1)
        self.assertEqual(summary["executions"][0]["failed"], 0)


if __name__ == "__main__":
    unittest.main()
