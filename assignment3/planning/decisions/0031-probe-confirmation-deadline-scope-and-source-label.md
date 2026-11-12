# ADR 0031: Probe Confirmation, Total Deadline Scope, and the Combined Source Label

- Captured at (UTC): 2026-11-12T04:17:26Z
- Revised at (UTC): 2026-11-12T04:49:55Z, before any commit, after three
  reviewers examined the working tree. The revision changed the probe numbers
  (the timeout case was 43 s, above the 35 s bound), made the deadline a hard
  bound with a watchdog, stopped a deadline-cut failover attempt from
  reporting local unavailable, widened one documented private-text case, and
  added section 4.
- Status: agent decision awaiting owner review. Nothing below was confirmed by
  the owner. The decisions are built on branch `a3/m2-router-fixes` and
  covered by offline tests against fakes only. Nothing here marks M2 complete,
  and nothing here claims T-ROUTE-10, T-ROUTE-19, T-ROUTE-23 or T-PRO-12 as
  met.
- Relevant milestone: M2; affects M1 (T-ROUTE-19, T-ROUTE-23), M6, M7, M8.
- Source: the class C rows of
  [ADR 0023](0023-router-plan-rows-and-open-deviations.md) (rows 9 and 19) and
  the measured defects in `planning/evidence/m1-local-live-checks-20261112.json`
  (groups `stack`, `ollama`, `cron`) and
  `planning/evidence/m1-m3-exit-check-reconciliation-20261112.json`. The author
  of this file wrote no prompt record and no ledger event; the coordinator of
  the work unit owns both.
- Decision ID: D31. Refines D21 (ADR 0021); touches D5 of ADR 0023.

## Context

Three facts from the live checks of 2026-11-12 needed a choice that the plan
does not make.

1. Probe flap. While Ollama loaded the model for a cold first turn (model call
   38 s), one `/api/tags` probe failed. The router reported local unavailable at
   00:15:08Z and available again at 00:15:38Z. For about 30 s a simple or
   privacy-marked turn would have gone to the cloud although the local model
   was only loading. No turn hit that window. Not measured: whether the failed
   probe was a timeout or a refusal, and how long Ollama stays unresponsive
   during a load.
2. No total deadline. T-REL-07 asks for a router total deadline per call chain
   of at most 100 s. The built timeouts were per step (connect 4 s, cloud first
   byte 60 s, local request 120 s, stream idle 600 s), so a slow local attempt
   followed by a cloud attempt could pass the 120 s limit of the web UI.
3. Source label. 9 of 9 cron requests reached the router with a `session_id`
   header of `local-` plus 64 hexadecimal characters, the same prefix that
   command-line turns use, and all 9 were logged with source `cli`. No header,
   model field or payload marker that separates the two was captured.

## Decision

### 1. A failed probe must be confirmed before local is reported unavailable

- `A3_PROBE_FAILURE_THRESHOLD` (default 2, range 1 to 10): the number of
  consecutive failed probes after which local is reported unavailable.
- `A3_PROBE_RETRY_SECONDS` (default 0.5): the pause before the next probe
  while a failure waits for confirmation. Otherwise the pause is the probe
  interval (30 s, unchanged, as T-ROUTE-09 words it).
- `A3_PROBE_TIMEOUT_SECONDS` (default 2, was 5; still at most 5): one limit
  for the whole probe. Before, it was applied to each socket operation, so a
  failing probe through a SOCKS5 proxy could take a multiple of it (a reviewer
  measured 1.31 s with a 0.5 s setting). A watchdog now closes the probe
  connection when the limit passes.
- One successful probe reports local available at once and clears the count.
- A failed local model call still reports local unavailable at once
  (T-ROUTE-09, unchanged), with the one exception of section 2.
- The threshold lives in the prober. `RouterState.record_probe` counts an
  unconfirmed failure in `probe_failed` and leaves availability unchanged.

Worst-case time from a stop to the report, with interval I = 30 s, threshold
N = 2, retry R = 0.5 s and D the time one failing probe takes (at most the
probe timeout of 2 s):

    I + (N - 1) * R + N * D

| Case | D | Worst case | Before this branch (N = 1, timeout 5 s) |
| --- | --- | --- | --- |
| Probes fail fast (connection refused; Ollama quit) | about 0 s | 30.5 s | 30 s |
| Probes run into the probe timeout (host silent) | 2 s | 34.5 s | 35 s, or more through a proxy |

