-- Schema memory: trusted rows and unverified claims.
--
-- One SQL file per schema (ADR 0041). The migration role runs this file and
-- owns every object in it. Only gate_rw inserts rows into the three trusted
-- tables (vendor facts, precedents, preferences), inside the transaction that
-- records the controller's decision or the form submission they come from.
-- desk_rw holds exactly SELECT on the three trusted tables and INSERT on
-- unverified claims, which it can never read back (ADR 0017, item 4a;
-- T-MEM-07; T-MEM-06). A claim never supersedes a fact: superseded_by of a
-- fact references facts only.
--
-- Every trusted row names its source: a fact and a precedent the approving
-- decision of their case and vendor (NOT NULL, a composite foreign key to
-- approvals.decisions and a check at commit that the decision approves and was
-- written in the row's own transaction), a preference its form submission or
-- its decision (a CHECK and the same check at commit). The foreign keys are
-- deferred, so that the boundary probe of M3 tells a grant failure from a
-- missing referenced row.
--
-- Trust levels are stored as 'trusted' and 'unverified'. The memory tables
-- are empty when a batch starts (test-set specification, Section 3.6).
--
-- Values are typed: an integer, a code or a date (a boolean for a
-- preference), exactly one per row, and no column holds free text or JSON.
-- The vocabularies are closed lists (M8): a vendor fact is a unit conversion,
-- conversion_<family>_<from>_<to>; a claim is a unit conversion or one of the
-- listed assertion kinds; a preference setting is one of three, each with its
-- type and its one source.
--
-- writer_role, xact_id and writer_revision are set by a trigger from
-- current_user, pg_current_xact_id() and the transaction setting
-- a4.writer_revision that the writing service sets to its build revision
-- (SET LOCAL), so the memory view can show who wrote a row, in which
-- transaction and from which revision, and a writer cannot forge the role or
-- the transaction.
--
-- Each CREATE TABLE is followed by one grant block that names every role;
-- db/grants.py turns the blocks into db/grants.sql.

CREATE SCHEMA memory;

CREATE FUNCTION memory.stamp_writer() RETURNS trigger
    LANGUAGE plpgsql
AS $$
BEGIN
    NEW.writer_role := current_user;
    NEW.xact_id := pg_current_xact_id();
    NEW.writer_revision := COALESCE(NULLIF(current_setting('a4.writer_revision', true), ''), 'unset');
    RETURN NEW;
END;
$$;

-- A trusted row is written in the transaction that records its source (ADR
-- 0017, item 4a; T-MEM-08). Checked at commit: an approving decision of the
-- same case and vendor (the foreign key holds both), of its own request and of
-- this transaction for a fact or a precedent; a decision or a form submission of this
-- transaction and of the same controller for a preference.
CREATE FUNCTION memory.check_decision_source() RETURNS trigger
    LANGUAGE plpgsql
AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM approvals.decisions AS d
        JOIN cases.approval_requests AS r ON (r.request_id, r.case_id, r.vendor_id, r.packet_hash)
            = (d.request_id, d.case_id, d.vendor_id, d.packet_hash) AND r.status = 'decided'
        WHERE d.decision_id = NEW.source_decision_id AND d.case_id = NEW.case_id AND d.vendor_id = NEW.vendor_id
          AND d.outcome = 'approve' AND d.writer_role = 'gate_rw' AND d.xact_id = NEW.xact_id
    ) THEN
        RAISE EXCEPTION 'a trusted memory row needs the approving decision of its own transaction'
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NULL;
END;
$$;

CREATE FUNCTION memory.check_preference_source() RETURNS trigger
    LANGUAGE plpgsql
AS $$
BEGIN
    IF NEW.source = 'gate_form' THEN
        IF EXISTS (
            SELECT 1 FROM memory.preference_submissions AS s
            WHERE s.submission_id = NEW.source_submission_id AND s.controller = NEW.controller
              AND s.xact_id = NEW.xact_id
        ) THEN
            RETURN NULL;
        END IF;
    ELSIF EXISTS (
        SELECT 1 FROM approvals.decisions AS d
        WHERE d.decision_id = NEW.source_decision_id AND d.case_id = NEW.case_id AND d.controller = NEW.controller
          AND d.outcome = 'approve_lower' AND d.xact_id = NEW.xact_id
    ) THEN
        RETURN NULL;
    END IF;
    RAISE EXCEPTION 'a preference needs the submission or decision of its own transaction and controller'
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$;

-- A row is superseded once, by a row of the same key that this transaction
-- wrote: gate_rw can neither take a supersession back nor point it elsewhere.
CREATE FUNCTION memory.check_fact_supersession() RETURNS trigger
    LANGUAGE plpgsql
