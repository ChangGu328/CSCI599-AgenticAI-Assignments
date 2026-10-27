# Owner Decisions: v3 Scorer With a Full Live Rerun; Web Reading of Excluded PEPs

- Captured at (UTC): 2026-10-27T03:12:30.834649+00:00
- Source: project owner, through two structured questions in the coordinating
  Claude Code session, relayed to this M4 session on 2026-10-27. This session did
  not see the original exchange.
- Capture mode: the coordinator's English translations of the selected options,
  as relayed. The Chinese originals are not copied into the repository. The
  question summaries and conditions paraphrase the coordinator's message.
- Relevant milestone: M4. Checks T-ORCH-07, T-MCP-03, T-MCP-04 (live parts);
  ADR 0012 (license gate).
- Authority: explicit owner decisions.
- Working branch: `a2/m4-supervisor-agents`, head `3711958`.

## Decision 1: rerun scope (coordinator's translation)

Selected option: "Rerun the full suite (recommended)".

Context given to the owner (paraphrase): about USD 0.40 with a hard cap of USD
0.50; the run uses the final head after the notice rewording, so all live evidence
matches the final production code; model variance could still fail another
query, in which case the session stops and reports.

Conditions (paraphrase):

- Fix the scorer as a new versioned query file (v3); v1 and v2 stay unchanged. A
  tool counts if it finished without error, and the license-excluded query must
  also produce the metadata-only notice. Disclose the v2 result and why v3 changes
  the rule.
- Make all production changes first (the notice rewording, and the AGENTS.md
  sentence only if the owner confirms it directly to this session), then run every
  offline check on a clean tree, then run the full live suite once with
  `--max-usd 0.50`. The run is pre-approved by this decision. If the pre-run
  estimate exceeds USD 0.50, stop and report.

## Decision 2: excluded PEPs read from the web (coordinator's translation)

Selected option: "Allow it and reword the notice (recommended)".

Effect (paraphrase): ordinary web research stays allowed for license-excluded
PEPs. The metadata-only notice applies only to the local corpus (for example
"this PEP's text is not in the local licensed corpus"), and "cannot be quoted or
cited" is removed. Tests and documents that assert the old wording are updated.

## Condition 3: AGENTS.md (paraphrase)

The coordinator asked the owner to confirm the AGENTS.md loop-guard sentence
(ADR 0025) directly in this session. If that has not happened when the other
changes are ready, the rerun is not blocked on it; the edit is applied only after
the owner's direct confirmation, followed by the local checks on the new head.

## After the rerun (paraphrase)

If it passes: write the completion report, record the M4 complete event, rerun all
local checks on the final head, report the measured time to first token as an M6
input, and stop for push and PR approval. If it fails: stop and report before any
further spend.
