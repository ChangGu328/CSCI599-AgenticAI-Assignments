# ADR 0074: TTL Policy and Uptime Check Outside deploy.sh; Served-Image Links for Live-Run Evidence; Deployment Files Required as Presence Only

- Captured at (UTC): 2026-10-28T22:17:11+00:00
- Status: accepted.
  - Decisions 1 and 2 are the owner's (2026-10-28T21:53:05Z, questions 2 and 3).
  - Decision 3 (outside `deploy.sh`) and decisions 4 to 7 are the coordinator's
    rulings, relayed with those answers.
  - The tool design in decision 5 is this session's, within the rulings.
- Relevant milestone: M10.
  - Requirements: SUB-02, SUB-14, DEP-08, DEP-09.
  - Checks: T-PKG-02, T-PKG-04.
  - Audit items: G34, G52, G56.
- Sources:
  - [owner decision record](../prompts/2026-10-28T215305Z-m10-release-ttl-monitoring-processlog.md);
  - the coordinator's rulings, recorded as prompt event `01793224902037387000-f67fb3c0ace9`.
- Related:
  - ADR 0040 (the `expire_at` field);
  - ADR 0071 (release linkage);
  - ADR 0073 (file sets);
  - ADR 0081, section 8 item 4 (the TTL step proposed for `deploy.sh`).
- Snapshots:
  - `../evidence/adr-0074-snapshot-20261028.md`;
  - `../evidence/test-plan-before-adr-0074-20261028.md` and
    `../evidence/test-plan-after-adr-0074-20261028.md`;
  - `../evidence/submission-checklist-before-adr-0074-20261028.md` and
    `../evidence/submission-checklist-after-adr-0074-20261028.md`.

## Context

- **No TTL policy.** Every stored document carries `expire_at` 30 days after its last
  write, and the documents say conversations expire, but no TTL policy existed, so
  nothing was deleted.
- **No monitoring.** Nothing watched the URL through grading (G34, G52, G56; DEP-09).
- **`deploy.sh` is a production file.** The release linkage compares production files
  with the accepted commit C = `8016915` (ADR 0071). A change to `deploy.sh` after C
  would make the ZIP's commit fail that comparison.
- **The M9b runner commits.** `b0957b9` (the gap run) and `82743fa` (the records
  summary) predate the M8 merge and have no `deploy.sh`. Their production-set
  comparison with C fails, although both runs measured the deployed service.
- **Required files.** `REQUIRED_FILES` did not name the four `deploy/` files that the
  README's deploy commands use.
- **The cost figure.** `docs/cost_analysis.md` cited the superseded 1,200/150 index
  build.

## Decision

1. **Firestore TTL policy (owner).**
   - Field `expire_at` on the four collection groups the saver writes:
     `langgraph_threads`, `checkpoints`, `blobs`, `writes`.
   - Database `(default)` of `csci599-agenticai-510708`.
   - Created by hand on 2026-10-28 at 22:04Z.
   - Read back value-free as `ACTIVE`
     (`../evidence/m10-ttl-and-uptime-setup-20261028.json`).
   - Before creation, the database's only root collection was `langgraph_threads`, so
     the policies reach Assignment 2's documents only. The database was created on
     2026-10-27 for Assignment 2.
2. **Uptime check (owner).**
   - `csci599-a2 health` on `https://csci599-a2-ir4mkrsy5a-wl.a.run.app/health`.
   - The JSON path `$.status` must equal `"ok"`, because `/health` answers HTTP 200
     even when degraded.
   - `gcloud` defaults: a 1-minute period, all six checker regions, a 60-second
     timeout, and TLS validation on.
   - No alerting policy and no notification channel. The owner adds their own email
     channel in the console, so no agent handles the address.
3. **Both are one-off setup steps outside `deploy.sh` (coordinator).** They are steps 7
   and 8 in the README and `docs/sections/deployment.md`. `deploy.sh` stays as it was
   at C, so T-PKG-04's production comparison is unaffected.
