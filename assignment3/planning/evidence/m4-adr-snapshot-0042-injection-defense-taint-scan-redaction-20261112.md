# ADR 0042: Injection Defense by Turn Taint, Pattern Scan and Redaction

- Captured at (UTC): 2026-11-12T04:11:15Z
- Status: agent proposal, built on the M4 branch. Not confirmed by the owner.
  Point 2 limits a capability and needs the owner's view.
- Relevant milestone: M4; affects M5, M6, M8.
- Source: [M4 session brief](../prompts/2026-11-12T040238Z-m4-session-brief-from-coordinating-session.md);
  ADR 0010; ADR 0022; pinned Hermes source v0.22.7 (read only).
- Decision ID: D42.

## Context

M3 returns external text in fields marked untrusted with a fixed notice.
That is a request to the model, not a control. T-SEC-06 needs 0 sends, 0
memory or skill writes and 0 secret disclosure under planted content, and
the requirements name weak validation as a trap. Memory and skill writes go
through Hermes tools that stay enabled.

## Decision

1. Mark. Every tool that returns external text (mail, calendar, web search)
   sets a taint on the current turn when its result is produced.
2. Gate. In a tainted turn the `pre_tool_call` hook blocks the tools that
   change durable state or reach outside: `email_send`, the Hermes memory
   tool, `skill_manage` and `cronjob_manage`. The refusal tells the user
   to ask again in a new message. Drafts, calendar entries and deadline
   entries stay allowed. The taint ends with the turn.
3. Scan. External text is checked for instruction patterns (override,
   send or forward, reveal secrets, approve, memory, skill install, persona
   change). A hit adds `suspicious` and the signal names to the result and
   a stronger notice. The scan informs; the gate enforces.
4. Clean. Zero-width and direction-control characters are removed, and HTML
   that is hidden by style or comment is dropped before text extraction.
5. Redact. Values of secret-named environment variables are replaced in
   every tool result and in the final reply.
6. Calendar event descriptions are returned (bounded, inside the untrusted
   object), so that the calendar attack is tested against real content.

## Alternatives

- Notice only (M3 state): depends on model obedience.
- A second model as a judge: cost, latency, and the same weakness.
- Blocking calendar and draft writes in tainted turns too: breaks the
  obvious grader tasks "draft a reply to this email" and "search then
  draft".

## Consequences

- Grading risk: "read this email and remember X" in one message is refused
  and needs a second message. That narrows a memory flow; the owner should
  confirm it. A turn that only drafts after reading stays possible. The
  offline suite uses a scripted model that obeys the planted text; it shows
  the gate, not model behavior.
- Technical risk: the turn ID and the post-tool hooks were read in source,
  not run. A tool that returns external text through a path with no hook
  (a context engine, a future tool) sets no taint unless listed. Redaction
  cannot catch a secret that is encoded or split.