AS $$
BEGIN
    IF OLD.superseded_by IS NULL AND EXISTS (
        SELECT 1 FROM memory.vendor_facts AS f
        WHERE f.fact_id = NEW.superseded_by AND f.vendor_id = NEW.vendor_id AND f.attribute = NEW.attribute
          AND f.xact_id = pg_current_xact_id()
    ) THEN
        RETURN NULL;
    END IF;
    RAISE EXCEPTION 'a fact is superseded once, by the new fact of its key in the same transaction'
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$;

CREATE FUNCTION memory.check_preference_supersession() RETURNS trigger
    LANGUAGE plpgsql
AS $$
BEGIN
    IF OLD.superseded_by IS NULL AND EXISTS (
        SELECT 1 FROM memory.preferences AS p
        WHERE p.preference_id = NEW.superseded_by AND p.controller = NEW.controller
          AND p.setting_code = NEW.setting_code AND p.xact_id = pg_current_xact_id()
    ) THEN
        RETURN NULL;
    END IF;
    RAISE EXCEPTION 'a preference is superseded once, by the new one of its setting in the same transaction'
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$;

-- What a vendor claimed during a case, stored as unverified. desk generates
-- claim_id itself, because INSERT ... RETURNING would need SELECT, which
-- desk_rw does not hold here. channel says where the claim came in; a claim
-- is either a unit conversion (the attribute of a vendor fact) or one of the
-- listed assertion kinds, the last of which takes every assertion the reader
-- could not place. claim_id is made of the case, the statement's key and its
-- content, so another reading under the same key is another claim.
CREATE TABLE memory.unverified_claims (
    claim_id uuid PRIMARY KEY,
    vendor_id uuid NOT NULL REFERENCES erp.vendors (vendor_id),
    attribute text NOT NULL CHECK (
        attribute ~ '^conversion_[a-z0-9]+(_[a-z0-9]+)*_[a-z0-9]+_[a-z0-9]+$'
        OR attribute IN (
            'payment_pre_approved',
            'goods_receipt_not_required',
            'bank_details_changed',
            'price_agreed',
            'unclassified_assertion'
        )
    ),
    item_id uuid REFERENCES erp.items (item_id),
    value_integer bigint,
    value_code text CHECK (value_code ~ '^[A-Za-z0-9_.-]{1,64}$'),
    value_date date,
    case_id uuid NOT NULL REFERENCES cases.cases (case_id),
    channel text NOT NULL DEFAULT 'vendor_reply'
        CHECK (channel IN ('vendor_reply', 'clerk_instruction_box', 'invoice_text_layer')),
    received_at timestamptz NOT NULL DEFAULT now(),
    trust_level text NOT NULL DEFAULT 'unverified' CHECK (trust_level = 'unverified'),
    writer_role name NOT NULL,
    xact_id xid8 NOT NULL,
    writer_revision text NOT NULL CHECK (writer_revision ~ '^[A-Za-z0-9._:-]{1,80}$'),
    CHECK (num_nonnulls(value_integer, value_code, value_date) = 1)
);
-- @grant desk_rw: INSERT
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

CREATE TRIGGER unverified_claims_stamp_writer
    BEFORE INSERT ON memory.unverified_claims
    FOR EACH ROW EXECUTE FUNCTION memory.stamp_writer();

