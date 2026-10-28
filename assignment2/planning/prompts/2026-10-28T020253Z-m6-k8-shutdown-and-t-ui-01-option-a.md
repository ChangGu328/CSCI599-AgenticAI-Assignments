# Coordinator Relays: K8 Server Shutdown on the Page, and Option A for the T-UI-01 Test

- Captured at (UTC): 2026-10-28T02:02:53.421833+00:00
- Source: two messages from the coordinating session, received in this order: a2-m6's
  K8 item (ADR 0046 on the a2-m6 branch, commit `67446e7`), relayed; then the
  coordinator's decision on the question this session sent about the M5 test
  `tests/app/test_api_app.py::test_the_page_is_three_vanilla_static_files_with_no_build_output`
  (T-UI-01, UI-08), which failed at `8a7644e` because the Summary-URL example's
  visible text holds an `https://` URL.
- Capture mode: paraphrase of the coordinator's English messages.
- Relevant milestone: M6 (page). K8 (server shutdown, ADR 0046 on a2-m6); T-UI-01;
  item H (G70) of ADR 0049.
- Authority: a2-m6's K8 contract relayed by the coordinator; option A is a
  coordinator-approved change to an M5 test (approved about 2026-10-28T02:0xZ, as the
  coordinator wrote it).
- Working branch: `a2/m6-ui-fixes`, head `8a7644e` when captured.

## K8: server shutdown (paraphrase)

- Mid-stream, after the server receives SIGTERM, the page gets an `error` frame
  `{turn_id, code: "server_shutting_down", message: "The server is restarting, so this
  answer was stopped. Please ask again in a moment."}`, then `done` with `status`
  `error`. The page shows the message plainly, counts the turn as stopped (no "sources
  will appear" text; progress lines cleared), and keeps the user's question for a
  resend.
- A new `POST /api/chat` while the server shuts down gets HTTP 503 `{error:
  "server_shutting_down", message: <same text>}` with `Retry-After: 5`. The page shows
  the message, may retry once after Retry-After, and shows no cold-start wake notice
  for it.
- Both cases go into `serve_ui_doubles.py` with tests and into the short browser
  recheck. Fold this into the head before reporting.

## Option A for T-UI-01 (paraphrase of the decision and its conditions)

Option A (make the assertion test its own stated intent, "nothing from another
origin") is approved; record it in ADR 0049 as an M5 test change the coordinator
approved, citing that intent. Conditions:

- No http(s) URL in any loading or linking attribute of `index.html`: `src`, `href`,
  `action`, `formaction`, `srcset`, `poster`, `data`, and any `style` attribute with
  `url(...)`.
- No `<base>`, no `<meta http-equiv="refresh">`, no `<script src>` or `<link>` to
  another origin.
- No `@import` and no `url(http...)` in `styles.css`.
- `app.js` keeps its no-http rule; the only exception would be an exact allowlist of
  the example string if it lived in `app.js`.
- A positive check pins exactly which http(s) text may appear: the label (or a data
  value) of `class="example"` buttons only; any new occurrence elsewhere fails.
- Mutation proof, recorded in evidence: the refined test fails when (a) `<script
  src="https://example.com/x.js">`, (b) `<link rel="stylesheet" href="https://...">`,
  (c) `<img src="http://...">`, or (d) a URL in a non-example element is added.
- Confirm that clicking the example only fills the input (or sends the text): no
  navigation and no fetch to that URL from the page.
- Then finish H, run the full checks and the browser recheck, write the completion
  addendum, and report the head.

## Effect

- The page handles `server_shutting_down` mid-stream (stopped turn, message shown,
  question kept) and as a 503 refusal (message shown, one retry after Retry-After, no
  wake notice); the doubles serve both, with tests.
- The T-UI-01 assertion becomes the approved precise check with a mutation proof; ADR
  0049 records the change and its approval.
