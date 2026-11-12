# ADR 0027: Where the Video Goes (Conflict C8, Open)

- Captured at (UTC): 2026-11-11T23:44:26Z
- Status: proposed; open. Not decided by the owner. The proposal below is the
  planning package's and grants no permission to act.
- Relevant milestone: M0 (check T-DOC-06 needs an ADR for every open conflict);
  must be settled before the ZIP is built (M8 owner gate, M10).
- Source: conflict C8 in `../REQUIREMENTS.md`; raised again by the audit in
  `planning/evidence/m0-m3-progress-audit-20261111.json`. No owner instruction.
- Decision ID: D27.

## Context

The description lists the demo video as item 7 of the single ZIP. The later
video instructions and the local-Gemma handout say to rename the MP4 and upload
it to the Brightspace folder with the Comments block. The conflict table
carried the status "Proposed; owner to confirm" with no decision record, which
is neither a resolution nor an open mark with an ADR.

## Decision (proposed; the owner chooses)

- Proposal, unchanged from the conflict table: upload the MP4 as its own file
  with the exact required name, and state in the ZIP README that the video is
  the separate upload (README statement 19, check T-DOC-01).
- The owner may ask the instructor whether a copy inside the ZIP is also
  wanted. The answer, or its absence, is recorded before the ZIP is built.
- Until the owner confirms, C8 is OPEN and points here.

## Alternatives

- Put the video only inside the ZIP: follows the description, contradicts the
  later instruction.
- Do both: satisfies both readings; the ZIP grows by the size of the video and
  the upload limit of the course site is not known.

## Consequences

- Grading risk: a grader who follows the description looks for the video in
  the ZIP and does not find it; the README statement is the mitigation. Leaving
  the question open until M8 does not block any build work.
- Technical risk: none before packaging.