4. **Deployment files are required, presence only (coordinator).**
   - `deploy/service.env`, `deploy/create_secrets.sh`, `deploy/cloudbuild.yaml`, and
     `deploy/compact_sqlite.py` join `REQUIRED_FILES`, and T-PKG-02's row lists them,
     with `docs/cost_analysis.md`.
   - The production set is unchanged. The deployed settings are read back from the
     live service (revision, image, scaling and CPU annotations, health) in
     `../evidence/m8-settled-service-20261028.json`, so the evidence of what runs does
     not rest on these files' text.
5. **Served-image links for live-run evidence (coordinator; tool design here).**
   - `package_source.py release --served-link NAME=EVIDENCE --deploy-record RECORD ...`
     records a second, separately labelled link for each piece of live-run evidence:
     - the evidence's run windows (`run.started` to `run.ended`, or each of
       `sources[]`);
     - the serving revision of each window: the latest deploy record that finished
       before the window, plus any deploy during it;
     - that revision's image digest, compared with C's image digest
       (`sha256:4bed118e...`, Cloud Build `2e7daa65`);
     - whether the window's URL is the deployed URL.
   - The commit comparisons are kept exactly as computed. For the M9b runner commits
     that is `passed: false`.
   - The served-image links have their own `passed` and do not change T-PKG-04's
     `passed`.
   - **Why live evidence links through the served image:** a live run measures the
     service that answered, and the image digest identifies the code that answered. The
     runner checkout only holds the client that sent the requests. All four M8
     revisions (`00001` to `00004`) run the one image built from C.
   - There is no such link for the M9a RAGAS run. It ran locally, not against a
     deployed image, and its application-set result stays as computed.
6. **Revision label (coordinator).** The release manifest records the label as read,
   beside ADR 0071's `commit-sha=<40 hex>` form (`revision_label`). The deployed label
   is `source_commit=<12 hex>`. There is no redeploy.
7. **Cost figure (coordinator).** `docs/cost_analysis.md` now gives the deployed
   1,600/200 build: 3,471,132 tokens and USD 0.0694
   (`../evidence/m2-ingest-build-1600-200-20261025.json`). This corrects a document
   error; no evidence changes.

## Alternatives considered

- **A TTL or uptime step in `deploy.sh`** (ADR 0081, section 8 item 4): rejected
  (decision 3).
- **Adding the `deploy/` files to the production set**: rejected. It would change
  T-PKG-04's definition after C, and the deployed settings are already read back live.
- **Replacing the M9b commit comparison with the served-image link**: rejected. The
  computed result stays, and the second link sits beside it.

## Consequences and risks

- **T-PKG-04 still fails on two kinds of link.** The release manifest still records
  `passed: false` for the M9b commit links and for the RAGAS application-set link, so
  its overall `passed` is false. The served-image links explain the M9b runs; nothing
  changes the RAGAS result.
- **TTL deletion has not been observed.** Firestore deletes an expired document in the
  background, typically within 24 hours, and bills it as a document delete. No document
  has expired yet. A conversation idle for 30 days is gone, as the documents say. A
  future collection with one of these four group names in this database would be
  covered too, if its documents carried `expire_at`.
- **The uptime check alerts nobody** until the owner adds a channel and an alerting
  policy.
- **After grading, the check must be deleted too.** Its six requests a minute would
  keep an instance running, and with CPU allocated outside requests that instance costs
  about as much as the warm one. The README's grading-window note gives the command.
- **Free-tier reading.** About 259,200 executions in a 30-day month, against a free
  allotment of 1 million uptime-check executions per project per month. That is
  Google's pricing page as read on 2026-10-28; alerting policies on uptime metrics are
  not charged there.
- **Plan text not yet changed.** TEST_PLAN T-PKG-04 does not mention served-image
  links. The edit is proposed to the coordinator, not made.
