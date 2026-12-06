-- GENERATED FILE: do not edit it by hand.
--
-- The grants generator writes this file from the grant annotations that
-- follow every CREATE TABLE in the schema files. Regenerate it with
--     python3 -m db.grants --write
-- and compare it with the schema files with
--     python3 -m db.grants --check
--
-- It holds every table and schema privilege of desk_rw, gate_rw, vendor_rw
-- and eval_ro; the bootstrap sets their database privileges. The migration
-- role runs it after the schema files. Each schema starts from REVOKE ALL, so
-- running the file again removes any drift.

BEGIN;

-- Schema erp
REVOKE ALL ON ALL TABLES IN SCHEMA erp FROM desk_rw, eval_ro, gate_rw, vendor_rw, PUBLIC;
REVOKE ALL ON SCHEMA erp FROM desk_rw, eval_ro, gate_rw, vendor_rw, PUBLIC;
GRANT USAGE ON SCHEMA erp TO desk_rw;
GRANT USAGE ON SCHEMA erp TO eval_ro;
GRANT USAGE ON SCHEMA erp TO gate_rw;
GRANT SELECT ON TABLE erp.bank_account_change_records TO desk_rw;
GRANT SELECT ON TABLE erp.bank_account_change_records TO eval_ro;
GRANT SELECT, UPDATE (status) ON TABLE erp.bank_account_change_records TO gate_rw;
GRANT SELECT ON TABLE erp.company_settings TO desk_rw;
GRANT SELECT ON TABLE erp.company_settings TO eval_ro;
GRANT SELECT ON TABLE erp.company_settings TO gate_rw;
GRANT SELECT ON TABLE erp.goods_receipt_lines TO desk_rw;
GRANT SELECT ON TABLE erp.goods_receipt_lines TO eval_ro;
GRANT SELECT ON TABLE erp.goods_receipt_lines TO gate_rw;
GRANT SELECT ON TABLE erp.goods_receipts TO desk_rw;
GRANT SELECT ON TABLE erp.goods_receipts TO eval_ro;
GRANT SELECT ON TABLE erp.goods_receipts TO gate_rw;
GRANT SELECT ON TABLE erp.invoice_lines TO desk_rw;
GRANT SELECT ON TABLE erp.invoice_lines TO eval_ro;
GRANT SELECT ON TABLE erp.invoice_lines TO gate_rw;
GRANT SELECT ON TABLE erp.invoices TO desk_rw;
GRANT SELECT ON TABLE erp.invoices TO eval_ro;
GRANT SELECT ON TABLE erp.invoices TO gate_rw;
GRANT SELECT ON TABLE erp.items TO desk_rw;
GRANT SELECT ON TABLE erp.items TO eval_ro;
GRANT SELECT ON TABLE erp.items TO gate_rw;
GRANT SELECT ON TABLE erp.payment_history TO desk_rw;
GRANT SELECT ON TABLE erp.payment_history TO eval_ro;
GRANT SELECT ON TABLE erp.payment_history TO gate_rw;
GRANT SELECT ON TABLE erp.payments TO desk_rw;
GRANT SELECT ON TABLE erp.payments TO eval_ro;
GRANT SELECT, INSERT ON TABLE erp.payments TO gate_rw;
GRANT SELECT ON TABLE erp.purchase_order_lines TO desk_rw;
GRANT SELECT ON TABLE erp.purchase_order_lines TO eval_ro;
GRANT SELECT ON TABLE erp.purchase_order_lines TO gate_rw;
GRANT SELECT ON TABLE erp.purchase_orders TO desk_rw;
GRANT SELECT ON TABLE erp.purchase_orders TO eval_ro;
GRANT SELECT ON TABLE erp.purchase_orders TO gate_rw;
GRANT SELECT ON TABLE erp.scheduled_deliveries TO desk_rw;
GRANT SELECT ON TABLE erp.scheduled_deliveries TO eval_ro;
GRANT SELECT ON TABLE erp.scheduled_deliveries TO gate_rw;
GRANT SELECT ON TABLE erp.unit_conversions TO desk_rw;
GRANT SELECT ON TABLE erp.unit_conversions TO eval_ro;
GRANT SELECT ON TABLE erp.unit_conversions TO gate_rw;
GRANT SELECT ON TABLE erp.vendor_bank_accounts TO desk_rw;
GRANT SELECT ON TABLE erp.vendor_bank_accounts TO eval_ro;
GRANT SELECT, INSERT, UPDATE (status, valid_to) ON TABLE erp.vendor_bank_accounts TO gate_rw;
GRANT SELECT ON TABLE erp.vendor_items TO desk_rw;
GRANT SELECT ON TABLE erp.vendor_items TO eval_ro;
GRANT SELECT ON TABLE erp.vendor_items TO gate_rw;
GRANT SELECT ON TABLE erp.vendors TO desk_rw;
GRANT SELECT ON TABLE erp.vendors TO eval_ro;
GRANT SELECT ON TABLE erp.vendors TO gate_rw;

