# Spike A-3: model bake-off harness

Spike code of milestone M1. It is not part of the application and not part of the
submission archive (ADR 0016, ADR 0034). A live run is a separate step that the coordinator
takes with the owner's keys and within the spend the owner approved for each paid route.

The first live run (2026-11-21, under the preregistration with SHA-256 `a8640778...`) completed
the three Claude candidates, but no Gemini request reached Google: `build_client` kept only the
bound method `models.generate_content` of the google-genai client, the `Client` object itself was
collected when `build_client` returned, and google-genai 3.3.0's `Client.__del__` closed the HTTP
client that the method uses, so every Gemini request failed at once with "Cannot send a request,
as the client has been closed." and was charged as a transport error. Round 5 (this version)
holds every SDK client for its whole candidate run, pins every setting of the Gemini client that
the environment could change, records a failure of the client itself as a local error that is
never charged, checks patterns as ECMA-262 does, and records why a sustained-rate measurement
ended. Its review added: an answer that refuses the key, its permission or the model is an
access error, no measurement of the model, and a free Models API lookup that meets one, or that
cannot reach the API, refuses its candidate before any paid request; both routes read only a
reply that finished its turn (a Gemini `MAX_TOKENS`, `CONTINUATION` or safety stop halts its
attempt as a Claude `max_tokens` or refusal does); a Gemini 503 `UNAVAILABLE` is a rate-limit
answer, as the Claude 529 is; the Claude route tells an answer that could not be read from a
local error as the Gemini route does; and a Gemini candidate's `request_options` may not set a
field that would undo a pin, break the worst-case bound or let another model answer. Its second
review added: the Gemini client never follows a redirect, which is an access error; a Gemini error
answer whose body cannot be read is classified by its status; the sustained-rate record explains its
unusable replies by cause; the grader also refuses the pattern forms whose meaning depends on
ECMA-262's `u` flag; and the live procedure runs one Gemini candidate alone before the others. Its
harness digest differs from that preregistration's, so a run of this version needs a new
preregistration in a new directory.

## Assumption

A-3 (plan Section 13), with the routes of ADR 0036: a candidate of the Claude API (route 4,
preferred by the owner as the primary) or of the Gemini API (route 3, measured as the
fallback) ends cases with schema-valid tool calls and structured output on the project's
schemas. If no Claude candidate passes, a passing Gemini candidate is primary; if neither route
passes, the application reports the provider as a degraded dependency (ADR 0036, item 4).
Every route authenticates with an API key.

## Gate

From plan Section 13 (A-3), ADR 0006 item 3 and test-plan check T-LLM-01, unchanged by ADR 0036:

- at least 95 percent of the 50 cases, that is at least 48 of 50, end with a schema-valid
  tool call or structured output within 2 attempts;
- the 95th-percentile latency is recorded;
- the sustained rate is at or above a threshold that is written down before the bake-off
  starts. The harness writes it into `preregistration.json` before any model call and
  refuses to run when the configuration changed afterwards. The value in `bakeoff.json`,
  10 requests per minute, was proposed by the implementing agent and confirmed by the M1
  coordinator as the threshold logged before the bake-off; it is not an owner decision.
  Its derivation is in `threshold_source`.

