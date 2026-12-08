# The Owner Chooses the Narrow Redaction Mirror and Allows the Corpus Download

- Captured at (UTC): 2026-12-06T01:28:56Z
- Source: project owner, two selections in a question dialog of this M10
  session.
- Capture mode: faithful English translation from Chinese. The questions and
  options are restated as the dialog showed them; the owner chose the option
  marked as recommended in both.
- Capture note: the selections arrived shortly before the capture time, while
  helper agents were working; their exact time is not known to this session.
- Milestone: M10 (release candidate), while M9 is open on its own branch; checks
  T-FEAT-04, T-SAFE-06 and T-SRC-08.
- Authority: explicit owner instruction. The reading of what each choice covers
  is the agent's interpretation.
- Working branch: `a4/m10-release-candidate`.

## Translated request

Question 1 (O3: the result-file redaction may no longer import `src/`). The
dialog said that the coordinating session had three independent reviewers
judge the plan. The engineering and evidence reviews ranked a narrow mirror
first; the grading review ranked a shared package first and the narrow mirror
second. The options were:

- "Narrow mirror (recommended)": generate only the Redactor core (around the
  lines of `src/servicekit/redaction.py` that the README's Guardrail 4 row
  cites, L127-L210, plus Secret; about 200 lines) into `evals/harness/`,
  checked byte for byte in CI. No change to `src/` or the images; M9's evidence
  is unaffected; a few hours. Grading risk low to medium: a strict grader may
  hold that the harness still runs the same code.
- "Shared package B": move Redactor and Secret into a standard-library-only
  package outside `src/`, which the image staging script puts into the desk and
  gate images; one copy of the code. Six to ten hours, plus Docker reruns of
  T-SAFE-03 to T-SAFE-12, T-SAFE-15 and T-SAFE-21 before the release-candidate
  tag. Grading risk low, technical risk medium to high, about ten places to
  change.

The owner chose: "Narrow mirror (recommended)."

Question 2 (O10): download 23 dependency source files for T-SRC-08, about
68 MB, all from files.pythonhosted.org: 22 source distributions, plus
onnxruntime 1.31.1, which has no source distribution, so the cp313 manylinux
wheel that the images install. Each file is checked against the SHA-256 in
`uv.lock`, kept outside the repository, and read only as text, never installed
or run.

The owner chose: "Download allowed (recommended)."

## Agent interpretation

- O3. After M9 is merged into this branch:
  - `evals/harness/results.py` imports a generated, CI-enforced copy of
    `REDACTED` and `Secret` (`src/servicekit/settings.py`) and of the Redactor
    core of `src/servicekit/redaction.py`.
  - The copy leaves out the log hooks and the response wrapper, which the
    harness does not use.
  - The work includes the coordinator's must-fix items:
    - a behaviour-equivalence test on a sentinel corpus;
    - line-ending normalization;
    - output stable under the formatter and strict mypy;
    - a standard-library-only identity test;
    - a generator that fails on any new relative import or new Secret
      dependency;
    - wording in ADR 0152, the docstring of results.py, the guardrail registry
      text and the README Guardrail 4 row: result files run the generated copy,
      not `src/servicekit/redaction.py` itself;
    - a T-SAFE-06 recheck on the pre-release-candidate tree.
- The shared package stays a recorded alternative and is not built.
- O10. The 23 files listed in the M10 session are downloaded now:
  - into a new folder outside the repository;
  - each checked against its `uv.lock` SHA-256, and a file that does not match
    is deleted and reported;
  - archives are opened only with a path-safe extraction, and nothing in them is
    installed, imported or run.
- Not part of these answers: a change to the lock or to `pyproject.toml`, a
  push, a pull request, a merge, a cloud action, any Docker use and any paid
  call.
