# Owner Decision: M9a and M7 Paid Runs May Run on Battery, with a 20 Percent Floor

- Captured at (UTC): 2026-10-28T03:00:29.087Z (the owner's answer in the
  coordinating session).
- Source: the project owner, answering one question directly in the coordinating
  session.
- Capture mode: the owner chose an option written in Chinese. This record is a
  reviewed English rendering of the question and the chosen option.
- Relevant milestones: M9 (the M9a RAGAS run) and M7 (keyed run B). M6 has its own
  record of the owner's battery decision (M6 branch, abd12d0).

## Question

The question told the owner:
- In the M6 session they had allowed running directly on battery.
- M6 applied that only to its own three paid runs, and added a rule: no new turn
  starts below 20 percent battery (74 percent at the time).
- Two more paid runs still required AC power:
  - the M9a RAGAS run, about 45-75 minutes in parallel or 2.5-3 hours sequentially;
  - M7's 8-turn container run.

It asked whether these two runs may also run on battery.

Selected: "Also allowed, with the same 20 percent floor". The option said:
- Below 20 percent, no new turn or judge pass starts.
- Before the run starts, the session estimates whether the battery can last the
  whole run. If it cannot, the session stops and asks the owner.
- Remaining risk: closing the lid or running out of power interrupts the run. An
  interruption is recorded as it happened, and money already spent is not refunded.

Not selected: "These two must run on AC power".

## Effect

- The AC-power precondition is replaced by the 20 percent floor and the up-front
  battery estimate, for the M9a run and M7 keyed run B.
- Every other precondition is unchanged: approved caps, clean tree, displays online,
  `caffeinate -dimsu`, and no new `pmset -g log` Sleep entry.

## Why this record is outside the repository

The coordinator does not commit. The M9 and M7 work units each commit this file
unchanged, at the same path, before acting on it.
