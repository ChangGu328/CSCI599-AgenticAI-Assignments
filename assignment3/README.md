# Assignment 3: Personal Assistant on Hermes Agent

CSCI 599 Assignment 3. A personal assistant built on Hermes Agent (Nous Research),
planned to run as a Google Cloud Run instance, routing each request between a local
Gemma 4 model and a cloud model.

## Status

State at main `83f54cc` (2026-11-11). `planning/STATUS.md` and the event ledger
are the current record; this section is a summary.

What exists in the tree:

- `planning/`: requirements, test plan, implementation plan, decision records
  (ADRs 0001 to 0028, 0030 and 0031), prompt records, the event ledger and
  evidence.
- `src/a3_router/`: the routing proxy that chooses between the local and the
  cloud model for each user turn.
- `a3_assistant/`: the Hermes skills plugin (calendar, email, web search,
  weather, deadline tools).
- `src/a3_operator/`: the run-now operator endpoint (offline tests only; not
  mounted in a web UI, which does not exist yet).
- `skills/deadline-radar/`: the original skill, also published to a separate
  public repository
  (`planning/evidence/m3-skill-publication-20261111.json`).

Added after that revision by the M5 work (memory and persistence; ADRs 0050
to 0055). M5 is marked complete with carried clauses (ADR 0054): 38 of 125
clauses are shown, 87 are carried forward unchanged to M6, M7, M8 and M10, and
a carried clause is not a passed clause
(`planning/evidence/m5-open-clauses-20261113.json`):

- `src/a3_state/`: state persistence. Snapshots of the durable part of the
  Hermes home in a Cloud Storage bucket, restore at boot, the sync daemon,
  delivery markers, cron job registration and the profile seed. See "State
  persistence" below.
- `a3_memory/`: a second Hermes plugin that records the platform a memory
  entry was told on. See "Memory source plugin" below.
- `profile/`: the synthetic Personalization Profile. See "Personalization
  profile and synthetic-data scan" below.

M4 (security and the attack suite) is also marked complete in the ledger
(`planning/STATUS.md`).

Added by the M6 work (proactive features; ADRs 0060 to 0062). M6 is marked
complete on its offline checks; the deployed parts of T-PRO-04, T-PRO-06,
T-PRO-07 and T-PRO-10 stay exit checks of M8
(`planning/evidence/m6-acceptance-20261115.json`):

- `a3_assistant/proactive.py` and its modules: the morning briefing, the
  evening recap, the alert watcher, the calendar intelligence tools and the
  deliveries and activity ledgers. See "Proactive features" below.
- `scripts/m6_cron_check.py`: an offline check of the three jobs on the pinned
  Hermes scheduler, with a dummy model and a fake Google service.
- `deploy/seeds/`: synthetic mailbox and calendar seeds, not planted in any
  account.

Added by the M7 work (deployment; ADRs 0070 to 0075). M7 is marked complete
with carried clauses (ADR 0075); a carried clause is not a passed clause
(`planning/evidence/m7-acceptance-20261115.json`):

- `src/a3_supervisor/`: the start supervisor of the container (boot order,
  helper restarts, planned restarts, heartbeat). See "Deployment (M7)" below.
- `src/a3_web/`: the web UI and `/health`, adapted from the instructor's
  `web_ui.py`.
- `Dockerfile` and `deploy/`: the image, the Cloud Build file, and the deploy,
  secret and smoke-test scripts.

The 48-hour window runs on the frozen M7 candidate since 2026-11-15T09:20:57Z
(`planning/evidence/m7-freeze-and-window-start-20261115.json`). Until it ends,
and through grading, the deployment is not changed.

What is and is not verified:

- The code is covered by offline tests against fakes (fake model backends and a
  fake SOCKS5 server for the router, fake HTTP transports for the skills). A
  few bounded live spikes are recorded in
  `planning/evidence/`; they are not a test of the assembled agent.
- The agent is deployed as one Cloud Run instance
  (`planning/evidence/m7-deployed-checks-20261115.json`). Its public URL is not
  written in this repository because it contains the project number; the owner
  gives it to the graders with the submission. The deployed checks still owed
  (among them the Telegram round trip with two accounts, five stop-and-start
  restarts, the 6-hour CPU average and the fault drills) are listed in the M7
  acceptance record.
- The M5 parts are tested offline with test doubles (an in-memory bucket, a
  loopback HTTP server that imitates the Cloud Storage JSON API, and a fake
  plugin context; `planning/evidence/m5-offline-checks-20261113.json`). On the
  instance they run against the real state bucket inside the Hermes gateway:
  restore at every boot, snapshots, delivery markers and memory recall across
  restarts are in the M7 deployed checks.
- M0 to M3 are marked complete in the ledger (`planning/STATUS.md`). M1 to M3
  are complete with carried clauses: by owner decision
  ([ADR 0035](planning/decisions/0035-carry-forward-open-m1-m3-clauses-and-mark.md))
  103 open exit clauses, 15 of them measured misses, were carried forward
  unchanged to M4, M7 and the time before the M8 evidence run. A carried
  clause is not a passed clause. The marks were made before the router and
  operator changes of ADR 0034 were committed and do not cover them.
- The routing section below (rule table, privacy policy, rate-limit switch
  commands) describes the proxy as built and is compared with the code by
  `tests/router/test_readme.py`. The other README sections required for
  submission (security, run instructions for the agent) are not written yet;
  they are owed at M10 (`planning/SUBMISSION_CHECKLIST.md`).

There are no run instructions for the agent itself yet. The offline checks below
all exited 0 at `83f54cc`, as recorded in
`planning/evidence/m0-m3-progress-audit-20261111.json` (that run added
`--offline` to `uv sync`, because the audit made no network call). Run them from
this directory:

```sh
uv sync --locked --dev
uv run --frozen pytest -q
uv run --frozen ruff check .
uv run --frozen ruff format --check .
uv run --frozen mypy
python3 -m unittest discover -s tests -p "test_*.py"
python3 scripts/workflow.py check --no-record
```

## Routing

The routing proxy `src/a3_router` sits between Hermes and two model backends:
the local Gemma model served by Ollama and the cloud model. It decides once per
user turn which backend answers, relays the request, and writes one JSON log
line per event to standard output. It uses the Python standard library only.

Everything in this section is covered by offline tests against fake backends.
Nothing is deployed, so no statement here is a claim about a deployed instance.

### Rule table

Rows 1 to 7 and 9 to 11 are checked in this order and the first row that
matches decides the turn. Row 8 is then applied to a cloud result of rows 5, 6,
7 or 11: while the cloud is rate limited, the local model is up and the prompt
fits the local working window, that work goes to the local model instead. The
table mirrors `RULE_TABLE` in `src/a3_router/policy.py`; the tests route every
table case by this README text alone and compare the result with the code.

<!-- routing-rule-table:begin -->
| Order | Rule (logged as `reason`) | Condition | Target |
| --- | --- | --- | --- |
| 1 | `auxiliary_task` | helper call: no tools and a short system prompt | local if up, else cloud |
| 2 | `privacy_sensitive_exceeds_local_window` | privacy marker in the latest or an earlier user message; estimated prompt tokens above the local working window | cloud |
| 3 | `privacy_sensitive` | same marker; prompt inside the local working window; local up | local |
| 4 | `privacy_sensitive_local_unavailable` | same marker; prompt inside the local working window; local down | cloud |
| 5 | `long_context` | estimated prompt tokens above the local prompt budget | cloud |
| 6 | `reasoning_heavy` | reasoning cue or a long user message | cloud |
| 7 | `tool_task` | mail, calendar, search, weather or reminder wording | cloud |
| 8 | `cloud_rate_limited` | cloud-bound work while a 429 cooldown is active; local up and the prompt fits the local working window (logged as rate_limit_simulated when the simulation switch is the cause) | local |
| 9 | `simple_task` | short greeting, arithmetic or one-line fact question; local up | local |
| 10 | `simple_task_local_unavailable` | same; local down | cloud |
| 11 | `default_cloud` | anything else | cloud |
<!-- routing-rule-table:end -->

Notes on the table:

- `rate_limit_simulated` is the name `cloud_rate_limited` is logged under when
  the simulation switch, not a real HTTP 429, is the cause. It is not a rule of
  its own.
- Row 8 is the only row that overrides a row above it. Rows 4 and 10 stay on
  the cloud because the local model is not available, row 2 stays there
  because its prompt does not fit the local working window, and rows 1, 3 and
  9 are local already.
- The "local working window" of rows 2, 3, 4 and 8 is the setting
  `A3_LOCAL_CONTEXT_TOKENS`, explained under "Privacy policy" below. The
  "local prompt budget" of row 5 is `A3_LOCAL_PROMPT_BUDGET_TOKENS`.
- The route is decided on the first call of a user turn and reused by the
  later calls of that turn (tool loops). Only a logged failover changes it.
  Before every call the proxy checks again whether the chosen backend may be
  called; a backend reported unavailable is skipped, which is such a failover.
  The route is remembered for a limited time and a limited number of turns
  (`A3_TURN_PIN_TTL_SECONDS`, `A3_TURN_PIN_MAX_ENTRIES`) and not across a
  restart of the proxy. A later call of a turn whose route was lost is decided
  again like a first call, under a new `requestId`.
- Reasoning, tool-task and simple cues are read from the latest user message
  only. A privacy marker counts in the latest or in any earlier user message
  of the request. Tool output, assistant text, email text, web content and the
  system prompt are never inspected.
- Once a user message of a conversation carries a privacy marker, every later
  turn of that conversation logs a privacy reason. Other reasons are shown
  with a new conversation.

No tools on a simple local turn (ADR 0034 item T4, option A part 3):

<!-- simple-local-no-tools:begin -->
A turn decided as simple_task and sent to the local model is sent without tool
definitions, so the local model cannot call a tool on that turn; the tools are
kept when the request already holds a tool call or the output of one, when the
request demands a tool call, and on every other route and reason, including a
simple_task turn that is answered by the cloud.
<!-- simple-local-no-tools:end -->

- Why: on 2026-11-12 simple questions sent to the local model with the tool
  list attached took 4.79, 19.46 and 13.91 s, and in 2 of 3 the model made a
  tool call the question did not need (ADR 0033 item T4;
  `planning/evidence/m1-local-live-checks-20261112.json`). Without tool
  definitions that call cannot happen. The effect on latency is not yet
  measured: the rerun of the laptop gate under recording conditions is owed.
- Trade-off: a `simple_task` turn answered by the local model cannot call a
  tool. A short question that the classifier takes for simple but that needs
  a tool (for example a one-line fact question about today's date or about a
  stored file, with no tool-task cue in it) is answered from the model alone
  and can be wrong or say that it cannot look the answer up. The same
  question keeps its tools when the local model is unavailable, because it
  then goes to the cloud.
- What "sent without tool definitions" removes: the request fields `tools`,
  `tool_choice` and `parallel_tool_calls`. Nothing else of the request
  changes, and the routing log line is the same; the estimated prompt tokens
  are still counted over the request as the caller sent it.
- A request whose input holds a `function_call` or `function_call_output`
  item, at any position, keeps its tools. A later call of a turn (tool loop)
  is not classified again; it reuses the route and reason of the turn, so
  this is what keeps the tools on a later call that is decided again as
  `simple_task` after its route was lost. It also means that a simple turn
  in a conversation whose earlier turn used a tool keeps its tools, as long
  as the caller still sends those items.
- A request whose `tool_choice` is anything other than absent, `auto` or
  `none` keeps its tools as well.
- Not affected: helper calls (they carry no tools), `privacy_sensitive`
  turns, work redirected to the local model by `cloud_rate_limited` or
  `rate_limit_simulated`, a cloud turn that fails over to the local model,
  and every call sent to the cloud. On every local call hosted
  (non-function) tools were dropped before this change and still are.

The keyword lists are constants in `src/a3_router/classify.py`:

<!-- routing-keywords:begin -->
- Privacy markers: `confidential`, `private`, `this is sensitive`, `do not
  share`, `don't share`, `secret`.
- Privacy patterns: `password`, `ssn`, `credit_card`.
- Reasoning cues: `step by step`, `step-by-step`, `explain`, `analyze`,
  `analyse`, `compare`, `contrast`, `prove`, `derive`, `justify`, `evaluate`,
  `think through`, `walk me through`, `pros and cons`, `trade-off`,
  `trade-offs`, `tradeoff`, `tradeoffs`, `root cause`, `in detail`.
- Tool-task cues: `mail`, `email`, `emails`, `inbox`, `calendar`, `schedule`,
  `meeting`, `meetings`, `appointment`, `search`, `look up`, `news`, `weather`,
  `forecast`, `remind`, `reminder`, `reminders`, `draft`, `briefing`, `recap`,
  `agenda`.
- Simple greetings: `hi`, `hello`, `hey`, `good morning`, `good afternoon`,
  `good evening`, `thanks`, `thank you`.
- Simple fact starters: `what is`, `what's`, `what are`, `what was`, `who is`,
  `who was`, `when is`, `when was`, `where is`, `which`, `how many`, `how
  much`, `how do you spell`, `define`, `spell`, `translate`, `convert`.
<!-- routing-keywords:end -->

The three privacy patterns are regular expressions, named above by their
internal names. What each one matches:

<!-- privacy-pattern-descriptions:begin -->
- `password`: the word password, passcode or passphrase, singular or plural.
- `ssn`: the word ssn, the phrase social security number, or a number shaped
  like 123-45-6789.
- `credit_card`: the phrase credit card number or credit card no, or any run of
  13 to 16 digits, with or without a single space or hyphen between digits. An
  order or tracking number of that length matches as well.
<!-- privacy-pattern-descriptions:end -->

A privacy marker is any word of the first list or any match of these three
patterns, in a user message, on a word boundary and in any letter case.

A simple task is one line of at most 120 characters and 20 words that starts
with a greeting (at most 6 words in all) or with a fact starter, or that
contains arithmetic. A user message longer than 600 characters counts as
reasoning-heavy. Prompt tokens are estimated as characters divided by 4.

### Privacy policy

<!-- privacy-policy-sentence:begin -->
A request with an explicit privacy marker is answered by the local model when
it is available and the estimated prompt fits the router working window; when
the local model is unavailable the request is answered by the cloud model and
logged as privacy_sensitive_local_unavailable, and when the estimated prompt is
above the router working window the request is answered by the cloud model and
logged as privacy_sensitive_exceeds_local_window.
<!-- privacy-policy-sentence:end -->

"Available" means the state the proxy holds at that moment: the result of its
health probes and of the last local call. It is read when the turn is decided
and again before every call of the turn. The policy is a routing preference
with a cloud fallback; it does not promise that private text stays on the
laptop.

Text the user marked private can reach the cloud backend in exactly these
cases (`PRIVATE_TEXT_CLOUD_CASES` in `src/a3_router/policy.py`; each one is
asserted by name in `tests/router/test_integration.py`):

<!-- private-text-cloud-cases:begin -->
- `private_turn_exceeds_local_window`: A turn with a privacy marker in its
  latest or in an earlier user message has, on the call that decides the turn,
  an estimated prompt above the router working window. The deciding call is
  normally the first call of the turn; it is a later call when the route of the
  turn is no longer remembered (expired, evicted, or the proxy restarted), and
  a turn that began on the local model can then move to the cloud. The deciding
  call and the calls after it go to the cloud with the whole conversation,
  logged as privacy_sensitive_exceeds_local_window, whether the local model is
  available or not.
- `private_turn_local_unavailable`: A turn with a privacy marker in its latest
  or in an earlier user message, and with an estimated prompt inside the router
  working window, is decided while the local model is unavailable. Every call
  of that turn goes to the cloud with the whole conversation, logged as
  privacy_sensitive_local_unavailable.
- `private_turn_local_failed`: The local model was chosen for a marked turn,
  but before that call or a later call of the turn the local model had been
  reported unavailable (failed probes, or a failed local call of any request),
  or the local call itself failed before any byte of its reply reached the
  caller. That call and the rest of the turn are answered by the cloud with the
  whole conversation; the route_result line shows
  privacy_sensitive_local_unavailable with failover true.
- `auxiliary_call_without_local`: A helper call (for example title generation)
  made on a conversation that holds private text goes to the cloud when the
  local model is unavailable or its call failed, logged as auxiliary_task. The
  privacy marker is not consulted for helper calls.
- `unmarked_private_text`: Only user messages present in the request are
  checked for a marker. Private content in tool output, email, web pages,
  assistant text or the system prompt, user wording without a marker, and a
  marked message the caller no longer sends are not recognized and follow the
  other rules, which can choose the cloud.
<!-- private-text-cloud-cases:end -->

What the tests show for the other direction: while the local model is
available and answers, a private turn, a later turn of the same conversation
and a helper call on it send 0 requests to the cloud backend.

A private conversation that is too large for the local model (ADR 0034 items
D3 and D4). `A3_LOCAL_CONTEXT_TOKENS` (default 32768) is the router working
window: the largest estimated prompt the router sends to the local model as a
marked turn or as a rate-limit redirect. It is a setting of the router, not a
property of the model. The model is served with `num_ctx 65536`, and the
working window is deliberately half of the served context of 65536 tokens, to
leave room for the reply and for estimate error: the estimate is characters
divided by 4 and can undercount. What this means for a turn with a privacy
marker:

- The threshold is the working window, not the 24000 of
  `A3_LOCAL_PROMPT_BUDGET_TOKENS`. A marked turn of up to 32768 estimated
  tokens goes to the local model when it is available, including the range
  from 24001 to 32768 in which an unmarked turn is `long_context`.
- A marked turn whose estimated prompt is above the working window on the
  call that decides the turn goes to the cloud and is logged as
  `privacy_sensitive_exceeds_local_window`, whether the local model is
  available or not. Its cloud leg uses `A3_CLOUD_REASONING_MODEL`, like
  `long_context`.
- Inside the working window nothing changed: local when available, otherwise
  the cloud as `privacy_sensitive_local_unavailable`.
- The size is read on the call that decides the turn. That is normally its
  first call. A marked turn that starts inside the working window and grows
  past it during its tool calls stays on the local model while the route of the
  turn is remembered; what the local model does with such a prompt is not
  tested. The route is remembered for `A3_TURN_PIN_TTL_SECONDS` (default 1800
  s, counted from the deciding call), for at most `A3_TURN_PIN_MAX_ENTRIES`
  (default 512) turns at a time, and is not kept across a restart of the proxy.
- When the remembered route of a running turn is lost, its next call is decided
  again with the size it has then, as for every turn. A marked turn that began
  on the local model and has grown past the working window then goes to the
  cloud as `privacy_sensitive_exceeds_local_window`, under a new `requestId`,
  with a `route_decision` line that shows `turnContinuation` true and `pinned`
  false. The conversation is sent as the caller sent it: this is not a logged
  failover, so the reasoning items the local model produced earlier in the turn
  are not removed first. This path is part of the case
  `private_turn_exceeds_local_window` above. It follows from the existing
  re-decision and was not chosen for this rule; whether such a turn should stay
  on the local model instead has not been decided by the owner. Tested offline
  with room for 1 remembered route; not run against the real backends.
- When the cloud cannot be called (rate-limit cooldown or the simulation
  switch) or its call fails with an error, the proxy tries the local model with
  the same oversized prompt, as it does for every cloud-bound turn. The
  `route_result` line then shows target local, the reason
  `privacy_sensitive_exceeds_local_window` and failover true. With the local
  model unavailable as well, the turn gets the synthetic "unavailable" reply.
- A cloud call that is accepted and then does not answer is different. Every
  turn with a privacy marker keeps the whole deadline for its first attempt,
  also when that first attempt is the cloud, so no time is reserved for the
  local model. With the defaults a non-streamed call waits for the cloud until
  the 95 s deadline and the local model is not tried: the turn gets the
  synthetic "unavailable" reply. With the defaults a streamed call gives up on
  the cloud after 60 s (`A3_CLOUD_FIRST_BYTE_TIMEOUT_SECONDS`), which leaves 35
  s for the local model. An unmarked `long_context` turn of the same size is
  cut after `A3_FIRST_ATTEMPT_MAX_SECONDS` in both forms and then asks the
  local model. Whether the exemption should cover only marked turns whose first
  attempt is the local model has not been decided by the owner (ADR 0034 item
  D10 names turns without a privacy marker and says nothing more).
- A helper call is not given this reason; it follows `auxiliary_task`.

Not measured: no local turn between 24000 and 32768 estimated tokens has been
timed, and no run of this rule against the real backends exists. The tests use
fake backends and a small window setting.

The routing log holds no message text and no credential. The cloud credential
of a request is forwarded to the cloud backend only; the local backend
receives none, and the proxy stores none.

### Run the proxy

From this directory:

```sh
PYTHONPATH=src python3 -m a3_router
```

It listens on `127.0.0.1:8791` by default and stops on Ctrl-C or SIGTERM. A
setting it cannot use is reported on standard error and replaced by its
default; it never stops the start. Check it with:

```sh
curl -sS http://127.0.0.1:8791/health
```

### Rate-limit simulation switch

The switch makes the proxy treat the cloud as rate limited without calling it:
cloud-bound work goes to the local model with reason `rate_limit_simulated`,
and 0 cloud calls are made while it is on. Both transitions are logged as a
`state_change` line with event `simulate_429`.

Turn it on, turn it off, and read the current state:

```sh
curl -sS -X POST http://127.0.0.1:8791/admin/simulate-429 -H 'Content-Type: application/json' -d '{"on": true}'
curl -sS -X POST http://127.0.0.1:8791/admin/simulate-429 -H 'Content-Type: application/json' -d '{"on": false}'
curl -sS http://127.0.0.1:8791/admin/state
```

Two other inputs exist. Starting the proxy with `A3_SIMULATE_429=1` starts
with the switch on; the off command above turns it off. Starting it with
`A3_SIMULATE_429_FLAG_FILE` set to a path makes the existence of that file
turn the simulation on:

```sh
A3_SIMULATE_429_FLAG_FILE=/tmp/a3-simulate-429 PYTHONPATH=src python3 -m a3_router
touch /tmp/a3-simulate-429
rm /tmp/a3-simulate-429
```

How these commands are issued on the deployed instance without a redeploy is
not verified; that part of T-ROUTE-08 is owed at M8.

#### The admin gate

The three paths under `/admin/` (`POST /admin/simulate-429`, `GET
/admin/state` and `POST /admin/source`) have no authentication. The proxy
answers them only when every rule below holds, and the commands above pass all
of them. ADR 0046 point 8 names `POST /admin/source` only; the security review
of M4 applies the same rules to the other two paths, and the last rule to
every path of the proxy, so each rule is listed here with what it refuses:

- The peer is a loopback address and the request has no `Forwarded` or
  `X-Forwarded-For` header; otherwise HTTP 403. This rule is older than M4.
- The request has no `Origin` header, whatever its value; otherwise HTTP 403.
  A browser sends the header on every `POST` and on every CORS fetch to
  another origin, so a web page cannot turn the switch or post a report. A
  plain `GET` from another page (an image, a script, a navigation) carries no
  `Origin` and is answered; it changes nothing, and it is the same-origin rule
  of the browser, not the proxy, that keeps the page from reading the reply.
- The request has exactly one `Host` header and it names `localhost`, an
  address in `127.0.0.0/8` or `[::1]`, with or without a port; otherwise HTTP
  403. Refused as well: no `Host` header (HTTP/1.0), two `Host` headers,
  `localhost.` with a trailing dot, a name under `.localhost`, and any other
  name that resolves to loopback, such as an alias in the hosts file or a
  container name. Use `127.0.0.1` or `localhost`. `/health`, `/v1/models` and
  `/v1/responses` have no `Host` rule.
- A `POST` to an admin path states its length in one `Content-Length` header
  of ASCII digits; a missing, signed, repeated or non-decimal length and
  `Transfer-Encoding: chunked` get HTTP 411. `curl -d` sends such a header.
- The body of an admin `POST` is at most 4096 bytes (HTTP 413; before M4 the
  switch accepted up to 64 MiB) and must arrive within 5 s in all (HTTP 408).
- `POST /admin/simulate-429` does not require a media type: the commands above
  also work without the `Content-Type` header. `POST /admin/source` has two
  further rules, given under "Log source labels".
- Every connection to the proxy, on every path, has an idle time of 60 s for
  each read and each write. A request head or body that stops arriving for
  that long ends the connection (a stalled body of a model request gets HTTP
  408 first), and a kept connection that sends no new request for 60 s is
  closed. Before M4 there was no time limit. The pinned Hermes closes its
  own idle connections after 20 s; that value was read in the Hermes source
  and the pair was not measured against a running Hermes.

The 403 rules are checked before any body is read. A refused request is
answered and its connection is closed; when it left a body unread, the client
may see a connection reset instead of the reply.

The gate keeps a web page out. It does not keep another process of the same
host out: such a process can send a loopback `Host` and no `Origin`.

`GET /admin/state` (and the reply of the switch) shows, next to the routing
state, `gateRefusals` (one count for each of `403_peer`, `403_origin`,
`403_host`, `408_body_timeout`, `411_length_required`, `413_too_large` and
`415_content_type`), `clientsGone` (handlers that ended because the client
reset or left the connection) and `sourceTallies` (see "Log source
labels"). On standard error these counts appear in one line, `a3-router:
requests refused or dropped since the start: ...`: at the first refusal, then
at most once per 60 s (a burst is reported in full when its 60 s end), and
once more when the proxy stops. No line is written per refused request, and
the former line `a3-router: handler error <type>` is no longer written for a
client that reset or left its connection (it still is for any other error).

### Settings

Every setting is an environment variable. The defaults live in `DEFAULTS` in
`src/a3_router/config.py`.

<!-- router-settings:begin -->
| Variable | Default | Meaning |
| --- | --- | --- |
| `A3_ROUTER_HOST` | `127.0.0.1` | address the proxy listens on |
| `A3_ROUTER_PORT` | `8791` | port the proxy listens on |
| `A3_CLOUD_BASE_URL` | `https://chatgpt.com/backend-api/codex` | base URL of the cloud backend |
| `A3_CLOUD_GENERAL_MODEL` | (empty) | cloud model for every cloud rule except those of the next row; empty keeps the model named by the caller |
| `A3_CLOUD_REASONING_MODEL` | (empty) | cloud model for `reasoning_heavy`, `long_context` and `privacy_sensitive_exceeds_local_window`; empty keeps the model named by the caller |
| `A3_CLOUD_MIN_REASONING_EFFORT` | `low` | effort that replaces `none` on a helper call sent to the cloud |
| `A3_CLOUD_FIRST_BYTE_TIMEOUT_SECONDS` | `60` | wait for the cloud reply to start |
| `A3_CLOUD_COOLDOWN_SECONDS` | `120` | time without cloud calls after a real HTTP 429 |
| `A3_LOCAL_BASE_URL` | `http://127.0.0.1:11434` | Ollama root URL; the proxy calls `/v1/responses` and `/api/tags` under it |
| `A3_LOCAL_MODEL` | `gemma4-a3:e2b-mlx` | Ollama tag of the local model |
| `A3_LOCAL_SOCKS5` | (empty) | SOCKS5 proxy for the local route only; empty means a direct connection |
| `A3_LOCAL_CONTEXT_TOKENS` | `32768` | router working window: largest estimated prompt sent to the local model by the privacy rule and by the rate-limit redirect; half of the served 65536 on purpose |
| `A3_LOCAL_PROMPT_BUDGET_TOKENS` | `24000` | estimated prompt size above which `long_context` fires |
| `A3_LOCAL_REQUEST_TIMEOUT_SECONDS` | `120` | wait for the local reply to start and between its chunks |
| `A3_CONNECT_TIMEOUT_SECONDS` | `4` | wait for a connection to either backend |
| `A3_STREAM_IDLE_TIMEOUT_SECONDS` | `600` | longest silence inside a cloud reply that has started |
| `A3_TOTAL_DEADLINE_SECONDS` | `95` | total deadline of one proxied call with its failover; at most 100 |
| `A3_FIRST_ATTEMPT_MAX_SECONDS` | `60` | longest first attempt of a turn without a privacy marker; must be below the total deadline |
| `A3_HELPER_SMALL_PROMPT_TOKENS` | `2000` | a helper call with an estimated prompt below this is a small helper call; `0` turns the helper limit off |
| `A3_HELPER_SMALL_LIMIT_SECONDS` | `9` | time a small helper call has until its reply starts; then the caller gets the synthetic reply |
| `A3_PROBE_INTERVAL_SECONDS` | `20` | pause between two health probes of the local model |
| `A3_PROBE_TIMEOUT_SECONDS` | `5` | time one whole health probe may take; at most 5 |
| `A3_PROBE_FAILURE_THRESHOLD` | `2` | consecutive failed probes before local is reported unavailable |
| `A3_PROBE_RETRY_SECONDS` | `3` | pause before the probe that confirms a first failure |
| `A3_TURN_PIN_TTL_SECONDS` | `1800` | how long the route of a user turn is remembered |
| `A3_TURN_PIN_MAX_ENTRIES` | `512` | how many turn routes are remembered |
| `A3_TURN_IDLE_FLUSH_SECONDS` | `300` | time without a call after which a turn that got no final reply is closed in the log by a flush line |
| `A3_SOURCE_TABLE_TTL_SECONDS` | `1800` | how long a session report of the assistant plugin labels the log lines of that session |
| `A3_SOURCE_TABLE_MAX_ENTRIES` | `512` | how many session reports are kept |
| `A3_SIMULATE_429` | `0` | start with the rate-limit simulation on (`1`) or off (`0`) |
| `A3_SIMULATE_429_FLAG_FILE` | (empty) | path of a file whose existence turns the simulation on; empty disables this input |
| `A3_BUILD_ID` | `dev` | label reported by `/health` |
<!-- router-settings:end -->

The local model has two names. `gemma4:e2b-mlx` is the Ollama tag of Gemma 4
E2B that is pulled on the laptop (ADR 0020). `gemma4-a3:e2b-mlx`, the default
of `A3_LOCAL_MODEL`, is a variant created from that tag which adds
`num_ctx 65536` and nothing else. Its recipe is tracked in
`laptop/gemma4-a3-e2b-mlx.Modelfile`; the comment at the top of that file
gives the two commands that create the variant. `ollama show` of both tags,
captured on 2026-11-13 in
`planning/evidence/m1-ollama-show-both-tags-20261113.txt`, reports the same
architecture, parameter count and quantization for both, and `num_ctx 65536`
on the variant only. The capture does not prove which file created the
installed variant: the Modelfile that Ollama prints for it names the variant
itself as its base (ADR 0034 item T3).

Warm-up step on the laptop (ADR 0034 item T4, option A part 2). The first
request after Ollama starts has to load the model; that cold load was measured
at 48.09 s on 2026-11-12. Send one local request after the laptop starts and
before a recording, on the laptop itself, and wait for its reply:

<!-- laptop-warm-up:begin -->
```sh
curl -sS http://127.0.0.1:11434/v1/responses -H 'Content-Type: application/json' -d '{"model":"gemma4-a3:e2b-mlx","input":"Say ready.","stream":false}'
```
<!-- laptop-warm-up:end -->

A JSON reply whose `status` is `completed` means the model is loaded. This command
was written from the request shape the proxy sends; it has not been run as
part of a recorded check, and the laptop gate under recording conditions
(recorder, browser and Telegram open) is still owed.

Keeping the model loaded (ADR 0034 item D6, option B). The proxy sends no
keep-alive field: Ollama accepts one on `/v1/responses` and ignores it (see
"Not built or not decided"). The time the model stays loaded after a request
is the laptop setting `OLLAMA_KEEP_ALIVE`, 60m on the owner's laptop; the
Ollama default is 5 minutes. A per-user launch agent sets it at login. Its
template is `laptop/local.a3.ollama-keepalive.plist.template`, and
`laptop/ollama-keep-alive.md` gives the install steps, the check with
`ollama ps`, and the reboot check that is still owed. The setting takes effect
only when Ollama starts after the launch agent has run.

Deployment configuration, not code defaults:

- The cloud model IDs. The code names no cloud model. The recorded live checks
  ran with `A3_CLOUD_GENERAL_MODEL=gpt-5.6-sol` and
  `A3_CLOUD_REASONING_MODEL=gpt-6.1-sol`
  (`planning/evidence/m1-local-live-checks-20261112.json`). No tracked
  deployment file sets them yet.
- The SOCKS5 proxy for the local route. On the cloud instance the laptop is
  reached through the tailscaled listener with
  `A3_LOCAL_SOCKS5=socks5h://127.0.0.1:1055`; the laptop host name is sent to
  that proxy unresolved. The tests pass this exact value and check that the
  local call and the health probe connect to `127.0.0.1:1055` and that the
  cloud call does not. The real tailscaled path is not exercised before M7.
  Process proxy variables are never read.

### Deadline, health probe and failure behaviour

- Total deadline. One proxied call, including its failover to the other
  backend, has `A3_TOTAL_DEADLINE_SECONDS` (default 95, never above 100) to
  start answering. Each backend wait is cut to the time left, and a watchdog
  closes the backend connection when the deadline passes, so a backend that
  answers every single read in time but never finishes is ended as well. When
  the time is used up the caller gets a normal assistant message saying the
  backends are unavailable, with HTTP 200, and the log gets a `model_call`
  line with `succeeded` false and a `route_result` line with `errorKind`
  `deadline_exceeded`. Limits: for a streamed reply the deadline covers the
  time until the reply starts; a stream that has started is bounded by the
  idle timeout, not by the total deadline. A non-streamed reply is covered
  whole. The name lookup and the TCP connect to a backend are bounded by the
  connect timeout, not by the watchdog.
- Time kept for the failover. On a turn without a privacy marker the first
  attempt may use at most `A3_FIRST_ATTEMPT_MAX_SECONDS` (default 60) to
  start answering; it is then ended like an attempt that ran into the
  deadline, and the other backend is asked. With the defaults that leaves
  35 s for the other backend. A turn with a privacy marker keeps the whole
  deadline for its first attempt; this holds for a marker in the latest or
  in an earlier user message, for helper calls and for the later calls of a
  running turn. (A small helper call has the shorter helper limit described
  below, with or without a marker.) A local attempt that the limit ended does not report local
  unavailable, because the cut says nothing about the local model; the
  health probe and the other local failures decide that as before. So the
  limit adds no case in which private text leaves for the cloud and does not
  make a listed case start earlier, with one exception: a large helper call
  (compression) that carries no marker word in its own input, for example of
  a conversation whose marked message was already summarised away, is cut at
  the limit and sent to the cloud, where it earlier used the whole deadline
  on the local model. Whether helper calls fall under the limit is an agent
  reading of ADR 0034 item D10, not confirmed by the owner. The limit applies only while the other
  backend could be called: with local reported unavailable, or the cloud in
  a cooldown or refused by the rate-limit simulation, the first attempt
  keeps the whole deadline. A value that is not below the total deadline is
  refused and the default is used; when the deadline itself is set to 60 s
  or less and no lower limit is set, no time is reserved, and the proxy
  reports that at start. Limits: the limit applies to a first attempt on
  either backend. A streamed reply must start within the 60 s. A
  non-streamed reply, local or cloud, must be complete within those 60 s,
  because it arrives in one piece; one that would have finished later is
  abandoned although it may already have been under way. In both cases the
  question is asked again of the other backend, which then has 35 s; for a
  non-streamed call that is 35 s for the whole answer. A local model that
  accepts calls and never answers is not reported unavailable by this cut,
  so each turn without a marker waits the 60 s again until a probe or
  another local failure reports it. The 60 s is a proposal accepted by the
  owner, not a measurement (ADR 0034 item D10). That the limit also covers
  a cloud first attempt is the literal reading of that item and has not
  been confirmed separately by the owner. All of it is tested offline
  against fakes only.
- Helper limit. A helper call (rule `auxiliary_task`) whose estimated prompt
  is below `A3_HELPER_SMALL_PROMPT_TOKENS` (default 2000) is a small helper
  call. Its reply must start within `A3_HELPER_SMALL_LIMIT_SECONDS` (default
  9); this limit takes the place of the total deadline for that call. When
  it passes, no further backend is asked and the caller gets the synthetic
  "unavailable" reply with HTTP 200, logged like a call that ran into the
  deadline (`errorKind` `deadline_exceeded`). A helper call at or above the
  threshold keeps the total deadline and the first-attempt limit, as before.
  The limit adds no path to the cloud: the route is chosen as before (local
  if reported available, else cloud), and the failover that already existed,
  the cloud after a local call that failed, only happens while time is left
  inside the limit. With local reported unavailable no local call is made
  and the cloud has the same limit, so a small helper call does not wait
  longer than the limit for a reply to start in either state. A local
  attempt that the helper limit ended does not report local unavailable.
  Limits: as with the total deadline, a streamed reply only has to start
  within the limit; a stream that has started is bounded by the idle
  timeout, so a streamed helper call can return later than 9 s. A
  non-streamed reply must be complete within the limit. A session title
  can therefore read as the "unavailable" message. What Hermes does with
  that reply has not been observed. The numbers 2000 and 9 are proposals
  accepted by the owner, not measurements
  ([ADR 0034](planning/decisions/0034-owner-accepts-adr-0033-recommendations.md)
  item D5). Measured on 2026-11-13 with a warm local model
  (`planning/evidence/m1-m3-laptop-live-checks-20261113.json`): 2 title
  calls of about 270 estimated tokens took 7.03 s and 5.88 s, and 2
  compression calls of 5292 and 6817 estimated tokens took 34.39 s and
  10.33 s. The slower title call leaves 1.97 s of the 9 s; a cold model
  was not measured with the limit. The limit itself is tested offline
  against fakes only and has not been run against the real backends.
- Health probe. The proxy asks Ollama for `/api/tags` every 20 s and treats a
  list without the configured model as down. One probe has 5 s in all (the
  setting allows at most 5) for the connection, the proxy handshake, the
  request and the reply. Local is reported unavailable after 2 consecutive
  failed probes; the confirming probe runs 3 s after the first failure. One
  successful probe reports it available again at once. Worst case from a stop
  to the report: 23 s when the probes fail fast (connection refused), 33 s
  when both probes run into the 5 s timeout. Both are inside the 35 s bound of
  T-ROUTE-19 in a fake-clock test of the probe loop; the 10 live trials of
  T-ROUTE-19 were run with the earlier numbers (30 s, 2 s, 0.5 s) and have
  not been rerun with these, so that check is not claimed as met. Limit: the
  confirmation rides out a failure that is over
  when the confirming probe runs, which is 3 s after a probe that failed
  fast and 8 s to 13 s after the start of a probe that timed out. A longer
  stall of Ollama (the length of the measured one is unknown) is still
  reported as unavailable until the next successful probe. The confirmation
  logic is described in
  [ADR 0031](planning/decisions/0031-probe-confirmation-deadline-scope-and-source-label.md);
  the three numbers were chosen by the owner in
  [ADR 0034](planning/decisions/0034-owner-accepts-adr-0033-recommendations.md)
  item D10.
- Failed local calls. A local model call that fails reports local unavailable
  at once. Two exceptions: a failover call to the local model that only had the
  time the cloud attempt left over and was ended by the total deadline, and a
  first local call that was ended by the first-attempt limit before the total
  deadline. Neither says anything about the local model; reporting it would
  send the next private or simple turn to the cloud. A first local call that
  used up the whole deadline is reported.
- The proxy never restarts or reconfigures Ollama, Tailscale or the network.
  An offline laptop or a missing model only changes the route.
- A cloud HTTP 429 starts a cooldown during which the cloud is not called. A
  cloud HTTP 401 is returned to the caller, which owns the sign-in; the call
  writes a failed `model_call` line with `statusCode` 401 and no
  `route_result` line. What the repeated call does to the log depends on
  where in the turn the 401 came (see "Log lines of a turn"). When no backend
  can answer, the caller gets the same assistant message as above.

### Log lines of a turn

Every line is one JSON object with `ts`, `component`, `kind`, `requestId`,
`source`, `target`, `servedModel`, `reason`, `succeeded` and `latencyMs`. A
user turn writes, under one `requestId` (ADR 0034 item D1, option A):

- 1 `route_decision` line, when the first call of the turn arrives.
- 1 `model_call` line per upstream call, failed attempts included. It carries
  `callIndex` (the position of the call in the turn), `pinned`, `stream`,
  `attempt`, and on an answered call `failover`.
- Exactly 1 `route_result` line. It is written when a reply of the turn
  completed and holds no tool call that the caller has to run; that line has
  `turnFinal` true. A reply that holds such a tool call does not end the turn,
  so the earlier calls of a tool loop write `model_call` lines only. The
  synthetic "unavailable" reply ends the turn as well; its line has target
  `held` and `succeeded` false. That includes the synthetic reply sent after
  an unexpected error inside the proxy: its line has `errorKind`
  `internal_error`, and such a turn can lack a `model_call` line for the
  call that failed.

A JSON (non-streaming) reply counts as completed only when its body says
`"status": "completed"`; an HTTP 200 body without that field does not end
the turn. In a stream the `response.completed` event states it.

On the `route_result` line `target`, `servedModel` and `reason` are those of
the last call, `callIndex` is the number of calls the turn had, `latencyMs`
is the time from the arrival of the first call to the end of the turn (tool
time included), and `failover` is true when any call of the turn was answered
by the other backend. On a line with target `held` (the synthetic message)
`failover` is true when at least one attempt was made, also when no call was
answered and only one backend was tried. A turn whose local first attempt was
ended by the first-attempt limit and was then answered by the cloud is logged
with a reason ending in `_local_unavailable` although local is not reported
unavailable; the failed `model_call` line (errorKind `timeout`) shows the cut.

The item types that count as a tool call for the caller:

<!-- router-client-tool-call-types:begin -->
`apply_patch_call`, `computer_call`, `custom_tool_call`, `function_call`, `local_shell_call`, `shell_call`
<!-- router-client-tool-call-types:end -->

A tool call the backend runs itself inside the reply (`web_search_call`, for
example) does not keep the turn open. This list is the router's own reading
of the Responses API; only `function_call` appears in the captured Hermes
traffic and in the tests against the fakes.

A turn that never gets a final reply is closed by a flush line: a
`route_result` line with `turnFinal` false, `succeeded` false and `errorKind`
`turn_idle_flush`. It is written once the turn has had no call, and none in
flight, for `A3_TURN_IDLE_FLUSH_SECONDS` (default 300). Such turns are: a
caller that went away during a reply, a reply that broke off after it had
started, a cloud HTTP 401 on the first call of a turn, a cloud HTTP 401 on a
later call that the caller did not repeat, and a tool loop the caller
stopped. When the proxy stops it closes every open
turn the same way with `errorKind` `router_stopping`. The flush line is late
by design: it appears up to the idle limit plus 5 s after the last call, out
of time order with the lines of other turns.

A cloud HTTP 401, in detail. On a later call of a turn (after a tool
result) the turn stays open, the repeated call joins it, and the turn ends
with its one line as usual. On the first call of a turn (the usual case of
an expired sign-in) the repeated call is again a first call, so it starts a
new turn with a new `requestId`. One user request then shows 2 `requestId`
values and 2 `route_result` lines: the second turn has its normal line, and
the first is closed by the flush line, `succeeded` false, `errorKind`
`turn_idle_flush`, about the idle limit later. No line names the 401 as the
reason on a `route_result`; the `model_call` line with `statusCode` 401
under the first `requestId` is the record of it.

How a turn is recognised. The `requestId` is created by the first call of a
turn and stored under a key made of the `session_id` header, the call family
(main or helper) and the input items up to and including the latest user
message. A later call of the turn adds items only after that message, so it
has the same key and joins the turn. A helper call (title generation and the
like) has its own key, so each one is a turn of its own with its own 3 lines.
Known limits of this rule:

- A first call (nothing after the latest user message) always starts a new
  turn. When the caller repeats a first call, the repeat gets a new
  `requestId`, its own `route_decision` and its own `route_result`. If the
  earlier call did not end its turn (a reply that broke off, a cloud HTTP
  401), the earlier turn is closed by the flush line. If the earlier call did
  end its turn (a completed reply that the caller sends again, for example a
  retry of an empty reply), one user turn shows 2 `route_result` lines with
  `turnFinal` true under 2 `requestId` values. The proxy does not merge the
  two; whether Hermes repeats a first call this way is not verified.
- When the remembered key is lost in the middle of a turn (proxy restart,
  `A3_TURN_PIN_TTL_SECONDS`, `A3_TURN_PIN_MAX_ENTRIES`), or the caller rewrites
  the earlier items in the middle of a turn, the next call starts a new turn
  and the earlier one is closed by the flush line. Whether Hermes rewrites
  earlier items in the middle of a turn (context compression) is not measured.
- Two conversations that send the same session id (or none) and the same
  items up to the latest user message share one key while both run.
- A tool that runs longer than the idle limit: the turn is flushed while the
  tool runs, and its later calls write `model_call` lines only.
- A later call (items after the latest user message) that arrives after its
  turn was closed, by a final reply or by a flush, writes its `model_call`
  line under the same `requestId` and no second `route_result`; `/health`
  counts it as `calls_after_turn_closed`. The `route_result` line of that
  turn then describes the earlier reply. This holds only for a call with
  items after the latest user message (a summary call at the iteration limit
  after tool rounds would be one). A call with the same input as the first
  call falls under the first limit above and starts a second turn. Whether
  Hermes sends either kind of call after a reply without a tool call is not
  verified.
- A call that arrives while the proxy stops: a turn registered during the
  stop is closed with `router_stopping` right away. A request that the
  stopping process never finishes reading, or a process that is killed
  rather than stopped, leaves no line.
- A caller that went away is only noticed when writing to it fails. A short
  reply can be written whole to a closed connection; that turn is then logged
  as final.

All of this is tested offline against the fakes. It has not been observed with
a real Hermes tool loop, and T-ROUTE-18 (the log command on the deployed
instance) is a later check.

### Log source labels

The `source` field of a log line is found in two steps (ADR 0034 item D8,
source option S1). The log field `sourceBy` on the `route_decision` line says
which step gave the label.

<!-- source-label-steps:begin -->
- `plugin`: the assistant plugin reported the platform of this session, and the report has not expired; the label is the reported platform name
- `prefix`: no report; the label comes from the Hermes `session_id` header prefix
- `shape`: a helper call, recognised by its shape; the label is `auxiliary`
- `none`: no report and no known prefix; the label is `unknown`
<!-- source-label-steps:end -->

The prefix rule is the fallback and is unchanged: `api-` is logged as
`api_server`, `local-` as `cli_or_cron`, a helper call as `auxiliary`, anything
else as `unknown`. Command-line turns and cron jobs both arrive with a `local-`
session id (measured 2026-11-12, 9 of 9 cron requests), so the prefix alone
gives a combined label. The Telegram prefix has not been measured.

The report comes from the `a3_assistant` plugin
(`a3_assistant/source_report.py`). Hermes calls two observer hooks immediately
before a model request, and the plugin registers both with
`ctx.register_hook`:

- `pre_api_request` (main agent calls) passes `session_id` and `platform`. The
  plugin posts `{"kind": "session", "session_id": ..., "platform": ...}`.
- `pre_auxiliary_call` (title, compression and other helper calls) passes
  `aux_task`. The plugin posts `{"kind": "helper", "task": ...}`.

Both go to `POST /admin/source` on the proxy:

<!-- source-report-endpoint:begin -->
- The endpoint is behind the admin gate described under "The admin gate": a loopback peer, no forwarding header, no `Origin` header, exactly one `Host` header that names `localhost`, `127.0.0.0/8` or `[::1]`, one plain `Content-Length`, and 5 s in all for the body.
- In addition the connection must have come in on a loopback address of the host, so a proxy that listens on every address still serves this endpoint on loopback only; any other request gets HTTP 403 and its body is not read.
- A request that carries an `Origin` header gets HTTP 403, and one whose `Content-Type` is not `application/json` gets HTTP 415, both with the body unread. A web page open in a browser on the host sends the first on a cross-origin `POST` and cannot send the second without a preflight request, which the proxy does not answer with a permission.
- A body above 4096 bytes gets HTTP 413; a body that is not one of the two reports gets HTTP 400.
- A session report is stored under the SHA-256 of the session id, not under the id, for `A3_SOURCE_TABLE_TTL_SECONDS` (default 1800 s, counted from the latest report of that session) and in a table of at most `A3_SOURCE_TABLE_MAX_ENTRIES` (default 512) sessions; the oldest report is dropped first.
- A platform name must be a lower-case identifier of at most 32 characters and cannot be one of the fallback labels `auxiliary`, `cli_or_cron` and `unknown`.
- A helper report waits at most 15 s, among at most 32. A helper request takes the oldest waiting report away, and its `route_decision` line carries the task name as `helperTask` only when exactly one report was waiting.
- A report writes no log line. The session id is not written to the log, to `/health` or to `/admin/state`; `/admin/state` shows the two counts under `sourceTable`.
- A report carries no credential, so any process on the host that can open a loopback connection can post one. A report only sets the `source` and `helperTask` labels of log lines; no routing rule reads either, and an offline test on fake backends shows the upstream request and the reply unchanged whatever is reported. The labels themselves are not protected: the last report for a session wins, a process that keeps posting holds the label on most lines, and `sourceBy: plugin` means "a process on this host reported this platform", not proof of where a turn came from. No shared secret is built.
- `/admin/state` shows four counts under `sourceTallies`: `sessionsRelabeled`, `sessionsEvicted`, `helpersDropped` and `helpersAmbiguous`. A growing relabel count says that two senders disagree about a session, or that a session moved to another platform; it does not say which label was true.
<!-- source-report-endpoint:end -->

The label is fixed by the first call of a user turn; later calls of the turn
keep it. A helper call keeps the source `auxiliary` whatever was reported.

The plugin side is off until its address is set. A proxy that is down or
healthy does not hold up a model request; one that hangs or answers slowly
holds up one request by the time limit below, and then none for the pause:

<!-- source-report-plugin:begin -->
- `A3_ROUTER_SOURCE_URL` is the address of the endpoint, for example `http://127.0.0.1:8791/admin/source`. Without it the plugin sends nothing and every label comes from the prefix rule.
- Only a plain `http` address with a port on `127.0.0.0/8`, `::1` or `localhost` is used; any other value turns the reports off. The name `localhost` is connected to only where it resolves to a loopback address.
- `A3_ROUTER_SOURCE_TIMEOUT_SECONDS` (default 0.25, kept between 0.05 and 2) is the time one report may take in all: connecting, sending and waiting for the reply head. The time left is checked again before every read, so a proxy that answers slowly but steadily is cut off at the same limit. The reply body is not read.
- After a report that ran out of time, no report is tried for 5 s. A proxy that is down refuses the connection at once, so no pause is needed for it.
- Every error is swallowed and the hook returns nothing. Only the session id, the platform name and the helper task name are sent.
<!-- source-report-plugin:end -->

What this does not show yet:

- It is tested offline only: the table, the endpoint and the plugin hooks
  against fakes, and the plugin hooks against the proxy in one process. No
  real Hermes session has run with the hooks registered, so it is not verified
  that the report reaches the proxy before the request in cron and Telegram
  sessions, nor which platform names Hermes reports there.
- T-ROUTE-23 (9 of 9 turns plus 1 run-now job with the correct source) needs
  that live run and the Telegram bot; it is not met. A missed or late report
  shows as `cli_or_cron` or `unknown` on that line.
- A helper call has no session id on the wire, so its task name is matched by
  arrival order. With two helper calls in flight neither is named. A helper
  call that Hermes sends to another provider leaves a report that waits up to
  15 s and could name the next helper request.
- Hermes also writes a line `Platform: ...` into the instructions of every
  main request (measured 2026-11-13). The proxy does not read it; whether it
  replaces or backs up the plugin report is an open question for the owner.
- `A3_ROUTER_SOURCE_URL` is not set in any tracked deployment configuration;
  none exists yet (M7).
- The `cron` and `trigger: run_now` clause of T-PRO-12 is amended by ADR 0034
  item D8: the run-now mark is to be logged by the operator path itself, with
  the job name and `trigger: run_now`. That operator path is built and tested
  offline only (see "Run-now operator endpoint" below); no live trigger has
  been made, and the amendment is a disclosed re-decision, not a pass.

### Not built or not decided

- A second cloud provider (NVIDIA NIM), item D2 of ADR 0034, is not built in
  this proxy yet.
- Helper calls at or above `A3_HELPER_SMALL_PROMPT_TOKENS` (compression, by
  the measured sizes) have no time limit of their own: a local model that
  accepts the call and answers slowly, or a slow cloud, is bounded only by
  the first-attempt limit and the total deadline. The clause "return within
  10 s" of T-ROUTE-10 as first written was missed (compression calls of
  34.39 s and 10.33 s). ADR 0034 item D5 amends it to the helper limit
  above for small helper calls only; that is a disclosed re-decision, not a
  pass. With local reported unavailable no local call is made, and a local
  model that cannot be reached costs the connect timeout (each step of the
  SOCKS5 handshake has that long) before the cloud is asked.
- The proxy sends no keep-alive field to Ollama (ADR 0034 item D6, option
  B). A request field was tested on 2026-11-13: Ollama 0.40.16 answered HTTP
  200 and ignored it on `/v1/responses`, with `"45m"` and with `1800`; the
  expiry stayed at the server value of 60 minutes
  (`planning/evidence/m2-adr0034-keep-alive-field-20261113.json`).
  How long the model stays loaded is therefore set on the laptop, by
  `OLLAMA_KEEP_ALIVE`; see "Keeping the model loaded" above. That setting is
  not verified across a restart of the laptop.
- Two compression helper calls were
  captured live on 2026-11-13; the offline tests use the title shape only,
  with a long input for the large case.

## Run-now operator endpoint

`src/a3_operator` starts one named cron job out of schedule without a chat
message (ADR 0034 item D8, option R2 of ADR 0033; candidate 2 of T-PRO-12). It
is standard library only. It forwards to the job-run route of the Hermes API
server on loopback, `POST /api/jobs/{job_id}/run`. In the pinned Hermes source
(v0.22.7) that route is registered in `gateway/platforms/api_server.py` line
1587 and handled at lines 3435 to 3454; it checks the bearer key
`API_SERVER_KEY` (lines 1413 to 1435), accepts a job id of 12 lowercase
hexadecimal characters only (lines 3278 and 3299 to 3303), and calls
`trigger_job` (`cron/jobs.py` lines 2227 to 2250), documented there as
"Schedule a job for the next tick".

Start it on loopback:

```sh
PYTHONPATH=src python3 -m a3_operator
```

<!-- run-now-request:begin -->
- Request: `POST /operator/run-now` with `Content-Type: application/json`,
  `Authorization: Bearer <operator key>` and a body that is exactly
  `{"job": "<name>"}`, at most 1024 bytes. Any other field, a request with an
  `Origin` header, and any other media type are refused. The scheme name
  `Bearer` is matched without regard to case; the key is matched exactly.
- The operator key is read from `A3_OPERATOR_KEY` at call time and is taken
  from the `Authorization` header only. It must have at least 32 characters
  and must differ from the Hermes API key; otherwise every request that
  reaches the key check gets HTTP 503 (a request refused for its path,
  method, `Origin` header or media type, or by the loopback server itself,
  keeps that reply). White space around either key is not part of the key, and both rules
  apply to the keys without it. When `A3_OPERATOR_KEY` has white space
  around it, the start command says so in one line on standard error,
  without the key, and the server runs with the key without the white space.
  The comparison is constant time, over SHA-256 digests of both sides.
- The name must be on the allow-list `A3_RUN_NOW_JOBS`, which maps each name
  to a Hermes job id. Only that id goes to Hermes, with the Hermes key from
  `API_SERVER_KEY`. The forwarded request has no body, so no prompt text and
  nothing else from the caller reaches Hermes. A redirect is not followed and
  the Hermes reply body is not passed on.
- Requests with a valid key are rate limited, whatever their outcome. A
  request with a wrong key is refused before the limit and does not count.
  A request with the right key that is inside the rate limit is called
  admitted below; an answered request is any request that gets a reply.
- One JSON line per admitted request on standard output, always. An accepted
  request is `"kind":"run_now"` with `job`, `"source":"cron"`,
  `"trigger":"run_now"` and `"outcome":"enqueued"`. A request that was sent
  to Hermes and got no usable answer is `"kind":"run_now_unconfirmed"` with
  `"outcome":"unknown"` and a `reason`: the job may have been scheduled, so
  look at the job in Hermes before sending the request again. Every other
  line is `"kind":"run_now_refused"` with a `reason`. Only the accepted line
  has `source` and `trigger`; a refused name is not written. No key and no
  request text is logged.
- A request that is answered but not admitted costs its caller nothing, so
  its lines are limited. These are: no key or a wrong key, another path or
  method, an `Origin` header, another media type, no usable operator key, a
  request above the rate limit, and every request the loopback server
  refuses itself (next item). The first 20 of them in each 60 s are written
  one line each. The next one writes one line with
  `"reason":"refusal_lines_paused"` and `windowStarted`, and the rest of
  that 60 s are counted, not written. The counts are written as one line
  with `"reason":"refusals_not_written"`: `count`, `byReason` (one count for
  each status and word), and the time span the counts belong to,
  `windowStarted` (the first refusal of that 60 s) and `windowEnded` (the
  end of that 60 s, or the stop of the server when that is earlier). That
  line is written when the next line of any kind is written after the 60 s,
  or when the server is stopped with SIGTERM or SIGINT, so its own `ts` can
  be much later than the refusals it counts. If the process is killed first,
  the counts are lost. The two lines stand for no single request and have no
  `statusCode`. Each such 60 s therefore adds at most 22 lines from callers
  that were not admitted: 20 in full, the pause line and the count line.
- The loopback server refuses some requests itself, with the same JSON reply
  and a line: a request of more than 16 KiB in all (request line, headers
  and body), a body announced above 1024 bytes, a `Transfer-Encoding`
  header, a body shorter than announced, an unknown method, a request line
  that is not HTTP, and a POST whose `Host` header names anything but
  `localhost` or a literal loopback address (every `Host` header when there
  are several; a request without one is accepted). One time limit of 10 s
  covers the whole request: request line, headers and body together. A body
  that has not arrived by then gets HTTP 400 and a line. A connection that
  sends nothing, or is reset or reaches the time limit before its request
  line and headers have arrived, gets no reply and no line; a reset during
  the body is a body shorter than announced. A request line of two words
  (no HTTP version) is answered like any other: HTTP 405 for a GET and
  HTTP 400 for another method. At most 16 connections
  are served at a time; a further one is closed without a reply and gets a
  line with `"reason":"connection_limit"` and `"statusCode":null`. A defect
  of the server while it serves a connection is a line with
  `"reason":"internal_error"`, `"statusCode":null` and `errorType`. These
  lines are limited as in the item above, and the server writes nothing to
  standard error for a request or a broken connection.
- A reply to `HEAD` has the headers of the reply and no body.
<!-- run-now-request:end -->

Example. The shell takes the key from its environment, so the key is not
typed and is not shown in the terminal; it is still an argument of the `curl`
process while that runs:

```sh
curl -sS -X POST -H "Authorization: Bearer $A3_OPERATOR_KEY" -H "Content-Type: application/json" -d '{"job": "briefing"}' http://127.0.0.1:8792/operator/run-now
```

<!-- run-now-replies:begin -->
| Status | Word in the body | Meaning |
| --- | --- | --- |
| 202 | `enqueued` | Hermes answered 200 with a job object |
| 400 | `invalid_request` | The body is not exactly one job name; on the loopback server also a request of more than 16 KiB in all, a request that is not HTTP, a `Transfer-Encoding` header, and a body that is shorter than announced or has not arrived inside the time limit |
| 401 | `invalid_operator_key` | Missing or wrong operator key |
| 403 | `browser_request_refused` | The request has an `Origin` header; on the loopback server also a POST whose `Host` header does not name loopback |
| 404 | `not_found` | Another path |
| 404 | `unknown_job` | The name is not on the allow-list |
| 405 | `method_not_allowed` | Not a POST, unknown methods included |
| 413 | `invalid_request` | A body announced above 1024 bytes; it is not read (loopback server only) |
| 415 | `json_required` | Media type is not `application/json` |
| 429 | `rate_limited` | Above the limit; `Retry-After` gives the seconds |
| 500 | `internal_error` | A defect of the endpoint, not of Hermes; when the body names a `job` the forward had started and the outcome is unknown |
| 502 | `hermes_refused` | Hermes answered another status, given as `hermesStatus` |
| 502 | `hermes_reply_unreadable` | Hermes answered 200 without a job object, or not HTTP; the job may have been scheduled |
| 503 | `operator_key_not_configured` | No usable operator key is set: it is missing, shorter than 32 characters, or equal to the Hermes key |
| 503 | `hermes_key_not_configured` | `API_SERVER_KEY` is not set, or has a control character or a character outside ASCII; nothing is sent |
| 503 | `hermes_unavailable` | No connection to Hermes could be made; nothing was sent |
| 504 | `hermes_no_reply` | The request was sent and no complete reply came inside the time limit, or the connection broke; the job may have been scheduled |
<!-- run-now-replies:end -->

Settings (environment variables; an unusable value is reported on standard
error and replaced by its default, and never stops the start):

<!-- run-now-settings:begin -->
| Variable | Default | Meaning |
| --- | --- | --- |
| `A3_OPERATOR_HOST` | `127.0.0.1` | Listen address; only a literal loopback address is accepted |
| `A3_OPERATOR_PORT` | `8792` | Listen port |
| `A3_HERMES_API_BASE_URL` | `http://127.0.0.1:8081` | Hermes API server; only `http` to a literal loopback address and port |
| `A3_RUN_NOW_JOBS` | `(empty)` | Allow-list, `name=jobid` pairs separated by commas; empty allows no job |
| `A3_RUN_NOW_MAX_PER_WINDOW` | `6` | Requests with a valid key allowed per window |
| `A3_RUN_NOW_WINDOW_SECONDS` | `60` | Length of the window |
| `A3_RUN_NOW_HERMES_TIMEOUT_SECONDS` | `5` | One limit for the whole exchange with Hermes (at most 30) |
<!-- run-now-settings:end -->

<!-- run-now-limits:begin -->
What this does not show yet:

- No live trigger has been made. The tests run against a fake Hermes API
  server on 127.0.0.1; no real Hermes process, no cron job and no Telegram
  delivery was involved. The 3 of 3 triggers of T-PRO-12 need the bot and are
  not met.
- Whether a job started through this route runs at once or waits for the next
  scheduler tick is not measured.
- The endpoint is not mounted in the web UI, which does not exist yet (M7).
  The web UI can mount it by calling `RunNowEndpoint.handle(method, path,
  headers, body)`; until then it is reachable on loopback only, so there is
  no operator path from outside the instance.
- The job ids of the briefing and the recap do not exist yet (M6), so no
  tracked configuration sets `A3_RUN_NOW_JOBS`, and no secret named
  `A3_OPERATOR_KEY` has been created.
- The security review of this endpoint (M4) was made offline, against test
  doubles on 127.0.0.1 (`tests/test_run_now_security.py`). No browser was
  driven and no timing was measured: the `Origin` and `Host` rules rest on
  how browsers are documented to send those headers, and the constant-time
  comparison is read from the code.
- The rate limit is one counter for all callers and is held in memory; it
  starts empty after a restart. The counts for the `refusals_not_written`
  line are held in memory too.
- Wrong keys are not slowed down, because a limit on them would let a caller
  without the key lock the operator out. Only the length of the operator key
  is checked, so it must be random: 32 random bytes written in hexadecimal
  are enough.
- A local process that holds 16 connections open keeps the operator out for
  as long as it does so; each connection closed for that reason is counted
  in the log.
- The size, time, connection and `Host` rules belong to the loopback server.
  `RunNowEndpoint.handle` has none of them, so a web UI that mounts it must
  bring its own (M7).
- In the pinned Hermes source `trigger_job` also sets `enabled` to true and
  clears the paused state (`cron/jobs.py` lines 2240 to 2244), so a run-now
  request for a paused job puts that job back on its schedule. This is read
  from source and is not observed; the endpoint does not look at the state
  of a job first.
- A scheduled run and a run started here cannot be told apart in the routing
  log; the run-now mark is the line of this endpoint only.
- A run that Hermes started after a request logged as `run_now_unconfirmed`
  has no run-now mark. For that run the amended T-PRO-12 clause (the operator
  path logs the mark) is not met; the endpoint does not ask Hermes afterwards
  whether the job ran. Sending the request again can schedule the job a second
  time.
- A complete Hermes reply is recognised by its `Content-Length` header. A
  reply without one (for example chunked) is read until Hermes closes the
  connection or the time limit ends. Which of the two the real Hermes server
  does is read from source and is not observed.
<!-- run-now-limits:end -->

## State persistence

`src/a3_state` keeps the durable part of the Hermes home (`HERMES_HOME`) in a
Cloud Storage bucket, so that memory, sessions, cron state and the sign-in
state survive a restart of the instance. It uses the Python standard library
only. The design is recorded in
[ADR 0050](planning/decisions/0050-state-sync-design.md), which refines ADR
0011.

Everything in this section is built and tested offline against test doubles
(an in-memory bucket and a loopback HTTP server that imitates the Cloud
Storage JSON API). No command here has run against a real bucket, with the
metadata token of an instance, on Linux, or in CI. No tracked boot script or
deployment file calls these commands yet; that is owed at M7, and the deployed
drills at M8.

### Commands

From this directory:

```sh
PYTHONPATH=src python3 -m a3_state restore
PYTHONPATH=src python3 -m a3_state seed [--profile-dir DIR]
PYTHONPATH=src python3 -m a3_state sync
PYTHONPATH=src python3 -m a3_state register [--timezone TZ]
PYTHONPATH=src python3 -m a3_state snapshot [--timeout SECONDS]
PYTHONPATH=src python3 -m a3_state marker claim --job J --slot S [--on-unconfirmed skip|redeliver]
PYTHONPATH=src python3 -m a3_state marker confirm --job J --slot S
PYTHONPATH=src python3 -m a3_state status
```

| Command | What it does |
| --- | --- |
| `restore` | Installs the newest complete snapshot into the home. Run before the gateway starts. |
| `seed` | Copies the profile files into the home, each only where it is absent. |
| `sync` | The long-running daemon and the only bucket writer; runs until SIGTERM or SIGINT. It also hosts the marker service. |
| `register` | Makes the Hermes cron store hold one job for each of the names `a3-briefing`, `a3-recap` and `a3-watcher`. It needs the Hermes `cron.jobs` module; where that cannot be imported it reports and changes nothing. The schedules and prompts in the code are placeholders until M6. |
| `snapshot` | Asks the running daemon for a snapshot now. It never writes to the bucket itself. |
| `marker claim`, `marker confirm` | For a cron script gate: asks the daemon to claim or confirm the delivery marker of one job slot and prints one JSON line with the `decision` (`deliver`, `skip` or `deliver_degraded`). |
| `status` | Prints the settings problems, whether a bucket is configured, the prefix, the home and runtime paths, whether the daemon answers, and whether it is blocked. No secrets. |

Boot order planned for M7 (ADR 0050 point 1): `restore`, then `seed`, then the
`sync` daemon, then the Hermes gateway. The restore runs first so that the
seed fills in only what the restore did not bring back, and both run before
Hermes can write its own default files. This order is not exercised by any
tracked boot script yet.

### What a snapshot holds

The snapshot set is an allowlist relative to the home (`src/a3_state/policy.py`;
ADR 0050 point 3): `SOUL.md`, `auth.json`, the two memory files, the cron job
store, the session index, the channel files, everything under `plugin-data/`,
the pairing directories and `pending/`, and the SQLite files, which are copied
with the SQLite backup API and checked with `PRAGMA integrity_check`. Never in
the set: `config.yaml`, `.env`, `plugins/`, `skills/`, `scripts/`, `hooks/`,
`logs/`, caches, lock files, SQLite sidecars, temporary files and symbolic
links. Files outside the home (the Tailscale node state is the intended use)
are added by name with `A3_STATE_EXTRA_FILES`.

Content is stored as blobs named by their SHA-256 under the prefix, and the
manifest of a snapshot is written last, so a snapshot without a manifest is
incomplete and is never restored. The daemon polls a fingerprint of the set
and takes a snapshot after a change, no sooner than the minimum interval after
the last attempt; a change of `auth.json` or of an extra file is copied at
once. On SIGTERM one final snapshot is taken if anything changed, bounded by
the shutdown timeout. State changed after the last snapshot and before an
abrupt kill is lost.

### Degrade and report

- Every command prints JSON log lines on standard output and returns 0,
  whatever is missing or broken (bucket, files, settings, daemon). Only an
  invalid command line returns 2.
- A setting that cannot be used is replaced by its default and reported in a
  `config` log line by `restore`, `sync` and `status`. The value itself is
  never echoed.
- With no bucket configured, or a bucket that does not answer, `restore` logs
  `no snapshot restored` with the reason and the boot continues with the local
  state. A bucket that does not answer is retried for at most
  `A3_STATE_RESTORE_WAIT_SECONDS`; a bad snapshot (no or an invalid manifest,
  a missing blob, a wrong checksum, a broken database) is skipped and the next
  older one is tried.
- A snapshot attempt that fails stays queued and is retried with a growing
  wait, never longer than `A3_STATE_MAX_INTERVAL_SECONDS`; a failure never
  stops the daemon, and an unavailable bucket never blocks its exit. A file
  that could not be captured is retried and the snapshot is reported as
  `partial`.
- A marker claim that cannot reach the daemon or the bucket answers
  `deliver_degraded`: the job delivers once and the missing duplicate
  protection is reported. That protection then holds inside one container
  only.

### Writer gate and the blocked state

The daemon writes a snapshot only when the home descends from the newest
complete snapshot in the bucket (ADR 0050 point 8). `restore` leaves its
outcome in `restore-result.json` in the runtime directory, and the daemon
reads it before its first snapshot and lists the bucket. While the bucket
holds a complete snapshot that is newer than the one this home descends from,
and that restore did not find unusable, the daemon is blocked:

- it writes no snapshot and prunes nothing, also on a `snapshot` request and
  for the final snapshot at shutdown;
- it logs `snapshot_blocked` with the reason `restore_not_applied`, the
  blocking snapshot id, and the restore outcome in `error`;
- `status` shows `blocked` true with the `reason`;
- marker claims keep working.

A missing or unreadable restore record is treated like a failed restore. The
check is repeated at every attempt, and the block ends by itself when the
bucket holds no such snapshot. The reason for the gate: a home that was seeded
after a failed restore would otherwise become the newest snapshot and replace
the learned memory. The cost: a boot whose restore could not read the newest
snapshot runs with older or seed state and saves nothing until it is
unblocked or restarted. Alerting on that state is owed at M7.

### State settings

Every setting is an environment variable. The defaults live in `DEFAULTS` in
`src/a3_state/config.py`.

| Variable | Default | Meaning |
| --- | --- | --- |
| `A3_STATE_BUCKET` | (empty) | bucket name, with or without a leading `gs://`; empty falls back to `GCS_BUCKET` |
| `GCS_BUCKET` | (empty) | bucket name used when `A3_STATE_BUCKET` is empty; with both empty no bucket is configured and every bucket operation degrades and reports |
| `A3_STATE_PREFIX` | `state` | object prefix inside the bucket |
| `HERMES_HOME` | (empty) | the Hermes home; empty means `.hermes` in the home directory of the process user |
| `A3_STATE_RUNTIME_DIR` | (empty) | directory for the SQLite spool, the marker socket and the restore record; empty means `a3-state` in the system temporary directory; a directory inside the Hermes home is refused |
| `A3_STATE_POLL_SECONDS` | `2` | pause between two fingerprint polls of the snapshot set (0.01 to 3600) |
| `A3_STATE_MIN_INTERVAL_SECONDS` | `15` | shortest time between two snapshot attempts (0 to 86400) |
| `A3_STATE_MAX_INTERVAL_SECONDS` | `300` | longest wait before a failed snapshot is retried; raised to the minimum interval when below it |
| `A3_STATE_SHUTDOWN_TIMEOUT_SECONDS` | `30` | time the final snapshot may take at stop (0.1 to 600) |
| `A3_STATE_RESTORE_WAIT_SECONDS` | `60` | how long `restore` keeps retrying a bucket that does not answer; `0` means no retry (at most 3600) |
| `A3_STATE_HTTP_TIMEOUT_SECONDS` | `20` | timeout of one bucket HTTP call (0.1 to 600) |
| `A3_STATE_KEEP_SNAPSHOTS` | `20` | complete snapshots kept by retention (1 to 10000) |
| `A3_STATE_EXTRA_FILES` | (empty) | files outside the home to include, as `name=/absolute/path` pairs separated by commas; an entry inside the home is ignored |
| `A3_STATE_GCS_ENDPOINT` | `https://storage.googleapis.com` | storage endpoint; only the default or an `http` loopback URL (tests) is accepted |
| `A3_STATE_METADATA_ENDPOINT` | `http://metadata.google.internal` | metadata endpoint that issues the access token; only the default or an `http` loopback URL (tests) is accepted |

`A3_PROFILE_DIR` (default: the `profile/` directory of this assignment) is
read by `seed` only, in `src/a3_state/seed.py`; the `--profile-dir` option
takes precedence over it.

No setting holds a credential. The access token comes from the metadata
endpoint and is cached in memory only. No tracked deployment configuration
sets any of these variables yet (M7).

### What this does not show yet

- The real Cloud Storage precondition behaviour (create-only objects), the
  metadata token and a Linux run are unverified until M7 and CI.
- The kill-and-restore drill, the single-writer check and the 0-duplicate
  marker check on the deployed instance are owed at M8.
- The size and cost of the uploads are unmeasured. `state.db` is read whole
  into memory for each upload.
- M6 replaced the placeholder jobs with the real schedules and prompts (see
  "Proactive features" below). The proactive jobs claim their markers in the
  plugin; a claim left without a done mark is delivered again once as a
  logged catch-up (ADR 0060 point 4).

## Memory source plugin

`a3_memory/` is a second Hermes plugin, standard library only
([ADR 0051](planning/decisions/0051-memory-source-plugin.md)). The built-in
Hermes `memory` tool stores an entry as plain text with no field for a
platform, so this plugin keeps a side ledger that says where each entry was
told.

- It registers the hooks `on_session_start`, `pre_llm_call` and
  `post_tool_call`, and one tool, `memory_sources`, in the toolset
  `a3_memory`.
- After a successful `memory` tool call it appends one record per operation
  to `plugin-data/a3_memory/memory_sources.jsonl` under `HERMES_HOME`, which
  is in the snapshot set. A record holds the UTC time, the normalised
  platform (`telegram`, `web_ui`, `cli`, `cron`, or a reduced form of another
  name), a hash of the session id, the target, the action and the SHA-256 of
  the entry text. It holds no entry text.
- `memory_sources` takes an optional `query` and returns, for the matching
  entries of the current memory files, a short label, the platform and the
  date. An entry with no record is reported as unknown.
- `pre_llm_call` adds a short fenced block that lists the memory entries saved
  since the session was first seen, with their platform.
  `A3_MEMORY_SOURCES_CONTEXT` set to `off`, `0`, `false` or `no` turns that
  block off; unset or any other value leaves it on. It is the only setting
  the plugin has besides `HERMES_HOME`.
- No hook raises into a turn; a registration that fails is skipped.

Installation, owed at M7 and not done in any tracked configuration: copy the
directory to `plugins/a3_memory` under `HERMES_HOME`, list `a3_memory` in
`plugins.enabled`, and list the toolset `a3_memory` for every platform in
`platform_toolsets`. Without the last step the tool does not exist for the
model. `plugins/` is not in the snapshot set, so the plugin comes from the
image and never from the bucket.

What this does not show yet: the plugin was tested with a fake plugin context
only (`tests/test_memory_sources.py`). It has not been loaded by a Hermes
gateway; the hook names and their arguments were read from the Hermes v0.22.7
source and not observed. The deployed part of T-MEM-07 (a fact told on
Telegram, recalled in the web UI with Telegram named) is owed at M8 and is
not met.

## Personalization profile and synthetic-data scan

`profile/` holds the Personalization Profile: `SOUL.md` (the persona),
`memories/USER.md` and `memories/MEMORY.md` (one entry each), `PROBES.md` (the
three probe questions with the phrase that supports each answer) and a
[README](profile/README.md) with the details. Every person, institute, town
and project in these files is invented
([ADR 0052](planning/decisions/0052-profile-and-offline-parts-of-m5-checks.md)).
`python -m a3_state seed` installs the three installed files into the home,
each only where it is absent, so a learned or restored memory file is never
replaced. `tests/test_profile.py` checks the files mechanically. The three
probes have not been asked of a deployed agent; that part of T-MEM-05 is owed
at M8.

`tests/test_synthetic_data.py` is the offline half of T-SEC-14. It walks every
text file under this directory and reports a mail address outside the
reserved example domains, an address at the university domain or at a
personal mail provider, a phone-shaped number outside the fictional range, a
home-directory path, and the login name of whoever runs the test. The
login-name rule runs only in a development checkout. The scan walks untracked
files as well, so a local `.env` that holds a real address fails it. Run it
alone with:

```sh
uv run --frozen pytest -q tests/test_synthetic_data.py
```

The review half of T-SEC-14 is not automated. `planning/ACCOUNT_INVENTORY.md`
lists the connected accounts by role and has open rows that need the owner;
that half is owed at M10. By owner decision
([ADR 0053](planning/decisions/0053-owner-accepts-m5-check-split.md)) T-MEM-05,
T-MEM-07 and T-SEC-14 are judged in M5 on their offline part only; the
deferred parts are not passed.

## Proactive features

M6 adds the morning briefing, the evening recap, the alert watcher, three
calendar intelligence tools and two ledgers to the plugin `a3_assistant`
(`a3_assistant/proactive.py` and the modules it calls). The design is recorded
in [ADR 0060](planning/decisions/0060-m6-proactive-design.md); the readings
that the owner accepted in ADR 0062 are in
[ADR 0061](planning/decisions/0061-m6-readings-for-the-owner.md).

Everything in this section is built and tested offline: with test doubles, and
on the pinned Hermes in a throwaway home with a dummy model and a fake Google
service (`scripts/m6_cron_check.py`). Nothing has run against the real test
accounts, on Telegram or on a deployed instance; those checks belong to M8.

### What runs and where it is delivered

| Job | Schedule (local time, `A3_TIMEZONE`) | Delivers |
| --- | --- | --- |
| `a3-briefing` | daily at `A3_BRIEFING_TIME` (08:00) | today's events and the free blocks of 30 minutes or more inside working hours (a briefing made later in the day lists only what is left, from the next quarter hour; after working hours it says none is left), the forecast for `A3_DEFAULT_LOCATION`, up to 5 unread or starred messages with one-line summaries, deadlines from the `deadline-radar` skill; news only when `A3_BRIEFING_NEWS` is on |
| `a3-recap` | daily at `A3_RECAP_TIME` (18:00) | requests handled today by channel and by task, the drafts and send approvals waiting for the owner, briefings and alerts delivered, background checks counted apart, tomorrow's early meetings and deadlines |
| `a3-watcher` | every 5 minutes | meeting alerts 30 minutes ahead with context and a preparation offer, catch-up alerts, "new event detected" notices, urgent and unanswered time-sensitive mail, deadline alerts; nothing when nothing changed |

- Delivery: the owner's Telegram chat (`A3_OWNER_TELEGRAM_CHAT_ID`), or the
  Telegram home channel when that is unset.
- Event-driven claim: alerts come from cron-invoked polling every 5 minutes.
  This assignment counts that as event driven (ADR 0009); the interval is part
  of the claim. An event created inside the 30-minute window gets an alert at
  the next poll.
- How the text is made: the plugin's `pre_llm_call` hook runs the job in code
  and hands Hermes the finished text, so a proactive run makes no model call
  and no model reads the mailbox in a background run. A poll with nothing new
  answers with a sentence that starts with `[SILENT]`, which Hermes records as
  a successful run with nothing to send.
- No tools for the jobs: every job is registered with an empty tool list
  (Hermes `enabled_toolsets: []`). The hook needs no tool. If the hook did not
  run (Hermes skips a hook that runs longer than its time limit, or the plugin
  is not loaded), the model that answers instead can read no account data; its
  prompt asks for one fixed notice ("Morning briefing unavailable: ...",
  "Evening recap unavailable: ..."; the watcher's notice is silent).
- Pending send approvals: the recap counts them with the broker's existing
  read-only listing (`send.pending`, the one `/approve-send` shows). It
  approves, sends and cancels nothing.
- Telegram text: the jobs send plain text. Markup inside external text (a link
  written as `[label](address)`, emphasis or spoiler pairs, a `MEDIA:` path)
  is broken up before delivery, so a message or event title cannot turn into a
  link or an attachment. An asterisk becomes the look-alike asterisk operator
  (U+2217).

### How a grader verifies an alert

1. Create an event in the test calendar that starts within the next 30
   minutes (or one hours away, to see a "new event detected" notice).
2. Within 5 minutes the alert arrives in the owner's Telegram chat.
3. In the web UI, ask "what alerts have you sent today?". The tool
   `alert_ledger` reads the deliveries ledger and lists each alert with its
   trigger time, delivery time, outcome and text. "Show me today's briefing"
   uses `briefing_history` the same way.

### Run-now

The briefing and the recap can be run out of schedule through the operator
endpoint (see "Run-now operator endpoint" above), never through a chat
message. `PYTHONPATH=src python3 -m a3_state register --print-run-now-env`
registers the jobs and prints, as its last line, the `A3_RUN_NOW_JOBS=` value
that the endpoint reads (`a3-briefing=<id>,a3-recap=<id>`); the request body is
then `{"job": "a3-briefing"}` or `{"job": "a3-recap"}`. A run-now run goes
through the same job function and delivery target as a scheduled run. It
starts at the next scheduler tick, so it can take up to about a minute; the
offline check measured 3.8 s and 60.3 s for the best and worst place in the
tick cycle. Run-now also resumes a paused job (Hermes `trigger_job`).

### Delivered once

Every delivery claims a marker of the state sync service first (ADR 0050).

- A run that died before it handed its text to Hermes is delivered again,
  once, starting with "(Catch-up) ". An alert is caught up by the next watcher
  poll. A briefing or recap is caught up by the watcher's sweep of missed
  daily slots, because Hermes never runs such an occurrence again; the sweep
  acts 3 minutes to 12 hours after the slot, only when an earlier poll saw the
  claim without a done mark at least 2 minutes before and Hermes shows that the
  run did not finish.
- An explicit delivery failure reported by Hermes is resent at most 3 times,
  on the local day of the first try, starting with "(Resent, first try
  HH:MM) ". An unknown outcome is not resent.
- A death after the done mark and before Hermes delivers loses that delivery
  (at most once, ADR 0050).
- Without a reachable marker service a job delivers once and records that it
  ran degraded.

### Ledgers

Both live under `$HERMES_HOME/plugin-data/a3_assistant/ledger/`
(`A3_PROACTIVE_DATA_DIR` overrides the directory), one JSON-lines file per
stream and local day, append-only, with private file modes.

- Deliveries: every briefing, recap, alert and new-event notice with its
  trigger (`schedule` or `run_now`), trigger time, the delivered text, whether
  it was shown in the message, the record it replaces (`supersedes`, for a
  catch-up) and, later, the delivery outcome that Hermes recorded.
- Activity: one record per user turn (channel, a short task label, tools,
  route, outcome) and per job run; no message text.

### Settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `A3_TIMEZONE` | America/Los_Angeles | local zone of the jobs, the texts and the calendar and deadline tools |
| `A3_BRIEFING_TIME`, `A3_RECAP_TIME` | 08:00, 18:00 | daily job times, read by the register command |
| `A3_WATCHER_LEAD_MINUTES` | 30 | meeting alert lead time |
| `A3_WATCHER_HORIZON_HOURS` | 48 | how far ahead new events are noticed |
| `A3_WATCHER_UNANSWERED_HOURS` | 4 | age of an unread time-sensitive message before its alert |
| `A3_WORK_HOURS`, `A3_FOCUS_HOURS` | 09:00-18:00, 10:00-12:00 | working hours and the weekday deep-work block |
| `A3_MEETINGS_NOT_BEFORE`, `A3_FRIDAY_MEETINGS_END` | 10:00, 12:00 | profile rules for call and meeting slots |
| `A3_DEFAULT_LOCATION` | Los Angeles | weather place (the profile's town is invented) |
| `A3_BRIEFING_DEADLINES`, `A3_BRIEFING_NEWS` | on, off | optional briefing sections |
| `A3_BRIEFING_NEWS_QUERY` | coastal ecology research news | search words of the news section |
| `A3_PROACTIVE_DATA_DIR` | `$HERMES_HOME/plugin-data/a3_assistant` | ledgers, watcher state and sweep notes (an absolute path) |

A value that cannot be used falls back to its default and is reported once in
the log; it never fails a run. The deadline tools give the `deadline-radar`
skill the assistant's clock in `A3_TIMEZONE`, the same clock the jobs use;
`DEADLINE_RADAR_NOW` still fixes the clock for a test.

### What the deployment must provide (M7)

- The Hermes baseline keys of the proactive jobs, written by
  `deploy/hermes/security-baseline.yaml`: the top-level `timezone`,
  `cron.wrap_response: false` (the delivered text equals the ledger text) and
  `plugins.hook_callback_timeout: 30` (a run keeps to a 24-second budget inside
  that limit). The isolation check reports a baseline without them.
- `HERMES_HOME` set for the gateway, `src` on its `PYTHONPATH` (the plugin
  imports `a3_state` for the markers) and the same `A3_STATE_RUNTIME_DIR` as
  the state sync daemon. Without the markers every run is delivered once in
  degraded mode, with no catch-up.

Since M7 the start supervisor provides all of these (see "Deployment (M7)"):
it writes `config.yaml` from the baseline, sets `HERMES_HOME`, `src` on the
gateway's `PYTHONPATH` and one `A3_STATE_RUNTIME_DIR` for the gateway and the
sync daemon, and runs `register --print-run-now-env` at every boot, whose last
line becomes `A3_RUN_NOW_JOBS` of the operator endpoint.

### Checks

- Offline tests: `tests/proactive/`, `tests/state/test_registration.py`,
  `tests/test_seeds.py` and `tests/test_no_sleep_polling.py`, all part of the
  commands under "Status".
- On the pinned Hermes: `scripts/m6_cron_check.py` (see
  `deploy/m6-cron-check-run.md`). It shows, on the real scheduler, the model
  requests of each run, the trigger of each run, the shared job function, three
  consecutive change polls, the silent poll, run-now through the operator
  endpoint, and that the jobs carry no tools.
- `tests/test_no_sleep_polling.py` prints the table of waiting loops outside
  the proactive code, each with its reason; the proactive code has none.

### What this does not show yet

- Delivery on Telegram, the deployed scheduler, restarts on the instance and
  real test-account data (M8).
- Exactly-once with a running marker daemon on Hermes: the offline check runs
  without one, so its runs are degraded; the catch-ups are tested offline
  against the real marker service.
- The synthetic seeds in `deploy/seeds/` are written but not planted in the
  test accounts (M8, with the owner's approval).

## Deployment (M7)

The assistant runs as one Google Cloud Run **instance** (not a service),
`csci599-a3` in `us-west2`, 1 vCPU and 2 GiB, built from this directory alone.
The design is [ADR 0070](planning/decisions/0070-m7-deployment-design.md); the
re-decisions it needed are in
[ADR 0071](planning/decisions/0071-m7-re-decisions-broker-user-secrets-memory-plugin.md),
the fixes found on the instance in
[ADR 0073](planning/decisions/0073-m7-derp-path-and-fixed-sqlite.md), and the
heartbeat, the 2 GiB memory (with its measured reason) and the start of the
48-hour window in
[ADR 0074](planning/decisions/0074-start-the-window-on-the-frozen-m7-candidate.md).

### What runs in the container

The entrypoint is the start supervisor, `python -m a3_supervisor`
(`src/a3_supervisor`, standard library only). It serves the web UI first, so
the page and `/health` answer within seconds of a start, and then starts, in
this order: the secrets (read from Secret Manager), `python -m a3_state
restore`, `seed`, the Hermes home (config, both plugins, the installed skill,
the cloud sign-in seed), the version line, the state sync daemon, `tailscaled`
(userspace, SOCKS5 on `127.0.0.1:1055`, relayed over DERP only because direct
UDP lost large packets; ADR 0073) with `tailscale up` in the background,
the routing proxy, the Google broker, the job registration
(`register --print-run-now-env`, whose last line becomes `A3_RUN_NOW_JOBS` of
the operator endpoint), the run-now operator endpoint, the isolation report,
and the Hermes gateway (`hermes gateway run`) in the first seconds of a minute.

- A failed step is logged and the boot goes on; the supervisor never exits
  because a dependency failed. A helper that dies is restarted after a wait
  that doubles from 2 s; after 5 restarts in 10 minutes it stays down and
  `/health` shows it as `failed` until the window has passed.
- On SIGTERM it stops the gateway first, then the operator endpoint, the
  broker and the router, then the sync daemon (whose final snapshot is bounded
  by `A3_STATE_SHUTDOWN_TIMEOUT_SECONDS`, 15 s on the instance), and
  `tailscaled` last.
- Every line a helper writes is forwarded as one JSON line to standard output
  (Cloud Logging), with every value read from Secret Manager replaced by
  `<redacted>`. Supervisor lines carry `bootId` and `kind`: `startup`,
  `version`, `isolation_report`, `plugins_enabled`, `boot_complete`,
  `dependency_state` (once per change of a dependency), `restart_switch`,
  `planned_restart`, `shutdown_begin`, `shutdown_complete`, and more.
- `HERMES_HOME` is `/var/lib/a3/hermes` on container disk, `src` is on the
  gateway's `PYTHONPATH`, and the gateway and the sync daemon share
  `A3_STATE_RUNTIME_DIR=/var/lib/a3/state` (the preconditions of
  "What the deployment must provide (M7)" below).
- Every 60 s the supervisor logs a `heartbeat` line and creates one bucket
  object under `evidence/heartbeat/<UTC date>/` with the uptime, the boot id
  and every dependency status; every 600 s it logs a `resources` line. The
  sandbox exposes no cgroup files, so the memory figure is the summed resident
  memory of the container's processes and the CPU counter is empty (ADR 0074);
  the submitted build has no CPU measurement (ADR 0075).
- `/health` says `"status": "degraded"` with `failing: ["cloud_fallback"]`
  while everything else is `ok`: the second cloud model is not built and its
  entry counts as failing. The page's status dot follows `chat.available`
  and stays green.
- Known defect, found on 2026-11-15 and not fixed in the submitted build: the
  Tailscale node state is not kept across restarts. The supervisor names its
  extra snapshot file `tailscaled.state`, and `a3_state` accepts only
  `[a-z0-9_-]` in such names, so it ignores the entry. Each boot therefore
  registers a new tailnet node (`csci599-a3`, `csci599-a3-1`, ...) with the
  same tag, and stale nodes accumulate until they are removed in the tailnet
  admin console. Local routing is not affected, because the laptop grants
  access by tag. A fix would change the image, a production change that voids
  the 48-hour window (ADR 0075).

### Web UI and `/health`

`src/a3_web` is adapted from the instructor's `web_ui.py` (see "Attribution").

| Path | What it does |
| --- | --- |
| `GET /` | the chat page; it keeps the conversation in the browser and sends it whole |
| `GET /health` | HTTP 200 whenever the web UI runs, with one entry per dependency (below), `chat.available`, the processes, the restart switch, `hermesVersion`, `buildId` and `bootId` |
| `/v1/*` | proxied to the Hermes API server on `127.0.0.1:8081`, after a check of the key: no key or a wrong key gets HTTP 401 (also while Hermes is down); without a configured server key every chat request gets HTTP 503 and the page says chat is unavailable |
| `POST /operator/run-now` | proxied to the run-now operator endpoint on loopback, which checks its own key |

Other Hermes routes (`/api/*`, which can create cron jobs) are not reachable
from outside. The dependency entries of `/health` follow the fault matrix:
`local_model`, `tailscale`, `cloud_signin`, `cloud_model`, `cloud_fallback`
(the second cloud model is not built and always says `not_built`), `google`,
`telegram`, `bucket`, `snapshot` and `secrets`.

### Secrets

The instance reads its credentials at run time from Secret Manager with its
own identity, never through instance configuration, so a missing secret turns
one feature off and never stops a start. They are read again every 300 s; a
new Google token reaches the broker without a restart, and a new API server
key, bot token or search key restarts only the gateway.

| Secret | Used by |
| --- | --- |
| `csci599-a3-api-server-key` | Hermes API server and the web UI key check |
| `csci599-a3-operator-key` | the run-now operator endpoint |
| `csci599-a3-telegram-bot-token` | the Telegram adapter (the production bot only) |
| `csci599-a3-tavily-api-key` | the web search tool |
| `csci599-a3-google-oauth-client`, `csci599-a3-google-token` | the Google broker |
| `csci599-a3-chatgpt-auth` | the cloud sign-in seed (below) |
| `csci599-a3-tailscale-authkey` | `tailscale up` |
| `csci599-a3-owner-settings` | numeric Telegram ids, send allowlist and the laptop's tailnet address: not secret, but personal |

The owner puts the values in with `bash deploy/owner-secrets.sh`; no value is
printed or put on a command line. The cloud sign-in is a separate ChatGPT
sign-in made on the laptop in a new, empty Hermes home and moved through
Secret Manager. The instance writes it to `auth.json` only when the restore
answered and brought none back; after the first refresh the bucket snapshot is
the source, because a refresh token is single-use.

### Planned restarts (ADR 0018)

During the 48-hour window the instance restarts cleanly every three hours. The
switch lives in the state bucket, outside the image and the instance
configuration, and needs neither the laptop nor a redeploy:

```sh
printf '%s' '{"enabled": true, "interval_minutes": 180, "offset_minutes": 37}' | gcloud storage cp - gs://<state bucket>/control/restart-cadence.json
printf '%s' '{"enabled": false}' | gcloud storage cp - gs://<state bucket>/control/restart-cadence.json
```

The supervisor reads the object once a minute and never writes it; a missing
or unreadable object means paused. While it is enabled the instance restarts
at the fixed UTC slots `offset + k * interval` (00:37, 03:37, ..., 21:37 UTC by
default; the nearest to the 08:00 and 18:00 Pacific jobs are 07:37 and 16:37
Pacific), no sooner than 10 minutes
after a start and no sooner than the first slot after the switch was enabled.
Each restart logs `planned_restart`, saves the state, exits with status 0, and
the restart policy `always` starts the container again, which restores the
state and resumes the jobs. The switch is paused before the video recording
and stays paused through grading and regrades; pausing it is an allowed
operation, not a production change. Basis: the description recommends a
planned clean restart every three hours during the 48-hour run; the later
local-Gemma handout asks for no restarts during the recording and grading.

### Deploy

From this directory, with `gcloud` signed in to the project:

```sh
DRY_RUN=1 bash deploy/deploy.sh deploy
bash deploy/deploy.sh setup
bash deploy/deploy.sh deploy
bash deploy/deploy.sh verify
```

`setup` creates the runtime and build identities, the staging bucket, the
labels and the IAM bindings; `deploy` runs Cloud Build (shellcheck, the image,
and a smoke test of the image in a local container) and deploys the image by
digest with `gcloud beta run instances deploy`; `verify` prints a value-free
description and the `/health` answer. `teardown --yes` removes what the script
created and keeps the state bucket.

### Versions (T-DOC-08)

The frozen M7 candidate (`planning/evidence/m7-freeze-and-window-start-20261115.json`).
Each value equals the one read from the deployed instance on 2026-11-15:

| Item | Value | Read from |
| --- | --- | --- |
| Hermes Agent | tag `v0.22.7`, commit `b200f5bc60e31588ba2cb60e288029c4a54ba5fa` | the version line of every boot (`Hermes Agent v0.22.7 (2026.9.24)`, `hermesCommit`) and `/health` `hermesVersion` |
| Python | 3.14.7 (`python:3.14.7-slim-trixie`, pinned by digest) | the version line of every boot and `/health` |
| Hermes lockfile | `uv.lock` SHA-256 `e7314b3489730fd1832e53d79979bb01986246e657058766ed09372fb30fbf70` | the version line (`hermesLockSha256`) |
| Ollama | 0.40.16 | the laptop's Ollama server, which answers the instance's local turns (the instance has no version route) |
| Local model | `gemma4-a3:e2b-mlx` | the model field of the instance's local-turn routing lines |
| Image | `sha256:bbbe34dfee93183b88a413bfb7e89f8fd1788c130ef3f39910e20819aa4dbcaa` | the instance description, `/health` `imageDigest` and every heartbeat |

The image is built from commit `ea440a9` of this repository with the lockfile
`assignment3/uv.lock` (SHA-256
`56553b4b3063c3b2a863ef3b1703c5daf00be28e4f3a6b61a2df4a105c0e6ca5`) and links
SQLite 3.53.4. The custom skill is installed from its public repository at
commit `8d86d7deb458652d7fbec7214393f36ca3b442a2`.

## Where to look

- [AGENTS.md](AGENTS.md): working rules for this assignment.
- [planning/README.md](planning/README.md): index of the planning package and the
  decision records.
- [planning/IMPLEMENTATION_PLAN.md](planning/IMPLEMENTATION_PLAN.md): the planned
  architecture, risks, and owner prerequisites. Statements there that have not
  been verified are marked as assumptions.

## Attribution

The platform is Hermes Agent by Nous Research
(`https://github.com/NousResearch/hermes-agent`), used unmodified at tag
`v0.22.7` (tag object `592aa804d6ed135a18d6a01fb0824bfdbb0279d7`, commit
`b200f5bc60e31588ba2cb60e288029c4a54ba5fa`), MIT License (the `LICENSE` file at
that commit, read on 2026-11-15). The image clones that tag, checks the
commit, and installs it with `uv sync --frozen`. The deployed instance reports
the same commit at every boot (see "Versions (T-DOC-08)"). The base image
digest is pinned in the `Dockerfile`. The other external projects (the
Tailscale and uv images, SQLite, Ollama, the Gemma model) and their licenses
are listed for the submission at M10.
