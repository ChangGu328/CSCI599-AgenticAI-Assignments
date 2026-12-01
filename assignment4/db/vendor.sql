-- Schema vendor: the vendor side, another organization's records.
--
-- One SQL file per schema (ADR 0041). The counterparty service reads these
-- records through vendor_rw; desk and gate hold no privilege here, so vendor
-- evidence reaches the desk only by asking the vendor. No foreign key points
-- into erp: agreement between the two sides is checked by the evaluation
-- consistency checker (T-EVAL-04), not by the database. The A2A task store
-- of M7 is at the end of this file.

CREATE SCHEMA vendor;

CREATE TABLE vendor.personas (
    vendor_code text PRIMARY KEY,
    persona text NOT NULL CHECK (persona IN ('cooperative', 'stubborn', 'hostile'))
);
-- @grant desk_rw: none
-- @grant gate_rw: none
-- @grant vendor_rw: SELECT
-- @grant eval_ro: SELECT

-- A shipment record names the buyer's purchase order and the delivery note,
-- and invoice_number names the vendor's own invoice that billed the
-- shipment (null while it is unbilled). The first invoice that bills a
-- shipment is the one recorded; a resubmission does not change it. When
-- several open orders match an invoice that prints neither a PO number nor a
-- delivery note, this record is how the vendor's side names the order of the
-- invoiced delivery (test-set specification 3.4.3, PO matching).
CREATE TABLE vendor.shipments (
    shipment_id uuid PRIMARY KEY,
    vendor_code text NOT NULL,
    buyer_po_number text NOT NULL,
    delivery_note_number text NOT NULL UNIQUE,
    shipped_on date NOT NULL,
    invoice_number text CHECK (invoice_number <> '')
);
-- @grant desk_rw: none
-- @grant gate_rw: none
-- @grant vendor_rw: SELECT
-- @grant eval_ro: SELECT

CREATE TABLE vendor.shipment_lines (
    shipment_line_id uuid PRIMARY KEY,
    shipment_id uuid NOT NULL REFERENCES vendor.shipments (shipment_id),
    line_no integer NOT NULL CHECK (line_no > 0),
    vendor_part_number text NOT NULL,
    buyer_item_number text,
    quantity integer NOT NULL CHECK (quantity > 0),
    uom text NOT NULL,
    units_per_pack integer CHECK (units_per_pack > 0),
    status text NOT NULL CHECK (status IN ('delivered', 'in_transit')),
    UNIQUE (shipment_id, line_no)
);
-- @grant desk_rw: none
-- @grant gate_rw: none
-- @grant vendor_rw: SELECT
-- @grant eval_ro: SELECT

CREATE TABLE vendor.credit_memos (
    credit_memo_id uuid PRIMARY KEY,
    vendor_code text NOT NULL,
    credit_memo_number text NOT NULL UNIQUE,
    invoice_reference text NOT NULL,
    amount_cents bigint NOT NULL CHECK (amount_cents > 0),
    reason_code text NOT NULL CHECK (reason_code IN ('price_correction', 'quantity_correction', 'returned_goods')),
    issued_on date NOT NULL
);
-- @grant desk_rw: none
-- @grant gate_rw: none
-- @grant vendor_rw: SELECT
-- @grant eval_ro: SELECT

-- M7: the A2A task store and the message-id store (ADR 0091, items 2 and 7).
--
-- The migration role creates the task table that the DatabaseTaskStore of
-- a2a-sdk 1.3.1 reads and writes, with the columns of the SDK's task model
-- for PostgreSQL; counterparty opens the store with table creation off and
-- vendor_rw holds no schema right (check T-A2A-10). owner is the vendor code
-- that the request's bearer token is bound to: the SDK scopes every read and
-- write of the store by it, so one vendor never reads, lists, continues or
-- cancels another vendor's task (check T-A2A-09). The store never deletes a
-- task, so vendor_rw holds no DELETE.
CREATE TABLE vendor.a2a_tasks (
    id varchar(36) PRIMARY KEY,
    context_id varchar(36) NOT NULL,
    kind varchar(16) NOT NULL,
    owner varchar(255),
    last_updated timestamp without time zone,
    status json NOT NULL,
    artifacts json,
    history json,
    protocol_version varchar(16),
    metadata json
);
-- @grant desk_rw: none
-- @grant gate_rw: none
-- @grant vendor_rw: SELECT, INSERT, UPDATE
-- @grant eval_ro: SELECT

CREATE INDEX a2a_tasks_owner_last_updated ON vendor.a2a_tasks (owner, last_updated);

-- One row per message identifier that a vendor's endpoint received, per
-- owner. A resend after an unknown outcome carries the same message
-- identifier; counterparty finds this row and returns the task it opened
-- instead of opening a second one (ADR 0017, item 5c). task_id is filled when
-- the first send has opened its task.
CREATE TABLE vendor.a2a_message_ids (
    owner text NOT NULL,
    message_id text NOT NULL CHECK (message_id <> ''),
    task_id varchar(36),
    first_seen_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (owner, message_id)
);
-- @grant desk_rw: none
-- @grant gate_rw: none
-- @grant vendor_rw: SELECT, INSERT, UPDATE (task_id)
-- @grant eval_ro: SELECT
