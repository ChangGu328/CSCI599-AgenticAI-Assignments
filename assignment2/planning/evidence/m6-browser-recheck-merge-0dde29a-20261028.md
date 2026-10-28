# Browser Recheck After the Page Merge (0dde29a), Over the Real Backend Routes

- Captured at (UTC): 2026-10-28T04:25:00Z (run between about 04:12Z and 04:24Z)
- Head: 0dde29a, the merge of `a2/m6-ui-fixes` at 416dca7 into
  `a2/m6-state-acceptance` (coordinator instruction of 2026-10-28T04:05:32Z).
- Browser: the desktop app's built-in browser, on 127.0.0.1 only.
- Mode: browser, over LABELED TEST DOUBLES for the models, the index, and Tavily
  (`tests/app/serve_ui_doubles.build`). None of the harness's route doubles were used:
  the launcher (`m6-browser-recheck-merge-0dde29a-20261028/serve_real_backend.py.txt`,
  kept in the session scratchpad when run) serves the production app that `build()`
  wraps. So the history route, `/health` with `usage_limits`, the 429 limits, the
  SIGTERM path, and the production `GuardedSaver` (around in-process memory, or around
  a store whose every call raises) are the real backend. For the Summary URL and
  pasted-text cases, the launcher replaces the harness's scripted Summary and finalize
  models, so those turns run through the real agent loop and the real Tavily client
  against the fake MCP server. The harness itself serves them as scripted route
  frames.
- Not provider, MCP, or deployment evidence. No network call beyond 127.0.0.1; no
  credential; USD 0.

## Servers

- 8777: in-process memory behind the guard, word delay 0.12 s, graceful timeout 4 s.
- 8778: the guard around a store whose reads and writes raise `ConnectionError`.
- 8779: `RATE_LIMIT_TURNS_PER_HOUR` 1.

## Observations

| Check | What the page showed | Result |
| --- | --- | --- |
| Progress lines (R24 option B, T-UI-06 page part) | While the first turn streamed: "Waiting for OpenAI (Research Agent)... (1 s)" with step lines (the supervisor is choosing, chose the Research Agent, searched the corpus, found 5 chunks) | pass |
| T-UI-02 routing | The routing box: agents invoked, each LLM call's provider, model, rule, and "Why" text | pass |
| T-UI-03 trace | An ordered timeline with plain labels, including "Memory load" and "Memory save ... holds 2 messages (checkpoint ...) (in-process memory, not durable)" | pass |
| T-UI-04 citations | S1 and S3 chunk citations with chunk IDs; "Open the PEP" links to `https://peps.python.org/pep-0001/#line-length`; `/api/chunks/pep-0001#s02-c01` answered 200 with text | pass |
| G60 reload | After a reload: "Continued this tab's conversation: 1 earlier turn restored from in-process memory", the answer with its S1/S3 chips, and the citations panel restored | pass |
| G60 follow-up after reload | The next turn's trace: "Conversation memory loaded: 2 earlier messages"; after it, memory holds 4 messages | pass |
| G60 Reset then reload | A new session ID; the reload restored nothing, and no earlier question was shown | pass |
| G70 Summary URL (example button) | Trace: "Summary Agent called tavily_extract on Tavily MCP to read 1 web page (https://docs.python.org/3/tutorial/venv.html): ok, 1 page read"; citation W1 "Web page ... Read by Summary Agent with tavily_extract" | pass |
| G78 pasted text | Bullets ending "(your text)"; Citations: "This answer cites no sources. Points marked '(your text)' summarize the text in your question; they have no source marker."; no Notes | pass |
| K8 SIGTERM mid-stream (8777, real SIGTERM to the server process) | "Stopped by a server restart after 7.0 s"; "Stopped: The server is restarting, so this answer was stopped. Please ask again in a moment."; an Error row in the trace; Citations: "A server restart stopped this answer before its sources were sent." The server exited | pass |
| G84 429 (8779, second turn) | "Error: This address has started 1 conversation turns in the last hour, the limit of this public demo. Please try again in about 60 minutes."; the typed question kept; Send enabled | pass (wording nit fixed, below) |
| Memory statuses, failing store (8778) | Memory load: "Conversation memory could not be read (connection failed: ConnectionError), so this answer does not use earlier turns"; Memory save: "This turn was not saved, because conversation memory could not be read before it; the stored conversation is as it was (durable store)"; a Notes line | pass |
| G60 reload with the failing store (503) | Banner: "Conversation memory could not be read (ConnectionError), so earlier turns cannot be shown. You can keep asking; each answer says whether it used earlier turns."; header badge "Degraded: Conversation memory"; the session ID kept | pass |
| T-UI-07 edges | An empty message: "Please enter a question first."; 8,001 characters: "Your message has 8,001 characters; the limit is 8,000. Please shorten it."; while streaming, the Send button read "Streaming..." and was disabled, then "Send" again | pass |
| 503 for a new chat during shutdown | Not rechecked in the browser (the window is at most 3 s); covered by `test_m6_sigterm_stream.py::test_a_new_chat_during_shutdown_gets_503` | not run |

## Found and fixed

The rate message read "1 conversation turns" when the limit is 1. `src/api/limits.py`
now says "turn" for 1 and "turns" otherwise (the default of 60 is unchanged), with a
test. The page shows the message as sent, so it needs no change.

## Found, for a2-m6-ui (reported to the coordinator)

`tests/app/test_ui_doubles_harness.py::test_the_doubles_serve_the_usage_limits_health_component`
(3 cases) fails on the merge: it asserts that the plain doubles app has no
`usage_limits` component, but the real app now always reports one.
