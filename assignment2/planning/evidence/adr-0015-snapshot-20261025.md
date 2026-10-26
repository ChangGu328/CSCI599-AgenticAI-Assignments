# ADR 0015: Hybrid Retrieval (Vector plus SQLite FTS5 BM25, Reciprocal Rank Fusion)

- Captured at (UTC): 2026-10-25T21:51:48.942223+00:00
- Status: accepted by explicit owner decision ("A plus hybrid retrieval"). The
  parameters and selection rule below are agent design within that decision,
  fixed before any hybrid measurement.
- Relevant milestone: M2. Requirements RAG-03 and RAG-08; checks T-RAG-06,
  T-RAG-02, and T-DOC-03.
- Source: [hold and owner decision](../prompts/2026-10-25T215148Z-hold-then-a-plus-hybrid-retrieval.md).
- Amends: [ADR 0014](0014-t-rag-06-option-a-acceptance-protocol.md). ADR 0014's
  thresholds, scoring rule, label validation, freeze, and single-run rules
  stand. Its independent authoring step now happens only after this retriever
  is final. The author started under ADR 0014 was stopped before it wrote any
  output; see `../evidence/m2-stopped-author-run-20261025.json`.

## Context

Pure dense retrieval missed exact-term queries in development. The dry run's
"walrus operator" question did not reach PEP 572 at 1200/150, although the
phrase appears verbatim in its abstract. Keyword ranking is strong on exactly
those queries. Python's built-in SQLite ships FTS5 with `bm25()`, so no new
dependency is needed. RAG-08 forbids keyword search dressed as RAG, so the
vector path must stay a required, visible part of every retrieval.

## Decision

1. **Lexical index.**
   - The metadata database built by ingestion (`data/generated/peps.sqlite`)
     gains an FTS5 virtual table, `chunk_fts`. It has the columns `chunk_id`
     and `pep_number` (unindexed), then `title`, `section_path`, and `body`.
   - Tokenizer: `porter unicode61 remove_diacritics 2`.
   - The rows are exactly the indexed chunks, the same IDs and text that went
     to Chroma.
   - A free `ingest build-db` subcommand rebuilds the database from the
     verified corpus without re-embedding. It refuses to run if its chunk-ID
     digest differs from the vector index's.
2. **Lexical query.**
   - Lower-case alphanumeric terms of at least two characters, minus a short
     English stopword list, up to 32 terms.
   - Each term is double-quoted, so user text never reaches FTS5 query
     syntax. The terms are joined with `OR`.
   - Results are ranked by `bm25(chunk_fts)` with default column weights.
     The PEP filter applies here too.
3. **Fusion.** Weighted reciprocal rank fusion (Cormack, Clarke, and
   Buettcher, 2009):
   `fused(d) = w_v / (K + rank_v(d)) + w_l / (K + rank_l(d))`.
   - A list in which `d` is absent contributes 0.
   - Each method contributes its top `N` candidates.
   - The final top `k = 5` is ordered by the fused score. Ties are broken by
     vector rank, then chunk ID.
   - Defaults: `K = 60`, `w_v = 1.0`, `w_l = 1.0`, `N = 20`.
4. **Vector similarity stays required (RAG-08).**
   - Every retrieval embeds the query with the index's model and runs the
     Chroma cosine search. If that fails, retrieval fails; lexical results
     never stand alone.
   - Every returned chunk carries its cosine similarity to the query. For a
     candidate found only by BM25, the similarity is computed from its stored
     embedding.
   - The trace fields record each chunk's vector rank, lexical rank, and fused
     score.
   - A vector-only mode remains available, and the fallback uses it.
5. **Fallback.**
   - If FTS5 is missing, or the table, the database, or a lexical query fails,
     retrieval returns vector-only results.
   - `lexical_status` says why, and a plain-language `notice` is set.
   - Construction never requires the lexical index, so startup never depends
     on it.
6. **Development tuning (dev sets only; selection rule fixed now).**
   - Grid: chunking {1200/150, 1600/200}, using the indexes already built;
     `N` in {20, 50}; `w_l` in {0.5, 1.0}; `K = 60`.
   - Scored on `evaluation/m2/dev_retrieval_questions.json`, with its existing
     single-PEP labels unchanged.
   - Choose the highest unfiltered section hit@5, then document hit@5, then
     section MRR. Remaining ties go to the defaults (1600/200, `N = 20`,
     `w_l = 1.0`).
   - 1600/200 stays unless 1200/150 is higher by at least two questions
     (0.0588) on section hit@5 at its best setting. The reason is recorded
     either way.
   - The pure-vector results stay unchanged as evidence. Query embeddings are
     computed once per question, for under USD 0.001.
7. **Acceptance (ADR 0014, sequence amended).**
   - Finalize the retriever and commit.
   - Write the freeze record.
   - Start a new independent author in a fresh folder.
   - Validate its labels.
   - Commit the set.
   - Run once in hybrid mode, against the unchanged thresholds and the
     multi-PEP rule. In the same single run, pure-vector rates over the same
     questions are reported as information only. They are not a gate.
8. **Data Agent.** `chunk_fts` is readable through the read-only SQL tool,
   with FTS5 `MATCH` queries. Its shadow tables are internal. The tool's
   protections are unchanged.

## Alternatives

- **A Python BM25 library** (for example `rank-bm25`): a new dependency.
  Rejected.
- **Chroma's own full-text filters**: these filter documents but do not rank
  by BM25. Rejected.
- **Score-level fusion** (normalized cosine plus BM25): sensitive to score
  scales. RRF uses only ranks and has a standard, well-studied default
  (`K = 60`).
- **A larger embedding model**: costs about 6.5 times as much per build, and
  `.env.example` belongs to M3. Not chosen.

## Consequences and risks

- **Complexity:** about 250 lines of code, 150 lines of tests, and the
  documentation and drift-test rows. The metadata database grows by about the
  corpus text plus its FTS index, roughly 30 to 40 MB.
- **Cost:** no re-embedding. Tuning and acceptance query embeddings cost well
  under USD 0.01.
- **Grading:** hybrid retrieval is common in RAG. With the vector path
  required and each result's cosine similarity shown, RAG-08's "no embeddings,
  no vector similarity" trap does not apply. The RAG-08 requirement wording is
  made exact about fusion.
- **Risk:** the fresh set may still miss the thresholds. Then the owner
  decides again.
