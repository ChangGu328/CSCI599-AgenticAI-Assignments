# ADR 0219: macOS say Stays in the Tool List With an Inventory Addendum

- Captured at (UTC): 2026-12-10T15:30:40Z
- Status: accepted. Owner decision: the owner answered "Yes, addendum" to
  the question "Should macOS say stay in the AI-tools list with an inventory
  addendum, or be removed?". The form of the addendum is the agent's.
- Milestone: M12 (checks T-LOG-04, T-LOG-07).
- Source: [choice](../prompts/2026-12-10T153014Z-owner-keeps-macos-say-with-an-inventory-addendum.md);
  ADR 0173 item 5; ADR 0216 item 5 (proposed).

## Context

Section 1 of PROCESS_LOG.md names macOS say, the narration voice of the demo
video (ADR 0173). ADR 0173 item 5 said the ledger would record the tool when
the owner chose it on 2026-12-07; no inventory file did. The M12 audit found
the gap (T-LOG-04, T-LOG-07), and ADR 0216 item 5 left the choice to the
owner: an inventory addendum, or removal from section 1. Removal would have
changed the approved log (SHA-256 78611ede) and the release archive.

## Decision

1. Owner decision: macOS say stays in section 1; an inventory addendum
   records it.
2. Agent decision, the form: a new pinned inventory file,
   `planning/evidence/m12-ai-tool-inventory-macos-say-20261210.json`, with
   one entry: the tool, the Samantha voice (no model version), its first use
   at the latest 2026-12-07T13:02:12Z, its first record (the owner's choice
   of 2026-12-07), its use and a statement that it is recorded late.
3. This settles ADR 0216 item 5. PROCESS_LOG.md and the release archive of
   2c081fdb stay as they are.

## Alternatives

- Remove macOS say from section 1: a change to the approved log, a new
  approval and a new archive; not chosen.

## Consequences

- T-LOG-04: every tool of the pinned inventory files is now named in
  section 1, and section 1 names nothing outside them.
- T-LOG-07 fails literally for this entry only: it is pinned on 2026-12-10,
  after its first use on 2026-12-07.
- Grading risk: low; the log discloses every AI tool used, the video's voice
  included.
- Technical risk: none.
