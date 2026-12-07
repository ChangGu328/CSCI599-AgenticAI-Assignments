# ADR 0173: The Video Narration Is Text-to-Speech Audio With Captions

- Captured at (UTC): 2026-12-07T13:01:00Z
- Status: accepted; the owner chose text-to-speech narration with captions
  and the tool (prompt records 2026-12-07T125300Z and
  2026-12-07T125600Z); the agent chose the rate and the silence rule under
  the owner's pre-approval of 2026-12-06 (prompt record 2026-12-06T075639Z).
- Milestone: M10 (check T-GATE-83; the video checks of M12 rely on it).
- Source: the owner's choices of 2026-12-07 in this M10 session and its side
  chat; supersedes ADR 0152 item 8 for the narration.

## Context

ADR 0152 item 8 had the owner read the agent's narration draft aloud, and
T-GATE-83 took each segment's narration seconds from that timed reading. The
owner chose a text-to-speech (TTS) voice-over with on-screen captions instead,
and the macOS built-in `say` command with its Samantha voice. The handout asks
for a 5 to 10 minute MP4 that shows the system running; it does not require
the student's own voice, and the process log must name the AI tools used. The
five claimed feature names appear as a silent caption over beat 1's opening
hold (prompt record 2026-12-07T124900Z).

Narration draft v2 (kept outside the repository, as ADR 0152 item 8 keeps the
drafts) was written for about 130 words per minute and checked against the
nineteen passing runs of the fifth T-GATE-82 attempt. Each storyboard segment
has a budget (526 s in all) of narration plus planned silent on-screen action.
At its default rate the voice speaks about 168 words per minute, and the first
audio set made a 341 s video, which fails T-GATE-83's 480 to 570 s window,
because each segment lasts the longer of its beat less its model-wait cuts and
its narration, and the driver's beats are short. Rates of 100 and below all
give the same length, about 131 words per minute, so the voice cannot be
slowed further.

## Decision

1. The narration audio is made by a script kept with the drafts:
   `say -v Samantha -r 100`, one audio file per segment from the quoted
   narration of draft v2. Two identifiers are spoken as words ("desk R W",
   "gate R W" for desk_rw and gate_rw); the captions keep the written text.
2. Each file is the narration followed by silence for the on-screen action:
   enough to reach the segment's storyboard budget, and never less than the
   segment's planned silent action. The video is cut to these files, so their
   lengths are the video's segment lengths.
3. T-GATE-83 takes each segment's narration seconds from the measured length
   of its audio file (`afinfo`), never from a word rate. The timing file
   (schema a4-narration-timing/1) keeps each file's SHA-256, the narration
   file's SHA-256, the tool, the rate and the silence rule, and the timed
   summary keeps the timing file's SHA-256. evals/release/demo_driver.py names
   both sources of the measured narration in its documentation and in the
   criterion's wording; its logic is unchanged.
4. The final video uses exactly these audio files. If the narration text, the
   voice or the rate changes, the files are made again and T-GATE-83 runs
   again on them.
5. The README and the process log state that the video's voice is
   AI-generated (macOS `say`), and the video says so in a caption. The ledger
   records the tool now, so the process log's tool list includes it (plan
   Section 13, PROCESS_LOG.md row).
6. docs/storyboard.md says that the owner records the video and the narration
   is TTS audio with captions.

## Alternatives

- The owner's read-aloud: superseded by the owner's choice.
- The default rate: 341 s, outside the window.
- A cloud TTS service: network calls, a cost line and service terms; the
  built-in voice needs none of them.
- Lengthening the narration text: more words to check against the runs, and
  the segments would still need silence for the on-screen action.

## Consequences

- Grading risk: medium. The test-plan row of T-GATE-83 still names the
  owner's timed reading; this record states the change and why the audio
  length is the stronger measure of the final video's length. The AI-generated
  voice is disclosed in the video, the README and the process log. About 25 to
  35 percent of each segment is silence over on-screen action, which the
  recording must fill with the action it describes.
- Technical risk: low. The audio lengths are measured, not estimated, and the
  timed summary passes 3 of 3 runs at 548.9 s. If the files are regenerated,
  their digests change and T-GATE-83 must run again.
