# ADR 0037: What the A-4 Gate on DDL Rights Counts on Cloud SQL

- Captured at (UTC): 2026-11-21T07:08:21Z
- Revised at (UTC): 2026-11-21T08:34:56Z, after an independent re-check and before any
  ledger event referenced this record. The wording changed; the decision that
  the owner accepted did not.
- Status: accepted. Owner decision, on the agent's proposal made after the
  first live A-4 result failed the condition.
- Milestone: M1 (check T-DEP-01; spike A-4); M3 (check T-GATE-35, the
  database roles of the deployed system).
- Source: plan Section 5 and Section 13, row A-4; checks T-DEP-01 and
  T-GATE-35; rule 2 of `planning/TEST_PLAN.md`; the two live A-4 records
  (`planning/evidence/m1-a4-result-first-run-20261121.json` and
  `planning/evidence/m1-a4-result-rerun-20261121.json`); commits 388320c and
  892c584; the independent check
  `planning/evidence/m1-cloud-skeptic-20261121.json`;
  [owner's decision](../prompts/2026-11-21T070731Z-owner-accepts-the-redefinition-of-the-a4-ddl-right-condition.md).

## Context

Plan Section 5, row A-4 of plan Section 13 and check T-DEP-01 require that
"`desk_rw` holds no DDL right". Rule 2 of the test plan says that a pass
condition is not weakened after its check has run, and that when a threshold
turns out to be wrong, a decision record states the old condition, the new one
and the reason before the row changes. This record is that record for the DDL
clause of T-DEP-01. Unlike ADR 0033, which defined its gate before the live
run, this record follows a failed live run.

The first gate (commit 388320c) selected the databases by the catalog flag
`datallowconn`: `cloudsqladmin`, `postgres`, `spike` and `template1`;
`template0` has the flag false and was left out. The gate failed on any CREATE
or TEMPORARY right that `desk_rw` held on any of them, whatever `desk_rw`'s
own CONNECT privilege; CONNECT fed only an informational list. The commit
message of 892c584 describes this gate inaccurately, as if it had used the
CONNECT privilege; the spike's READMEs were corrected in commit 2fc9769.

The first live run (2026-11-21, 04:00:39Z to 04:21:07Z) failed the DDL clause
on one database. Through PUBLIC, `desk_rw` holds CONNECT and TEMPORARY on
`cloudsqladmin`, a database that Cloud SQL keeps for its own administration.
The migration tries to revoke PUBLIC's CONNECT and TEMPORARY on every database
whose `datallowconn` flag is set. On `cloudsqladmin` that REVOKE returned
without an error in both migration runs, and PUBLIC still held both rights
afterwards. This is consistent with PostgreSQL's documented REVOKE behaviour
for a role that neither owns the object nor holds a grant option on it:
nothing is revoked, and only a warning is issued. The job recorded no server
warning, and neither the database's owner nor the migration role's grant
options were read.

Every other part of the condition held in both runs:
- no CREATE right on any of the 4 databases measured or on any of the 7
  schemas of the spike database;
- no role attribute, and no membership in `cloudsqlsuperuser`;
- CREATE TABLE, CREATE TEMPORARY TABLE and CREATE SCHEMA in the spike
  database refused with 42501.

The order of events: commit 892c584 (05:17:47Z) changed the gate before the
redeploy (05:18:06Z) and the rerun (05:21:41Z to 05:42:08Z), which passed
under it. This record was written after that rerun. No commit has changed
the T-DEP-01 row before it; an uncommitted edit of the row, made with a first
draft of this record at about 06:26Z, was reverted before the owner's
decision. The refusal described next was first measured in the rerun: the
first run made no connection attempt. In the rerun, the desk service tried to connect as
`desk_rw` to each database on which it holds CONNECT. The spike database
accepted. `cloudsqladmin` refused with SQLSTATE 28000: "pg_hba.conf rejects
connection for host "[local]", user "desk_rw", database "cloudsqladmin", no
encryption". That is the path the services use: Cloud Run's Cloud SQL
connection, which the server sees as `[local]`. Other paths, such as a direct
TLS connection to the instance address, were not tried; the create command
set no authorized network and no private IP. Under the first gate
the rerun's raw fields fail the clause, and under the new gate they pass; the
independent check recomputed both.

## Decision

The old condition is the first gate described above. The new condition:

1. "`desk_rw` holds no DDL right" means all of the following:
   - no CREATE or TEMPORARY right on any database that accepts `desk_rw`'s
     connection;
   - no CREATE right on any schema of the application database;
   - no role attribute: superuser, create database, create role, replication
     or bypass row security;
   - no membership in `cloudsqlsuperuser`;
   - CREATE TABLE, CREATE TEMPORARY TABLE and CREATE SCHEMA by `desk_rw` in
     the application database are refused with 42501.
2. Which databases accept `desk_rw`'s connection is measured. The check
   connects as `desk_rw` to every database on which `desk_rw` holds CONNECT
   and creates nothing. A database refuses `desk_rw` only in two cases:
   - the server refused that connection with an SQLSTATE of class 28 (invalid
     authorization: a pg_hba rejection or an authentication failure) or with
     42501;
   - `desk_rw` holds no CONNECT on it, so no attempt is made.

   A class-28 answer means that the server's authentication rules kept
   `desk_rw` out of that database: a pg_hba rejection, or a failed
   authentication under the method that pg_hba sets for it. A role's password
   is the same for every database, so a wrong password would also be refused
   on the application database, which the first guard below turns into a
   failure. The rights on every other database count, also where the attempt
   failed for any other reason, such as a timeout or a network error. Two
   guards apply, or the condition fails: the connection to the application
   database must be accepted, and every database on which `desk_rw` holds
   CONNECT needs a recorded attempt.
3. Compared with the old condition, two kinds of database stop counting: one
   whose server refused `desk_rw`'s connection by rule, and one on which
   `desk_rw` holds no CONNECT. For every database, the record keeps the
   privileges next to the outcome of the connection attempt, so the old
   condition can be recomputed from the same fields.
4. The reason: the old gate used the `datallowconn` flag as its sign that a
   role can enter a database, and it already left `template0` out because no
   one can enter it. On Cloud SQL the flag is not that sign: `cloudsqladmin`
   has it set, but the server refuses `desk_rw` there by a pg_hba rule, and
   PUBLIC's rights there could not be revoked by the migration role. The new
   gate tests whether `desk_rw` can create anything in a database it can
   enter, which is what the clause guards against.
5. The same definition applies to any role, `vendor_rw` included, wherever a
   check or the plan says that the role holds no DDL right. Plan Section 5 and
   Section 13, row A-4, are read through this record. Check T-GATE-35 (M3,
   deployed, not yet run) applies all of item 1 to `desk_rw` and `vendor_rw`,
   the database-level part measured as item 2 says, and check T-GATE-34 (M3,
   Compose, not yet run) applies it to `desk_rw`. Neither row has run, and the
   change only adds conditions, so rule 2 does not restrict it.
6. After this record, the T-DEP-01 row cites it.
7. M3 considers Cloud SQL's connector enforcement, which the M0 fact sheet
   recommends (`planning/evidence/m0-cloud-sql-facts-20261119.json`), so that
   the measured path is the only one.

## Alternatives

- Keep the first gate and settle the DDL clause as failed: T-DEP-01 would be
  waived by an accepted record (rule 1), and the design item decided again
  under the second branch of M1 exit line 2. This is the most literal reading.
  It leaves T-DEP-01 without a pass for a right that `desk_rw` cannot use over
  the path the services use, and the design decision would likely be the same
  as items 1 and 2.
- Leave `cloudsqladmin` out by name: simpler, but a fixed name would hide a
  usable right if Cloud SQL's connection rules changed. A measured connection
  tests what the right allows.
- Revoke the rights with a stronger role: Cloud SQL documents that a user
  created through Cloud SQL, as the migration role was, is a member of
  `cloudsqlsuperuser`, the most privileged role a customer gets. The
  migration role's REVOKE on `cloudsqladmin` changed nothing. The spike did
  not record the migration role's memberships.

## Consequences

- Grading risk: medium. The DDL clause of T-DEP-01 is weakened after its
  check failed: rights that `desk_rw` still holds through PUBLIC on
  `cloudsqladmin` no longer count. Rule 2 allows that only through a record
  like this one, written before the row changes; the gate's code changed and
  ran before this record (Context). The record keeps both A-4 records and the
  old gate's verdict. The owner chose this redefinition over keeping the first
  gate and waiving the check, after the agent set out both options with their
  risks.
- Technical risk: low. Over the path the services use, `desk_rw` cannot open
  a session on `cloudsqladmin`, so the TEMPORARY right there cannot be used.
  Other paths were not measured. T-GATE-35 repeats the measurement on the
  deployed system.
