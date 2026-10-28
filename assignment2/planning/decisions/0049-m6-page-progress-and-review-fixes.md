# ADR 0049: R24 Progress Lines, the Review Fixes of f1816c4, and Corrections to ADR 0048

- Captured at (UTC): 2026-10-27T23:38:17.706222+00:00
- Status: R24 option B is the owner's decision (question 1 of the 23:33:27Z approval
  record); the rest are agent decisions inside the coordinator's work package
  ([prompt record](../prompts/2026-10-27T233540Z-m6-r24-option-b-and-page-review-fixes.md)).
  Sections 4, 6, and 7 were added after the coordinator's later relays (revision v3).
  Item H in Section 7 was revised after the coordinator's instruction to build it
  generically
  ([prompt record](../prompts/2026-10-28T010825Z-m6-h-generic-sources-and-tools.md);
  revision v4). Item F's health row was revised after a2-m6 amended the usage-limits
  health component
  ([prompt record](../prompts/2026-10-28T012840Z-m6-usage-limits-health-amendment.md);
  revision v5). Item H was specialized to a2-m6's G70 shapes and the Summary-URL example
  added
  ([prompt record](../prompts/2026-10-28T014437Z-m6-h-g70-shapes-and-url-example.md);
  revision v6). Section 8 (K8 server shutdown and the coordinator-approved T-UI-01 test
  change) was added
  ([prompt record](../prompts/2026-10-28T020253Z-m6-k8-shutdown-and-t-ui-01-option-a.md);
  revision v7). Section 9 (corrections after the M6 freeze; superseding the F7 table
  text of Section 2 and the limit wording of item F in Section 7) was added
  ([prompt record](../prompts/2026-10-28T052016Z-m6-post-freeze-followups.md);
  revision v8). Section 10 (findings 2 to 8 of the review of `f1816c4..416dca7`, after
  the freeze; it supersedes the token-reset sentence of Section 1) was added (same
  prompt record; revision v9). Section 11 (U1 to U9 of the review of
  `02d9a38..d1ebf4a`; it refines Section 10's duplicated tabs and block structure) was
  added
  ([prompt record](../prompts/2026-10-28T063316Z-m6-review-02d9a38-d1ebf4a-u-findings.md);
  revision v10).
- Relevant milestone: M6 (page). Findings R24 and the coordinator's review of `f1816c4`
  (F1 to F21, C22 to C25, in `review.json` file order). Checks T-UI-02, T-UI-03, T-UI-04,
  T-UI-06, T-UI-07.
- Branch: `a2/m6-ui-fixes`, on top of `d7790c2`. Only `static/`, the page tests, the
  labeled doubles harness, the page paragraphs of `docs/sections/api-and-frontend.md`,
  and records change. No backend change and no new frame kind.

## 1. R24: progress lines while agents work (owner option B)

- While a turn streams and no answer token has arrived, the answer bubble shows a list
  of plain-language progress lines built from trace frames the page already receives:
  the supervisor's routing choice (`agent_route`), an agent starting (`node_start`), a
  corpus search with its chunk count (`rag_retrieval`), a web search with its query
  text (`mcp_tool_call`), another tool run (`tool_call`), a captured agent error
  (`agent_error`), and "Writing the final answer..." (`node_start` of `finalize`).
- Every piece of model or web text is inserted as a text node, so a query that looks
  like HTML stays text, and long texts are shortened.
- Lines are appended as frames arrive (one line per frame, no rescan), so a re-render
  costs time linear in the lines shown.
- The first non-empty token replaces them (the answer renders in their place). A
  `token` reset with no answer left shows them again, because the turn is still
  working. When the turn ends without an answer (error, Stop, a dropped connection),
  they are cleared; Reset removes the turn.
- This does not move the first answer token earlier, and T-UI-06's definition is
  a2-m6's plan file.

## 2. Inline and block rendering (F1/C22, F3, F4/F21, F5/F16/F20/C24, F6, F7, F8, F17)

- **Bold closers (F1/C22, F3).** A closing `**` or `***` must not follow CommonMark
  whitespace (space, tab, line breaks, form feed, and the Zs space separators); JS `\s`
  is no longer used there, so U+FEFF, U+2028, U+2029, and vertical tab before a closer
  behave as at `d528e58` and in CommonMark. A closer also must not follow an opening
  bracket or quote when a word character comes after it (the narrow lookahead the
  review suggests), so `g(**kwargs)`, `dict(**a, **b)`, `{**b}`, and `"**opts"` never
  close a bold. This is narrower than full right-flanking on purpose: `**Note:**text`
  and CJK punctuation before a closer stay bold.
- **URL bound (F4/F21, F5/F16/F20/C24).** Whether the 2,048-unit bound cut a URL is
  decided by scanning where the URL would naturally end: after the bounded match, an
  unbounded scan of URL units (bare-URL units, or link-URL units when the match sits
  inside a failed Markdown link, right after `](`, whose URL has more than 2,048 units,
  checked with a sticky 2,049-unit match) finds the natural end; the URL is cut when
  that end, after trailing punctuation is removed, lies beyond the match. A Markdown
  link that failed for any other reason keeps the bare-URL handling, so markup after
  its URL still renders (the first version used the link-URL scan for every failed
  link, which the reviewers' link fuzz showed hid such markup in 74 cases). A
  cut URL, including the rest of it, is shown as text. A URL of exactly 2,048 units
  followed by sentence punctuation is linked again, and an over-bound link whose URL
  holds an apostrophe, quote, bracket, or a parenthesized group at the cut is no
  longer linked to a shortened address. The scan stops at the first unit that cannot
  continue, so it stays linear.
- **Tab-indented fences (F6).** The R15 pop loop compares the fence's indent in columns
  (tabs as four), the same unit as list indents.
- **Blank line before a list item's fence (F8).** An indented fence that joins an open
  list item clears the blank-line flag, so the next indented line stays in the item.
- **Code block text (F17).** A fenced block's lines are collected and its text is set
  once, when the fence closes or the answer ends, instead of `textContent +=` per line.
- **Tables, blockquotes, rules, headings (F7).** Added as bounded, linear block rules:
  headings `#` to `######`; a line of three or more `-`, `*`, or `_` (spaces allowed) is
  a thematic break, except that `---` or `===` right under a paragraph line makes that
  paragraph a heading (CommonMark setext); a run of `>` lines is a blockquote whose
  lines render inline, a blank `>` line starting a new paragraph; a GFM pipe table is a
  header row followed by a delimiter row with the same cell count, and its body is the
  following non-blank lines with a `|`; cells split on unescaped pipes in one pass,
  are padded or cut to the header's count, carry the delimiter row's alignment as a
  class, and render inline (markers, links, code). Tables scroll inside a wrapper on a
  narrow screen.

## 3. Routing box, citations panel, and health panel (F9/C23, F10, F12, F13, F14, F15)

- **"Agents invoked" when no worker ran (F9/C23, F13).** "none (the turn did not run)"
  only when the turn shows no supervisor activity at all (no `node_start` and no
  `llm_route`). If the supervisor was working and no route came, it says the turn
  stopped, or ended, before the supervisor chose an agent. If the only route is
  `finish` and the final answer step never started, it says the turn stopped, or ended,
  before the final answer step, not "answered directly".
- **Late-failure meta (F12).** The citations count is the larger of the server's
  summary and the citation frames received, and the answer status falls back to the
  `node_end` of `finalize` when the summary has none, so a turn whose checkpoint write
  failed after the answer does not say "0 citations | answer: n/a" beside a cited
  answer.
- **turn_end note (F14).** The note now says that the hop and agent counts cover only
  the steps saved before the failure, and that providers lists every call that
  answered.
- **Reset (F10).** With no turn selected, the Citations panel shows the page's initial
  text again.
- **Health details (F15).** A degraded vector index names its cause: no query-embedding
  key, the last failed search, or a failed warm-up check; any component with a failed
  warm-up check shows it.

## 4. P1 memory statuses (item D)

Input: a2-m6's final statuses at `dffec86`, relayed by the coordinator
([prompt record](../prompts/2026-10-28T002252Z-m6-page-audit-items-memory-statuses-history-limits.md)).

- One plain sentence per status in the "Memory load" and "Memory save" trace rows and
  a short phrase in the routing memory line: load `ok` (N earlier messages), `empty`
  (new conversation), `none` (no memory configured), `unavailable` (could not be read,
  so the answer does not use earlier turns); save `ok` (memory now holds N), `unchanged`,
  `empty`, `none`, `not_used` (not saved because the read before the turn failed; the
  stored conversation is as it was), `failed` (the save failed or timed out; the store
  keeps the conversation as it was before the turn), `skipped` (the turn was stopped,
  so nothing was saved), `not_checked` (saved; the read-back afterwards timed out).
  An error kind is named in parentheses after a plain sentence, never alone; an
  unknown status gets a generic sentence.
- The memory kind names the store: "durable store (Firestore)" for
  `AsyncFirestoreSaver`, "in-process memory, not durable" otherwise.
- The health panel's conversation-memory row names the backend and durability
  ("Firestore (durable)" or "In-process memory (not durable)"), the store's state, any
  failing operations, and the note when degraded.
- The doubles harness on this branch still runs the `d528e58` runner, so it cannot
  emit the P1-only statuses; each status is tested with labeled frames in the page-flow
  tests, and a2-m6's combined run checks them over its runner.

## 5. Corrections to ADR 0048 and the M6 page docs (F2, F5, F11, F14, F16, F18, F19, F20, C24, C25)

The hashed snapshots of ADR 0048 and the evidence files stay unchanged; these
statements supersede them.

- Decision 1 (R13) said a bare `**kwargs` "can no longer close a bold"; at `f1816c4`
  that held only when a space came before the `**` (F2). Section 2 above makes it hold
  for an opening bracket or quote too.
- Decision 2 (R14) and the docs said a URL over the bound is never linked to a
  shortened address; at `f1816c4` an over-bound link with an apostrophe, quote, or
  bracket, or a cut before a parenthesized group, still was, and a URL of exactly the
  bound followed by punctuation lost its link (F4, F5, F16, F20, F21, C24). Section 2
  fixes the behavior; the bound counts URL units (a parenthesized group is one unit),
  not characters.
- Decision 5 and the docs said a stopped or failed turn's panel says its sources were
  not sent and its markers become inert. That holds for a turn whose sources had not
  arrived; a failed turn that received them lists them with working markers (F11,
  C25). The docs are reworded.
- Decision 6's turn_end note claimed too much for the providers list (F14); Section 3
  rewords it.
- The Consequences said every new test except the R16 control fails on `d528e58`; the
  linear-time guard also passes there, so 9 of 11 fail (F18).
- The Context said every fix had a rerun of the reviewers' probe; that was true for
  R13 to R16 (the render probes); R25, R26, R28, and R29 were covered by page-flow
  tests and the browser recheck, because the reviewers' exit-criteria probes were
  outside this session's inputs then (F19).

## 6. Rubric gap audit items (G19, G26, G27, G73, G2/G55/G76/G41)

- **Why column (G19, G26).** The routing table shows each call's full route reason in
  its own full-width row under the call, wrapped, followed by a short line of the other
  candidates the router considered and why they were not chosen (from the `llm_route`
  candidates). The table keeps three narrow columns (call, provider and model, rule)
  that wrap, so nothing is clipped at 768 or 1024 px.
- **Trace label of a failed turn (G27).** When the `done` frame says the turn ended
  with an error while `turn_end` said completed (every provider down), the turn_end
  row is relabeled "Turn ended with an error" once `done` arrives. The backend events
  are consistent with their own meaning (`turn_end` reports the graph run; the chat
  layer then decides the turn failed), so no backend change is proposed.
- **Doubles health (G73).** The labeled doubles harness gives its settings a labeled
  placeholder OpenAI key, so `/health` reports the keyword-embedding double as the
  configured query embedder. The default OpenAI embedder is built only when no
  retriever is injected, and the harness injects the keyword double, so no OpenAI call
  is possible.
- **Examples (G2, G55, G76, G41).** The compound example is replaced by the M4 live
  run's two-agent query ("How many Standards Track PEPs are currently Accepted, and
  what problem does PEP 701 solve?", `m4-live-20261027T080108Z.json` turn
  `multi-agent`: data with run_sql, then research with search_corpus and
  tavily_search), and a Summary web example is added ("Summarize recent news coverage
  about the Python programming language from the past month.", M5 live run 3 turn 5
  in `m5-live-browser-run3-20261027.json`: the Summary Agent's own tavily_search; also
  M4 turn `web-summary`). With the Research Agent's web example they show the same
  MCP tool used by two agents. M6 live run 2 verifies them on the current code.

## 7. Session restore, usage limits, loop guard, Summary URLs (items E to H)

- **E, reload continues the session (G60; contract sha256 fb4344c3, ADR 0044 on the
  a2-m6 branch).** The session ID lives in `sessionStorage` (per tab) and is minted as
  128-bit random. On load with a stored ID the page calls
  `GET /api/sessions/{id}/messages` and renders each saved turn read-only (question,
  answer with its restored citations, a note that routing and trace are shown only
  while a turn runs), then continues in that session. `empty` with a remembered
  earlier turn in this tab shows a plain notice that the earlier conversation is no
  longer stored; `busy` notes that a reply is still finishing; `truncated` notes that
  only the latest messages were kept; 422 discards the ID and starts a new session
  with a notice; 503 keeps the ID and shows the message once. Reset writes a fresh ID
  to `sessionStorage` before anything else. The doubles harness serves a labeled
  double of the endpoint that records each turn from the SSE stream it passes through.
- **F, usage limits (G84).** A 429 `rate_limited` or `spend_limit_reached` shows its
  `message` like other refusals, puts the question back in the box, and re-enables
  Send; the first response already ends the wake notice. The health panel names
  `usage_limits` "Usage limits". Under a2-m6's amended contract (sha256 19c8a736) its
  `status` is `ok` or `degraded` like every component and drives the badge the same
  way, so the earlier special case for a `limit_reached` status is gone; its `state`
  reads first in plain words ("within the limits", "near the daily spending limit",
  "daily spending limit reached: new questions are refused until it resets"; an
  unknown state in plain words), then today's spend against the ceiling, the
  per-client rate (a limit of 0 reads as no limit), the reset time, the scope, the
  turns refused per limit, and the server's detail. The doubles harness serves a
  labeled double of the component in each state (`--usage-limits`).
- **G, loop guard (G1).** No page change; the status line for a `partial` answer
  already points at the Notes.
- **H, Summary URLs and pasted text (G70, G78).** Built generically first (revision v4),
  then specialized to a2-m6's shapes (contract sha256 396e4db6, a2-m6 at `da7021b`;
  revision v6):
  - A page read (`tavily_extract`, `arguments.urls`): `result_count` is the pages read,
    so the trace row and the progress line read "read 1 web page", "read 1 of 2 web
    pages", or, when the call succeeds with no page, "could not read the page" (trace
    "ok, but the page could not be read"); a `query` argument is named too.
  - A failed MCP call (page read or web search) names its error kind in words, then
    the kind: the contract's twelve kinds (for example `tool_timeout`, "the agent's
    time limit for the tool ran out"), `unavailable` ("Tavily is unavailable for now"),
    and `timeout`; a failed page read reads "tried to read 1 web page, but it failed".
  - The page read's `[W#]` citation is an ordinary web source; the Citations panel
    says "Read by Summary Agent with tavily_extract".
  - Pasted text has no citation and no marker: each point ends with the plain text
    "(your text)", rendered as written with no chip. Once the turn ends, also when a
    reload restores it, the Citations panel says that points marked "(your text)"
    summarize the text in the question, after "This answer cites no sources." or below
    the sources of an answer that also cites some.
  - The page example "Summarize this page: https://docs.python.org/3/tutorial/venv.html"
    is added (the coordinator confirmed the routing; M6 live run 2 checks it live,
    GT-16 and GT-17).
  - The generic layer stays for values a2-m6 does not send: `SOURCE_KINDS` (`chunk`,
    `web`) and `MARKER_KINDS` (S, W) leave any other kind or letter as plain text,
    never guessed and never a class name; a missing marker, kind, agent, or tool never
    breaks the list (on `f91cf3e` an empty marker threw in `citationItem`); any other
    MCP tool reads by its name, its first four arguments in plain words (names that
    suggest a credential left out), and its result count. The S and W marker regexes
    are byte-identical to before.
  - The doubles harness scripts labeled Summary turns in a2-m6's shapes (a page read,
    an unreadable page, a failed read, pasted text) and a stream of values a2-m6 does
    not send, because this branch's graph has no `tavily_extract` path.

