# M2 Development Question Sets

Both files in this directory are **development sets** (ADR 0013). They exist
only to develop and smoke-test the M2 RAG pipeline.

**Reuse rule:** M9's final frozen RAGAS set and every held-out suite
(TEST_PLAN Section 11) must be authored independently. They must not reuse
these questions, labels, or reference answers.

| File | Used by | Notes |
| --- | --- | --- |
| `dev_retrieval_questions.json` | `python -m src.rag.retrieval_check` (T-RAG-06 tuning) | 34 unfiltered and 4 PEP-filtered questions with labeled target sections. It is byte-identical to the file the tuning runs on 2026-10-25 cited by SHA-256 `be3f9f59c10b77d97181b6ae0c07bffcc14fd01e6129f1999c1796fa7df1dd92`; those runs read it from a scratch path under its earlier name `retrieval_questions.json`. Each question lists only one target PEP, even where a sibling PEP also answers it. The tuning summary records that authoring flaw. The file is kept unchanged because evidence cites it. |
| `dev_ragas_dry_run.json` | `python -m src.eval.ragas_eval` (M2 dry run) | Five questions with reference answers, checked against the PEP text at the pinned commit. |

These files are frozen once evidence cites them. A change means a new file
with a new name.
