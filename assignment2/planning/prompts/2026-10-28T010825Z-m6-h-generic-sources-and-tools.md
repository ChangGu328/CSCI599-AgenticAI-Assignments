# Coordinator Instruction: Build Item H (G70) Generically Until a2-m6 Publishes Its Shapes

- Captured at (UTC): 2026-10-28T01:08:25.069635+00:00
- Source: one message from the coordinating session, received after this session
  reported head `f91cf3e` with H open.
- Capture mode: paraphrase of the coordinator's English message.
- Relevant milestone: M6 (page), item H of ADR 0049 section 7.
- Authority: coordinator instruction implementing the owner's G70 decision (question 1
  of the 23:45:48Z record, cited in
  `planning/prompts/2026-10-28T002252Z-m6-page-audit-items-memory-statuses-history-limits.md`).
- Working branch: `a2/m6-ui-fixes`, head `f91cf3e` when captured.

## Instruction (paraphrase)

- The coordinator has asked a2-m6 to fix and publish the G70 shapes: the user-text
  citation kind, its marker letter and fields, the `tavily_extract` trace arguments and
  result count, and when the Summary-URL routing works. The coordinator relays them when
  they arrive.
- Until then, build H generically:
  - unknown `source_kind` values and unknown marker letters render as plain, safe text;
    citation chips must not break or guess for them;
  - any `mcp_tool_call` whose tool name the page does not know renders its name, its
    sanitized arguments, and its result count in plain language;
  - keep the code easy to specialize once the shapes arrive.
- Do not add the Summary-URL page example until the coordinator confirms the routing.
- Continue with the rest of the work recorded at `418fab8`.

## Effect

- H gets a generic layer on top of `f91cf3e`, each part with a test that fails before
  its fix, and a browser check over the labeled doubles where they can produce it.
- The specialization (exact kind names, marker letter, `tavily_extract` fields) and the
  URL example wait for the relayed shapes.
