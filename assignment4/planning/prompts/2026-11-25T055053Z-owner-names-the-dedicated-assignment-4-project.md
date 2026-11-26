# The Owner Names the Dedicated Cloud Project of Assignment 4

- Captured at (UTC): 2026-11-25T05:50:53Z
- Source: project owner, current conversation of the M3 session; a typed
  message in Chinese, received while the agent was running the first phase of
  the M3 deploy.
- Capture mode: faithful English translation from Chinese, with the project id
  left out: `AGENTS.md` keeps the cloud project id and number out of every
  repository file.
- Capture note: the message arrived shortly before this clock reading; its exact
  arrival time was not captured. The first deploy phase had already run against
  the same project.
- Milestone: M3 (the deployed skeleton; checks T-DEP-13, T-GATE-32 and the live
  checks).
- Authority: explicit user instruction.
- Working branch: `a4/m3-walking-skeleton` at `f532d4b7`.

## Translated request

The owner's message, translated from Chinese, with the project id replaced by a
placeholder:

"Note that Assignment 4 uses the dedicated GCP project <the Assignment 4
project id>."

## Agent interpretation

Explicit in the owner's message:

- Every cloud resource of Assignment 4 lives in its dedicated project, the one
  created for the M1 spikes, and in no other project.

Agent reading, not the owner's words:

- The deploy and teardown scripts take the project id on the command line only;
  the agent passes this project's id, never relies on the gcloud default project
  (which belongs to earlier assignments), and never writes the id or the number
  into a repository file.
- The first deploy phase, run before this message arrived, created its resources
  in this project (service accounts, the Artifact Registry repository and three
  empty secrets), so nothing needs to move.

Not granted by the message: anything beyond the approvals already recorded.
