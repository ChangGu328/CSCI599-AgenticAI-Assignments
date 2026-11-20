# ADR 0002: No Application File From an Earlier Assignment Enters Assignment 4

- Captured at (UTC): 2026-11-19T07:15:25Z
- Revised at (UTC): 2026-11-19T11:59:07Z, after the package review and before any ledger
  event referenced this record.
- Status: proposed; awaits the owner. The agent has followed it while preparing
  M0, with the one exception stated in decision item 1, because it is the
  cautious side of the choice: work done under this rule is valid whichever way
  the owner decides.
- Milestone: M0; applies to every later milestone.
- Source: [start request](../prompts/2026-11-19T070919Z-start-a4-read-handout-plan-first.md);
  handout Sections 1, 2 and 6, and the Originality and Design criterion.

## Context

The handout says the capstone "is NOT an extension of the Assignment 3 Personal
Assistant - the point is original design work, not carrying prior code forward",
allows carrying forward "architectural lessons (memory shape, safety patterns,
deployment discipline)", and adds "but the application itself has to be new".
A submission that is "an extension, rebadge, or continuation" of that assistant
is capped at 10 of 20 for Originality and Design and flagged for review.

The owner asked to follow the workflow of the earlier assignments. Two
statements about those assignments were not re-verified inside this package.
According to the Assignment 3 records read in this work unit, each earlier
assignment carried a development ledger script, tests and planning templates
forward from the one before. According to the owner's project notes,
Assignment 1 lost marks to two choices that were reasoned and
disclosed, because the graders applied the clauses literally and the disclosure
did not help.

## Decision

1. No application code, test, script, configuration, prompt, persona, fixture
   or deliverable document from Assignment 1, 2 or 3 is copied or adapted into
   `assignment4/`. This includes the development ledger script and its tests.
   Stated exception: `AGENTS.md` and `planning/README.md` restate the
   repository's standing process rules. They were written for this assignment
   with the Assignment 3 instruction file open and share its section order and
   some sentences (a reviewer counted 14 of 17 section headings and 38 lines
   identical in `AGENTS.md`, and a verifier counted 6 of 7 headings and 19 lines
   in `planning/README.md`; fact E-13 in
   `planning/evidence/m0-earlier-assignment-facts-20261119.json`). They are process documents, not part of the application. Whether
   process documents enter the submission archive is decided in the submission
   checklist (not written yet), and a similarity comparison of the release tree
   with the earlier submissions is an M12 gate.
2. The process is carried over (ADR 0001). Its tooling is written new for
   Assignment 4: `scripts/workflow.py` and `tests/test_workflow.py` were written
   from the rules the process needs, not from the earlier script.
3. The application is not a personal assistant, does not run on the earlier
   assistant's platform, and does not reuse its routing proxy, state sync,
   plugins, skills or persona files.
4. Nothing in `assignment4/` imports from, reads from or names a path of an
   earlier assignment at run time, in tests, in the build or in configuration.
   The rule `independence` of `scripts/workflow.py check` enforces this for
   every text file outside `planning/` that is not Markdown.
5. A design idea that also appeared in an earlier assignment (for example an
   approval before a risky action) is allowed as a lesson. The decision record
   that adopts it states what the new design does differently and why this
   problem needs it.

## Alternatives

- Copy the earlier ledger script and tests and disclose the reuse in the README
  and the process log. This is faster by a few hours. It is rejected as the
  recommendation because a disclosed reuse is still prior code carried forward
  under a literal reading, and because a similarity check between the two
  submissions would flag identical files. The possible loss is 10 points; the
  cost of avoiding it is small.
- Keep the development records out of the submission archive and copy the
  tooling freely. Rejected as the recommendation: the records are part of the
  traceability the owner asked for, and the README would point at files the
  archive does not contain.
- Rewrite the shared passages of the two process documents in new words
  instead of stating the exception of item 1: not done in M0. The exception is
  stated and the M12 comparison measures it.

## Consequences

- Grading risk: this removes the way the tooling could trigger the originality
  cap. Two risks remain. A similarity check that includes the process documents
  would find the shared passages of item 1; the M12 comparison measures that
  before the archive is built. The larger residual risk is in the application
  design, which the design decision records address: the chosen application
  must not look like the earlier assistant with a new name.
- Technical risk: new tooling can have new defects. It is covered by its unit
  tests, a linter, a formatter check and a strict type check; each run of them
  is recorded in the ledger with `workflow.py run`.
- Cost: a few hours of agent time for the tooling, already spent.