Both cases are inside the 35 s bound of T-ROUTE-19, the second with 0.5 s to
spare. Worst-case time from a start to the report is unchanged: I plus the
time of one successful probe.

Why these numbers. With the interval fixed at 30 s the bound leaves 5 s for
everything that follows the first failed probe: 2 * D + R must be at most 5.
The first draft of this decision (timeout 5 s, retry 3 s) gave 43 s for a
silent host and was rejected in review.

The numbers are proved with a fake clock in
`tests/router/test_units.py::ProbeConfirmationTest`. The test builds the prober
with `build_prober`, the function `python -m a3_router` itself calls, from the
default settings, and runs the real loop `HealthProber.run`; only the probe and
the pause are fakes. It sweeps the moment of the stop across a whole probe
cycle and asserts both worst cases at or under 35 s. That a failing probe ends
at the probe timeout is asserted against a slow SOCKS5 listener in
`tests/router/test_integration.py::HardDeadlineTest`, and the threshold of the
running process is asserted through a subprocess in `ProcessTest`.

What the confirmation covers, and what it does not:

- A probe that fails fast (refused, HTTP error, model missing from the list)
  is ignored when the next probe 0.5 s later succeeds.
- A probe that times out is ignored when Ollama answers the confirming probe,
  which starts 2.5 s after the first one started and waits up to 2 s.
- A stall longer than that (about 4.5 s) is still reported as unavailable, as
  it was before this branch with one 5 s probe. The length of the measured
  stall is unknown, so it is not known whether these numbers would have
  prevented the measured flap. A window longer than 5 s is not possible with a
  30 s interval and a 35 s bound.

Against T-ROUTE-19 (stop and start each reflected within 35 s): the 10 live
trials were run before this change and must be rerun. Nothing here claims
that check as met.

### 2. The total deadline bounds the time until a reply starts

- `A3_TOTAL_DEADLINE_SECONDS` (default 95; a value above 100 is rejected and
  replaced by the default). One deadline covers one proxied call: every
  attempt and the failover to the other backend.
- Every socket wait up to the accepted head of a reply (proxy handshake, TLS
  handshake, status line, headers, first stream event, or the whole body of a
  non-streamed reply) is cut to the time left, and a watchdog timer shuts the
  connection down when the deadline passes. The watchdog is what makes the
  bound hard: a socket timeout covers one read, and a reply head takes
  several. A reviewer measured 1.8 s against a 1.0 s deadline without it. A
  backend is not tried once the deadline has passed.
- When the time is used up the caller gets the synthetic assistant message
  with HTTP 200, as for any other total failure. The log gets the failed
  `model_call` line (`errorKind` `timeout`) and a `route_result` line with
  `errorKind` `deadline_exceeded`; the counter `deadline_exceeded_total` is
  raised.
- A local attempt that the deadline ended does not always report local
  unavailable. A failover attempt (the local model is tried after the cloud
  failed) only has the time the cloud attempt left over, 35 s with the
  defaults, less than the measured cold load. When the deadline ends such an
  attempt, local availability is left unchanged. Reporting it unavailable
  would send the next private or simple turn to the cloud for up to one probe
  interval, which is the effect section 1 exists to remove. A first attempt
  that the deadline ended (it had the whole deadline), and any local attempt
  that ended in its own timeout, a refused connection, a dropped connection or
  an error status, still report local unavailable at once.
- Scope limit: a streamed reply that has started is not cut at the deadline.
  It stays bounded by the idle timeout. A non-streamed reply is covered whole.
- Not covered by the watchdog: the name lookup and the TCP connect of a
  direct connection. The connect timeout (4 s) bounds the connect; nothing in
  the proxy bounds a name lookup.
- The first attempt may use the whole time left; no share is reserved for the
  failover. A first attempt that hangs for the full deadline therefore ends in
  the synthetic message, not in an answer from the other backend.
- The default is 95 and not 100 so that the reply, which is written after the
  deadline is noticed, still leaves the proxy inside 100 s.

### 3. A `local-` session is labelled `cli_or_cron`

- `SOURCE_SESSION_PREFIXES` maps `local-` to `cli_or_cron` (was `cli`). `api-`
  stays `api_server`, a helper call stays `auxiliary`, anything else stays
  `unknown`.
- No cron signal is invented. No `trigger` field is added to the log.
- T-ROUTE-23 (9 of 9 turns labelled `api_server`, `telegram`, `cron`) and the
  T-PRO-12 clause "the log source is `cron` with `trigger: run_now`" stay
  missed. Item D5 of ADR 0023 stays open.

