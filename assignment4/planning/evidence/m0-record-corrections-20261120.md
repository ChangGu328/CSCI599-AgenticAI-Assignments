# Corrections to Earlier M0 Records

- Recorded at (UTC): 2026-11-20T09:27:16Z
- Written in the fix round of pull request 68, after its pre-merge review
  (`planning/evidence/m0-pr68-review-and-ci-20261120.json`).

The records named below are immutable. This file states what each of them got
wrong and where the correction lives. Nothing here changes a decision.

1. Storyboard acceptance, prompt record
   `planning/prompts/2026-11-20T010929Z-owner-accepts-storyboard-version-2.md`.
   Under "Explicit in the owner's reply" it lists the record path and its
   SHA-256. The owner's reply was only the button label "Accept version 2"; the
   path and the digest came from the agent's closing message of the previous
   turn, which named the record and its digest. Correct reading: the owner
   accepted storyboard version 2 as that message presented it; identifying the
   record by its path and digest is the agent's.
2. First M0 acceptance, `planning/evidence/m0-acceptance-report-20261120.json` with milestone
   event `20261120T011056420945Z-milestone-bd5f1d3b46`. Check T-GATE-01 was
   recorded as passed, but its pass condition needs the owner's late rule, which
   the owner had not given; the script
   (`planning/evidence/m0-acceptance-checks-20261120c.py.txt`) treated the due time as hard on
   the agent's own assumption. Corrected by: M0 reopened (event
   `20261120T062031305194Z-milestone-ae1ef5819a`), the owner's late rule
   (ADR 0023), the statement that no course document is newer than the handout
   (ADR 0024), and the second acceptance report.
3. The same report recorded check T-OBJ-01 as passed on a review whose own notes
   found values shared with Assignment 3 without a named lesson and an axes
   table with many cells not recorded. Corrected by: the axes addendum
   (`planning/evidence/m0-design-gate-axes-addendum-20261120.md`), the failed independent
   review of its first draft (`planning/evidence/m0-design-gate-review-20261120b.json`) and
   the passing review of the revised content
   (`planning/evidence/m0-design-gate-review-20261120c.json`).
4. `planning/MILESTONES.md` described the package review "with its findings and
   their resolution", but the items it carried to the completion of M0 had no
   disposition. Corrected by `planning/evidence/m0-package-review-dispositions-20261120.json`.
5. `planning/MILESTONES.md` presented two readings of ADR 0020 as the owner's
   choice: M1 and M2 in parallel, and the margins in calendar days. Corrected by
   the document text and by the owner's confirmation (ADR 0028).
6. The delivery record `planning/evidence/m0-delivery-20261120.json` called the 247 findings of
   the Assignment 1 history scan the known false positives that decision record
   0009 names. 246 of them are in the reviewed baseline of Assignment 2; one,
   added to main on 2026-11-16 by an Assignment 3 test, is not, and was judged a
   false positive on 2026-11-20 (`planning/evidence/m0-a1-scan-baseline-comparison-20261120.json`,
   ADR 0022).
7. The design-gate record `planning/evidence/m0-design-gate-20261119.json` says that personal
   names of authors are left out, yet two authors' names remain in citations
   (JSON lines 79 and 962). They stay as citations of the works (ADR 0029).
8. The first addendum to the design-gate record
   (`planning/evidence/m0-design-gate-addendum-20261120.md`) credits the A2A
   purchasing-concierge codelab with write-before-send with message-id
   deduplication: the record states the write in the same transaction as the
   intent to send and a recovery without a second send, but no deduplication.
   Its expense-sample cell credits differences that the record states for the
   design, not for that sample. Both are noted in Section 7 of the axes addendum
   and by review 20261120c.
9. The AI-tool inventory `planning/evidence/m0-ai-tool-inventory-20261119.json` dates the first
   use of Fable 5.2 too late and omits the unnamed model that writes the fetch
   tool's page digests. Corrected by
   `planning/evidence/m0-ai-tool-inventory-addendum-20261120.json`.
10. The template record `planning/evidence/m0-academic-integrity-template-20261120.json` gives
    a digest that no file in the repository reproduces. Supplemented by
    `planning/evidence/m0-academic-integrity-template-source-20261120.json`, which identifies
    the instructor file and rebuilds the digest from it.
11. ADR 0023 was first pinned without its Technical risk line (event
    `20261120T063435529727Z-decision-315a5c504d`). The pin was withdrawn
    (`20261120T081121586601Z-withdrawal-3b817ceed3`) and the corrected record
    pinned again (`20261120T081134957660Z-decision-b0c33088ac`); the decision is
    unchanged (ADR 0025).
12. ADR 0022 says that the merge commit of pull request 67 and its time are
    recorded in the evidence of the next work unit. They were recorded earlier,
    in `planning/evidence/m0-pr67-review-and-merge-20261120.json`, in the same work unit.
13. The axes addendum is recorded byte-identical to the content that review
    20261120c judged, so its header lines still call it an unreviewed draft,
    which was true when the review read it. The review record states that it
    passed.
