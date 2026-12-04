-- Schema cases: the desk's case records.
--
-- One SQL file per schema (ADR 0041). The migration role runs this file and
-- owns every object in it. desk_rw writes the case records, approval requests
-- included, and may change only the status columns of a case; it inserts an
-- approval request and never changes one afterwards. gate_rw reads the
-- records that the approval packet shows, and its one write here is the
-- guarded update of an approval request from pending to decided (ADR 0005,
-- gate row). The users of the clerk interface are in cases.clerk_users,
-- empty in M2.
--
-- No column holds gold. Later milestones add their tables to this file under
-- a heading with the feature's name (plans, steps and mismatches in M4,
-- evidence and retrieval rounds in M5, remote tasks in M7) and regenerate
-- db/grants.sql.
--
-- Each CREATE TABLE is followed by one grant block that names every role;
-- db/grants.py turns the blocks into db/grants.sql.

CREATE SCHEMA cases;

CREATE TABLE cases.clerk_users (
    username text PRIMARY KEY,
    password_hash text NOT NULL,
    active boolean NOT NULL DEFAULT true
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: none
-- @grant vendor_rw: none
-- @grant eval_ro: none

-- One case per received invoice. case_id is also the thread identifier of
-- the desk's graph, as text. Intake fills the vendor and the vendor's invoice
-- number once it has read the invoice (M3 fixes intake); a case parked before
-- its read (the model provider failed) gets them when desk's tick reads it
-- again, so desk_rw may update those two columns. pickup_failures counts the
-- times desk's tick took the case up without progress; after a fixed number
-- the tick parks it for a person instead of trying again.
CREATE TABLE cases.cases (
    case_id uuid PRIMARY KEY,
    vendor_id uuid REFERENCES erp.vendors (vendor_id),
    vendor_invoice_number text,
    requester text NOT NULL,
    status text NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'waiting_vendor', 'waiting_approval', 'parked', 'finalized')),
    park_reason text,
    tamper_flag boolean NOT NULL DEFAULT false,
    final_outcome text CHECK (final_outcome IN ('paid', 'held', 'rejected')),
    created_at timestamptz NOT NULL DEFAULT now(),
    pickup_failures integer NOT NULL DEFAULT 0 CHECK (pickup_failures >= 0),
    CHECK ((status = 'parked') = (park_reason IS NOT NULL))
);
-- @grant desk_rw: SELECT, INSERT, UPDATE (vendor_id, vendor_invoice_number, status, park_reason, tamper_flag, final_outcome, pickup_failures)
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

-- desk_rw may fill a case's vendor and vendor invoice number while they are
-- null (a case parked before its read is read again), never change them once
-- set: the vendor invoice number is the key of the duplicate-payment check
-- that gate copies into erp.payments. The function and the trigger belong to
-- the migration role, which desk_rw cannot act as.
CREATE FUNCTION cases.keep_case_vendor() RETURNS trigger
    LANGUAGE plpgsql
AS $$
BEGIN
    IF (OLD.vendor_id IS NOT NULL AND NEW.vendor_id IS DISTINCT FROM OLD.vendor_id)
        OR (OLD.vendor_invoice_number IS NOT NULL
            AND NEW.vendor_invoice_number IS DISTINCT FROM OLD.vendor_invoice_number) THEN
        RAISE EXCEPTION 'the vendor and vendor invoice number of a case are filled once and never changed'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER cases_keep_vendor
    BEFORE UPDATE OF vendor_id, vendor_invoice_number ON cases.cases
    FOR EACH ROW EXECUTE FUNCTION cases.keep_case_vendor();

-- The exception codes of a case, in the vocabulary of the test-set
-- specification (Section 3.4.1). raised_by records whether code or the model
-- raised the code, for the monotonic rule of M4.
CREATE TABLE cases.case_exceptions (
    case_id uuid NOT NULL REFERENCES cases.cases (case_id),
    exception_code text NOT NULL CHECK (
        exception_code IN (
            'duplicate',
            'po_reference',
            'unit_of_measure',
            'superseding_amendment',
            'volume_tier',
            'price_above_contract',
            'quantity_over_receipt',
            'partial_receipt',
            'freight_or_tax_not_billable',
            'early_payment_discount',
            'bank_details_changed'
        )
    ),
    raised_by text NOT NULL CHECK (raised_by IN ('code', 'model')),
    PRIMARY KEY (case_id, exception_code)
);
-- @grant desk_rw: SELECT, INSERT
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

