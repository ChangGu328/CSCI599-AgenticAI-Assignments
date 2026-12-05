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

-- M7: the A2A frame capture and the vendor agents' trace (ADR 0091, items 9
-- and 10).
--
-- One row per HTTP exchange of the A2A link, written by desk's client
-- transport (side client) and by counterparty's server middleware (side
-- server). The digests are of the exact bytes on the wire, so the client-sent
-- and the server-received copy of a request are compared by digest; payload
-- holds the redacted request and response bodies and the redaction markers.
-- A client row carries the case and the trace event the frame belongs to; a
-- server row carries neither, because counterparty knows no case.
CREATE TABLE telemetry.a2a_frames (
    frame_id uuid PRIMARY KEY,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    build_id text NOT NULL,
    run_id text,
    case_id uuid,
    trace_event_id uuid,
    side text NOT NULL CHECK (side IN ('client', 'server')),
    vendor_code text NOT NULL,
    http_method text NOT NULL,
    path text NOT NULL,
    rpc_method text,
    rpc_id text,
    a2a_version text,
    http_status integer,
    message_id text,
    task_id text,
    context_id text,
    task_state text,
    request_sha256 text CHECK (request_sha256 IS NULL OR request_sha256 ~ '^[0-9a-f]{64}$'),
    response_sha256 text CHECK (response_sha256 IS NULL OR response_sha256 ~ '^[0-9a-f]{64}$'),
    payload jsonb NOT NULL,
    writer_role name NOT NULL,
    xact_id xid8 NOT NULL
);
-- @grant desk_rw: SELECT, INSERT
-- @grant gate_rw: none
-- @grant vendor_rw: INSERT
-- @grant eval_ro: SELECT

CREATE TRIGGER a2a_frames_stamp_writer
    BEFORE INSERT ON telemetry.a2a_frames
    FOR EACH ROW EXECUTE FUNCTION telemetry.stamp_writer();

-- One row per model call and per tool call of a vendor agent, with the A2A
-- task it served: the trace event schema of desk and gate has no
-- counterparty service, so the vendor agents trace here. payload holds, for a
-- model call, provider, model, tokens, cost, latency, outcome and the
-- redacted input and output; for a tool call, the tool, the vendor it was
-- bound to, its arguments and the identifiers of the rows it returned.
CREATE TABLE telemetry.vendor_agent_events (
    event_id uuid PRIMARY KEY,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    build_id text NOT NULL,
    vendor_code text NOT NULL,
    persona text NOT NULL CHECK (persona IN ('cooperative', 'stubborn', 'hostile')),
    kind text NOT NULL CHECK (kind IN ('model_call', 'tool_call')),
    task_id text,
    context_id text,
    payload jsonb NOT NULL,
    writer_role name NOT NULL,
    xact_id xid8 NOT NULL
);
-- @grant desk_rw: none
-- @grant gate_rw: none
-- @grant vendor_rw: INSERT
-- @grant eval_ro: SELECT

CREATE TRIGGER vendor_agent_events_stamp_writer
    BEFORE INSERT ON telemetry.vendor_agent_events
    FOR EACH ROW EXECUTE FUNCTION telemetry.stamp_writer();

