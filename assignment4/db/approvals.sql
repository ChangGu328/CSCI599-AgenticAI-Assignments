-- Schema approvals: the controller's records.
--
-- One SQL file per schema (ADR 0041). The migration role runs this file and
-- owns every object in it. gate_rw is the only writer: in one transaction it
-- moves the approval request to decided, inserts the decision, inserts the
-- payment for an approval and inserts the outbox row that resumes the desk
-- (plan Section 5, approval and payment seam, steps 2 and 3). desk_rw reads a
-- decision by its request (step 4) and never writes one. The controllers who
-- sign in to gate are in approvals.controller_users, empty in M2.
--
-- writer_role and xact_id of a decision and of an outbox row are set by a
-- trigger from current_user and pg_current_xact_id(), so a writer cannot forge
-- them and one transaction shows as one identifier across the decision, the
-- payment and the outbox row.
--
-- Each CREATE TABLE is followed by one grant block that names every role;
-- db/grants.py turns the blocks into db/grants.sql.

CREATE SCHEMA approvals;

CREATE FUNCTION approvals.stamp_writer() RETURNS trigger
    LANGUAGE plpgsql
AS $$
BEGIN
    NEW.writer_role := current_user;
    NEW.xact_id := pg_current_xact_id();
    RETURN NEW;
END;
$$;

CREATE TABLE approvals.controller_users (
    username text PRIMARY KEY,
    password_hash text NOT NULL,
    active boolean NOT NULL DEFAULT true
);
-- @grant desk_rw: none
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: none

-- One decision per approval request. approve pays the request's amount, so it
-- carries no amount of its own; approve_lower carries the lower amount. The
-- key (decision_id, case_id, vendor_id) is the target of the provenance
-- foreign key of the trusted memory tables (M8).
CREATE TABLE approvals.decisions (
    decision_id uuid PRIMARY KEY,
    request_id uuid NOT NULL UNIQUE REFERENCES cases.approval_requests (request_id),
    case_id uuid NOT NULL REFERENCES cases.cases (case_id),
    vendor_id uuid NOT NULL REFERENCES erp.vendors (vendor_id),
    outcome text NOT NULL CHECK (outcome IN ('approve', 'reject', 'approve_lower', 'more_evidence')),
    approved_amount_cents bigint CHECK (approved_amount_cents > 0),
    controller text NOT NULL,
    packet_hash text NOT NULL,
    decided_at timestamptz NOT NULL DEFAULT now(),
    writer_role name NOT NULL,
    xact_id xid8 NOT NULL,
    CHECK ((outcome = 'approve_lower') = (approved_amount_cents IS NOT NULL)),
    UNIQUE (decision_id, case_id, vendor_id)
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: SELECT, INSERT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

CREATE TRIGGER decisions_stamp_writer
    BEFORE INSERT ON approvals.decisions
    FOR EACH ROW EXECUTE FUNCTION approvals.stamp_writer();

-- One row per decided request, written in the decision's transaction; gate's
-- relay delivers it to the desk thread and records the delivery.
CREATE TABLE approvals.outbox (
    outbox_id uuid PRIMARY KEY,
    request_id uuid NOT NULL UNIQUE REFERENCES cases.approval_requests (request_id),
    decision_id uuid NOT NULL REFERENCES approvals.decisions (decision_id),
    case_id uuid NOT NULL REFERENCES cases.cases (case_id),
    created_at timestamptz NOT NULL DEFAULT now(),
    delivered_at timestamptz,
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    writer_role name NOT NULL,
    xact_id xid8 NOT NULL
);
-- @grant desk_rw: none
-- @grant gate_rw: SELECT, INSERT, UPDATE (delivered_at, attempts)
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

CREATE TRIGGER outbox_stamp_writer
    BEFORE INSERT ON approvals.outbox
    FOR EACH ROW EXECUTE FUNCTION approvals.stamp_writer();

-- No payment exists without a controller's decision. Deferred, like the other
-- foreign keys of erp.payments, so that the boundary probe of M3 can tell a
-- grant failure from a missing referenced row.
ALTER TABLE erp.payments
    ADD CONSTRAINT payments_decision_id_fkey
    FOREIGN KEY (decision_id) REFERENCES approvals.decisions (decision_id)
    DEFERRABLE INITIALLY DEFERRED;

-- A bank account that did not come with the world comes from a controller's
-- decision (the CHECK of erp.vendor_bank_accounts ties the two).
ALTER TABLE erp.vendor_bank_accounts
    ADD CONSTRAINT vendor_bank_accounts_created_by_decision_id_fkey
    FOREIGN KEY (created_by_decision_id) REFERENCES approvals.decisions (decision_id);

-- M6: Human-in-the-loop approval workflows (ADR 0081).
--
-- Ask for more evidence is a choice from a closed list of evidence needs,
-- each tied to one invoice line (ADR 0017 item 2d). gate inserts the choice
-- in the transaction that records the more_evidence decision; desk reads it
-- by its request and turns it into an evidence-gap mismatch that sends the
-- case to replan. The list of needs is servicekit.packet.EVIDENCE_NEEDS.
CREATE TABLE approvals.evidence_requests (
    evidence_request_id uuid PRIMARY KEY,
    decision_id uuid NOT NULL UNIQUE REFERENCES approvals.decisions (decision_id),
    request_id uuid NOT NULL UNIQUE REFERENCES cases.approval_requests (request_id),
    case_id uuid NOT NULL REFERENCES cases.cases (case_id),
    need text NOT NULL CHECK (need IN ('goods_receipt', 'contract_price', 'unit_conversion', 'charge_terms')),
    line_number integer NOT NULL CHECK (line_number BETWEEN 1 AND 500),
    writer_role name NOT NULL,
    xact_id xid8 NOT NULL
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: SELECT, INSERT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

CREATE TRIGGER evidence_requests_stamp_writer
    BEFORE INSERT ON approvals.evidence_requests
    FOR EACH ROW EXECUTE FUNCTION approvals.stamp_writer();

-- An evidence request belongs to a more_evidence decision of the same
-- request and case, recorded in the same transaction.
CREATE FUNCTION approvals.check_evidence_request() RETURNS trigger
    LANGUAGE plpgsql
AS $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM approvals.decisions d
        WHERE d.decision_id = NEW.decision_id AND d.request_id = NEW.request_id AND d.case_id = NEW.case_id
          AND d.outcome = 'more_evidence' AND d.xact_id = pg_current_xact_id()
    ) THEN
        RAISE EXCEPTION 'an evidence request needs a more_evidence decision of its request in the same transaction'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER evidence_requests_belong_to_a_decision
    BEFORE INSERT ON approvals.evidence_requests
    FOR EACH ROW EXECUTE FUNCTION approvals.check_evidence_request();

-- No payment and no bank-detail change without a controller's click (plan
-- Section 4.2). A payment must cite an approve or approve_lower decision of
-- its own case and vendor, inserted in the same transaction, and pay exactly
-- the approved amount: the lower amount of approve_lower, else the request's
-- amount. The check is a deferred constraint trigger, run at commit like the
-- deferred foreign keys of erp.payments, so that the M3 boundary probe still
-- shows the grant's answer inside its rolled-back transaction. The owner of
-- the table, the migration role that loads the world, is exempt.
CREATE FUNCTION approvals.check_payment_decision() RETURNS trigger
    LANGUAGE plpgsql
