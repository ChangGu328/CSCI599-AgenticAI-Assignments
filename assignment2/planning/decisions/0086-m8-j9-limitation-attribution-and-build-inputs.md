# ADR 0086: J9 as a Known Limitation, Attribution by Redeploy, and the Build's Generated Inputs

- Captured at (UTC): 2026-10-28T09:47:51.653255+00:00
- Status: decisions 1 and 2 are the coordinator's (relayed in the linked record);
  decision 3 is this session's, within the offline freeze work the coordinator released.
- Relevant milestone: M8. Checks T-LIVE-06, T-LIVE-07, T-SEC-02 (image), and the
  held-out freeze.
- Source: [coordinator messages](../prompts/2026-10-28T094751Z-m8-coordinator-freeze-go-and-decisions.md).
- Settles: [ADR 0084](0084-m8-fit-to-the-m7-container.md) decisions 3 and 4.

## Decision 1 (coordinator): J9 is a known limitation

The first chat turn on each fresh instance waits 1.4 to 2.2 s while the provider SDKs
import (M7's measurement in the image with one CPU); other requests on that instance
wait too. No `src/` change is made: the owner asked for speed, no rubric clause fails,
and a change now would enter the one-shot suite B build unreviewed. M9b measures the
stall on the deployed build, and the docs state it.

## Decision 2 (coordinator): durability by redeploy, no `src/` hook

T-LIVE-07 runs in two phases around `./deploy.sh --redeploy` (a new revision of the same
digest, so new instances), with `/health` `started_at` later than the first turn's end
as the new-process evidence (ADR 0084, decision 4).

## Decision 3: the build's generated index and metadata database

- This worktree had no generated files (they are not in Git). Rebuilding them would make
  paid embedding calls, so the files were copied from the owner's main checkout
  (`chroma_index/`, `data/generated/peps.sqlite`, `data/generated/index_manifest.json`).
  The copies are byte-identical to their sources: the manifest's SHA-256 starts
  `aa605f18526c36fb`, and `chroma.sqlite3` before compaction `6c349f511b71a7d2`.
- `src.rag.verify_index` passed all 15 checks on the copy against this branch's tracked
  `data/corpus/manifest-v2.json` (chunk count, sorted-ID and text digests, vector size,
  distance space, embedding model, metadata database, and FTS5 lexical index).
- `deploy/compact_sqlite.py` then compacted `chroma.sqlite3` from 39,383 pages with 7,002
  free to 31,785 pages with none (20 tables verified row for row, rowids included);
  `peps.sqlite` had no free pages. `verify_index` passed all 15 checks again, and opening
  the index added no free pages. The compacted file is what the freeze records and what
  the build uploads.

## Consequences

- The freeze's `run_inputs` names the compacted index; the index manifest's digest
  identifies the built index across copies.
- The first turn on a fresh instance carries the J9 stall in the cold-start and TTFT
  figures.
