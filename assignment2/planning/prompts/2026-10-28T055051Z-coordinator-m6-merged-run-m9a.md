# Coordinator Instruction: M6 Merged; Merge origin/main, Recheck, Then Run the Approved Paid Run

- Captured at (UTC): 2026-10-28T05:50:51.579571+00:00
- Source: the coordinating Claude Code session, as a cross-session message to this
  M9a session, written about 05:5xZ (the coordinator's time).
- Capture mode: paraphrase of the coordinator's English message, with quotes. The
  paid run itself was approved by the owner earlier (option A, cap USD 45; see
  2026-10-28T011814Z-m9a-budget-and-g35-approval.md); this message reports that its
  remaining precondition (the M6 merge) is met.
- Relevant milestone: M9 (part M9a). Checks T-EVAL-01, T-EVAL-05, T-ROUTE-04.

## Instruction (paraphrase)

M6 is on main: PR #31 merged at 05:49:21Z as
`02d9a38eb3ddf4fb9c38979cb49d8d2d898fd11f`, "with the app code identical to the
frozen faf028b".

1. Fetch, then merge `origin/main` into `a2/m9-evaluation` with a merge commit, no
   rebase.
2. On the merged code, recheck the `live_check.run_one` / `_turn_record` coupling, the
   E42 context capture (fail-closed on empty texts), that the excluded files are not
   imported by `heldout.py` or the production path, and the full offline checks.
3. If all pass, run the approved paid run: option A, 4 configurations, 2 judges, cap
   USD 45, frozen set v2. Check power first (on AC now; check again at the start), run
   the sleep checks, use the chosen mode, stop and report on any failure, and record
   the run unchanged.
4. Then fill in the results in `docs/evaluation.md` ("results only; the method is
   frozen"), run the exact-head check set, write the draft PR comment, and report the
   head, with the hybrid review depth.
- E43: `source_digests` uses the application-file set; a2-m10 implemented
  `is_application` in `scripts/package_source.py`; use the same definition once both
  are on main.

## Effect on the work

- Merge, recheck, and run in that order; any failure stops the sequence and is
  reported. `scripts/package_source.py` is not on main yet, so the E43 set stays as
  implemented in ADR 0067 until it is.
