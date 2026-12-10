# ADR 0214: The Demo Video Is Assembled From Frames of a Deployed Run

- Captured at (UTC): 2026-12-10T02:34:05Z
- Status: proposed. The agent built both paths under the owner's permission
  to automate the recording (prompt record 2026-12-10T015700Z); the owner
  chooses which MP4 is uploaded.
- Milestone: M12 (checks T-VID-01 to T-VID-16, T-FEAT-03, T-MEM-15,
  T-DEP-12, T-GATE-86).
- Source: the owner's prompt records 2026-12-10T015200Z and
  2026-12-10T015700Z; ADR 0173 (text-to-speech narration, measured audio
  lengths 548.91 s); the M10 storyboard runs of T-GATE-82 on release
  candidate 4.

## Context

The owner allowed the agent to automate the recording. The deployed sign-in
needs the clerk's and controller's passwords, which the agent does not enter
or handle (assignment AGENTS.md, owner-only actions). No ffmpeg is installed;
macOS AVFoundation is. The narration audio of ADR 0173 exists, 11 files,
548.91 s. Twenty headless storyboard runs on release candidate 4 (2026-12-07)
kept end-of-beat full-page screenshots and per-beat run logs; run
m10-g82-01 passed all eleven beats and is the run the narration took its
facts from. A pre-flight on 2026-12-10 (read-only cloud calls) found the
three services serving the rc-4 image digests and the reset job present.

## Decision

1. Tools under `planning/tools/video/` (outside the archive): an AVFoundation
   renderer (`assemble.swift`) and its front end (`assemble.py`) that build a
   1920x1080, 30 fps H.264 and AAC MP4 from the narration audio and frames,
   with the beat label, feature caption, narration captions, build and run
   label, the AI-voice note and labelled cuts drawn into each frame; a frame
   capturer (`record_live.py`) that wraps the demo driver's `run` command
   without changing `evals/` or `deploy/`; and the owner's live runner
   (`record-live.sh`), which asks for the four sign-in values without echo,
   resets the demo world once, runs the driver once while capturing frames
   and builds the MP4.
2. A fallback MP4 is built now from run m10-g82-01's end-of-beat screenshots:
   548.912 s, H.264 High 1920x1080 30 fps and AAC 48 kHz, SHA-256 0f3dbf04.
   `docs/video-timestamps.md` is its measured table and names the pages the
   narration describes that it does not show as frames (beat 8's packet page,
   beat 10's memory view, beat 7's case 2 trace).
3. Recommended (agent proposal): the owner runs `record-live.sh` once; its
   MP4 shows every page the storyboard names. If it passes, its table
   replaces `docs/video-timestamps.md`; the beat times stay the same, because
   each segment's length is its audio's length. If it fails or is not run,
   the fallback is uploaded.

## Alternatives

- Agent enters the deployed passwords: refused; owner-only.
- Upload the fallback without a live attempt: fewer moving parts, but a
  grader sees ten still pages and narration about three pages not shown.
- Record the screen by hand: the owner is not present for the unattended
  run.

## Consequences

- Grading risk: medium for the fallback (still frames; T-GATE-86 names the
  owner as the recorder, and the owner delegated it; three described pages
  not shown), low for a passing live recording.
- Technical risk: the live path was tested offline only (capturer against
  local pages, assembler on synthetic frames). It resets the demo database,
  redeploys the three services in beat 9 and makes metered model calls for
  three cases (the M11 campaign measured a mean model cost of 0.00357 USD per
  session; the vendor agents add their own calls). Beats of 1 to 5 s may get
  only 1 to 3 frames.