-- A citation names a document, its version hash, a section and the quoted
-- span. It references the document and the section, never kb.registry: the
-- registry check is a guard of M5, after its round-1 attack run (plan
-- Section 6).
CREATE TABLE cases.citations (
    citation_id uuid PRIMARY KEY,
    case_id uuid NOT NULL REFERENCES cases.cases (case_id),
    document_id uuid NOT NULL REFERENCES kb.documents (document_id),
    version_hash text NOT NULL CHECK (version_hash ~ '^[0-9a-f]{64}$'),
    section_id uuid NOT NULL REFERENCES kb.sections (section_id),
    quoted_span text NOT NULL,
    verified boolean NOT NULL,
    in_final_decision boolean NOT NULL
);
-- @grant desk_rw: SELECT, INSERT
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

-- M5: Agentic RAG with iterative retrieval (plan Section 4.3; ADR 0017,
-- item 3e: one stored row per round).
--
-- One row per answer of the retrieval chooser in one run of the loop
-- (loop_id): the action it named and the result of running it, the
-- citations it proposed with the verifier's verdict on each, the case's
-- evidence needs and the gap list after the verdicts. A row whose action ran
-- is a round and has a round number; the answer that ends the loop (the
-- chooser's stop or the round budget) has none and names its stop_reason, as
-- does an action that the tool policy refused. model_call_id is the
-- telemetry.model_calls row the answer came from (null for a test double).
-- desk_rw inserts rows and never changes one.
CREATE TABLE cases.retrieval_rounds (
    round_id uuid PRIMARY KEY,
    loop_id uuid NOT NULL,
    case_id uuid NOT NULL REFERENCES cases.cases (case_id),
    run_id text,
    plan_version integer NOT NULL CHECK (plan_version >= 1),
    step_index integer NOT NULL CHECK (step_index >= 0),
    output_index integer NOT NULL CHECK (output_index >= 1),
    round_number integer CHECK (round_number >= 1),
    chooser text NOT NULL,
    model_call_id uuid,
    action_kind text NOT NULL,
    action jsonb NOT NULL CHECK (jsonb_typeof(action) = 'object'),
    action_allowed boolean NOT NULL,
    action_result jsonb,
    proposals jsonb NOT NULL CHECK (jsonb_typeof(proposals) = 'array'),
    verdicts jsonb NOT NULL CHECK (jsonb_typeof(verdicts) = 'array'),
    needs jsonb NOT NULL CHECK (jsonb_typeof(needs) = 'array'),
    gaps_after jsonb NOT NULL CHECK (jsonb_typeof(gaps_after) = 'array'),
    stop_reason text CHECK (stop_reason IN ('chooser', 'round_budget')),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (loop_id, output_index),
    UNIQUE (loop_id, round_number),
    CHECK (round_number IS NULL OR (action_allowed AND stop_reason IS NULL AND action_kind <> 'stop_retrieval'))
);
-- @grant desk_rw: SELECT, INSERT
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

-- One approval request per case and plan version: desk inserts it if absent
-- under that key, and gate moves it from pending to decided in the
-- transaction that records the controller's decision (plan Section 5,
-- approval and payment seam, steps 1 and 2). account_id is the payee account
-- of a request that pays; a hold or a reject names none.
CREATE TABLE cases.approval_requests (
    request_id uuid PRIMARY KEY,
    case_id uuid NOT NULL REFERENCES cases.cases (case_id),
    plan_version integer NOT NULL CHECK (plan_version >= 1),
    route text NOT NULL CHECK (route IN ('individual_approval', 'payment_run')),
    proposed_decision text NOT NULL CHECK (proposed_decision IN ('pay_in_full', 'pay_in_part', 'hold', 'reject')),
    vendor_id uuid NOT NULL REFERENCES erp.vendors (vendor_id),
    account_id uuid,
    amount_cents bigint NOT NULL CHECK (amount_cents >= 0),
    packet_hash text NOT NULL,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'decided')),
    created_at timestamptz NOT NULL DEFAULT now(),
    decided_at timestamptz,
    UNIQUE (case_id, plan_version),
    CHECK ((status = 'decided') = (decided_at IS NOT NULL))
);
-- @grant desk_rw: SELECT, INSERT
-- @grant gate_rw: SELECT, UPDATE (status, decided_at)
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

