# ADR 0042: Design of M2: World, Generator, Schema and Oracles

- Captured at (UTC): 2026-11-21T03:12:36Z
- Status: accepted. Agent decision under the owner's instruction to start M2
  and the owner's choice of a local Docker database for M2; the owner may
  change it.
- Milestone: M2.
- Source: [owner starts M2](../prompts/2026-11-20T221118Z-owner-starts-m2.md);
  [owner chooses Docker for the M2 database](../prompts/2026-11-20T223433Z-owner-chooses-docker-for-m2-database.md);
  plan Sections 5, 6 and 7; ADR 0005, ADR 0007, ADR 0008, ADR 0014, ADR 0017,
  ADR 0031; ADR 0041; test-plan checks T-RAG-12, T-SAFE-01, T-EVAL-04,
  T-EVAL-05, T-EVAL-17 and T-GATE-50.

## Context

M2 builds measurement before features (plan Section 7): the seeded
generator, the ledger schema as one SQL file per schema with a generated
grants file, the gold labels, the oracles with their tests, the corpus with
its registry, the invoice files, the vendor-side records, the development set
and the test-set specification draft (ADR 0041). The planning package fixes
the exit checks and leaves the layout, the formats, several schema questions
and the gold semantics open. Readers extracted what the package fixes for M2
and a fourth agent reconciled them; the readings are decided here.

## Decision

1. Layout. `db/` holds one SQL file per schema (erp, kb, cases, approvals,
   memory, vendor, telemetry), the administrator's `bootstrap.sql`, the
   generated `grants.sql` with its generator `grants.py`, the live comparator
   `catalog.py` and `apply.py`, which bootstraps, applies, grants and loads a
   world. `evals/` holds the generator (`world/`), the invoice renderer and
   extractor (`render/`), the oracles (`oracles/`) with their transcripts
   (`transcripts/`), the consistency checker and the M2 checks (`checks/`), and
   the generated, committed outputs: world packages (`worlds/`), task inputs
   (`tasks/`), task metadata (`meta/`), gold (`gold/`), sequences
   (`sequences/`) and the recorded demo constraints (`constraints/`). The
   system reads task inputs only; the harness reads metadata; only the oracles
   read gold (specification P03; T-EVAL-14).
2. One SQL file per schema for the whole project. A later milestone adds its
   tables to the file of each schema it touches, under a heading with its
   name, and regenerates the grants file; plan Section 5 and T-SAFE-01 stay
   literally true, and plan Section 11.3 holds in spirit. The checkpoint
   tables get the schema `checkpoint`, whose file arrives with LangGraph in
   M3.
3. Packages. Rendering uses reportlab 5.1.0, extraction pdfplumber 0.11.10,
   database access psycopg 3.3.9, from the world group of the lock file (ADR
   0031). Following the license check of M1 (pull request 70), a PDF that
   ships uses only the standard fonts, never embedded: the renderer prints
   Helvetica, Helvetica-Bold and Helvetica-Oblique and refuses the reportlab
   settings that would embed a font or change the bytes. The generator, gold,
   the oracles, the checker and the grants generator use the standard library
   only. A test that needs a package skips when it is missing;
   `A4_REQUIRE_WORLD_PACKAGES=1` and `A4_REQUIRE_DATABASE=1` turn that skip
   into a failure.
4. Determinism. Draws come from HMAC-SHA256 streams per entity path, keyed by
   a seed of up to 256 bits, never from the `random` module; identifiers are
   uuid5 per path; money in integer cents and quantities in integers; sorted
   JSON with fixed separators and one final newline; PDFs in reportlab's
   invariant mode, uncompressed, with fixed metadata. The two same-seed runs
   of T-EVAL-04 run in separate processes with different hash seeds, time
   zones and working directories.
5. Roles. `migrator` owns every object and runs the files, the grants and the
   world load; `desk_rw`, `gate_rw` and `vendor_rw` as plan Section 5 states;
   a fifth role `eval_ro` holds SELECT for the harness, the oracles' state
   export and the checks, on every table except the two user tables, whose
   password hashes only the signing-in service reads (ADR 0014); no service
   uses it. No service role holds any DDL right, `gate_rw` included. The
   bootstrap creates the roles without a password (trust authentication
   locally and in CI; elsewhere the owner sets passwords as secrets), revokes
   every database privilege from PUBLIC and grants CONNECT to the five roles
   and CREATE on the database to `migrator`.
