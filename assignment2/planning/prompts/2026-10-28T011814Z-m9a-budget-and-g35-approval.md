# Owner Decisions: the M9a Paid RAGAS Run (Option A) and the Source ZIP Secret-Scan Handling (Option A)

- Captured at (UTC): 2026-10-28T01:18:14.961Z, when the owner answered in the
  coordinating session.
- Source: the project owner, answering two questions directly in the coordinating
  session. The questions were based on the M9a session's note
  `m9a-status-and-paid-run-budget-20261028.md` and the M10 preparation session's note
  `m10-prep-proposals-g35-g61-20261028.md`.
- Capture mode: the owner chose options written in Chinese. This record is a reviewed
  English rendering of both questions and the options chosen.
- Relevant milestones: M9 (question 1) and M10 (question 2).

## Question 1: the M9a paid run

What the question said:
- **When:** once, after M6 merges, on the final code.
- **What runs:** 25 questions, each in 4 configurations (routed, and forced OpenAI,
  forced Anthropic and forced Google): 100 turns. Every answer is scored by two judge
  models, about 3,800 judge calls.
- **Cost:** estimated USD 29.76 (answers 5.60, judges 24.16), with a hard cap of
  USD 45.
- **Why:** handout Section 3.2 recommends a three-provider "shootout" comparing cost,
  latency and quality.
- **Disclosure:** the independent agent that wrote the question set ran its two
  rounds on the owner's Claude Code login. The CLI estimated about USD 7.45 for them.
  This spend was not reported for approval beforehand. From now on such spend is
  budgeted first, like provider spend.

Selected: "A: the full set, USD 29.76, cap USD 45". The option said:
- every configuration has at least one judge from a different provider, so no
  provider grades only its own answers;
- the run gives the full three-provider comparison and measured evidence for routing
  reasoning to OpenAI and long context to Anthropic;
- it takes 45 to 75 minutes;
- a failed judge call is recorded as NaN and not rerun.

Not selected:
- B: one judge, about USD 18, cap USD 27;
- C: the routed configuration only, about USD 8, cap USD 12.

The run rules stay as the M9a note sets them:
- the runner enforces the cap, reserving budget before every turn and every judge
  pass;
- the Mac's sleep checks run before the run starts;
- the run stops and reports on any failure.

## Question 2: the source ZIP and Gitleaks

What the question said:
- A default-rule Gitleaks scan of the extraction's parent folder reports the 246
  reviewed false positives in `planning/events`. They are public SHA-256 digests, not
  secrets.
- The repository's own configuration reports 0.
- The audit puts the risk at 0 to 2 points on the credentials clause.

Selected: "A: keep the events, add a README note". The option said:
- the ZIP keeps the full repository and its provenance ledger;
- the README gains a "Secret scanning" section that names the 246 digests, cites the
  review report and ADR 0037/0038, and gives the command that scans with the shipped
  configuration;
- the release manifest records both scan results;
- the stated risk: a TA might see the 246 before reading the note.

Not selected:
- B: leave `planning/events` out of the ZIP;
- C: keep the events and drop the ZIP's top-level folder.

## Why this record is outside the repository

The coordinator does not commit. The M9 and M10 work units each commit this file
unchanged, at the same path, before acting on it.