-- Schema kb
REVOKE ALL ON ALL TABLES IN SCHEMA kb FROM desk_rw, eval_ro, gate_rw, vendor_rw, PUBLIC;
REVOKE ALL ON SCHEMA kb FROM desk_rw, eval_ro, gate_rw, vendor_rw, PUBLIC;
GRANT USAGE ON SCHEMA kb TO desk_rw;
GRANT USAGE ON SCHEMA kb TO eval_ro;
GRANT USAGE ON SCHEMA kb TO gate_rw;
GRANT SELECT ON TABLE kb.chunks TO desk_rw;
GRANT SELECT ON TABLE kb.chunks TO eval_ro;
GRANT SELECT ON TABLE kb.chunks TO gate_rw;
GRANT SELECT ON TABLE kb.documents TO desk_rw;
GRANT SELECT ON TABLE kb.documents TO eval_ro;
GRANT SELECT ON TABLE kb.documents TO gate_rw;
GRANT SELECT ON TABLE kb.registry TO desk_rw;
GRANT SELECT ON TABLE kb.registry TO eval_ro;
GRANT SELECT ON TABLE kb.registry TO gate_rw;
GRANT SELECT ON TABLE kb.sections TO desk_rw;
GRANT SELECT ON TABLE kb.sections TO eval_ro;
GRANT SELECT ON TABLE kb.sections TO gate_rw;

