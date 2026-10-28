# Owner Decision: The Paid Runs May Proceed on Battery Power

- Captured at (UTC): 2026-10-28T02:58:13Z (from the clock; the owner's reply arrived
  just before)
- Source: the project owner, directly in the M6 session, replying to the M6
  session's question whether AC power would be connected before the paid runs (the
  Mac was on battery, 76% and discharging at about 02:55Z; the M6 run checks
  required AC power).
- Capture mode: the owner wrote a short reply in Chinese. This is a reviewed English
  rendering: "Allow it to run directly."
- Relevant milestone: M6, the paid runs (runs 1 to 3).
- Authority: the owner.

## Interpretation applied by the M6 session

- AC power is no longer required before a paid run; the runs may proceed on battery.
- Nothing else changes: the runs happen only after the freeze and after suite A is
  handed over; the caps stay USD 1.60, 1.20, and 0.40 (total 3.20); before each turn
  the session still checks spend plus that turn's estimate, a clean tree, and the
  sleep state (`caffeinate -dimsu` running, no new Sleep entry in `pmset -g log`).
- Because the machine is on battery, the session adds one safeguard of its own: it
  does not start a run, or a turn, while the battery is below 20%, and it records
  the battery level with each run.