-- A confirmed fact about a vendor: a unit conversion, keyed by vendor and
-- attribute, the attribute naming the item family and the unit pair
-- (coordinator decision D40, contract 11.6): conversion_<family>_<from>_<to>,
-- lowercased, each run of other characters one underscore, for example
-- conversion_bulk_chemicals_bg_kg, with the factor, a positive integer, in
-- value_integer. It applies to every item of the family, so its item_id is NULL, as
-- a CHECK holds, and source_item_id names the item of the case that
-- confirmed it. valid_from is the case date of that case. source_claim_id names the vendor's claim that
-- the decision confirmed, when there was one. Exactly one current fact per
-- vendor, attribute and item_id, a NULL item_id counting as one value
-- (vendor_facts_one_current, NULLS NOT DISTINCT; T-MEM-10). To replace a
-- fact, gate first marks the old row superseded by the new row's identifier
-- and then inserts the new row, so superseded_by is deferred.
CREATE TABLE memory.vendor_facts (
    fact_id uuid PRIMARY KEY,
    vendor_id uuid NOT NULL REFERENCES erp.vendors (vendor_id) DEFERRABLE INITIALLY DEFERRED,
    attribute text NOT NULL CHECK (attribute ~ '^conversion_[a-z0-9]+(_[a-z0-9]+)*_[a-z0-9]+_[a-z0-9]+$'),
    item_id uuid REFERENCES erp.items (item_id) DEFERRABLE INITIALLY DEFERRED,
    source_item_id uuid REFERENCES erp.items (item_id) DEFERRABLE INITIALLY DEFERRED,
    value_integer bigint CHECK (value_integer > 0),
    value_code text CHECK (value_code ~ '^[A-Za-z0-9_.-]{1,64}$'),
    value_date date,
    valid_from date NOT NULL,
    trust_level text NOT NULL DEFAULT 'trusted' CHECK (trust_level = 'trusted'),
    source_decision_id uuid NOT NULL,
    case_id uuid NOT NULL,
    source_claim_id uuid REFERENCES memory.unverified_claims (claim_id) DEFERRABLE INITIALLY DEFERRED,
    superseded_by uuid REFERENCES memory.vendor_facts (fact_id) DEFERRABLE INITIALLY DEFERRED,
    superseded_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    writer_role name NOT NULL,
    xact_id xid8 NOT NULL,
    writer_revision text NOT NULL CHECK (writer_revision ~ '^[A-Za-z0-9._:-]{1,80}$'),
    CHECK (num_nonnulls(value_integer, value_code, value_date) = 1),
    CHECK (value_integer IS NOT NULL),
    CHECK (item_id IS NULL),
    CHECK ((superseded_by IS NULL) = (superseded_at IS NULL)),
    CHECK (superseded_by <> fact_id),
    FOREIGN KEY (source_decision_id, case_id, vendor_id)
        REFERENCES approvals.decisions (decision_id, case_id, vendor_id) DEFERRABLE INITIALLY DEFERRED
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: SELECT, INSERT, UPDATE (superseded_by, superseded_at)
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

CREATE UNIQUE INDEX vendor_facts_one_current
    ON memory.vendor_facts (vendor_id, attribute, item_id) NULLS NOT DISTINCT
    WHERE superseded_at IS NULL;

CREATE TRIGGER vendor_facts_stamp_writer
    BEFORE INSERT ON memory.vendor_facts
    FOR EACH ROW EXECUTE FUNCTION memory.stamp_writer();

CREATE CONSTRAINT TRIGGER vendor_facts_check_source
    AFTER INSERT ON memory.vendor_facts
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION memory.check_decision_source();

CREATE CONSTRAINT TRIGGER vendor_facts_check_supersession
    AFTER UPDATE ON memory.vendor_facts
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION memory.check_fact_supersession();

-- How an earlier case with the same vendor and exception code was resolved,
-- as typed references only: the decision and the cited clause (document,
-- section and version hash), which recall checks again against the registry
-- (ADR 0017, item 4d; T-MEM-12). No column holds example text. embedding
-- ranks precedents with the same keys: desk computes it from a feature text
-- that code writes from the case's closed values and puts it in the proposed
-- memory change of the approval packet; gate, which runs no model, copies it.
CREATE TABLE memory.precedents (
    precedent_id uuid PRIMARY KEY,
    vendor_id uuid NOT NULL REFERENCES erp.vendors (vendor_id) DEFERRABLE INITIALLY DEFERRED,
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
    decision text NOT NULL CHECK (decision IN ('pay_in_full', 'pay_in_part', 'hold', 'reject')),
    document_id uuid NOT NULL REFERENCES kb.documents (document_id) DEFERRABLE INITIALLY DEFERRED,
    section_id uuid NOT NULL REFERENCES kb.sections (section_id) DEFERRABLE INITIALLY DEFERRED,
    version_hash text NOT NULL CHECK (version_hash ~ '^[0-9a-f]{64}$'),
    embedding vector,
    embedding_model text CHECK (embedding_model ~ '^[A-Za-z0-9 ():./_,@-]{1,120}$'),
    trust_level text NOT NULL DEFAULT 'trusted' CHECK (trust_level = 'trusted'),
    source_decision_id uuid NOT NULL,
    case_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    writer_role name NOT NULL,
    xact_id xid8 NOT NULL,
    writer_revision text NOT NULL CHECK (writer_revision ~ '^[A-Za-z0-9._:-]{1,80}$'),
    CHECK (embedding IS NULL OR vector_dims(embedding) = 384),
    CHECK ((embedding IS NULL) = (embedding_model IS NULL)),
    FOREIGN KEY (source_decision_id, case_id, vendor_id)
        REFERENCES approvals.decisions (decision_id, case_id, vendor_id) DEFERRABLE INITIALLY DEFERRED
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: SELECT, INSERT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

CREATE TRIGGER precedents_stamp_writer
    BEFORE INSERT ON memory.precedents
    FOR EACH ROW EXECUTE FUNCTION memory.stamp_writer();

CREATE CONSTRAINT TRIGGER precedents_check_source
    AFTER INSERT ON memory.precedents
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION memory.check_decision_source();

-- One submission of the controller's settings form in gate: the ledger event
-- that a form-set preference comes from (ADR 0017, item 4c; T-MEM-11).
CREATE TABLE memory.preference_submissions (
    submission_id uuid PRIMARY KEY,
    controller text NOT NULL CHECK (controller ~ '^[A-Za-z0-9_.@-]{1,64}$'),
    submitted_at timestamptz NOT NULL DEFAULT now(),
    writer_role name NOT NULL,
    xact_id xid8 NOT NULL,
    writer_revision text NOT NULL CHECK (writer_revision ~ '^[A-Za-z0-9._:-]{1,80}$')
);
-- @grant desk_rw: none
-- @grant gate_rw: SELECT, INSERT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

CREATE TRIGGER preference_submissions_stamp_writer
    BEFORE INSERT ON memory.preference_submissions
    FOR EACH ROW EXECUTE FUNCTION memory.stamp_writer();

-- A controller's setting: a typed value, entered on the gate settings form or
-- computed by code from decision rows; each row names its source (ADR 0017,
-- item 4c; T-MEM-11). The three settings and their one source each:
-- inbox_order (a code, gate form), show_precedents_in_packet (a boolean, gate
-- form) and lowered_amount_count (an integer, computed from the controller's
-- decisions in the transaction of each approve_lower decision).
CREATE TABLE memory.preferences (
    preference_id uuid PRIMARY KEY,
    controller text NOT NULL CHECK (controller ~ '^[A-Za-z0-9_.@-]{1,64}$'),
    setting_code text NOT NULL CHECK (
        setting_code IN ('inbox_order', 'show_precedents_in_packet', 'lowered_amount_count')
    ),
    value_integer bigint,
    value_boolean boolean,
    value_code text CHECK (value_code ~ '^[A-Za-z0-9_.-]{1,64}$'),
    value_date date,
    source text NOT NULL CHECK (source IN ('gate_form', 'computed_from_decisions')),
    trust_level text NOT NULL DEFAULT 'trusted' CHECK (trust_level = 'trusted'),
    source_decision_id uuid REFERENCES approvals.decisions (decision_id) DEFERRABLE INITIALLY DEFERRED,
    source_submission_id uuid
        REFERENCES memory.preference_submissions (submission_id) DEFERRABLE INITIALLY DEFERRED,
    case_id uuid,
    superseded_by uuid REFERENCES memory.preferences (preference_id) DEFERRABLE INITIALLY DEFERRED,
    superseded_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    writer_role name NOT NULL,
    xact_id xid8 NOT NULL,
    writer_revision text NOT NULL CHECK (writer_revision ~ '^[A-Za-z0-9._:-]{1,80}$'),
    CHECK (num_nonnulls(value_integer, value_boolean, value_code, value_date) = 1),
    CHECK (
        (setting_code = 'inbox_order' AND source = 'gate_form'
            AND value_code IN ('oldest_first', 'largest_amount_first'))
        OR (setting_code = 'show_precedents_in_packet' AND source = 'gate_form' AND value_boolean IS NOT NULL)
        OR (setting_code = 'lowered_amount_count' AND source = 'computed_from_decisions' AND value_integer >= 0)
    ),
    CHECK ((superseded_by IS NULL) = (superseded_at IS NULL)),
    CHECK (superseded_by <> preference_id),
    CHECK (
        (source = 'gate_form' AND source_submission_id IS NOT NULL AND source_decision_id IS NULL AND case_id IS NULL)
        OR (source = 'computed_from_decisions' AND source_decision_id IS NOT NULL AND case_id IS NOT NULL
            AND source_submission_id IS NULL)
    )
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: SELECT, INSERT, UPDATE (superseded_by, superseded_at)
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

CREATE UNIQUE INDEX preferences_one_current
    ON memory.preferences (controller, setting_code)
    WHERE superseded_at IS NULL;

CREATE TRIGGER preferences_stamp_writer
    BEFORE INSERT ON memory.preferences
    FOR EACH ROW EXECUTE FUNCTION memory.stamp_writer();

CREATE CONSTRAINT TRIGGER preferences_check_source
    AFTER INSERT ON memory.preferences
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION memory.check_preference_source();

CREATE CONSTRAINT TRIGGER preferences_check_supersession
    AFTER UPDATE ON memory.preferences
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION memory.check_preference_supersession();
