# Coordinator Review of a2/m10-submission at 8fa9840 (E24 to E41, E43, E45) and the E43 Decision

- Captured at (UTC): 2026-10-28T04:07:43.427989+00:00, when this session processed the
  message.
- Source: the coordinating Claude Code session (`local_bacf90de-a09c-4012-8289-2aca1802898c`),
  as a cross-session message. It points to the coordinator's read-only review output
  (`review.json`, sha256
  `ff17454c1d5572980803e87d1a7f78a85eb8e148e4e6918ff69f6dcc4c6f482f`, in the
  coordinator's scratchpad; not copied into the repository), produced with two
  verifiers per finding and a critic. IDs E1 to E45 follow that file's order.
- Capture mode: the coordinator wrote in English. The E43 decision is the
  coordinator's, stated as a plan edit inside its approval scope; the message does not
  say the owner made it.
- Relevant milestone: M10. Checks T-DOC-01 to T-DOC-04, T-PKG-02 to T-PKG-05;
  requirements SUB-02, SUB-14.

## The message (the coordinator's words, lightly reformatted)

"Yours are E24-E41 plus the critic items E43 and E45. Fix them with tests or records,
small commits naming the E ID, and no history rewrite.

Fix first:
- E34: a committed `.ENV` holding a Tavily key passes the forbidden-path check, the
  --final Gitleaks gate and verify, and ships in the ZIP. Make every exclusion
  case-insensitive. Add a key-content check that does not rely only on Gitleaks rules,
  since Gitleaks misses Tavily keys. Test with planted variants.
- E35: `git archive` applies the builder's git config (autocrlf, attributes), so the
  ZIP is neither 'as committed' nor deterministic. Neutralize that with
  `-c core.autocrlf=false` plus an attributes override, or build from the object store,
  and test it.
- E24: Section 0 overclaims what the drift test checks. Either extend the test to cover
  the marked tables' values, or state exactly what is checked.
- E43, decided by the coordinator (a plan edit inside my approval scope): T-PKG-04 links
  evaluation evidence (M9a) on an application-file set, not the full production set.
  The set: `src/` minus `src/eval/`, `static/`, `main.py`, `uv.lock`,
  `requirements.txt`, `data/corpus/`. Deployment-only files are excluded: Dockerfile,
  `.dockerignore`, `.gcloudignore`, `deploy.sh`. Put this one definition in
  `scripts/package_source.py`. a2-m9's `source_digests` will use the same set. Update
  T-PKG-04, SUBMISSION_CHECKLIST step 4 and ADR 0071 with a superseding ADR in your
  range. Acceptance evidence produced on the deployed build (M8 live checks, GT,
  held-out) still uses the full production set.
- E45: once M9 merges, your docs contradict M9's code. Your re-sync after the merges
  covers this. Add it to the re-sync checklist.
- Then: E25 to E33, E36 to E41.

When done, report your head. Re-syncing `architecture.md` waits until M6 merges."

## Effect

- Each finding is fixed in its own small commit naming its E ID, with a test or a record.
- [ADR 0073](../decisions/0073-application-file-set-and-adr-corrections.md) records the
  E43 decision (it supersedes ADR 0071's single production set for evaluation evidence)
  and the corrections to ADR 0071 and ADR 0072 that the review found.
- The `architecture.md` re-sync still waits for the M6 merge.
