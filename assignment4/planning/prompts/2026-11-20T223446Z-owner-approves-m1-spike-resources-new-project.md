# The Owner Approves the M1 Spike Resources and Their Cost, in a New Project

- Captured at (UTC): 2026-11-20T22:34:46Z
- Source: project owner, current conversation; a button reply in the desktop
  application.
- Capture mode: verbatim. The reply is the English label of a button. The agent
  wrote both the question and the label; the owner chose it.
- Capture note: the reply answers the question that the agent put in the
  next-step box with its cost request; it arrived shortly before this clock
  reading, and its exact arrival time was not captured. No throwaway resource
  exists yet: none has been created before this record.
- Milestone: M1 (check T-GATE-30; spikes A-4, A-1, A-8 and A-3).
- Authority: explicit user instruction, in answer to the agent's question.
- Working branch: `a4/m1-risk-spikes`.

## Translated request

The agent's question, shown in the next-step box: "Approve the M1 spike
resources and their cost?" The buttons were "Yes, new A4 project" and "Yes,
current project". The owner's reply:

"Yes, new A4 project"

The agent's cost request, in its closing message, written in Chinese
(translated):

"Cloud resources and cost for your approval (A-4 runs first; A-1 and A-8 then
run on the same services). Every resource is named with the prefix
csci599-a4-spike-, labelled app=csci599-a4 and purpose=m1-spike, in region
us-central1:

- Cloud SQL instance csci599-a4-spike-sql: PostgreSQL 17, Enterprise edition set
  explicitly (not the default Enterprise Plus, which costs about USD 42.5 per
  week), db-f1-micro, 10 GB SSD, one zone, no backups.
- Two Cloud Run services, csci599-a4-spike-desk and csci599-a4-spike-gate,
  billed per request, with the default CPU allocation and a minimum of 0
  instances; each with a service account of the same name.
- Two more service accounts: csci599-a4-spike-sched (the stand-in for the
  scheduler in A-8, to test the three calls between services) and
  csci599-a4-spike-migrate (runs the one-off database migration job).
- Two Cloud Run jobs: csci599-a4-spike-migrate and csci599-a4-spike-sched.
- Other: 3 secrets in Secret Manager (the passwords of the three database
  roles) and 1 image repository csci599-a4-spike; images built with Cloud
  Build; the required APIs enabled (free).

Cost: by the Cloud SQL price facts gathered in M0, the database costs about USD
2.17 per week, about USD 0.31 per day; the other resources stay within free
quotas or cost a few cents. Kept at most 48 hours, the expected total is about
USD 0.70. If the spending approaches USD 5, I stop and report to you. Assignment
4 has spent nothing so far.

Removal: within 48 hours the teardown script deletes the jobs, the services,
the database instance, the secrets, the image repository and the service
accounts, then lists by name and label to confirm that nothing is left; the
result is recorded as evidence. If it were forgotten, the database alone would
cost about USD 9.45 a month.

The paid part of the model bake-off: about 100 Gemini calls, expected below USD
0.20, within the total cap of USD 45 set by ADR 0006.

Which cloud project: the project gcloud is configured with already holds the
Cloud Run services of Assignments 1 and 2. I recommend a separate project for
Assignment 4: fully isolated from the earlier assignments' resources, and
removed completely by deleting the whole project after grading. The cost is
that you create the project and link a billing account, which only you can
do, and then tell me the project ID."

The cost figures come from `planning/evidence/m0-cloud-sql-facts-20261119.json`.

## Agent interpretation

Explicit in the owner's reply:

- The M1 spike resources listed above and their cost are approved.
- They are created in a new project for Assignment 4, not in the project that
  gcloud is configured with.

Agent reading, not the owner's words:

- The owner creates the new project and links the billing account; the agent
  never changes billing settings. The agent waits for the project ID before it
  creates anything, passes the project explicitly on every command, and does
  not change the default project of the gcloud configuration.
- The approval covers exactly the resources, the lifetime of at most 48 hours,
  the stop at USD 5 and the removal described above, and the estimated cost of
  the paid Gemini calls of the bake-off within the USD 45 cap. Anything more
  needs a new report.
- The model keys stay the owner's to provide: the NVIDIA developer key, and the
  billed Gemini key if that route is measured.

Not granted by the reply: a change of billing settings, any resource beyond the
list, a push, a pull request or a merge.
