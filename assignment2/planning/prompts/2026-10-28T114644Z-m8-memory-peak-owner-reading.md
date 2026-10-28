# Owner Input: Cloud Run Memory Peak Reading (29%)

- Captured at (UTC): 2026-10-28T11:46:44Z, in the M8 session, when the coordinator's relayed message
  arrived. The relayed message gives no time for the owner's answer, so none is
  recorded here.
- Source: the project owner, answering the coordinating session, relayed to the M8
  session by the coordinator.
- Capture mode: labeled translation. The owner wrote one short sentence in Chinese.
  The coordinator's English translation: "The peak is 29%." The Chinese text is not
  copied here.
- Relevant milestone and items: M8; audit G33 (memory sizing on Cloud Run's
  memory-backed filesystem, at least 30% headroom); the Memory row of the service
  settings (DEP-11, ADR 0083).

## What was asked

The coordinator asked the owner to open the Cloud Run console for service
`csci599-a2` (us-west2), the Metrics tab, the Container memory utilization chart, and
read today's maximum.

## What the owner reported

- Value: 29% of the 2 GiB memory limit, about 594 MiB (0.29 x 2048 MiB).
- Headroom: about 71%, above the 30% minimum that audit G33 asks for.
- Not stated by the owner, and so unspecified here: which percentile line was read
  (the maximum or the 99th percentile), the exact time window, and the revision.

## Label

This is an owner-read console value. The M8 session did not measure it and has no
export of the metric series.

## Effect

- The M8 completion addendum and the deployment section's Memory row record this
  reading with the label above.
- The 2 GiB setting stays as approved.
