# RAG Pipeline

This section describes the retrieval-augmented generation pipeline over Python
Enhancement Proposals (PEPs). It will be merged into `docs/architecture.md` in M10.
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
| Chunk size (characters, body only) | `1200` |
| Chunk overlap (characters) | `150` |
| Sections not embedded | `Copyright` |
| Chunk ID format | `pep-NNNN#sSS-cCC` |
| Embedding model | `text-embedding-3-small` |
| Vector store collection | `peps` |
| Distance | `cosine` |
| Top-k | `5` |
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
  -> retrieve top-k (retriever.py) -> augment + generate (chain.py, LCEL)
  -> citation post-check (citations.py)
the same parse -> metadata SQLite (src/data/metadata_db.py) -> read-only SQL tool
```

1. **Ingestion.** `python -m src.rag.ingest build` downloads the GitHub archive
   of `python/peps` at the pinned commit. It reads only the top-level
   `peps/pep-NNNN.rst` files, in memory, and checks every file against the
   SHA-256 digest in the tracked manifest `data/corpus/manifest.json`. If any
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
6. **Retrieval.**
   - The query is embedded with the index's own model. The retriever refuses
     to run if the configured model differs (RAG-09).
   - Chroma returns the top-k chunks by cosine distance. An optional metadata
     filter restricts results to named PEP numbers. `pep_numbers_in()` finds
     names such as "PEP 8" in text for callers that want the filter.
   - Results are plain data: rank, chunk ID, PEP number, title, section path,
     URL, text, distance, and embed/search timings in milliseconds.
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
- `corpus_info`.

The Data Agent's tool (`src/data/sql_tool.py`) runs one statement at a time.
Its protections:

- The database is opened with a `mode=ro` URI, then `PRAGMA query_only`.
- A sqlite3 authorizer allows only SELECT, column reads, functions, and
  recursive CTEs. Writes, DDL, ATTACH, PRAGMA (including `pragma_*()` table
  functions), transactions, VACUUM, ANALYZE, and `load_extension` are denied
  when the statement is prepared.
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
uv run --frozen python -m src.rag.verify_index            # index vs manifests (T-RAG-02, free)
```
