# ADR 0071: Release Linkage (T-PKG-04, SUB-14) and the M10 Plan Edits

- Captured at (UTC): 2026-10-28T01:14:49.434828+00:00
- Amended by [ADR 0073](0073-application-file-set-and-adr-corrections.md): evaluation
  evidence run before deployment is linked on the application-file set.
- Status: accepted. The coordinating session approved this session's proposals (G61
  points 1 to 6 and plan edits 1 to 5); the approval is the coordinator's and is not
  stated to be the owner's. The production-file set below is this session's design
  within that approval.
- Relevant milestone: M10 (with an M8 deliverable and rule). Requirements DEP-04,
  SUB-02, SUB-12, SUB-13, and the new SUB-14; checks T-DEP-01, T-DOC-02 to T-DOC-04,
  T-PKG-02, T-PKG-03, and the new T-PKG-04. Audit items G22, G29, G49, G58, G61, G64,
  G71, G82.
- Source: [coordinator approval](../prompts/2026-10-28T011449Z-m10-coordinator-approves-g61-and-plan-edits.md),
  answering the proposals of [ADR 0070](0070-m10-preparation-in-parallel.md)'s work.
- Snapshots: `../evidence/*-before-adr-0071-20261028.md` and
  `../evidence/*-after-adr-0071-20261028.md` for `TEST_PLAN.md`, `REQUIREMENTS.md`,
  `MILESTONES.md`, and `IMPLEMENTATION_PLAN.md`.

## Context

The evidence for the live checks covers one build. Before this decision nothing tied
the submitted ZIP or the Cloud Run revision to that build (audit G61): after M8 the
plan reran only T-LIVE-01, and documents, M9 evaluation code, or a late fix could
change after acceptance. The preparation also found that four checks did not say
what they compare or run (G29, G49, G58, G71, G82 on the index build; G62 on the
compared document), and that `IMPLEMENTATION_PLAN.md` still reads as a current plan
(G22, G64).

## Decision 1: release linkage (G61)

1. **One accepted commit C**: the commit whose image passed the M8 live checks.
2. **Image**: `deploy.sh` builds from commit C, records the image digest, and labels
   the revision `commit-sha=<40-hex C>`. Whether `/health` also reports the source
   commit is an M8 code decision that the coordinator routes to M8, before its freeze.
3. **ZIP**: `package_source.py build --commit Z --final`. The ZIP is deterministic for
   a commit, so anyone can rebuild it from Z and compare its digest.
4. **Production-file equality, not commit equality.** The documents are finished after
   deployment, so Z may be later than C. The check passes only if every production file
   has the same SHA-256 at Z as at C. `package_source.py compare` computes this from two
   sources (a release manifest, a ZIP, or `git:<rev>`).
5. **Release manifest**: an immutable file under `planning/evidence/` recording C, Z,
   the ZIP and internal-manifest digests, the image digest, the revision and its label,
   and, for every acceptance evidence file, its commit and its production-file equality
   with C.
6. **New check and requirement**: T-PKG-04 (release linkage, offline and live, M10) and
   SUB-14 (release linkage). The MILESTONES rule: a production-file change after the M8
   acceptance means a redeploy, T-LIVE-01 to T-LIVE-09, GT-01 to GT-15 against the new
   revision, and a fresh, independently authored held-out suite; the new commit becomes
   C.

**The production-file set** (`PRODUCTION_PREFIXES` and `PRODUCTION_FILES` in
`scripts/package_source.py`): `src/` except `src/eval/`, `static/`, `data/corpus/`,
`main.py`, `requirements.txt`, `uv.lock`, `pyproject.toml`, `.env.example`,
`Dockerfile`, `.dockerignore`, `.gcloudignore`, and `deploy.sh`.

- Two refinements of the proposal's list. The two ignore files are added, because they
  decide what reaches the build context. `src/eval/` is left out, because M9 changes
  the evaluation runner after the M8 acceptance and proposal point 1 already requires
  evaluation code to stay outside the production import path.
- That condition is enforced by a test: no module under `src/` outside `src/eval/`, and
  not `main.py`, imports `src.eval`.

## Decision 2: plan edits 1 to 5

1. **T-PKG-02** names the scan (the shipped `.gitleaks.toml` must find nothing; the
   default-rule result is recorded too) and lists the required files. How the ZIP
   handles the default-rule findings in `planning/events/` (G35) remains the owner's
   decision; nothing here assumes an answer.
2. **T-PKG-03** runs through `package_source.py reproduce`: uv and pip installs, the free
   corpus verification, `build-db` and `verify_index` with a supplied index (or the
   paid build), the tests, the app start, and, after M7, the image build from the
   extracted ZIP with the index.
3. **DEP-04 and T-DEP-01** put the index build (`ingest build`, then `verify_index`)
   before the image build, starting from the source ZIP.
4. **T-DOC-02, T-DOC-03, T-DOC-04** name `docs/architecture.md` as the compared file
   (`tests/app/test_architecture_doc.py`). The `docs/sections` tests stay until M10
   decides on a single source.
5. **`IMPLEMENTATION_PLAN.md`** gets a one-line note at the top: a historical M0
   proposal whose routing table is superseded by ADR 0022, with a link to
   `docs/architecture.md`.

## Alternatives considered

- **Commit equality between the ZIP and the deployed image.** Rejected in the proposal:
  every documentation fix after deployment would force a redeploy and the full live
  reruns.
- **All of `src/` as production.** Rejected: the M9 evaluation runner would then force
  a redeploy, although it never runs in the service.

## Consequences

- M10 cannot complete without T-PKG-04, and M8's `deploy.sh` must label the revision.
- A change to any production file after M8 restarts the live acceptance; the
  `compare` report shows whether a change touched that set.
- `milestones.json` is unchanged: its M10 acceptance already requires the release
  manifest.
