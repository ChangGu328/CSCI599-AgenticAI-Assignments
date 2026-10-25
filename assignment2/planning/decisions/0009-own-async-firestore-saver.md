# ADR 0009: Own Async Firestore Checkpoint Saver

- Captured at (UTC): 2026-10-25T10:58:38.417195+00:00
- Status: accepted by explicit owner instruction.
- Relevant milestone: M1 (durable-state option), M6 (DEP-05, DEP-07, T-STATE-01).
- Source: [owner decision](../prompts/2026-10-25T105838Z-own-firestore-saver.md).
- Settles: [ADR 0008](0008-firestore-checkpointer-correction.md). Option B is chosen.

## Decision

1. Implement `src/state/firestore_saver.py`, a LangGraph checkpoint saver built
   only on Google's official `google-cloud-firestore` `AsyncClient`. Do not add
   `langgraph-checkpoint-firestore`.
2. The acceptance gate is the official `langgraph-checkpoint-conformance` suite.
   Every base capability must pass (put, put_writes, get_tuple, list,
   delete_thread). It runs against the local Firestore emulator through an
   assignment-local verification script, and the result is recorded as evidence.
3. The data layout must work on production Firestore without composite indexes:
   - one document per thread and namespace;
   - `checkpoints`, `writes`, and `blobs` subcollections under that document;
   - ordering only on single fields, and listing across threads by iterating the
     thread documents.

   The emulator does not enforce indexes, so the design avoids needing them
   rather than relying on the emulator.

## Consequences

- More new code than option A, verified by the same official suite.
- The emulator proves behavior, not production index or IAM configuration. M8
  repeats the durability check against the real database (T-LIVE-07).
- Document size is capped at 1 MiB. Serialized channel values are stored one per
  document, so a very long conversation could approach the cap. M6 must bound the
  stored history and test that bound.
