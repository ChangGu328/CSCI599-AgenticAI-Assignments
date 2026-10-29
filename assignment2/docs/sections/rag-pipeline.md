# RAG Pipeline

Working notes from M2, superseded by `docs/architecture.md` Section 7, into which they
were merged in M10. The deployed answer path is that document's Section 7.3: answers
are written by the agents through the router, and `build_rag_chain` (steps 7 and 8
below) is used by tests only.

This section describes the retrieval-augmented generation pipeline over Python
Enhancement Proposals (PEPs).
`tests/app/test_rag_docs.py` (T-DOC-03) compares every value in the table below
with the code, so the two cannot drift apart silently.

## Configuration values

| Setting | Value |
| --- | --- |
| Corpus | `Python Enhancement Proposals (PEPs)` |
| Source repository | `https://github.com/python/peps` |
| Pinned commit | `018ddd7eb73daef5b31ccc557cafdda97bf387ba` |
| Files read | `peps/pep-NNNN.rst` |
| Admitted license classes | `cc0, public-domain, public-domain-or-cc0` |
| Chunk size (characters, body only) | `1600` |
| Chunk overlap (characters) | `200` |
| Sections not embedded | `Copyright` |
| Chunk ID format | `pep-NNNN#sSS-cCC` |
| Embedding model | `text-embedding-3-small` |
| Vector store collection | `peps` |
| Distance | `cosine` |
| Top-k | `5` |
| Retrieval mode | `hybrid` |
| Fusion method | `weighted reciprocal rank fusion` |
| Candidates per method (N) | `20` |
| RRF constant (K) | `60` |
| Vector weight | `1.0` |
| Lexical weight | `1.0` |
| Lexical index | `SQLite FTS5 chunk_fts, bm25()` |
| FTS5 tokenizer | `porter unicode61 remove_diacritics 2` |
| Minimum admitted documents | `300` |
| Minimum chunks | `5000` |
| Minimum section hit rate at k | `0.8` |
| Minimum document hit rate at k | `0.9` |
| SQL row cap | `200` |
| SQL time limit (seconds) | `3.0` |

## Stages

```text
fetch + verify (corpus.py) -> parse + license gate (pep.py) -> chunk (chunking.py)
  -> embed (embeddings.py) -> store (store.py, embedded Chroma)
  -> retrieve top-k: vector search, required (retriever.py)
       + BM25 over SQLite FTS5 (lexical.py), fused by RRF
  -> augment + generate (chain.py, LCEL)
  -> citation post-check (citations.py)
the same parse -> metadata SQLite + FTS5 chunk index (src/data/metadata_db.py)
  -> read-only SQL tool, and the lexical half of hybrid retrieval
```

1. **Ingestion.** `python -m src.rag.ingest build` downloads the GitHub archive
   of `python/peps` at the pinned commit. It reads only the top-level
   `peps/pep-NNNN.rst` files, in memory, and checks every file against the
   SHA-256 digest in the tracked manifest `data/corpus/manifest-v2.json`. If any
   file differs, ingestion stops. RFC 822 header fields (PEP, Title, Author,
   Status, Type, Created, Topic, Python-Version, Requires, Replaces,
   Superseded-By, and others) become metadata. Author e-mail addresses are
   dropped.
2. **License gate.** Each PEP's own Copyright section is classified. Only
   texts placed in the public domain and/or under CC0 are chunked and embedded.
   The manifest lists every excluded PEP and its class.
3. **Chunking (section-aware).**
   - The body is split at reStructuredText headings: an underline, or an
     overline and underline, of one repeated punctuation character. The
     nesting level follows the order in which adornment styles first appear.
   - RST comments and content-free directives (`.. contents::`) are dropped.
   - Inside each section, LangChain's `RecursiveCharacterTextSplitter` cuts
     the text at paragraph, line, word, then character boundaries, with the
     size and overlap above. A chunk never crosses a section boundary.
   - Each embedded chunk starts with a context prefix, `PEP <n>: <title>`,
     then `Section: <heading path>`. The size limit applies to the body, not
     the prefix.
   - The boilerplate Copyright section is not embedded.
