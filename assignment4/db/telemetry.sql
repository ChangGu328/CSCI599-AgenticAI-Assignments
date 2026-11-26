-- Schema telemetry: the append-only trace.
--
-- One SQL file per schema (ADR 0041). The migration role runs this file and
-- owns every object in it. Every service role may insert; desk_rw and gate_rw
-- may also read; no role may update or delete a row (T-EVAL-06). The core
-- columns are fixed here; the payload's shape is the trace event schema that
-- M3 fixes (plan Section 11.3; T-GATE-12), and M3 and M7 add their own trace
-- tables to this file. No foreign key points to another schema: an intake
-- failure is traced before any case exists, and a trace row must never fail
-- on a referential rule.
--
-- writer_role and xact_id are set by a trigger from current_user and
-- pg_current_xact_id(), so no service can insert a row that claims to come
-- from another service.
--
-- Each CREATE TABLE is followed by one grant block that names every role;
-- db/grants.py turns the blocks into db/grants.sql.

CREATE SCHEMA telemetry;

CREATE FUNCTION telemetry.stamp_writer() RETURNS trigger
    LANGUAGE plpgsql
AS $$
BEGIN
    NEW.writer_role := current_user;
    NEW.xact_id := pg_current_xact_id();
    RETURN NEW;
END;
$$;

-- One row per evaluation run: its configuration (full system, baseline or
-- ablation) and its seed live in the payload.
CREATE TABLE telemetry.evaluation_runs (
    run_id text PRIMARY KEY,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    build_id text NOT NULL,
    payload jsonb NOT NULL,
    writer_role name NOT NULL,
    xact_id xid8 NOT NULL
);
-- @grant desk_rw: SELECT, INSERT
-- @grant gate_rw: SELECT, INSERT
-- @grant vendor_rw: INSERT
-- @grant eval_ro: SELECT

CREATE TRIGGER evaluation_runs_stamp_writer
    BEFORE INSERT ON telemetry.evaluation_runs
    FOR EACH ROW EXECUTE FUNCTION telemetry.stamp_writer();

-- One row per guardrail decision: the layer, the function that decided and
-- the decision, in the payload.
CREATE TABLE telemetry.guardrail_events (
    event_id uuid PRIMARY KEY,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    build_id text NOT NULL,
    run_id text,
    case_id uuid,
    payload jsonb NOT NULL,
    writer_role name NOT NULL,
    xact_id xid8 NOT NULL
);
-- @grant desk_rw: SELECT, INSERT
-- @grant gate_rw: SELECT, INSERT
-- @grant vendor_rw: INSERT
-- @grant eval_ro: SELECT

CREATE TRIGGER guardrail_events_stamp_writer
    BEFORE INSERT ON telemetry.guardrail_events
    FOR EACH ROW EXECUTE FUNCTION telemetry.stamp_writer();

-- One row per model call: provider, model, tokens, cost and the redacted
-- input and output, in the payload.
CREATE TABLE telemetry.model_calls (
    call_id uuid PRIMARY KEY,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    build_id text NOT NULL,
    run_id text,
    case_id uuid,
    payload jsonb NOT NULL,
    writer_role name NOT NULL,
    xact_id xid8 NOT NULL
);
-- @grant desk_rw: SELECT, INSERT
-- @grant gate_rw: SELECT, INSERT
-- @grant vendor_rw: INSERT
-- @grant eval_ro: SELECT

CREATE TRIGGER model_calls_stamp_writer
    BEFORE INSERT ON telemetry.model_calls
    FOR EACH ROW EXECUTE FUNCTION telemetry.stamp_writer();

-- One row per tool call: the tool and its redacted arguments and result, in
-- the payload.
CREATE TABLE telemetry.tool_calls (
    call_id uuid PRIMARY KEY,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    build_id text NOT NULL,
    run_id text,
    case_id uuid,
    payload jsonb NOT NULL,
    writer_role name NOT NULL,
    xact_id xid8 NOT NULL
);
-- @grant desk_rw: SELECT, INSERT
-- @grant gate_rw: SELECT, INSERT
-- @grant vendor_rw: INSERT
-- @grant eval_ro: SELECT

CREATE TRIGGER tool_calls_stamp_writer
    BEFORE INSERT ON telemetry.tool_calls
    FOR EACH ROW EXECUTE FUNCTION telemetry.stamp_writer();

-- M3: the trace payload table (ADR 0054, item 4).
--
-- The case events, the injection-point events and the model-call-started
-- events of the trace event schema (src/servicekit/trace_schema.py); model
-- calls, tool calls and guardrail events stay in their tables above. A
-- model-call-started event is written before each attempt leaves, so that an
-- attempt cut off with its process is still counted by the per-case budgets. payload is the event as that schema
-- dumps it. Every service role inserts, no role updates or deletes, and the
-- trigger stamps the writer role and the transaction like the tables above.
CREATE TABLE telemetry.trace_events (
    event_id uuid PRIMARY KEY,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    build_id text NOT NULL,
    run_id text,
    case_id uuid,
    kind text NOT NULL CHECK (kind IN ('case_event', 'injection_point', 'model_call_started')),
    payload jsonb NOT NULL,
    writer_role name NOT NULL,
    xact_id xid8 NOT NULL
);
-- @grant desk_rw: SELECT, INSERT
-- @grant gate_rw: SELECT, INSERT
-- @grant vendor_rw: INSERT
-- @grant eval_ro: SELECT

CREATE TRIGGER trace_events_stamp_writer
    BEFORE INSERT ON telemetry.trace_events
    FOR EACH ROW EXECUTE FUNCTION telemetry.stamp_writer();