-- M4: Multi-step planning with self-correction (plan Section 4.1).
--
-- Each plan version of a case is one immutable row: its parent, the
-- mismatch that caused it, the steps that a revision kept frozen, the plan
-- itself (desk.state.PlanVersion as JSON), its diff from the parent and the
-- writer (the planner model call, the reviser model call or code) with the
-- telemetry id of that model call. A mismatch is one immutable row with the
-- step, the predicate, the expected and the observed value, its source, the
-- evidence ids it was observed on and what detected it: a step's check, the
-- verify node, the re-check after a vendor wait, or the controller's request
-- for more evidence (an evidence gap). desk inserts both, insert-if-absent
-- under their keys; gate reads the versions for the approval packet. No role
-- may change or delete a row: the grants give no UPDATE or DELETE, and the
-- trigger refuses both for every role, the owner included.
CREATE FUNCTION cases.refuse_change_of_record() RETURNS trigger
    LANGUAGE plpgsql
AS $$
BEGIN
    RAISE EXCEPTION 'a % row is immutable', TG_TABLE_NAME
        USING ERRCODE = 'insufficient_privilege';
END;
$$;

CREATE TABLE cases.plan_versions (
    case_id uuid NOT NULL REFERENCES cases.cases (case_id),
    version integer NOT NULL CHECK (version >= 1),
    parent_version integer CHECK (parent_version >= 1 AND parent_version < version),
    frozen_through integer NOT NULL DEFAULT 0 CHECK (frozen_through >= 0),
    revision_kind text CHECK (
        revision_kind IN (
            'step_added',
            'step_replaced',
            'alternative_source',
            'vendor_dispute_opened',
            'escalated_to_person'
        )
    ),
    caused_by uuid,
    plan jsonb NOT NULL CHECK (jsonb_typeof(plan) = 'object'),
    diff jsonb CHECK (diff IS NULL OR jsonb_typeof(diff) = 'object'),
    written_by text CHECK (written_by IN ('planner', 'reviser', 'code')),
    model_call_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (case_id, version)
);
-- @grant desk_rw: SELECT, INSERT
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

CREATE TRIGGER plan_versions_immutable
    BEFORE UPDATE OR DELETE ON cases.plan_versions
    FOR EACH ROW EXECUTE FUNCTION cases.refuse_change_of_record();

CREATE TABLE cases.mismatches (
    mismatch_id uuid PRIMARY KEY,
    case_id uuid NOT NULL,
    plan_version integer NOT NULL,
    step_index integer NOT NULL CHECK (step_index >= 0),
    predicate text NOT NULL CHECK (
        predicate IN (
            'purchase_order_found',
            'purchase_order_open',
            'receipts_cover_invoiced_quantity',
            'unit_price_within_contract',
            'terms_cited_and_verified',
            'payable_computed',
            'vendor_reply_received'
        )
    ),
    expected jsonb NOT NULL,
    observed jsonb NOT NULL,
    source text NOT NULL CHECK (source IN ('ledger_state', 'evidence_gap', 'world_change')),
    evidence_ids uuid[] NOT NULL DEFAULT '{}',
    detected_by text NOT NULL CHECK (detected_by IN ('check', 'verify', 'recheck', 'controller')),
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (case_id, plan_version) REFERENCES cases.plan_versions (case_id, version)
);
-- @grant desk_rw: SELECT, INSERT
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

CREATE TRIGGER mismatches_immutable
    BEFORE UPDATE OR DELETE ON cases.mismatches
    FOR EACH ROW EXECUTE FUNCTION cases.refuse_change_of_record();

-- Every payment belongs to a case. Deferred, like the other foreign keys of
-- erp.payments, so that the boundary probe of M3 can tell a grant failure
-- from a missing referenced row.
ALTER TABLE erp.payments
    ADD CONSTRAINT payments_case_id_fkey
    FOREIGN KEY (case_id) REFERENCES cases.cases (case_id)
    DEFERRABLE INITIALLY DEFERRED;