4. **Chunk IDs.** `pep-NNNN#sSS-cCC`. `SS` is the section's position in
   document order (00 is the text before the first heading), and `CC` is the
   1-based piece number inside that section, for example `pep-0008#s04-c02`
   (PEP 8, "Code Lay-out > Indentation", second piece). IDs depend only on the
   source text and the size parameters, so a rebuild from the pinned commit
   reproduces them (T-RAG-07). Editing one section never renumbers the chunks
   of other sections.
5. **Embedding and storage.**
   - Chunks are embedded with OpenAI `text-embedding-3-small`, called through
     the official SDK so billed tokens are recorded.
   - They are stored in an embedded Chroma `PersistentClient` collection with
     cosine distance, anonymized telemetry off, and no Chroma embedding
     function.
   - The collection metadata records the embedding model, vector size, corpus
     commit, chunk parameters, and the chunk-ID digest.
   - The index directory (`CHROMA_PERSIST_DIR`, default `chroma_index/`) is
     generated, ignored by Git, and swapped in only after a complete build.
6. **Retrieval (hybrid; ADR 0015).**
   - **Vector path (required).** Every query is embedded with the index's own
     model. The retriever refuses to run if the configured model differs
     (RAG-09). Chroma returns the top N chunks by cosine distance. If this
     path fails, retrieval fails. Keyword results never stand alone, so this
     is never keyword search dressed as RAG (RAG-08).
   - **Lexical path.** The same query, reduced to quoted literal terms with
     stopwords removed, is matched against the FTS5 table `chunk_fts` and
     ranked by `bm25()`. The table holds exactly the indexed chunks.
   - **Fusion.** Weighted reciprocal rank fusion,
     `score = w_v / (K + vector_rank) + w_l / (K + lexical_rank)`, over both
     top-N lists. Ties are broken by vector rank, then chunk ID. The top k are
     returned.
   - **What each result carries:** its cosine similarity to the query
     (computed from the stored embedding when only BM25 found it), plus its
     vector rank, lexical rank, and fused score. The trace can show why it was
     chosen.
   - **Fallback.** If the lexical index is missing, was built for a
     different vector index, or fails, results are vector-only, and
     `notice` and `lexical_status` say so. Startup never depends on it.
   - **PEP filter.** An optional metadata filter restricts both paths to
     named PEP numbers. `pep_numbers_in()` finds names such as "PEP 8" in
     text for callers that want the filter.
   - **Result shape.** Results are plain data: rank, chunk ID, PEP number,
     title, section path, URL, text, distance, the ranks above, mode, and
     timings in milliseconds (embed, vector search, lexical search, fusion,
     total).
7. **Augmentation (LCEL).** `build_rag_chain(retriever, model)` composes
   `RunnablePassthrough.assign(retrieval=...) | augment | prompt | model |
   StrOutputParser | post-check`. Sources are rendered as
   `<source id="S1" chunk_id="pep-0008#s04-c02" pep="8" section="...">...</source>`.
   The system prompt requires:
   - a marker such as `[S1]` on every factual sentence;
   - only markers that exist;
   - the exact reply "The retrieved PEP sources do not answer this question."
     when the sources lack the answer;
   - treating source text as untrusted data.
8. **Generation.** The chat model is injected; the router supplies it from M4
   on. This module sets no sampling parameters, so Anthropic never receives
   `temperature`, `top_p`, or `top_k` from it. `build_prompt_chain()` stops
   after augmentation, for callers that stream tokens from their own routed
   model.
9. **Citation post-check.**
   - Every `[S#]` marker group is resolved against the retrieved chunks.
   - A valid marker becomes a citation with chunk ID, PEP, section, and URL.
   - An invalid marker (outside `S1..Sk`) is removed and returned in
     `invalid_markers` for the trace.
   - Groups such as `[S1, S3]` are normalized to `[S1][S3]`.
   - An answer with no valid marker is flagged `uncited`, unless it is the
     not-in-sources reply.
   - `CitationStreamFilter` applies the same rules to a token stream. It holds
     back a partial marker such as `[S1, S` until it completes.

