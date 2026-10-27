# ADR 0034: M5 SSE API, Health, Startup, and the Chat Page

- Captured at (UTC): 2026-10-27T10:36:31.147837+00:00
- Status: agent decisions within the authorized M5 scope. The owner or the
  coordinator may amend them. Decision 8 changes when M4's Tavily discovery first
  runs and is flagged for the coordinator.
- Relevant milestone: M5. Requirements UI-01 to UI-09, REL-02; supporting REL-01,
  MCP-07, SEC-01, ORCH-04, ROUTE-02, ROUTE-05, RAG-04.
- Source: [start M5](../prompts/2026-10-27T100211Z-start-m5.md).
- Inputs: the handout (Sections 2.6, 3.1, 4.2 to 4.6, and the Section 7 rubric),
  the instructor's `frontend_vibecode_prompt.md` (SHA-256
  `d25db1af61b1ace8bb20ccef730197c4c3938ca4a99f0435c38191ee079fa7e8`,
  unchanged from `a2-source-inputs-20261025.json`), the `assignment2/` tree at
  `origin/main` `280abb8`, and the installed sources of `fastapi` 0.162.0,
  `starlette` 1.10.0, and `uvicorn` 0.54.0. No other branch or PR was read.

## 1. Files

New: `main.py`, `src/api/` (`app.py`, `chat.py`, `sse.py`, `health.py`,
`runtime.py`, `schemas.py`), `static/index.html`, `static/app.js`,
`static/styles.css`, `docs/sections/api-and-frontend.md`, and tests under
`tests/app/` (`test_api_*.py`, `serve_ui_doubles.py`). Outside M5's planned files,
only `pyproject.toml` changes: mypy now also checks `main.py`. No M2, M3, or M4
module changes, and no dependency is added.

## 2. SSE framing: our own encoder over Starlette's `StreamingResponse`

FastAPI 0.162 has a native `EventSourceResponse` for generator endpoints. It was
not used:

- its producer task re-raises a generator exception inside the response, which
  drops the stream; our contract needs `error` then `done` in every case;
- the frame contract, headers, keep-alive, and the `done`-last rule live in one
  small module (`src/api/sse.py`, `src/api/chat.py`) with direct tests.

Each frame is `event: <name>` plus one `data:` line of ASCII-escaped JSON, so a
payload never spans lines and any text encodes. `EventStreamResponse` closes its
body (shielded from cancellation) when the response ends, so a disconnect cancels
the turn at once and releases the session.

## 3. Frame mapping

| M4 stream item | Frame |
| --- | --- |
| trace event | `trace`, unchanged |
| `token` | `token` with `text` and `provider` |
| `token_reset` | `token` with `reset: true` and `reason` |
| `citation` | `citation` |
| `error` | `error` with `code: turn_failed` |
| `result` (final state) | not sent; it yields the `done` summary |

The final state holds source texts and messages; only `answer_status`,
`answer_chars`, and the `turn_end` summary reach `done`. The answer text is not
repeated in `done`, because the redactor's string limit would cut a long answer.

## 4. Stream guarantees

The source runs in one producer task (one task, so LangGraph's context variables
stay valid); the response loop sends a `: keep-alive` comment after 10 quiet
seconds, and stops at the turn deadline plus 20 seconds. A source that raises,
ends without `done`, or passes the limit, and a frame that cannot be encoded,
yields `error` then `done`. `done` is always last and sent once.

## 5. Input and sessions

- `query`: 1 to 8,000 characters after trimming. This is an input-size bound
  (REL-03), not an output cap; 8,000 characters fits a pasted page of text.
- `session_id`: optional, 8 to 64 of `[A-Za-z0-9_-]`; the server creates one when
  it is missing and returns it in `X-Session-Id` and `done`.
- One streaming turn per session: a second concurrent request gets HTTP 409 with a
  message. An entry older than the outer limit plus 20 seconds counts as stale.
- Validation errors are HTTP 422 with a plain message; the rejected input is not
  echoed.

## 6. Health

`/health` always answers HTTP 200 and combines M4's `dependency_status()` with the
app's own components (configuration, graph runtime, conversation memory) and the
warm-up state. It never calls the network and never reports a credential value.

## 7. Startup never stops

