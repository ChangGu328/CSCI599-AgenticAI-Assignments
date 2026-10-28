# ADR 0085: A Live Mode for the Held-Out Runner, and the Live Spoof Probe

- Captured at (UTC): 2026-10-28T09:38:13.127074+00:00
- Status: agent design within the M8 scope of the coordinator's resume brief. Decision
  3's probe revision is a proposal: it needs the owner's approval before it runs.
- Relevant milestone: M8. Checks T-LIVE-03 (live) and the ADR 0045 live probe.
- Sources: [resume brief](../prompts/2026-10-28T091407Z-m8-resume-brief.md); ADR 0045
  (client hop), ADR 0090 (B11, and "not done here, for M8"), ADR 0091 (the meter assumes
  one instance; the live mode is M8's).

## Decision 1: `src/eval/heldout.py --live URL`

- Sealed suite B has suite A's schema, so it runs through the M6 runner with its frozen
  judge, not through `verify_live.py --heldout`. The new mode reuses everything of
  `--online` (case order and sessions, health reads around each turn, budget checks,
  judge, partial log, final report, signal handling) and changes only the target: no app
  is started; an `httpx` client with the deployed URL as its base takes every request.
- The URL must be `https` with no path, query, fragment, or credentials; plain `http`
  is accepted only for a loopback test server.
- The env file needs only the judge's key: the service holds its own in Secret Manager.
- Before the first case the run waits for the service's warm-up, as `--online` does,
  which also covers a cold start.
- A live turn's cost is always its `llm_call` sum (`cost_usd_source: "llm_calls"`).
  The /health spend meter counts one instance, and several instances and other visitors
  share a deployed service (ADR 0091). The meter's change is still recorded.
- The report's header names the check ("live run on the deployed service (M8)"), the
  target URL, and the cost basis.

This changes the evaluator file, so its SHA-256 changes; M8's refreeze (ADR 0090) records
the new value before suite B is handed over.

## Decision 2: `verify_live.py --checks spoof`

ADR 0045 asks for a live probe showing that the per-client limit follows the real
address whatever `X-Forwarded-For` a client sends; ADR 0090 adds the case of two field
lines (B11). The probe:

1. reads the limit from `/health` and runs only when it is between 1 and 5 turns per
   hour (a probe revision, decision 3); otherwise it is `not_run`;
2. sends that many cheap turns ("Hi!"), each with a spoofed header (one spoofed hop, two
   hops on one line, two field lines), which must be answered;
3. then sends each spoofed shape again; every one must be refused with HTTP 429
   `rate_limited`. A limiter that took a spoofed hop as the client would answer instead.

The spoofed values are RFC 5737 documentation addresses, and the report keeps only the
shape labels and the HTTP results, never an address. Offline, the probe passes behind a
labeled double of Google's front end (it appends the real address) and fails without
it, where the rightmost hop is the client's own value.

## Decision 3 (proposal): a probe revision

At the approved 120 turns per hour, the probe would need 121 paid turns, so it needs a
short-lived probe revision: `RATE_LIMIT_TURNS_PER_HOUR=2 ./deploy.sh --redeploy --yes`,
the probe (two greeting turns, about USD 0.02), then `./deploy.sh --redeploy --yes`
again to restore the approved value. Two extra revisions of the same digest. The limiter
is per instance and in memory, so the second redeploy also clears the probe's count.
This is a cloud action outside the approved batches and waits for the owner.

## Alternatives considered

- Running suite B through `verify_live.py --heldout`: rejected; it would not apply the
  suite's own criteria with the frozen judge.
- A new live runner beside `heldout.py`: rejected; it would duplicate the case, session,
  budget, and judge logic that the M6 reviews checked.
- A probe at the approved limit with 121 turns: rejected for cost and for blocking the
  owner's address for an hour.

## Consequences

- Suite B can run once against the deployed URL with the frozen judge and the approved
  cap.
- The probe needs the owner's approval for two extra revisions; without it, the ADR 0045
  live check stays open and is reported as such.
