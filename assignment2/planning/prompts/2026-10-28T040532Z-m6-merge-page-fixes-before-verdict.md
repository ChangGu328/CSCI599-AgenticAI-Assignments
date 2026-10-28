# Coordinator: Merge a2/m6-ui-fixes at 416dca7 Now, Freeze Only After the Verdict

- Captured at (UTC): 2026-10-28T04:05:32Z
- Source: one message from the coordinating Claude Code session, received by this
  M6 session at about 04:05Z. The owner asked to push progress, so the coordinator
  pipelines the merge.
- Capture mode: the coordinator's English text, paraphrased below.
- Relevant milestone: M6.
- Authority: coordinator decision under the owner's standing delegation; the merge
  is the clean-room exception for that one branch (ADR 0041, owner 21:37:53Z).

## Instructions

1. Merge `a2/m6-ui-fixes` at `416dca74467c3cd16316c8a8e8680da7dd63344a` into
   `a2/m6-state-acceptance` with a merge commit. Then run the combined set: the full
   offline checks; the page regression power; the T-UI rechecks in the built-in
   browser over the labeled doubles, covering the reload restore, the progress
   lines, the 429, 503, and K8 messages, the memory statuses against this session's
   real backend shapes, and the Summary URL and pasted-text rendering. Report the
   merge SHA and the results.
2. Do not freeze yet. The coordinator's export check of 416dca7 and a focused
   adversarial review of f1816c4..416dca7 are running. If they find something,
   a2-m6-ui fixes it on its branch and this session merges again, with no history
   rewrite. Freeze only after the coordinator says the page-fix head is verified.
3. Coupling (E42, from the coordinator's M9a review): G3's `stored_sources()` drops
   `text`, which gives a2-m9's RAGAS runner empty contexts. a2-m9 is asked to capture
   the source texts inside `src/eval` without a production hook, so the freeze is not
   affected. Do not change `stored_sources` for this.
