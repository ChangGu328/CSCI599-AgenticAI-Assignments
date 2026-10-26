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

The acceptance set below was written by an independent subagent, not by the
implementing agent (ADR 0014 and ADR 0015). It is not a development set and
is never reused for M9 or for any held-out suite.

| File | Used by | Notes |
| --- | --- | --- |
| `acceptance_retrieval_questions.json` | `python -m src.rag.retrieval_check` (T-RAG-06 acceptance, run once) | 34 open and 4 PEP-filtered questions, with 178 labeled (PEP, section) targets covering every PEP able to answer each question. The author saw only the PEP texts and the corpus manifest. SHA-256 `25dab943e75474218738e433e7d2cca2588e6ef4894e3297f3c0bd829063e208`. |

These files are frozen once evidence cites them. A change means a new file
with a new name.
