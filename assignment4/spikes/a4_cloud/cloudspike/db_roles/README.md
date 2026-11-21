# Spike A-4: database roles from Cloud Run

Runs first, on the resources of the [shared README](../../README.md). Check
T-DEP-01; checks T-DEP-02 and T-GATE-30 also read its record.

## Assumption

Cloud Run reaches Cloud SQL with per-service roles, and the role of the service
that runs the model cannot write payments (plan Section 13, A-4). If it is
false, the boundary must be expressed another way.

## Numeric gate (plan Section 13; pass condition of T-DEP-01)

1. The extension `vector` is created.
2. Migrations and the checkpointer setup run under a separate migration role in
   a one-off job, and `desk_rw` holds no DDL right.
3. The connections of three services at the planned concurrency stay under
   `max_connections` minus the reserved slots.
4. INSERT into payments is refused as `desk_rw` (SQLSTATE 42501) and allowed as
   `gate_rw`.
5. A cold start is measured and recorded, as the input of the M10 recording
   rule (T-GATE-82).

The probe states each condition exactly as it measures it:

- `desk-holds-no-ddl-right`: `desk_rw` holds no CREATE and no TEMPORARY right
  on any database that accepts its connection and no CREATE right on any schema
  of the spike database, has no role attribute and is not a member of
  `cloudsqlsuperuser`, and its CREATE TABLE, CREATE TEMPORARY TABLE and CREATE
  SCHEMA attempts in the spike database are refused with 42501. The rights are
  read on every database whose catalog flag `datallowconn` is true. Which of
  them accept `desk_rw`'s connection is measured: desk connects as `desk_rw` to
  every database on which it holds CONNECT and closes the connection at once,
  creating nothing. A database refuses `desk_rw` only where the server refused
  that attempt with SQLSTATE class 28 (invalid authorization specification,
  such as a `pg_hba.conf` rule) or 42501, or where `desk_rw` holds no CONNECT
  and no attempt was recorded (PostgreSQL refuses that connection when it
  starts, so desk does not try it; a recorded attempt decides over the
  privilege). The CREATE and TEMPORARY rights on every other database count,
  also where the attempt failed for another reason (too many connections, say)
  or got no answer. The connection to the spike database, the one desk's pool
  uses, must be accepted, which shows that the attempts themselves work, and
  every database on which `desk_rw` holds CONNECT (or whose CONNECT answer is
  missing) needs a recorded attempt. For each database the record keeps the
  privileges next to the outcome of the connection (accepted, or refused with
  the SQLSTATE, the message and the detail) and whether its rights count, with
  what the migration left to `PUBLIC` on each database. The first live run
  (2026-11-21) failed this condition only on Cloud SQL's own database
  `cloudsqladmin`, where `desk_rw` keeps CONNECT and TEMPORARY through `PUBLIC`
  (Cloud SQL keeps that database for its own administration; the migration's
  REVOKE there reported success, and `PUBLIC` still held both rights). The
  check of that run (commit 388320c) selected the databases by `datallowconn`
  alone (`cloudsqladmin`, `postgres`, `spike` and `template1`; `template0` has
  the flag false) and counted CREATE and TEMPORARY on every one of them,
  whatever `desk_rw`'s own CONNECT privilege; CONNECT only fed the
  informational list `databases_it_can_connect_to`.
