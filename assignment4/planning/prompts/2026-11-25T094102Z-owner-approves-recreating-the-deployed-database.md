# The Owner Approves Recreating the Deployed Database

- Captured at (UTC): 2026-11-25T09:41:02Z
- Source: project owner, current conversation of the M3 session; one answer
  chosen in a question dialog.
- Capture mode: faithful English translation from Chinese. The agent wrote the
  question, the options and their descriptions in Chinese; the owner chose one
  option.
- Capture note: the answer arrived shortly before this clock reading; its exact
  arrival time was not captured.
- Milestone: M3 (the redeploy with the thin agent and the drill and review
  fixes; ADR 0057, items 6, 9 and 10).
- Authority: explicit user decision, in answer to the agent's question.
- Working branch: `a4/m3-walking-skeleton` at `2e2c8291`.

## Translated request

The agent's question, translated: "The fixes add new database structure (a
column, a trigger and a trace event kind), and the migration job creates the
tables only on an empty database, so the deployed database cannot be upgraded
in place. The cloud database holds only the rebuildable dev world data, the
sign-in account hashes you set (written again from the secret) and the trace
records of the health checks and scheduled ticks since the deploy. How to
proceed?" The options were:

- "Delete and recreate the cloud database (recommended)": delete only the
  countersign database inside the Cloud SQL instance (the instance stays, the
  cost is unchanged); on the redeploy the migration job rebuilds it with the
  new structure and loads the dev world and the sign-in accounts again. It
  cannot be undone, but the database holds no data that cannot be rebuilt; the
  tick and health trace records since the deploy are lost. Versioned
  migrations come from M4 on.
- "Write an in-place upgrade step first": no deletion; add an idempotent
  upgrade step to the migration job (add the column, create the trigger,
  change the constraint), test it, then deploy. More time, and a temporary
  solution that versioned migrations would still replace. Technical risk
  medium.

The owner's answer, translated: "Delete and recreate the cloud database
(recommended)"

## Agent interpretation

Explicit in the owner's answer:

- Delete the database countersign in the Cloud SQL instance csci599-a4-sql of
  the Assignment 4 project, keeping the instance, and let the next deploy's
  migration job recreate it with the current schema, the dev world and the
  sign-in users from their secret.

Agent reading, not the owner's words:

- The deletion runs right before the redeploy, from the same clean worktree,
  and its time and the migration job's outcome go into the deploy evidence.
- Versioned migrations of a kept database are a follow-up for M4, recorded in
  the M3 acceptance report.

Not granted by the answer: deleting the instance or any other resource, a paid
model call, or any push, pull request or merge.
