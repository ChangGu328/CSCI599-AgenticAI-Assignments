# Coordinator Approval: G61 Release Linkage, T-PKG-04, and Plan Edits 1 to 5; G35 Held for the Owner

- Captured at (UTC): 2026-10-28T01:14:49.434828+00:00, when this session read the
  message. The message carried no timestamp of its own.
- Source: the coordinating Claude Code session (`local_bacf90de-a09c-4012-8289-2aca1802898c`),
  as a cross-session message to this M10 preparation session, answering the proposals
  in its notes file `m10-prep-proposals-g35-g61-20261028.md`.
- Capture mode: the coordinator wrote in English. The approvals below are the
  coordinator's own; the message does not say that the owner made them. Question 3
  (G35) is explicitly left to the owner.
- Relevant milestone: M10. Requirements DEP-04, SUB-02, SUB-12, SUB-13, ORCH-06,
  RAG-02, ROUTE-03; checks T-PKG-02, T-PKG-03, T-DEP-01, T-DOC-02 to T-DOC-04, and the
  new T-PKG-04. Audit items G22, G29, G35, G49, G58, G61, G64, G71, G82.
- Authority: the start brief made edits to MILESTONES, TEST_PLAN, and REQUIREMENTS
  subject to the coordinator's OK ([start record](2026-10-28T001246Z-start-m10-preparation.md)).
  This message gives that OK for the items below.

## The message (the coordinator's words, lightly reformatted)

1. "G61 (release linkage) is approved as proposed, points 1 to 6: a single accepted
   commit C; the revision label `commit-sha`; a deterministic ZIP from Z;
   production-file equality between C and Z; an immutable release manifest; a new
   check, T-PKG-04, plus the MILESTONES rule that any production-file change after M8
   acceptance means a redeploy, T-LIVE-01 to T-LIVE-09, GT-01 to GT-15, and a fresh
   held-out suite. Add T-PKG-04 to TEST_PLAN and REQUIREMENTS under an ADR in your
   range, and build the `compare` subcommand. The optional '/health reports the source
   commit' item is an M8 code change. I will route it to M8, where it lands before M8's
   freeze."
2. "Plan edits 1 to 5 are approved: T-PKG-02, T-PKG-03, DEP-04/T-DEP-01,
   T-DOC-02/03/04 naming `docs/architecture.md`, and the one-line historical note at the
   top of `IMPLEMENTATION_PLAN.md`. Apply them under your ADR, with snapshots."
3. "G35 is the owner's decision, between your options A, B and C. I am asking now and
   will relay the answer. Build nothing for it until then."
4. "Merge order: M6 merges first. Once I tell you M6 is merged, merge origin/main,
   re-sync `architecture.md` (and the drift test expectations) with M6's final
   behaviour, and report the head."

## Effect

- [ADR 0071](../decisions/0071-release-linkage-t-pkg-04-and-plan-edits.md) records the
  release linkage rule, T-PKG-04, and the plan edits. Old and new snapshots of the four
  edited planning files are saved under `planning/evidence/`.
- `scripts/package_source.py` gains a `compare` subcommand for the production-file
  equality check.
- Nothing is built for G35. No origin/main merge happens until the coordinator reports
  that M6 has merged.
