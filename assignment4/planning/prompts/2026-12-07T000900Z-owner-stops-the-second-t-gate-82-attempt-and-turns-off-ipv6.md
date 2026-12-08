# The Owner Stops the Second T-GATE-82 Attempt and Turns Off IPv6

- Captured at (UTC): 2026-12-07T00:09:00Z
- Source: project owner, short messages in Chinese in this M10 session.
- Capture mode: faithful English translation.
- Capture note: the messages arrived between about 23:05Z and 00:08Z; this is
  the time of capture.
- Milestone: M10 (check T-GATE-82).
- Authority: explicit owner action. The reading below is the agent's
  interpretation.
- Working branch: `a4/m10-release-candidate`.

## Translated request

1. "Started running." (the owner started the T-GATE-82 script again after
   ADR 0169)
2. "What is the current status?"
3. "Stopped, and IPv6 is turned off too." (after the agent reported that runs
   1 and 2 had failed, asked the owner to stop the script, and suggested
   turning off IPv6 on the Mac's Wi-Fi with networksetup for the runs)

## Agent interpretation

The second attempt is over and is kept as a failed attempt. The recording
machine runs with IPv6 off on Wi-Fi until T-GATE-82 and the timed runs end; the
owner restores it afterwards with `networksetup -setv6automatic Wi-Fi`. The
agent fixes the counterparty defect found in run 1 (ADR 0170), moves the
release candidate to rc-4, and asks the owner to restart from run 1.
