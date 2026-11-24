# Submission Checklist

Status: written 2026-11-19 in M0, before anything is built. Section 1 holds
the answers recorded so far: rows 1.1, 1.3 and 1.4 are answered, and row 1.2
is open.
Nothing in Sections 2 to 8 is done. The list follows decision record 0016
(what the submission archive contains), which the owner adopted (decision
record 0018). The due time is 2026-12-10 23:59 PT (decision record 0019): the
upload is planned by 2026-12-09 23:59 PT.

Each item names the rows of `REQUIREMENTS.md` it serves. The checks that prove
an item are the rows of `TEST_PLAN.md` that cite those requirement rows;
`workflow.py trace` keeps the two files in step. This list adds nothing to the
test plan. It puts the last steps in the order in which they happen and marks
who does each one.

## 1. Facts the owner confirms first

| # | Fact | Why it is needed | Serves |
| --- | --- | --- | --- |
| 1.1 | Due date, time and time zone from the course calendar, the late rule, and any course document published after the handout | Given on 2026-11-20 (UTC): Dec 10, 2026 11:59 PM PT (decision record 0019); no late submission and no grace period (decision record 0023); no course document is newer than the handout (decision record 0024) | SUB-04 |
| 1.2 | What the upload page accepts: the number of files, the size limit, the accepted types, whether a comment field exists | Decides whether the video is a file or a link and whether the slides, the report and the process log can be attached next to the archive | SUB-03, VID-03 |
| 1.3 | The "Academic Integrity template" that the handout names for the process log | Found 2026-11-20 (UTC): the owner quoted the template of the earlier assignments, five numbered sections (template record `planning/evidence/m0-academic-integrity-template-20261120.json`, ADR 0021); its headings are the heading test of the log | LOG-05 |
| 1.4 | The submission is individual | A team changes who writes which log and what is shared (decision record 0013) | LOG-02, LOG-04 |

## 2. What is uploaded

File names are working names; they are fixed in M12 and hold no personal data.

| # | Deliverable | File | Form | Serves |
| --- | --- | --- | --- | --- |
| 2.1 | Source code with `README.md` and the Capability-to-Code Map | `assignment4-source.zip` | An archive built from one commit by the release script; never a link to the private repository | SRC-01 to SRC-06, SRC-08, SUB-03 |
| 2.2 | Demo video | `assignment4-demo.mp4` | An MP4 file of 5 to 10 minutes, uploaded as its own file. A hosted link is the fallback only if the page refuses the file; it must then play without an access request, and publishing it needs the owner's decision at that time | VID-03, VID-04, VID-05, VID-10 |
| 2.3 | Technical presentation | `assignment4-slides.pdf` | A PDF of the slides; the slide source is inside the archive | PRES-04 |
| 2.4 | Evaluation report | `assignment4-evaluation-report.pdf` | A PDF; the Markdown source and every result file it cites are inside the archive | REP-04 |
| 2.5 | Process log | `PROCESS_LOG.md` | At the root of the archive and, if the page allows it, attached as its own file, so that a grader who looks for it by name finds it without opening the archive | LOG-03, LOG-04, LOG-05 |

If the page takes one file only, the archive is that file and holds the
slides, the report and the process log; the video is then a second upload or,
if that is impossible, the accessible hosted link of row 2.2.

## 3. What the source archive holds

Decided in decision record 0016, which the owner adopted (decision record 0018).

Inside the archive:

- the application source and its tests;
- the evaluation harness, the task sets, the attack suite, and the result and
  trace files that the README, the report or the slides cite;
- the deployment configuration;
- `README.md` with setup, run, deployment, the topology justification and the
  map;
- the evaluation report as Markdown and PDF, and the slides as PDF with their
  source;
- `PROCESS_LOG.md`;
- the lock file;
- a manifest with a digest for every file.

Not inside the archive: `AGENTS.md`, the `planning/` directory,
`scripts/workflow.py` with its tests, and the `spikes/` directory (ADR 0034).
No deliverable refers to a path under `planning/` or `spikes/`, or to
`AGENTS.md`.

Never inside the archive or any other upload: an environment file, a key, a
token, a password, a sign-in file, a URL with embedded credentials, a virtual
environment, a dependency directory, a cache, raw model output that was not
redacted, personal data, the instructor's files.

## 4. Before the archive is built

In this order. Each line is the exit of a milestone; the acceptance report of
that milestone is the proof.

1. The release candidate is cut and identified by its commit and its image
   digests (M10).
2. The three sealed passes, the baseline, the ablations and attack round 2
   have run on it; every fix after that has its decision record and its
   rerun; the build and the claim list are frozen (M11).