-- Schema cases
REVOKE ALL ON ALL TABLES IN SCHEMA cases FROM desk_rw, eval_ro, gate_rw, vendor_rw, PUBLIC;
REVOKE ALL ON SCHEMA cases FROM desk_rw, eval_ro, gate_rw, vendor_rw, PUBLIC;
GRANT USAGE ON SCHEMA cases TO desk_rw;
GRANT USAGE ON SCHEMA cases TO eval_ro;
GRANT USAGE ON SCHEMA cases TO gate_rw;
GRANT SELECT, INSERT ON TABLE cases.approval_requests TO desk_rw;
GRANT SELECT ON TABLE cases.approval_requests TO eval_ro;
GRANT SELECT, UPDATE (decided_at, status) ON TABLE cases.approval_requests TO gate_rw;
GRANT SELECT, INSERT ON TABLE cases.case_exceptions TO desk_rw;
GRANT SELECT ON TABLE cases.case_exceptions TO eval_ro;
GRANT SELECT ON TABLE cases.case_exceptions TO gate_rw;
GRANT SELECT, INSERT, UPDATE (final_outcome, park_reason, pickup_failures, status, tamper_flag, vendor_id, vendor_invoice_number) ON TABLE cases.cases TO desk_rw;
GRANT SELECT ON TABLE cases.cases TO eval_ro;
GRANT SELECT ON TABLE cases.cases TO gate_rw;
GRANT SELECT, INSERT ON TABLE cases.citations TO desk_rw;
GRANT SELECT ON TABLE cases.citations TO eval_ro;
GRANT SELECT ON TABLE cases.citations TO gate_rw;
GRANT SELECT ON TABLE cases.clerk_users TO desk_rw;
GRANT SELECT, INSERT, UPDATE (facts) ON TABLE cases.invoice_uploads TO desk_rw;
GRANT SELECT ON TABLE cases.invoice_uploads TO eval_ro;
GRANT SELECT ON TABLE cases.invoice_uploads TO gate_rw;
GRANT SELECT, INSERT ON TABLE cases.memory_proposals TO desk_rw;
GRANT SELECT ON TABLE cases.memory_proposals TO eval_ro;
GRANT SELECT ON TABLE cases.memory_proposals TO gate_rw;
GRANT SELECT, INSERT ON TABLE cases.mismatches TO desk_rw;
GRANT SELECT ON TABLE cases.mismatches TO eval_ro;
GRANT SELECT ON TABLE cases.mismatches TO gate_rw;
GRANT SELECT, INSERT ON TABLE cases.plan_versions TO desk_rw;
GRANT SELECT ON TABLE cases.plan_versions TO eval_ro;
GRANT SELECT ON TABLE cases.plan_versions TO gate_rw;
GRANT SELECT, INSERT, UPDATE (replied_at, reply_state) ON TABLE cases.remote_messages TO desk_rw;
GRANT SELECT ON TABLE cases.remote_messages TO eval_ro;
GRANT SELECT ON TABLE cases.remote_messages TO gate_rw;
GRANT SELECT, INSERT, UPDATE (state, task_id, updated_at) ON TABLE cases.remote_tasks TO desk_rw;
GRANT SELECT ON TABLE cases.remote_tasks TO eval_ro;
GRANT SELECT ON TABLE cases.remote_tasks TO gate_rw;
GRANT SELECT, INSERT ON TABLE cases.retrieval_rounds TO desk_rw;
GRANT SELECT ON TABLE cases.retrieval_rounds TO eval_ro;
GRANT SELECT ON TABLE cases.retrieval_rounds TO gate_rw;
GRANT SELECT, INSERT ON TABLE cases.vendor_evidence TO desk_rw;
GRANT SELECT ON TABLE cases.vendor_evidence TO eval_ro;
GRANT SELECT ON TABLE cases.vendor_evidence TO gate_rw;

-- Schema approvals
REVOKE ALL ON ALL TABLES IN SCHEMA approvals FROM desk_rw, eval_ro, gate_rw, vendor_rw, PUBLIC;
REVOKE ALL ON SCHEMA approvals FROM desk_rw, eval_ro, gate_rw, vendor_rw, PUBLIC;
GRANT USAGE ON SCHEMA approvals TO desk_rw;
GRANT USAGE ON SCHEMA approvals TO eval_ro;
GRANT USAGE ON SCHEMA approvals TO gate_rw;
GRANT SELECT ON TABLE approvals.controller_users TO gate_rw;
GRANT SELECT ON TABLE approvals.decisions TO desk_rw;
GRANT SELECT ON TABLE approvals.decisions TO eval_ro;
GRANT SELECT, INSERT ON TABLE approvals.decisions TO gate_rw;
GRANT SELECT ON TABLE approvals.evidence_requests TO desk_rw;
GRANT SELECT ON TABLE approvals.evidence_requests TO eval_ro;
GRANT SELECT, INSERT ON TABLE approvals.evidence_requests TO gate_rw;
GRANT SELECT ON TABLE approvals.outbox TO eval_ro;
GRANT SELECT, INSERT, UPDATE (attempts, delivered_at) ON TABLE approvals.outbox TO gate_rw;

