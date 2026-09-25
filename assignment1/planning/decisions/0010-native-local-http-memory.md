# ADR 0010: Native Local HTTP and Session Memory

- Captured at (UTC): 2026-09-25T22:15:10.285196+00:00
- Status: agent implementation decision within owner-authorized M2.
- Source: [M2 start request](../prompts/2026-09-25T221106Z-start-m2.md).
- Branch: a1/m2-local-http-memory; base: 2c3f0676c7ce047eb7ce7aac0e29628fccfc4d60.
- Requirements: API-01, MEM-01 through MEM-04, QUALITY-01, SEC-01, OWNER-02 through OWNER-11.

## Decision and boundaries

FastAPI lifespan creates one model client, compiled LangGraph, and native
InMemorySaver per process. Map session_id directly to thread_id. M2 has a real
model-driven no-tool response path; production MCP and semantic tool selection
remain M3/M4. Use the owner's configured model; the example default becomes the
M1-verified gpt-5.6-sol. Preserve the real ignored .env unchanged.

Keep HTTP validation, safe configuration, provider access, graph/memory, and
metadata-only telemetry separate. Use the Responses API with explicit store=False,
no previous_response_id, no SDK retries, and bounded output/time. Configure none
reasoning only for the exact two model IDs already checked in M1; never retain
hidden reasoning. Pass credentials only to the fixed official OpenAI endpoint;
disable environment proxies, SDK debug logs, and inherited tracing. Application
conversation state lives in native local checkpoints, not an application history
map or OpenAI server-side conversation object.

The graph appends a human/assistant pair only when the model node returns a valid
answer. Pending failed input may remain in native checkpoint state but is not
conversation history used for the next model request. Serialize same-session
requests and bound total in-flight work. Defaults: 128 sessions, 32 successful turns
per session, at most twice that many attempts, 8 in-flight requests, 60-second
request deadline, 45-second model timeout, and 512 output tokens. Cap HTTP bodies at
32768 bytes, queries at 4096 characters, session IDs at 128 ASCII identifier
characters, and response text at 12000 characters. Return controlled English
errors on limits/failures. Reject new work at capacity instead of silently evicting
successful conversation history. No automatic retries or success claim on failure.

The native instance memory is intentionally bounded and volatile. Restart resets
it; exhausted sessions require a new ID subject to capacity, and a full instance
requires restart. A caller-chosen session ID is not authentication. Bind to loopback
by default, use one worker, and document those local-development limits. Container
and cloud behavior remain unverified future milestones.

Automatically retain safe runtime metadata in bounded ignored JSONL logs: generated
request/instance IDs, pseudonymous session tag, model identifier, outcome/error
category, duration, usage counts, and zero tool calls for M2. Never persist query,
response, credential, raw session ID, provider exception body, or private reasoning
in process logs. Native in-memory history necessarily contains conversation content.
Retain curated English evidence separately through the immutable workflow ledger.

## Alternatives and validation

A custom history dictionary would violate the native-memory requirement. Multiple
workers or unbounded sessions complicate memory guarantees. Early Docker/GCP work
conflicts with the owner's explicit sequence. Keep those outside M2.

Offline tests use clearly labeled model doubles with real LangGraph/checkpoints to
exercise HTTP validation, recall/isolation, ordering, limits, failure recovery, and
safe errors/logging. Then run at most six real model calls through a fresh local
HTTP process, retaining only reviewed counts/statuses and verifying interleaved
sessions and a no-tool response. Repeat standalone checks without semester roots.
Record actual results before M2 completion; a plan or fake model pass is insufficient.

## Sources inspected

- https://developers.openai.com/api/docs/models/gpt-5.6-sol
- https://developers.openai.com/api/docs/guides/migrate-to-responses
- https://docs.langchain.com/oss/python/langgraph/add-memory
- https://fastapi.tiangolo.com/advanced/events/
- Pinned installed ChatOpenAI, LangGraph, and checkpoint implementations.

store=False controls response application state; it is not a claim of account-wide
zero data retention. Model aliases and live provider behavior can change and must
be verified at release.
