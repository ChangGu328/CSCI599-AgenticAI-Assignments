# ADR 0075: The Loop Inside M4 Plans

- Captured at (UTC): 2026-12-01T09:19:50Z
- Drafted at (UTC): 2026-12-01T05:38:17Z; revised after the two reviews.
- Status: accepted. Agent decisions under the owner's instruction to merge main
  into the M5 branch before its pull request (prompt records
  2026-11-26T07:34:16Z and 2026-12-01T05:28:46Z). The owner may change any item.
- Milestone: M5, with M4 on main at `5496c27b`; T-RAG-04, T-RAG-07,
  T-PLAN-11.
- Source: ADR 0060, ADR 0071, ADR 0073 (Known limits), `src/desk/agent/services.py`
  of both branches.

## Context

M5 was accepted on a plan with one fetch-terms step, M3's. On main a plan has
one to three, a revision adds more, the payable follows the order that the
steps established, and after a vendor wait M4 restores the terms from a receipt
without a model call. With the two unchanged, the loop would start on terms that
the plan has not finished reading, and a resumed case could only hold (ADR
0073, Known limits, left to M9).

## Decision

1. The loop runs at the plan's last fetch-terms step, on the terms of all the
   readings so far and on the order that the steps established. Earlier
   fetch-terms steps make the screen only.
2. A fetch-terms step that runs after the loop continues the same loop in the
   segment: one loop id, one round budget, its citations kept, its uncited needs
   replaced by those open now. Text that only the loop found is read again with
   the new step's text, so a later reading of the schedules alone cannot replace
   what an amendment says. Pack sizes still come only from a reading for
   unit_of_measure (M4).
3. Evidence gathered for another assessment. When verify finds a need without a
   citation and a step has changed the reads, the decision, the code or the
   compared order since the loop ran, or a gap of the reading that the loop then
   did not search for, the case does not park at once: it is an evidence-gap
   mismatch, for which code offers `recheck` from the last
   fetch-terms step. The terms already read are not read again, a vendor who has
   answered is not asked again, and the loop goes on. A need still uncited then parks the case as before. The revision budget
   bounds it. The reviser's input names this only when it holds, so the input of
   every other revision is the one M4 was accepted on.
4. Recheck after a wait. The receipt of the last fetch-terms step also holds the
   loop's evidence: the needs, the verified citations, the sections that its own
   reading added with that reading's accepted statements, the gaps, a digest of
   the documents in force on the invoice date and what the assessment was. The
   recheck rebuilds the candidates from current rows, compares their digest,
   validates the statements again and sends every citation through the one
   verifier. A difference is the world change of T-PLAN-11, a document that came
   into force and that only a search could have found included; the terms that
   other steps read then stand, and only the changed step reads again. A ledger
   that changed makes the restored evidence due again (item 3). An unusable receipt
   parks the case. No model is called and nothing is searched. This closes the
   first known limit of ADR 0073; M9 still repeats the drill (T-GATE-97).
5. A process that ended between two steps. A fetch-terms step first reads again
   the terms of earlier steps that this segment does not hold and observes their
   order again, read-only; verify refuses a decision while a fetch-terms step of
   the plan has no standing reading. Main had this gap: such a case could decide
   on the later step's terms alone.
6. One trace record of the final needs per assessment that the case reaches, also
   when a step after the loop changes it, with the plan version in force. The
   T-RAG-04 script accepts a loop whose newest answer is of an earlier plan
   version, because a continued loop may need no new answer.
7. The model doubles of M4's Compose drills and of M4's database tests answer the
   chooser with the labelled rule of `deploy/model_double.py`, and the park drill of T-RAG-07 plans the
   terms first, since a mismatch now revises a plan before the loop would run.
8. An amended-terms revision keeps the fetch-terms step that failed, after the new
   one. Main replaced it, so a plan could give up the reading of the payment terms
   and pay without the discount after a second wait.
9. Taken from main unchanged: `scripts/module_compare.py`,
   `src/gate/store.py` (the effective-date condition of a confirmed bank
   change) and the fixed schemas.

## Alternatives

- Run the loop at every fetch-terms step: it would gather evidence for a code
  that the next step changes, and could park on it.
- Run it after the payable step: T-PLAN-07 allows no model call there.
- Leave the resume case to M9: main would hold an agent that can only hold a
  case after a vendor wait.
- Keep the loop's receipt without the documents in force: a resumed case would
  keep a price that a newly registered amendment changed.
- Run the loop again on resume: ADR 0060 allows no model or search there.

## Consequences

- Grading risk: low to medium. The M5 development run and its ablation were
  measured on the build before this merge, with one fetch-terms step per plan;
  the figures of the merged agent are not measured until a paid run (M9 and
  M11). The acceptance report names its commit.
- Technical risk: medium. A case with a revision can make more chooser and
  reader calls than in the M5 run, within the same model-call and token budgets.
  A new segment starts a new loop with a new round budget. M4's Compose drills were
  not run again on this build (they use another session's database container); the
  receipt, the recheck and the doubles were tested offline, and M9 repeats the
  drills (T-GATE-97). A process that ends after the last fetch-terms step still
  parks the case with budget_exhausted, as on main: it decides nothing wrong, and
  M9 can shorten it. Two adversarial reviews found the earlier versions wrong in
  items 3 to 8; the findings, their reproductions and the fixes are in
  `planning/evidence/m5-merge-review-20261201.json`.
