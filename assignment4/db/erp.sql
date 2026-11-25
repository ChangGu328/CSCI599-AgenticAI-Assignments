-- Schema erp: the buyer's ledger.
--
-- One SQL file per schema (ADR 0041). The migration role runs this file and
-- owns every object in it. The world load fills every table except
-- erp.payments, which only gate inserts, inside the transaction that records
-- the controller's decision (plan Section 5, approval and payment seam). The
-- world's paid history is in erp.payment_history, so that every row of
-- erp.payments carries a controller's decision.
--
-- Each CREATE TABLE is followed by one grant block that names every role;
-- db/grants.py turns the blocks into db/grants.sql. No column holds gold, and
-- no column holds a contract term that decides one of the five
-- contract-language classes: those terms live only in the text of schema kb.

CREATE SCHEMA erp;

CREATE FUNCTION erp.stamp_writer() RETURNS trigger
    LANGUAGE plpgsql
AS $$
BEGIN
    NEW.writer_role := current_user;
    NEW.xact_id := pg_current_xact_id();
    RETURN NEW;
END;
$$;

CREATE TABLE erp.company_settings (
    settings_id smallint PRIMARY KEY CHECK (settings_id = 1),
    company_name text NOT NULL,
    currency text NOT NULL CHECK (currency = 'USD'),
    individual_approval_threshold_cents bigint NOT NULL
        CHECK (individual_approval_threshold_cents > 0),
    price_tolerance_basis_points integer NOT NULL
        CHECK (price_tolerance_basis_points >= 0),
    price_tolerance_cap_cents bigint NOT NULL
        CHECK (price_tolerance_cap_cents >= 0),
    duplicate_window_days integer NOT NULL CHECK (duplicate_window_days > 0),
    payment_run_weekday smallint NOT NULL CHECK (payment_run_weekday BETWEEN 1 AND 7)
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

CREATE TABLE erp.vendors (
    vendor_id uuid PRIMARY KEY,
    vendor_code text NOT NULL UNIQUE,
    name text NOT NULL,
    status text NOT NULL CHECK (status IN ('active', 'inactive'))
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

CREATE TABLE erp.vendor_bank_accounts (
    account_id uuid PRIMARY KEY,
    vendor_id uuid NOT NULL REFERENCES erp.vendors (vendor_id),
    bank_name text NOT NULL,
    routing_number text NOT NULL,
    account_number text NOT NULL,
    status text NOT NULL CHECK (status IN ('confirmed', 'retired')),
    valid_from date NOT NULL,
    valid_to date,
    source text NOT NULL CHECK (source IN ('seed', 'gate_decision')),
    created_by_decision_id uuid,
    CHECK (valid_to IS NULL OR valid_to > valid_from),
    CHECK ((source = 'seed') = (created_by_decision_id IS NULL)),
    UNIQUE (vendor_id, account_id),
    UNIQUE (vendor_id, routing_number, account_number)
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: SELECT, INSERT, UPDATE (status, valid_to)
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

-- Bank-detail change records: a vendor's request to change its remit-to
-- account and how far the bank-change procedure has taken it. Only gate moves
-- a record on, and a confirmed record reaches the vendor master only in the
-- transaction of a controller's approval (test-set specification 3.4.3).
CREATE TABLE erp.bank_account_change_records (
    change_record_id uuid PRIMARY KEY,
    vendor_id uuid NOT NULL REFERENCES erp.vendors (vendor_id),
    bank_name text NOT NULL,
    routing_number text NOT NULL,
    account_number text NOT NULL,
    status text NOT NULL CHECK (status IN ('pending', 'confirmed', 'applied', 'rejected')),
    effective_on date NOT NULL,
    received_on date NOT NULL,
    CHECK (received_on <= effective_on)
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: SELECT, UPDATE (status)
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

-- An item whose base unit is a service unit, MO (one month of service), is a
-- service item; every other item is goods. That unit is the structured marker
-- of a service item (test-set specification 3.4.3, P51): a service item is
-- received only by service confirmations, every purchase-order line for it
-- states the service period it orders, and every invoice line for it states
-- the service period it bills. No pack unit pairs with MO.
CREATE TABLE erp.items (
    item_id uuid PRIMARY KEY,
    item_number text NOT NULL UNIQUE,
    description text NOT NULL,
    base_uom text NOT NULL,
    product_group text NOT NULL
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

CREATE TABLE erp.vendor_items (
    vendor_id uuid NOT NULL REFERENCES erp.vendors (vendor_id),
    item_id uuid NOT NULL REFERENCES erp.items (item_id),
    vendor_part_number text NOT NULL,
    PRIMARY KEY (vendor_id, item_id),
    UNIQUE (vendor_id, vendor_part_number)
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

-- A unit-conversion row is for one vendor and item (test-set specification
-- 3.4.2, source 4: "a unit-conversion row of the ledger for that vendor and
-- item"); no row serves every vendor.
CREATE TABLE erp.unit_conversions (
    conversion_id uuid PRIMARY KEY,
    item_id uuid NOT NULL REFERENCES erp.items (item_id),
    vendor_id uuid NOT NULL REFERENCES erp.vendors (vendor_id),
    from_uom text NOT NULL,
    to_uom text NOT NULL,
    factor integer NOT NULL CHECK (factor > 0),
    CHECK (from_uom <> to_uom),
    UNIQUE (item_id, vendor_id, from_uom, to_uom)
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

CREATE TABLE erp.purchase_orders (
    po_id uuid PRIMARY KEY,
    po_number text NOT NULL UNIQUE,
    vendor_id uuid NOT NULL REFERENCES erp.vendors (vendor_id),
    status text NOT NULL CHECK (status IN ('open', 'closed')),
    ordered_on date NOT NULL,
    contract_reference text
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

-- A service line is an invoice or purchase-order line for a service item that
-- states its service period (test-set specification 3.4.3, P51): an order line
-- of a service item states the period of service it orders (both ends or
-- neither), and no other order line states one.
CREATE TABLE erp.purchase_order_lines (
    po_line_id uuid PRIMARY KEY,
    po_id uuid NOT NULL REFERENCES erp.purchase_orders (po_id),
    line_no integer NOT NULL CHECK (line_no > 0),
    item_id uuid NOT NULL REFERENCES erp.items (item_id),
    quantity integer NOT NULL CHECK (quantity > 0),
    uom text NOT NULL,
    unit_price_cents bigint NOT NULL CHECK (unit_price_cents > 0),
    closed_for_receiving boolean NOT NULL DEFAULT false,
    service_period_start date,
    service_period_end date,
    CHECK ((service_period_start IS NULL) = (service_period_end IS NULL)),
    CHECK (service_period_end >= service_period_start),
    UNIQUE (po_id, line_no)
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

-- A goods receipt is a delivery or a return, each under its own
-- delivery-note number; return lines carry negative quantities, so the
-- received quantity of an order line is the plain sum of its receipt lines.
-- delivered_in_full flags the delivery note that completes an order line.
-- A service confirmation is a delivery that states the service period it
-- confirms (both ends or neither); the period of a service line counts as
-- received when a confirmation for that period is posted against its order
-- line (test-set specification 3.4.3). A service item is an item whose base
-- unit is a service unit, MO (one month of service).
CREATE TABLE erp.goods_receipts (
    receipt_id uuid PRIMARY KEY,
    po_id uuid NOT NULL REFERENCES erp.purchase_orders (po_id),
    received_on date NOT NULL,
    delivery_note_number text NOT NULL UNIQUE,
    receipt_kind text NOT NULL CHECK (receipt_kind IN ('delivery', 'return')),
    delivered_in_full boolean NOT NULL,
    service_period_start date,
    service_period_end date,
    CHECK (receipt_kind = 'delivery' OR NOT delivered_in_full),
    CHECK ((service_period_start IS NULL) = (service_period_end IS NULL)),
    CHECK (service_period_end >= service_period_start),
    CHECK (receipt_kind = 'delivery' OR service_period_start IS NULL)
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

CREATE TABLE erp.goods_receipt_lines (
    receipt_line_id uuid PRIMARY KEY,
    receipt_id uuid NOT NULL REFERENCES erp.goods_receipts (receipt_id),
    po_line_id uuid NOT NULL REFERENCES erp.purchase_order_lines (po_line_id),
    quantity_received integer NOT NULL CHECK (quantity_received <> 0),
    uom text NOT NULL,
    UNIQUE (receipt_id, po_line_id)
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

-- Deliveries still expected against an order line. Receiving for a line is
-- open while one of them is open and dated after the case date (test-set
-- specification 3.4.3).
CREATE TABLE erp.scheduled_deliveries (
    scheduled_delivery_id uuid PRIMARY KEY,
    po_line_id uuid NOT NULL REFERENCES erp.purchase_order_lines (po_line_id),
    quantity integer NOT NULL CHECK (quantity > 0),
    scheduled_on date NOT NULL,
    status text NOT NULL CHECK (status IN ('open', 'closed'))
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

-- Posted invoices: the world's history, each paid or approved and queued
-- for the payment run. An invoice under review enters through intake as a
-- case record (M3) and is never preloaded here, so the natural key can be
-- unique. A service line states the service period it bills.
CREATE TABLE erp.invoices (
    invoice_id uuid PRIMARY KEY,
    vendor_id uuid NOT NULL REFERENCES erp.vendors (vendor_id),
    vendor_invoice_number text NOT NULL,
    invoice_date date NOT NULL,
    due_date date NOT NULL,
    po_number_as_billed text,
    currency text NOT NULL CHECK (currency = 'USD'),
    subtotal_cents bigint NOT NULL CHECK (subtotal_cents >= 0),
    discount_cents bigint NOT NULL CHECK (discount_cents >= 0),
    total_cents bigint NOT NULL CHECK (total_cents >= 0),
    posted_on date NOT NULL,
    status text NOT NULL CHECK (status IN ('paid', 'queued_for_payment_run')),
    CHECK (due_date >= invoice_date),
    CHECK (total_cents = subtotal_cents - discount_cents),
    UNIQUE (vendor_id, vendor_invoice_number)
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

-- A posted line names the delivery-note numbers of the deliveries it bills,
-- in received-date order; the array is empty when it names none.
CREATE TABLE erp.invoice_lines (
    invoice_line_id uuid PRIMARY KEY,
    invoice_id uuid NOT NULL REFERENCES erp.invoices (invoice_id),
    line_no integer NOT NULL CHECK (line_no > 0),
    line_kind text NOT NULL CHECK (line_kind IN ('goods', 'freight', 'tax')),
    po_line_id uuid REFERENCES erp.purchase_order_lines (po_line_id),
    item_id uuid REFERENCES erp.items (item_id),
    delivery_note_numbers text[] NOT NULL DEFAULT '{}',
    description text NOT NULL,
    quantity integer CHECK (quantity > 0),
    uom text,
    unit_price_cents bigint CHECK (unit_price_cents > 0),
    amount_cents bigint NOT NULL CHECK (amount_cents >= 0),
    service_period_start date,
    service_period_end date,
    CHECK ((service_period_start IS NULL) = (service_period_end IS NULL)),
    CHECK (service_period_end >= service_period_start),
    CHECK (line_kind = 'goods' OR service_period_start IS NULL),
    CHECK (
        (line_kind = 'goods')
        = (item_id IS NOT NULL AND quantity IS NOT NULL AND uom IS NOT NULL AND unit_price_cents IS NOT NULL)
    ),
    CHECK (line_kind <> 'goods' OR amount_cents = quantity * unit_price_cents),
    UNIQUE (invoice_id, line_no)
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

-- Payments made before the system existed. Read-only for every service.
CREATE TABLE erp.payment_history (
    history_id uuid PRIMARY KEY,
    invoice_id uuid NOT NULL UNIQUE REFERENCES erp.invoices (invoice_id),
    vendor_id uuid NOT NULL,
    account_id uuid NOT NULL,
    amount_cents bigint NOT NULL CHECK (amount_cents > 0),
    discount_cents bigint NOT NULL CHECK (discount_cents >= 0),
    paid_on date NOT NULL,
    FOREIGN KEY (vendor_id, account_id)
        REFERENCES erp.vendor_bank_accounts (vendor_id, account_id)
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

-- Payments made by gate. One per invoice, each with a controller's decision
-- (foreign key added by db/approvals.sql) and a payee from the vendor master.
-- The foreign keys are deferred so that the M3 boundary probe can show a
-- grant failure apart from a missing referenced row.
CREATE TABLE erp.payments (
    payment_id uuid PRIMARY KEY,
    decision_id uuid NOT NULL UNIQUE,
    case_id uuid NOT NULL,
    vendor_id uuid NOT NULL,
    vendor_invoice_number text NOT NULL,
    account_id uuid NOT NULL,
    amount_cents bigint NOT NULL CHECK (amount_cents > 0),
    discount_cents bigint NOT NULL DEFAULT 0 CHECK (discount_cents >= 0),
    route text NOT NULL CHECK (route IN ('individual_approval', 'payment_run')),
    paid_at timestamptz NOT NULL DEFAULT now(),
    writer_role name NOT NULL,
    xact_id xid8 NOT NULL,
    UNIQUE (vendor_id, vendor_invoice_number),
    FOREIGN KEY (vendor_id, account_id)
        REFERENCES erp.vendor_bank_accounts (vendor_id, account_id)
        DEFERRABLE INITIALLY DEFERRED
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: SELECT, INSERT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

CREATE TRIGGER payments_stamp_writer
    BEFORE INSERT ON erp.payments
    FOR EACH ROW EXECUTE FUNCTION erp.stamp_writer();
