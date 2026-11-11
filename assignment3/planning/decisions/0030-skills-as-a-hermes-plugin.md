# ADR 0030: Five Skills Delivered as One Hermes Plugin; Search Through Tavily

- Captured at (UTC): 2026-11-11T13:25:03Z
- Status: accepted as an agent design under ADR 0009 (owner adopted the
  arrangement). The search backend is an agent proposal the owner was told about
  and may still change.
- Relevant milestone: M3; affects M4, M6, M7.
- Source: [start M3](../prompts/2026-11-11T131105Z-start-m3-in-parallel-with-m2.md);
  evidence `planning/evidence/m3-skills-live-load-20261111.json`.
- Decision ID: D30. Refines D8 (ADR 0009).

## Context

Terminal, code-execution and file toolsets are disabled on every platform
(ADR 0010), so a skill cannot rely on the agent running scripts. The M1 spikes
showed that plugin tools work when their toolset is listed per platform and
tool search is off.

## Decision

1. The package `a3_assistant` is a Hermes plugin that registers the tools of
   five skills in the toolset `a3_assistant`: calendar, email (read and draft
   only), web search, weather, and the original deadline-radar skill.
2. Every tool returns JSON, never raises to the agent, and turns any upstream
   failure into a readable message (degrade, not crash).
3. Content from email, calendar entries and web pages is returned in fields
   marked untrusted with a fixed notice; the injection defense of M4 builds on
   this.
4. The Google client has no send call. Sending is a separate gated tool in M4.
   Until the credential broker exists, the token comes from an environment
   variable and the tools answer "not configured" without it.
5. Weather uses Open-Meteo (no key). Web search uses the Tavily REST API with a
   key read at call time; without a key the tool answers "not configured".
6. The deadline-radar skill is self-contained under `skills/deadline-radar/`
   (the future public repository root, tap layout `skills/<name>/SKILL.md`).
   The plugin loads its script by file path and exposes it as tools, so the
   deployed agent can use it without a terminal.
7. The package uses relative imports only: Hermes loads a plugin under its own
   module name, and an absolute self-import made the first real load fail.

## Alternatives

- The bundled Hermes google-workspace skill: rejected, it needs the terminal
  toolset and has a send command guarded only by prompt text.
- The built-in Hermes web toolset: possible, but then the search path has no
  test of ours against a fake upstream.

## Consequences

- Grading risk: calendar, email and search are unverified against real accounts
  until the owner creates the test Google account and a search key; grader
  tasks on those skills cannot pass before that.
- Grading risk: local Gemma printed tool calls as text in 3 of 3 attempts with
  this plugin, so skill requests must reach the cloud model (router rule
  tool_task). If the cloud route is down, skills are effectively unavailable.
- Technical risk: Google API request shapes are tested only against fakes.
