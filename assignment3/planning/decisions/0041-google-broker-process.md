# ADR 0041: Google Broker as a Separate Loopback Process

- Captured at (UTC): 2026-11-12T04:11:15Z
- Status: agent proposal, built on the M4 branch. Not confirmed by the owner.
  The process-user question is left open for M7.
- Relevant milestone: M4; affects M5, M6, M7, M8.
- Source: [M4 session brief](../prompts/2026-11-12T040238Z-m4-session-brief-from-coordinating-session.md);
  ADR 0010; ADR 0022; pinned Hermes source v0.22.7 (read only).
- Decision ID: D41.

## Context

ADR 0010 puts the Google token with a broker that agent tools cannot read.
The M0 to M3 audit recorded that the spike container ran as one non-root
user with no capabilities, so a second user cannot be started from a
non-root entry point. T-SEC-08 has an offline part (refusal without an
approval record, a replaced token used with no restart, no token bytes in a
tool result) and a deployed part (file permissions).

## Decision

1. A new package `src/a3_broker` (standard library only) runs as its own
   process and listens on loopback. It is the only code that reads the OAuth
   client file and the refresh-token file, the only code that calls the
   Google token endpoint, and the only code with a Gmail send call.
2. It exposes named operations only: calendar list and insert, mail list,
   read and draft, and the send-request, approve, execute and cancel steps
   of ADR 0040. There is no operation that returns a token, and error text
   is scrubbed of token values.
3. The token files are checked on every call; a changed file drops the
   cached access token, so a re-authorization needs no restart.
4. The broker owns the pending requests, the approval records and the
   recipient allowlist. It checks the approver identity against its own
   configured owner ID.
5. The plugin talks to the broker over HTTP with a shared key and keeps the
   existing tool code: a broker-backed client has the same methods as the
   direct client. Without a broker address the plugin falls back to the
   direct client with an environment token, for local development only; the
   isolation check reports that mode.
6. A broker that is down degrades to a readable "not available" tool answer.

## Alternatives

- Token in the agent process environment (M3 state): any code in the process
  can read it; rejected for the deployed build.
- Unix socket with peer-credential checks: better, but only meaningful with
  two users; revisit in M7.
- Broker inside the plugin: no separation at all.

## Consequences

- Grading risk: "under a different user" is not delivered by M4. With one
  container user the separation is a process boundary and a narrow
  interface, not a permission boundary; the audit must say so, or M7 must
  add the second user. The shared key lives in the agent process.
- Technical risk: one more process to supervise and one more failure mode
  for mail and calendar. The broker imports the plugin's Google client
  module, so the image must put the repository root on its path. The
  approver identity is reported by the plugin, not seen by the broker.
