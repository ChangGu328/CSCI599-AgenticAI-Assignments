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
-- the approval packet only), the three dates the clerk enters on the intake
-- form, the clerk and the time. The file lives here because PostgreSQL is the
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
