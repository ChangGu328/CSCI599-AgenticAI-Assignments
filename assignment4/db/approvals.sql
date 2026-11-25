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