## 8. Server shutdown (K8) and the T-UI-01 test change

- **K8, a server shutdown (a2-m6 ADR 0046 at `67446e7`).** Mid-stream, an `error`
  frame with code `server_shutting_down` (then `done` with status `error`) marks the
  turn stopped by the server: the message shows as "Stopped: ...", the status reads
  "Stopped by a server restart after N s.", progress lines go, markers are inert, the
  Citations panel says a server restart stopped the answer before its sources were
  sent (never "sources appear here"), the trace notes it, the tab's turn count is
  unchanged, and the question goes back in the box; a stream cut right after the
  error frame reads the same, with no extra connection error. A new turn refused
  with 503 `server_shutting_down` shows the message in the turn's status ("Trying
  again in 5 s..."), never the cold-start notice (any response ends it, R16), waits
  `Retry-After` (a missing value means 5 s; above 30 s the page does not wait) in a
  wait that Stop or Reset ends at once, and sends once more. A second refusal shows
  the message like other refusals and keeps the question. The doubles harness serves
  both cases ("simulate server restart", "simulate shutting down", "simulate brief
  shutdown").
- **T-UI-01, an M5 test change the coordinator approved (2026-10-28, about 02:0xZ as
  written; option A).** The static-page test asserted that `index.html` holds no
  `http://` or `https://` text at all; its own comment states the intent, "nothing
  from another origin". The Summary-URL example's label (G70) holds an `https://` URL,
  so the assertion now tests that intent precisely:
  - no `src`, `href`, `action`, `formaction`, `srcset`, `poster`, or `data` attribute
    reaches another origin (absolute or protocol-relative), no `style` attribute holds
    `url()`, and no other attribute holds an http(s) URL;
  - no `<base>`, no `<meta http-equiv="refresh">`, the script and stylesheet lists
    stay exactly `static/app.js` and `static/styles.css`, and no inline `<style>` or
    `styles.css` uses `@import` or a remote `url()`;
  - `app.js` code still names no http(s) URL;
  - the only http(s) text is the label of a `class="example"` button, pinned to the
    exact list `EXAMPLE_URLS`; any other occurrence, a comment included, fails.

  A parametrized mutation test adds 21 ways to another origin to today's page (the
  coordinator's four first: an external script, an external stylesheet, an `http`
  image, a URL in another element) and shows that each one fails the check. Applied
  to the real files, those four make the T-UI-01 test fail too. A page-flow test
  shows that clicking the URL example only fills the question box: no navigation and
  no fetch beyond `health` and, once sent, `api/chat`. Mutations that fetch the URL or
  navigate to it on click make that test fail.

