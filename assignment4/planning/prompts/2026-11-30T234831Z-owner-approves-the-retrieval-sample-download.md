# The Owner Approves the Download of the Missing Retrieval Samples

- Captured at (UTC): 2026-11-30T23:48:31Z
- Source: the owner's reply in this M5 session to the question "Download the
  missing public retrieval samples for the T-OBJ-06 comparison?"
- Capture mode: the owner's own English words (the label of the answer
  button).
- Milestone: M5; check T-OBJ-06; requirements OBJ-13, INT-02, LOG-08.
- Working branch: `a4/m5-retrieval` at `09198979`.

## Translated request

"Yes, download".

The message that the owner answered listed, with the purpose (text comparison
only), the place (`build/`, ignored by Git; deleting the folder undoes it),
the cost (none) and an estimated size of a few megabytes in total (the sizes
had not been read):

1. the LangGraph Self-RAG, Corrective RAG and Adaptive RAG notebooks, from the
   repository langchain-ai/langgraph at a pinned commit;
2. the OpenAI cookbook on temporal agents with knowledge graphs;
3. the Neo4j article on agentic GraphRAG for commercial contracts;
4. the LlamaIndex Sub Question Query Engine example;
5. the Google codelab on a LangChain app on Cloud Run, and the LangChain
   PGVector integration page.

## Agent interpretation

- The download of these five items is approved; their repositories record only
  the address and SHA-256 of each file.
- The list was incomplete. The design-gate record also names, for this
  feature, the LangChain agentic RAG documentation page, the Local Deep
  Researcher loop, an article on citation grounding with LangGraph and the
  Instructor example on exact citations. They are outside what was listed, so
  the agent asks before fetching them.

Not granted: any push, pull request, merge, paid call beyond the earlier
approval, or publication.