One tool rule holds on both routes (the M1 coordinator's decision of 2026-11-21), and both
request styles, every preregistration row and every result file state it: the case
text of a tool case names its expected tool, in the same words on both routes ("Use the
search_contracts tool."), and a tool case passes only when the reply holds at least one tool
call, every call names an offered tool with arguments valid against the full draft schema, and
one call is the expected tool. The Claude route needs the named tool because its larger current
models answer a forced tool choice with a 400, so its requests use automatic tool choice and
name the tool in the text. The Gemini route names it in the same words for two reasons: the
fallback's qualification must mean what the primary's means, and a typed plan step of the
application names its tool. Its requests otherwise keep their mechanics: the portable schema
copies, automatic function calling off, and no forced function-calling mode. Because every tool
case now names its tool, the choice of a tool without a named tool is no longer measured (round
1 measured it on the Gemini route only); `expected_tool_called`, whether the last reply's first
call was the named tool, stays in the result as a diagnostic.

The sustained-rate probe measures a short window only: 10 workers send the probe case, at most
40 requests of at most 2048 output tokens each, and the measurement ends when its window of 120
seconds ends or when its request budget of 40 requests is used up, whichever comes first. Only
replies that finish inside the window count, and a worker starts a request only before the
window ends and while a request is left, so a worker whose replies each take L seconds completes
at most floor(120 / L) replies inside the window, and 10 workers complete
min(40, 10 x floor(120 / L)). 10 workers therefore reach the 20 replies of the
threshold (10 per minute) while a reply takes at most 60 seconds (10 x floor(120/60) = 20), and
complete 10 replies (5 per minute) while a reply takes more than 60 and at most 120 seconds.
The rate is the usable replies inside the window per minute of the whole window, so 40 usable
replies, 20 per minute, twice the threshold, is the probe's ceiling, however early the budget
runs out: with replies of a few seconds the 40 requests are used up long before the window ends
(the Haiku probe of 2026-11-21 used them in about 6 seconds and recorded 20 per minute). The
result records how long the measurement actually ran, `sustained_rate.elapsed_seconds` (from
its start until its last worker returned; the phase's `started_at` and `finished_at` give the
same to the second), and why it ended, `sustained_rate.ended_by`: `window`, `request_budget`,
`spend_limit`, `billing_stop`, `local_error` or `access_error`. It cannot see per-day quotas, longer quotas or
credits, so a met threshold says that the route kept the rate during that window, not that it
can carry the whole evaluation campaign. The key's tier is recorded as unknown unless the
provider reports it (a Gemini rate-limit answer can name a free-tier quota).

A result file reports three verdicts, each `pass`, `fail` or `incomplete`:
`pass_gate` (48 or more of the 50 cases), `sustained_rate_gate` and `a3_gate` (both). A
verdict is pass or fail only when it was fully measured: a case not measured because of
rate limiting, a billing stop, a local error or an access error, or not run, makes `pass_gate`
incomplete; a measurement that was stopped early (the spend limit, a billing stop, a local error,
an access error, an interrupt or an error) or did not run makes `sustained_rate_gate` incomplete,
while one that
ended normally, at the end of its window or when its request budget was used up, reads pass or
fail (it need not run its whole window); `a3_gate` is incomplete when either is. The booleans
`pass_gate_met`, `sustained_rate_met` and `a3_gate_met` are true only for a pass. The M1
decision record that pins the primary model and the fallback (T-LLM-01) reads these files;
this spike does not write that record.

## What the harness does

- **Candidates** (`bakeoff.json`): route 3, the Gemini API through google-genai, two models;
  route 4, the Claude API through the official `anthropic` SDK, three models (Haiku 5.5,
  Sonnet 5.5, Opus 5.5). The other routes of ADR 0006 are not candidates (ADR 0036): route 1,
  the ChatGPT sign-in, is not used, because the owner uses API keys only; route 2, NVIDIA NIM,
  is excluded by the owner's decision; route 5, local models, is not used for the agent.
- **Draft schemas** (`schemas.py`), written from the plan: the retrieval actions of
  Section 4.3 and the plan steps of Section 4.1 as two tool sets (10 tools), and five
  response schemas: the closed-type reading of an invoice (Section 6), a typed plan as a
  discriminated union of step kinds (Section 4.1), citation proposals with quoted spans
  (Section 4.3), a decision proposal (Section 3) and the reading of a vendor reply
  (Section 4.5). The identifier formats are synthetic.
- **Cases** (`cases.json`): 50 synthetic prompts written for this spike, 26 that offer a
  tool set and 24 that require a response schema, covering the twelve exception classes;
  the same 50 for every candidate. A tool case also names the tool a careful reader would
  choose, and its request text names that tool on both routes.
- **Request styles** (`cases.py`): both routes receive the same case text and are held to the
  same tool rule; a style decides only the copy of each draft schema and how the client offers
  it. The Gemini API receives `portable()` copies of the schemas, without `pattern`, `format`,
  `minLength`, `maxLength` and `uniqueItems` (keywords it does not document), with `const` as a
  one-value `enum` and `oneOf` as `anyOf`, every dropped format stated in a description, offered
  as function declarations with automatic function calling off and no forced function-calling
  mode. The Claude API receives the SDK's own `transform_schema` of each full draft: what strict
  mode accepts stays (types, enums, consts, `anyOf`, the `date` format, `minItems` of 0 or 1),
  every object gets `additionalProperties: false` with its `required` list, and everything else
  moves into the description. A structured case also states its full draft schema in the
  instructions. Validation always uses the full drafts.
- **Claude requests** (`providers.ClaudeClient`): each `messages.create` call sends the model,
  `max_tokens`, the system text, one user message, `thinking: {"type": "adaptive"}` and
  `output_config: {"effort": ...}` with the candidate's effort; a tool case adds its tools with
  `strict: true` and `tool_choice: {"type": "auto"}`; a structured case adds
  `output_config.format: {"type": "json_schema", "schema": ...}`. Nothing else is sent: no
  sampling parameter (the API version that SDK 2.8.0 sends refuses them), no disabled thinking,
  no thinking budget, no cache control, no beta header and no server-side fallback, so no other
  model can answer for a candidate. The reply's `stop_reason` is read before its content: a
  refusal fails the attempt and its `stop_details` (type, category, explanation) are recorded; a
  stop at `max_tokens` fails it with that reason; any other stop that ends no finished turn
  (`pause_turn`, `model_context_window_exceeded`, `stop_sequence`) fails it too. A tool input that
  such a stop cut off is therefore never read, and the attempt fails with the stop, not as a
  malformed reply. Thinking blocks are skipped and never read.
- **Keys and credentials**: the Claude key read from `ANTHROPIC_API_KEY` is passed to the SDK
  explicitly. With an explicit key the SDK reads no other credential: not `ANTHROPIC_API_KEY` or
  `ANTHROPIC_AUTH_TOKEN` from the environment, not a profile of the `ant` CLI
  (`ANTHROPIC_PROFILE`, `ANTHROPIC_CONFIG_DIR`, the active profile on disk) and not the workload
  identity variables (`ANTHROPIC_IDENTITY_TOKEN[_FILE]`, `ANTHROPIC_FEDERATION_RULE_ID`,
  `ANTHROPIC_ORGANIZATION_ID`). The base URL is pinned to `https://api.anthropic.com`, so
  `ANTHROPIC_BASE_URL` cannot send the key elsewhere, and a set `ANTHROPIC_CUSTOM_HEADERS`, whose
  headers the SDK would add to every request after the key's, refuses the client (each Claude
  candidate is then refused before its marker, with the reason printed and no result written,
  and the run goes on; once the variable is unset, it can run into the same directory). Tests set every one of these variables to a
  sentinel and read the requests that leave the SDK through a fake transport, also through
  `build_client`, the builder the live run uses, for a message and the Models API lookup.
- **The Gemini client and the environment** (`providers.gemini_sdk_client`): the Gemini key read
  from `GEMINI_API_KEY` is passed to google-genai explicitly, with `vertexai=False`. An audit of
  google-genai 3.3.0 (and of httpx2, its HTTP library) found these variables that could change
  the endpoint, the credentials, the headers or the transport of such a client, and each is
  neutralized or refused:

  | Variable | What it would do | Here |
  | --- | --- | --- |
  | `GOOGLE_API_KEY`, `GEMINI_API_KEY` | credential when no key is given | neutralized: the explicit key wins |
  | `GOOGLE_GENAI_USE_VERTEXAI`, `GOOGLE_GENAI_USE_ENTERPRISE` | switch to Vertex AI | neutralized: read only when `vertexai` is not given |
  | `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION` | Vertex AI project and region | read into the client but used only on the Vertex AI path; a test shows they reach no request |
  | `GOOGLE_APPLICATION_CREDENTIALS`, `GOOGLE_API_USE_CLIENT_CERTIFICATE`, `GOOGLE_API_USE_MTLS_ENDPOINT` | credentials and mutual TLS of google-auth | used only on the Vertex AI path |
  | `GOOGLE_GEMINI_BASE_URL`, `GOOGLE_VERTEX_BASE_URL` | base URL | neutralized: `https://generativelanguage.googleapis.com/` is passed |
  | `GOOGLE_GENAI_API_VERSION` | API version of every path | neutralized: `v1`, the SDK's default, is passed |
  | `GOOGLE_GENAI_CLIENT_MODE`, `GOOGLE_GENAI_REPLAYS_DIRECTORY`, `GOOGLE_GENAI_REPLAY_ID` | record or replay requests (a replay client) | neutralized: a debug configuration without a client mode is passed |
  | `GOOGLE_GENAI_HTTP_CLIENT` | HTTP library (httpx2 or httpx) | refused unless blank, `auto` or `httpx2` |
  | `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY` (any letter case) | route requests through a proxy | refused; `trust_env=False` also ignores them and the system's proxy settings, which urllib reads on macOS |
  | `SSL_CERT_FILE`, `SSL_CERT_DIR` | trust store of TLS | neutralized: an explicit TLS context with the default trust store (`trust_env=False`) |
  | `GOOGLE_GENAI_API_KEY`, `GOOGLE_GENAI_ACCESS_TOKEN`, `GOOGLE_GENAI_DEFAULT_HEADERS`, `GOOGLE_GENAI_USER_PROJECT`, `GOOGLE_GENAI_DEBUG` | credentials, headers, a quota project and request logging of the generated client (`google/genai/_gaos`) | never read here: google-genai builds that client only on first use of its newer surfaces (interactions, webhooks, agents and the like), which the harness never calls; a test sets them to sentinels and shows that no request carries them and that the generated client is never built |

  The client also never follows a redirect (`follow_redirects=False`, which google-genai would
  otherwise set to `True`): httpx2 drops only the `Authorization` header on a redirect to another
  host, and google-genai sends the key in `x-goog-api-key`, which would follow it. A redirect, which
  the Gemini API is not documented to send, comes back as an access error (see Access errors). The
  Claude client keeps the SDK's own setting, since it sends its key in `Authorization`.

  A refused variable makes the client unbuildable: each Gemini candidate is refused with the
  reason before its marker, nothing is sent and no result is written, and the run goes on, as with
  `ANTHROPIC_CUSTOM_HEADERS` on the Claude route; once the variable is unset, the candidate can run
  into the same directory. Because the client ignores every proxy, a machine that reaches the Gemini API only
  through a proxy cannot run the Gemini candidates: their free Models API lookup then fails with a
  transport error and refuses each candidate before its marker and its first paid request (see
  Schedule), so no request is charged at its bound for a connection that was never made. No retry
  options are passed, so the SDK sends each request once; automatic function calling and
  automatic continuation are off (google-genai 3.3.0 would otherwise follow a reply that stops
  with finish reason `CONTINUATION` by requests of its own that no attempt, reservation or
  latency would see; neither setting is sent to the API). A Gemini candidate's `request_options`
  may not set a field that the harness sets (the instructions, the output bound, the
  temperature, the tools, the response schema, automatic function calling and continuation), nor
  one that would undo a pin or change what a call returns (`http_options`, which can carry another
  base URL, headers or retry options, and `should_return_http_response`), break the worst-case
  bound or the price basis (`candidate_count`, `service_tier`, `cached_content`,
  `response_modalities`, `speech_config`, `image_config`), let another model answer
  (`routing_config`, `model_selection_config`), resume another reply (`continuation_token`) or
  write the output elsewhere (`generation_output_config`); both shipped candidates set none.
  Tests build the real client through `build_client` with every one of these variables set to a
  sentinel and read the requests over a fake transport, which the SDK's supported
  `HttpOptions.client_args` puts under the httpx2 client that the SDK owns; a control shows that
  each variable would take effect without the pins.
- **Client lifetime**: each route client holds its SDK client object itself (`from_sdk`) for its
  whole candidate run, the case phase and the sustained-rate measurement's worker threads alike,
  which share that one client, and `run` closes it once the candidate is done (its result
  written, or it could not start) and, whatever stops the run, once more in one place at its
  end, after the final writes and before it reads the exit status. This keeps a
  google-genai client from being collected, and from closing its HTTP client, while it is still
  in use (the defect of 2026-11-21). The Claude client is held and closed in the same way; what it
  sends is unchanged.
- **Schedule**: `run` runs the case phase of every admitted candidate, in configuration
  order, before any sustained-rate measurement, and then the measurements in the same
  order, so that the load of a measurement never reaches a case. Two phases in a row that
  use the same key are separated by a pause (`rate_limits.pause_between_same_key_seconds`,
  60 seconds). Before the case phase of every candidate, after its client is built and before
  its marker and its first paid request, `run` reads the model from its provider's free Models
  API once: for a Claude candidate `models.retrieve` (Claude model ids carry no date suffix, so
  the result records the id the alias resolves to, its release time `created_at`, its display
  name and lifecycle), for a Gemini candidate `models.get` (its `name`, `version` and
  `display_name`); the result's `model_identity` also records when it was read, or the error of
  a failed lookup. A lookup that meets an access error (the API does not accept the key or the
  model), a transport error or a timeout (the API cannot be reached) refuses the candidate: no
  paid request is sent, no marker and no result are written, the run goes on with the other
  candidates and exits 1, and the candidate can run into the same directory once the cause is
  fixed. Before this rule a key that was not valid made all 50 cases fail on both attempts, at
  cost 0, and every gate read fail although no model had answered; a proxy that the Gemini client
  ignores would have charged every request at its bound. A billing stop in the lookup stops the
  run; any other failed lookup is recorded and the cases still run. The lookup is never counted
  as spend. `preregister` makes no such call.
- **Attempts**: at most 2 per case, one case at a time. After a rejected, malformed or halted
  reply the second attempt carries a note with the reason; after a failure without an answer
  (server error, timeout, broken connection) the same request is sent again after a pause.
  Both SDK clients are built with their own retries off (`max_retries=0` for the Claude
  client, no retry options for the Gemini client), so no hidden retry adds to a latency and the
  harness sees every answer.
- **Local errors**: an exception that a route's client raises before any answer arrived and that
  is neither a provider API error nor a transport or timeout error of the SDK's HTTP stack is a
  local error (failure kind `local_error`), not a measurement of the provider. From both SDKs'
  exception hierarchies (`providers.py` states them): API errors are `anthropic.APIStatusError`
  and `google.genai.errors.APIError`; errors of the HTTP stack are `httpx.RequestError` and
  `httpx2.RequestError` (timeouts, network, protocol and proxy errors, decoding errors, too many
  redirects), the built-in `TimeoutError` and `ConnectionError`, and `anthropic.APIConnectionError`
  whose cause is one of these or which has none (the anthropic SDK wraps anything that escapes
  httpx2's send in it, so a closed client's `RuntimeError` arrives as its cause); an answer that
  arrived but could not be read is a malformed reply, never raised, and charged at its bound. On
  both routes a response hook on the SDK's httpx2 client (`providers.AnswerLog`: on the Claude
  route added to the client that the SDK builds after it is built, on the Gemini route passed
  through `HttpOptions.client_args` when the client is built; on neither does anything that is
  sent change) tells an
  exception raised after an answer arrived from one raised before: both SDKs parse a body outside
  what they wrap, so a 200 body that is not UTF-8 (`UnicodeDecodeError`), JSON nested too deep
  (`RecursionError`) or an integer too long (`ValueError`) escapes raw after its answer arrived,
  and is an unreadable reply. An error answer is not: google-genai 3.3.0 catches only
  `json.JSONDecodeError` around the body of an error answer, so a 503, 429 or 403 whose body is not
  UTF-8 (a Latin-1 page of an intermediary, for example) would escape the same way; the Gemini client
  then reads the status of the answer that the `AnswerLog` noted last and classifies it as if its body
  had been read (a rate-limit answer, an access error, a client or a server error, none charged). The
  anthropic SDK reads an error body leniently, so the Claude route never meets this. Everything
  else, such as a closed client, a `TypeError` or
  `ValueError` while the SDK builds the request or a missing file, is a local error. It uses no
  attempt and is never charged; it ends the candidate's case phase at once (or its measurement)
  with status `error` and the redacted reason; the case at which it came is not measured and the cases after it are
  not run, so the gate verdicts read incomplete, never fail; and the run goes on with the other
  candidates. A Models API lookup that fails with a local error is recorded, and the cases still
  run; a client that is broken for good then ends its case phase at the first case, uncharged.
