# ADR 0068: RAGAS Set v2 Supersedes v1 (R20 Replaced by the Same Isolated Author)

- Captured at (UTC): 2026-10-28T04:56:44.162625+00:00
- Status: the replacement round is an owner decision (cap USD 8 of Claude Code
  account spend); the freeze, the refusal of v1, and the cost correction are agent
  records within it.
- Relevant milestone: M9 (part M9a). Check T-EVAL-01.
- Source: [owner approval of the R20 replacement](../prompts/2026-10-28T041437Z-m9a-r20-replacement-approval.md);
  [ADR 0067](0067-m9a-verified-review-dispositions.md) (E19).

## Decision

1. **v2 is the scored set.** `evaluation/m9/ragas_questions_v2.json` (SHA-256
   `20995cfb698a893894ea375bc12b2077b59b1c93b3c27556aca064a4981c8a1b`), frozen in
   `planning/evidence/m9a-ragas-set-freeze-v2-20261028.json`. It differs from v1 only
   in R20, now a multi question on PEPs 318 and 3129, outside every PEP the
   development sets, the grader tasks, and the other questions use.
2. **v1 is refused.** `src/eval/frozen_set.py` lists the v1 digest in
   `SUPERSEDED_SETS`; `verify_freeze` refuses it whatever freeze record is given.
   The v1 file, its freeze record, and its authoring records are unchanged.
3. **Checks on v2.** Labels valid; the widened matcher of ADR 0067 raises no flag on
   R20; the 11 other flags are pairs judged distinct, each with its reasoning in the
   v2 freeze record (including R01 against R07, A01, D02, and "Summarize PEP 572", and
   R19 against R34). This session checked the new R20 reference against its seven
   cited sections; all claims are supported.
4. **Isolation.** The same author session, folder, and restricted flags as before.
   The round's first attempt was stopped at 04:28Z on the coordinator's battery
   instruction after 6 calls; its continuation made 11. No call touched a path outside
   the folder, none failed, and none was denied
   (`evaluation/m9/authoring/author_tool_calls_round3.json`).
5. **Cost correction.** The CLI's `total_cost_usd` for a resumed session is
   cumulative: the transcript's per-invocation token totals fit USD 2.80 after round
   1, USD 4.65 after round 2, and USD 7.12 after round 3. Round 3 cost about USD 2.47,
   within the cap. Round 2 alone cost about USD 1.85, not the USD 4.65 recorded in the
   v1 freeze record and ADR 0062; rounds 1 and 2 together cost about USD 4.65, not the
   USD 7.45 reported to the owner. All three rounds: about USD 7.12. The earlier
   records stay unchanged; this record corrects them.

## Consequences

- Every runner command, the docs, and the tests name v2 and its freeze record.
- `--max-budget-usd 6` did not stop the continuation although the reported
  cumulative figure ended at USD 7.12; this session did not establish which amount
  the flag compares, so the owner's cap was checked on the per-round figure derived
  from the transcript (about USD 2.47).
