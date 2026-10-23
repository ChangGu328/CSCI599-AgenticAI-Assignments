# ADR 0021: Cloud Run Readiness Defaults and Integration Health

- Status: accepted implementation choice within the owner-authorized audit repair;
  decisions 3 and 5 are amended by [ADR 0023](0023-pre-m5c-runtime-hardening.md). A
  Tavily discovery failure no longer stops startup, and `/health` returns 503 only
  for a failed local stdio child; an unavailable Tavily is reported with HTTP 200.
- Owner prompt: [fix medium and low findings](../prompts/2026-10-01T071451Z-fix-medium-and-low-audit-findings.md).
- Decision snapshot: [readiness decision](../evidence/readiness-decision-20261001.json).
- Branch: `fix/a1-audit-medium-low`.
- Addresses audit findings M1, M2, M3, M4, M5, and the health-label part of L3.

## Context

The audit found deployment risks that do not need a container to fix:
- The gateway requires Node exactly v24.21.0, but its error did not say which
  version it found or how to provide the right one.
- The service binds `127.0.0.1` unless `HOST` is set, so a Cloud Run container
  without that variable fails its health check.
- Tavily must be discovered during startup, with no retry for a transient failure.
- A dead stdio MCP child is never reconnected, and `/health` still reports `ok`
  with a milestone label.
- Metadata logs go to a local file that Cloud Logging does not collect.
- Idle memory was about 349 MB against the handout's 512 MiB example.

## Decision

1. On Cloud Run, which sets `K_SERVICE`, `HOST` defaults to `0.0.0.0`. Elsewhere it
   stays `127.0.0.1`. An explicit `HOST` always wins.
2. `A1_LOG_DESTINATION` selects `file` or `stdout` for the same allowlisted metadata
   records. It defaults to `stdout` on Cloud Run and `file` elsewhere. The stdout
   path writes no files.
3. Each MCP server's discovery gets up to three startup attempts, with one- and
   two-second pauses. Every attempt uses a fresh client. A failed attempt's
   resources are closed before the next one. After three failures, startup still
   fails with a sanitized error, so the platform can retry the instance.
4. The gateway tracks whether each integration is available. A transport failure
   marks a stdio server unavailable at once, because its child process is gone;
   later calls fail fast. The remote Tavily server is marked unavailable after
   three consecutive transport failures, and becomes available again after a
   success.
5. `/health` reports `{"status", "instance_id", "tools", "integrations"}` with each
   server's availability. It returns HTTP 503 with status `degraded` when any
   integration is unavailable, so a Cloud Run liveness probe on `/health` restarts a
   broken instance. Milestone labels are removed. Health still makes no provider
   or remote call.
6. The Node check now reports the required and found versions, and says that a
   distribution package is not a substitute. `../../../CLAUDE.md` and the README require the
   image to install the exact official release (checksum-verified, or copied from a
   matching official Node image stage). They also require at least 1 GiB of memory,
   a liveness probe on `/health`, and a request timeout covering the turn deadline.

## Alternatives

- Live reconnection of dead stdio children would mean entering MCP contexts in a
  different task from the one that exits them, which the SDK forbids. Restart through
  health is simpler and keeps one owning task.
- Degrading permanently without Tavily at startup would hide a missing required
  integration; rejected.
- Pinging remote servers from `/health` would make health checks cost network calls
  and contradicts the bundled guidance that health checks stay inexpensive; rejected.

## Consequences

- An instance whose integration fails reports 503. If the deployment configures a
  liveness probe, the platform restarts it and in-memory sessions are lost.
- The health response contract changes; the verifiers and tests follow it.
- The Dockerfile, image build, and Cloud Run settings remain M5C and M6 work.
