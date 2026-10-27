# Owner Decisions: Approve the M5 Live Browser Run, Pre-Approve One Rerun, Add a Shared-MCP Turn

- Captured at (UTC): 2026-10-27T10:44:50.563197+00:00
- Source: project owner, through three structured questions in the coordinating
  Claude Code session at about 2026-10-27T10:37Z (time as corrected by the
  coordinator), relayed to this M5 session. This session did not see the original
  exchange.
- Capture mode: the coordinator's English translations of the selected options and
  their option texts. The Chinese originals are not copied into the repository. The
  "effect" lines paraphrase the coordinator's relay.
- Relevant milestone: M5. Checks T-UI-02, T-UI-03, T-UI-04, T-UI-07 (browser, real
  providers); supporting MCP-02 (same tool, two agents).
- Authority: explicit owner decisions. Decision 1 approves one paid live browser
  run with a hard cap of USD 0.60; decision 2 pre-approves one identical rerun on
  the final head; decision 3 adds one turn within the same cap.
- Working branch: `a2/m5-sse-frontend`, head `345d60e` when captured.

## The question that was asked

One paid live browser run with the real models and Tavily: 7 turns, an estimate of
USD 0.30, a hard cap of USD 0.60, and 3 to 8 Tavily calls.

## Decision 1 (coordinator's translation)

Selected option: "Approve, review in parallel (recommended)".

Option text: "Once the two non-ASCII characters are fixed (no spend), run on that
head. My independent audit runs at the same time. The live run can also surface
problems under real models, and both sets of fixes can be combined into one batch.
The risk is that if production code must change later, the final head needs another
run."

## Decision 2 (coordinator's translation)

Question: if production code changes later, run the same live suite once more on
the final head, with the same USD 0.60 cap.

Selected option: "Pre-approve (recommended)".

Option text: "Saves a round trip and keeps the live evidence matched to the final
code. If the cap would be exceeded or any criterion fails, stop and report."

## Decision 3 (coordinator's translation)

Question: add one turn that makes the Summary Agent call Tavily, for example
summarizing recent Python news, so that the page's trace shows two agents sharing
the same MCP tool.

Selected option: "Add one turn (recommended)".

Option text: "MCP sharing is worth 10 points. The rubric says 'the same MCP tool
invoked by different agents in different contexts', exercised by the deployed
system. In the current 7 turns, only the Research Agent is certain to call Tavily.
One more turn costs about USD 0.05 more; the cap is unchanged."

## Effect (paraphrase of the coordinator's relay)

- First fix the two non-ASCII characters (already fixed at `215d045`; see
  `../evidence/m5-ascii-check-correction-20261027.json`), rerun `workflow.py check`
  and the offline set, and commit.
- Then run the live browser session on that committed head: 8 turns (the 7
  proposed plus one Summary-Agent Tavily turn). In that turn, confirm in the trace
  that the Summary Agent made an `mcp_tool_call`; if routing sends the turn
  elsewhere, report it and do not force it.
- Hard cap USD 0.60; stop before any turn that could cross it; stop and report if
  any criterion fails or Tavily returns an auth error. The tree is clean at the
  start and the end. Record the run, its spend, and its limits honestly.
- If the coordinator's audit or the run forces production code changes, one more
  identical run on the final head is pre-approved, with the same cap and stop rules.
- Still no push, PR, comment, or merge.
