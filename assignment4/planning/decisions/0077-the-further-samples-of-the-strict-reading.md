# ADR 0077: The Further Samples of ADR 0074 Item 2

- Captured at (UTC): 2026-12-01T23:44:00Z
- Status: accepted. The owner approved the download (prompt record
  2026-12-01T23:26:28Z); the readings are the agent's, and the owner may change
  any item.
- Milestone: M5, after its merge (pull/83, main `ef9ef28a`); T-OBJ-06.
- Source: ADR 0074 items 1 and 2; the design-gate record
  (`planning/evidence/m0-design-gate-20261119.json`, topic retrieval). Evidence, all
  in `planning/evidence`: the manifest `m5-retrieval-corpus-3-20261201.json` with
  `m5-retrieval-corpus-3-derive-20261201.py.txt`, the result
  `m5-t-obj-06-strict-20261201.json`, the control
  `m5-t-obj-06-strict-control-20261201.json` with its script, and the two reviews
  of the drafts, `m5-t-obj-06-strict-review-20261201.json`.

## Context

ADR 0074 item 2 lists further samples that the agentic RAG table of the
design-gate record mentions as read, and asks the owner whether to fetch them.
The owner approved the download for text comparison. No row of the test plan is
changed, and the accepted result of T-OBJ-06 stands beside this one.

## Decision

1. All twelve items of ADR 0074 item 2 are compared, from 132 files: eight pages
   and 124 files of five repositories at fixed commits. They are prompts.py of
   the Gemini quickstart; the Python modules and notebooks of the repository of
   the Neo4j article; the LlamaIndex corrective RAG workflow; the Hugging Face
   agentic RAG cookbook; the LangChain RAG and retrieval pages; LangChain
   citation matching and the Anthropic citations page; CitationQueryEngine and
   the multi-document agents; the DSPy multi-hop tutorial; PageIndex; the
   pgvector-python README.
2. Readings. The record names CitationQueryEngine, the multi-document agents and
   LangChain citation matching without an address; the publisher's own page or
   module of that name is used. LangChain redirects its RAG and retrieval pages to
   its Deep Agents section, and the pages served on that day are compared. These
   sources go beyond the reading in the prompt record, which took addresses that
   the record names, and are reported to the owner. The record read PageIndex by
   its README; its package modules, root script, cookbook script and notebooks
   are compared too, its tests are not. The Anthropic page is compared in its
   rendered Python tab.
3. Derivation. The review of the first draft found that a derived file which
   joins code with shell lines, output or prose does not parse, so trailing
   comments and multi-line imports stay in it and can hide a run; 18 of 22 files
   of the draft were such. Every source is now derived in two parts: the blocks
   that parse as Python, with duplicates kept so that neighbours stay neighbours,
   and the rest (blocks that do not parse or that hold only bare values or
   names). Blocks of only shell or magic lines are dropped. Of the 13 derived
   sources of the two earlier M5 corpora and the M3 corpus 12 have the same
   defect, so the accepted result was weaker on them. They are derived again
   here, from the bytes that their manifests pin; the earlier manifests and
   results stay as they are. T-OBJ-10 uses the block-by-block derivation.
4. Result. The script compares every code file that a commit of
   `747b9519..de2ce849` touched (747b9519, the merged M7 head, is the merge base
   with main `1f1d4382`): 47 modules, 45 of which differ between the two trees.
   With the four corpora (275 templates, 162 of them in this manifest) all four
   criteria pass. The longest run that a module shares with any template is 3
   lines, and no module has a line in a run of 6 or more.
5. Control. 158 templates of this manifest with 6 or more kept lines are reported
   when given whole, and 4036 runs of consecutive top-level statements that reach
   6 kept lines are reported when given alone as a module; none is missed. Four
   templates are shorter than 6 lines and cannot be matched.
6. A PageIndex module holds U+2028. `scripts/sample_scan.py` splits a text with
   `str.splitlines`, which breaks there, and the tokenizer does not, so the line
   numbers of its comments shift. The module is compared in a copy with those
   characters replaced by a space. The shared script is not changed here.
7. Not compared, still: pages and READMEs that the record read and that ADR 0074
   item 2 omits (the LlamaIndex post on agentic retrieval, Google's check
   grounding page, the Deterministic Quoting post, of which the record says that
   it gives no code, and the READMEs of rag-research-agent-template, Local Deep
   Researcher and the Gemini quickstart); papers and course landing pages; stub
   or redirect addresses; the other files of the Gemini quickstart (utils.py,
   `__init__.py`, cli_research.py, the test notebook, the TypeScript front end),
   of the Neo4j repository (its TypeScript front end, READMEs and two empty
   files), of PageIndex (its tests and sub-README), of pgvector-python and of
   LangChain; and the eight other language tabs of the Anthropic page.
   They are outside the approval. Compose YAML is not a module of the script.
8. The neighbours of the other tables stay with the milestones of their features
   and T-OBJ-10 (M12), which repeats this comparison on the whole tree.

## Alternatives

- Keeping the per-feature reading of ADR 0074: it stood, and it left the strict
  reading open.
- Comparing only the pages and not PageIndex's package: a narrower sample of a
  repository that the record names by its address.
- Changing the splitting in `scripts/sample_scan.py`: a shared script whose
  results other milestones cite; a separate change.

## Consequences

- Grading risk: low. All twelve items of ADR 0074 item 2 are compared; a reader
  may still name a page or repository of item 7.
- Technical risk: none for the services, whose sources do not change. The same
  normalization repeats in T-OBJ-10, where item 6 applies to any template with
  such characters.
