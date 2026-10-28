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
| `GET /api/sessions/{session_id}/messages` | A session's stored conversation, so a reloaded page continues it (Section 3a) |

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

Usage limits (rubric audit G84, owner decision of 2026-10-27T23:45:48Z, ADRs 0044, 0045)
are checked after the body and before the session: a client address (on Cloud Run
the `X-Forwarded-For` hop at `RATE_LIMIT_CLIENT_HOP`, by default the rightmost one,
which Google's front end appends and a client cannot choose, counted over every field
line of a repeated header (review finding B11); otherwise the socket peer) may start `RATE_LIMIT_TURNS_PER_HOUR` turns (60) in any sliding hour, and once the day's
estimated model cost (every model attempt that reached billing, charged when it
ends, from the dated price table: a stream the client left after output began is
charged its estimated prompt, and an attempt the provider rejected is charged
nothing; review findings B10 and F3) reaches `DAILY_SPEND_LIMIT_USD` (5.00), new turns are refused until 00:00 UTC; a turn
already running always finishes. A refused request gets HTTP 429 with `Retry-After`
and `{"error": "rate_limited" | "spend_limit_reached", "message", "retry_after_seconds"}`
before any stream opens, so no model is called. 0 turns a limit off. Both counters
are per instance, so the effective daily ceiling is max-instances times
`DAILY_SPEND_LIMIT_USD`. Hops a client sends itself sit left of the one the front end
appends, so a made-up header does not reset the rate.

A valid request gets `200 text/event-stream` with these headers: `Cache-Control:
no-cache, no-store, no-transform`, `X-Accel-Buffering: no`, `X-Session-Id`, and
`X-Turn-Id`. Each frame is one `event:` line and one `data:` line of ASCII JSON:

<!-- sse-frames:begin -->
| Frame | When | Data |
| --- | --- | --- |
| `trace` | Each orchestration step, as it happens | The M4 trace event: `type`, `seq`, `turn_id`, `at`, `elapsed_ms`, and its fields (`docs/sections/orchestration.md` Section 7) |
| `token` | Each piece of the final answer, as the model streams it | `text`, `provider`; or `reset: true` with `reason` when a provider fallback discards the text streamed so far |
| `citation` | After the answer, one per cited source | `marker` (`S#` or `W#`), `source_kind`, `title`, `url`, `agent`, `tool`; for chunks also `chunk_id`, `pep_number`, `section_path` |
| `error` | A failure the turn could not absorb | `code` (`turn_failed`, `stream_failed`, `turn_timeout`, `frame_failed`, `service_unavailable`, `providers_unavailable`, `no_agent_result`, `server_shutting_down`), `message` (fixed text plus an exception class, never exception details) |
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
  credential query parameter of any URL, reaches a frame. Text the app cuts itself
  (over 4,000 characters) is scrubbed whole before it is cut into several `token`
  frames. A model's own stream chunks are scrubbed after a hold-back: while the
  streamed text ends with the start of a configured credential, that end (never
  longer than the longest credential less one character) waits for the next chunk,
  so a credential a model streams across chunks is masked whole; in ordinary text
  this holds at most a character for one chunk. A run of 12 or more characters that
  matches the start of a configured credential is masked too, so a key cut short
  never shows (final-review C1, ADR 0040). Non-finite numbers are sent as `null`.

## 3a. `GET /api/sessions/{session_id}/messages`

A reload continues the conversation (rubric audit G60, owner decision of
2026-10-27T23:45:48Z, ADR 0044). The page keeps its session ID per tab, reads this
route after a reload, and shows the stored turns; the next question continues the
same session, so the model sees the earlier turns. Reset makes a new ID first, so
a reload after Reset restores the new, empty session. The route reads the
conversation store once (at most 5 seconds) and never starts a turn.

- 200, `Cache-Control: no-store`: `session_id`, `status` (`ok`, or `empty` when
  nothing is stored for the ID: never used, expired 30 days after its last turn on
  Firestore, dropped from in-process memory, or held by another instance when memory
  is in-process), `memory` (`backend`, `durable`), `busy` (a turn for the session is
  streaming on this instance; the messages are those saved before it),
  `stored_messages`, `truncated`, and `messages`, oldest first: `role` (`user` or
  `assistant`), `turn_id`, `text` (the answer as the user saw it, with its markers
  and Notes), and for answers `citations` (the fields of the `citation` frames).
- Bounds: the last 40 messages and 20,000 characters per text (a cut text ends with
  " [...]"; `truncated` is then true). Every value passes the redactor.
- 422 `invalid_request` for a malformed ID; 503 `memory_unavailable` when the store
  cannot be read (the conversation continues, and each answer says whether it used
  earlier turns); 503 `service_unavailable` when the runtime cannot start.
- A session ID is a bearer value, as for `POST /api/chat`: whoever holds it can
  continue the conversation. The page mints 128-bit random IDs.

## 4. `GET /health`

