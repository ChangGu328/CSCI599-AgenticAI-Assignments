# M12 Pre-Upload Checks, 2026-12-10

Checks run before the upload, at the owner's request (plan P0 to P2), with no
cloud resource, database reset or paid model call.

## P0: the verified original upload set

- Folder `untitled folder` in the owner's Assignment 4 output folder (outside
  the repository), kept unchanged: all five SHA-256 sums of its
  SHA256SUMS.txt match; the archive of 2c081fdb extracts without error; its
  slides PDF, report PDF and PROCESS_LOG.md are byte-identical to the three
  loose files.
- MP4: H.264 video and AAC audio, 2 channels, 48 kHz, 548.91 s (9:09). The
  decoded audio has speech-level sound in 416 of 548 seconds (RMS above 300
  of 32767 in each second); the quiet seconds are the pauses between beats.

## P1: README per-field accuracy

- The six per-field match rates recounted from the shipped rows
  (`docs/evidence/m11-campaign-rows/p1..p3/FULL-T.rows.json`, 360 runs):
  decision 297, payable 297, exception codes 292, route 298, cited clauses
  298, ledger rows 297. They equal the report's secondary table (PDF page 8).
- The README's Limitations line said per-field accuracy was not computed; it
  now says what was not computed (citation precision and recall against gold,
  plan revisions, retrieval rounds and A2A turns per case) and gives the six
  counts.
- Checks after the edit: README ASCII; Capability-to-Code Map 18 rows pass;
  README topology section equals slide 15; deliverable check rc 0;
  `workflow.py check` 11 of 11; the 9 test modules that read README.md pass
  (436 tests, 1 skipped, plus 28 in the module run with its own loader).

## P2: video evidence

- `docs/video-timestamps.md` already states what the frames show: beat 6
  (4:15) the interrupt record and gate's inbox; beat 8 (5:55 to 6:58) the
  inbox before the decisions ("the packet pages were not kept as frames")
  and case 1 after the approval; beat 10 (7:43 to 8:45) case 3 recalls case
  1's trusted fact and "the plan does not need it" (storyboard).
- Saved material of run m10-g82-01: only one end-of-beat PNG per beat; no
  footage of the approval click or of the packet page. Nothing to replace
  with; the approved MP4, slides and timestamps stay unchanged.