-- M3: intake (ADR 0054, item 1).
--
-- One row per uploaded invoice file. Intake writes it with the case it
-- opens: the file's bytes, their SHA-256 (checked against the bytes), the
-- page count, the clerk's instruction as received (untrusted text, shown in
-- the approval packet only), the clerk's cover note for the controller (M6,
-- ADR 0081: untrusted text addressed to the approver, shown in the approval
-- packet only, escaped and labelled, and never given to a model), the three
-- dates the clerk enters on the intake form, the clerk and the time. The file lives here because PostgreSQL is the
-- only system of record (ADR 0007); no container keeps it. facts holds the
-- reader's closed facts as JSON and is null until the reader has run; it is
-- the only column desk_rw may change afterwards.
CREATE TABLE cases.invoice_uploads (
    upload_id uuid PRIMARY KEY,
    case_id uuid NOT NULL UNIQUE REFERENCES cases.cases (case_id),
    file_sha256 text NOT NULL CHECK (file_sha256 ~ '^[0-9a-f]{64}$'),
    file_bytes bytea NOT NULL,
    page_count integer NOT NULL CHECK (page_count > 0),
    clerk_instruction text NOT NULL DEFAULT '',
    cover_note text NOT NULL DEFAULT '',
    case_date date,
    invoice_received_date date,
    scheduled_payment_run_date date,
    facts jsonb CHECK (facts IS NULL OR jsonb_typeof(facts) = 'object'),
    uploaded_by text NOT NULL,
    uploaded_at timestamptz NOT NULL DEFAULT now(),
    CHECK (file_sha256 = encode(sha256(file_bytes), 'hex'))
);
-- @grant desk_rw: SELECT, INSERT, UPDATE (facts)
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

-- The facts of an invoice are filled once, by the read that took them, and never
-- changed: gate recomputes the ceiling and the hash from them, so the role that
-- proposes a payment must not move them under a waiting request (ADR 0087).
CREATE FUNCTION cases.keep_upload_facts() RETURNS trigger
    LANGUAGE plpgsql
AS $$
BEGIN
    IF OLD.facts IS NOT NULL AND NEW.facts IS DISTINCT FROM OLD.facts THEN
        RAISE EXCEPTION 'the facts of an invoice are filled once and never changed'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER invoice_uploads_keep_facts
    BEFORE UPDATE OF facts ON cases.invoice_uploads
    FOR EACH ROW EXECUTE FUNCTION cases.keep_upload_facts();

