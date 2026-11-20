# Start Assignment 4: Read the Handout, Same Workflow, Full Marks, Plan First

- Captured at (UTC): 2026-11-19T07:09:19Z
- Source: project owner, current conversation user request.
- Capture mode: faithful English translation from Chinese, made by the
  coordinating agent.
- Capture note: the message opened the session and arrived before
  2026-11-19T06:57:05Z, the first clock reading taken in the session. The exact
  receive time was not captured, so the time above is the capture time.
- Milestone: M0 (planning); affects every later milestone.
- Authority: explicit user instruction.
- Working branch: `a4/m0-planning`, created from `origin/main` at `db84a47`.
- Attachments named in the message: `Assignment_4_Description.pdf` and
  `Capability-to-Code-Map.md`. Both stay outside the repository; their digests
  are in `planning/evidence/a4-source-inputs-20261119.json`.

## Translated request

"Read the Assignment 4 requirements carefully. I want full marks. Follow the
workflow of Assignments 1 to 3 and help me complete this assignment. Note: I
want full marks, and code quality and traceability must be guaranteed. First,
start preparing to launch the project and give an implementation plan."

## Agent interpretation

Explicit in the owner's words:

- Full marks are required. The owner states it twice.
- Code quality and traceability must be guaranteed.
- Assignment 4 follows the workflow of Assignments 1 to 3.
- The overall objective is to complete Assignment 4.
- The first step is preparation and an implementation plan.

Agent reading, not the owner's words:

- "First" limits what this message authorizes to preparation and a plan. It does
  not authorize building the application, creating cloud resources, calling a
  paid service, creating accounts, publishing, pushing, opening a pull request or
  merging.
- Preparation covers local, reversible work: the working branch, the
  assignment-local instructions, the development ledger and its tests, the
  record of the instructor files, the requirement register, and a proposed plan
  with the decisions that need the owner.
- "The workflow of Assignments 1 to 3" is read as the process: a planning
  package, requirement traceability, decision and prompt records, an
  append-only ledger with immutable evidence, a branch per milestone, checks
  before every commit, and an independent acceptance pass. It is not read as
  permission to copy files from those assignments. The handout caps Originality
  and Design at half marks for a continuation of Assignment 3 and says the point
  is "not carrying prior code forward", so the agent proposes that no file is
  copied and that the tooling is written new (ADR 0002, awaiting the owner).

Not stated by the owner, and needed before the plan can be final:

- the due date and time (the handout refers to the Brightspace calendar);
- whether the owner works alone or in a team of two;
- the application to build, the advanced features to claim, the framework, the
  model provider and the deployment path;
- the budget for model calls and cloud resources;
- whether Assignment 4 uses continuous integration, as Assignment 3 did;
- how many review rounds the owner wants (the Assignment 3 instruction to keep
  only essential checks was given for that assignment).
