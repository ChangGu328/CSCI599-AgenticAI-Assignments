# The Owner Keeps the Fault Plan in the Production Images and Leaves Harness Imports to M10

- Captured at (UTC): 2026-12-05T20:32:22Z
- Source: the owner, in this M9 session; answers chosen on two questions the
  agent asked in Chinese, after the coordinator session relayed two survey
  findings (O2, O3) that touch M9 files.
- Capture mode: faithful English translation of the questions and of the
  options the owner chose.
- Capture note: the answers arrived shortly before this clock reading.
- Milestone: M9 (check T-SAFE-15; ADR 0116); M10 (checks T-GATE-42, T-FEAT-04).
- Authority: explicit owner decision.
- Working branch: `a4/m9-safety`.

## Translated request

Question O2, as asked: "The option you chose earlier read 'The production
image holds no ablation, baseline, double or fault injection selection', but
ADR 0116 item 4 kept A4_FAULTS in the production images. Only health,
configuration and the model factory read A4_FAULTS, and no value of it can
turn a guardrail off; M10's T-GATE-42 relies on it to produce model 429 and
5xx failures on the RC images. How should this be settled?"

The owner chose: "Keep it and write ADR 0128 (recommended)", whose option text
read: "A4_FAULTS stays in the production images; ADR 0128 records your
amendment of that option: no guardrail module reads the fault plan, the
literal T-SAFE-15 requirement concerns ablation and baseline wiring, and M9
keeps a test proving it cannot disable a guardrail. Grading risk low to medium
(a grader may compare your original option text). Technical risk low;
T-GATE-42's method is unchanged."

The other option offered was: remove it from the production images, into
test-only wiring of the evaluation image (matches the original option text;
M9 code change and a rerun of T-SAFE-03 to T-SAFE-15, about 2 hours; M10's
T-GATE-42 would need another way to produce model faults on the RC images;
technical risk medium to high).

Question O3, as asked: "T-FEAT-04 (an M10 check) requires the harness and the
demo driver to import 0 src/ modules, but evals/harness/results.py imports
servicekit and attack_documents.py imports desk.*. Who fixes it?"

The owner chose: "Leave it to M10 (recommended)", whose option text read:
"This is an M10 exit check, not M9's. After M9 merges the files are no longer
frozen and M10 handles it; the M9 report will say so. M9 is not delayed; low
grading risk."

The other option offered was: fix it in M9 now (remove the imports by copying
the redactor and the document model or splitting out a shared package; this
touches the red-team record write path and needs the attack harness tests
rerun; M9 is delayed).

## Agent interpretation

- Write ADR 0128: A4_FAULTS stays in the production images as ADR 0116 item 4
  says, amending the wording of the option chosen on 2026-12-05 (prompt record
  2026-12-05T05:44:38Z) for fault injection only; ablation, baseline and
  double selection stay in the test tree. Cite the existing test that proves
  no fault value disables a guardrail.
- Make no change to evals/harness imports in M9; name T-FEAT-04's import
  finding as an M10 item in the M9 report.
- Nothing else is granted by these answers.