6. Payments, history and invoices. Every row of `erp.payments` carries a
   controller's decision, a payee from the vendor master and a unique key per
   vendor invoice number; the table is empty at load. The world's paid history
   is in `erp.payment_history`, read-only for every service. `erp.invoices`
   holds posted invoices only, with a unique key on (vendor, vendor invoice
   number); an invoice under review is a case record, and how intake records
   it is M3's decision. `desk_rw` holds no write on bank-change records
   either.
7. Gate's reads. Among case records, gate's only write is the guarded update
   of an approval request (ADR 0005, gate row); gate also reads the case
   records that the approval packet shows.
8. Registry. `kb.registry` has exactly the five columns document_id,
   countersigned, effective_from, effective_to and superseded_by;
   effective_from is inclusive and effective_to exclusive; a document that is
   not countersigned never governs; supersession is judged on the invoice
   date (ADR 0041, P48). Typed references and their resolutions stay in the
   evaluation-side corpus manifest, never in a table that `desk_rw` reads.
9. Embeddings. `kb.chunks.embedding` is a `vector` column without a dimension,
   NULL in M2; the pinned embedder fills it at load time and adds its
   dimension check (M5). Byte identity therefore covers every generated file.
10. Oracles. Six oracles, one per strict-success field (decision, payable,
    exceptions, route, clauses, ledger rows), each a pure function of the
    gold file and a state snapshot; the ledger-rows oracle compares the
    bank-account changes a gate decision makes (specification 4.2, C11-c). An
    oracle fails when the case is missing or not finalized. The M2
    transcripts are synthetic, built from gold and labelled as test doubles;
    the T-EVAL-05 import scan admits standard-library modules only, minus
    network, database, process and dynamic-import modules, plus psycopg in the
    snapshot exporter alone.
11. Consistency checker. The checker of T-EVAL-04 and of the conformance
    checks of specification 12.3 is written from the specification, the
    contract and the schema files alone, by an agent that read no generator
    source, so that a generator defect cannot pass as gold (ADR 0008,
    Consequences).
12. World constants (specification 3.3): currency USD; approval threshold
    10,000.00 USD, a total at or above it going to an individual approval;
    price tolerance 0.5 percent of the line amount at the price in force,
    capped at 5.00 USD; duplicate resubmission window 60 days; one payment
    run every Thursday; invoice dates from 2025-12-01 to 2026-11-30.
13. Vendor records. Each vendor shipment records the vendor's invoice that
    billed it, which is how the vendor's agent names the purchase order of an
    invoice that prints none (specification C09-c).
14. Seeds. Each generator run whose output is committed or used for a
    recorded purpose writes a seed file under `planning/evidence/`, pinned by
    its own event (specification P25); generator tests use fixed seeds below
    2**32 and write none.

## Alternatives

- A PDF writer of our own: no package, but more code to own; reportlab is in
  the lock file and its invariant mode gives byte-identical files across time
  zones and hash seeds.
- CSV files loaded by psql: needs psql and typed parsing; JSON Lines keep
  integers, booleans and nulls typed and load through psycopg's COPY.
- Historical payments as rows of `erp.payments` with fabricated decisions:
  invents controller authority and breaks the audit that every payment has a
  controller's decision.
- Per-feature SQL files listed in a manifest: breaks "one SQL file per
  schema" of plan Section 5 and T-SAFE-01.
- No read-only role: the harness would read as the migration role, which can
  change everything, or as a service role, which writes.

## Consequences

- Grading risk: low. The money boundary is a grant enforced by the database
  and proven by probes that log in as each role (T-SAFE-01); gold is computed
  by construction and checked by an independent checker; the decisions above
  will be stated in the README map rows they touch (M12). A fifth role and a
  history table go beyond the plan's wording, and this record says why.
- Technical risk: the reportlab renderer relies on two private attributes to
  neutralize the time stamp, so a reportlab upgrade must re-run the
  determinism tests; byte identity is verified on macOS and must be verified
  in CI on Linux; the generator follows specification version 4 exactly, and
  a change of specification before agent code exists means regenerating the
  development set.