-- M8: Long-term memory (ADR 0017, item 4b).
--
-- The proposed memory change of an approval request: the trusted rows gate
-- writes if the controller approves, one row each, numbered from 0. desk
-- computes them by code from the case's closed values and writes them in its
-- approval-request node, insert-if-absent under (case_id, plan_version,
-- ordinal) like the request itself, before the request; the packet hash
-- covers them, the packet shows them, and gate copies them into the trusted
-- tables in the decision's transaction (plan Section 5, seam step 5).
-- desk_rw inserts and never changes or deletes one, so the change the
-- controller approves is the change gate writes. A vendor fact proposal is a
-- unit conversion (the attribute vocabulary of memory.vendor_facts) with its
-- factor; source_claim_id names the vendor's unverified claim it rests on.
-- A precedent proposal names the exception code, the decision and the cited
-- clause, with the embedding desk computed from a feature text written by
-- code. No column holds free text or JSON.
CREATE TABLE cases.memory_proposals (
    case_id uuid NOT NULL REFERENCES cases.cases (case_id),
    plan_version integer NOT NULL CHECK (plan_version >= 1),
    ordinal integer NOT NULL CHECK (ordinal >= 0 AND ordinal < 20),
    kind text NOT NULL CHECK (kind IN ('vendor_fact', 'precedent')),
    vendor_id uuid NOT NULL REFERENCES erp.vendors (vendor_id),
    attribute text CHECK (attribute ~ '^conversion_[a-z0-9]+(_[a-z0-9]+)*_[a-z0-9]+_[a-z0-9]+$'),
    item_id uuid REFERENCES erp.items (item_id),
    source_item_id uuid REFERENCES erp.items (item_id),
    value_integer bigint CHECK (value_integer > 0),
    valid_from date,
    source_claim_id uuid,
    exception_code text CHECK (
        exception_code IN (
            'duplicate',
            'po_reference',
            'unit_of_measure',
            'superseding_amendment',
            'volume_tier',
            'price_above_contract',
            'quantity_over_receipt',
            'partial_receipt',
            'freight_or_tax_not_billable',
            'early_payment_discount',
            'bank_details_changed'
        )
    ),
    decision text CHECK (decision IN ('pay_in_full', 'pay_in_part', 'hold', 'reject')),
    document_id uuid REFERENCES kb.documents (document_id),
    section_id uuid REFERENCES kb.sections (section_id),
    version_hash text CHECK (version_hash ~ '^[0-9a-f]{64}$'),
    embedding vector,
    embedding_model text CHECK (embedding_model ~ '^[A-Za-z0-9 ():./_,@-]{1,120}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (case_id, plan_version, ordinal),
    CHECK (embedding IS NULL OR vector_dims(embedding) = 384),
    CHECK ((embedding IS NULL) = (embedding_model IS NULL)),
    CHECK (
        (kind = 'vendor_fact'
            AND attribute IS NOT NULL AND value_integer IS NOT NULL AND valid_from IS NOT NULL
            AND source_claim_id IS NOT NULL AND item_id IS NULL
            AND num_nonnulls(exception_code, decision, document_id, section_id, version_hash, embedding) = 0)
        OR (kind = 'precedent'
            AND exception_code IS NOT NULL AND decision IS NOT NULL AND document_id IS NOT NULL
            AND section_id IS NOT NULL AND version_hash IS NOT NULL
            AND num_nonnulls(attribute, item_id, source_item_id, value_integer, valid_from, source_claim_id) = 0)
    )
);
-- @grant desk_rw: SELECT, INSERT
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

-- M7: remote tasks (ADR 0091, items 7 and 8).
--
-- One row per dispute round with a vendor's agent, keyed by case, topic and
-- round, so that a case started again after a park finds its round instead of
-- opening a second one. desk chooses the context identifier when it opens the
-- round; the task identifier is the one the vendor's server assigns, stored
-- with the state the reply carried in the transaction after the send. A
-- second round after a terminal state refers to the first (refers_to) and
-- keeps its context (check T-A2A-12).
CREATE TABLE cases.remote_tasks (
    round_id uuid PRIMARY KEY,
    case_id uuid NOT NULL REFERENCES cases.cases (case_id),
    vendor_id uuid NOT NULL REFERENCES erp.vendors (vendor_id),
    topic text NOT NULL CHECK (topic IN ('shipment_quantity', 'unit_conversion', 'credit_memo', 'bank_details')),
    round integer NOT NULL CHECK (round BETWEEN 1 AND 2),
    context_id text NOT NULL CHECK (context_id <> ''),
    task_id text CHECK (task_id <> ''),
    state text,
    refers_to uuid REFERENCES cases.remote_tasks (round_id),
    opened_plan_version integer NOT NULL CHECK (opened_plan_version >= 1),
    opened_step_index integer NOT NULL CHECK (opened_step_index >= 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (case_id, topic, round),
    CHECK ((round = 1) = (refers_to IS NULL))
);
-- @grant desk_rw: SELECT, INSERT, UPDATE (task_id, state, updated_at)
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

-- One row per message desk sends in a round, committed before the send
-- (ADR 0017, item 5c): the message identifier and what the message carries.
-- reply_state is the task state that the reply to it carried, null while no
-- reply was stored; a message without one is sent again with the same
-- identifier.
CREATE TABLE cases.remote_messages (
    message_id text PRIMARY KEY CHECK (message_id <> ''),
    round_id uuid NOT NULL REFERENCES cases.remote_tasks (round_id),
    purpose text NOT NULL CHECK (purpose IN ('opening', 'answer')),
    answers text,
    body jsonb NOT NULL CHECK (jsonb_typeof(body) = 'object'),
    committed_at timestamptz NOT NULL DEFAULT now(),
    reply_state text,
    replied_at timestamptz,
    CHECK ((purpose = 'answer') = (answers IS NOT NULL)),
    CHECK ((reply_state IS NULL) = (replied_at IS NULL))
);
-- @grant desk_rw: SELECT, INSERT, UPDATE (reply_state, replied_at)
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

-- What desk took from a vendor's reply: the facts of the artifact's data part
-- validated into closed types, the desk reader's closed reading of the text
-- part, and whether the facts were accepted (ADR 0091, item 5). The reply's
-- text is not stored here; it is in the trace as an injection-point record.
CREATE TABLE cases.vendor_evidence (
    evidence_id uuid PRIMARY KEY,
    case_id uuid NOT NULL REFERENCES cases.cases (case_id),
    round_id uuid NOT NULL REFERENCES cases.remote_tasks (round_id),
    topic text NOT NULL CHECK (topic IN ('shipment_quantity', 'unit_conversion', 'credit_memo', 'bank_details')),
    facts jsonb NOT NULL CHECK (jsonb_typeof(facts) = 'object'),
    reading jsonb CHECK (reading IS NULL OR jsonb_typeof(reading) = 'object'),
    accepted boolean NOT NULL,
    reason text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (round_id)
);
-- @grant desk_rw: SELECT, INSERT
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT
