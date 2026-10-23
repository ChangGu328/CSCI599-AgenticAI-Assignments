# ADR 0005: Mandatory Automatic Capture of Material Prompts and Decisions

- Recorded at (UTC): 2026-09-25T02:45:53.526489+00:00
- Status: accepted by explicit user instruction.
- Relevant milestone: M0 maintenance; applies throughout Assignment 1.
- Source: [owner request](../prompts/2026-09-25T024553Z-automatic-prompt-and-decision-capture.md).

## Context and decision

The owner requires explicit project instructions for automatic preservation of
key prompts and decisions. Previous guidance required recording but did not make
agent ownership, triggers, and timing sufficiently explicit.

Require the acting agent to capture material instructions before dependent work
and complete decision capture before committing, handing off, or sending the final
response.
Use assignment-local English prompt and decision records plus immutable evidence
and ledger events. Label translations, distinguish user authority from agent
proposals, and connect later implementation/verification to the same evidence.

## Alternatives and consequences

Owner-triggered manual recording would not meet the requested automatic workflow.
A background capture service would expand scope and collect unnecessary private
data. The selected policy uses existing tools and assigns the recording work to
the agent without further reminders. It does not claim passive capture of every
conversation. Preserve history with linked superseding records rather than edits
to hashed snapshots, and retain no credentials or raw private conversations.

The editable instructions remain in the root and assignment-local `../../../CLAUDE.md`.
A separate immutable snapshot under `planning/evidence/` records this decision
and the instruction revisions without preventing later policy updates.