3. Every claimed feature has passed its exit checks. A feature that has not is
   removed from the claim list by a decision record and from every surface:
   the map, the video, the slides and the report (FEAT rows, VID-07). Its
   register rows become `not selected` by that record, and the checks that
   cite only them are retired, not deleted (`TEST_PLAN.md`, rule 6).
4. The owner has recorded the video on the frozen build (VID rows), reviewed
   the slides and the reports, and written or approved the process log
   (LOG rows).

## 5. Gates on each deliverable

The pass conditions are in `TEST_PLAN.md`; this is the reading order for the
last day. Where a gate below states a number, it is the test plan's number;
where the two ever differ, the test plan governs.

| # | Deliverable | Gate | Serves |
| --- | --- | --- | --- |
| 5.1 | README map | The map verifier runs after the last commit: every listed file exists in the archive, every line range is inside its file, and the named class or function is defined inside the range | SRC-08 to SRC-20 |
| 5.2 | README | Setup, run and deployment sections that name the configuration files; the topology justification equals the one on the topology slide; a fresh-copy walkthrough from the archive, once without credentials and once with test credentials | SRC-03 to SRC-06, DEP rows |
| 5.3 | Video | One MP4; the duration is between 5 and 10 minutes; the timestamp table is confirmed from frames by a reviewer who has only the handout and the file; every claimed feature triggers and is named in the handout's words; a guardrail engages; the picture is legible; sound or captions are present | VID-01 to VID-13 |
| 5.4 | Slides | At least 12 content slides, a content slide being one titled with one of the five mandatory topics in the handout's wording (title, agenda and closing slides do not count; the handout's cap starts below 10); an explicit slide on what does not work; the register scan; a cold reader rebuilds the architecture | PRES-01 to PRES-15 |
| 5.5 | Report | Every number has a sample size and a date; every attack case run in rounds 1 and 2, at least six over at least five injection locations (the handout's cap starts below three), each with its prompt, where it was injected, the actual trace, the outcome and what was done about it; failure modes; tokens per session and deployment cost per week; methodology and interpretation; the numbers equal those in the slides and the README | REP-01 to REP-09, ADV rows |
| 5.6 | Process log | The file name; the five numbered headings of the template record, once each and in order (ADR 0021); a development narrative of at least 200 words in a file of 200 to 300 words, by both counting rules; a quoted prompt in the narrative; each attribution entry in the template's form, `<path> <long dash> <what was generated> by <model and version>, <what changed>`, one entry per top-level code directory that holds model-written code (ADR 0027); two or three sentences on what was learned; every attribution line of the source appears in it; only tools that were used are named; the owner wrote or approved it | LOG-02 to LOG-10, INT rows |
| 5.7 | Everything | The review from the grader's seat finds no requirement without passing evidence or a recorded decision | GRD rows |

## 6. Building the archive

1. The release script builds the archive from the release commit, the last
   commit of M12, which differs from the freeze commit of M11 only in
   README.md, PROCESS_LOG.md, docs/ and the paths the archive excludes (plan
   Section 11.5). It fails when a path named in the README, the report or the
   map is missing from the archive, and when the archive holds a path that
   Section 3 excludes.
2. The archive is extracted into an empty directory. The offline checks pass
   there. The fresh-copy walkthrough of row 5.2 runs from there.
3. The pinned secret scanner finds nothing in the extracted archive and
   nothing in the Assignment 4 history.
4. A scan for personal data finds no account name, email address, university
   identifier or user-specific path.
5. The similarity comparison of the extracted archive with the three earlier
   submissions is stored (decision record 0002).
6. The manifest and the digest of the archive are recorded in the ledger.

## 7. Upload, by the owner, one day before the due time (by 2026-12-09 23:59 PT)

1. Upload each item of Section 2.
2. The comment field stays empty unless a grader credential is needed; none is
   planned. A credential never goes anywhere else.
3. Submit, and keep the confirmation: the time and the submission number.
4. Download every item again into an empty directory. Compare each digest with
   the recorded one. Open each item: the archive extracts, the video plays from
   start to end with sound, both PDF files open, the process log reads.
5. Record the result in the ledger, without personal data.

## 8. After the upload

- Nothing is uploaded again without the owner's decision. A later upload
  replaces the earlier one on the course site, so it gets the same checks.
- The graders do not reach a live endpoint (GRD-03). Whether the deployment
  keeps running after the upload is the owner's decision under the cost rule;
  the weekly cost is in the evaluation report.
- The evidence that the report cites stays in the repository. Logs of
  continuous integration expire and are not relied on.
