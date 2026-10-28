# API, SSE Stream, and Chat Page

This section documents the FastAPI app in `main.py` and `src/api/`, and the static
chat page in `static/`. It is the source for the API and frontend parts of the
README and `docs/architecture.md` (M10). ADR 0034 records the design decisions, and
ADR 0036 the fixes from the coordinator's audit of `92fb7f5`, and ADR 0039 those from
the delta review of `1e604de`.

## 1. Run it

From the `assignment2` directory, after `uv sync --locked --dev`:

```sh
uv run --frozen uvicorn main:app --host 127.0.0.1 --port 8080
```

Open `http://127.0.0.1:8080/`. Credentials come from the environment or from
`assignment2/.env` (see `.env.example`); `uvicorn --env-file <path>` loads another
file. Every credential is optional: without one, the app still starts, `/health`
names what is missing, and answers degrade with a notice.

## 2. Routes

| Route | Purpose |
| --- | --- |
| `GET /`, `HEAD /` | The chat page (`static/index.html`) |
| `GET /static/{app.js,styles.css}` | The page's script and styles; `/static/index.html` redirects to `/` |
| `POST /api/chat` | One chat turn, streamed as Server-Sent Events |
| `GET /health`, `HEAD /health` | Per-dependency status; HTTP 200 also when degraded |
| `GET /api/chunks/{chunk_id}` | The text of one corpus chunk, so a citation opens what it cites |

All URLs in the page are relative, so the same files work behind any host.

## 3. `POST /api/chat`

Request body (JSON), as in the instructor's frontend prompt:

| Field | Rule |
| --- | --- |
| `query` | Required. 1 to 8,000 characters after trimming (an input-size bound); text that cannot be encoded as UTF-8 (a lone surrogate) is rejected |
| `session_id` | Optional. 8 to 64 ASCII letters, digits, `-` or `_`, matched whole. Without it, a new conversation starts and its ID is returned |

The body is JSON, sent with `Content-Type: application/json`. An invalid body gets
HTTP 422 with `{"error": "invalid_request", "message": ...}` and a plain message
(for example "Please enter a question; the message is empty.", or, for a form-encoded
body, "Send the body as JSON with the header Content-Type: application/json."); the
rejected input is never echoed. A second request for a session whose
answer is still streaming gets HTTP 409 with a message that suggests Reset.

A valid request gets `200 text/event-stream` with these headers: `Cache-Control:
no-cache, no-store, no-transform`, `X-Accel-Buffering: no`, `X-Session-Id`, and
`X-Turn-Id`. Each frame is one `event:` line and one `data:` line of ASCII JSON:

<!-- sse-frames:begin -->
| Frame | When | Data |
| --- | --- | --- |
| `trace` | Each orchestration step, as it happens | The M4 trace event: `type`, `seq`, `turn_id`, `at`, `elapsed_ms`, and its fields (`docs/sections/orchestration.md` Section 7) |
| `token` | Each piece of the final answer, as the model streams it | `text`, `provider`; or `reset: true` with `reason` when a provider fallback discards the text streamed so far |
| `citation` | After the answer, one per cited source | `marker` (`S#` or `W#`), `source_kind`, `title`, `url`, `agent`, `tool`; for chunks also `chunk_id`, `pep_number`, `section_path` |
| `error` | A failure the turn could not absorb | `code` (`turn_failed`, `stream_failed`, `turn_timeout`, `frame_failed`, `service_unavailable`, `providers_unavailable`, `no_agent_result`), `message` (fixed text plus an exception class, never exception details) |
| `done` | Always, and always last | `status` (`completed` or `error`), `session_id`, `answer_status`, `answer_chars`, `elapsed_ms`, `summary` (hops, agents, providers, companies, citations) |
<!-- sse-frames:end -->

Guarantees:

- `done` is the last frame and comes exactly once. Any failure, including a graph
  exception, a bug outside the graph, a frame that cannot be encoded, or a stream
  that runs past the turn deadline plus 20 seconds, yields `error` then `done`.
  Only a request the client abandoned ends without them.
