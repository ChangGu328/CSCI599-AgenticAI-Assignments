# M12 Upload Check, 2026-12-10

The owner submitted the five files of the verified folder m12-submit-v2 to the
course system under new names and asked the agent to check the submission.
The owner signed in; the agent read the submission history page in the app's
browser and asked the server for each submitted file's headers (HEAD requests,
no file saved). No submission number, account detail or address is recorded
here.

## What the history shows

- Assignment selected: the course's capstone entry (the handout's Assignment
  4, "Final Capstone").
- Three submissions on 2026-12-10, in the course system's local time 8:14 AM,
  8:32 AM and 8:45 AM. The files of the first two are shown as deleted; the
  latest (8:45 AM Pacific, 16:45 UTC, before the 07:59 UTC deadline of
  2026-12-11) holds five files.

## Latest submission against m12-submit-v2

| Submitted name | Bytes on the server | Verified file | Bytes | Match |
| --- | --- | --- | --- | --- |
| sourcecode.zip | 12547713 | countersign-a4-source-f1445627.zip | 12547713 | yes |
| demo.mp4 | 117745592 | countersign-demo-rc4-m10-g82-01.mp4 | 117745592 | yes |
| slides.pdf | 728485 | slides.pdf | 728485 | yes |
| evaluation-report.pdf | 1830362 | evaluation-report.pdf | 1830362 | yes |
| PROCESS_LOG.md | 1904 | PROCESS_LOG.md | 1904 | yes |

- The archive size is that of the f1445627 archive, not the earlier 2c081fdb
  archive (12547590 bytes); the log size is that of the owner's 304-word log
  (the earlier log has 1804 bytes).
- Content types: video/mp4, application/pdf (two), application/zip; the
  Markdown file is served as an unknown type, as the course system does for
  .md files.

## Open points

- SHA-256 digests of the submitted files were not computed; the byte counts
  match exactly.
- The README and `docs/video-timestamps.md` name the video
  `countersign-demo-rc4-m10-g82-01.mp4`; it was submitted as `demo.mp4`. The
  SHA-256 in `docs/video-timestamps.md` still identifies it.