- **Access errors**: an answer that refuses the key, its permission or the model rather than the
  request's content (`providers.is_access_refusal`) is an access error (failure kind
  `access_error`): HTTP 401, 403 or 404 from either API (the Claude errors
  `authentication_error`, `permission_error` and `not_found_error`), and from the Gemini API also
  the statuses `UNAUTHENTICATED`, `PERMISSION_DENIED`, `NOT_FOUND` and `FAILED_PRECONDITION`
  (the 400 that its troubleshooting page names for a country where the free tier is not
  available and billing is off) and a 400 whose `google.rpc.ErrorInfo` reason names the API key,
  such as `API_KEY_INVALID`. A redirect (HTTP 3xx) is an access error too: the request did not
  reach the model, and the Gemini client does not follow it. It is no measurement of the model and is handled as a local error
  is: no attempt, never charged (an error answer carries no tokens), the case phase or the
  measurement ends at once with status `error` and the redacted reason, the verdicts read
  incomplete, and the run goes on. Any other 400, such as a schema that the API refuses, stays a
  client error, a measured failure of its attempt. In a Models API lookup an access error refuses
  the candidate before any paid request (see Schedule).
- **Rate limits**: a rate-limit answer (HTTP 429, the SDK's rate-limit error, from the Claude API
  529 overloaded and from the Gemini API 503 `UNAVAILABLE`, the model overloaded) uses no attempt
  and never counts as a model failure, so a burst of overload answers waits on both routes alike
  instead of failing cases on one of them. The same
  request is sent again after the longer of the provider's Retry-After (a `retry-after` or
  `retry-after-ms` header, or the `retryDelay` of a Gemini error) and an exponential backoff
  (5 seconds, doubled per answer, at most 60). The waits of a case are bounded
  (`rate_limits.max_wait_per_case_seconds`, 300 seconds): a case whose next wait would pass the
  bound is recorded as not measured because of rate limiting, its candidate's case phase stops
  there, and the verdicts read incomplete. Every rate-limit answer is recorded with its time,
  its Retry-After, the wait taken, its redacted detail and what it names as exhausted (the
  quotas of a Gemini error, the `error_code` of a Claude error such as `ramp_limit_exceeded`).
  The Claude spend-limit 429 is not one of them: it is a billing stop.
- **Billing stop**: a Claude API answer that the account cannot pay for any further request
  stops the whole run at once, with the reason recorded: no further case, no sustained-rate
  measurement and no other candidate, of either route. The harness matches the documented
  fields first: `error.details.error_code` `enforced_spend_limit_reached` (the 429 at the monthly
  spend cap, which no wait clears; SDK 2.8.0 raises it as `EnforcedSpendLimitReachedError`), then
  the error type `billing_error` or its status, 402 (`shared/error-codes.md` of the claude-api
  skill; the SDK reads them into `APIStatusError.error_code`, `.type` and `.status_code`). Last it
  matches the message "Your credit balance is too low to access the Anthropic API", which
  `shared/api-sign-in.md` of the skill quotes for an organization without credits but whose
  status and type the skill does not document, in any letter case and spacing. The SDK warns
  that the wording of a message can change, so a reworded answer of that kind is not caught: it
  then fails its attempt as a client error, which costs nothing. A billing stop uses no attempt,
  costs nothing and leaves its case unmeasured. In a case phase it is decided as soon as its answer
  ends the request's wait, before anything about it is printed: the lines that report it are
  printed with the final writes (see the paragraph on what stops a run below), so a line that cannot
  be printed changes nothing. In a measurement the worker that meets it sets the stop before
  anything else, so no worker starts another request; requests already in flight finish and are
  counted. A billing stop in a Claude model's identity lookup stops the run before that candidate's
  first case, and it too is decided before the line that reports the failed lookup is printed. The
  Gemini route has no such rule, because the sources this harness relies on document no Gemini
  billing answer; a Gemini error keeps its kind.
- **Malformed replies**: both SDKs build their response objects without checking them, so the
  clients check every field they read. A reply whose fields are missing or of the wrong type (a
  content that is not a list, a block of a type the harness does not expect, a tool input that is
  not a JSON object, a missing name or stop reason, a usage count that is not a count) and an
  answer that the SDK could not read come back with their problems listed; the grader fails that
  attempt with them as the reason. Such a reply never ends the candidate's run.
- **Gemini replies**: the Gemini route reads the finish reason before the content, as the Claude
  route reads its stop reason, and records it (`STOP`, `MAX_TOKENS`, `CONTINUATION`, `SAFETY` and
  the others, or `PROMPT_BLOCKED_<reason>` when the prompt was blocked and no candidate came back).
  Only a reply that finished its turn, finish reason `STOP`, has its content read and graded.
  Every other stop fails its attempt unread, whatever the reply holds: a reply cut at the output
  bound, `MAX_TOKENS` or `CONTINUATION` (which the SDK documents as cut at the per-request token
  limit with generation not complete, and which its automatic continuation, off here, would have
  followed), fails as `max_tokens`, as a Claude `max_tokens` stop does, also when it holds a
  complete function call; any other finish reason (`SAFETY`, `MALFORMED_FUNCTION_CALL`,
  `TOO_MANY_TOOL_CALLS`, `OTHER` and the rest) and a blocked prompt fail as `unexpected_stop`; a
  candidate without a finish reason is a malformed reply, as a Claude reply without a stop reason
  is. Its usage is `promptTokenCount` (plus `toolUsePromptTokenCount`) as input and
  `candidatesTokenCount` plus `thoughtsTokenCount` as output, thinking at the output price, halted
  or not; a reply without `promptTokenCount` is charged at its bound. A 429 `RESOURCE_EXHAUSTED`
  and a 503 `UNAVAILABLE` are rate-limit answers (their Retry-After or `retryDelay` and quotas
  recorded, no attempt used, nothing charged), an access error ends the candidate's phase, and a
  400 `INVALID_ARGUMENT` that does not name the key is a client error (the attempt fails with the
  API's message, nothing charged). Tests send realistic bodies of each kind through
  `build_client` and the harness. Such a client error is a measured failure of its attempt, but a
  `client_error` on every case (with `summary.outcomes` holding nothing else) means that API version
  `v1` refused the harness's own request, a field or a schema keyword of the portable copies, not
  that the model was measured: the gates then read fail although no model answered. No Gemini
  request has reached the API yet with these requests (`parameters_json_schema` and
  `responseJsonSchema` on `v1`), so the live procedure runs one Gemini candidate alone first and
  goes on only when its result holds no `client_error` (step 4 below).
- **Pass rule** (`grading.py`): a tool case is held to the one rule of both routes: the reply
  holds at least one tool call, every call names an offered tool, every call's arguments are one
  JSON document that satisfies the full draft schema, and one call is the expected tool, which
  the request named; a structured case passes when the reply text is one JSON document that
  satisfies the full draft schema. NaN, Infinity and repeated keys are refused, and dates must
  be real dates. Strict mode cannot enforce patterns, so the grader still can fail a Claude call.
  Every `pattern` of the drafts is checked as JSON Schema defines it, with ECMA-262 regular
  expressions: jsonschema's own check uses Python's `re.search`, whose `$` also matches right
  before a final newline, so `"V-0042\n"` would pass `^V-[0-9]{4}$`; the grader anchors `$` at
  the true end of the string (and reads `\d` and `\w` as ASCII), for tool arguments and structured
  outputs alike. A test refuses a trailing newline in every pattern family of the drafts. The
  grader accepts only a subset of the syntax whose meaning it has checked to be the same in
  Python and in ECMA-262, read with the `u` flag (code points; JSON Schema 2020-12 recommends it)
  or without it (UTF-16 code units): anchors, literal characters, ASCII classes and ranges that are
  not negated, escaped punctuation, `\d`, `\w`, groups, alternation and quantifiers. Every atom of
  that subset matches ASCII characters only, which are one unit in both readings. It refuses at
  once a draft that uses anything else, such as `.`, `\s`, `[]`, `{,n}`, a negated class (`[^...]`,
  `[^]` among them), `\D` or `\W` (without the `u` flag each would match half of a character outside
  the Basic Multilingual Plane, such as an emoji, where Python matches the whole character) or `\-`
  outside a class (a syntax error with the `u` flag), or that has `patternProperties` or
  `propertyNames`. So a future draft can never be matched with Python's meaning where either
  reading of ECMA-262 differs. None of the 13 draft patterns uses a refused form.
- **Sustained rate**: `concurrency` workers send the probe case, at most `max_requests` requests
  of at most `max_output_tokens` each, until the window of `window_seconds` ends or the request
  budget is used up, whichever comes first, pausing after a failure for `backoff_seconds` or,
  after a rate-limit answer, for the provider's Retry-After when that is longer. A rate-limit
  answer carries no tokens and gives its request back. The rate is the usable replies completed
  inside the window per minute of the whole window; a usable reply is well formed, not halted,
  and holds a tool call or non-empty text. Unusable replies, rate-limited and failed requests are
  counted apart, and the first rate-limit detail is kept. So that a probe that fails is explained,
  the record also holds `failures_by_kind` (every request that ended without an answer, by kind;
  rate-limit answers apart), `first_failure` (the first of them: its kind, when it was sent and its
  redacted reason), `unusable_by_kind` (every reply that arrived but is unusable, by cause: the
  halt's outcome `refusal`, `max_tokens` or `unexpected_stop`, `malformed_reply`, or `empty_reply`
  for one with neither a tool call nor text), `first_unusable` (the first of them: its kind, when it
  was sent and its redacted reason, which names the finish or stop reason, such as `MAX_TOKENS` for a
  reply that thought past the probe's output bound), `elapsed_seconds` and `ended_by`. A local
  error, an access error or a billing stop stops every worker at once.
- **Cost, the approvals and the cap**: list prices come from the price table in
  `bakeoff.json`, each entry with its source page, the date it was read and a status; a
  candidate whose price is unconfirmed is refused, and so is one whose largest request could pass
  the prompt size its price holds for (`prompt_token_limit`, 100,000 tokens for Haiku 5.5). The
  cost of a reply is its reported usage at list price: every prompt token at the input price
  (Claude's uncached, cache-read and cache-write tokens together), a cache write that a reply
  reports anyway at twice the input price (the harness asks for no cache), and thinking tokens
  as output; a reply without usage is charged at its bound. Two limits hold a paid candidate:
  the spend the owner approved for its route in this bake-off (`approved_spend`: USD 25.00 for
  route 4, from `planning/prompts/2026-11-21T040800Z-owner-approves-anthropic-lock-pr-and-claude-spend-up-to-usd-25.md`,
  and USD 3.00 for route 3, from `planning/prompts/2026-11-21T012312Z-owner-allows-agent-generated-db-passwords-and-gemini-spend-up-to-usd-3.md`;
  only the coordinator changes them, after the owner approves more) and the project cap of
  USD 45 (ADR 0006 item 5, read as adopted by ADR 0015, kept by ADR 0036). A paid candidate
  starts only when its projected worst case (every attempt of every case and every probe
  request at an upper bound: one token per 2 characters of the request plus 512 tokens for the
  framing and the tool-use system prompt, and the whole output bound) fits in what is left of
  its route's approval and of the cap, after the prior spend given to `preregister`, the cost
  recorded by earlier result files of the same preregistration, the preregistered worst case of
  each candidate that has a marker but no result (its spend is unknown; see below), and the
  worst cases of the paid candidates admitted before it in this run. A started candidate
  reserves its whole worst case and gives back the unused part when its result is written, and
  every request first reserves its own worst case and is not sent when that could pass the
  candidate's reservation.

## Candidates, list prices and worst cases (prices read 2026-11-20)

| Candidate id | Route | Model | Effort | max_tokens | Price per million tokens (input / output) | Status |
| --- | --- | --- | --- | --- | --- | --- |
| `gemini-3-5-flash-lite` | 3 | `gemini-3.5-flash-lite` | default (minimal) | 2048 | USD 0.30 / 2.50 | confirmed |
| `gemini-3-1-flash-lite` | 3 | `gemini-3.1-flash-lite` | default (minimal) | 2048 | USD 0.25 / 1.50 | confirmed |
| `claude-haiku-5-5` | 4 | `claude-haiku-5-5` | medium | 6144 | USD 0.10 / 0.50 (prompts up to 100,000 tokens) | confirmed |
| `claude-sonnet-5-5` | 4 | `claude-sonnet-5-5` | medium | 6144 | USD 2 / 10 | confirmed |
| `claude-opus-5-5` | 4 | `claude-opus-5-5` | medium | 6144 | USD 4 / 20 | confirmed |

Sources: the Gemini API pricing page (https://aistudio.google.com/docs/pricing.md.txt,
Standard tier; the output price includes thinking tokens) and the Claude pricing page
(https://platform.claude.com/docs/en/about-claude/pricing.md), on which the Claude prices of
the model table of the claude-api skill (cached 2026-11-03) were confirmed on 2026-11-20. No
Claude request sends `inference_geo`, so the US-only multiplier does not apply.

`preregister` prints, with the shipped configuration, these worst cases:

| Candidate id | Worst case |
| --- | --- |
| `gemini-3-5-flash-lite` | USD 0.8319 |
| `gemini-3-1-flash-lite` | USD 0.5260 |
| route 3 in total, against its approval of USD 3.00 | USD 1.3579 |
| `claude-haiku-5-5` | USD 0.3881 |
| `claude-sonnet-5-5` | USD 7.7616 |
| `claude-opus-5-5` | USD 15.5233 |
| route 4 in total, against its approval of USD 25.00 | USD 23.6730 |
| every paid candidate, against the cap of USD 45 | USD 25.0310 |

Every candidate is admitted. What is left, USD 1.6421 of route 3's approval and USD 1.3270 of
route 4's, refuses a paid candidate added to a route unless its worst case fits there. Prior
spend given to `preregister` leaves less and can get the last candidate of a route refused. The
preregistration fixes the admissions before any model call, so a candidate that it refused for
its cost runs only under a new preregistration, into a new directory and with all the spend so
far given as prior spend, after the owner approves more and the coordinator raises the limit that
refused it, that route's `approved_spend` entry or the cap. Running candidates a few at a time
with `--candidate` never admits a candidate that the preregistration refused. Each such run
counts, by route, the spend that the result files already in the directory record and the
preregistered worst case of each candidate that has a marker but no result, whose spend is
unknown; it prints each such candidate and says that it counts it so. This does not refuse
another candidate that the preregistration admitted, because the preregistration admitted the
candidates only while the worst cases of all of them, with the prior spend, fit each route's
approval and the cap together, and a candidate that started never counts for more than its own
worst case: a marked candidate without a result counts exactly its worst case, and a result
records at most the candidate's reservation of its worst case, since no request is sent when its
upper bound could pass that reservation. So what is left always holds the worst cases of the
admitted candidates that have not started. Two things could in theory break this, and neither
does with the shipped figures: a reply that costs more than its upper bound, which errs high (one
token per 2 characters plus 512, and the whole output bound), and rounding, since a recorded cost
is rounded up to the micro-dollar and a meter allows USD 0.000001 over its worst case, a few
micro-dollars that the USD 1.3270 and USD 1.6421 left over absorb.

The figures follow from choices recorded in `bakeoff.json`:

- `max_tokens` 6144 for the three Claude candidates (the implementing agent, 2026-11-20), the
  same for each so that no candidate has more room than another; it bounds thinking and the
  answer together, and it keeps the route's worst case inside USD 25. The Gemini candidates
  keep 2048.
- Effort `medium` for the three Claude candidates (the implementing agent, 2026-11-20): the
  default of Opus 5.5 and Haiku 5.5, and the level the claude-api skill names as the starting
  point for multistep tool use on Sonnet 5.5, whose default is high.
- The probe (`settings_source`): the smallest request of the 50 cases (R05, the smallest in the
  portable style and within 1 percent of the smallest in the Claude style), at most 2048 output
  tokens, at most 40 requests in 120 seconds, 10 workers. The M1 coordinator raised the output
  bound from 1024 and the workers from 8 on 2026-11-21: 2048 tokens leave twice the room for
  thinking before the tool call (a probe reply that thinks past its bound halts at `max_tokens`
  and counts as unusable), and 10 workers keep the threshold within reach while a reply takes
  up to 60 seconds. Round 1 stated wrongly that 8 workers reach the threshold while a
  request takes up to 48 seconds: 8 x floor(120/48) = 16 replies, so 8 workers reached it only
  up to 40 seconds. Doubling the probe's output bound raised the worst cases (route 4 from USD
  22.4237 to 23.6730, route 3 from USD 1.1933 to 1.3579, which also counts the named tool in the
  Gemini requests). The earlier settings, 4 workers and at most 200 requests at each candidate's
  own output bound, would have put about USD 22 on the probe of `claude-opus-5-5` alone.
- A request timeout of 300 seconds (`request_timeout_source`), so that a reply that uses its whole
  6144 tokens is not cut off by the client.

Not confirmed, and recorded as such where it applies:

- which Gemini tier the owner's key bills: the cost is computed at the paid Standard tier even
  if the key is on the free tier;
- that the Claude API accepts every strict tool schema and response schema of the harness: they
  are the SDK's own transform of the drafts, but no request has been sent; the live run checks
  it with `claude-haiku-5-5` first, with no separate paid pre-flight (step 3 below);
- that the Gemini API version `v1` accepts every request of the portable style
  (`parameters_json_schema`, `responseJsonSchema` and the portable schema copies): no Gemini
  request has reached the API yet (the run of 2026-11-21 sent none); the live run checks it with
  `gemini-3-1-flash-lite` alone (step 4 below);
- whether the credit that the owner mentioned can pay for calls made with an API key (open in
  the prompt record of ADR 0036): the harness meters list price only.

## Run it offline

From the assignment directory, with the locked environment (`uv sync --locked --group
spike` once):

```sh
uv run --locked --no-sync python -m unittest discover -s spikes/a3_bakeoff/tests -t .
uv run --locked --no-sync python -m spikes.a3_bakeoff preregister --out-dir .artifacts/a3-bakeoff/dry-run
```

The unit tests use test doubles only (fake model clients, fake clocks, fake SDK calls that
return real SDK response objects, and the real SDK clients over a scripted mock transport that
never opens a socket); a guard fails any test that resolves a name or opens a connection, also
when the code under test catches the guard's error.
Every key in them is a sentinel, every real anthropic client in them is built where the
environment holds no `ANTHROPIC_` variable except those the test sets, and every real
google-genai client is built by the harness's own builder, except the controls that build an
unpinned client on purpose to show what each pin prevents, where the environment holds no
`GOOGLE_`, `GEMINI_`, `SSL_CERT_` or proxy variable except those the test sets.
`test_live_wiring.py` runs both routes as the live run wires them, through `build_client`: it
collects garbage between `build_client` and the first request, and three changes each fail one
of its tests: dropping the reference to the google-genai `Client`, not pinning the base URL, and
a candidate whose client is built outside `build_client` (the end-to-end test runs the command
line with its own client factory and checks that the patched builder built every client); so
does a live client of either route that `build_client` builds without its `AnswerLog`. Some tests send a real
SIGINT, SIGTERM or SIGHUP to their own process, at a chosen point of a run (from a fake client, a
fake clock reading, a fake output stream or a wrapper of a function of the command line), so that
no test depends on timing, some of them together with a fake output stream that then fails as a
closed terminal (EIO) or a pipe whose reader ended (EPIPE) does. Each first gives all three signals
handlers of its own (a fixed set, not the harness's), so that a signal that the harness failed to
take cannot end the test run, and restores the earlier handlers of all three afterwards. One test starts a child process on a
pseudo-terminal, closes that terminal and sends SIGHUP to that child, whose final writes then write
to both of its standard streams; no test sends a signal to any other process.
`preregister` reads no key and calls nothing: it validates the configuration, the cases and the
schemas, prints every candidate's worst-case cost and each route's total against what is left of
its approval and of the cap, and writes the preregistration.

## Run it live (coordinator)

1. Owner prerequisites (plan Section 14, ADR 0036): a Claude API key and a Gemini API key, in
   a dotenv-style file kept outside the repository or in the environment. Before any paid run,
   the cap confirmed again and the owner's approval for each route of at least the route total
   that `preregister` prints; the current approvals, USD 25 for route 4 and USD 3 for route 3,
   cover every candidate. For more, the coordinator raises that route's `approved_spend` entry
   after the owner approves it and notes the new approval in its `source`. Leave
   `ANTHROPIC_CUSTOM_HEADERS` unset and SDK debug logging (`ANTHROPIC_LOG`) off, and for the
   Gemini candidates leave `GOOGLE_GENAI_HTTP_CLIENT` and the proxy variables unset (the
   table above); the Gemini client connects to the Gemini API directly, so confirm before the run
   that the run machine reaches `generativelanguage.googleapis.com` without a proxy (otherwise
   each Gemini candidate is refused at its free lookup, with nothing spent). A run of this version
   needs a new preregistration, into a new directory, with all the spend so far given as prior
   spend (step 2).
2. Preregister once, into a new directory, for example under the ignored `.artifacts/`:
   `uv run --locked --no-sync python -m spikes.a3_bakeoff preregister --out-dir .artifacts/a3-bakeoff/<run> [--prior-spend-usd ROUTE=USD ...]`.
   ROUTE is `claude_api` or `gemini_api` (spend of that route, counted against its approval
   and the cap) or `other` (other paid model spend of the project, counted against the cap
   only). To show that the threshold precedes the run, record the preregistration as evidence
   before step 3. Steps 3 to 5 run under this one preregistration, into the same directory.
3. Run `claude-haiku-5-5` first, alone:
   `uv run --locked --no-sync python -m spikes.a3_bakeoff run --out-dir .artifacts/a3-bakeoff/<run> --env-file <file> --candidate claude-haiku-5-5`.
   It is the cheapest check that the Claude API accepts every strict tool schema and every
   response schema (its worst case is USD 0.3881): its 50 cases send all ten tools and all five
   response schemas, so no separate paid pre-flight is made. Read its result before step 4. A
   schema that the API refuses comes back as HTTP 400 and is recorded as the outcome
   `client_error`, with the API's message in the attempt's `reason`; go on only when
   `summary.outcomes` holds no `client_error` and every case was measured. A refused schema means
   a change to `schemas.py`, which changes the harness digest, so the run after it needs a new
   preregistration and the coordinator's review.
4. Then `gemini-3-1-flash-lite` alone, the cheaper Gemini candidate (its worst case is USD
   0.5260), in the same directory:
   `uv run --locked --no-sync python -m spikes.a3_bakeoff run --out-dir .artifacts/a3-bakeoff/<run> --env-file <file> --candidate gemini-3-1-flash-lite`.
   It is the first check that the Gemini API accepts the portable requests: its 50 cases send all
   ten function declarations (`parameters_json_schema`) and all five response schemas
   (`responseJsonSchema`) on API version `v1`. Read its result before step 5, as for step 3: a field
   or a schema keyword that `v1` refuses comes back as a 400 `INVALID_ARGUMENT` and is recorded as
   the outcome `client_error`, with the API's message in the attempt's `reason`, at cost 0. A
   `client_error` on every case means that the request was refused, not that the model was
   measured, although `pass_gate` then reads fail. Go on only when `summary.outcomes` holds no
   `client_error` and every case was measured. A refused request means a change to `providers.py`
   or `schemas.py`, which changes the harness digest, so the run after it needs a new
   preregistration and the coordinator's review.
5. Then the other three candidates, in the same directory:
   `uv run --locked --no-sync python -m spikes.a3_bakeoff run --out-dir .artifacts/a3-bakeoff/<run> --env-file <file> --candidate gemini-3-5-flash-lite --candidate claude-sonnet-5-5 --candidate claude-opus-5-5`.
   This invocation counts the cost that the result files of steps 3 and 4 record against each
   route's approval and the cap, and prints what is left before it starts. Naming the three keeps
   the exit status 0 when they all complete; without `--candidate` the run would also select the
   two candidates that have results, skip them and read degraded.

A run may name any subset of the preregistered candidates, as often as needed: each run counts,
by route, the spend that the result files already in the directory record and the worst case of
each candidate that has a marker but no result. A run refuses, as a usage error (exit 2) before
any key is read, a candidate that the preregistration does not list, and it refuses a listed
candidate that the preregistration did not admit, even if that candidate would fit what is left
now, because the preregistration fixed the admissions before any model call; to run such a
candidate, preregister again into a new directory, with all the spend so far given as prior
spend.

A candidate runs at most once into one directory, and a marker enforces it. Right before a
candidate's first paid request, after its client is built, its admission is final and its free
Models API lookup is done, the run creates the marker
`.<candidate id>.started` in the directory with exclusive create and syncs it (fsync of the file
and of the directory). It also creates the marker right before it writes the result of a
candidate that sends no paid request (one whose client cannot be built for a reason other than a
refused environment variable, or whose Models API lookup met a billing stop), because only the run that holds a candidate's marker writes that candidate's
result: two runs into one directory never both record one candidate, and no run takes a result
that another run wrote for its own. Once the marker's file exists, nothing removes it, except an
interrupt, an exit request or a failure other than an OS error during its write, after which the
run writes nothing for that candidate. Once the run holds a candidate's marker, every stop that runs
Python cleanup writes that candidate's result, `interrupted`, `stopped_by_billing` or `error`, with
what it measured, possibly no case and no cost: the run registers the candidate before anything
else can stop the run, also a candidate that it records without a case phase (its client could not
be built, or its marker could not be written whole), and writes the result of every registered
candidate whatever stops the run. Only a hard kill or a result write that fails, which the error
stream reports with the cost the candidate committed, leaves a marker without a result. The
candidate's `running 50 cases` line is printed before its marker is created, so that a print that
fails there (a closed terminal, a pipe whose reader went away) stops the run before the marker
exists, and the candidate can run into the same directory later. A later run skips a candidate that
has a result, with or without a marker, as an existing result. It refuses a candidate that has a
marker but no result, because an earlier run of it may have spent money that no result file
records: nothing is sent for it, no result is written for it, its client is not built and, unless
another selected candidate needs the same key, its key is not read, while the other selected
candidates still run and the run exits 1. To run it, preregister again into a new directory with
all the spend so far given as prior spend, as the paragraph on stops that run no Python cleanup
below says.

Keys: only `ANTHROPIC_API_KEY` and `GEMINI_API_KEY` are read, from the file first and then
from the environment; nothing else is read from the file (`NVIDIA_API_KEY` is no longer read). A
value is never printed, logged or stored (only where it was found is printed), and every
recorded or printed text is redacted against the values; a test checks this with sentinel
values. A missing key skips that route's candidates with a message, and the run goes on with
the others.

A candidate whose client cannot be built because `ANTHROPIC_CUSTOM_HEADERS`, a
`GOOGLE_GENAI_HTTP_CLIENT` other than httpx2 or a proxy variable is set is refused before its
marker, with the reason printed and no result written, and the run goes on; once the variable is
unset, the candidate can run into the same directory, since nothing was sent. A candidate whose
client cannot be built for any other reason (its SDK client raises while it is created) is
recorded as an error, and the run goes on with the other
candidates, which run as if it had not been selected: nothing was sent or reserved for it and
no same-key pause is taken for it. The run first creates its marker; its result file then has
`status` `error`, the redacted reason in `error`, no case run and no cost. When another run holds
that marker already, or the marker cannot be created, the candidate is refused instead and this run
writes no result for it (exit status 1). A result is never overwritten, so to try that candidate
again, preregister into a new directory.

When a candidate's marker is not written whole right before its first paid request, no paid
request is sent and nothing is reserved for it, and the run goes on with the other candidates
(exit status 1). If the run created the marker's file but could not write it whole (its write or
a sync failed), the file stays, because it still holds the candidate, and the candidate is
recorded as an error with no cost, its `error` naming the failure. The status is `error` because
that is how the harness records a candidate that a local failure kept from starting, as for a
client that cannot be built; the other statuses name what a provider or a signal did to a phase
that ran. If the marker exists already, it appeared after the run checked for it, so another run
took that candidate into this directory and writes its result: the candidate is refused and this
run writes no result for it. If no file could be created at all (the exclusive create failed for
another reason, a full disk or a missing permission for example), the candidate is refused in the
same way and gets no result, because only the run that holds a candidate's marker writes its
result; it spent nothing, so it can run into the same directory once the cause is fixed.

After a billing stop the run ends at once with exit status 1 (128 plus the signal's number when a
stop signal came after the billing answer, as the exit status paragraph below says), prints the
reason on the error stream and writes the result of every candidate whose case phase ran: the
candidate that met the stop has `status` `stopped_by_billing` and the reason in `error` and
`summary.billing_stop` (one that met it in its Models API lookup gets that result only when this
run holds its marker), and every candidate whose measurement the stop kept from running has the
same status and a reason that names the candidate that met it. Once the owner has resolved the
billing, the candidates that never started can run into the same directory; a candidate that has a
result runs again only under a new preregistration, with all the spend so far given as prior spend.

A candidate's result file is written after its sustained-rate measurement, so when its
case phase ends the harness prints the list-price cost it has committed so far.

Whatever stops a run, a billing stop, an interrupt (SIGINT, which Ctrl-C sends, or SIGTERM or
SIGHUP, which the run answers in the same way), any other exception (a result file that cannot be
written, an output stream that breaks) or an exit request (SystemExit), the harness starts no
further phase and writes the result of every candidate whose case phase ran, with what it
measured. The phase that the stop cut short reads `stopped_by_billing` after a billing stop,
`interrupted` after an interrupt, with the signal named in its `error` (for example `the case
phase was interrupted by SIGTERM`), and `error`, with the exception or the exit request as its
error, after any other exception or an exit request. A candidate whose case phase had ended,
completely or at a rate limit, and whose sustained-rate measurement the stop kept from running gets
`status` `stopped_by_billing`, `interrupted` or `error`, an `error` that says what stopped the run
and where (after an interrupt, `the run was interrupted by SIGTERM while ...`), and incomplete
sustained-rate and A-3 verdicts. After an interrupt in a sustained-rate measurement, no worker
starts another request; requests already in flight finish. The stop is decided before anything
more is printed, a billing stop in a case phase or in a Models API lookup as soon as its answer
ends the wait for it: the lines that report a billing stop (the stop's line and its case's line, or
the line of the lookup that met it) and the line that reports a stopped case phase are printed with
the final writes, and a line or a notice that cannot be printed then is dropped; an exit request or
an interrupt raised while one is printed is noted and acted on once the results are written, as one
raised during a write is. A failure that arrives while a stop signal is still pending (next
paragraph) is recorded as that signal's interrupt. So an output stream that a closed terminal or a
dead pipe breaks changes neither the statuses nor the exit status, whether a write fails once the
run stopped or while the signal was still pending: when its terminal is closed, the run gets SIGHUP
and every write to that terminal fails with an input/output error, and a Ctrl-C that also ends the
reader of a pipe (`... | tee run.log`) sends SIGINT and makes every write to that pipe fail. When
that signal is what stops the run, every result that the stop cut short reads `interrupted` with the
signal named, and the run exits 129 or 130; after a stop of another kind, such as a billing stop,
the statuses name that stop and the signal sets the exit status, also when the signal and the
broken stream come right after the billing answer, before any line that reports it. Each of these
final writes is attempted on its own: a result that cannot be written (also
when a file that this run did not write already holds its path) is reported on the error stream
with the list-price cost its candidate committed, and the other results are still written. A
second signal, any of the three, during the final writes is held back until they are done, and an
interrupt or an exit request raised inside one write is noted and that write is attempted once
more. The run installs its handlers for the three signals only while it runs and restores the
previous ones when it returns; a signal that was ignored when it started, such as SIGHUP under
`nohup`, stays ignored.

How the run takes a stop signal: the first SIGINT, SIGTERM or SIGHUP interrupts the run at once
while the run waits, that is for a reply, in a pause (a rate-limit wait, the pause after a failure
without an answer, the pause between two phases on the same key), for the sustained-rate
measurement's workers (also while they are submitted), for a client to be built or for a Models API
lookup. Anywhere else it stays pending until the next such wait or the next checkpoint. There are
three kinds of checkpoint: before every attempt of a case (before the attempt reserves or sends
anything), at the start of each candidate (before anything of it is printed, checked or built) and
at the start of each sustained-rate measurement. So an interrupt never cuts short the bookkeeping
between two waits: the record of a case, the return of a phase's records, a candidate's marker,
reservation and entry, or the write of a result; and a request that the interrupt kept from being
sent costs nothing. Whatever arrives while the signal is pending and breaks a phase or reaches the
schedule is recorded as the pending signal's interrupt, exactly as if the signal had been raised
inside a wait: a failure (a print that the same closed terminal or dead pipe fails, or any other
exception raised between two waits), an exit request (SystemExit) or an interrupt that no signal
raised. The phase reads `interrupted` with the signal named, every result that the stop cut short
names it, and the run exits with 128 plus its number; an exit request that arrived so is still
raised again once the results are written. The failure itself is not recorded: the signal came
first, and the failure is most often the broken output stream that the same event caused. A failure
that came before the signal keeps its own record, also when the signal comes while a measurement
that the failure broke waits for its requests in flight; so does a failure that the run handles
where it happens (a marker that cannot be written whole, a client that cannot be built, a failed
Models API lookup). In both cases the pending signal then stops the run at the next checkpoint, if
one follows, and decides the exit status. A billing stop in a case phase or in a Models API lookup
keeps its record too: it is decided as soon as its answer ends the wait for it (the request or the
lookup), so a stop signal that comes after that, and a print that then fails, change neither the
billing stop nor the statuses, and since no wait or checkpoint follows, the signal only sets the
exit status. In a sustained-rate measurement the stop is decided once the requests in flight have
finished, so a signal that comes while they finish interrupts the measurement, as in any wait.
Every stop signal after the first, of any of the three, is held back until the run returns, whether
the first has interrupted the run already or is still pending: while the phase that the first one
stopped hands back its records, while the stop is decided and during the final writes. A stop
signal that comes after the last phase, or after a stop of another kind,
is never raised, because no wait or checkpoint follows; it only decides the exit status. The first
one that came is the one that interrupts the run. This matters for the commands of steps 3 to
5, which run under `uv run`: uv forwards to the Python process the SIGINT, SIGTERM or SIGHUP that it
receives (checked with uv 0.12.18), and that process stays in uv's process group, so a signal to
the job's process group (a closed terminal, a dropped SSH session, `kill %1`) reaches it twice,
microseconds apart. The run stops once, writes the result of every candidate whose case phase ran
and exits with that signal's status.

An error that a result records, and an error that a run reports on the error stream once
it has started its candidates, names a file by its path relative to the output directory
and any other local path as `[local path]`, so neither the home directory nor an account
name in a temporary directory's name reaches a result file. (A configuration or usage
error, reported before any candidate starts, names the file it concerns as given.)

Two things leave spend in no result file: a hard kill, that is a stop that runs no Python
cleanup (SIGKILL, power loss, an interpreter crash), which writes no result for a candidate
whose phases had not finished, and a result that cannot be written. A candidate gets its marker
before its first paid request, so either leaves the marker of such a candidate without a result,
and a later run into the same directory refuses that candidate (exit status 1) and counts its
preregistered worst case in what it prints as left, while the other candidates still run. To run
such a candidate, preregister again into a new directory and give `--prior-spend-usd ROUTE=USD`
for each route all the spend so far: the earlier prior spend, the cost that the written result
files record, the cost that the error stream reported for each result that could not be written
and, for each candidate that a hard kill left without a result, nothing if its case phase never
started (no `running 50 cases` line, which comes right before its marker and its first request, was
printed for it), its printed case-phase cost if its case phase ended and its sustained-rate
measurement never started (no `sustained rate:` line was printed for it), and otherwise its worst
case from the preregistration, because the spend of a phase that a hard kill cut short is printed
nowhere.

Exit status: 0 when every selected candidate ran to completion; 1 when the run degraded (a
candidate skipped for a missing key or an existing result, refused for its price, its cost, its
preregistration, a marker without a result, a marker that another run holds or that cannot be
created, a Models API lookup that met an access error, a transport error or a timeout, or an
environment variable that the harness refuses, recorded as an error because its client could not be built or its marker could not be written
whole, stopped early (also by a local error or an access error), stopped by rate limiting or
stopped with the whole run by a billing stop) or an unexpected error stopped it, with the result of every started candidate written; 2
for a usage or configuration error, including a candidate that the preregistration does not list
and a configuration, case file, schema or harness source that changed since the preregistration;
128 plus the signal's number after a signal, that is 130 after SIGINT (Ctrl-C), 143 after SIGTERM
and 129 after SIGHUP, also for a signal held back during the final writes, for a signal that came
twice (under `uv run`), for one that came after the last phase and stopped nothing, for one that was
pending when a failure arrived, for one that came after the answer of a billing stop, and after a
closed terminal or a pipe whose reader ended with the same Ctrl-C, whichever of the signal and the
failing write comes first, with the result of every started candidate written. When more than one
signal comes, the one that stopped the run decides, or, after a stop of another kind or when none
stopped it, the first one that came. An exit requested from inside the run (SystemExit), also while
the stop's lines are printed, during the final writes and while a stop signal was pending, is raised
again once those results are written. `python -m spikes.a3_bakeoff` releases the standard streams before
the interpreter exits: output that can no longer be written (a closed terminal, a pipe whose
reader went away) is dropped, because the interpreter would otherwise fail to flush it at shutdown
and exit with status 120 in place of the run's own.

## What it records and where

Everything goes to the directory given with `--out-dir`; nothing is written elsewhere.

- `preregistration.json` (schema `a4-a3-bakeoff-preregistration/5`), written before any model
  call: the digests of the configuration, the cases, the schemas and the harness source; the
  gate (50 cases, 2 attempts, 48 passes needed), the one tool rule of both routes, the statement
  that tool choice without a named tool is not measured, the stop rule (which stops let a
  reply's content be read) and the verdict rule; the rate-limit settings and rule; the
  billing-stop rule; the local-error rule; the access-error rule; the identity-lookup rule; the
  request timeout and why; the sustained-rate
  settings with the threshold, the probe's output bound, the reasons for the settings and the
  probe's scope; the cap, each route's approval with its source, the prior spend by route, the
  remaining cap and, per route, the remaining approval and the worst-case total of its paid
  candidates, and the total of every paid candidate; and per candidate its route, request style
  and tool rule, effort and `max_tokens`, price status, worst-case cost and admission.
- `<candidate id>.json` (schema `a4-a3-bakeoff-result/5`), one per candidate run, never
  overwritten: the candidate (its effort included) and its price entry, its request style (what
  its route is sent, that the expected tool is named, the one tool rule and the tool-choice
  statement), the model identity that the provider's Models API gave (for a Claude candidate
  its id, display name, lifecycle and `created_at`, for a Gemini candidate its name, version and
  display name; when it was read, or the error of a failed lookup), the
  preregistration's digest, the status and the error (that of a phase that broke or the signal
  that interrupted it, why its client could not be built or its marker could not be written, a
  billing stop's reason, a local error's or an access error's reason, or what stopped the run
  before its measurement;
  without key values or
  local paths), both phases (status, times, error, the pause before each), the spend it ran under
  (its route, the route's approval and both remainders at its start, its reserved worst case, its
  meter limit), and a `summary` with `n`, `passes`, `required_passes`,
  the three verdicts and their rule, the measured failures and those without any answer, the
  cases not measured (for rate limiting, a billing stop, a local error or an access error) or not
  run, the billing stop's reason or null, the local error's and the access error's reasons or null
  and the rules of both,
  `p95_latency_ms` (nearest rank over every attempt), `median_latency_ms`,
  `p95_case_latency_ms`, the rate-limit answers and waits of the case phase,
  `sustained_requests_per_minute` with its threshold and scope and why and after how long the
  measurement ended, the key's tier, input, output and
  reasoning token counts, the list-price cost and its basis, the outcome counts (refusals and
  stops at `max_tokens` among them) and the model versions the provider reported; then the
  sustained-rate counts with their rate-limit answers, any billing stop, local error or access
  error, the
  failures by kind with the first one's redacted reason, the unusable replies by cause with the
  first one's redacted reason, `elapsed_seconds` and `ended_by`, and,
  per case, every attempt with its latency, outcome, reason, stop reason, the `stop_details` of a
  refusal, tool names, argument and output excerpts (at most 500 characters, redacted, hidden
  reasoning removed), tokens and cost, every rate-limit answer and any billing stop, local error
  or access error. Hidden reasoning is never read from a reply. Round 5 raised both schemas from
  4 to 5: the result gained the failure kinds `local_error` and `access_error` and their fields,
  the sustained-rate record's new fields and the Gemini model identity; the preregistration
  gained `local_error_rule`, `access_error_rule`, `identity_lookup_rule` and the gate's
  `stop_rule`, a rate-limit rule that names the Gemini 503, and corrected texts of its verdict
  rule and its probe scope. The fixes of round 5's two reviews changed what version 5 holds
  without another bump, because no live run and no recorded evidence has used version 5 yet (the
  run of 2026-11-21 wrote version 4): the second review added the sustained-rate record's
  `unusable_by_kind` and `first_unusable`, and the redirect and the error answer whose body cannot
  be read to the access-error rule that both documents carry. The configuration schema (`a4-a3-bakeoff-config/3`) and the case
  schema (`a4-a3-bakeoff-cases/1`) are unchanged.
- `.<candidate id>.started`, one marker per candidate that a run took into the directory: created
  with exclusive create (`O_CREAT | O_EXCL`) and synced right before the candidate's first paid
  request, or right before the result of a candidate that sends none is written (its client could
  not be built for a reason other than a refused environment variable, or its Models API lookup
  met a billing stop), because only the run that holds a
  candidate's marker writes its result. Once its file exists it is never removed or overwritten,
  except after an interrupt, an exit request or a failure other than an OS error during its own
  write (the run then writes nothing for that candidate); a marker whose write failed with an OS
  error stays, possibly incomplete. Once a run holds it, every stop that runs Python cleanup writes
  the candidate's result, so only a hard kill or a result write that fails (reported with its cost)
  leaves a marker without a result. It is ASCII text: what it means, the candidate, the UTC time
  and the preregistration's SHA-256, with no key, no secret and no local path. Its name does not
  end in `.json`, so nothing reads it as a result; a run refuses a candidate that has a marker but
  no result.

The JSON files are ASCII, strict JSON with sorted keys. They are drafts: keep them and the
markers in an ignored or scratch directory until they are reviewed, and copy only the reviewed
JSON files into `planning/evidence/`.
