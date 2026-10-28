# Coordinator Instruction: Fix the Verified Review Findings (E1-E23, E42-E44) Before the Paid Run

- Captured at (UTC): 2026-10-28T04:05:15.876148+00:00
- Source: the coordinating Claude Code session, as a cross-session message to this
  M9a session, after its verified review of `a2/m9-evaluation` at 41c6ae6 (each
  finding checked by two verifiers and a critic). The full output is read-only in the
  coordinator's review scratchpad (`m9m10-review/review.json`, probes beside it).
- Capture mode: paraphrase of the coordinator's English message, with short quotes.
  It relays a coordinator decision on E43 (evidence linkage). No owner words are
  quoted.
- Relevant milestone: M9 (part M9a). Checks T-EVAL-01, T-EVAL-05; T-PKG-04 for E43.

## Instruction (paraphrase)

- This session owns E1-E23 and the critic items E42-E44. Check each against what
  ADR 0065 already fixed, fix the rest with regression tests, and record any
  disposition not fixed.
- **Critical, first: E42.** On the M6 freeze build the runner gives RAGAS empty
  contexts and still reports passed: a2-m6's audit fix (ADR 0044) stores sources
  without text (`stored_sources()` returns `text: ""`), finalize overwrites
  `sources` with that, and the trace carries no chunk text. On an M6 plus M9 merged
  tree a probe showed five empty contexts per judge, `passed: true`, and two failed
  tests (`test_sample_comes_from_the_graph_turn_state`; the comparison count 123 !=
  120 because of M6's GT-16 to GT-18). Fix inside `src/eval/` only (for example wrap
  the retriever, DocumentStore, and TavilyMCP given to `GraphDeps.from_settings`,
  record texts by chunk ID or URL, and join them with the final state's source
  metadata); add a fail-closed check that stops the run when a scorable sample has a
  source with empty text; read the comparison count from the author-inputs record
  instead of pinning 120. Test on a merge of `origin/main` once M6 has merged; until
  then, on a local merge of `a2/m6-state-acceptance` into a scratch branch: "I
  authorize that read for this purpose only; do not commit the merge."
- **Major:** E11 (parallel turns can together overrun the cap); E12/E1 (typed judge
  reservations, `spent <= cap` in `passed`); E13 (write records incrementally);
  E2/E21 (self-judging per sample).
- **Minor and nit:** E3-E10, E15, E16, E18-E20, E22, E23, E44 (check and record the
  corpus index used by the paid run).
- **E43, decided by the coordinator:** evaluation evidence is linked on the
  application set: `src/` minus `src/eval/`, `static/`, `main.py`, `uv.lock`,
  `requirements.txt`, and `data/corpus/`; deployment-only files (Dockerfile, ignore
  files, deploy.sh) are excluded. `ragas_eval.source_digests` must use the same
  definition as `scripts/package_source.py` (owned by a2-m10); align when both have
  merged, and implement the set exactly as written for now.
- The paid run still waits for the M6 merge. Report the head when E42 and the majors
  are done.

## Effect on the work

- Read the review output (read-only) and map every assigned finding to ADR 0065's
  fixes or to a new fix with a regression test; record dispositions in a new ADR.
- Fix E42 inside `src/eval/` and test it on a scratch merge with
  `a2/m6-state-acceptance` that is never committed.
- Change `source_digests` to the E43 application set.