Evidence still needed to separate the two, none of which exists yet:

- the full header set (names and non-secret values) of one cron request and of
  one command-line request captured at the proxy in the same run, to see
  whether any header other than `session_id` differs;
- the same capture for one Telegram turn, to learn its prefix;
- whether Hermes can be configured, or the plugin can be made, to add a header
  or a payload marker that names the platform (`gateway.out` shows
  `platform=cron` inside Hermes, so the information exists there);
- for run-now: a signal on the wire that tells a triggered run from a scheduled
  one (the Hermes ledger shows `direct` against `builtin`, the request does
  not).

### 4. Recorded, not decided: helper calls have no 10 s limit

T-ROUTE-10 says helper (auxiliary) calls "never block when local is down, and
return within 10 s". What the proxy does today, unchanged by this branch:

- local reported unavailable: no local call is made; the cloud is asked at
  once;
- local not reachable: the cloud is asked after the connect timeout (4 s; each
  step of the SOCKS5 handshake has that long);
- local accepts the call and answers slowly (a cold load took 38 s to 48 s):
  the helper call waits for it, up to the total deadline of 95 s;
- the cloud itself is slow: up to its first-byte timeout of 60 s.

So the first half of the clause holds and "return within 10 s" does not hold
with the default settings. A reviewer measured 12.0 s with a local fake that
answers after 12 s. The test that carried the clause passed only because the
test harness sets 0.5 s waits; it has been renamed and now states what it
shows. No limit was added, because each way of adding one changes behaviour
the owner should choose:

- (a) a helper-call deadline under 10 s that ends in the synthetic
  "unavailable" message: no new path for private text to the cloud, but a
  cold local model then yields that message as a session title;
- (b) the same deadline with a share reserved for a cloud failover: the title
  is real, but a helper call on a private conversation reaches the cloud
  whenever the local model is slower than its share, a new case for the
  README list of T-ROUTE-06;
- (c) amend the T-ROUTE-10 clause to the bounds listed above.

Recommendation: (a) or (c) after the live helper-call check that ADR 0023
lists as owed, which will show what Hermes does with a late or synthetic
title. Grading risk of leaving it open: a plan clause is on record as not met,
and a title call can hold a local model slot for up to 95 s. Technical risk of
(a): a session title that reads as an error; of (b): more private text in the
cloud.

### 5. One documented private-text case was widened, the policy was not changed

The README list of T-ROUTE-06 named the case `private_turn_local_failed` as "a
local call failed before any byte of its reply reached the caller". Review
found a path that sentence did not describe: a private turn that began on the
local model moves to the cloud on a later call of the same turn when local has
meanwhile been reported unavailable (by failed probes, or by the failed local
call of another request), with no failed local call of its own. The behaviour
is as old as the turn pinning; only the description was incomplete. The case
text in `policy.PRIVATE_TEXT_CLOUD_CASES` and in the README now names both
triggers, and `test_case_private_turn_local_failed` asserts both. Routing was
not changed; item D3 of ADR 0023 is untouched.

## Alternatives

Probe:

- Keep one failure (N = 1): no change in detection time, but the measured flap
  stays and can send a private turn to the cloud during a cold load.
- N = 2 with the next probe a full interval later: worst case 60 s or more,
  far above the 35 s bound. Rejected.
- N = 2 with timeout 5 s and retry 3 s (the first draft): rides out a stall of
  up to about 13 s, but a silent host goes unreported for up to 43 s. Rejected
  in review because the 35 s bound must hold.
- N = 2 with an immediate re-probe (R near 0): two probes a few milliseconds
  apart would both fall into the same short stall, so the confirmation would
  confirm nothing.
- A shorter interval, for example 20 s with timeout 5 s and retry 3 s:
  20 + 3 + 2 * 5 = 33 s, inside the bound, and a stall of up to about 13 s is
  ridden out. Technically the better trade, and T-ROUTE-19 itself allows a
  shorter interval. Not chosen here because T-ROUTE-09 says "Probe interval
  30 s" and the plan may not be edited in this work unit. The owner can choose
  it: it is three settings and an amendment of the T-ROUTE-09 wording.
- Treating a timeout differently from a refusal: not chosen, because the kind
  of the failed probe in the flap was not recorded.
- Ignoring probe failures while a local call is in flight: more state for a
  case the threshold already covers in part.

Deadline:

- Cut a running stream at the deadline as well: it would truncate long cloud
  answers on every channel, including Telegram, which has no 120 s limit. That
  narrows a capability and was not chosen without the owner.
