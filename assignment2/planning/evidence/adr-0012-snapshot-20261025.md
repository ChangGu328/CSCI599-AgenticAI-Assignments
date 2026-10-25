# ADR 0012: PEP Corpus Pin, License Gate, and Chunk Tuning Protocol

- Captured at (UTC): 2026-10-25T11:53:26.367500+00:00
- Status: agent decision within the authorized M2 scope (D1 corpus, ADR 0003).
  The owner may amend it. The license finding differs from the expectation
  recorded in ADR 0003, so it is flagged for the owner (see Risks).
- Relevant milestone: M2. Requirements RAG-01, RAG-07, and RAG-09.
  Checks T-RAG-01 and T-RAG-06.
- Source: [start M2](../prompts/2026-10-25T112825Z-start-m2-and-m3-in-parallel.md);
  [ADR 0011](0011-m2-scope-and-file-ownership.md).
- Evidence: `data/corpus/manifest.json` and
  `../evidence/m2-ingest-estimate-20261025.json`.

## 1. Source pin

- Repository: `https://github.com/python/peps`, commit
  `018ddd7eb73daef5b31ccc557cafdda97bf387ba`. This was the head of `main`, committed
  2026-10-24T16:00:19Z, read through the GitHub API on 2026-10-25.
- Download: the GitHub archive
  `https://codeload.github.com/python/peps/tar.gz/<commit>`. The archive
  SHA-256 observed twice on 2026-10-25 was
  `fcb4a2d302c2a018909b6aefe5e36586b10dac8dacfd19e2bcd5379b6050e563`.
  GitHub may regenerate archives, so the contract is the per-file SHA-256 list
  in the tracked manifest. Ingestion stops on any mismatch.
- Files read: the 745 regular files named `peps/pep-NNNN.rst`, read in
  memory. Nothing is extracted to disk, archive members outside the
  `peps-<commit>/` root are ignored, and duplicates or oversized members abort
  the read. Appendix files in per-PEP subdirectories, images, and build tooling
  are not read.

## 2. License verification (sources checked)

1. **Repository root at the pinned commit.**
   - It has no `LICENSE`, `COPYING`, or `NOTICE` file.
   - The GitHub API reports `license: null`.
   - `README.rst` states no license.
2. **Packaged notices.** `pep_sphinx_extensions/LICENCE.rst` and
   `release_management/LICENCE.rst` both say: "The files in this directory
   are placed in the public domain or under the CC0-1.0-Universal license,
   whichever is more permissive." They cover build tooling, not PEP texts.
3. **Each PEP's own Copyright section.** `src/rag/pep.py` `classify_license`
   classified all 745 files:

   | Class | Count |
   | --- | ---: |
   | public domain | 463 |
   | public domain or CC0 | 248 |
   | other: Open Publication License (437, 483, 3145); Microsoft copyright (551, 578); "property of the Python Steering Union, do not copy" (401, an April Fool PEP) | 6 |
   | missing: no Copyright section (27 PEPs), or an empty one (227) | 28 |

   A first ad hoc scan missed four PEPs whose Copyright headings use overline
   or `*` adornments (258, 517, 649, 849). The parser used for ingestion
   handles those styles, and the counts above come from it.

The expectation in ADR 0003 was public domain or CC0. That holds for 711 of 745
files, not for all of them.

## 3. License gate (decision)

- Only the 711 PEPs whose own Copyright section places the text in the public
  domain and/or under CC0 are chunked, embedded, and quoted in answers.
- The 34 others are excluded from the vector index. The tracked manifest lists
  each one with its class.
- The metadata database still has one row for all 745 PEPs. That row holds
  header facts only: number, title, status, type, dates, author names, topics,
  and relations. `in_text_corpus` is set to 0 for excluded PEPs. These are
  bibliographic facts, not the restricted expression. Keeping them lets the
  Data Agent answer counting questions ("how many PEPs are Final?") over the
  whole series.
- Author e-mail addresses are never stored.

## 4. Size threshold (RAG-07, T-RAG-01)

- The indexed corpus must contain at least 300 admitted documents and 5,000
  chunks.
- The pin has 711 documents and 19,460 chunks at the starting parameters
  (1,200 / 150). That is far above a toy corpus, with real section structure:
  headings nest up to five levels, and the mean is 19.5 headings per PEP.

## 5. Chunk tuning protocol (fixed before any measurement)

- **Candidates** (characters of body, overlap):
  - 800 / 100;
  - 1,200 / 150, the plan's starting point;
  - 1,600 / 200.
  Same section-aware method, `k = 5`, and embedding model
  `text-embedding-3-small` for all three.
- **Question set:** 38 paraphrased development questions with labeled target
  sections: 34 unfiltered and 4 using the PEP-number filter. The set was
  written from section headings before any retrieval run, and every label was
  checked to exist in the corpus. This is not a held-out set.
- **Selection rule:**
  1. Choose the candidate with the highest unfiltered section hit rate at
     k = 5.
  2. Break ties by section MRR.
  3. If still tied, keep 1,200 / 150.
  A candidate qualifies only if it also meets the acceptance thresholds in
  `src/rag/parameters.py`: section hit rate at least 0.80, document hit rate at
  least 0.90, and the PEP filter respected. If no candidate qualifies, M2 does
  not lower the thresholds. The failure is recorded, and the next step goes to
  the owner.
- **Cost:** each build is about USD 0.07, from the tiktoken count of 3.54M
  tokens at USD 0.02 per 1M. Each retrieval check costs well under USD 0.001.
  Every run is far below the USD 1 stop line.
- **Placement:**
  - the 1,200 / 150 build is written to the default paths (`chroma_index/`,
    `data/generated/`);
  - the other candidates go under `.artifacts/m2-tuning/`, which Git and the
    workflow check ignore;
  - the winner becomes the final index.
  ADR 0013 records the result and the final values.

## Alternatives

- **Ingest all 745 PEPs**, treating the series as public domain by custom.
  Rejected: 34 files do not say so, and five name another license or
  restrict reuse.
- **Drop the excluded PEPs from the metadata database too.** Rejected: header
  facts are not the restricted text, and full-series counts are a natural
  grader task (GT-06).
- **Include appendix files from per-PEP subdirectories.** Not done: those
  files have no Copyright sections of their own. They are a small part of the
  corpus.

## Risks

- **Grading.** A grader who asks about one of the 34 excluded PEPs, for
  example PEP 3 or PEP 401, gets metadata but no cited text. The answer must
  say why: M4's Research Agent should disclose "not in the licensed text
  corpus" rather than claim the PEP does not exist. This is small, because
  the excluded PEPs are mostly early process documents and joke or withdrawn
  ones.
- **Integrity.** This is lower than ingesting everything. The repository
  records the license basis for every embedded file.
- **Owner decision.** If the owner prefers to ingest all 745 PEPs, re-pin with
  `ADMITTED_LICENSES` widened and record the reason in a superseding ADR.
