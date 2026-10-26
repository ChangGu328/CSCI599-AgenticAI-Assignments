# ADR 0023: Development Handoff to Codex, Audit by Claude Code

- Captured at (UTC): 2026-10-26T02:54:27.760297+00:00
- Status: accepted by explicit owner instruction.
- Relevant milestone: M4-M10.
- Source: [owner request](../prompts/2026-10-26T025427Z-handoff-to-codex.md).
- Handoff document: [CODEX_HANDOFF.md](../CODEX_HANDOFF.md).
- Audit evidence: `../evidence/main-audit-20261026.json`.

## Context

Claude Code (Claude Opus 5.5) did M0-M3, through a coordinating session and two
milestone sessions. All of that work is merged on `main` at `9836f7c` (PRs #23
to #27). The owner now hands the remaining development to Codex, and Claude Code
will audit Codex's work afterwards. The owner gave no rationale; none is recorded.

## Decision

1. Codex continues from M4, following `assignment2/AGENTS.md`, which stays
   binding and unchanged, and `planning/CODEX_HANDOFF.md`.
2. The owner's approval gates do not change:
   - push, PR, and merge;
   - cloud actions and API enablement;
   - any single run over USD 1;
   - any change to scope, thresholds, or rules.
3. ADR numbers continue from 0024. The M2 range (0011-0019) and the M3 range
   (0020-0029) were reservations for the parallel run, which has ended. 0017-0019
   went unused, and the sequence continues after this ADR.
4. For the later audit, Codex keeps the same evidence trail as M0-M3:
   - prompt records;
   - ADRs;
   - append-only events;
   - completion reports;
   - exact-head check comments on PRs.

## Consequences

- `PROCESS_LOG.md` must list both AI tools truthfully: Claude Code (Claude Opus
  5.5) and Codex, with Codex's version as the owner reports it.
- The handoff document is a snapshot of the state at `9836f7c`. Later state lives
  in the ledger and the milestone evidence.