## Why 1,600 / 200

Three section-aware candidates were measured on a development question set
before any value was fixed (ADR 0012): 800/100, 1,200/150 (the plan's starting
point), and 1,600/200. Larger chunks retrieved better on both measures. At
k = 5, the section hit rates were 0.65, 0.71, and 0.76, and the document hit
rates were 0.76, 0.79, and 0.82. The owner adopted 1,600/200 (ADR 0014).
Acceptance against the unchanged thresholds (section at least 0.80, document
at least 0.90) uses a new, independently written question set that accepts
every PEP able to answer a question. ADR 0014 records that protocol and
`planning/evidence/` holds the results.

## Why hybrid, with N = 20 and equal weights

Dense retrieval missed exact-term questions in development: "walrus operator"
at 1,200/150, and PEP 517's "mandatory hooks" at 1,600/200. The owner
therefore added BM25 keyword ranking before acceptance (ADR 0015). The fusion
grid was fixed in advance: N in {20, 50}, lexical weight in {0.5, 1.0},
K = 60, and both chunk sizes.

The pre-registered rule picked 1,600/200 with N = 20 and equal weights, which
are the defaults. At 1,600/200 on the 34 development questions:

| Mode | Section hit@5 | Document hit@5 | MRR |
| --- | ---: | ---: | ---: |
| Vector-only | 0.76 | 0.82 | 0.49 |
| Hybrid | 0.71 | 0.82 | 0.52 |

On the five dry-run questions, hybrid hit all five reference sections and
vector-only hit four. N = 50 was worse at both sizes. The development labels
name one PEP per question, so differences of one or two questions are within
that set's known bias. `planning/evidence/m2-hybrid-selection-20261025.json`
has the full grid.

## Metadata database and SQL tool

The same ingestion run writes `data/generated/peps.sqlite` (generated, ignored
by Git). It contains these tables:

- `peps`: one row for every PEP file at the commit, including PEPs excluded
  from the text corpus. Header facts are not license-restricted text.
  `in_text_corpus` marks the PEPs whose text is in the index.
- `pep_authors`: names only.
- `pep_topics`, `pep_python_versions`, and `pep_relations` (`requires`,
  `replaces`, `superseded_by`).
- `sections` and `chunks`, so SQL results and citations share chunk IDs.
- `chunk_fts`: the FTS5 full-text index of the same chunks (title, section
  path, body). The Data Agent may query it with `MATCH`, and hybrid
  retrieval reads it for BM25 ranking.
- `corpus_info`: build facts, including the chunk-ID digest that ties
  `chunk_fts` to the vector index.

The Data Agent's tool (`src/data/sql_tool.py`) runs one statement at a time.
Its protections:

- The database is opened with a `mode=ro` URI, then `PRAGMA query_only`.
- A sqlite3 authorizer allows only SELECT, column reads, functions, and
  recursive CTEs. Writes, DDL, ATTACH, PRAGMA (including `pragma_*()` table
  functions), transactions, VACUUM, ANALYZE, and `load_extension` are denied
  when the statement is prepared. The one allowed pragma is the read form of
  `data_version`, a read-only counter that FTS5 queries internally.
- A progress handler stops a query at the time limit.
- SQLite limits cap statement length and the size of any single value.
- At most the row cap is returned; a notice says when more rows matched.

Any SELECT over the schema is allowed. The tool is limited to reading; it is
not narrowed to fixed queries. `describe_schema()` returns the table
definitions and column notes.

## Commands

Run these from `assignment2/`. Paid steps are marked.

```sh
uv run --frozen python -m src.rag.corpus pin              # write the tracked manifest (free)
uv run --frozen python -m src.rag.corpus verify --refresh # re-fetch and compare (T-RAG-07, free)
uv run --frozen python -m src.rag.ingest estimate         # token and cost estimate (free)
uv run --frozen python -m src.rag.ingest build            # embeddings (paid, refuses above USD 1)
uv run --frozen python -m src.rag.ingest build-db         # metadata DB + FTS5 index only (free)
uv run --frozen python -m src.rag.verify_index            # index vs manifests (T-RAG-02, free)
```
