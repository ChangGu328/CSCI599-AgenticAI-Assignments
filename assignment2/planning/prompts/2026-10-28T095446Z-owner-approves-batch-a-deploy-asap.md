# Owner Instruction: Approve Batch A, Deploy as Soon as Possible, Skip Unimportant Checks

- Captured at (UTC): 2026-10-28T09:54:46.212020+00:00 (when this record was written; the
  message arrived just before).
- Source: the project owner, writing directly in this M8 session.
- Capture mode: the owner wrote one sentence in Chinese. This is the M8 session's
  faithful English translation; the original is not copied here.
- Relevant milestone: M8. Batch A (ADR 0083 decision 1), the deploy (Batch B), and the
  remaining checks.

## Instruction (translation)

"Approve Batch A, go live with the deployment as soon as possible, and unimportant
checks may be skipped where appropriate."

## How this session reads it (agent interpretation, not the owner's words)

1. Batch A (`./deploy.sh --setup-only --project csci599-agenticai-510708`, the listing
   approved at 05:45:32Z) is approved directly in this session; it runs now with a
   `--record` path.
2. The owner wants the deploy (Batch B: the Cloud Build build, then `gcloud run deploy`
   by digest, with the 05:45:32Z settings) to follow without waiting.
3. "Unimportant checks may be skipped": this session keeps every check that protects a
   rubric clause, secret safety, or the frozen build, and skips or shortens only checks
   that repeat one already passed. Each skipped or shortened check is listed in the
   evidence with its reason; none is reported as passed. This reading narrows ADR 0004's
   "never skip or weaken a check" for M8, by the owner's instruction.

## Effect

- Batch A runs immediately after this record is committed.
- Risks stated to the owner in the same reply.
