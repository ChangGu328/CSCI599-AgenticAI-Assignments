# Coordinator: K8, a SIGTERM During an Open Stream Must End With Error Then Done

- Captured at (UTC): 2026-10-28T01:43:05Z
- Source: one message from the coordinating Claude Code session, from its review of
  the M7 branch, received by this M6 session at about 01:42Z.
- Capture mode: the coordinator's English text, paraphrased below.
- Relevant milestone: M6, before the freeze. Requirements REL-01, REL-02, UI-05.
- Authority: coordinator decision under the owner's standing delegation.

## The defect (K8)

A SIGTERM while a chat stream is open drops the stream with no `error` and no `done`
frame: in the container, a turn streaming when uvicorn shuts down just ends. That
breaks the contract that every failure becomes `error` then `done`, never a dropped
stream, and it happens on Cloud Run scale-in and revision rollouts.

## What to do before the freeze

- On lifespan shutdown, or on uvicorn's graceful-exit signal, every open chat stream
  cancels its turn under the existing shielded cancel bound, then sends an `error`
  frame (for example code `server_shutting_down` with a plain message such as "The
  server is restarting; please ask again") followed by `done`, all inside uvicorn's
  graceful-shutdown timeout, which a2-m7 sets below Cloud Run's 10 s grace.
- Tests: natively, a live server sent SIGTERM mid-stream, and the client receives
  `error` then `done`; and the case in the fault matrix's shutdown phase.
- Send the coordinator the error code and message: a2-m6-ui renders them, and
  a2-m7's stream-at-SIGTERM scenario asserts them after the M6 merge.

## Also noted

The same review's K12 (`mkdtemp` outside the try in `src/rag/store.py`) is this
session's P7/R10, already fixed (mkdtemp is inside the try since ADR 0040).
