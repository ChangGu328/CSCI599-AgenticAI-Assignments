-- Schema vendor: the vendor side, another organization's records.
--
-- One SQL file per schema (ADR 0041). The counterparty service reads these
-- records through vendor_rw; desk and gate hold no privilege here, so vendor
-- evidence reaches the desk only by asking the vendor. No foreign key points
-- into erp: agreement between the two sides is checked by the evaluation
-- consistency checker (T-EVAL-04), not by the database. The A2A task store
-- arrives with M7.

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