## 9. Corrections after the M6 freeze (supersede parts of Sections 2 and 7)

- **F7 tables (Section 2).** The claim that the table rule was bounded and linear did
  not hold at `416dca7`: padding every row to the header's cell count made a wide
  header over many short rows quadratic (finding 1 of the coordinator's review of
  `f1816c4..416dca7`; a 16,003-character answer built 3,004,005 elements). Since
  `c3221ce`, a header over 64 columns is not a table and stays text, a short row gets
  one empty cell spanning its missing columns (`colspan` when two or more) instead of
  one cell per column, and cells past the header's count are dropped; a row so creates
  at most its own cells plus one. Evidence: `planning/evidence/m6-ui-table-bound-20261028.json`.
- **Item F limit wording (Section 7).** Besides a limit of 0, a limit that M6's real
  component reports as `null` (off) reads as no limit since `802ff9b`. Evidence:
  `planning/evidence/m6-ui-merge-fix-20261028.json`.
- **Freeze records.** `802ff9b` is that page change (it also settles the finding-7 nit
  "a disabled limit should read no limit"), not part of the harness-test fix, which is
  `02d7541` alone; the freeze head therefore holds the table fix, the harness test fix,
  and this one wording fix. Correction record:
  `planning/evidence/m6-ui-freeze-scope-correction-20261028.json`.

