# ADR 0011: M2 Scope and File Ownership While M3 Runs in Parallel

- Captured at (UTC): 2026-10-25T11:50:59.196080+00:00
- Status: accepted. The owner gave the parallel-start instruction. The file split
  comes from the coordinating session's delegated brief and follows the M0 plan,
  which says M2 and M3 do not overlap. Section 4 lists an open request to the
  owner.
- Relevant milestone: M2. Requirements RAG-01 to RAG-04, RAG-06 to RAG-09, and
  SEC-02.
- Source: [start M2 and M3](../prompts/2026-10-25T112825Z-start-m2-and-m3-in-parallel.md).
- Branch: `a2/m2-rag-pipeline` from `origin/main` at `9902b09`, no upstream.

## Context

The owner told M2 (RAG pipeline) and M3 (LLM router) to start on fresh branches
and run in parallel, with separate file ownership as planned (M0,
`MILESTONES.md`). M2 needs no router: generation takes an injected LangChain
chat model, and M4 wires in the router. The two branches must merge in either
order without conflicts.

## Decision

1. **Scope.** M2 delivers exactly the M2 definition in `MILESTONES.md`:
   - corpus fetch and manifest;
   - `src/rag/ingest.py`, chunking, `src/rag/retriever.py`, an LCEL chain, and
     the citation post-check;
   - the metadata SQLite builder and the read-only SQL tool;
   - an ADR fixing chunking values, `k`, and the corpus size threshold.
   Exit checks: T-RAG-01 to T-RAG-07, T-SEC-04, T-DOC-03, and a five-question
   RAGAS dry run that proves the evaluation path works. The dry run produces no
   final numbers; those are M9.
2. **M2 owns:**
   - `src/rag/**` and `src/data/**`;
   - `tests/app/test_rag_*.py` and `tests/app/test_data_*.py`;
   - `data/corpus/**`, a small tracked manifest;
   - `docs/sections/rag-pipeline.md`;
   - new files under `planning/`, using ADR numbers 0011 to 0019 and evidence
     files named `m2-*`;
   - the RAG, SEC-02, T-RAG, T-SEC-04, and T-DOC-03 rows of the requirements
     and test plan, if they need changes.
   `planning/STATUS.md` changes only through `workflow.py`.
3. **M2 does not edit:**
   - `README.md`, `AGENTS.md`;
   - `pyproject.toml`, `uv.lock`, `requirements.txt`;
   - `.env.example`, `src/config.py` (owned by M3 during the parallel phase);
   - `scripts/**`, `security/**`;
   - `src/llm/**` (owned by M3).
   M2 only imports `Settings`, `ASSIGNMENT_ROOT`, and
   `DEFAULT_OPENAI_EMBEDDING_MODEL` from `src/config.py`. RAG constants live in
   `src/rag/parameters.py`, so M2 adds no settings. Command-line entry points
   are `src` modules (`python -m src.rag.ingest`), so the existing mypy scope
   covers them without a `pyproject.toml` edit.
4. **Open request to the owner** (sent through the coordinating session at
   about 11:30Z; no answer yet when this was captured). M2 found three needs
   outside its ownership:
   - `scripts/workflow.py` reads every non-ignored file as ASCII text. A built
     binary index (`chroma_index/chroma.sqlite3`) or metadata database
     (`data/generated/peps.sqlite`) makes `workflow.py check` fail. This was
     verified on an archive copy with binary placeholders. The proposal is to
     skip those two Git-ignored generated directories, with a test.
   - `tests/app/test_dependency_guards.py` allows `import ragas` only under
     `src/eval/`. The RAGAS dry run therefore needs `src/eval/ragas_eval.py`,
     the canonical file that M9 extends.
   - The paraphrased retrieval questions (T-RAG-06) and the five dry-run
     questions need a tracked home such as `evaluation/m2/`.
   Until the owner answers, M2 does not touch those paths. A later record will
   capture the answer.
5. **Paid calls** are limited to:
   - the ingestion embeddings;
   - a retrieval smoke test;
   - the RAGAS dry run on five questions.
   Each run is estimated first. A run estimated above USD 1 stops for the
   owner.

## Alternatives

- One branch for M2 and M3 together: rejected by the owner's instruction and
  by ADR 0004 (no merged milestones).
- Adding RAG settings to `src/config.py` and `.env.example`: deferred. It would
  conflict with M3's edits to the same files. Fixed RAG parameters belong in
  code and in the T-DOC-03 documentation anyway, not in deployment settings.

## Consequences

- Whichever of M2 and M3 merges second syncs with main and regenerates
  `STATUS.md` with `workflow.py status`, never by hand.
- If the owner declines item 4, the RAGAS dry run and the working-copy
  `workflow.py check` with a built index need another plan. That would put an
  M2 exit check at risk, which matters for grading because ADR 0004 forbids
  dropping checks.
