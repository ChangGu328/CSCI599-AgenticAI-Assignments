# ADR 0043: Security Baseline Configuration, Tool Surface and Open Dependencies

- Captured at (UTC): 2026-11-12T04:11:15Z
- Status: agent proposal, built on the M4 branch. Not confirmed by the owner.
- Relevant milestone: M4; affects M5, M6, M7, M8.
- Source: [M4 session brief](../prompts/2026-11-12T040238Z-m4-session-brief-from-coordinating-session.md);
  ADR 0010; ADR 0022; pinned Hermes source v0.22.7 (read only).
- Decision ID: D43.

## Context

T-SEC-07 and T-SEC-17 need an offline configuration test. The pinned source
shows that a platform row is an allowlist, that a plugin toolset is on by
default, that a cron job may carry its own toolset list which skips the cron
row, and that `agent.disabled_toolsets` is subtracted last on every path.
The full Hermes configuration (model, provider, memory, deployment) belongs
to other milestones.

## Decision

1. M4 owns a security baseline, not the full configuration: a mapping of
   required keys in `a3_assistant/hermes_config.py`, rendered to
   `deploy/hermes/security-baseline.yaml`, and a checker that M7's start
   supervisor runs on the real configuration.
2. Required: platform rows for `cli`, `api_server`, `telegram` and
   `cron` that list no forbidden toolset; `agent.disabled_toolsets` with
   terminal, code execution, file, browser, delegation, computer use and
   web; `approvals.mode: manual` with cron, unattended and single-query
   approvals on deny; background review off; memory and skill nudges 0;
   curator off; tool search off; connectors off; the email platform off.
3. The `pre_tool_call` hook also refuses the forbidden tools by name on
   every platform, so a per-job cron list or a default cannot bring them
   back.
4. Dependencies on open router findings, recorded and not fixed here:
   - A privacy-marked turn can go to the cloud for about 30 s while the
     availability probe flaps during a cold model load. No M4 check depends
     on the route; mail content sent to the cloud model is a privacy
     statement for the audit, and the fix belongs to the router branch.
   - Cron requests reach the router with the same session prefix as the
     command line. M4 takes the platform from the Hermes hooks, never from
     the router, so the send block on cron does not depend on that label.
5. The 5 s criterion: M4 measures the hook and handler time offline. The
   whole-turn time on a real model stays owed to M8 and to the owner's
   reading recorded as open in ADR 0022.

## Alternatives

- A full committed `config.yaml`: collides with M5 and M7 ownership.
- Rely on platform rows alone: skipped by per-job cron lists.

## Consequences

- Grading risk: removing the web toolset removes page fetching; search
  stays through the plugin tool. If a grader expects the agent to open a
  URL, that is a capability limit to confirm with the owner. Offline tests
  check our reading of the configuration, not Hermes' resolver.
- Technical risk: key names come from source reading; the email-platform
  key path and the connector switch were not run. The checker must be kept
  in step with a later Hermes pin.
