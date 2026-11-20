# ADR 0016: What the Submission Archive Contains

- Captured at (UTC): 2026-11-19T17:07:16Z
- Status: proposed; awaits the owner. The submission checklist is written to
  this proposal and changes with the owner's answer.
- Milestone: M0 (decision); enforced by the release build in M12.
- Source: handout Section 6, Deliverable 1; ADR 0002, decision item 1, which
  left this question to the submission checklist.

## Context

Deliverable 1 is "Complete source code. Repository (GitHub link) or ZIP
upload" with a README that covers setup, run and deployment and holds the
Capability-to-Code Map. The repository is private and the handout forbids
sharing source between students, so the upload is an archive.

The repository also holds the development process: the agent instruction file,
the planning directory (plan, requirement register, decision and prompt
records, ledger events, evidence) and the ledger tool with its tests. None of
it is part of the application, and the handout gives no marks for it. ADR 0002
states that the instruction file and the planning README share section order
and sentences with the Assignment 3 instruction file. A similarity comparison
between the two submissions would find those passages, and the handout flags a
continuation of Assignment 3 for review.

The graders reach the code through the README map and read the evaluation
report; the handout asks that reported results be "supported by evaluation
code, traces, or other reproducible evidence".

## Decision

Proposed:

1. The source is submitted as an archive built from one commit by a release
   script, never as a repository link.
2. The archive holds: the application source and its tests; the evaluation
   harness, the task sets, the attack suite and their result and trace files;
   the deployment configuration; `README.md` with the map; the evaluation
   report as Markdown and PDF; the slides as PDF with their source;
   `PROCESS_LOG.md`; the lock file; and a manifest with a digest per file.
3. The archive does not hold: `AGENTS.md`, the `planning/` directory, and
   `scripts/workflow.py` with its tests.
4. Therefore no deliverable refers to a path under `planning/` or to
   `AGENTS.md`. Every result, trace and log that the README, the report or the
   slides cite lives in the application tree (for example under `evals/`) and
   is in the archive. The ledger may hold digests of those files; the files
   themselves are not kept only under `planning/evidence/`.
5. The release script fails when a path named in the README, the report or the
   map is missing from the archive, and when the archive contains a path of
   item 3.
6. The similarity comparison with the three earlier submissions (ADR 0002)
   runs on the archive.
7. The video is uploaded as its own file. The slides, the report and the
   process log are also attached individually if the upload page allows it.

## Alternatives

- Ship everything that is tracked, including the planning directory. The
  records would show the graders how the work was done, but the handout does
  not grade them, and the shared process passages would be inside the
  submission.
- Ship the planning directory without the instruction file. This keeps most of
  the traceability visible and removes the file with the most shared lines,
  but the planning README shares passages too.

## Consequences

- Grading risk: a lean archive removes the shared process passages from the
  submission, which lowers the risk of a continuation flag. The cost is that
  the graders do not see the planning records; nothing in the rubric rewards
  them. The larger risk is on the other side: a number in the report whose
  trace is not in the archive. Item 4 and the release check of item 5 exist
  for that.
- Technical risk: evidence has two homes, the application tree for what a
  deliverable cites and the planning directory for the process. The rule of
  item 4 keeps them apart: the harness writes into the application tree and
  the ledger pins digests.
