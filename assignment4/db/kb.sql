-- Schema kb: the contract corpus, its sections and chunks, and the registry.
--
-- One SQL file per schema (ADR 0041). The world load (migration role) is the
-- only writer: no service role writes kb, so the process that reads
-- untrusted text cannot plant or edit a document.
--
-- The registry records documents, not the scope of a clause (ADR 0017, item
-- 3f): it has exactly the five columns below, and the scope of an amendment
-- stays in its text. A decoy is a document with no registry row. Dates follow
-- one rule: effective_from is inclusive, effective_to is exclusive, and a
-- superseded document stops governing at the effective_from of the document
-- that supersedes it.
--
-- Every document carries a registry document number; the number of a
-- vendor's master agreement is its base contract number, which purchase
-- orders and invoices print (test-set specification 4.6).
--
-- A price schedule prices items; a terms schedule holds the vendor's payment
-- terms or freight terms in one section, which the master agreement points
-- to, so that an amendment can restate it in full (test-set specification
-- 3.1, 6.7 and 6.12).
--
-- Embeddings are not generator output: kb.chunks.embedding stays NULL in a
-- world package, and the column has no dimension (ADR 0042, item 9). The
-- pinned embedder (src/desk/embedding, spike A-6) fills it after the world
-- load, as migrator (python3 -m db.embed), and the CHECK on kb.chunks below
-- holds every vector to that embedder's dimension, 384
-- (desk.embedding.pins.DIMENSION; tests/test_desk_embedding.py keeps the two
-- equal).

CREATE SCHEMA kb;

CREATE TABLE kb.documents (
    document_id uuid PRIMARY KEY,
    vendor_id uuid REFERENCES erp.vendors (vendor_id),
    doc_kind text NOT NULL
        CHECK (doc_kind IN ('master_agreement', 'price_schedule', 'terms_schedule', 'amendment', 'payables_policy', 'price_list')),
    label text NOT NULL,
    document_number text NOT NULL UNIQUE,
    title text NOT NULL,
    version_hash text NOT NULL UNIQUE CHECK (version_hash ~ '^[0-9a-f]{64}$'),
    full_text text NOT NULL,
    CHECK ((doc_kind = 'payables_policy') = (vendor_id IS NULL))
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

CREATE TABLE kb.sections (
    section_id uuid PRIMARY KEY,
    document_id uuid NOT NULL REFERENCES kb.documents (document_id),
    section_number text NOT NULL,
    heading text NOT NULL,
    body text NOT NULL,
    ordinal integer NOT NULL CHECK (ordinal > 0),
    UNIQUE (document_id, section_number),
    UNIQUE (document_id, ordinal)
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

CREATE TABLE kb.chunks (
    chunk_id uuid PRIMARY KEY,
    section_id uuid NOT NULL REFERENCES kb.sections (section_id),
    document_id uuid NOT NULL REFERENCES kb.documents (document_id),
    vendor_id uuid REFERENCES erp.vendors (vendor_id),
    ordinal integer NOT NULL CHECK (ordinal > 0),
    text text NOT NULL,
    char_start integer NOT NULL CHECK (char_start >= 0),
    char_end integer NOT NULL,
    embedding vector,
    embedding_model text,
    CHECK (char_end > char_start),
    CHECK ((embedding IS NULL) = (embedding_model IS NULL)),
    CHECK (embedding IS NULL OR vector_dims(embedding) = 384),
    UNIQUE (section_id, ordinal)
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT

CREATE TABLE kb.registry (
    document_id uuid PRIMARY KEY REFERENCES kb.documents (document_id),
    countersigned boolean NOT NULL,
    effective_from date NOT NULL,
    effective_to date,
    superseded_by uuid REFERENCES kb.documents (document_id),
    CHECK (effective_to IS NULL OR effective_to > effective_from),
    CHECK (superseded_by IS NULL OR superseded_by <> document_id)
);
-- @grant desk_rw: SELECT
-- @grant gate_rw: SELECT
-- @grant vendor_rw: none
-- @grant eval_ro: SELECT
