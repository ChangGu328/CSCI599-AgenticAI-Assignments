# ADR 0063: M9a Plan Edits Applied, and the Named Freeze Exclusion for the RAGAS Files

- Captured at (UTC): 2026-10-28T01:16:08.208797+00:00
- Status: accepted. Items 1 and 2 apply proposals that the coordinator approved;
  item 3 replaces a proposal the coordinator declined. Neither is an owner decision.
- Relevant milestone: M9 (part M9a). Requirements RAG-05, ROUTE-04, ROUTE-07,
  SUB-07; checks T-EVAL-01, T-EVAL-05, T-ROUTE-04.
- Source: [coordinator answers on the M9a proposals](../prompts/2026-10-28T011433Z-coordinator-answers-on-m9a-proposals.md);
  [ADR 0060](0060-m9-split-into-m9a-and-m9b.md) proposals 1 to 4;
  [ADR 0061](0061-m9a-graph-path-ragas-protocol.md) "Proposed check amendments".

## 1. `planning/MILESTONES.md`: the M9a and M9b parts (ADR 0060 proposal 1)

- The M9 section now names part M9a (after the M6 freeze; T-EVAL-01, T-EVAL-05,
  and the evaluation-run part of T-ROUTE-04) and part M9b (after M8; T-EVAL-02 to
  T-EVAL-04 and T-ROUTE-04 over the live held-out runs). M9 completes only when
  both pass, and only after M8. The dependency table row says so.
- The exit-check line is unchanged, so the traceability test still schedules every
  M9 check in M9.
- `planning/milestones.json` is unchanged and consistent: one M9 entry that depends
  on M8, whose acceptance items already cover RAGAS, live latency, cost, and the
  provider comparison (ADR 0060 proposal 2).
- Snapshots: before `planning/evidence/m9a-milestones-before-split-20261028.md`
  (SHA-256 `b571fdca3351ce22d0998f52079bc768a65c17854b77aa887e2e3e0931db241e`);
  after `planning/evidence/m9a-milestones-after-split-20261028.md`
  (`c759398cd7b3f5e326e6e4377d9593139c0916f56c98887283ab0ba8a9ae8d3d`).

## 2. `planning/TEST_PLAN.md`: three tightened checks (ADR 0061 amendments)

Applied as written in ADR 0061:

- **T-EVAL-01**: four metrics over the whole frozen set, scored on answers and
  contexts produced by the deployed graph turn; `docs/evaluation.md` states the
  scored path, the generator routing, the judges, and the NaN and refusal counts.
- **T-EVAL-05**: the same frozen set through the graph with each routed provider
  forced and the routed configuration; one pricing source; at least one judge from
  a provider other than the answer's for every configuration; quality, latency, and
  cost per configuration and per call site.
- **T-ROUTE-04**: routed graph runs only (forced-provider runs excluded); a nonzero
  share per configured provider; per-rule counts published; every rule that never
  fired named and covered by a forced-signal offline test. Every rule in
  `src/llm/rules.py` has such a test in `tests/app/test_router_rules.py` today.

Snapshots: before `planning/evidence/m9a-test-plan-before-amendments-20261028.md`
(`f1e3ed974383be9de427fa078440eabf4fc3a4f2b8a8b03ebd3e3a374c17192f`); after
`planning/evidence/m9a-test-plan-after-amendments-20261028.md`
(`8fd4acc9d18f627d6ad30fe6d1df9350816929e6361a98b91fae560e000ee25e`).

## 3. Freeze scope: named M9 files, proven off the production path

ADR 0060 proposal 3 (exclude all of `src/eval/` from the held-out freeze) is
withdrawn: a2-m6's held-out evaluator lives in `src/eval/heldout.py` and
`src/eval/mcp_faults.py`, and the held-out protocol freezes the evaluator.

- The held-out freeze may exclude exactly these M9 files by name:
  `src/eval/ragas_eval.py`, `src/eval/frozen_set.py`,
  `src/eval/graph_samples.py`, `src/eval/judges.py`, `src/eval/report.py`, and
  `src/eval/render.py`. Any new M9 file joins the list only with the same proof.
- The proof is `tests/app/test_eval_import_boundary.py`. It reads the import graph
  statically, counting imports inside functions and enclosing packages, and fails
  if any named M9 file is reachable from `main.py`, imported by any module outside
  the list, or reachable from `src/eval/heldout.py` or `src/eval/mcp_faults.py`
  whenever those files exist in the tree.
- The shared package file `src/eval/__init__.py` is not on the list; it holds only
  a docstring.
- This session never edits `src/eval/heldout.py` or `src/eval/mcp_faults.py`, and
  a2-m6 does not edit the M9 files.

## Consequences

- The M9a report records the digests of exactly the named M9 files apart from all
  other sources (`M9_FILES` and `source_digests` in `src/eval/ragas_eval.py`), so
  a2-m6's held-out evaluator files and `src/eval/__init__.py` fall in the
  application group. A test keeps the runner's list equal to the import test's list,
  and fails if a new unlisted file appears in `src/eval/` other than the shared
  `__init__.py` and a2-m6's two files.
- Spend rule from the same message: any run that spends on the owner's Claude Code
  account now needs the same prior budget approval as provider spend.
