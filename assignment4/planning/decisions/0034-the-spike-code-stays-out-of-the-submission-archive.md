# ADR 0034: The Spike Code Stays Out of the Submission Archive

- Captured at (UTC): 2026-11-21T03:13:58Z
- Status: accepted. Agent decision after the owner stated no preference; the
  owner may change it. It extends item 3 of ADR 0016.
- Milestone: M1; check T-SRC-01 (M12).
- Source: [owner's answer](../prompts/2026-11-21T031318Z-owner-states-no-preference-on-the-spike-code-in-the-archive.md);
  ADR 0016 items 3 to 5; check T-SRC-01; the correction note
  `planning/evidence/m1-record-corrections-20261121.md`, item 5.

## Context

The M1 risk spikes (plan Section 13) live under `spikes/`: throwaway code that
tests assumptions before M3, with its own tests and records. The application
does not import it. ADR 0016, which the owner adopted (ADR 0018), says what the
submission archive holds (item 2) and what it leaves out (item 3: `AGENTS.md`,
`planning/` and `scripts/workflow.py` with its tests); it does not name
`spikes/`. Check T-SRC-01 compares the archive's manifest with the release
commit's files under `assignment4/` minus the item 3 paths, so a tracked
`spikes/` directory would ship. ADR 0032 and a comment in `pyproject.toml`
wrongly said that ADR 0016 already kept the spikes out (the correction note,
item 5). The owner was asked and stated no preference.

## Decision

1. `spikes/` joins the paths that item 3 of ADR 0016 leaves out of the
   submission archive. The release script's check of item 5 and check T-SRC-01
   treat it as such a path.
2. The spike code stays in the repository as the record of M1: its code, its
   tests and its READMEs remain on main after M1 merges, and the evidence of M1
   cites them.
3. As item 4 of ADR 0016 already requires for the other left-out paths, no
   deliverable refers to a path under `spikes/`; a spike result that a
   deliverable cites is copied into the application tree first.
4. The `spike` dependency group is a separate question, still open under ADR
   0032, decision 6.

## Alternatives

- Delete `spikes/` before the freeze: ADR 0016 stays as it is, but the records
  of M1 then point at files that the final tree lacks.
- Ship `spikes/` in the archive: graders may take experiment code for
  application code, which blurs what the capability map points at.

## Consequences

- Grading risk: none. The archive holds the application only, and no
  deliverable points at the spikes.
- Technical risk: low. The release script and check T-SRC-01 must list
  `spikes/` among the left-out paths; this record and the test plan say so, and
  M12 builds the script.
