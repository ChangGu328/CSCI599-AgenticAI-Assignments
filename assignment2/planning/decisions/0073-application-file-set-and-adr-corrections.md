# ADR 0073: Evaluation Evidence Is Linked on the Application-File Set (E43); Corrections to ADR 0072 (E40)

- Captured at (UTC): 2026-10-28T04:07:43.427989+00:00
- Status: accepted. The coordinating session decided this as a plan edit inside its
  approval scope; the message does not say the owner made it. The code layout below is
  this session's design within that decision.
- Relevant milestone: M10 (with M9 using the same definition). Requirement SUB-14;
  check T-PKG-04, T-PKG-05. Review findings E43 and E40.
- Source: [coordinator review and decision](../prompts/2026-10-28T040743Z-m10-coordinator-review-e24-e45.md).
- Supersedes, in part: [ADR 0071](0071-release-linkage-t-pkg-04-and-plan-edits.md)
  Decision 1 points 4 to 6, where one production-file set linked every piece of
  acceptance evidence.
- Snapshots: `../evidence/test-plan-before-adr-0073-20261028.md`,
  `../evidence/test-plan-after-adr-0073-20261028.md`,
  `../evidence/submission-checklist-before-adr-0073-20261028.md`, and
  `../evidence/submission-checklist-after-adr-0073-20261028.md`.

## Context

ADR 0071 links every acceptance evidence file to the accepted commit C by identical
production files, and that set includes `Dockerfile`, `.dockerignore`, `.gcloudignore`,
`deploy.sh`, and `pyproject.toml`. The M9a RAGAS run happens once on the M6 freeze,
before M7 adds the container files and M8 adds `deploy.sh`. So the comparison between C
and the M9a run's commit fails by construction (the review's probe: removed
`.dockerignore`, `.gcloudignore`, `Dockerfile`; changed `pyproject.toml`). M10 could
then not complete without a second paid run, which breaks "run once". The M9 runner
also used its own, different file list.

## Decision

1. **Two sets, one definition** (`scripts/package_source.py`):
   - the **application set** (`is_application`): `src/` without `src/eval/`, `static/`,
     `data/corpus/`, `main.py`, `uv.lock`, and `requirements.txt`;
   - the **production set** (`is_production`): the application set plus the build and
     deployment files `pyproject.toml`, `.env.example`, `Dockerfile`, `.dockerignore`,
     `.gcloudignore`, and `deploy.sh`.

   The M9 runner's record of its source digests uses the application set from the same
   file.
2. **Which evidence uses which set** (T-PKG-04):
   - evaluation evidence produced before deployment (the M9a RAGAS run) is compared
     with C on the application set (`package_source.py compare --set application`);
   - the ZIP's commit Z, and every piece of evidence produced on the deployed build
     (the M8 live checks, the grader tasks, the live held-out suite), are compared with
     C on the production set, as ADR 0071 says.
3. **The M8 rule is unchanged**: a production-file change after the M8 acceptance means
   a redeploy and the live reruns. A change to an application file after the M9a run
   also invalidates that run's linkage, because application files are production files.

## Correction to ADR 0072 (E40)

ADR 0072 Decision 3 says `verify --manifest <release manifest> --gitleaks both` reports
`secret_scan_matches_manifest` and `readme_section` results. The code never emitted
those names. The report has a `secret_scan_check` object with `check`, `fresh` (both
fresh scans), `recorded_gitleaks_version`, `problems` (a recorded-versus-fresh mismatch
reads "the default scan differs from the release manifest"; a README problem names the
section, a missing name, or the count), and `passed`; the report's own `problems` and
`passed` include them. ADR 0072 now points here.

## Alternatives considered (coordinator)

- **Repeat the paid RAGAS run after M8**, so it shares the production set: rejected; it
  breaks the owner-approved "run once" and doubles the spend.
- **Waive T-PKG-04 for the evaluation evidence**: rejected; nothing would detect a later
  change to the code that produced the scored answers.

## Consequences

- T-PKG-04 and the submission checklist name the set per evidence kind.
- `pyproject.toml` and `.env.example` changes after the M9a run do not affect its
  linkage. They do not change the code that answers, but they are production files, so
  they still restart the live acceptance after M8.
- The test `test_no_production_module_imports_the_evaluation_runner` still guards the
  `src/eval/` exclusion for both sets.
