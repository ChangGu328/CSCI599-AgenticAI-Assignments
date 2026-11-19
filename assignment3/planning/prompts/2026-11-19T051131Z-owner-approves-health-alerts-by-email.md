# Owner Decision: Health Alerts by Email for the Deployed Agent

- Captured at (UTC): 2026-11-19T05:11:31Z (clock reading when work on it
  started). The owner's messages arrived shortly before, after the submission.
- Source: project owner, chat messages in the session that holds the M10 work:
  a request in Chinese, then the answer button "Create it" (sent twice; the
  first was interrupted) to the agent's question "Create the A3 health alerts
  that email MyEmail?"
- Capture mode: faithful English translation from Chinese for the request;
  verbatim for the button label.
- Relevant milestone: after M10 (grading period). Requirement IDs: REL-23,
  REL-24, T-REL-11.

## Request (translation)

"Can we, as in Assignment 2, set up a health monitor for the online instance
that watches its health and sends a notification to my email promptly when it
becomes abnormal or goes offline?"

## The agent's proposal that the owner accepted

- Keep the existing uptime check `csci599-a3-health` (GET `/health` every
  60 s, HTTP 2xx).
- Add an uptime check `csci599-a3-health-deps` that reads `/health` every
  5 minutes and fails when a dependency other than the laptop path and the
  never-built second cloud model is listed as failing, or when chat is not
  available.
- Add one alert policy `csci599-a3-health-alerts` with two conditions
  (`/health` unreachable from more than one region for 5 minutes; the content
  check failing for 10 minutes) that notifies the existing email channel
  `MyEmail`. Both new resources carry the label `app=csci599-a3`.
- Stated cost: the checks stay inside the free tier of uptime-check runs; the
  two alert conditions cost on the order of USD 1.50 each per month (not
  checked against the current price page). Removal: delete the policy and the
  new check after regrades close.

## Agent interpretation (not the owner's words)

Uptime checks call `/health` only and never create a chat turn, which is an
allowed operation during grading (`AGENTS.md`, allowed operation 3); nothing in
the image, the code or the instance configuration changes.
