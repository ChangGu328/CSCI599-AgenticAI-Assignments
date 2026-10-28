# Coordinator Instruction: Resume M10 for the Final Re-sync and Release Preparation

- Captured at (UTC): 2026-10-28T12:44:17.669882+00:00, when this session processed the
  message.
- Source: the coordinating Claude Code session (`local_bacf90de-a09c-4012-8289-2aca1802898c`),
  as a cross-session message. It resumes this session under the owner's pause
  ([pause record](2026-10-28T061436Z-m10-pause-until-m7-m8-m9-merge.md)), whose
  condition (M7, M8, and M9 merged) the coordinator reports as met; main is
  `623e2316545b076e041491359f006cdbb220f68d`.
- Capture mode: the coordinator wrote in English; paraphrased below. Owner decisions it
  mentions are named with the coordinator's times; their own records are on main.
- Relevant milestone: M10. Checks T-DOC-01 to T-DOC-08, T-DEP-01, T-PKG-01 to
  T-PKG-05; requirements SUB-01 to SUB-14.

## Merge outcomes reported (checked in this session; see the evidence file)

PR #33 (page follow-up, head 4ac5173, merge 9ee9a38, 07:30:59Z), PR #34 (M7 container,
head bea128e, merge 8574668, 08:40:15Z), PR #35 (M6 fixes, head 37abe88, merge b885b6f,
09:15:19Z; not rechecked by the coordinator, by owner instruction of 09:08:39Z), PR #36
(M8 deploy and live checks, head fde3050, merge 734b70e, 12:18:22Z), PR #37 (M9
evaluation, head 2188f6c, merge 623e231, 12:42:07Z). Every merge is a merge commit locked
to its head.

## Facts for the release (the coordinator's)

- Live URL `https://csci599-a2-ir4mkrsy5a-wl.a.run.app`, revision `csci599-a2-00004-czm`,
  image `sha256:4bed118e3b0bda425fbd921181cbe99100f1482a5ff93bebe5250e24ad804411`.
- The image was built once, by Cloud Build `2e7daa65`, from commit `8016915`, so for
  T-PKG-04 the accepted commit C is `8016915`; the freeze record is `b71781a` (the M8
  refreeze at `182b214`). The coordinator found no production-file change (ADR 0071 set,
  `src/eval/` excluded) between `8016915` and `2188f6c`; this session recomputes it with
  `package_source.py compare`.
- Grading settings (owner decision 11:09:56Z): minimum 1 instance, maximum 3, 120 turns
  per hour, USD 5 per day per instance. The cold-start figures were measured at minimum 0.
- Owner decisions on main that the README must follow:
  - 11:34:56Z, held-out suite B: record and disclose B05 (11 of 12 cases and 42 of 43
    criteria passed; B05 was a compound question routed to one agent), named as a known
    limitation, as audit G2 and G24.
  - 11:54:51Z and 11:56:44Z, RAGAS: the existing scores are the final results, with no
    build-difference disclosure in the deliverables. The coordinator's limits, which the
    owner did not waive: no sentence may state or imply that RAGAS scored the deployed
    build; no evidence may change; T-PKG-04 records its computed result exactly as
    computed, including how the RAGAS evidence links on the application-file set
    (ADR 0073), and the check is not adjusted to change that result.

## The instruction (paraphrase)

1. Merge origin/main `623e231` into `a2/m10-submission` with a merge commit, keeping both
   sides' intent; regenerate STATUS.md.
2. Commit the owner's grace-day record unchanged (sha256 prefix `9d86f44f4ebaf995`) and
   record the PR #33 to #37 outcomes.
3. Final re-sync of `docs/architecture.md` against the sections M7, M8, and M9 changed,
   and finish the README: the live URL; local runs with uv and pip; the container;
   rebuilding the index from the ZIP; deployment from the fresh-project commands; the G35
   Secret scanning section; known limitations (J9, compound routing and the suite B
   result, the two in-image git tests, the cold-start figures at minimum 0, T-DEP-01 on
   the shared project); a grading-window note ("after grading, the owner runs
   `MIN_INSTANCES=0 ./deploy.sh --redeploy --yes`"); and fix the stale paragraph that says
   conversation memory is in-process.
4. `PROCESS_LOG.md` stays the skeleton; the owner writes the narrative.
5. Prepare `package_source.py` for the final ZIP but do not build it: it waits for the
   owner's PROCESS_LOG text, which this session then commits verbatim and builds from.
6. Run the exact-head checks, draft a PR comment in the coordinator's notes folder, and
   report the head with the owner's remaining to-do items.

Not approved, to be asked through the coordinator: M10's push, PR, and merge; the
release-day T-LIVE-01 check (one `/health` read and one RAG turn, about USD 0.01 to
0.05). Unchanged rules: no push, PR, or merge from this session; no live or paid calls;
no key values printed or recorded.

## Effect

- The steps above are carried out in that order. The grace-day record was already
  committed at `8f8a408`; it is re-verified unchanged, not copied again.
