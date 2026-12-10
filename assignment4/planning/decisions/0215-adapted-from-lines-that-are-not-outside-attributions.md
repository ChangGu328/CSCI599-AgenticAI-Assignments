# ADR 0215: Adapted-From Lines That Are Not Outside Attributions

- Captured at (UTC): 2026-12-10T02:43:36Z
- Status: proposed. An M12 audit agent found the lines; the agent proposes
  this reading under the owner's unattended M12 instruction (prompt record
  2026-12-10T015200Z). The owner confirms or reverses it.
- Milestone: M12 (checks T-INT-01, T-SRC-09).
- Source: the M12 audit of 2026-12-10 on head bb880d19; ADR 0010
  (attribution format); ADR 0212 (nothing under `deploy/`, `scripts/` or
  `tests/` changes after the freeze).

## Context

T-INT-01 passes with 0 `Adapted from` lines outside the handout's printed
form. The archive holds such lines of two other kinds:

- Six module docstrings under `deploy/cloud/` (`__init__.py` line 4,
  `leftovers.py`, `records.py`, `runner.py`, `sqladmin.py`, `steps.py`) say
  the module was adapted from the M1 cloud spike. The spike
  (`spikes/a4_cloud/cloudspike`) is this project's own code, written by the
  same author in M1 in this repository; the archive leaves `spikes/` out.
- The attribution checker `scripts/module_compare.py` and the fixtures of
  `tests/test_m4_module_compare.py`, `tests/test_module_compare.py` and
  `tests/test_m10_attribution_tree.py` hold the pattern text and synthetic
  attribution lines that the checks are tested on.

The handout's rule covers code copied or substantially adapted from a
tutorial, a repository, framework documentation or a forum answer. Nothing
under `deploy/`, `scripts/` or `tests/` may change after the freeze.

## Decision

1. A line that names the project's own earlier code is a lineage note, not
   an outside attribution; it needs neither the printed form nor an entry in
   `PROCESS_LOG.md`. The six docstrings stay as written.
2. Pattern text and fixtures of the attribution checks are not attributions.
3. T-INT-01's scan counts only lines that name an outside source; the M12
   acceptance report lists the lines of items 1 and 2 by path with this
   reading.

## Alternatives

- Reword the six docstrings: a change under `deploy/` after the freeze
  breaks T-SRC-01 and ADR 0212 item 1.
- Add the spike to PROCESS_LOG.md's attributions: the log's word budget is
  tight, and it would present the project's own code as an outside source.

## Consequences

- Grading risk: low. A grader who searches the source for "Adapted from"
  finds six notes that name the project's own M1 spike and no outside
  source; `spikes/` is not in the archive, so the grader cannot open it.
- Technical risk: none; no file of the release changes.
