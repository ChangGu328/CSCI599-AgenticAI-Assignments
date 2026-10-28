# ADR 0060: Split M9 into M9a (RAGAS and Provider Quality, after the M6 Freeze) and M9b (Live Measurements, after M8)

- Captured at (UTC): 2026-10-28T00:16:01.600942+00:00
- Status: accepted by explicit owner decision (question 2 of the rubric-audit
  questions, "Start both M9a and M10 preparation"). The split boundaries and the
  proposed plan edits below are agent design within that decision. The plan edits
  are proposals only and wait for the coordinator's OK.
- Relevant milestone: M9. Requirements RAG-05, ROUTE-04, ROUTE-07, SUB-07,
  SUB-11; checks T-EVAL-01 to T-EVAL-05 and T-ROUTE-04.
- Source: [owner decisions after the rubric audit](../prompts/2026-10-27T234548Z-rubric-audit-decisions.md);
  [start M9a](../prompts/2026-10-28T001601Z-start-m9a.md).
- Inputs: coordinator audit items G7 and G85 (RAGAS needs no live URL, yet the
  linear plan starts M9 after M8).

## Context

`planning/milestones.json` makes M9 depend on M8, and the plan starts a milestone
only after its dependencies pass. M9 holds two kinds of work:

- RAGAS (T-EVAL-01) and the per-provider quality comparison (T-EVAL-05) need the
  local index, the provider keys, and a frozen build. They do not need a deployed
  URL.
- Latency, TTFT, cold start (T-EVAL-02, T-EVAL-03), and the cost per query of the
  deployed service (T-EVAL-04) are measured on the live Cloud Run URL.

RAGAS results are the only unmet full-credit clause of the RAG criterion (20
points). Leaving all of M9 behind M8 risks submitting without them.

## Decision

1. **M9a** starts now on `a2/m9-evaluation`, in parallel with M6. Its scope:
   - an independently authored, frozen RAGAS question set with reference answers
     (`evaluation/m9/`);
   - a runner in `src/eval/` that scores answers and contexts produced by the
     graph turn the deployed API runs, not a separate chain;
   - one scored RAGAS run and one per-provider quality comparison, run locally on
     the frozen M6 build after M6 merges and the owner approves the budget;
   - the RAGAS and provider-quality sections of `docs/evaluation.md`, with the
     latency and cost sections marked "pending M9b".
   M9a depends on the M6 freeze, not on M7 or M8.
2. **M9b** keeps the live measurements after M8: per-query latency by retrieval,
   LLM, and total; TTFT; cold versus warm; cost per query on the deployed URL; and
   the cost analysis that follows the instructor's method.
3. **M9 completes only when both parts pass.** The milestone keeps one ID. Its
   completion still needs M8 complete, as `planning/milestones.json` requires;
   recording M9 `in_progress` now is allowed by the ledger and changes no
   definition.
4. **ADR numbers.** M9 uses 0060 to 0069. Concurrent ranges: a2-m6 0040 to 0047,
   a2-m6-ui 0048 to 0049, a2-m7 0050 to 0059, M10 preparation 0070 to 0079.
5. **File ownership for M9a.** `src/eval/`, `evaluation/m9/`,
   `docs/evaluation.md`, and tests for them. A change to any other module (for
   example a hook that exposes a turn's retrieved contexts) is proposed to the
   coordinator first, because a2-m6 owns those modules until its freeze.

## Proposed plan edits (not applied; they need the coordinator's OK)

1. `planning/MILESTONES.md`, section M9: describe the two parts as in Decisions 1
   and 2, and state that M9a depends on the M6 freeze while M9 as a whole still
   depends on M8. Change the dependency table row's text accordingly.
2. `planning/milestones.json`: no change (one M9 milestone, still depending on
   M8). If the owner prefers separate ledger entries, that is a new milestone ID
   and needs a superseding decision with old and new snapshots.
3. `planning/TEST_PLAN.md` Section 11 step 1 lists "the evaluator" among the
   frozen hashes (audit G48). Proposal: the M6 freeze record names
   `src/eval/` and `evaluation/m9/` as excluded, because the evaluator never runs
   in production and so cannot change the system under test. The M9a scored run
   then writes its own freeze record whose application-source hashes must equal
   the M6 freeze record outside `src/eval/`.
4. Criterion amendments for T-EVAL-01, T-EVAL-05, and T-ROUTE-04 (audit G8, G10,
   G17, G21, G79) are proposed with the runner design in ADR 0061.

## Alternatives

- **Keep M9 whole after M8.** Rejected by the owner's decision: RAGAS would wait
  for Cloud Run although it needs no live URL.
- **Two milestone IDs in the ledger (M9a, M9b).** Not proposed by default: it
  changes stable definitions and the M10 dependency, for no gain in evidence.

## Consequences and risks

- **Grading.** RAGAS numbers can exist before M8. The RAG criterion's RAGAS clause
  no longer depends on the deployment schedule.
- **Freeze coupling.** The scored run is valid only for the code it ran on. A
  production change after the M6 freeze (for example an M7 or M8 fix) makes the
  RAGAS numbers describe an earlier build. Mitigation: the report names the
  scored commit and the application-source digests; `docs/evaluation.md` states
  them; any later production change is compared against that digest list, and a
  rerun is the owner's decision (it is paid).
- **More parallel sessions and merges.** M9a's files do not overlap M6, M7, or
  M10 preparation files, except the decisions record copied identically by each.
- **Not a pass.** Starting M9a early does not pass any M9 check. T-EVAL-02 to
  T-EVAL-04 stay open until M9b.
