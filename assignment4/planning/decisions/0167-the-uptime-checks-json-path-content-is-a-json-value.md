# ADR 0167: The Uptime Check's JSON Path Content Is a JSON Value

- Captured at (UTC): 2026-12-06T10:53:44Z
- Status: accepted; agent decision under the owner's pre-approval of
  2026-12-06 (prompt record 2026-12-06T075639Z) and the monitoring choice O5
  of [ADR 0152](0152-the-owners-release-candidate-choices.md) item 2.
- Milestone: M10 (check T-DEP-04).
- Source: planning/evidence/m10-monitoring-create-attempt-1-20261206.json
  (the failed create); planning/evidence/m10-monitoring-create-20261206.json
  (the create that passed).

## Context

The first live run of deploy/cloud/monitoring.py on the release-candidate-2
deploy enabled the Monitoring API, then failed to create the uptime check.
gcloud answered "INVALID_ARGUMENT: Unable to parse 'required_content' as JSON
value". A JSON path matcher's content is parsed as a JSON value, so the
string ok must be given as "ok", with the quotes. deploy/monitoring/
uptime-check.json held ok unquoted. The run's record kept only the failed
step, so the message was read by running the same create command again by
hand.

## Decision

1. uptime-check.json gives the content "ok" as a JSON string. The loader of
   deploy/cloud/monitoring.py refuses JSON path content that is not a JSON
   value. Tests cover the refusal, and the incident-drill fixture lists the
   content as the API lists it ("ok" with its quotes, read back from the live
   check).
2. This is a change under deploy/ after the release-candidate tag. Neither
   file goes into an image: deploy/build_context.py stages neither, so the
   deployed images, their digests and the release-candidate record do not
   change, and nothing is redeployed. The rerun is the monitoring create
   itself. It passed: one uptime check, one alert policy naming it, with one
   notification channel. The channel's id is in no file.

## Alternatives

- Tag a third release candidate: the images would be identical, yet the
  services would show the old commit, and the deploy would interrupt the
  running dress rehearsal.
- Create the check by hand: the definition file and the live check would
  differ, which the incident drill compares.

## Consequences

- Grading risk: low. The fix names its recorded failure and its rerun, as
  T-GATE-56 asks of a change under deploy/ after the tag, and the deployed
  build is untouched.
- Technical risk: low. The incident drill reads the check back and compares it
  with the file, which now agrees with what the API stores.
