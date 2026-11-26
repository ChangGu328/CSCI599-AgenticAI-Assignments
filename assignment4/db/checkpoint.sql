-- Schema checkpoint: the checkpoints of the desk's case graph (M3; ADR 0042,
-- item 2; ADR 0054, item 3).
--
-- One SQL file per schema (ADR 0041). The migration role runs this file and
-- owns every object in the schema. The tables are those of the LangGraph
-- PostgreSQL checkpointer (the package langgraph-checkpoint-postgres, at the
-- version of uv.lock). This file does not copy their DDL: right after it, the
-- migrate step of db/apply.py runs the library's own PostgresSaver.setup() as
-- migrator with search_path set to checkpoint, so the library creates its
-- tables and indexes here and records its migrations in
-- checkpoint.checkpoint_migrations. The step then requires that the tables in
-- the schema are exactly the ones declared below, so a library upgrade that
-- adds a table stops the migration until this file declares it.
--
-- Each table is declared by an @external line with its grant block; external
-- tables take table-level privileges only (db/grants.py).
--
-- desk_rw holds the row rights that the checkpointer uses while a graph
-- runs, and nothing more: put() inserts blobs (ON CONFLICT DO NOTHING) and
-- upserts the checkpoint row (ON CONFLICT DO UPDATE, hence UPDATE);
-- put_writes() upserts or inserts the pending writes (hence UPDATE);
-- get_tuple() and list() read all three tables. desk_rw holds no DELETE:
-- delete_thread() and prune() are never called, so a case's checkpoints stay
-- for the audit of its history. It reads nothing in checkpoint_migrations,
-- which only setup() reads, and it holds no CREATE on the schema, so it
-- cannot run setup() itself. gate_rw and vendor_rw hold nothing here
-- (T-HITL-12); eval_ro reads every table.
--
-- The desk connects to these tables with search_path set to checkpoint,
-- because the library names its tables without a schema.

CREATE SCHEMA checkpoint;

-- @external checkpoint.checkpoint_migrations
-- @grant desk_rw: none
-- @grant gate_rw: none
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

-- @external checkpoint.checkpoints
-- @grant desk_rw: SELECT, INSERT, UPDATE
-- @grant gate_rw: none
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

-- @external checkpoint.checkpoint_blobs
-- @grant desk_rw: SELECT, INSERT
-- @grant gate_rw: none
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

-- @external checkpoint.checkpoint_writes
-- @grant desk_rw: SELECT, INSERT, UPDATE
-- @grant gate_rw: none
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT
