# API, SSE Stream, and Chat Page

This section documents the FastAPI app in `main.py` and `src/api/`, and the static
chat page in `static/`. It is the source for the API and frontend parts of the
README and `docs/architecture.md` (M10). ADR 0034 records the design decisions.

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
| `GET /` | The chat page (`static/index.html`) |
| `GET /static/{app.js,styles.css}` | The page's script and styles |
| `POST /api/chat` | One chat turn, streamed as Server-Sent Events |
| `GET /health` | Per-dependency status; HTTP 200 also when degraded |
| `GET /api/chunks/{chunk_id}` | The text of one corpus chunk, so a citation opens what it cites |

All URLs in the page are relative, so the same files work behind any host.

## 3. `POST /api/chat`

Request body (JSON), as in the instructor's frontend prompt:

| Field | Rule |
| --- | --- |
| `query` | Required. 1 to 8,000 characters after trimming (an input-size bound) |
| `session_id` | Optional. 8 to 64 letters, digits, `-` or `_`. Without it, a new conversation starts and its ID is returned |

An invalid body gets HTTP 422 with `{"error": "invalid_request", "message": ...}`
and a plain message (for example "Please enter a question; the message is
empty."); the rejected input is never echoed. A second request for a session whose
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
| `error` | A failure the turn could not absorb | `code`, `message` (fixed text plus an exception class, never exception details) |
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
- When the client disconnects (Stop, Reset, a closed tab), the turn is cancelled
  and the session is released.
- Every payload passes through the redactor: no configured credential, and no
  credential query parameter of any URL, reaches a frame.

## 4. `GET /health`

Always HTTP 200 while the process serves requests. `status` is `degraded` when any
component is degraded, otherwise `ok`. Components: `configuration` (rejected
settings, which credentials are configured), `graph` (whether the runtime was
built), `providers`, `vector_index`, `metadata_db`, `tavily_mcp` (from M4's
`dependency_status`), and `conversation_memory`. `warmup` reports the background
warm-up. Health makes no network call and never reports a credential value.

## 5. Startup, warm-up, and shutdown

- Settings are read once and never stop startup. A value that fails validation
  falls back to its default (the bound fields of a failed turn-bound check fall back
  together), `/health` lists the rejected names, and the other settings, including
  every credential, are kept. If the environment cannot be read at all, the app
  runs on defaults with no credentials.
- The graph is built from settings and local paths only. If building fails anyway,
  `/health` reports `graph` degraded, chat requests get `error` then `done`, and the
  next request tries again.
- After startup, a background warm-up opens the corpus index and runs Tavily tool
  discovery once. Nothing waits for it; a failure only shows in `/health` (Tavily
  `unavailable`, index `failed`). An answer that needs Tavily later retries
  discovery under M4's retry delay.
- Shutdown cancels the warm-up and never raises.
- Conversation memory in this milestone is LangGraph's in-process `InMemorySaver`:
  a conversation lasts while the process runs. It is not durable; `/health` says
  `durable: false`. The Firestore saver and its degrade path are M6.

## 6. The chat page

`static/index.html`, `static/app.js`, and `static/styles.css`: vanilla HTML, CSS,
and JavaScript, with no framework, no build step, and no external asset.

- **Streaming.** The page POSTs `{query, session_id}` to `api/chat` and reads the
  body with `fetch()` and a `ReadableStream` reader (not `EventSource`, which cannot
  POST). The answer renders as tokens arrive; a `token` reset clears it.
- **Routing per turn.** Under each answer: the agents the supervisor invoked, each
  hop with its routing reason, and a table of every LLM call with its call site,
  provider, exact model, rule, dimension, and the router's reason, plus the
  providers that answered, the turn time, and the time to first words.
- **Trace timeline.** Every trace event of the selected turn, in order, with a
  plain-language sentence, a colored badge per type (`agent_route`, `llm_route`,
  `rag_retrieval`, and `mcp_tool_call` most distinct), the time since the turn
  started, and the raw JSON in an expandable detail. A filter shows routing, tools,
  or problems only.
- **Citations.** Each cited source with its marker; for a corpus chunk, its chunk
  ID, the PEP with a link to its page, the section, and "Show chunk text", which
  loads the exact chunk from `/api/chunks/`. Web sources link to their page.
  Markers in the answer are buttons that jump to their citation.
- **Usability.** Empty or oversized input gets a message before anything is sent
  (a counter shows the 8,000-character limit); Send is disabled while an answer
  streams; Stop ends the current answer; Reset aborts any answer, starts a new
  session, and clears the page; server, stream, and network errors are shown in
  the turn; a notice explains a slow first byte (a cold start) after 4 seconds;
  the status line names the current step and its elapsed time; a health badge
  opens the `/health` details.
- **Safety.** Model, web, and corpus text is inserted as text, never as HTML; only
  `http` and `https` URLs become links, which open with `noopener noreferrer`. The
  page is served with a Content Security Policy that allows only same-origin
  scripts, styles, and connections.

## 7. Checks

| Check | Where |
| --- | --- |
| T-UI-01 vanilla static page served by FastAPI | `tests/app/test_api_app.py` |
| T-UI-05 frame contract, `error` then `done` | `tests/app/test_api_sse.py` |
| T-UI-06 incremental streaming (local) | `tests/app/test_api_sse.py` (frame arrival times over a real socket) |
| T-UI-07 validation, session gate, Reset isolation | `tests/app/test_api_app.py`, `tests/app/test_api_sse.py`, browser runs |
| T-UI-02, T-UI-03, T-UI-04, T-UI-07 in a browser | Built-in browser runs over `tests/app/serve_ui_doubles.py` (labeled doubles) and with real providers; evidence under `planning/evidence/` |
| T-SEC-03 SSE frames, headers, health, logs | `tests/app/test_api_redaction.py`, `tests/app/test_api_entrypoint.py` |
| T-MCP-04 (M5 part) start and `/health` with Tavily unavailable | `tests/app/test_api_entrypoint.py` (`uvicorn main:app`), `tests/app/test_api_app.py` |
