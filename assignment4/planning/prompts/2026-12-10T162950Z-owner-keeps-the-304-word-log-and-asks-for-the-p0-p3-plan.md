# The Owner Keeps the 304-Word Log and Asks for the P0 to P3 Plan

- Captured at (UTC): 2026-12-10T16:29:50Z
- Arrival: answers to the agent's two-question form, shortly before the
  capture.
- Source: the owner, in this M12 session, directly (form answers).
- Capture mode: verbatim English; the questions are quoted as the agent wrote
  them.
- Milestone: M12; checks T-LOG-01, T-LOG-06, T-LOG-10, T-SRC-01, T-SRC-04.
- Authority: the owner's own words in the M12 session.
- Working branch: `a4/m12-early-start`.
- Approved file: `PROCESS_LOG.md`, the owner's attached version, SHA-256
  `c0a3c9563c14e7caddf017d08b514eab72893a4af405d1f930e2b69ea9530ced`.

## Translated request

Question 1: "Your new PROCESS_LOG is 304 words; the handout caps it at 300.
How should I fit it? (Your section 5 stays word for word either way.)"
Options: "Cut the PR clause (Recommended)" or "Keep 304 words" (described as
a risk: over the handout's 200-300 word limit). Answer: "Keep 304 words".

Question 2: whether to carry out the pasted pre-submission plan (P0 keep the
verified set; P1 fix the README per-field accuracy sentence and rebuild the
ZIP; P2 quick video evidence check; P3 leave new-run issues as disclosed)
together with the process log change. Answer: "Yes, do P0-P3 (Recommended)".

## Agent interpretation

- PROCESS_LOG.md becomes the owner's attached file exactly. Section 5 is the
  owner's own words; the other sections are the text approved earlier. The
  owner's choice is the approval of this file (T-LOG-06). The file has 304
  whitespace tokens: T-LOG-01 and T-LOG-10 fail on the whole-file limit by
  the owner's decision, with the grading risk stated (ADR 0221).
- The agent carries out the pasted plan P0 to P3 as written there: the
  verified original upload folder stays untouched; the README correction and
  the process log go into a new archive in a separate candidate folder; the
  approved PDFs and the MP4 are reused; no cloud resource, database reset or
  paid model call; about 30 minutes for P1, else the verified original is the
  recommended upload.
- Edits stay on the M12 branch, which is the open M12 pull request; nothing
  under src/, db/ or deploy/ changes.
