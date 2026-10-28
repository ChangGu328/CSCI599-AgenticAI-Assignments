# ADR 0047: The K8 Cancel Bound Is a Setting and Fits a 4 s Graceful Timeout

- Captured at (UTC): 2026-10-28T02:15:00Z
- Status: The coordinator's request of 2026-10-28T02:02:04Z, under the owner's
  standing delegation; amends ADR 0046 (linked evidence, not edited).
- Relevant milestone: M6; M7 sets the container's graceful timeout.
- Source: [coordinator note](../prompts/2026-10-28T020700Z-m6-k8-timing-check.md).
- Snapshot: `adr-0047-snapshot-20261028.md`.

## Context

ADR 0046 assumed an 8 s `--timeout-graceful-shutdown`; a2-m7's image runs uvicorn
with 4 s, and a2-m7 will choose a value that fits Cloud Run's 10 s between SIGTERM
and SIGKILL.

## Decision

- `SHUTDOWN_CANCEL_SECONDS` is a setting (default 3, at most 8), documented in
  `src/config.py`, `.env.example`, and `docs/sections/api-and-frontend.md`: keep it at
  least 0.5 s below uvicorn's graceful timeout.
- After a shutdown stream has waited its bound and sent `error` then `done`, its
  cleanup does not wait again for the turn (the general 5 s cancel wait no longer
  follows it). This is a defensive bound: with the test doubles the old second wait
  ended at once (the cancelled turn finished), so no failing test shows it.

## Check

`tests/app/test_m6_sigterm_stream.py::test_a_turn_that_does_not_stop_still_gets_its_frames_in_a_4_s_graceful_timeout`
runs a real server process with a 4 s graceful timeout and a model call that ignores
cancellation for 6 s, sends SIGTERM mid-stream, and checks that the client receives
`error` (`server_shutting_down`) then `done` and a cleanly ended response, between
2.8 s and 3.8 s after the signal (the whole 3 s bound was waited). It passes on this
head and also at 67446e7: the 3 s bound plus the frames already fit 4 s there.
