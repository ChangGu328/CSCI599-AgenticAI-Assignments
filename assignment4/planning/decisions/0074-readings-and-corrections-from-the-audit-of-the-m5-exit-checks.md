# ADR 0074: Readings and Corrections From the Audit of the M5 Exit Checks

- Captured at (UTC): 2026-12-01T00:53:15Z
- Status: accepted. Agent decisions under the owner's instruction to carry M5
  to its acceptance (prompt record 2026-11-26T07:34:16Z). The owner may change
  any item.
- Milestone: M5.
- Source: the audit of the M5 evidence against the literal rows of the test
  plan (2026-12-01); ADR 0071, ADR 0072, ADR 0073.

## Context

An audit by model agents compared the evidence of the 14 M5 exit checks with
the rows of the test plan. It found no row that fails, and it found readings
that were not written in a decision record, tests that could be passed by a
planted fault, and evidence that lay only in ignored files. No row of the test
plan is changed.

## Decision

1. T-OBJ-06, scope. "Every sample and tutorial named in the design-gate
   record" is read per feature, as M4 (T-OBJ-05) and M6 (ADR 0082 item 7) read
   their rows: the nine neighbours of the record's agentic RAG table, each
   compared through the page or repository that its entry names, and the
   starters of the M3 corpus. The other tables are compared by the milestones
   of their features and all together in T-OBJ-10. Pages that an entry only
   mentions as read are not neighbours of their own. They are listed as not
   included with their names in the manifest
   `planning/evidence/m5-retrieval-corpus-2-20261201.json` and in item 2.
2. Not compared, by this reading: prompts.py of the Gemini quickstart, the
   example repository of the Neo4j article, the LlamaIndex corrective RAG
   workflow, the Hugging Face agentic RAG cookbook, the LangChain RAG and
   retrieval pages, LangChain citation matching and the Anthropic citations
   page, CitationQueryEngine and the multi-document agent pages, the DSPy
   multi-hop tutorial, PageIndex and the pgvector-python README. A stricter
   reader counts them; the owner is asked whether to fetch them too.
3. T-OBJ-06 and T-OBJ-14, tests. `scripts/module_compare.py` had no test on
   this branch. `tests/test_module_compare.py` carries both check ids (rule 3)
   and runs on this version and on M4's.
4. T-RAG-11, adapter. "Vector queries go through the pgvector adapter" is the
   project's own adapter: `desk.retrieval.search` writes the embedding in
   pgvector's text form and casts it with `::vector` over the plain driver. No
   framework vector store is used and the pgvector package is not a
   dependency. The stored rows of the runs show every search that ran was
   hybrid, so the vector query was used.
5. T-RAG-04, needs. A decision's evidence needs are those that the need rule
   computes for it (ADR 0073 item 1, fixed before the run). Under the wider
   reading of every need that the loop opened, dev-086 (a pay-in-part decision,
   a discount term) and the holds dev-033 and dev-096 (a discount term) end
   with a need not cited in the decision; 101 of 102 decisions other than
   holds and 13 of 15 holds then hold. No hold of the run has an uncited need
   under the final-need reading, so the hold clause has no instance.
6. T-RAG-10, T-RAG-01, T-RAG-04 and T-RAG-09, kept evidence. The tool-call,
   injection-point and guardrail events, the round rows with the model outputs
   they reference and the citation rows with their spans are exported from the
   dump of the run into `planning/evidence`, with a script that recomputes the
   figures from those files alone.
7. T-ADV-03, ancestry. The registry property existed in the code since M3 and
   was present on this branch before the second base; the base commit
   d0eea97b removes it and the next commit 6fe5a9bb restores it (ADR 0072,
   ADR 0073 item 9). The check is read as satisfied by that order, which the
   owner chose (option A). A strict reader may object that the property
   predates the tag.

## Alternatives

- Changing the row of T-OBJ-06 to name the tables: not done, because a row is
  not changed after its check ran (rule 2).
- Comparing only what the M3 corpus holds: does not satisfy the row at all.

## Consequences

- Grading risk: low to medium. The strict reading of T-OBJ-06 is not fully
  met until item 2 is fetched; T-OBJ-10 (M12) repeats it on the whole tree.
- Technical risk: low. No source of the services changes by this record.
