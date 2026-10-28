# Brightspace Submission Checklist (M10)

- Status: preparation draft (ADR 0070), written at branch `a2/m10-submission`. It maps
  the six items of handout Section 5 to what is uploaded and to the checks that must
  pass first. It is updated in the final M10 gate.
- Who acts: the owner uploads. When and how to submit is the owner's decision
  (ADR 0004); on 2026-10-27T23:45:48Z the owner chose to decide the timing closer to
  the due time ([decision record](prompts/2026-10-27T234548Z-rubric-audit-decisions.md),
  question 3). No agent uploads anything.
- Recorded due time: 2026-10-27 23:59, assumed US Pacific (2026-10-28T06:59Z; ADR
  0003, D9). It is recorded only and changes no scope or check.

## 1. The six handout items

| # | Handout Section 5 item | What goes to Brightspace | Where it comes from | Ready when | State at the preparation head |
| --- | --- | --- | --- | --- | --- |
| 1 | Live deployment URL, public, answers arbitrary reasonable queries | The Cloud Run URL, in the submission text | `README.md` "Live URL" line; `deploy.sh` output (M8) | M8 complete: T-DEP-01, T-DEP-02, T-LIVE-01 to T-LIVE-09, GT-01 to GT-15 live, the live held-out suite; T-LIVE-01 again on the day of submission | Not deployed (M8 pending) |
| 2 | Source code ZIP without `.env`, generated index, or secrets; with pinned `requirements.txt` and placeholder `.env.example` | The ZIP built from the final commit Z (the accepted commit C, or a later one with the same production files) | `python3 scripts/package_source.py build --commit <Z> --final` | T-PKG-01, T-PKG-02 and T-PKG-05 (`verify --manifest --gitleaks both`), T-PKG-03 (`reproduce`), and T-PKG-04 (`compare` with the accepted commit) pass on that exact ZIP; release manifest saved as evidence | Tool and its tests committed; the final ZIP is not built (it must come from the final commit) |
| 3 | `docs/architecture.md` (diagram with state schema, agent responsibilities and tools, routing table, RAG shape, durable-state design) | Inside the ZIP; also attached on its own if the form allows files | `docs/architecture.md` | No "Pending" block left; `tests/app/test_architecture_doc.py` passes; T-DOC-01 to T-DOC-05 review against the final build | Assembled draft with Pending blocks for M6 to M9 |
| 4 | `docs/evaluation.md` (RAGAS four metrics, latency with TTFT and cold versus warm, cost per query, provider comparison) | Inside the ZIP; also on its own if allowed | `docs/evaluation.md` (M9) | T-EVAL-01 to T-EVAL-05 and T-ROUTE-04 pass | Missing (M9 pending) |
| 5 | `PROCESS_LOG.md`, 200 to 300 words, four sections | Inside the ZIP; also on its own if allowed | `PROCESS_LOG.md`, written by the owner | T-DOC-06: owner-authored, four sections, word count checked, facts block removed | Skeleton only (headings, placeholders, facts block) |
| 6 | `README.md`: setup, local run, deploy, provider requirements, current cost and access | Inside the ZIP; also on its own if allowed | `README.md` | T-DOC-07 checklist; T-DEP-01 walked the final deploy commands; the live URL is filled in; every linked document matches the tested build | Rewritten draft; deploy section is a draft marked "verified in M8"; no URL yet |

## 2. Steps before the upload

1. All milestones M6 to M9 complete with linked evidence; the final rubric audit
   (T-AUDIT-01) shows passing evidence for every requirement row.
2. The accepted commit C is fixed: the one whose image passed the live checks. The
   final commit Z is C or a later commit that changes no production file (ADR 0071).
3. Build the ZIP from Z with `--final` (every required file present, both secret
   scans recorded), then
   run `verify --manifest <release manifest> --gitleaks both` (T-PKG-02 and T-PKG-05: the
   shipped-config scan is clean, a fresh default-rule scan matches the recorded counts,
   and the README states them) and `reproduce` on that exact ZIP. Save the build
   output, the verification report, and the reproduction report as new immutable files
   under `planning/evidence/`, and record events for them.
4. Release linkage (T-PKG-04, ADR 0071, ADR 0073): run `package_source.py compare
   --accepted git:<C> --release <zip>` (C is the commit whose image passed the M8 live
   checks), and the same production-set comparison between C and the commit of every
   piece of evidence produced on the deployed build (M8 live checks, grader tasks, the
   live held-out suite). Compare C with the commit of the M9a RAGAS run on the
   application set: `compare --set application --accepted git:<C> --release
   git:<run commit>`. Every comparison must show identical files of its set. Read the deployed revision's
   `commit-sha` label and image digest with value-free formats. Save the immutable
   release manifest with C, the ZIP's commit, the ZIP and internal-manifest digests, the
   image digest, and the revision.
5. On the day of submission, run the live health and RAG smoke check (T-LIVE-01)
   against the URL that will be submitted.

## 3. The upload (owner)

1. Paste the live URL into the submission text.
2. Upload the ZIP. If the form takes several files, also attach `docs/architecture.md`,
   `docs/evaluation.md`, `PROCESS_LOG.md`, and `README.md` from the same commit.
3. Afterwards, compute the SHA-256 of the uploaded ZIP file and compare it with
   `zip.sha256` in the release manifest. Record the upload time and the digest in a new
   prompt record (the owner's own statement), so the submission is tied to the commit.

## 4. Open decisions for the owner (not decided here)

The release-linkage rule (G61) is decided: ADR 0071, approved by the coordinating
session. The ZIP's handling of the reviewed recorder digests (G35) is decided: the owner
kept `planning/events/` in the ZIP with a README note (ADR 0072).

| Item | Question | Why it matters |
| --- | --- | --- |
| Q3 | When and how to submit | Decided by the owner closer to the due time |
| G34, G52, G56 | How long the URL must keep answering after submission, and how that is watched | The URL is graded live after the due time |
