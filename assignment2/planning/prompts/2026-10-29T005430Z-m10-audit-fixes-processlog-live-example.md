# Owner Decisions After the Final Rubric Audit: Docs Fix Round, Keep PROCESS_LOG, One Live Example Check

- Captured at (UTC): asked 2026-10-29T00:51:43.698Z and answered 2026-10-29T00:54:30.729Z,
  in the coordinating session.
- Source: the project owner, answering three questions directly in the coordinating
  session.
- Capture mode: the owner selected options written in English. This record repeats
  the questions and the selected options.
- Relevant milestone: M10 (check T-AUDIT-01, and submission).
- Basis: the final rubric audit, workflow `wf_6d65e24f-8bf`, of main `d3ffe93` and the
  final ZIP. Its condensed report is `t-audit-01-final-rubric-audit-d3ffe93-20261029.json`,
  SHA-256 prefix 39398e5988f41d6f. The audit found:
  - 79 requirement IDs mapped;
  - 51 gaps: 30 confirmed by both verifiers, 20 split, 1 refuted;
  - no blocking or major gap confirmed.
  - Rows not fully satisfied:
    - DEP-01, DEP-06 (B05), SUB-14 (T-PKG-04) and SUB-08 (authorship): all owner-decided;
    - DEP-04: the README deploy order;
    - DEP-09: no alert channel, which is the owner's console step;
    - SUB-12: the image build from the ZIP was not recorded;
    - SUB-13: T-AUDIT-01 itself, whose exceptions are listed in the report.
- Timing reported to the owner: per the course syllabus, one grace day ends at
  2026-10-29T06:59Z, 23:59 PDT on October 28.

## Question 1: what now

The question said the audit found no blocking or major issue. About 12 minor docs gaps
were visible to a grader, and none needed a production change or a redeploy.
Examples:
- the README's first line still says "M10 in progress";
- deployment.md says "Nothing is deployed";
- the README's fresh-project deploy order fails at step 2;
- a few stale numbers and phrases.

Selected: "Docs fix round (Recommended)". The option said:
- the owner uploads the current ZIP now as a safety copy;
- M10 fixes the docs-only items on a new branch, rebuilds the ZIP, and reruns its
  checks;
- the coordinator quick-checks and merges, and the owner re-uploads. This takes about
  1.5 to 2 hours, well before 06:59Z;
- this approves that PR on the same terms as M10's;
- production code, the live service, and the RAGAS and B05 decisions stay untouched.

Not selected: "Submit as is".

## Question 2: PROCESS_LOG word count

The question said:
- PROCESS_LOG.md counts 309 words by a plain `wc -w`, because the headings count;
- the packager counts 292 words under the headings;
- the coordinator offered a trimmed version: 295 by `wc -w`, 278 under the headings,
  with the same facts.

Selected: "Keep the current text". The option stated the risk: a grader counting the
raw file sees it as over the limit.

Not selected: "Use the trimmed text".

## Question 3: live check of the page's URL-summary example

The question said the page's example "Summarize this page: <URL>" has never been run
on the deployed build. It uses the Summary Agent with tavily_extract, and it passed
only in local runs.

Selected: "Check it once (Recommended)":
- one live turn on the URL, about USD 0.05, recorded;
- if it fails, the coordinator reports before the owner submits. A fix would need a
  production change, so the likely response is to disclose it.

Not selected: "Skip".

## Effect

- M10 works on a new branch from main `d3ffe93`. Docs and evaluation-only files only:
  - no production file, as set by ADR 0071 (and no `deploy.sh`);
  - no change to `PROCESS_LOG.md`.
- The RAGAS and B05 limits from earlier records stand.
- Order:
  1. the one live example turn, early, so a failure leaves time to decide;
  2. the docs fixes;
  3. the T-AUDIT-01 report committed unchanged, with this record and the audit-request
     record;
  4. a new final ZIP and its verify and reproduce;
  5. a new release manifest;
  6. the exact-head checks;
  7. the coordinator's quick check and merge;
  8. the owner's re-upload before 06:59Z.

## Why this record is outside the repository

The coordinator does not commit. M10 commits this record unchanged, with the audit
report.
