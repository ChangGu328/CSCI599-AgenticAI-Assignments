# Coordinator Relay: a2-m6's G70 Shapes and the Summary-URL Page Example

- Captured at (UTC): 2026-10-28T01:44:37.543185+00:00
- Source: one message from the coordinating session, and the file it authorized for a
  read-only look, `m6-contract-summary-citations-and-extract-20261028.md` in the
  coordinator's notes folder (sha256
  `396e4db63145f695a6d03e224e387efd38587efebe87dba995254302809d839b`, checked when
  read; the coordinator calls it authoritative; cited, not copied).
- Capture mode: paraphrase of the coordinator's English message and of the contract.
- Relevant milestone: M6 (page), item H of ADR 0049 section 7 (G70, G78); live run 2
  checks GT-16 and GT-17.
- Authority: a2-m6's contract (implemented at `da7021b` on the a2-m6 branch), relayed by
  the coordinator, who also confirmed the Summary-URL routing for the page example.
- Working branch: `a2/m6-ui-fixes`, head `8c516a4` when captured.

## Shapes (paraphrase)

- Pasted text: no citation, no marker letter, no `source_kind`. Each summary point ends
  with the plain text "(your text)"; the turn's citations are `[]` (unless the same
  answer also cites [S#]/[W#] sources) and `done.answer_status` is `answered`. No
  `[U#]` chip.
- A page read: an `mcp_tool_call` with `tool` `tavily_extract`, `arguments` `{urls}`
  (1 to 5, redacted), plus `extract_depth` and `query` only when the model set them;
  `result_count` is the number of pages read. A URL that cannot be extracted gives
  `status` `ok` with `result_count` 0 (no Notes line; the answer says no page was
  read); the page should show this plainly, for example "could not read the page". A
  failed call has `status` `error` (or `unavailable`, or `timeout`) and an
  `error_kind` from: auth, rate_limit, server_error, http_error, timeout, connection,
  protocol_error, tool_error, configuration, missing_tool, unknown, tool_timeout (the
  agent's own tool time limit); the Notes then name the failure.
- The extracted page is a `[W#]` citation with `source_kind` `web`, `tool`
  `tavily_extract`, `agent` `summary`, and `url` the page; its `title` is often the URL.
  If `tavily_search` found the same URL earlier in the turn, the citation keeps
  `tavily_search` as its tool.
- Routing: the supervisor's Summary-URL rule has been in place since `da7021b`; the
  path after routing passes over a2-m6's doubles. Add the "summarize this page" page
  example now; live run 2 checks the real routing.

## Instruction (paraphrase)

Specialize H from the generic version, add tests over the doubles for both kinds, run
a short browser recheck, write the completion addendum, and report the head. The
coordinator then reviews the delta from `f1816c4` and tells a2-m6 to merge.

## Effect

- `MCP_TOOLS.tavily_extract` reads pages read against pages asked for, an unreadable
  page plainly, and a failed call's error kind in words; a pasted-text answer's
  "(your text)" stays answer text and the Citations panel says where those points come
  from; the generic layer stays for any value the page still does not know.
- The page gains the example "Summarize this page: <URL>", citing this contract and
  noting that live run 2 verifies the routing.
