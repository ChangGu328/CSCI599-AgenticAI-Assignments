# ADR 0040: Tests Name the Checks They Implement

- Captured at (UTC): 2026-11-24T06:44:59Z
- Status: accepted. Agent decision under the owner's instruction to continue
  M1 (prompt record 2026-11-24T05:18:25Z); the owner may change it.
- Milestone: M1 (rule 3 of `planning/TEST_PLAN.md`: the convention is fixed
  with the project table in M1); M3 onward (every automated check); M12
  (checks T-SRC-12 and T-SRC-19, which read the declared targets).
- Source: rule 3 of `planning/TEST_PLAN.md`; checks T-SRC-12 and T-SRC-19;
  ADR 0032 (the project table); ADR 0031 (M1 and M2 in parallel).

## Context

Rule 3 of the test plan says: "From M1 on, every automated check is
implemented as one or more tests that carry the check ID, so that a script
can map a test report to rows. The convention is fixed with the project
table in M1. A test that implements a check of a plan Section 4 Mechanism
line, or a guardrail removal test, also declares the source symbols it
targets, so that the map checks can resolve them." The project table came
with ADR 0032; the convention did not. Some spike tests name a check in prose
("supports T-GATE-10"), which no script can read reliably. Checks T-SRC-12
and T-SRC-19 (M12) resolve the targets that removal tests and mechanism tests
declare.

The tests use the standard library's `unittest`, in several independent
packages (`tests/` and each spike's `tests/`); a test report of any format
names each test by its id (`module.Class.method`), and none carries
decorators or custom attributes.

## Decision

1. A test names the checks it implements in a docstring line of the form
   `Checks: T-XXX-NN` (several IDs separated by commas). The line may stand in
   the docstring of the test method, of its `TestCase` class or of its module;
   a test implements the union of the IDs named at the three levels.
2. A test that implements a check of a plan Section 4 Mechanism line, and a
   guardrail removal test, also has a docstring line `Targets:` followed by
   the source symbols it targets, each as `dotted.module:Name` or
   `dotted.module:Class.method`, separated by commas. Targets are declared at
   the method level or the class level.
3. `scripts/check_map.py` (standard library only) reads the test files with
   `ast`, without importing them, finds the tests that unittest discovery
   would run (following base classes through the imports of their module and
   Python's method resolution order), and writes the map from each test id to
   its checks and targets as JSON, with the prefix that a test report puts
   before each test directory's ids. "The module of a test" is the module of
   its `TestCase` class, so a base class's module docstring does not reach the
   tests a subclass inherits. The script refuses a check ID that is not a row
   of `planning/TEST_PLAN.md`; a malformed `Checks:` or `Targets:` line,
   including a line that starts like one (a bullet, another letter case, the
   singular, another separator); a `Targets:` line in a module docstring or in
   a test that names no check; a tag line anywhere in a test directory that
   reaches no running test; and an ambiguous base class name, a class that
   inherits from itself or bases that Python cannot order. A repository test
   runs it on the assignment's test directories and expects no problem.
   Resolving the targets in the source is the work of the map checks
   (T-SRC-12, T-SRC-19).
4. The tests that implement M1 checks are tagged now; prose mentions such as
   "supports T-GATE-10" become `Checks:` lines. Each later milestone tags the
   tests of its own checks; the M2 branch adopts the convention for its tests
   when it merges with main (ADR 0031, item 4).
5. A check whose method is a live check, a drill on real services, an
   evaluation run or an owner step is not a unit test; the tests that
   implement its offline parts (a gate's evaluation, a parser, a run-order
   comparison) carry its ID, and its evidence stays the record its method
   names.

## Alternatives

- The check ID in the test method name (`test_t_gate_05_...`): readable in
  any report, but one name cannot carry several IDs or the targets, and
  renaming every tagged test breaks references.
- A decorator that sets an attribute: needs a helper module importable from
  every test package, which the independent spike packages do not share, and
  a script would have to import the tests to read it.
- A separate mapping file from test ids to checks: drifts from the tests it
  describes.

## Consequences

- Grading risk: low. Rule 3's M1 clause is met, and the M12 map checks have a
  defined source of targets. A reviewer can verify the tagging with
  `scripts/check_map.py`.
- Technical risk: low. A docstring line can be forgotten; the script finds
  only what is written, so each milestone's acceptance report lists the
  tests mapped to its checks, and a check with an automated method and no
  mapped test is a finding. Docstrings are not executed, so a wrong target
  name is caught only by the map checks of M12.
