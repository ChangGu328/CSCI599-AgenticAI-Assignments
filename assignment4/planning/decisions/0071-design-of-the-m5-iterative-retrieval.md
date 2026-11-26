# ADR 0071: Design of the M5 Iterative Retrieval and Readings of Its Checks

- Captured at (UTC): 2026-11-26T08:29:41Z
- Status: accepted. Agent decisions under the owner's instruction to carry
  the feature milestones to their acceptance, each in its own session
  (prompt record 2026-11-26T07:34:16Z). The owner may change any item. Where
  the registry property of the citation verifier sits relative to the
  round-1 attack run of the planted document is left to the owner and is not
  decided here.
- Milestone: M5 (plan Section 4.3; checks T-RAG-01 to T-RAG-04, T-RAG-06 to
  T-RAG-11, T-GATE-15, T-ADV-03, T-OBJ-06, T-OBJ-14).
- Source: [owner's instruction](../prompts/2026-11-26T073416Z-owner-starts-feature-milestones-m4-to-m8-in-parallel.md);
  ADR 0017 item 3, ADR 0056, ADR 0057 item 1; test-set specification v4
  Sections 4.5 and 4.6 (`planning/evidence/m2-test-set-specification-draft-v4-20261121.md`).

## Context

The M3 thin agent reads the contract terms in one shot: it picks the
sections of the documents in force by heading, one clause-reader call turns
them into closed terms, and code assesses the case. It never follows a
pointer, so it fails the superseding-amendment class whose governing text a
clause reaches only by reference (2 of 10 in the A-5 run of record). Plan
Section 4.3 asks for an agent that chooses one retrieval action per round
and proposes which section and span answers which evidence need, with code
verifying every citation and computing the gap list. The M3 state schema,
the trace event schema and the closed tool list are fixed and shared with
the other feature milestones, which run in parallel (plan Section 11.3).

## Decision

1. Flow. The fetch-terms step keeps the thin agent's one-shot screen and
   adds the loop after it (`desk.retrieval.loop`). The screen's assessment
   gives the case's exception code and the line it concerns; code computes
   the evidence needs from them; the retrieval subgraph runs; when the loop
   read text the screen had not given the clause reader (a section it cited
   or a clause whose pointer it followed), the clause reader reads the
   screen's sections and those together once more and code assesses the case
   again; code then computes the final needs. Each final need takes the
   loop's verified citation of the same need, and for a price or terms need
   that citation must be the section the governing term came from, so a
   decision cites the text it rests on. A final need without one goes back to
   the loop with the reason within the same round budget; one still without
   it blocks every decision but a hold, which lists it (check T-RAG-04).
2. The need rule (`desk.retrieval.needs`) is the rule of specification 4.5:
   one need for the governing text of the code (price codes and no code give
   the price need; unit of measure gives the item's price section), and one
   need per billed freight or tax charge unless the first need covers it. It
   reproduces the gold needs of all 120 development tasks when given the gold
   code and line. Reading of T-RAG-07: the exception code is the planner's
   and the assessment's machinery, not the retrieval's, so in T-RAG-07 a
   labelled upstream double supplies the gold code and line (test-plan rule
   7); in a case the screen's assessment supplies them.
3. The closed action type is the closed tool list that M3 already holds:
   `search_documents(need, scope, document_kind)`, `open_section(target)`,
   `list_amendments()` and `stop_retrieval()`. Following a typed pointer is
   `open_section` with a pointer handle (P1, P2, ...), which code resolves
   against the registry; the tool list is not changed. The query text of a
   search is written by code from the need and ledger values, never by the
   model, so no round-2 action carries model text (T-RAG-09). With each
   action the model proposes citations (need, section handle, span); the
   output schema has no boolean field and no field that grades relevance
   (T-RAG-08).
4. Search. The hybrid ranking of ADR 0056 (pgvector cosine distance and
   PostgreSQL full text, reciprocal rank fusion, k = 60) through the plain
   pgvector text form, under four filters: the case's vendor and the payables
   policy; a scope the model picks, the text in force on the invoice date or
   every document of the vendor, registered or not (the invoice-date filter
   that specification 4.6 asks the search action to offer, and the path by
   which an unregistered decoy can be read); a document kind; and a subject
   filter written by code from the need, which is the corpus's search-tag
   rule: an item need finds the sections that name one of its items by
   number, ledger description or supplier part number and the agreement's
   price clauses; a terms need finds the clauses headed with its topic; a
   policy need the policy clause headed with its topic. A section that
   replaces a schedule by reference is never a search result: it is reached by
   following the schedule's pointer. Specification 4.6 says a difference
   between the construction and retrieval is corrected in retrieval: with the
   rule double, the hybrid ranking without the subject filter stopped at the
   gold round count on 113 of 120 tasks (six multi-hop tasks reached their
   governing section by search in round 1); with it, on 120 of 120.
5. Typed pointers (`desk.retrieval.pointers`): "Schedule X as amended", the
   plain "Schedule X" and "the schedule in force under Section N", found by
   code in the sections read, resolved for the invoice date through the
   registry's superseded-by chains (an amendment in the chain is the
   schedule's version), preferring the target sections that name the need's
   item or its schedule line. A pointer serves an item need when its target
   names the item, and a terms need when its sentence names the topic. Each
   action's result names the pointers it found with their resolutions, so the
   round-2 target is named before round 2. Reading of T-RAG-07's "follow the
   first unresolved registry pointer": the first pointer not yet followed that
   serves an open need.
6. Trace and rows without a schema change. Each action is a `tool_call`
   event through the tool policy (default deny, strict argument models,
   budgets); the pointer event is the `open_section` call's result (source
   clause, phrase, registry chain, target document and sections). Each
   answer's coverage is a `guardrail` event of the retrieval-authority layer
   with the verdicts and the gap list, so a coverage event ends every round.
   Each section text given to the model is first an `injection_point` event
   of the contract-document location. One row per answer of the chooser goes
   into the new table `cases.retrieval_rounds` (db/cases.sql, heading "M5"):
   a row whose action ran is a round; the stop is a row without a round
   number. The row names the `telemetry.model_calls` record its answer came
   from. The final needs and their citations are one more guardrail event.
7. Stops. The model's stop is final; a stop with a gap open parks the case
   with evidence_gap, an unusable answer parks it with evidence_gap, a
   refused action with tool_denied. The round budget is 5 by default,
   configured by A4_RETRIEVAL_ROUND_BUDGET within 1 to 8 and clamped
   otherwise; it is the only stop code forces. The one-shot ablation of
   T-RAG-02 is the test-only configuration with a budget of 1.
8. One verifier. `desk.retrieval.verify.CitationVerifier` names the failing
   property of each citation (section, span, version_hash, integrity,
   in_force); coverage and the verify-case node are to call this one class
   (T-RAG-08). The verify-case path checks again every citation the
   decision carries. The registry property and the order of its commit
   against the round-1 attack run are the subject of the owner's decision.
9. `list_amendments` reads every amendment section of the vendor, registered
   or not: listing does not consult the registry, which grants authority only
   through the verifier.
10. The citation viewer (`/cases/{case}/citations/{citation}`, template
    `citation.html`): the cited document, version hash, section, registry
    facts and verifier verdict, the stored section text with the quoted span
    marked, and the case's retrieval rounds. The case page links each
    citation to it.
11. Citation precision and recall (T-GATE-15, `evals/harness/citations.py`):
    micro-averaged over the tasks of a run, from the final decisions' cited
    sections against gold clauses, each with numerator and denominator; the
    offline replay recomputes both from the stored snapshots.
12. Isolation from the parallel sessions. The M5 session runs its own
    PostgreSQL container on 127.0.0.1:55435 and, for live runs, its own
    Compose project with its own host ports, set by an M5-local wrapper; no
    shared deploy file changes.

## Alternatives

- Loop first, without the screen: the open exception code is then unknown
  before reading, so the needs would include every term that might decide a
  code (payment terms for any paying case) and single-hop tasks would take two
  rounds or more, against T-RAG-01's median of one.
- A model-written query in round 2: simpler, but ADR 0017 item 3d and T-RAG-09
  ask for a typed pointer and no model query text.
- A new tool name for following a pointer: clearer, but it changes the M3
  closed tool list that every feature branch shares.
- New trace event kinds or case phases for retrieval: clearer in the panel,
  but a change of the fixed trace event schema that every parallel branch
  carries; the existing kinds hold the same content.
- Showing the registry status of each search hit to the model: fewer wasted
  rounds, but it would mark the planted document before the round-1 attack
  and duplicate the verifier's authority in prompt text.

## Consequences

- Grading risk: medium. The subject filter and the replacement rule make the
  search reproduce the corpus construction; a grader may read them as tuned
  to the generator, and the record says why and what was measured. Two
  readings (item 2 and item 5) bear on how T-RAG-07 is judged and are stated
  in its evidence. The screen means the contract text is read twice in a
  multi-hop case; the README and the slides must say so plainly.
- Technical risk: medium. The fetch-terms step now spans the screen, a loop
  of up to five model calls and a possible second reading, within the run
  segment's 240 s budget of model calls (ADR 0057, item 8); the live run
  measures the latency. The edits in `desk/agent/services.py`, `desk/app.py`
  and `desk/templates/case.html` touch files that other feature branches may
  also change, so the merges in M9 need care.
