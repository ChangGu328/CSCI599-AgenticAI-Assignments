# ADR 0010: Share the Assignment 1 GCP Project With Strict Isolation

- Captured at (UTC): 2026-10-25T11:11:18.275609+00:00
- Status: accepted. The owner chose the project; the agent checked it and added
  the isolation rules below.
- Relevant milestone: M6 (Firestore), M7 and M8 (deployment); D6, D11.
- Source: [owner message](../prompts/2026-10-25T111118Z-env-ready-shared-gcp-project.md).
- Evidence: `../evidence/gcp-project-check-20261025.json`.

## Decision

Assignment 2 deploys to `csci599-agenticai-510708`, the Assignment 1 project, in
`us-west2`. That project already has billing, education credits, the core
deployment APIs, and an authenticated gcloud setup.

## Isolation rules

1. Never modify, redeploy, or delete Assignment 1 resources:
   - the Cloud Run service `csci599-a1`;
   - its images in the `csci599` repository;
   - the runtime account `csci599-a1-runtime`.
   The Assignment 1 service may still matter for a pending regrade.
2. Assignment 2 resources get their own names:
   - the Cloud Run service `csci599-a2`;
   - the image `csci599-a2` (in the existing repository, or a new one if the
     deploy design calls for it);
   - the runtime account `csci599-a2-runtime`, holding only the roles it needs,
     such as `roles/datastore.user`;
   - secrets prefixed `csci599-a2-`;
   - the label `app=csci599-a2` on every resource, to separate costs.
3. `deploy.sh` refuses to deploy to the name `csci599-a1`, and all of its create
   steps are idempotent.
4. Fresh-project reproducibility (DEP-04, T-DEP-01): the README and `deploy.sh`
   must enable every API and create every resource Assignment 2 needs. They must
   not rely on anything Assignment 1 already set up.
5. Project-wide changes need owner approval when the step that needs them is
   reached:
   - enabling `firestore.googleapis.com` and `secretmanager.googleapis.com`;
   - creating the Firestore database, whose location is permanent (the plan is
     Native mode in `us-west2`).
6. Automated read-only gcloud queries run with `--quiet`, so no prompt can wait or
   be answered implicitly. Commands that change resources pass every choice
   explicitly as a flag.

## Alternatives

A new project per assignment would give the cleanest isolation and a true
fresh-project rehearsal. It would also mean new billing and credit setup. Not
chosen; the owner prefers the shared project. Rule 4 covers the reproducibility
part.

## Consequences

- The Firestore database location and mode are permanent once chosen, so that
  choice is made deliberately in M6 or M8.
- Costs are separated by labels and service names, not by project.
