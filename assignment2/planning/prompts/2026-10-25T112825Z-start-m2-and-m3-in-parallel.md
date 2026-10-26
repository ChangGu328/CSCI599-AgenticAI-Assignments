# Start M2 and M3 in Parallel

- Captured at (UTC): 2026-10-25T11:28:25.512321+00:00
- Instruction given at (UTC): 2026-10-25T11:25Z, as stated by the coordinating
  session. This session did not observe the original message.
- Source: project owner, in the coordinating Claude Code session. The
  coordinating session relayed it verbatim in this M2 session's task brief.
- Capture mode: exact English quotation as relayed.
- Relevant milestones: M2 (this session) and M3 (a separate session).
- Requirement IDs (M2): RAG-01 to RAG-04, RAG-06 to RAG-09, SEC-02.
- Authority: explicit owner instruction.
- Working branch: `a2/m2-rag-pipeline`, created with `--no-track` from
  `origin/main` at `9902b09564f0fcd71e2edbd1ce76d5ab8d0c5d67`.

## Instruction

"Start M2 (RAG pipeline) and M3 (LLM router) on fresh branches, running them in
parallel with separate file ownership as planned."

## Delegated brief (coordinating agent, not the owner's words)

The coordinating session gave this session a brief. The owner did not write
it; this summary is a paraphrase of it.

- Scope: implement M2 exactly as defined in `MILESTONES.md`, including every
  exit check (T-RAG-01 to T-RAG-07, T-SEC-04, T-DOC-03) and a five-question
  RAGAS dry run.
- File ownership while M3 runs in parallel:
  - M2 may create or edit `src/rag/**`, `src/data/**`,
    `tests/app/test_rag_*.py`, `tests/app/test_data_*.py`, a small tracked
    manifest under `data/corpus/`, `docs/sections/rag-pipeline.md`, new
    planning files (ADR numbers 0011 to 0019 only), and the RAG, SEC-02, T-RAG,
    T-SEC-04, and T-DOC-03 rows of the requirements and test plan if needed.
    `planning/STATUS.md` changes only through the workflow utility.
  - M2 must not edit `README.md`, `AGENTS.md`, `pyproject.toml`, `uv.lock`,
    `requirements.txt`, `.env.example`, `src/config.py`, `scripts/**`,
    `security/**`, or `src/llm/**` (owned by M3). Anything needed outside this
    ownership, such as a new dependency, goes to the owner first.
- Paid calls authorized, all bounded: the ingestion embeddings, a retrieval
  smoke test, and a RAGAS dry run on five questions. Estimate embedding tokens
  first. If any single run would cost more than USD 1, stop and ask the owner.
- Credentials are read only through `Settings` with the main checkout's
  `assignment2/.env`. Key values are never printed, copied, or persisted.
- Push, pull request, and merge need a separate owner approval after the work
  is committed.

## Effect

- ADR 0011 records the M2 scope and the file-ownership split.
- The PR #25 outcome is recorded first, in
  `../evidence/m2-start-pr25-merge-outcome-20261025.json`, as the merge rule
  requires.
- M2 is marked in progress before any implementation.
