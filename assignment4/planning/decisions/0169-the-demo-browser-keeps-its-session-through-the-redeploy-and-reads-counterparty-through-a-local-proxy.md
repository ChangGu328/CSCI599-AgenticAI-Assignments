# ADR 0169: The Demo Browser Keeps Its Session Through the Redeploy and Reads counterparty Through a Local Proxy

- Captured at (UTC): 2026-12-06T14:50:35Z
- Status: accepted; agent decision under the owner's pre-approval of
  2026-12-06 (prompt record 2026-12-06T075639Z).
- Milestone: M10 (checks T-GATE-82, T-GATE-83; T-GATE-81 shares the driver).
- Source: planning/evidence/m10-t-gate-82-attempt-1-20261206.json (the failed
  first attempt on the release-candidate-3 deploy).

## Context

The owner started T-GATE-82, twenty full storyboard runs of the headless demo
driver on the deployed release candidate 3. Runs 1 and 2 each ended at 7 of 11
beats, with the same two causes, and the owner stopped the run during run 3.

1. Beat 1: the counterparty status page showed no build, revision or process
   start. counterparty is deployed private (it needs invoker authentication),
   so the browser's GET /status carried no identity. T-GATE-81 had passed on
   Compose, where every service listens on localhost, so the gap shows only on
   the cloud.
2. Beat 9: the DevTools websocket of deploy/headless.py closed with "1011
   keepalive ping timeout" while the driver waited minutes for the redeploy of
   every service. The websockets client pings every 20 s by default; the
   browser did not answer one in time while the driver's thread was blocked,
   so the session ended and beats 10 and 11 did not run.

The script's log of attempt 1 also showed the project number, which is kept in
no file of the repository.

## Decision

1. deploy/headless.py opens its DevTools socket with ping_interval=None. The
   socket is local, and each command keeps its own timeout, so a lost browser
   still fails the command that waits on it. A test checks the connect call.
2. A new evals/release/invoker_proxy.py listens on 127.0.0.1 only and forwards
   GET and HEAD to counterparty with the caller's identity token
   (deploy.cloud.live_web.identity_token); every other method gets 405. The
   token stays in memory and is fetched again every 30 minutes. The owner's run
   script starts the proxy, passes --service counterparty=http://127.0.0.1:58599
   and stops it on exit. counterparty stays private: the proxy shows what the
   service serves to an authenticated caller, with its own revision and process
   start.
3. The run script redacts the project number as well as the project id and the
   service URLs. Attempt 1 is kept as a failed attempt; its raw log stays out
   of the repository, and the evidence file keeps only the per-beat verdicts,
   reasons and failed assertions, with nothing to redact.
4. These are changes after the release-candidate tag. deploy/build_context.py
   stages neither deploy/headless.py nor evals/release/, so the deployed images,
   their digests and the release-candidate record do not change, and nothing is
   redeployed. The rerun is T-GATE-82 itself, all twenty runs from run 1.

## Alternatives

- Make counterparty public for the demo: it would change the deployed service
  and the boundary the storyboard shows, and need a redeploy.
- gcloud run services proxy: needs a gcloud component download that has not
  been approved; the local proxy uses only the standard library and the
  existing identity-token helper.
- Keep the pings with a longer timeout: any wait longer than the timeout would
  still end the session, and the redeploy wait has no fixed bound.

## Consequences

- Grading risk: low. The failure, its causes and the rerun are recorded as
  T-GATE-56 asks of a change after the tag, and the deployed build is
  untouched.
- Technical risk: low. With no keepalive, a browser that dies between commands
  is noticed only by the next command's timeout, at most one beat later. The
  proxy is read-only, binds to localhost and refuses writes.
