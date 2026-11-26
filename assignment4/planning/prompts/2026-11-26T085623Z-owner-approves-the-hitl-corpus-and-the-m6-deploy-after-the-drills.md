# The Owner Approves the HITL Sample Corpus and the M6 Deploy After the Drills

- Captured at (UTC): 2026-11-26T08:56:23Z
- Source: project owner, this M6 session; answers chosen on a question card
  that the agent wrote in Chinese.
- Capture mode: faithful English translation from Chinese of the questions
  and of the options the owner chose.
- Capture note: the answers arrived shortly before this clock reading.
- Milestone: M6 (checks T-OBJ-07 and T-HITL-08).
- Authority: explicit user instruction.
- Working branch: `a4/m6-approvals` at `f853b9aa`.

## Translated request

Question 1, translated: T-OBJ-07 compares the M6 code line by line with the
nine approval samples and tutorials that the design-gate record lists (the
accounts-payable HITL tutorial, the LangGraph interrupts documentation, the
HackerNoon article, the LangChain HITL middleware, the OpenAI Agents SDK, the
Google ADK sample, Temporal, CrewAI and others). The public pages and sample
code are downloaded (a few MB, free) into the Git-ignored build/ directory, and
only a manifest with SHA-256 digests is committed, as M3 did. The owner chose:
"Approve the download (recommended)".

Question 2, translated: for T-HITL-08 (a pending approval survives new
revisions on the deployed topology): (1) the agent deletes and recreates the
countersign database in Cloud SQL (the instance stays; M6 adds tables and
triggers that cannot be applied in place; the database holds only rebuildable
development-world data and health-check records) and deploys the M6 branch
build to the three Cloud Run services with deploy.cloud.deploy --live
--record (Cloud Build and revision cost under about USD 0.50); (2) the owner
runs one command, deploy.cloud.live redeploy, in their own terminal, typing
the clerk's and the controller's passwords at getpass (3 to 9 cases, about
USD 0.03 of model calls; per trial new revisions of desk and gate are deployed
and the approval is made on the form); (3) the agent runs one execution of the
migration job to read the payment row counts (under one cent). Risks: the
deployed environment is shared by the milestones and stays on the M6 build
afterwards; another session that deploys must rebuild the database again; the
undo is a later deploy of main's build. The owner chose: "Approve, run after
the drills (recommended)".

## Agent interpretation

Explicit in the owner's answers:

- The download of the HITL samples and tutorials of the design-gate record into
  build/ is approved; only the manifest with digests is committed.
- After the Compose drills pass, the agent deletes and recreates the deployed
  countersign database, deploys the M6 build with the cloud deploy script,
  hands the owner the redeploy command, and runs the rows report.

Not granted: deleting the Cloud SQL instance or any other resource, a push, a
pull request, a merge, or any spend beyond the stated estimates.
