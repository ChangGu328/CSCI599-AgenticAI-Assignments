# Hold, Then Owner Decision: Option A Plus Hybrid Retrieval

- Captured at (UTC): 2026-10-25T21:51:48.942223+00:00
- Source: two messages from the coordinating Claude Code session, received
  together. The first is the coordinator's own hold instruction. The second
  relays an owner decision. This session did not see the owner's original
  exchange.
- Capture mode: the hold is the coordinator's English instruction,
  paraphrased. The owner's choice is a faithful English translation of the
  selected option, which was written in Chinese and is not copied into the
  repository.
- Relevant milestone: M2. Requirements RAG-03, RAG-08, and SEC-02; checks
  T-RAG-06, T-RAG-02, and T-DOC-03.
- Authority: the hold is a coordinator instruction. The option choice is an
  explicit owner decision.
- Working branch: `a2/m2-rag-pipeline`.

## 1. Coordinator hold (paraphrase)

Hold the T-RAG-06 acceptance run. Do not write or run the fresh question set
yet, because the owner is being asked whether to add hybrid lexical+vector
ranking first. A set run before such a change would be spent on a stale
retriever. Preparatory steps for option A may continue. While waiting, scope a
hybrid design with no new dependency: SQLite FTS5 with `bm25()` in the
metadata database, reciprocal rank fusion with the Chroma vector results, and
vector similarity kept as a required component.

## 2. Owner decision (translated)

Option label: "A plus hybrid retrieval (recommended)".

Option text: "Keep option A and, before acceptance, add keyword retrieval:
BM25 scoring through the full-text index in Python's built-in SQLite, fused
with the vector results. No new dependency, and no M3 files touched. Vector
retrieval remains a required path, so the 'keyword search dressed as RAG'
deduction trap does not apply. Cost: some extra work and documentation.
Thresholds stay unchanged, and the acceptance questions are still written by
an independent subagent after the change is complete."

## 3. Execution conditions (relayed by the coordinating session)

- Record the decision first (this prompt plus an ADR in 0011-0019). The ADR
  states the fusion method, its parameters, and why vector similarity stays
  required (RAG-08).
- Build SQLite FTS5 with `bm25()` into the metadata database that ingestion
  already writes, and fuse it with the Chroma vector results by reciprocal
  rank fusion. If FTS5 is unavailable, fall back to vector-only with a
  visible notice. Never fail startup.
- Fusion may be tuned on the existing development sets only. The 800, 1200,
  and 1600 pure-vector results stay unchanged as evidence. Hybrid development
  results are recorded as new evidence.
- Then follow option A unchanged:
  - 1600/200 chunking, unless the hybrid development data clearly favors
    another size; record the reason either way;
  - the pre-registered multi-PEP scoring (ADR 0014);
  - unchanged thresholds;
  - freeze, then a fresh set written by an independent subagent after the
    retriever is final;
  - one run, with the result kept as is;
  - on failure, stop and report, with no tuning against the set.
- Update `docs/sections/rag-pipeline.md` and the T-DOC-03 drift test for the
  hybrid stage.
- The cost ceiling stays at USD 1 per run.

## 4. Fact recorded with this capture

An independent author subagent had already been started at about 21:45Z, under
ADR 0014, before these messages arrived. On receipt, at 21:51Z, this session
stopped it. It had written no question file; only its own helper folder
existed. That folder was renamed to a quarantine name in the session
scratchpad and was not read. No acceptance question exists or has been seen.
`../evidence/m2-stopped-author-run-20261025.json` records this. A new author
will start in a fresh folder once the retriever is final.

## Effect

ADR 0015 records the hybrid design and the amended acceptance sequence.
