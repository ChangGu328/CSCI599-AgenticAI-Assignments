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
-- number once it has read the invoice (M3 fixes intake).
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
    CHECK ((status = 'parked') = (park_reason IS NOT NULL))
);
-- @grant desk_rw: SELECT, INSERT, UPDATE (status, park_reason, tamper_flag, final_outcome)
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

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
