# Start Assignment 2 Planning

- Captured at (UTC): 2026-10-25T08:16:24.117940+00:00
- Source: project owner, current conversation user request.
- Capture mode: faithful English translation from Chinese.
- Relevant milestone: M0, foundation, plan, and traceability.
- Authority: explicit user instruction.
- Working branch: `a2/m0-planning`, created without an upstream from
  `origin/main` at `56a5e3661437f71b1118c6ccfc9d25644b3fa3b5`.

## Translated request

"Now I am preparing to start Assignment 2. The PDF contains the Assignment 2
requirements. First, compare against the Assignment 2 requirements in detail and
give the code implementation plan for this assignment. The instructor also provided
the docs folder. That folder comes from the instructor, serves as reference
content for you, and is also a resource for this project. When completing
Assignment 2, use a workflow similar to Assignment 1, ensuring code quality and
code traceability. Also make sure to earn full marks, with a corresponding check
item for every scoring point. Implement the code under `assignment2` in the
repository and keep it self-contained. When committing, commit only the required
content under Assignment 2. First give the implementation plan, give milestones
mapped to the scoring points, and generate this assignment's AGENTS.md."

The owner attached the handout `Assignment_2_Description.pdf` (16 pages) and the
instructor's `docs/` folder (7 Markdown files). Their SHA-256 digests are in
`planning/evidence/a2-source-inputs-20261025.json`.

## Preceding context (paraphrase)

Earlier in the same conversation the owner asked whether the agent remembered the
Assignment 1 grading deduction lessons. The agent summarized them: Assignment 1
scored 81.25/100. It lost 6.25 points because a local MCP discovery failure stopped
application startup, and 12.5 points because the filesystem tool was read-only
while a hidden grader task needed a file write. The owner has also asked to be
warned about grading and technical risks at every decision.

## Scope interpretation (agent)

- Deliver the M0 planning package: a rubric-mapped implementation plan, milestone
  definitions, a requirement-to-check traceability matrix, a test plan, and a
  self-contained `assignment2/AGENTS.md`.
- Reuse the Assignment 1 workflow pattern (branch per milestone, prompt and
  decision capture, append-only event ledger, evidence snapshots, PR-only main)
  by copying the needed tooling into `assignment2/`, not by importing from
  `assignment1/` or the repository root.
- Treat the handout and instructor docs as read-only external references. Do not
  copy them into the submission by default.
- Limit commits to paths under `assignment2/`. Changes to root files (root
  README, root AGENTS.md, a GitHub workflow) need separate owner approval.
- Architecture choices that the handout leaves open are proposals until the owner
  confirms them. This request does not authorize application code, provider
  calls, cloud resources, billing changes, pushes, or pull requests.
