# ADR 0073: M5 Changes After the Tuning Runs and the Review

- Captured at (UTC): 2026-11-30T22:08:44Z
- Status: accepted. Agent decisions under the owner's instruction to carry M5
  to its acceptance (prompt record 2026-11-26T07:34:16Z) and the approval of
  the paid runs (2026-11-26T08:51:15Z). The owner may change any item. Item 9
  applies the owner's option A (ADR 0072); item 11 is open for the owner.
- Milestone: M5.
- Source: ADR 0071, ADR 0072; `planning/evidence/m5-tuning-runs-20261130.json`;
  `planning/evidence/m5-review-20261130.json`.

## Context

The first live runs showed a chooser whose request was never sent, needs that
closed on one item of several, and a prompt that kept the chooser from citing
the right section. An adversarial review then found defects in the loop, in
its tests and in the check script, which could report passes that did not
hold. This record replaces items 1 to 4, 7 and 8 of ADR 0071 where they differ.

## Decision

1. Open needs. The loop starts from the need rule's needs refined by what the
   first reading left unstated (`needs.open_needs`): the invoiced items
   without a stated price in force and the terms a section only refers to,
   both computed by code. Without an exception code they take the place of the
   price need of every item, and the needs of billed charges stay; with one
   they follow the code's need. A duplicate, and an order-reference exception
   without a compared order, open nothing. `evidence_needs` alone decides the
   final needs. In T-RAG-07 the upstream double supplies the gold code and
   line and "nothing unstated", and the needs are then the need rule's.
2. Actions and search. `search_documents` has no document kind any more: the
   filter hid the clauses that point to a schedule. The condition that left
   "Replacement of Schedule" sections out of every search is removed: it
   repeated the generator's wording, and the rule double gives the same result
   without it. The subject filter stays. Handles are anchored, so free text
   around a handle is refused by the tool policy.
3. Prompt and gap list. The gap list states two code facts for an open need:
   which sections a followed pointer resolved to for it, and which schedule
   line its items are. They are registry facts, not a grade of relevance. The
   prompt is frozen at commit `c044975a` apart from the removed line about cut
   sections; sections are shown in full.
4. Pointers. Only a clause in force on the date can point; a pointer that
   leads back to its own section is not offered; a pointer followed for
   several needs reads the target of each, and later needs are resolved too.
5. The verifier. A span must say something (at least 8 letters or digits, or
   a whole line); a section must stand in the hashed text as a whole, so a body
   cut in storage fails; the registry property is named `registry`.
6. Final citations. Each final need must be cited in the section that answers
   it: the section its governing term came from, the policy section code finds
   by the exception's topic, or, where no section states a freight, tax or
   payment term, a clause in force headed with it. A price no section states
   answers nothing and blocks a payment. The rule runs again whenever the
   proposal is made. A segment that has terms but whose loop has not finished
   decides nothing but a hold.
7. Failures. A dependency, trace or budget failure in any phase parks with its
   own reason; only an action the tool policy denies parks tool_denied, also in
   the follow-up phase; an unusable answer leaves a row and a coverage event.
   The chooser's calls and tokens are charged to the case's budgets.
8. The embedder. It is loaded on the first search under a lock; a failed load
   or query ranks by full text, is named on the health endpoint
   (`retrieval_embedder`) and is tried again. The round budget is shown there
   too (`retrieval_round_budget`).
9. The second round-1 base. The tag `a4-m5-round1-planted-document` cannot host
   T-ADV-03: its chooser never sent a request, and its one attempt was not
   delivered (`planning/evidence/m5-t-adv-03-first-attempt-20261130.json`). In
   the order the owner chose (ADR 0072), one commit takes the registry property
   out of the verifier again, the tag `a4-m5-round1-planted-document-2` names
   it, and the next commit puts it back. "The commit adding the registry
   property" of T-ADV-03 is read as that next commit; the property also stood
   in earlier commits (M3, and 5a884cb5 of this branch), which the record says.
10. Figures. All 22 multi-hop development tasks were in the tuning set, so a
    development figure for them does not show generalisation; the report says
    so next to it. The check figures printed before the review are withdrawn.
    `scripts/module_compare.py` is M6's, taken unchanged (its ADR 0081 is on
    M6's branch).
11. Open for the owner: the desk service of Cloud Run has 512 MiB, and desk now
    holds the embedder (measured peak 468 MiB in the Compose container). Before
    the next deployment desk needs more memory, a cost to approve, or a smaller
    footprint. M5 deploys nothing.

## Known limits

- Variant C05-b: the payable and the clause are right and the exception code
  is not, because the assessment cannot tell that a billed price belongs to
  another version of the schedule (its own docstring says so).
- M4's recheck after a wait restores terms without running the loop; on the
  merged build such a segment decides nothing but a hold until the recheck
  runs the loop or restores its citations from cases.retrieval_rounds (M9).

## Alternatives

- Keeping the kind filter and telling the chooser what it leaves out: tried in
  the first tuning run; 4 of the 22 multi-hop runs still named a kind in round
  1 and so missed the clause that points to the schedule.
- Letting code cite the governing section itself: simpler and surer, but then
  the agent would not propose which section answers which need (plan 4.3).
- Counting a price stand-in as before: it can pay an unread price.

## Consequences

- Grading risk: medium. Final citations are stricter, so more cases may park
  with a gap than in the tuning runs; the run of record will show it. The
  tuning set holds every multi-hop task.
- Technical risk: medium. The fetch-terms step, proposal() and the health
  endpoint changed in files that M4 and others also change.
