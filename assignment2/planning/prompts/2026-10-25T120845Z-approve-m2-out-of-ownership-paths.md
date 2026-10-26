# Owner Approval: Three M2 Paths Outside the Original Ownership

- Captured at (UTC): 2026-10-25T12:08:45.994913+00:00
- Source: project owner, in the coordinating Claude Code session. The
  coordinating session relayed the decision to this M2 session. This session
  did not see the original message.
- Capture mode: faithful English translation from Chinese, as relayed. The
  Chinese original is not copied into the repository.
- Relevant milestone: M2. Requirements RAG-05 (dry run only), RAG-06, and
  SEC-02; checks T-RAG-06 and T-FND-01.
- Authority: explicit owner decision.
- Working branch: `a2/m2-rag-pipeline`.
- Answers: the request in [ADR 0011](../decisions/0011-m2-scope-and-file-ownership.md),
  Section 4.

## Translated owner message

"Adopt the recommendation."

## The recommendation the owner adopted (as relayed by the coordinating session)

1. Approve the change to `scripts/workflow.py`. `inspect_scaffold` skips the
   Git-ignored generated directories `chroma_index/` and `data/generated/` at
   their exact assignment-root paths. Add a test in `tests/test_workflow.py`.
   The staged-index check and the Gitleaks scans still cover these paths.
2. Approve creating `src/eval/__init__.py` and `src/eval/ragas_eval.py`. This
   is the canonical RAGAS path, and M9 extends the same file.
3. Approve creating `evaluation/m2/` for two tracked input sets:
   - the T-RAG-06 paraphrased retrieval questions with labeled targets;
   - the five dry-run questions with reference answers.

   Condition: label both files clearly as development sets. M9's final frozen
   RAGAS set and every held-out suite must be authored independently and must
   not reuse these questions.

## Coordinator's boundary statement (not the owner's words)

M2's ownership now includes exactly those three paths. Nothing else changes.
These stay off limits:

- `README.md` and `AGENTS.md`;
- `pyproject.toml`, `uv.lock`, and `requirements.txt`;
- `security/`;
- `src/config.py` and `.env.example`;
- `src/llm/`.

M3 does not touch any of the three approved paths.

## Effect

- ADR 0013 records the ownership extension and its condition.
- This approval does not answer the separate T-RAG-06 question, sent at about
  12:05Z with options A, B, and C. That decision is still pending.
