# The Owner Chooses TTS Narration With Captions

- Captured at (UTC): 2026-12-07T12:53:00Z
- Source: project owner, a short message in Chinese in the app's side chat of
  this M10 session, relayed to this session by that side chat.
- Capture mode: faithful English translation, as relayed.
- Capture note: the relay named about 13:00Z, but the message reached this
  session at about 12:53Z, so it was written before then.
- Milestone: M10 (checks T-GATE-83, T-GATE-84 and the video checks).
- Authority: explicit owner decision. The reading below is the agent's
  interpretation.
- Working branch: `a4/m10-release-candidate`.

## Translated request

1. "Use C: TTS voice-over plus captions." (choosing among the agent's options
   for the video's narration; it replaces the owner's read-aloud narration
   chosen at about 12:50Z; the silent caption of the five feature names over
   beat 1's opening hold still stands)

## Agent interpretation

The video's narration is text-to-speech audio generated from narration draft
v2 (kept outside the repository), with on-screen captions, instead of the
owner's recorded voice. This changes ADR 0152 item 8 and the storyboard's
sentence that the owner records and narrates; a decision record states the
change. T-GATE-83 takes each segment's narration seconds from the measured
length of its generated audio file, kept with the file's SHA-256, never from a
word rate. The same audio files must be the ones used in the final video, or
the timing no longer holds. The README and the process log state that the
voice is AI-generated. The choice of TTS tool is open.
