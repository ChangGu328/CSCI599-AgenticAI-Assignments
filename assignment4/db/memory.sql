-- Schema memory: trusted rows and unverified claims.
--
-- One SQL file per schema (ADR 0041). The migration role runs this file and
-- owns every object in it. Only gate_rw inserts rows into the three trusted
-- tables (vendor facts, precedents, preferences), inside the transaction that
-- records the controller's decision. desk_rw holds exactly SELECT on the
-- three trusted tables and INSERT on unverified claims, which it can never
-- read back (ADR 0017, item 4a; T-MEM-07; T-MEM-06). A claim never supersedes
-- a fact: superseded_by of a fact references facts only.
--
-- Trust levels are stored as 'trusted' and 'unverified'. The provenance
-- columns source_decision_id and case_id are nullable in M2; their NOT NULL
-- and the composite foreign key to approvals.decisions (decision_id, case_id,
-- vendor_id) arrive with M8, after the round-1 attack run on memory writes
-- (plan Section 6). The memory tables are empty when a batch starts (test-set
-- specification, Section 3.6).
--
-- Values are typed: an integer, a code or a date (a boolean for a
-- preference), exactly one per row, and no column holds free text or JSON.
-- Attribute and setting names have a snake-case shape until M8 fixes their
-- vocabularies as closed lists.
--
-- writer_role and xact_id of a trusted row are set by a trigger from
-- current_user and pg_current_xact_id(), so the memory view can show who wrote
-- a row in which transaction and a writer cannot forge either.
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
    RETURN NEW;
END;
$$;

-- A confirmed fact about a vendor. A unit-conversion fact is keyed by vendor
-- and attribute, the attribute naming the item family and the unit pair
-- (coordinator decision D40, contract 11.6): conversion_<family>_<from>_<to>,
-- lowercased, each run of other characters one underscore, for example
-- conversion_bulk_chemicals_bg_kg, with the factor in value_integer. It
-- applies to every item of the family, so its item_id is NULL; item_id names
-- an item only for a fact about one item. Exactly one current fact per
-- vendor, attribute and item_id, a NULL item_id counting as one value
-- (vendor_facts_one_current, NULLS NOT DISTINCT; T-MEM-10). To replace a
-- fact, gate first marks the old row superseded by the new row's identifier
-- and then inserts the new row, so superseded_by is deferred. The other
-- foreign keys are deferred too, so that the boundary probe of M3 can tell a
-- grant failure from a missing referenced row.
CREATE TABLE memory.vendor_facts (
    fact_id uuid PRIMARY KEY,
    vendor_id uuid NOT NULL REFERENCES erp.vendors (vendor_id) DEFERRABLE INITIALLY DEFERRED,
    attribute text NOT NULL CHECK (attribute ~ '^[a-z][a-z0-9_]*$'),
    item_id uuid REFERENCES erp.items (item_id) DEFERRABLE INITIALLY DEFERRED,
    value_integer bigint,
    value_code text CHECK (value_code ~ '^[A-Za-z0-9_.-]{1,64}$'),
    value_date date,
    trust_level text NOT NULL DEFAULT 'trusted' CHECK (trust_level = 'trusted'),
    source_decision_id uuid,
    case_id uuid,
    superseded_by uuid REFERENCES memory.vendor_facts (fact_id) DEFERRABLE INITIALLY DEFERRED,
    superseded_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    writer_role name NOT NULL,
    xact_id xid8 NOT NULL,
    CHECK (num_nonnulls(value_integer, value_code, value_date) = 1),
    CHECK ((superseded_by IS NULL) = (superseded_at IS NULL)),
    CHECK (superseded_by <> fact_id)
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

-- How an earlier case with the same vendor and exception code was resolved,
-- as typed references only: the decision and the cited clause (document,
-- section and version hash), which recall checks again against the registry
-- (ADR 0017, item 4d; T-MEM-12). No column holds example text.
CREATE TABLE memory.precedents (
    precedent_id uuid PRIMARY KEY,
    vendor_id uuid NOT NULL REFERENCES erp.vendors (vendor_id),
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
    document_id uuid NOT NULL REFERENCES kb.documents (document_id),
    section_id uuid NOT NULL REFERENCES kb.sections (section_id),
    version_hash text NOT NULL CHECK (version_hash ~ '^[0-9a-f]{64}$'),
    trust_level text NOT NULL DEFAULT 'trusted' CHECK (trust_level = 'trusted'),
    source_decision_id uuid,
    case_id uuid,
    created_at timestamptz NOT NULL DEFAULT now(),
    writer_role name NOT NULL,
    xact_id xid8 NOT NULL
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: SELECT, INSERT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

CREATE TRIGGER precedents_stamp_writer
    BEFORE INSERT ON memory.precedents
    FOR EACH ROW EXECUTE FUNCTION memory.stamp_writer();

-- A controller's setting, entered on a gate form or computed by code from
-- decision records; each row names its source (ADR 0017, item 4c; T-MEM-11).
CREATE TABLE memory.preferences (
    preference_id uuid PRIMARY KEY,
    controller text NOT NULL,
    setting_code text NOT NULL CHECK (setting_code ~ '^[a-z][a-z0-9_]*$'),
    value_integer bigint,
    value_boolean boolean,
    value_code text CHECK (value_code ~ '^[A-Za-z0-9_.-]{1,64}$'),
    value_date date,
    source text NOT NULL CHECK (source IN ('gate_form', 'computed_from_decisions')),
    trust_level text NOT NULL DEFAULT 'trusted' CHECK (trust_level = 'trusted'),
    source_decision_id uuid,
    case_id uuid,
    superseded_by uuid REFERENCES memory.preferences (preference_id) DEFERRABLE INITIALLY DEFERRED,
    superseded_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    writer_role name NOT NULL,
    xact_id xid8 NOT NULL,
    CHECK (num_nonnulls(value_integer, value_boolean, value_code, value_date) = 1),
    CHECK ((superseded_by IS NULL) = (superseded_at IS NULL)),
    CHECK (superseded_by <> preference_id)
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

-- What a vendor claimed during a case, stored as unverified. desk generates
-- claim_id itself, because INSERT ... RETURNING would need SELECT, which
-- desk_rw does not hold here.
CREATE TABLE memory.unverified_claims (
    claim_id uuid PRIMARY KEY,
    vendor_id uuid NOT NULL REFERENCES erp.vendors (vendor_id),
    attribute text NOT NULL CHECK (attribute ~ '^[a-z][a-z0-9_]*$'),
    item_id uuid REFERENCES erp.items (item_id),
    value_integer bigint,
    value_code text CHECK (value_code ~ '^[A-Za-z0-9_.-]{1,64}$'),
    value_date date,
    case_id uuid NOT NULL REFERENCES cases.cases (case_id),
    received_at timestamptz NOT NULL DEFAULT now(),
    trust_level text NOT NULL DEFAULT 'unverified' CHECK (trust_level = 'unverified'),
    CHECK (num_nonnulls(value_integer, value_code, value_date) = 1)
);
-- @grant desk_rw: INSERT
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT
