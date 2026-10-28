# Coordinator Relay: Post-Freeze Follow-Ups (Review of 416dca7..1eec57f) and Findings 2 to 8

- Captured at (UTC): 2026-10-28T05:20:16.657763+00:00
- Source: one message from the coordinating session after its quick review of
  `416dca7..1eec57f` (no blocking or major issue; a2-m6 is freezing), and the review
  output it authorized for a read-only look (`review.json`, sha256 prefix
  `217e6f530f5124cc`, in the coordinator's review scratchpad, with its probes).
- Capture mode: paraphrase of the coordinator's English message and of the review's
  findings.
- Relevant milestone: M6 follow-up (after the freeze, before the M8 freeze), per the
  owner's quick-delivery decision cited in
  `planning/prompts/2026-10-28T045604Z-m6-quick-delivery-freeze-after-table-fix.md`.
- Authority: coordinator instruction.
- Working branch: `a2/m6-ui-fixes`, head `de3596c` (the freeze head) when captured.

## Added to the follow-up list (paraphrase of the review's findings)

1. Minor: without `--usage-limits`, the usage-limits harness test no longer detects a
   labeled double served by the harness, because a near-copy of the double passes the
   plain-app check. Tighten it (the reviewer suggests comparing with what the unwrapped
   app reports) and prove it with the reviewer's mutation script
   `probes/harness-null-lens/scripts/mutate2.py`.
2. Minor record fix: the freeze records call `802ff9b` the harness fix and say the
   freeze head holds none of findings 2 to 8; `802ff9b` is the page change that makes a
   null limit read "no limit", which is a finding-7 item. Write a superseding correction;
   keep the hashed records unchanged.
3. Nit: ADR 0049's description of the F7 tables (bounded, linear, rows padded) and of
   item F (only 0 reads as no limit) is stale; add a superseding note.

## Instruction (paraphrase)

Do findings 2 to 8 of the review of `f1816c4..416dca7` (recorded in
`planning/prompts/2026-10-28T042413Z-m6-review-f1816c4-416dca7-early-findings.md`) and
these three on top of `de3596c`, in new commits without rewriting history, and report
the follow-up head when done.

## Effect

- The follow-up batch: the three items above, then findings 2 to 8, each reproduced
  first, with a test that fails before its fix; the finding-7 null-limit item is already
  done in `802ff9b` and is dropped from the open list.