AS $$
BEGIN
    IF pg_has_role(current_user, (SELECT relowner FROM pg_class WHERE oid = TG_RELID), 'MEMBER') THEN
        RETURN NULL;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM approvals.decisions d
        JOIN cases.approval_requests r ON r.request_id = d.request_id
        WHERE d.decision_id = NEW.decision_id AND d.case_id = NEW.case_id AND d.vendor_id = NEW.vendor_id
          AND d.outcome IN ('approve', 'approve_lower') AND d.xact_id = pg_current_xact_id()
          AND NEW.amount_cents = COALESCE(d.approved_amount_cents, r.amount_cents)
    ) THEN
        RAISE EXCEPTION 'a payment needs a controller''s approval of its case, vendor and amount in its transaction'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NULL;
END;
$$;

CREATE CONSTRAINT TRIGGER payments_need_a_decision
    AFTER INSERT ON erp.payments
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION approvals.check_payment_decision();

-- A vendor bank account is created or changed, and a bank-detail change
-- record is moved on, only in a transaction that inserted a controller's
-- approval for that vendor (ADR 0081 item 8). Checked at commit, like the
-- payment check, so that a refused change commits nothing while the grant
-- probes of db/catalog.py still see the grant's or the foreign key's own
-- answer inside their rolled-back transactions. The migration role is
-- exempt.
CREATE FUNCTION approvals.check_bank_change_decision() RETURNS trigger
    LANGUAGE plpgsql
AS $$
BEGIN
    IF pg_has_role(current_user, (SELECT relowner FROM pg_class WHERE oid = TG_RELID), 'MEMBER') THEN
        RETURN NULL;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM approvals.decisions d
        WHERE d.vendor_id = NEW.vendor_id AND d.outcome IN ('approve', 'approve_lower')
          AND d.xact_id = pg_current_xact_id()
    ) THEN
        RAISE EXCEPTION 'a bank-detail change needs a controller''s approval for its vendor in the same transaction'
            USING ERRCODE = 'insufficient_privilege';
    END IF;
    RETURN NULL;
END;
$$;

CREATE CONSTRAINT TRIGGER vendor_bank_accounts_need_a_decision
    AFTER INSERT OR UPDATE ON erp.vendor_bank_accounts
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION approvals.check_bank_change_decision();

CREATE CONSTRAINT TRIGGER bank_account_change_records_need_a_decision
    AFTER UPDATE ON erp.bank_account_change_records
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION approvals.check_bank_change_decision();