- `cold-start-measured-<service>`, one per service: the service's own container
  answered `GET /health` (the `x-spike-service` header and the health
  endpoint's own fields), its process started during that request and it had
  served no request before. An answer of the platform is recorded as not
  measured, with the reason, and never counts as a warm or a cold sample; a
  missing sample fails as well.
- `pools-reach-their-ceiling-and-are-counted`: desk and gate each hold their
  pools at the configured per-instance ceiling at once (as many distinct
  backend process ids), and the connection census, taken on a held connection,
  counts at least that many sessions of the service's role in the spike
  database.
- `connections-under-limit`: the projected peak, from the measured
  per-instance ceilings of desk, gate and the planned counterparty (modelled
  on gate) at the maximum instances of their descriptions, plus the migration
  job and the sessions of every other role that the census counted, stays
  under `max_connections` minus the reserved slots. A missing measurement or a
  missing maximum fails the condition; nothing is assumed.

## How it works

- `migrate.py` is the one-off job `csci599-a4-spike-migrate`, run by the deploy
  as the migration role (`migrate`, a Cloud SQL built-in user): it creates the
  database `spike` and the extension `vector`, creates `desk_rw` and `gate_rw`
  with `LOGIN` only, revokes the default rights of `PUBLIC` on `spike`
  (`TEMPORARY` included), creates the schemas `erp`, `checkpoint`, `vendor` and
  `spike_meta`, the table `erp.payments`, the connection census function, the
  LangGraph checkpointer tables (`PostgresSaver.setup()` with the search path
  on `checkpoint`) and the A2A task table `vendor.tasks`, grants each service
  role what it needs, and logs its run in `spike_meta.migration_runs` with its
  execution name. Two steps are attempts whose outcome is recorded either way:
  it tries to revoke `PUBLIC`'s CONNECT and TEMPORARY on every other database
  that accepts connections (it may where it inherits the owner role) and reads
  back what `PUBLIC` keeps; and it gives the census the privileges of
  `pg_read_all_stats` when the migration role lacks them, if Cloud SQL lets it.
  The SQL is in `schema.py`. The job prints one JSON line and stores the same
  outcomes in `migration_runs.outcomes`; a failed statement is reported by its
  step and SQLSTATE only.
- The connection census is the function `spike_meta.client_sessions()`, owned
  by the migration role and run with its rights (`SECURITY DEFINER`, search
  path pinned). PostgreSQL shows the backend type of another role's session
  only to a role with the privileges of `pg_read_all_stats`, so the services
  never read `pg_stat_activity` as themselves. Cloud SQL documents that members
  of `cloudsqlsuperuser`, such as the migration role, see the statements of all
  users, which needs those privileges; no Cloud SQL page says whether a member
  may grant `pg_read_all_stats` on PostgreSQL 16 or later, so the migration
  tries only when needed and records the outcome. The function returns counts
  per database, role and backend type, never a query text; each row names the
  observer and whether it reads all statistics. When it does not, a session of
  hidden type that has a role is counted as a client session: the count is an
  upper bound, and the record says so (`count_basis`). The service roles may
  only execute it.
- `checks.py` runs inside each service as that service's role
  (`POST /probe/database`): identity and role attributes, membership of
  `cloudsqlsuperuser`, CONNECT, CREATE and TEMPORARY on every database that
  allows connections, CREATE and USAGE on every schema of the spike database,
  three DDL attempts, the payment insert (in a transaction that is always
  rolled back), the extension, the table owners, the migration log with its
  outcomes, the connection settings and the census. On desk it also tries one
  connection as `desk_rw` to every database on which `desk_rw` holds CONNECT,
  one at a time, and closes each at once (connect and close, no statement):
  asyncpg opens it, because it keeps the SQLSTATE of a refused connection,
  which psycopg does not report for a connection that failed to open. Each
  outcome is accepted, refused (SQLSTATE, message, detail) or failed (no answer
  of the server), and goes into `database_connections` next to the privileges
  in `database_rights`. On desk it also calls `setup()` as `desk_rw` (expected
  to be refused) and runs a one-node graph that checkpoints as `desk_rw`,
  deleting its thread afterwards.
- `hold.py` holds one instance's pools at their ceiling: each holder checks out
  a connection and reads its backend process id; once all are held, the census
  runs on one of them, then all are returned. A pool that cannot reach its
  ceiling at once (a holder waiting for another's connection) ends in a
  timeout or the pool's error and answers 503, never a pass
  (`POST /probe/db-hold`).
- `probe.py` is the local client. It records the service and job descriptions
  and the creation time of each resource, takes one cold-start sample per
  service (`GET /health`; measured only when the service's own container
  answered, cold when the process started during the request and had served
  nothing before), reads both services' health, has each service run the
  checks (it cuts the text of each connection attempt to 300 characters after
  redaction), has each service hold its pools and count, and evaluates the
  gate. With the deploy's settings the budget is desk, gate and the
  counterparty, 2 instances times 3 measured connections each, plus 1 for the
  migration job and the other roles' sessions, against 25 minus 3 on
  `db-f1-micro`; the probe reads the real settings and the real maxima.

## Running

Offline: the unit tests of the [shared README](../../README.md#offline-tests)
cover the migration SQL and its recorded attempts (with a connection double),
the checks and desk's connection attempts (with a fake session, a fake attempt
and a double of `asyncpg.connect` that raises asyncpg's own exception
classes), the census summary, the cold-start sample and the gate evaluation,
accepted and refused connections included (`tests/test_cloud_db_roles.py`),
the hold endpoint with pool doubles, the reserved paths and the wiring of
desk's attempt (`tests/test_cloud_service.py`), and the probe's calls to both
services' own apps through a fake Cloud Run front end
(`tests/test_cloud_probes.py`).

Live, after the deploy:

```sh
uv run --locked --no-sync python spikes/a4_cloud/probe.py a4 --project PROJECT_ID --out A4.json --live
```

A deploy leaves one warm instance per service for up to about 15 minutes. When
a measured sample comes back warm (`"measured": true, "cold": false`), run the
probe again later with `--idle-minutes 20`, so that the services have scaled to
zero first. A sample that is not measured (`"measured": false`) names its
reason and says nothing about warm or cold.

## What it records, and where

One JSON file at the path given by `--out` (schema `a4-spike-result/1`): the
service descriptions (CPU throttling, scaling, account, image), the migration
job and its executions, the resource inventory with creation times, the
cold-start samples (each measured or not, with the reason), both services'
health and database reports (desk's with one connection attempt per database
next to the privileges), each hold with its backend process ids and census,
the measurement and the connection budget derived from them, and the gate with
each condition and what was observed. The coordinator keeps it under
`planning/evidence/` with the probe stored as `.py.txt`.