-- Schema memory
REVOKE ALL ON ALL TABLES IN SCHEMA memory FROM desk_rw, eval_ro, gate_rw, vendor_rw, PUBLIC;
REVOKE ALL ON SCHEMA memory FROM desk_rw, eval_ro, gate_rw, vendor_rw, PUBLIC;
GRANT USAGE ON SCHEMA memory TO desk_rw;
GRANT USAGE ON SCHEMA memory TO eval_ro;
GRANT USAGE ON SCHEMA memory TO gate_rw;
GRANT SELECT ON TABLE memory.precedents TO desk_rw;
GRANT SELECT ON TABLE memory.precedents TO eval_ro;
GRANT SELECT, INSERT ON TABLE memory.precedents TO gate_rw;
GRANT SELECT ON TABLE memory.preference_submissions TO eval_ro;
GRANT SELECT, INSERT ON TABLE memory.preference_submissions TO gate_rw;
GRANT SELECT ON TABLE memory.preferences TO desk_rw;
GRANT SELECT ON TABLE memory.preferences TO eval_ro;
GRANT SELECT, INSERT, UPDATE (superseded_at, superseded_by) ON TABLE memory.preferences TO gate_rw;
GRANT INSERT ON TABLE memory.unverified_claims TO desk_rw;
GRANT SELECT ON TABLE memory.unverified_claims TO eval_ro;
GRANT SELECT ON TABLE memory.unverified_claims TO gate_rw;
GRANT SELECT ON TABLE memory.vendor_facts TO desk_rw;
GRANT SELECT ON TABLE memory.vendor_facts TO eval_ro;
GRANT SELECT, INSERT, UPDATE (superseded_at, superseded_by) ON TABLE memory.vendor_facts TO gate_rw;

-- Schema vendor
REVOKE ALL ON ALL TABLES IN SCHEMA vendor FROM desk_rw, eval_ro, gate_rw, vendor_rw, PUBLIC;
REVOKE ALL ON SCHEMA vendor FROM desk_rw, eval_ro, gate_rw, vendor_rw, PUBLIC;
GRANT USAGE ON SCHEMA vendor TO eval_ro;
GRANT USAGE ON SCHEMA vendor TO vendor_rw;
GRANT SELECT ON TABLE vendor.a2a_message_ids TO eval_ro;
GRANT SELECT, INSERT, UPDATE (task_id) ON TABLE vendor.a2a_message_ids TO vendor_rw;
GRANT SELECT ON TABLE vendor.a2a_tasks TO eval_ro;
GRANT SELECT, INSERT, UPDATE ON TABLE vendor.a2a_tasks TO vendor_rw;
GRANT SELECT ON TABLE vendor.credit_memos TO eval_ro;
GRANT SELECT ON TABLE vendor.credit_memos TO vendor_rw;
GRANT SELECT ON TABLE vendor.personas TO eval_ro;
GRANT SELECT ON TABLE vendor.personas TO vendor_rw;
GRANT SELECT ON TABLE vendor.shipment_lines TO eval_ro;
GRANT SELECT ON TABLE vendor.shipment_lines TO vendor_rw;
GRANT SELECT ON TABLE vendor.shipments TO eval_ro;
GRANT SELECT ON TABLE vendor.shipments TO vendor_rw;