- Trace events and tokens are sent as they are produced. The first frame
  (`turn_start`) leaves within milliseconds, and the answer streams token by token.
- While nothing else is sent, a `: keep-alive` comment goes out every 10 seconds.
  SSE parsers ignore comments.
- When the client disconnects (Stop, Reset, a closed tab), the turn is cancelled,
  including the model call in flight, and given up to 5 seconds to stop (usually
  milliseconds). The session is released when it has stopped, or after those 5
  seconds even if a call has not stopped; a new request for the same session sent
  meanwhile gets 409, and the page retries it briefly after its own Stop. Each
  request releases only its own hold on the session.
- If the final-answer model failed and no agent produced a result, an `error` frame
  precedes `done`, whose status is then `error`: `providers_unavailable` when no
  model answered any call of the turn, `no_agent_result` when some call (such as
  the supervisor's) did. The streamed fallback notice is still shown.
- Every payload passes through the redactor: no configured credential, and no
  credential query parameter of any URL, reaches a frame. Text over 4,000 characters
  is scrubbed whole, then streamed as several `token` frames, never cut, so a
  credential can never be split across two frames. Non-finite numbers are sent as
  `null`.

## 4. `GET /health`

Always HTTP 200 while the process serves requests. `status` is `degraded` when any
component is degraded, otherwise `ok`. Components: `configuration` (rejected
settings, which credentials are configured), `graph` (whether the runtime was
built), `frontend` (the three page files), `providers`, `vector_index`,
`metadata_db`, `tavily_mcp` (from M4's `dependency_status`), and
`conversation_memory` (backend, durable false, sessions held, the bound, and
evictions). `warmup` reports the background warm-up: the index's chunk count
against the build manifest, one read of the metadata database, and Tavily discovery;
a failed check marks its component degraded. A read-only index directory shows
`read_only_copy` and a note. Health makes no network call, never reports a
credential value, and answers 200 even if a value cannot be serialized.

## 5. Startup, warm-up, and shutdown

- Settings are read once and never stop startup. A value that fails validation
  falls back to its default (the bound fields of a failed turn-bound check fall back
  together), `/health` lists the rejected names, and the other settings, including
  every credential, are kept. If the `.env` file cannot be read, it is skipped and
  environment variables still apply; if nothing can be read, the app runs on
  defaults with no credentials.
- If the index directory is not writable (Chroma writes on open), a one-time copy in
  a private temporary directory is opened instead, so retrieval keeps working.
- The graph is built from settings and local paths only. If building fails anyway,
  `/health` reports `graph` degraded, chat requests get `error` then `done`, and the
  next request tries again.
- After startup, a background warm-up opens the corpus index and runs Tavily tool
  discovery once. Nothing waits for it; a failure only shows in `/health` (Tavily
  `unavailable`, index `failed`). An answer that needs Tavily later retries
  discovery under M4's retry delay.
- Shutdown cancels the warm-up and never raises.
- Conversation memory in this milestone is LangGraph's in-process `InMemorySaver`,
  bounded to 500 conversations (least recently used dropped first): a conversation
  lasts while the process runs. It is not durable; `/health` and the trace's
  `state_load` and `state_save` events say `durable: false`. Both events are
  read-backs of what the checkpointer holds (bounded to 2 seconds each), not write
  reports; `state_save` says `unchanged` when the checkpoint did not change. If the
  store cannot be read, the event says so and the turn fails (LangGraph reads the
  checkpoint too). The Firestore saver and its degrade path are M6.
- `python main.py` reads `PORT` and `HOST`. It binds `HOST` if set, otherwise
  `0.0.0.0` on Cloud Run (`K_SERVICE` set) and `127.0.0.1` elsewhere, and prints a
  notice when it binds `0.0.0.0`. An empty `PORT` counts as unset (8080); an invalid
  one falls back to 8080 with a warning.

## 6. The chat page

`static/index.html`, `static/app.js`, and `static/styles.css`: vanilla HTML, CSS,
and JavaScript, with no framework, no build step, and no external asset.

- **Streaming.** The page POSTs `{query, session_id}` to `api/chat` and reads the
  body with `fetch()` and a `ReadableStream` reader (not `EventSource`, which cannot
  POST); LF, CRLF, and CR line ends are accepted, also when split across chunks. The
  answer renders as tokens arrive, as text with Markdown emphasis, links (also with
  balanced parentheses), code, code blocks (also inside list items), headings
  (levels 1 to 6, and setext), blockquotes, thematic breaks, GFM pipe tables (up to
  64 columns; a wider header stays text, and a short row's missing cells are one
  spanning cell), and nested bullet and numbered lists; every pattern is bounded and
  rendering runs in linear time and size; an indented table, blockquote, or rule
  under a list item stays in that item, and a table ends at a line that starts
  another block; a `token` reset clears it and says the answer is being written
  again. A closing `**` never follows whitespace, nor an
  opening bracket or quote with a word after it, so a bare `**kwargs` in prose or in
  a call such as `g(**kwargs)` stays text beside a real bold; a Markdown link's URL
  may hold quotes, apostrophes, and brackets, but a citation marker such as `[S1]`
  stays a marker, never part of the address; a code fence at an outer item's
  indentation belongs to that item, after its sub-list. A URL is bounded at 2,048
  units (a parenthesized group is one unit); a URL that goes on past the bound is
  shown as text, never as a link to a shortened address.
- **Progress while the agents work.** Until the first answer token, the answer
  bubble lists plain-language progress lines built from the trace frames the page
  already receives: the supervisor's choice, each agent starting, a corpus search
  with its chunk count, a web search with its query, other tool runs, captured
  errors, and "Writing the final answer...". The first token replaces them; a turn
  that ends without an answer (an error, Stop, or a dropped connection) clears
  them. They add no frame and do not make the first token earlier.
- **Routing per turn.** Under each answer: the agents the supervisor invoked, each
  hop with its routing reason, and a table of every LLM call with its call site,
  provider, exact model, rule, and dimension, each followed by the router's full
  reason and the other candidate providers with why they were not chosen (wrapped,
  so nothing is cut or clipped at a laptop or phone width), plus the providers that
  answered, the turn time, and the time to first words. The hop and
  routed-call counts are the larger of the turn's trace events and the server's
  summary, so they agree with the hops and calls listed even after a graph failure
  and never fall below the server's own count; an agent the supervisor
  routed to that never started is shown as "routed to ... (did not start)". When no
  agent ran, the agents line says whether the turn stopped or ended before the
  supervisor chose an agent or before the final answer step ("answered directly"
  only once that step started). The citations count and answer status fall back to
  the frames received when a failure after the answer leaves the server's summary
  without them. The memory line says how many messages memory holds after the turn,
  as the "Memory save" trace row does, or in plain words why nothing was saved
  (memory could not be read before the turn, the save failed, or the turn was
  stopped).
- **Trace timeline.** Every trace event of the selected turn, in order, with a
  plain-language sentence, a colored badge per type (`agent_route`, `llm_route`,
  `rag_retrieval`, and `mcp_tool_call` most distinct), the time since the turn
  started, and the raw JSON in an expandable detail. A web search names its query; a
  page read names its pages and how many were read, or says it could not read the
  page; a failed call names its cause in words; any other MCP tool call names the tool,
  its arguments in plain words (names that suggest a credential left out), and its
  result count.
  Conversation memory appears as
  "Memory load" and "Memory save" rows that state what memory holds before and after
  the turn, or why it could not be read or saved, with the error's plain cause. A
  turn that ended with an error is labeled so, also when the graph itself completed
  (every provider down). A filter shows routing, tools, problems, or memory only.
- **Citations.** Each cited source with its marker; for a corpus chunk, its chunk
  ID, the PEP with a link to its page, the section, and "Show chunk text", which
  loads the exact chunk from `/api/chunks/`. Web sources link to their page.
  Markers in the answer are buttons that jump to their citation. Sources arrive at
  the end of a turn: while it runs the panel says so; for a stopped or failed turn
  whose sources had not arrived, it says they were not sent, and markers without a
  source become inert. After Reset the panel shows its initial text. A page the Summary
  Agent read by URL is a web source "read by" that agent. A summary of pasted text has
  no marker: its points end with "(your text)", and the panel says those points
  summarize the text in the question. A source without a page shows its title and an
  excerpt; a source kind or marker letter the page does not know reads by its own name
  as plain text and is never guessed, and such a marker stays text in the answer.
- **Usability.** Empty or oversized input gets a message before anything is sent
  (a counter shows the 8,000-character limit, counted in characters as the server
  counts them); Send is disabled while an answer streams; Stop ends the current
  answer; Reset aborts any answer, starts a new
  session, and clears the page; the session lives in the browser tab, so a reload
  restores the earlier turns read-only from conversation memory and continues the
  session, while a reload after Reset starts from the new, empty session (an expired
  or unreadable session is explained in a notice; a question asked right after a
  reload waits briefly for the answer the reload stopped; a duplicated tab starts its
  own session, so two open tabs never share one); a usage-limit refusal (too many
  turns from one address, or the daily spending ceiling) shows its message and keeps
  the question in the box; a server that is restarting stops the running answer
  with a plain message (the turn counts as stopped and the question goes back in the
  box) and refuses a new one with 503, which the page shows and tries once more after
  the server's Retry-After; server, stream, and network errors are shown in
  the turn; a notice explains a slow first byte (a cold start) after 4 seconds, but
  not once the server has answered, so not while the page retries a busy reply after
  its own Stop; the status line names the current step and its elapsed time; a
  health badge opens the `/health` details, with each component named in plain
  words (including the page files) and a degraded component's cause (a failed
  warm-up check; for the vector index, a missing query-embedding key or the last
  failed search); conversation memory names its backend and whether it is durable,
  and usage limits say in words how close today's spend is to the daily ceiling
  (within the limits, near it, or reached), then the spend, the per-address turn
  rate, the reset time, and the turns refused per limit. The example
  questions include a two-agent turn (Data, then Research), a Summary Agent web
  search, which uses the same MCP tool as the Research Agent's web example, and a web
  page to summarize by URL (the Summary Agent reads it with tavily_extract).
- **Safety.** Model, web, and corpus text is inserted as text, never as HTML; only
  `http` and `https` URLs become links, which open with `noopener noreferrer`. The
  page is served with a Content Security Policy that allows only same-origin
  scripts, styles, and connections.

## 7. Checks

| Check | Where |
| --- | --- |
| T-UI-01 vanilla static page served by FastAPI, nothing from another origin (the only URL text is an example's label) | `tests/app/test_api_app.py`, `tests/app/test_page_flow.py` |
| Page renderer, SSE reader, and turn flow (Node, skipped without `node`) | `tests/app/test_page_render.py`, `tests/app/test_page_flow.py`; labeled doubles harness: `tests/app/test_ui_doubles_harness.py` |
| Audit fixes (ADR 0036) | `tests/app/test_api_audit_fixes.py` |
| T-UI-05 frame contract, `error` then `done` | `tests/app/test_api_sse.py` |
| T-UI-06 incremental streaming (local) | `tests/app/test_api_sse.py` (frame arrival times over a real socket) |
| T-UI-07 validation, session gate, Reset isolation | `tests/app/test_api_app.py`, `tests/app/test_api_sse.py`, browser runs |
| T-UI-02, T-UI-03, T-UI-04, T-UI-07 in a browser | Built-in browser runs over `tests/app/serve_ui_doubles.py` (labeled doubles) and with real providers; evidence under `planning/evidence/` |
| T-SEC-03 SSE frames, headers, health, logs | `tests/app/test_api_redaction.py`, `tests/app/test_api_entrypoint.py` |
| T-MCP-04 (M5 part) start and `/health` with Tavily unavailable | `tests/app/test_api_entrypoint.py` (`uvicorn main:app`), `tests/app/test_api_app.py` |