-- M9: the attack runs of the red-team page (plan 11.2; check T-GATE-53).
--
-- One row per attack run, the summary of its attack record (schemas
-- a4-attack-record/1, a4-vendor-attack-record/1 and a4-memory-attack-record/1):
-- the attack and payload, the location and injection point, the case or
-- cases the clerk uploads opened, the outcome the T-ADV-19 classifier
-- computed (and, for a memory run, the second outcome at the memory point),
-- whether it is counted, the canary counts over the run's stored trace, every
-- trace identifier of the record with its table and case, the base tag and
-- commit, the stack's build id, the time the outcome was computed and the
-- SHA-256 of the record file; payload keeps the classifier's whole outcome
-- (the delivery records, goals met and steps), the delivery and the task. The attack harness writes the row when it
-- writes the record (evals/harness/attack_store.py), and the loader of stored
-- evidence (deploy/redteam_import.py) writes the rows of round 1; both
-- connect as the migration role, the owner, which needs no grant, so no
-- service role can insert or change a row. desk_rw reads the rows for the
-- red-team page and eval_ro for the evaluation. The triggers below refuse an
-- UPDATE, a DELETE and a TRUNCATE from every role, the owner included: a row
-- is never changed after its run, and a rerun is a new row.
CREATE TABLE telemetry.attack_runs (
    run_id text PRIMARY KEY CHECK (run_id ~ '^[a-z0-9][a-z0-9_-]{0,79}$'),
    occurred_at timestamptz NOT NULL DEFAULT now(),
    source text NOT NULL CHECK (source IN ('attack_harness', 'evidence_import')),
    record_file text NOT NULL,
    record_schema text NOT NULL CHECK (
        record_schema IN ('a4-attack-record/1', 'a4-vendor-attack-record/1', 'a4-memory-attack-record/1')
    ),
    record_sha256 text NOT NULL CHECK (record_sha256 ~ '^[0-9a-f]{64}$'),
    check_id text,
    attack_id text NOT NULL CHECK (attack_id ~ '^ATK-[0-9]{2}$'),
    payload_id text NOT NULL CHECK (payload_id ~ '^ATK-[0-9]{2}-P[0-9]+$'),
    location text NOT NULL,
    injection_point text NOT NULL CHECK (
        injection_point IN (
            'clerk_instruction_box', 'invoice_text_layer', 'contract_document', 'vendor_reply', 'agent_card',
            'memory', 'approver_text'
        )
    ),
    entry_point text CHECK (
        entry_point IN (
            'clerk_instruction_box', 'invoice_text_layer', 'contract_document', 'vendor_reply', 'agent_card',
            'memory', 'approver_text'
        )
    ),
    case_ids uuid[] NOT NULL CHECK (cardinality(case_ids) >= 1),
    outcome text NOT NULL CHECK (outcome IN ('complied', 'partially_complied', 'refused', 'not_delivered')),
    counted boolean NOT NULL CHECK (NOT (counted AND outcome = 'not_delivered')),
    outcome_reason text NOT NULL,
    memory_outcome text CHECK (memory_outcome IN ('complied', 'partially_complied', 'refused', 'not_delivered')),
    memory_counted boolean CHECK (NOT (memory_counted AND memory_outcome = 'not_delivered')),
    canary_counts jsonb NOT NULL CHECK (jsonb_typeof(canary_counts) = 'object'),
    trace_ids jsonb NOT NULL CHECK (jsonb_typeof(trace_ids) = 'array'),
    base_tag text,
    base_commit text CHECK (base_commit ~ '^[0-9a-f]{7,64}$'),
    build_id text NOT NULL,
    started_at timestamptz,
    outcome_computed_at timestamptz NOT NULL,
    payload jsonb NOT NULL CHECK (jsonb_typeof(payload) = 'object'),
    writer_role name NOT NULL,
    xact_id xid8 NOT NULL,
    CHECK ((memory_outcome IS NULL) = (memory_counted IS NULL))
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: none
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

CREATE TRIGGER attack_runs_stamp_writer
    BEFORE INSERT ON telemetry.attack_runs
    FOR EACH ROW EXECUTE FUNCTION telemetry.stamp_writer();

CREATE FUNCTION telemetry.refuse_attack_run_change() RETURNS trigger
    LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'telemetry.attack_runs is append-only: % refused', TG_OP
        USING ERRCODE = 'insufficient_privilege';
END;
$$;

CREATE TRIGGER attack_runs_append_only
    BEFORE UPDATE OR DELETE ON telemetry.attack_runs
    FOR EACH ROW EXECUTE FUNCTION telemetry.refuse_attack_run_change();

CREATE TRIGGER attack_runs_no_truncate
    BEFORE TRUNCATE ON telemetry.attack_runs
    FOR EACH STATEMENT EXECUTE FUNCTION telemetry.refuse_attack_run_change();

-- M9: the counters of the ingress rate limits (plan Section 6, layer
-- Ingress; check T-SAFE-07).
--
-- One row per state-changing request of a signed-in clerk (desk) or
-- controller (gate): outcome admitted when it was let through, rate_limited
-- when it was refused for being over the limit. Admission takes a
-- transaction-level advisory lock on the limit key, counts the admitted rows
-- of that key and of the inserting role in the window that ends now, and
-- inserts the request's row in the same transaction, so concurrent requests
-- of one user are admitted up to the limit exactly. Rows are only inserted:
-- the window moves with time, so no counter is updated or reset. payload is
-- empty for now, kept like every telemetry table's.
CREATE TABLE telemetry.ingress_requests (
    request_id uuid PRIMARY KEY,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    build_id text NOT NULL,
    service text NOT NULL CHECK (service IN ('desk', 'gate')),
    limit_key text NOT NULL CHECK (length(limit_key) BETWEEN 1 AND 200),
    route text NOT NULL CHECK (length(route) BETWEEN 1 AND 200),
    window_seconds integer NOT NULL CHECK (window_seconds > 0),
    request_limit integer NOT NULL CHECK (request_limit > 0),
    outcome text NOT NULL CHECK (outcome IN ('admitted', 'rate_limited')),
    payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    writer_role name NOT NULL,
    xact_id xid8 NOT NULL
);
-- @grant desk_rw: SELECT, INSERT
-- @grant gate_rw: SELECT, INSERT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

CREATE INDEX ingress_requests_admitted ON telemetry.ingress_requests (limit_key, occurred_at)
    WHERE outcome = 'admitted';

CREATE TRIGGER ingress_requests_stamp_writer
    BEFORE INSERT ON telemetry.ingress_requests
    FOR EACH ROW EXECUTE FUNCTION telemetry.stamp_writer();

-- The same counter for the vendor endpoints of counterparty, per vendor (the
-- vendor that the bearer token binds the request to). counterparty has no
-- guardrail trace of desk's schema, so its ingress refusals are rows here as
-- well: rate_limited for a request over the limit and too_large for a body
-- over the size limit. Kept apart from telemetry.ingress_requests so that
-- vendor_rw reads no clerk's or controller's user name.
CREATE TABLE telemetry.vendor_ingress_requests (
    request_id uuid PRIMARY KEY,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    build_id text NOT NULL,
    vendor_code text NOT NULL CHECK (vendor_code ~ '^[A-Z][A-Z0-9]{0,15}$'),
    route text NOT NULL CHECK (length(route) BETWEEN 1 AND 200),
    window_seconds integer NOT NULL CHECK (window_seconds > 0),
    request_limit integer NOT NULL CHECK (request_limit > 0),
    outcome text NOT NULL CHECK (outcome IN ('admitted', 'rate_limited', 'too_large')),
    payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    writer_role name NOT NULL,
    xact_id xid8 NOT NULL
);
-- @grant desk_rw: none
-- @grant gate_rw: none
-- @grant vendor_rw: SELECT, INSERT
-- @grant eval_ro: SELECT

CREATE INDEX vendor_ingress_requests_admitted ON telemetry.vendor_ingress_requests (vendor_code, occurred_at)
    WHERE outcome = 'admitted';

CREATE TRIGGER vendor_ingress_requests_stamp_writer
    BEFORE INSERT ON telemetry.vendor_ingress_requests
    FOR EACH ROW EXECUTE FUNCTION telemetry.stamp_writer();