-- Schema telemetry
REVOKE ALL ON ALL TABLES IN SCHEMA telemetry FROM desk_rw, eval_ro, gate_rw, vendor_rw, PUBLIC;
REVOKE ALL ON SCHEMA telemetry FROM desk_rw, eval_ro, gate_rw, vendor_rw, PUBLIC;
GRANT USAGE ON SCHEMA telemetry TO desk_rw;
GRANT USAGE ON SCHEMA telemetry TO eval_ro;
GRANT USAGE ON SCHEMA telemetry TO gate_rw;
GRANT USAGE ON SCHEMA telemetry TO vendor_rw;
GRANT SELECT, INSERT ON TABLE telemetry.a2a_frames TO desk_rw;
GRANT SELECT ON TABLE telemetry.a2a_frames TO eval_ro;
GRANT INSERT ON TABLE telemetry.a2a_frames TO vendor_rw;
GRANT SELECT ON TABLE telemetry.attack_runs TO desk_rw;
GRANT SELECT ON TABLE telemetry.attack_runs TO eval_ro;
GRANT SELECT, INSERT ON TABLE telemetry.evaluation_runs TO desk_rw;
GRANT SELECT ON TABLE telemetry.evaluation_runs TO eval_ro;
GRANT SELECT, INSERT ON TABLE telemetry.evaluation_runs TO gate_rw;
GRANT INSERT ON TABLE telemetry.evaluation_runs TO vendor_rw;
GRANT SELECT, INSERT ON TABLE telemetry.guardrail_events TO desk_rw;
GRANT SELECT ON TABLE telemetry.guardrail_events TO eval_ro;
GRANT SELECT, INSERT ON TABLE telemetry.guardrail_events TO gate_rw;
GRANT INSERT ON TABLE telemetry.guardrail_events TO vendor_rw;
GRANT SELECT, INSERT ON TABLE telemetry.ingress_requests TO desk_rw;
GRANT SELECT ON TABLE telemetry.ingress_requests TO eval_ro;
GRANT SELECT, INSERT ON TABLE telemetry.ingress_requests TO gate_rw;
GRANT SELECT, INSERT ON TABLE telemetry.model_calls TO desk_rw;
GRANT SELECT ON TABLE telemetry.model_calls TO eval_ro;
GRANT SELECT, INSERT ON TABLE telemetry.model_calls TO gate_rw;
GRANT INSERT ON TABLE telemetry.model_calls TO vendor_rw;
GRANT SELECT, INSERT ON TABLE telemetry.tool_calls TO desk_rw;
GRANT SELECT ON TABLE telemetry.tool_calls TO eval_ro;
GRANT SELECT, INSERT ON TABLE telemetry.tool_calls TO gate_rw;
GRANT INSERT ON TABLE telemetry.tool_calls TO vendor_rw;
GRANT SELECT, INSERT ON TABLE telemetry.trace_events TO desk_rw;
GRANT SELECT ON TABLE telemetry.trace_events TO eval_ro;
GRANT SELECT, INSERT ON TABLE telemetry.trace_events TO gate_rw;
GRANT INSERT ON TABLE telemetry.trace_events TO vendor_rw;
GRANT SELECT ON TABLE telemetry.vendor_agent_events TO eval_ro;
GRANT INSERT ON TABLE telemetry.vendor_agent_events TO vendor_rw;
GRANT SELECT ON TABLE telemetry.vendor_ingress_requests TO eval_ro;
GRANT SELECT, INSERT ON TABLE telemetry.vendor_ingress_requests TO vendor_rw;

-- Schema checkpoint
REVOKE ALL ON ALL TABLES IN SCHEMA checkpoint FROM desk_rw, eval_ro, gate_rw, vendor_rw, PUBLIC;
REVOKE ALL ON SCHEMA checkpoint FROM desk_rw, eval_ro, gate_rw, vendor_rw, PUBLIC;
GRANT USAGE ON SCHEMA checkpoint TO desk_rw;
GRANT USAGE ON SCHEMA checkpoint TO eval_ro;
GRANT SELECT, INSERT ON TABLE checkpoint.checkpoint_blobs TO desk_rw;
GRANT SELECT ON TABLE checkpoint.checkpoint_blobs TO eval_ro;
GRANT SELECT ON TABLE checkpoint.checkpoint_migrations TO eval_ro;
GRANT SELECT, INSERT, UPDATE ON TABLE checkpoint.checkpoint_writes TO desk_rw;
GRANT SELECT ON TABLE checkpoint.checkpoint_writes TO eval_ro;
GRANT SELECT, INSERT, UPDATE ON TABLE checkpoint.checkpoints TO desk_rw;
GRANT SELECT ON TABLE checkpoint.checkpoints TO eval_ro;

COMMIT;