- Reserve part of the deadline for the failover: a private turn that the local
  model would have answered late would then be sent to the cloud earlier. Not
  chosen, because it changes when private text leaves the laptop.
- Per-read timeouts only, without a watchdog (the first draft): one timer
  thread fewer per attempt, but an upstream that sends its status line late
  and then stalls holds the chain for up to about twice the deadline. Rejected
  in review.
- Reporting local unavailable after every deadline-cut local attempt (the
  first draft): simpler, but a healthy local model that was given too little
  time would be reported down and the next private turn would go to the cloud.
  Rejected in review.
- A distinct `errorKind` for a deadline-cut attempt: not added; the
  `route_result` line already says `deadline_exceeded`, and the attempt line
  keeps `timeout`.

Source label:

- Keep `cli`: a cron line would carry a label that is known to be wrong.
- Label `local-` as `cron`: would mislabel every command-line turn, and no
  observation supports it.
- Let the plugin supply the source: the route T-ROUTE-23 itself names; it
  needs the capture listed above and its own ADR.

## Consequences

- Grading risk (probe): T-ROUTE-19 at M8 runs on the deployed instance, where
  the probe goes through the tailscaled SOCKS5 listener. The fake-clock proof
  leaves 0.5 s of margin for a silent host; scheduling delay and the polling
  step of the measurement eat into it. If a trial lands above 35 s the owner
  can shorten the retry or the interval; both are settings.
- Grading risk (probe): a probe now has 2 s instead of 5 s. A healthy path
  that needs more than 2 s for `/api/tags` twice in a row (a cold tailnet
  path, a relayed connection) is reported unavailable, and simple and private
  turns then go to the cloud. The latency of the SOCKS path has not been
  measured; it is owed at M7. `A3_PROBE_TIMEOUT_SECONDS` accepts up to 5.
- Grading risk (probe): during the up to 0.5 s plus probe time in which a
  first failure waits for confirmation, a turn is still sent to a local model
  that may be gone. It then fails over to the cloud, at the latest after the
  connect timeout, and the failed call reports local unavailable at once.
- Technical risk (probe): the length of the stall during a cold load is
  unknown. If Ollama does not answer `/api/tags` for longer than about 4.5 s,
  two probes fail and the flap returns. A measurement of the stall is owed.
  The 20 s interval alternative above would cover up to about 13 s.
- Grading risk (deadline): the offline clause of T-REL-07 is covered for the
  time until a reply starts. A grader who reads "total deadline" as the end of
  the reply will find that a long streamed answer can run past 100 s. The
  deployed clauses (worst-case turn under 120 s in 5 of 5 runs, 0 HTTP 502)
  are owed at M8 and are the ones that show whether this matters.
- Technical risk (deadline): a non-streamed local call now gets at most 95 s
  instead of 120 s. A local attempt that follows a cloud attempt which used
  60 s gets 35 s, less than the measured cold load (48 s wall), so that case
  ends in the synthetic message. Local stays reported available (section 2).
- Technical risk (deadline): a local model that accepts calls and never
  answers is reported unavailable only by a first attempt (after the whole
  deadline) or by the probe, not by a deadline-cut failover attempt. Until
  then each failover attempt to it waits out the rest of its deadline.
- Technical risk (deadline): one timer thread per backend attempt and per
  probe. It ends when the attempt ends. The TLS handshake now runs after the
  socket is handed to the watchdog (`do_handshake_on_connect=False`, then
  `do_handshake`); the offline tests use plain HTTP only, so the HTTPS path of
  this change is not exercised before a live cloud call.
- Grading risk (privacy wording): the README list of cases is longer and more
  exact than before. It still describes a fallback to the cloud, not a
  guarantee; T-DOC-05 must map the widened case to its test.
- Grading risk (source label): T-ROUTE-17 needs log entries from all three
  sources and the recap counts turns by channel. `cli_or_cron` is honest but
  does not satisfy either. Any consumer that matched the string `cli` must be
  checked; a search of `src`, `a3_assistant`, `scripts` and `skills` at the
  time of this change found none.
- Not done by the author of this file: no live check was run, no prompt record
  or ledger event was written, `planning/TEST_PLAN.md` and the other plan
  documents were not edited, and the owner has not reviewed any of these
  decisions. `planning/README.md` and `AGENTS.md` still call the number 0031
  unused and the decision index has no row for this record; the coordinator
  must correct both, and add the prompt record and the events, before a
  commit.
