# Owner Decisions on the M3 Routing and Latency Risks

- Captured at (UTC): 2026-10-25T21:40:48.578972+00:00
- Source: project owner, answering three structured questions in the
  coordinating session. The coordinating Claude Code session relayed the answers
  to this M3 work unit in a cross-session message received just before capture.
  This work unit did not see the owner's original messages.
- Capture mode: labeled faithful English translation, as relayed. The owner
  picked an option for each question; each option's label was written in
  Chinese, and the coordinating session supplied the translations below.
  The Chinese text is not copied here.
- Relevant milestone: M3 (reopened for these changes); requirements ROUTE-02,
  ROUTE-03, ROUTE-04, ROUTE-05; checks T-ROUTE-01, T-ROUTE-02, T-ROUTE-03,
  T-ROUTE-05, T-DOC-04.
- Authority: explicit owner decisions, including permission to push, open a PR,
  and merge this branch after the fixes pass every check.
- Responds to: the risks in `planning/evidence/m3-completion-20261025.json` and
  ADR 0021 (simple turns all on Gemini; Gemini time to first text).

## Decisions (labeled translation)

1. Routing for simple questions. Chosen option: "Route the final answer to
   OpenAI (recommended)". Option text: "Supervisor dispatch and SQL stay on the
   cheap Gemini tier. The final grounded answer, with retrieval, moves to the
   OpenAI reasoning tier. Every knowledge question then uses at least two
   providers, and each choice carries its reason. The cost per query is slightly
   higher, still in cents."
2. Gemini latency. Chosen option: "Lower it and verify with a live test
   (recommended)". Option text: "Lower Gemini's thinking level in M3 and confirm
   with a small live test that latency drops and output quality stays usable."
3. Timing. Chosen option: "Fix first, then merge (recommended)". Option text:
   "Finish the routing and latency changes on the M3 branch and rerun all
   checks, then push, open a PR, and merge."

## Implementation instructions from the coordinating session (paraphrased)

- Record the decisions first: this prompt record plus an ADR numbered within
  0020-0029.
- Routing changes:
  - Research synthesis with retrieved or web context uses the reasoning tier
    (OpenAI) by default, and so does any finalize step that integrates agent
    results.
  - Supervisor routing and Data Agent SQL stay on the fast tier (Gemini).
    Summary stays on the long-context tier (Anthropic). Fallback orders do not
    change.
  - A trivial reply with no retrieval, such as a greeting, may stay on the fast
    tier, with its reason shown.
  - Update `docs/sections/llm-routing.md` and the drift test. Extend T-ROUTE-03
    so that a typical knowledge turn provably involves at least two providers.
- Gemini thinking:
  - Use the parameter documented in `langchain-google-genai` 4.4.2, confirmed
    in the installed package rather than guessed.
  - Record time to first text before and after the change, plus a quality
    sanity check, in a fresh evidence file.
  - Stay inside the existing cost ceiling.
- Checks: rerun every M3 exit check and every regression check through
  `workflow.py run`, with fresh evidence. Earlier evidence stays unchanged.
- Shipping: follow ADR 0005.
  - Run the exact-head checks on a `git archive` export.
  - Push only `a2/m3-llm-router`, open the PR, and post the results as a
    comment.
  - Merge with `--match-head-commit`, then fast-forward the main checkout.
- Stop and ask instead of merging if any check fails or the change grows beyond
  these decisions. If M2 merges first, sync with main and regenerate
  `STATUS.md` with `workflow.py status`.
