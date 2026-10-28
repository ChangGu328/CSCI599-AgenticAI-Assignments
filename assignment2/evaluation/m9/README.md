# M9 Evaluation Sets and Records

`ragas_questions_v2.json` is the **frozen RAGAS question set** for T-EVAL-01 and the
provider comparison (T-EVAL-05). It is not a development set.

| File | Role |
| --- | --- |
| `ragas_questions_v2.json` | The scored set: 25 questions (11 fact, 5 rationale, 5 multi-PEP, 4 summary), each with a reference answer and the `(pep, section)` pairs that support it. SHA-256 `20995cfb698a893894ea375bc12b2077b59b1c93b3c27556aca064a4981c8a1b`, frozen in `planning/evidence/m9a-ragas-set-freeze-v2-20261028.json`. It differs from v1 only in R20. |
| `ragas_questions.json` | The first freeze (v1), kept unchanged with its records. Superseded: its R20 asked for the same facts as a development query; the runner refuses it (ADR 0068). |
| `author_task.md` | The task text given to the independent author, unchanged. |
| `authoring/ragas_questions_round1.json` | The author's first set. Eight of its questions overlapped the development or acceptance sets and were replaced by the same author; it is kept for audit and never scored. |
| `authoring/round2_request.txt` | The replacement request sent to the same author session. |
| `authoring/AUTHOR_REPORT.md` | The author's own report: files read, method, self-checks, doubts. |
| `authoring/author_tool_calls.json` | Every tool call the author made in rounds 1 and 2, from the CLI's own log. |
| `authoring/round3_request.txt`, `authoring/round3_continuation_request.txt` | The R20 replacement request, and its continuation after the first attempt was stopped on a battery instruction. |
| `authoring/author_tool_calls_round3.json` | Every tool call of round 3 (the stopped attempt and the continuation). |
| `authoring/AUTHOR_REPORT_round3.md` | The author's report after round 3 (`AUTHOR_REPORT.md` is the round-2 version that the v1 freeze record names). |

**Authorship and isolation (ADR 0014 protocol, ADR 0061).** The set was written by
a separate Claude Code CLI process in a fresh folder that held only the task text,
a public subset of the corpus manifest, and the 711 admitted PEP texts. The CLI ran
with `--restricted` and only the file tools, so it could not read outside that
folder, run a shell, use the web, or load an MCP server. It saw no code, prompts,
development sets, held-out suites, grader-task texts, or scores. This session never
edited a question, reference, or label.

**Checks before the freeze.** Every label is a heading of its PEP and matches an
indexed chunk's section path (metadata only). The overlap check compared the set
with `evaluation/m2`, `evaluation/m4`, and the grader tasks in TEST_PLAN Section 10;
flagged pairs were reviewed, and the questions with the same information need were
replaced before the freeze.

**Later review (before any scored run).** The author's tool log shows that six
references (R02, R04, R06, R12, R18, R19) were written without reading their cited
sections, although `authoring/AUTHOR_REPORT.md` says otherwise; this session checked
each against its sections and found all six supported
(`planning/evidence/m9a-reference-support-review-20261028.json`). A wider overlap
check found that R20 asks for the same facts as a development query on PEP 701
(`planning/evidence/m9a-ragas-overlap-review-round3-20261028.json`).

**Reuse rule:** this set is never used to tune the system. Held-out suites are
authored separately. The set is frozen; a change means a new file with a new name
and a new freeze record.
