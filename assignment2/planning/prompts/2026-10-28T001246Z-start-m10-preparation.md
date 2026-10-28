# Owner Instruction: Start the M10 Document and Packaging Preparation in a Dedicated Session

- Captured at (UTC): 2026-10-28T00:12:46.481026+00:00
- Source: the project owner's decision of 2026-10-27T23:45:48Z (question 2 of
  [the rubric audit decisions](2026-10-27T234548Z-rubric-audit-decisions.md):
  "Start both M9a and M10 preparation"), followed by the owner starting this
  session from the coordinating session's proposal card. The coordinator's start
  brief reports that the owner started the session that way; this session did not
  see the click, and its exact time is not known here.
- Capture mode: the coordinator's English start brief, paraphrased below. The
  owner's selected option is quoted from the decision record, which is a reviewed
  English rendering of options written in Chinese. The brief's conditions are the
  coordinator's words, not the owner's.
- Relevant milestone: M10 (preparation part). Requirements ORCH-06, RAG-02,
  ROUTE-03, MCP-03, DEP-04, DEP-08, SUB-01 to SUB-13; checks T-DOC-01 to T-DOC-04,
  T-PKG-01 to T-PKG-03. Audit items G5, G9, G12, G14, G20, G22, G35, G46, G47,
  G49, G51, G54, G58, G61, G62, G64, G71, G82.
- Authority: explicit owner decision (start M10 preparation now, in parallel) and
  the owner's start of this session.
- Working branch: `a2/m10-submission`, created with no upstream from `origin/main`
  at `d528e580a025375361fb88a87ec05608037ddb22`.

## The owner's choice (quoted from the decision record)

"M10 preparation: `architecture.md` is assembled from the sections. The README is
rewritten, adding pip usage and the steps to rebuild the index from the ZIP. A
packaging tool is built." The option also said this needs a plan-change ADR, and
that the documents must be checked again in M10 against the final behavior.

## Execution conditions (paraphrase of the coordinator's brief)

- Scope of the preparation:
  - `docs/architecture.md`, assembled as a copy from `docs/sections/*`, with the
    parts that describe pending M6 to M8 behaviour marked plainly. The section
    files are not edited now, because the M6 sessions edit them; M10 re-syncs the
    copy from the final sections. The RAG claims that overstate or misdescribe the
    production path (G9, G12, G14, G47) are corrected in `architecture.md` after
    checking each claim against the code at d528e58.
  - New drift tests that point the T-DOC checks (routing table, state schema,
    agents) at `docs/architecture.md`; the existing section tests stay until M10.
  - A rewritten `assignment2/README.md`: overview and status, local run with uv
    and a pip path from `requirements.txt`, the tests, rebuilding the index and
    the Data Agent database from the ZIP, a fresh-project deploy draft marked
    "verified in M8", and links to `architecture.md` and `evaluation.md` instead
    of stale planning files. The M6 session may change only the README status
    line.
  - A packaging tool that builds the source ZIP from a given commit, excludes
    `.env` and its variants, keys, the virtualenv, caches, and generated data,
    and writes a manifest with file hashes and the commit; tests for T-PKG-01 to
    T-PKG-03, including extracting the ZIP, rebuilding the index offline as far as
    possible, and running the tests.
  - A Brightspace submission checklist for the six Section 5 items (G51), as a
    planning file; the owner decides the timing.
  - A `PROCESS_LOG.md` skeleton with factual pointers to the planning records and
    marked places for the owner's own words. No narrative is written for the
    owner.
  - Proposals only, for the owner: how the ZIP and the README handle the reviewed
    recorder digests that stock Gitleaks reports (G35), and how the ZIP and the
    Cloud Run revision are tied to the accepted build (G61).
- The final M10 gate (doc checks against the final behaviour, the final rubric
  audit, the source ZIP of the final build, and the release manifest) runs after
  M8 and M9.
- ADR numbers 0070 to 0079 belong to M10. MILESTONES, TEST_PLAN, and REQUIREMENTS
  are not edited without the coordinator's approval; changes are proposed instead.
- Clean room: build only from the handout, the instructor's reference docs, and
  the `assignment2/` tree at d528e58, plus the coordinator's audit list and this
  decision record. No other branch or worktree is read.
- No paid call, no cloud action, no push, PR, or merge. Every commit goes through
  the pre-commit routine, including Gitleaks with the head's
  `assignment2/.gitleaks.toml`. No key's value, prefix, or length is printed,
  logged, or recorded.

## Effect

- The decision record is committed unchanged at
  `2026-10-27T234548Z-rubric-audit-decisions.md` (sha256
  `8ab562f4663ac788e17576a769caf3688d4cdbc009126b59153feea9db384607`); the M6 and
  M9a sessions commit an identical copy at the same path.
- [ADR 0070](../decisions/0070-m10-preparation-in-parallel.md) records the plan
  change. M10 is recorded as `in_progress`; the preparation follows these records.
