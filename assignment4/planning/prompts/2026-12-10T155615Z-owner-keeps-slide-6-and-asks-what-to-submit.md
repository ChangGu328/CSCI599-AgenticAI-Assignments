# The Owner Keeps Slide 6 Unchanged and Asks What to Submit

- Captured at (UTC): 2026-12-10T15:56:15Z
- Arrival: the message arrived shortly before the capture; it answers the
  agent's question whether to add a "no code reused" line to slide 6.
- Source: the owner, in this M12 session, directly.
- Capture mode: faithful English translation of a short Chinese message.
- Milestone: M12 (submission); checks T-OBJ-04, T-SUB-01.
- Authority: the owner's own words in the M12 session.
- Working branch: `a4/m12-early-start`.

## Translated request

The owner first asked: "Why do the slides have a relationship with
Assignment 3? This assignment does not allow using Assignment 3's code."
After the agent's answer (slide 6 compares design lessons, which the handout
allows; no code carried over) and its offer to add a "no code reused" line to
slide 6, the owner answered:

"Leave it as it is, no changes. Check what I should submit when I submit."

## Agent interpretation

- Rejected option, kept on record: a line on slide 6 stating that no code of
  an earlier assignment was reused. The slides, the approved PDF (SHA-256
  a1f2298d) and the release archive stay unchanged.
- The agent re-checked before answering: Git copy and rename detection over
  the whole Assignment 4 history (rename limit 10000) lists 0 files from
  assignment1/, assignment2/ or assignment3/, and rule `independence` of
  `workflow.py check` passes.
- The agent lists the handout's five deliverables against the upload folder
  and verifies the folder: the archive extracts without error and holds the
  README with the map, the process log and both PDFs; the video is 548.9 s at
  1920x1080; every file matches its recorded SHA-256.