## 10. Findings 2 to 8 of the review of f1816c4..416dca7 (after the M6 freeze)

- **Reload retry (2).** A page load with a saved session, and a history answer that says
  `busy`, count as a Stop: a question sent right after a reload retries a busy 409
  briefly (`STOP_RETRY_MS`), as after the page's own Stop.
- **Restore wording (3, 4).** The `busy` sentence says the answer that was running at the
  reload stops without being saved. `truncated` is worded by its cause: older messages
  left out (the stored count) or long texts shortened (their " [...]" ends).
- **Duplicated tabs (5).** A tab with a saved session asks the other open tabs over a
  `BroadcastChannel` whether that session is open there (250 ms) and starts its own
  session, with a notice, if one answers; the lower tab ID keeps a session two tabs ask
  about at once. Without `BroadcastChannel` the page keeps the earlier behavior.
- **Wrapping (6).** Example labels and routing-box text break long tokens (a URL) at
  360 px and below.
- **Nits (7).** A failed history request adds no notice over a turn already started;
  `not_checked` with an unconfirmed write says it is not known whether the turn was
  saved; a token reset replaces the progress list with one line saying the answer is
  being written again (superseding Section 1, which showed the old lines again); the
  memory health note does not repeat the backend's name. The disabled-limit nit was
  already settled by `802ff9b` (Section 9).
