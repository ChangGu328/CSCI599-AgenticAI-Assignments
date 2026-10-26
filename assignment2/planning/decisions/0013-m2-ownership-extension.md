# ADR 0013: M2 Ownership Extension for the Workflow Skip, RAGAS Runner, and Dev Sets

- Captured at (UTC): 2026-10-25T12:08:45.994913+00:00
- Status: accepted by explicit owner decision ("Adopt the recommendation",
  translated from Chinese).
- Relevant milestone: M2 (and M9 for `src/eval/ragas_eval.py`).
- Source: [owner approval](../prompts/2026-10-25T120845Z-approve-m2-out-of-ownership-paths.md).
- Amends: [ADR 0011](0011-m2-scope-and-file-ownership.md), Sections 3 and 4.
  The rest of ADR 0011 stands.

## Context

ADR 0011 Section 4 listed three needs outside M2's original file ownership:

- a built index makes `workflow.py check` fail;
- the dependency guard allows RAGAS imports only under `src/eval/`;
- the question sets need a tracked home.

## Decision

M2 may edit exactly these additional paths:

1. **`scripts/workflow.py` and `tests/test_workflow.py`.**
   - The foundation scan skips the directories `chroma_index` and
     `data/generated`, matched only at their exact assignment-root paths.
     Same-named directories elsewhere are still scanned.
   - The Git-index inspection (`inspect_git_index`) still checks every
     tracked or staged file, including any file force-added from these paths.
     The Gitleaks scans still cover them.
   - A test proves all three properties.
2. **`src/eval/__init__.py` and `src/eval/ragas_eval.py`.** These hold the
   five-question RAGAS dry run. M9 extends the same canonical file. RAGAS stays
   importable only under `src/eval/`, as `tests/app/test_dependency_guards.py`
   requires.
3. **`evaluation/m2/`.** It holds the T-RAG-06 retrieval questions and the
   five dry-run questions with reference answers. Condition, from the owner:
   - both files are clearly labeled as development sets, by file name, by an
     in-file field, and in `evaluation/m2/README.md`;
   - M9's final frozen RAGAS set and every held-out suite are authored
     independently and never reuse these questions.

These stay off limits for M2:

- `README.md` and `AGENTS.md`;
- `pyproject.toml`, `uv.lock`, and `requirements.txt`;
- `security/`;
- `src/config.py` and `.env.example`;
- `src/llm/`.

## Alternatives

- **Build the index outside the default paths, for example under
  `.artifacts/`.** Rejected: it diverges from `CHROMA_PERSIST_DIR=chroma_index`,
  which later milestones and the container depend on.
- **Run RAGAS from a test file.** Rejected: ordinary tests must never call paid
  providers, and the guard's purpose is to keep RAGAS out of service code.

## Consequences

- `workflow.py check` passes in a working copy that holds a built index. The
  skip is narrow, and the test pins it.
- M9 inherits `src/eval/ragas_eval.py`, and M9's frozen question set must be
  new.
- The development question files must stay byte-identical once results cite
  them by SHA-256. A later change means a new file.
