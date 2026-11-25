-- Administrator step, once per database: the vector extension, the five roles
-- and the database privileges (ADR 0041, item 5).
--
-- The administrator runs this file before the schema files: the image
-- superuser locally and in CI, the postgres user on Cloud SQL, where only
-- members of cloudsqlsuperuser may create an extension. It is not a schema
-- file and owns no application object.
--
-- It is idempotent. Roles are cluster-wide, so a role is created only when it
-- is absent; an existing role with any attribute other than those below stops
-- the file instead of being trusted. Every other statement can run again.
-- current_database() names the database, so the file runs unchanged from psql
-- or a driver. No password appears here: locally and in CI the roles log in by
-- trust authentication, and elsewhere the owner sets their passwords as
-- secrets.
--
-- Roles: migrator owns every schema and table and runs the schema files, the
-- grants file and the world load; desk_rw, gate_rw and vendor_rw are the
-- service roles; eval_ro reads for the harness, the oracles' state export and
-- the checks, and no service uses it. None of them holds a DDL right except
-- migrator, and db/grants.sql is the only source of their table privileges.

CREATE EXTENSION IF NOT EXISTS vector;

DO $$
DECLARE
    role_name text;
    found_role record;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['migrator', 'desk_rw', 'gate_rw', 'vendor_rw', 'eval_ro'] LOOP
        IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = role_name) THEN
            BEGIN
                EXECUTE format(
                    'CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS',
                    role_name
                );
            EXCEPTION WHEN duplicate_object OR unique_violation THEN
                -- Another session created the role meanwhile; it is checked below like any existing role.
                NULL;
            END;
        END IF;
        SELECT rolcanlogin, rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls
            INTO found_role
            FROM pg_roles
            WHERE rolname = role_name;
        IF NOT found_role.rolcanlogin
            OR found_role.rolsuper
            OR found_role.rolcreatedb
            OR found_role.rolcreaterole
            OR found_role.rolreplication
            OR found_role.rolbypassrls THEN
            RAISE EXCEPTION 'role % exists with attributes other than the five NO attributes and LOGIN', role_name;
        END IF;
    END LOOP;
END
$$;

-- On Cloud SQL the administrator is no superuser and manages objects that
-- migrator owns only as a member of migrator. Locally the grant is harmless.
GRANT migrator TO CURRENT_USER;

-- PUBLIC loses CONNECT and TEMPORARY, so no role can create a temporary table
-- and only the five roles can connect. The five roles first lose whatever they
-- held, so a rerun also removes drift.
DO $$
BEGIN
    EXECUTE format(
        'REVOKE ALL ON DATABASE %I FROM PUBLIC, migrator, desk_rw, gate_rw, vendor_rw, eval_ro',
        current_database()
    );
    EXECUTE format(
        'GRANT CONNECT ON DATABASE %I TO migrator, desk_rw, gate_rw, vendor_rw, eval_ro',
        current_database()
    );
    EXECUTE format('GRANT CREATE ON DATABASE %I TO migrator', current_database());
END
$$;

-- PostgreSQL 15 and later already withhold CREATE on schema public from
-- PUBLIC; the revoke keeps that true on any server. USAGE stays, so the vector
-- type and its operators resolve for every role.
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
