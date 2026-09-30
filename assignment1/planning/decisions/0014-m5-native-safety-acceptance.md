# ADR 0014: M5 Native Fault, Privacy, and Complete HTTP Acceptance

- Status: accepted implementation choice within owner-authorized M5.
- Owner prompt: [start M5](../prompts/2026-09-30T031603Z-start-m5.md).
- Branch: `a1/m5-failure-safety`.
- Starting revision: `e4ddf50eeccc6894f277e2b29216b04fd81c22ba`.
- Requirements: ERR-01/02/03, SEC-01, QUALITY-01, T-SEC-01 through T-SEC-06,
  T-API-01, T-MEM-01/02, T-AGENT-01/02/03/04, OWNER-02/03/05/06/07/08/09/10/11.

## Context and demonstrated audit gaps

M4 passed bounded grounded behavior on its frozen implementation. Existing error
unit tests use explicitly labeled adapter/provider doubles. M5 must exercise real
protocol faults and complete native HTTP behavior before containerization.

Static inspection identified three boundaries requiring meaningful regression
checks: forecast coordinates are not constrained to a prior public geocode in the
current turn; geocoding accepts address/contact/control-text shapes; telemetry may
open a FIFO or append/chmod through a pre-existing hardlink. A deeply nested tool
JSON value and malformed MCP envelopes also need safe classification checks.
Static findings are not claims of executed fault tests; retain the later outcomes.

## Decisions

1. Enforce forecast provenance in the agent's current turn. A forecast must use an
   exact coordinate pair from successful geocoding in an earlier model round.
   Deny direct, same-round, mismatched, failed, stale, and cross-session dependency
   attempts before transport. Keep tool choice semantic and permit direct answers.
2. Apply a conservative public-place text boundary before geocoding: permit common
   international place-name characters, reject control characters, coordinates,
   street-address/contact/URL shapes and recognized credentials. This is scoped
   input validation, not a comprehensive personal-data detector or public-place
   identity proof. Retain fixed upstream endpoints and existing schema limits.
3. Secure telemetry creation and rotation using descriptors. Reject symlinks,
   non-regular objects and multiple hardlinks before writing or changing modes;
   validate backups and keep new logs private. This is local path robustness,
   not an operating-system sandbox against a hostile same-user process.
4. Add a dedicated test-only newline JSON-RPC subprocess. The actual installed
   MCP client and adapter discover/call it; deterministic modes produce startup
   EOF, interrupted calls, isError, malformed payload/envelope, deep JSON and
   timeout. This fixture is not one of the three production MCP integrations.
5. Verify error outcomes, error-status ToolMessages, bounded requests, private
   telemetry, cancellation/cleanup and subsequent usable HTTP requests with the
   production app and explicit offline model doubles. A terminated MCP child is
   not automatically reconnected: service/no-tool recovery must not be described
   as restoration of that child; restart restores the failed integration.
6. Test malicious tool output against enforced capability, file, coordinate, and
   endpoint restrictions. Do not claim language-model immunity to every prompt
   injection. Original allowed tools and resource bounds remain authoritative.

## Current behavior evidence and native HTTP gate

Preserve historical M4 reports unchanged and archive its published held-out suite
before replacement. Runtime changes invalidate the active M4 freeze. After M5
fixes and offline checks pass, rerun development with the reusable M4 evaluator,
freeze current inputs/model against accepted evidence, and independently author
fresh held-out cases. Never tune on held-out results while calling them unseen.
CI should validate the active suite and exact freeze without paid services.

Add an explicitly invoked M5 verifier which starts the actual main.py launcher
with all three MCP servers on a loopback TCP port. Verify seven invalid requests
before model work, then ten valid chats: no-tool reasoning, a bundled note,
current official search, dependent weather, interleaved A/B marker storage and
recall, fresh-session isolation, and actual previous-question recall. Correlate
responses and metadata to one instance and distinct requests; use bounded reads,
transient synthetic public markers, safe reports and verified owned-process cleanup.
Detailed grounding/provenance comes from the renewed real M4 behavior reports;
the socket run supplies the complete current native HTTP/memory integration gate.

## Bounded execution and evidence

Ordinary pytest and CI make no OpenAI, Tavily-search, or weather API requests.
Fault fixtures use only owned local subprocesses. Offline M5 mode validates its
contract/environment without starting MCP or provider clients.

The native online run permits ten valid chats, four model calls and three tool
attempts per chat, 512 output tokens per model call, a 90-second production request
deadline, and a 900-second supervisor. It has no automatic retry. The two planned
renewed behavior suites each retain four chats, sixteen model calls, and one real
call per exposed capability. The combined upper bound is 72 model calls and
36,864 configured output tokens; actual input tokens and charges are unknown until
measured. Additional corrective runs require a recorded reason and fresh evidence.

Reserve immutable reports before work. Retain source/dependency and case hashes,
boolean criteria, safe failure categories, counts, known usage and cleanup.
Never store raw replies/tool output, hidden reasoning, credentials, or private
locations. Use only reviewed generic educational fixtures, synthetic arithmetic
and memory markers, public documentation queries and public cities online.

Reproduce from an assignment-only copy with fresh locked installs and no provider
credentials. Run relevant regression/static checks, audit dependencies, inspect
Git exclusions and staged/history scans, then deliver through exact-head push and
PR CI followed by a GitHub merge. M5C, GCP M6, and final M7 remain separate gates.

## Primary references checked

- [MCP tools specification](https://modelcontextprotocol.io/specification/2025-11-25/server/tools): distinguish protocol errors and tool execution errors; results and descriptions are untrusted.
- [Python file descriptor operations](https://docs.python.org/3/library/os.html): descriptor open, fstat, fchmod and platform open flags.
- [Open-Meteo geocoding contract](https://open-meteo.com/en/docs/geocoding-api): public location-name searches return coordinate candidates; the API's broader accepted input is narrowed for this application.