Always HTTP 200 while the process serves requests. `status` is `degraded` when any
component is degraded, otherwise `ok`. Components: `configuration` (rejected
settings, which credentials are configured), `graph` (whether the runtime was
built), `frontend` (the three page files), `providers`, `vector_index`,
`metadata_db`, `tavily_mcp` (from M4's `dependency_status`; `providers` is degraded
while any provider has no key or a circuit that is not closed, and
`degraded_providers` names them, though the others still answer; ADR 0040 P14), and
`conversation_memory` (backend, whether it is durable, the store's latest call
outcomes under `store`, and for in-process memory the sessions held, the bound, and
evictions; degraded when in-process memory runs on Cloud Run, ADR 0044), and
`usage_limits` (the two limits, `spent_today_usd`, `resets_at_utc`, the refusals
counted, and `state` `ok`, `near_limit` at 80% of the ceiling, or `limit_reached`;
degraded only while the ceiling is reached). `warmup` reports the background warm-up: the index's chunk count
against the build manifest, then nearest-neighbour probe queries with the first and
the last stored vectors (`warmup_check` reads `probe query ok` when both answer; a
cut-short HNSW data file fails the last one), one read of the metadata database,
and Tavily discovery; a failed check marks its component degraded. At query time,
`vector_index` shows `last_query_error` (the exception class of the latest failed
corpus search) and stays degraded until 10 searches in a row succeed
(`recent_search_failures` of `recent_searches`); a blank search query is the model's
mistake and is not counted (final-review R9, R11, R12). A read-only index directory
shows `read_only_copy` and a note. Health makes no network call, never reports a
credential value, and answers 200 even if a value cannot be serialized.

## 5. Startup, warm-up, and shutdown

- Settings are read once and never stop startup. A value that fails validation
  falls back to its default (the bound fields of a failed turn-bound check fall back
  together), `/health` lists the rejected names, and the other settings, including
  every credential, are kept. If the `.env` file cannot be read, it is skipped and
  environment variables still apply; if nothing can be read, the app runs on
  defaults with no credentials.
- If the index directory is not writable (Chroma writes on open), a one-time copy in
  a private temporary directory is opened instead, so retrieval keeps working. The
  copy takes file contents only, so it is private and removable. A copy that fails
  (no usable temp dir, a full disk, a file-size limit) is removed at once, and its
  cause (with the errno name, such as `ENOENT` or `EFBIG`) is remembered and
  reported until restart, so it is not retried on every request. A successful copy
  is removed at lifespan shutdown and at a normal exit, but not after SIGKILL
  (final-review R8, R10, R12).
- The graph is built from settings and local paths only. If building fails anyway,
  `/health` reports `graph` degraded, chat requests get `error` then `done`, and the
  next request tries again.
- After startup, a background warm-up opens the corpus index and runs Tavily tool
  discovery once. Nothing waits for it; a failure only shows in `/health` (Tavily
  `degraded`, index `failed`). A failed warm-up discovery opens no retry window, so
  the first answer that needs Tavily discovers again at once; that request's own
  failure then waits out M4's retry delay (rubric audit G40, ADR 0044).
- Shutdown cancels the warm-up and never raises. On SIGTERM (Cloud Run scale-in or a
  revision rollout) a handler chained in front of uvicorn's own marks the server as
  shutting down at once: every open chat stream cancels its turn, waiting at most
  `SHUTDOWN_CANCEL_SECONDS` (3 by default; keep it at least 0.5 s below uvicorn's
  `--timeout-graceful-shutdown`), and ends with `error` code `server_shutting_down`
  ("The server is restarting, so this answer was stopped. Please ask again in a
  moment.") then `done`, with no further wait, instead of being dropped. At the
  default this fits a 4 s graceful timeout even when the turn does not stop. A new
  chat request gets HTTP 503 with the same code and `Retry-After: 5` (K8, ADRs 0046
  and 0047).
- Conversation memory (ADR 0040): with `STATE_BACKEND=firestore` it is the
  Firestore saver (durable; documents carry `expire_at`, 30 days after their last
  write, for a TTL policy); otherwise LangGraph's in-process `InMemorySaver`, bounded
  to 500 conversations (least recently used dropped first), which is not durable
  and says `durable: false`. Either sits behind `GuardedSaver`, which creates the
  Firestore client on first use (never at startup) and bounds every store call
  (reads 8 s, writes 10 s). A turn is saved once, at its end, and older checkpoints
  of the session are then pruned. If the store cannot be read, the turn answers
  without earlier turns, saves nothing, and its Notes say so (`state_load`
  `unavailable`, `state_save` `not_used`); a failed write is reported
  (`state_save` `failed`) and never fails the answered turn; a stopped turn saves
  nothing (`skipped`). `/health` reports the latest outcome of each kind of store
  call under `conversation_memory.store`.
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
  rendering runs in linear time and size; a table, blockquote, or rule indented to a
  list item's text stays in that item (also after a blank line), one indented less
  ends the list as in CommonMark, and a table ends at a line that starts another
  block; a `token` reset clears it and says the answer is being written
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
  own session, so two open tabs never share one, and a question asked during that
  short check waits for it); a usage-limit refusal (too many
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
