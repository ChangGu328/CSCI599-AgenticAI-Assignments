# ADR 0014: Final Chunking 1600/200 and the T-RAG-06 Acceptance Protocol

- Captured at (UTC): 2026-10-25T21:40:14.486725+00:00
- Status: accepted by explicit owner decision (option A). The protocol details
  below implement the relayed execution conditions.
- Relevant milestone: M2. Checks T-RAG-06, T-RAG-02, T-RAG-07, and T-DOC-03.
- Source: [owner decision](../prompts/2026-10-25T214014Z-t-rag-06-option-a.md).
- Supersedes: [ADR 0012](0012-pep-corpus-pin-license-gate-and-tuning-protocol.md)
  Section 5, for the final chunk values only. The ADR 0012 thresholds, corpus
  pin, license gate, and size threshold stand.

## Context

Under the ADR 0012 protocol, no chunking candidate met the thresholds that had
been fixed before measuring. Each development question listed one target PEP,
even where a sibling PEP also answers it, and that undercounted hits. The
owner chose to keep both thresholds, adopt the best measured chunking, and
re-test once with a new, independently written question set.

## Decision

1. **Final values.**
   - Chunk size 1,600 characters of body, overlap 200, section-aware as
     before.
   - `k = 5`, embedding model `text-embedding-3-small`, cosine distance.
   - These replace the 1,200 / 150 starting point in `src/rag/parameters.py`,
     `docs/sections/rag-pipeline.md` (T-DOC-03), and the tracked manifest.
2. **Manifest versioning.**
   - `data/corpus/manifest.json` stays byte-identical, because ADR 0012's
     event cites it by SHA-256. It records the same source files with the
     pin-time 1,200 / 150 chunk plan.
   - The current manifest is `data/corpus/manifest-v2.json`: same files, same
     license classes, and the 1,600 / 200 chunk plan. It names the file it
     supersedes.
   - `python -m src.rag.corpus pin` refuses to overwrite an existing
     manifest, so a later change needs a new versioned file.
   - `data/corpus/README.md` explains both files.
3. **Thresholds (unchanged from ADR 0012).** Over the unfiltered questions at
   k = 5:
   - section hit rate at least 0.80;
   - document hit rate at least 0.90;
   - every PEP-filtered question returns only chunks from its filtered PEPs.
4. **Pre-registered multi-PEP scoring rule** (fixed before the new set exists;
   it is the existing `src/rag/retrieval_check.py` `score()` rule).
   - Each question lists one or more acceptable targets `(pep, section)`.
   - **Document hit:** at least one of the top 5 chunks comes from any
     acceptable PEP.
   - **Section hit:** at least one of the top 5 chunks comes from an
     acceptable PEP, and its section path contains that same target's section
     text, case-insensitive. An empty section text accepts any section of that
     PEP.
   - The rates are computed over the unfiltered questions. Section MRR is
     reported but not gated.
5. **Independent authoring.**
   - A separate subagent writes the new set. It sees only:
     - a task description at the level of the handout;
     - the corpus manifest;
     - the 711 admitted PEP texts at the pinned commit.
     It sees no code, no earlier question set, and no score. It is told to
     label every admitted PEP that can answer each question, and to report
     every file path it read.
   - Limitation: isolation rests on instruction. The subagent runs on the same
     machine and could technically read the repository. Its file-read report
     is checked and kept with the set.
   - The set has 34 unfiltered and 4 PEP-filtered questions, the same shape as
     the development set. It is stored as
     `evaluation/m2/acceptance_retrieval_questions.json`, labeled
     `set_type: m2-acceptance`, and never reused for M9 or held-out suites.
6. **Label validation before the run.** Every `(pep, section)` label must
   match at least one chunk of the final index, a mechanical check that
   retrieves nothing. An invalid label goes back to the same author for
   correction. This session never edits questions or labels.
7. **Freeze and run once.**
   - The code, parameters, question set, and index state are committed.
   - A freeze record lists:
     - the commit;
     - SHA-256 of every `src/**/*.py` file;
     - the question set;
     - the tracked and generated manifests;
     - the index chunk-ID digest.
   - Then `src.rag.retrieval_check` runs once through the workflow recorder.
     The result is recorded unchanged, pass or fail.
8. **On failure:** stop and report to the owner, with no tuning against the
   exposed set. On success, T-RAG-06 passes on this set at this commit.

## Alternatives

- **B: hybrid lexical+vector ranking or a larger embedding model first.** Not
  chosen. It would help exact-term queries such as the dry run's "walrus
  operator" miss, so it stays a candidate if A fails.
- **C: lower the thresholds.** Rejected.
- **Relabel the development set.** Rejected: post-hoc relabeling of an
  exposed set.

## Consequences

- The development tuning results (800/100, 1200/150, 1600/200) stay as
  evidence, unchanged.
- The index is rebuilt at 1,600 / 200 for about USD 0.07. T-RAG-02 and
  T-RAG-07 re-run on the final state.
- Risk: the new set may still fail the thresholds, because dense retrieval
  misses some exact-term queries. Then the owner decides again, with B as the
  likely next step.
