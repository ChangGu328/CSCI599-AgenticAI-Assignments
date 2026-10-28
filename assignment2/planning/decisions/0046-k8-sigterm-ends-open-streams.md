# ADR 0046: SIGTERM Ends an Open Chat Stream With Error Then Done (K8)

- Captured at (UTC): 2026-10-28T02:00:00Z
- Status: The coordinator's decision of 2026-10-28T01:43:05Z (from its M7 review),
  under the owner's standing delegation; the design is this session's.
- Relevant milestone: M6, before the freeze; M7 and M8 assert it in the container
  and on Cloud Run. Requirements REL-01, REL-02, UI-05.
- Source: [coordinator request](../prompts/2026-10-28T014305Z-m6-k8-sigterm-open-stream.md).
- Snapshot: `adr-0046-snapshot-20261028.md`.

## Context

uvicorn 0.54 handles SIGTERM by closing the listener, waiting for open responses,
cancelling them once `timeout_graceful_shutdown` has passed, and only then running
the lifespan shutdown. A chat stream open at that moment was cut without an `error`
or `done` frame. Reproduced on d528e58 with a real server process: the client saw
"peer closed connection without sending complete message body".

## Decision

- `src/api/shutdown.py`: a `ShutdownNotice`. At lifespan startup the app chains a
  handler in front of the server's SIGTERM and SIGINT handlers (only a callable
  handler the server installed, and only from the main thread); it sets the notice
  and then calls the server's handler, so uvicorn shuts down exactly as before. The
  lifespan shutdown also sets it, and restores the handlers.
- `event_stream` waits on the notice as well as on its frames. Once it is set, the
  stream cancels its turn under the shielded bound (at most
  `SHUTDOWN_CANCEL_SECONDS` = 3 s) and sends `error` then `done`:
  - code `server_shutting_down`;
  - message "The server is restarting, so this answer was stopped. Please ask again
    in a moment.";
  - `done` with `status: "error"`.
  A stopped turn saves nothing (`state_save` skipped), as for any cancelled turn.
- A chat request that arrives while the notice is set gets HTTP 503 `{error:
  server_shutting_down, message}` with `Retry-After: 5`.
- Budget: the signal sets the notice at once, so a stream ends within about 3 s,
  inside an 8 s graceful-shutdown timeout and Cloud Run's 10 s grace.

## Checks

- `tests/app/test_m6_sigterm_stream.py`: a real server process
  (`serve_slow_stream_doubles.py`, labeled doubles, graceful timeout 8 s) gets
  SIGTERM mid-stream; the client receives `error` (`server_shutting_down`) then
  `done` within 5 s, and the process exits. A request during shutdown gets 503. The
  notice set in process ends an open stream the same way. 3 of 3 fail on d528e58.
- The fault matrix gains `test_shutdown_sigterm` for three rows (a provider down, a
  hanging Tavily call, a failing store write): a real SIGTERM raised mid-stream while
  uvicorn's handler is installed; the stream ends with `error` then `done`, uvicorn
  and the lifespan shut down cleanly, and nothing logs a failure.

## Consequences

- a2-m6-ui renders `server_shutting_down` like any other `error` frame, and its 503
  like the other refusals; a2-m7's stream-at-SIGTERM scenario asserts the code and
  message after the M6 merge.
- The existing shutdown column (a programmatic `should_exit`, no signal) is
  unchanged: uvicorn still waits for the stream, which completes normally.
