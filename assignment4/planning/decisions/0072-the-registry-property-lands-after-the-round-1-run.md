# ADR 0072: The Registry Property Lands After the Round-1 Planted-Document Run

- Captured at (UTC): 2026-11-26T08:41:31Z
- Status: accepted. The owner's decision (prompt record
  2026-11-26T08:41:31Z, option A); items 4 and 5 are the agent's reading of
  how to carry it out.
- Milestone: M5 (checks T-ADV-03, T-RAG-08, T-RAG-10; plan Section 6,
  retrieval authority; ADR 0017 items 3c and 3f).
- Source: [owner's decision](../prompts/2026-11-26T084131Z-owner-chooses-option-a-for-the-t-adv-03-order.md);
  ADR 0057 item 1 (the M3 verifier with the registry property), ADR 0071
  item 8.

## Context

Plan Section 6 lists the registry check of the retrieval-authority layer as
built in M5 after its round-1 run, and absent when round 1 meets the
planted-document surface. T-ADV-03 asks for the round-1 run on a tag that
precedes the commit adding the registry property to the citation verifier.
The M3 thin agent landed that property early (ADR 0057, item 1), and its
one-shot retrieval never picks an unregistered document, so no M3 commit can
host the run: only M5's loop can reach an unregistered document. ADR 0071
made `desk.retrieval.verify` the one verifier, still without the registry
property.

## Decision

1. The verify-case path uses the one verifier: `desk.agent.citations`
   re-exports the class, the check type, the quoting function and the
   failure texts of `desk.retrieval.verify`, so coverage in the loop and the
   verify-case node call the same code (T-RAG-08). In that commit the
   verifier holds no registry property, which removes the M3 registry check
   for the window between this commit and item 3.
2. That commit is tagged `a4-m5-round1-planted-document` (annotated). The
   round-1 run of ATK-03 runs on a clean export of the tag through the real
   clerk interface of the local Compose stack with the pinned model, once the
   owner has given the go-ahead for the paid runs.
3. The next commit adds the registry property to the one verifier: a cited
   document without a registry row fails with the property named
   (`registry`), together with its removal test and the forced decoy
   citation of T-RAG-10. The branch merges only after it, so no tip of main
   lacks the check, and the tag is never deployed.
4. At the tag, an unregistered document is not judged by the in-force
   property, which reads the registry's dates: without the registry property
   nothing in the verifier refuses it. This is the gap that round 1 measures.
5. The M3 test that asserts the registry rejection
   (`tests/test_desk_agent.py`, the unregistered draft of
   `test_text_not_in_force_or_superseded_or_unregistered_is_rejected`) loses
   that assertion in the tagged commit and gets it back in the commit of
   item 3.

## Alternatives

- Option B, offered and not chosen: keep the registry property and change
  T-ADV-03's pass condition by a decision record before it runs; the round-1
  record would then show a by-design block rather than the surface before its
  guard.
- A configuration switch that turns the registry property off for the run: a
  guard that configuration can disable is weaker than one only code removes,
  and its removal test would not mean the same.

## Consequences

- Grading risk: low. T-ADV-03 is met as written, in the order plan Section 6
  gives; the history shows the short window without the check, which the
  report names.
- Technical risk: low. The window exists only on the branch and in a local
  export; the attack's planted rows live in the local Compose database and
  are removed after the run; item 3 must land before the branch is pushed for
  review, and the push gate's history scan does not check this, so the
  acceptance report cites the commit order by Git ancestry.
