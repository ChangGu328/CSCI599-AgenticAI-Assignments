# The Owner Chooses macOS say With the Samantha Voice

- Captured at (UTC): 2026-12-07T12:56:00Z
- Source: project owner, a short message in English in this M10 session.
- Capture mode: verbatim.
- Milestone: M10 (check T-GATE-83).
- Authority: explicit owner decision. The reading below is the agent's
  interpretation.
- Working branch: `a4/m10-release-candidate`.

## Translated request

1. "Use say/Samantha" (answering the agent's question which text-to-speech
   tool makes the narration audio: the agent recommended the macOS built-in
   `say` command with its Samantha voice: local, no download, no third-party
   terms)

## Agent interpretation

The narration audio of the video is made with macOS `say -v Samantha`, one
audio file per storyboard segment, from narration draft v2. Each segment's
narration seconds for T-GATE-83 are the measured length of its audio file,
kept with the file's SHA-256. The same files are used in the final video.