- `load_settings()` never raises. A field that fails validation falls back to its
  default; a failed turn-bound check resets its three fields together; an
  unreadable environment gives defaults only. Only field names are kept, because
  pydantic's error text can echo the rejected value.
- The runtime (graph, deps, memory) is built from local facts and cached; a failure
  is reported by `/health`, chat answers `error` then `done`, and the next request
  retries. A missing page file makes only `/` answer 503.
- Shutdown cancels the warm-up and never raises.

## 8. Background warm-up (changes when Tavily discovery first runs)

After startup, a background task opens the corpus index and runs Tavily tool
discovery once; nothing waits for it. M4 discovered lazily on first use. Reasons:

- `/health` reports Tavily's real state soon after start, instead of `unchecked`
  until a question needs the web (T-MCP-04, M5 part: an unreachable host shows as
  degraded without a chat request);
- the first web question does not pay for discovery.

Risks:

- a discovery that fails at startup marks Tavily unavailable for
  `TAVILY_RETRY_AFTER_SECONDS` (60 s), exactly as a failed first use does;
- it is one network call per process start; nothing waits for it, so it cannot
  stop startup;
- Tavily credit use of `tools/list` is not verified (expected none).

`create_app(warm_up=False)` disables it for tests.

## 9. Chunk viewer

`GET /api/chunks/{chunk_id}` returns one chunk from the same Chroma collection that
retrieval uses, so a citation's chunk ID opens the exact text the answer cited
(RAG-04, UI-04). The ID must match `pep-NNNN#sNN-cNN`; a missing index gives 503.

## 10. Conversation memory in M5

The graph uses LangGraph's `InMemorySaver`: multi-turn within one process, not
durable, reported as `durable: false`. The Firestore saver and its degrade path are
M6 (milestone definition); wiring it here would merge milestones. When
`STATE_BACKEND` names another store, `/health` reports memory degraded and says so.

## 11. Chat page

Built from the instructor's prompt and the plan (Section 3.7):

- `fetch()` with a `ReadableStream` reader, relative URLs, and no framework,
  build step, or external asset;
- per-turn routing: agents with reasons, every LLM call with provider, model, rule,
  dimension, and reason;
- a plain-language trace timeline with distinct badges, a filter, and raw JSON in
  details;
- citations with chunk ID, document link, section, and the chunk text;
- validation, Send disabled while streaming, Stop, Reset (abort, new session,
  cleared page), visible errors, a wake-up notice after 4 seconds without a first
  byte, a live status line, the time to first words, and a health badge;
- untrusted text is rendered as text only; only http(s) URLs become links;
- a Content Security Policy with same-origin scripts, styles, and connections.

Each page load starts a new session, so a reload never shows an empty page that
still carries an old conversation.

## 12. Browser checks without credentials

`tests/app/serve_ui_doubles.py` serves the production app, graph, SSE layer, and
page over M4's labeled doubles (scripted models, fake Tavily MCP server), so every
page behavior can be checked in the built-in browser with no paid call. Such runs
are UI evidence only, never provider or MCP evidence; a bounded live run with real
providers is separate and needs the owner's budget approval.

## Alternatives considered

- **FastAPI's `EventSourceResponse` or `sse-starlette`.** See decision 2;
  `sse-starlette` would also become a new direct dependency.
- **`EventSource` on the client.** It cannot POST a body; the prompt and handout
  both allow `fetch()` with a stream reader.
- **Rejecting requests without `session_id`.** A grader's `curl` call would fail;
  creating a session costs nothing.
- **Lazy-only Tavily discovery (M4 as is).** `/health` would say `unchecked` for an
  unreachable host until a web question arrived.
- **Wiring Firestore now.** M6 scope; see decision 10.

## Consequences and inputs for later milestones

- M6: at SIGTERM, uvicorn waits for open streams; Cloud Run allows 10 seconds, and
  a stream cut then ends without `done`. The fault matrix's shutdown phase covers
  it; M7's container command should set `--timeout-graceful-shutdown`.
- M6: `InMemorySaver` grows with every session until the process ends (dev only).
- M6: time to first token (about 22.6 s median in M4's live run) is unchanged; the
  page shows each step as it happens, so it never looks frozen.
- The M2 `src/rag/citations.py` patterns flagged for M6 are not on the M5 chat path:
  the graph imports only the `NOT_IN_SOURCES` constant from that module; the
  patterns run in `build_rag_chain` (the evaluation path).
