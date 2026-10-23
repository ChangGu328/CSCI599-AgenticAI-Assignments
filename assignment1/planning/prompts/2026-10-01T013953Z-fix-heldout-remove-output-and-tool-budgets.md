# Fix the Held-Out Failure and Remove Output and Tool Budgets

- Capture time (UTC): 2026-10-01T01:39:53Z.
- Source: owner chat instruction in an interactive Claude Code session.
- Acting agent: Claude Code with Claude Opus 5.5 (`claude-opus-5-5`).
- Capture mode: faithful English translation of Chinese; not a verbatim English quote.
- Branch: `fix/a1-heldout-unbounded-budgets`, created from the documented dependency
  branch `fix/a1-output-budget` at `e2ad39cb58b56a00a2076f25487bb91e285161a1`
  because the held-out failure belongs to that unmerged repair.
- Requirements: AGENT-01, AGENT-03, LIVE-01, QUALITY-01, OWNER-05, OWNER-09.

## Owner instruction (English translation)

First fix the current held-out failure. Directly remove the current output limit
and also remove the tool budget. After fixing, run one complete test and record it.

## Effect and agent interpretation

- Owner decisions: diagnose and repair the failed held-out search case from the
  ADR 0018 freeze; remove the production output-token cap and the production tool
  budget; run complete verification; preserve records.
- This supersedes ADR 0018's 2048-token production default and the shared
  tool/model call budgets of ADR 0015. It also changes the `../../../CLAUDE.md` rule that
  production must bound total tool-call count. The owner may change that rule.
- Agent interpretation, not owner wording:
  - The tool budget includes the shared per-request tool and model call counts and
    the per-turn limits of one geocode and one forecast. Without a model-call
    budget, a tool budget cannot be lifted, because each tool round requires a
    model call.
  - The final-answer character limit derived from the output budget is also an
    output limit.
  - The request deadline, input bounds, tool-result size bounds, and weather
    coordinate provenance are safety controls, not output or tool budgets, and stay.
  - Explicit evaluation harnesses may still set their own cost caps; those caps are
    not production limits.
- "Complete test" is read as the offline suite, static checks, offline verifiers, a
  standalone copy, and the live checks that a runtime change requires: targeted
  checks, the ADR 0013 development, freeze, fresh held-out cycle, and M5 native
  acceptance.
- Not requested: container or GCP work, edits to the owner's private `.env`,
  pushing, pull-request creation, or merging.
