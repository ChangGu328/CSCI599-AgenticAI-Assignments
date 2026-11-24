"""The cloud deployment of the M3 walking skeleton: Cloud Run, Cloud SQL, Secret Manager and Cloud
Scheduler, all named csci599-a4 and labelled app=csci599-a4 where the type takes labels.

Adapted from the M1 cloud spike (spikes/a4_cloud/cloudspike, the same author; copied and changed, not
imported, because the spike stays out of the submission archive by ADR 0034): the step model, the
dry-run default, the record redactor, the teardown's not-found rule and the leftover survey. Changed
for M3: standard library only (the Cloud SQL Admin API call uses urllib), three images built from
one Dockerfile with Cloud Build configs, the application's environment and secrets, Cloud Scheduler
jobs with OIDC tokens instead of a stand-in job, both Cloud Build buckets named in the deploy and
the teardown, the billing window's start in the deploy record, and a render-only mode.

Entry points, from the assignment directory (dry run unless --live):

    python3 -m deploy.cloud.deploy --project PROJECT_ID
    python3 -m deploy.cloud.deploy --render-only [--project PROJECT_ID]
    python3 -m deploy.cloud.teardown --project PROJECT_ID
"""