- **Block structure (8).** An indented table, blockquote, or thematic break under a list
  item joins that item (the lists inside it end), so the list and its numbering go on;
  a table body ends at a line that starts another block (heading, list item, quote,
  rule, fence, Notes) even when it holds a pipe, as in GFM.
- Each change has a page-flow or page-render test that fails on `static/` at `e49dd9b`
  (`planning/evidence/m6-ui-review-2-8-20261028.json`). Finding 9 (pre-existing gaps:
  blockquote blocks, backslash escapes, fence length and `~~~`, link titles) is not
  done.

## 11. U1 to U9 of the review of 02d9a38..d1ebf4a (refines Section 10)

- **Tab check and Reset (U1, major).** The page captures its generation before the
  250 ms tab check; a Reset during the check wins, and nothing of the saved session is
  restored into the new one. The session tests run with and without
  `BroadcastChannel`.
- **Tie-break (U2).** A tab that hears another tab's question while both check one
  session settles it by tab ID: the lower ID answers and keeps it, the higher gives up
  its own check and starts a new session, so exactly one keeps it whichever heard the
  other.
- **Send during the check (U3).** A question sent before the session is settled waits
  and goes out right after, in the settled session; Reset clears it.
- **Restore wording (U5, U6, U7).** An empty but busy history (a reload stopped the
  first answer) shows the busy sentence; `not_checked` without a confirmed write says
  no write was confirmed; only texts as long as the route's cut (20,000 characters with
  their " [...]") count as shortened. U4 was refuted; the busy sentence is unchanged.
- **List-item blocks (U8, U9).** Each item records its content column (marker, then its
  spaces); an indented quote, rule, or table joins the item when it reaches that column,
  also after a blank line in a loose list, and an under-indented one ends the list, as
  in CommonMark. Fences and sub-lists keep their marker-column rule (Section 2, R15).
- Each fix has a test that fails on `d1ebf4a` (run with the channel where it applies).

## Consequences

- Each item has a test that fails on the code before its fix; the reviewers' probes of
  the `f1816c4` review are rerun where they exist, plus the earlier render and ReDoS
  probes; the browser recheck over the labeled doubles covers the progress lines.
- Merge note for a2-m6 is unchanged apart from Section 4.
- H follows a2-m6's G70 contract (sha256 396e4db6); a later shape change adds entries
  to `SOURCE_KINDS`, `MARKER_KINDS`, or `MCP_TOOLS` with tests, and the generic layer
  stays for any value the page still does not know.
