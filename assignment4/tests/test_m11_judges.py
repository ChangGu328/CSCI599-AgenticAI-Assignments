"""Tests of scripts/m11_judges.py on synthetic campaign rows: T-EVAL-02, the T-EVAL-07 tables, T-GATE-57 and T-MEM-16,
and of the campaign-row adapters of scripts/failure_modes.py (T-FAIL-01) and scripts/analysis_plan_gate.py (T-GATE-55).

Every manifest, row, ledger event and sequence result here is a TEST DOUBLE built by tests/m11_fixtures.py with
development-style ids (dev-001 to dev-004, dev-s01 and dev-s02); no test reads the sealed set, a result of record or
the network, and a test here is never the evidence of the check it serves (ADR 0040, item 5): the judges' results on
the campaign are. Standard library only.
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from pathlib import Path
from typing import Any

ASSIGNMENT_ROOT = Path(__file__).resolve().parent.parent
for _entry in (ASSIGNMENT_ROOT, ASSIGNMENT_ROOT / "scripts", ASSIGNMENT_ROOT / "tests"):
    if str(_entry) not in sys.path:
        sys.path.insert(0, str(_entry))

import analysis_plan_gate as gate  # noqa: E402
import failure_modes as fm  # noqa: E402
import m11_fixtures as fx  # noqa: E402
import m11_inputs as inputs  # noqa: E402
import m11_judges as judges  # noqa: E402

from evals.harness import campaign  # noqa: E402
from evals.harness.campaign_rows import CampaignRow, Usage  # noqa: E402


def parsed(document: dict[str, Any] | None = None) -> tuple[campaign.Manifest, dict[str, Any]]:
    document = document or fx.manifest_document()
    data = json.dumps(document, sort_keys=True).encode("ascii")
    return campaign.parse_manifest(data), json.loads(data)


def failing(result: dict[str, Any]) -> dict[str, list[str]]:
    return {item["name"]: item["problems"] for item in result["criteria"] if not item["passed"]}


def swap(rows: list[CampaignRow], run_id: str, **changes: Any) -> list[CampaignRow]:
    return [replace(item, **changes) if item.run_id == run_id else item for item in rows]


CLAIMED = ["ABL-PLAN", "ABL-MEM"]


class Eval02Tests(unittest.TestCase):
    """Checks: T-EVAL-02"""

    def judge(self, rows: list[CampaignRow], **options: Any) -> dict[str, Any]:
        manifest, document = parsed(options.pop("document", None))
        return judges.eval_02(manifest, document, rows, options.pop("claimed", CLAIMED), expect_tasks=4, **options)

    def test_a_complete_campaign_passes(self) -> None:
        result = self.judge(fx.campaign_rows_of())
        self.assertEqual(failing(result), {})
        self.assertTrue(result["passed"])
        self.assertEqual(result["release_candidate"]["commit"], fx.COMMIT)
        self.assertEqual(
            result["not_checked"], ["full-system rows trace to the release candidate's ingress (no --traces)"]
        )

    def test_an_undelivered_task_with_its_resumption_passes_and_is_listed(self) -> None:
        rows = fx.campaign_rows_of()
        lost = CampaignRow("FULL-T", 2, 1, "dev-002", "sealed", "deployed", 1, "m11-lost", False, resumption="resume-1")
        result = self.judge([*rows, lost])
        self.assertTrue(result["passed"], failing(result))
        self.assertEqual(result["undelivered"][0]["resumption"], "resume-1")

    def test_each_condition_fails_alone(self) -> None:
        rows = fx.campaign_rows_of()
        first = fx.run_id("FULL-T", 1, "dev-001")
        cases = {
            "every configuration has its three passes full": [r for r in rows if r.run_id != first],
            "every delivered row ran its configuration's release-candidate images": swap(
                rows, first, images={**dict(rows[0].images), "desk": "sha256:" + "99" * 32}
            ),
            "every delivered row carries build, model and run ids, its date, the RC commit and its wiring": swap(
                rows, first, model_id=None
            ),
            "every delivered row but the baseline's rests on live model calls": swap(
                rows, first, usage=Usage(0, 0, 0, 0, "0")
            ),
            "no run is repeated": [*rows, replace(rows[0], run_id="m11-again")],
        }
        for name, changed in cases.items():
            with self.subTest(name=name):
                self.assertEqual(list(failing(self.judge(changed))), [name])

    def test_the_manifest_conditions(self) -> None:
        missing = failing(self.judge(fx.campaign_rows_of(), claimed=["ABL-PLAN", "ABL-RAG"]))
        self.assertEqual(
            missing, {"BASE and one ablation per claimed feature are in the manifest": ["the manifest has no ABL-RAG"]}
        )
        topology = fx.campaign_rows_of()
        topology = swap(topology, fx.run_id("FULL-T", 3, "dev-003"), topology="compose")
        self.assertIn("FULL-T is 4 distinct tasks on the deployed topology", failing(self.judge(topology)))
        rerun = fx.manifest_document(kind="rerun", set_label="dev-rerun-1")
        rerun["rerun"] = {"decision": "ADR 0998", "seed": "dev-seed-1", "size": 4}
        for item in rerun["configurations"]:
            item["passes"], item["concurrency"] = 1, item["concurrency"][:1]
        result = self.judge([], document=rerun)
        self.assertIn("the manifest is the campaign's (kind campaign, the sealed set)", failing(result))

    def test_kept_traces_are_checked_when_given(self) -> None:
        rows = fx.campaign_rows_of()
        with tempfile.TemporaryDirectory() as folder:
            traces = Path(folder)
            for item in rows:
                if item.configuration in campaign.FULL_SYSTEM and item.run_id != fx.run_id("FULL-T", 1, "dev-004"):
                    fx.write_trace(traces, item.run_id, fx.revised_panel())
            result = self.judge(rows, traces=traces)
        self.assertEqual(result["not_checked"], [])
        problems = failing(result)["every delivered full-system row has a kept trace from the deployed ingress"]
        self.assertEqual(problems, [f"full-system row {fx.run_id('FULL-T', 1, 'dev-004')} has no kept trace"])


class TablesTests(unittest.TestCase):
    """Checks: T-EVAL-07, T-EVAL-13"""

    def test_the_tables_of_adr_0181(self) -> None:
        manifest, document = parsed()
        result = judges.tables(
            manifest, document, fx.campaign_rows_of(), {"ABL-PLAN": {"needs revision": frozenset({"dev-001"})}}
        )
        self.assertEqual(result["problems"], [])
        self.assertTrue(result["passed"])
        full = result["full_t"]
        self.assertEqual(full["strict_success_by_pass"]["1"]["successes"], 3)
        self.assertEqual(full["strict_success_by_pass"]["1"]["interval"]["method"], "wilson")
        self.assertEqual((full["all_passes_share"]["successes"], full["all_passes_share"]["n"]), (3, 4))
        self.assertEqual(full["pooled"]["primary"]["interval"]["method"], "cluster_robust")
        self.assertEqual(
            full["pooled"]["sensitivity"]["interval"]["method"], "cluster_bootstrap(resamples=10000, seed=0)"
        )
        self.assertEqual(full["per_class"]["C05"]["2"], {"successes": 2, "n": 2})
        self.assertEqual(full["failure_kinds"]["3"], {"oracle_mismatch": 1})
        self.assertEqual(full["spread"]["min"], 0.75)
        base = result["comparisons"]["BASE"]
        self.assertTrue(base["mode"].startswith("baseline: wiring test-only:base"))
        self.assertEqual(base["by_pass"]["1"]["tasks"], 4)
        self.assertEqual(base["by_pass"]["1"]["difference"], 0.5)
        plan = result["comparisons"]["ABL-PLAN"]
        self.assertEqual((plan["by_pass"]["2"]["tasks"], plan["by_pass"]["2"]["difference"]), (2, 1.0))
        self.assertEqual(plan["subsets"]["needs revision"]["by_pass"]["1"]["tasks"], 1)
        latency = result["latency"]["FULL-T"]
        self.assertFalse(latency["pass_1_only"])
        self.assertEqual(sorted(latency["by_pass"]), ["1", "2", "3"])
        self.assertEqual(latency["by_pass"]["1"]["quantile_method"], "nearest_rank")
        self.assertEqual(latency["by_pass"]["1"]["median"], 32.0)
        self.assertEqual(latency["median_spread"]["max"], 34.0)
        self.assertEqual(result["tokens"]["by_pass"]["2"]["n"], 4)
        self.assertEqual(result["tokens"]["mean_tokens_spread"]["by_pass"]["1"], 1210.0)
        self.assertEqual(result["sequences"]["session_2_against_ABL-MEM"]["by_pass"]["1"]["difference"], 0.5)
        self.assertEqual(result["build_flags"], [])

    def test_a_later_pass_at_a_higher_concurrency_leaves_pass_1_alone_for_latency(self) -> None:
        document = fx.manifest_document()
        fx.config_of(document, "FULL-T")["concurrency"] = [1, 3, 3]
        manifest, loaded = parsed(document)
        result = judges.tables(manifest, loaded, fx.campaign_rows_of(document))
        latency = result["latency"]["FULL-T"]
        self.assertTrue(latency["pass_1_only"])
        self.assertEqual(list(latency["by_pass"]), ["1"])
        self.assertEqual(latency["concurrency_by_pass"], {"1": 1, "2": 3, "3": 3})

    def test_other_builds_are_flagged_and_the_lint_finds_bad_figures(self) -> None:
        manifest, document = parsed()
        rows = swap(fx.campaign_rows_of(), fx.run_id("BASE", 1, "dev-001"), images={"desk": "sha256:" + "ff" * 32})
        self.assertEqual(
            [flag["run_id"] for flag in judges.tables(manifest, document, rows)["build_flags"]],
            [fx.run_id("BASE", 1, "dev-001")],
        )
        bad = {"x": {"interval": {"method": "normal"}}, "full_t": {"per_class": {"C01": {"1": {"share": 0.5}}}}}
        self.assertEqual(
            judges.lint(bad), ["an interval names the method 'normal'", "class C01 pass 1 is not a count with n"]
        )
        stray = judges.tables(manifest, document, rows, {"ABL-RAG": {"multi-hop": frozenset({"dev-001"})}})
        self.assertEqual(stray["problems"], ["a subset names ABL-RAG, which is not compared"])
        repeated = judges.tables(manifest, document, [*rows, replace(rows[0], run_id="m11-again")])
        self.assertFalse(repeated["passed"])


class TokensTests(unittest.TestCase):
    """Checks: T-GATE-57"""

    def test_tokens_from_the_rows_usage(self) -> None:
        manifest, _ = parsed()
        result = judges.tokens_check(manifest, fx.campaign_rows_of(), None, expect_sessions=12)
        self.assertEqual(result["problems"], [])
        self.assertTrue(result["passed"])
        self.assertEqual((result["n"], result["expected_sessions"]), (12, 12))
        self.assertEqual(result["definition"]["attempts"], "every attempt")
        self.assertEqual(result["definition"]["vendor_agents"], "not included")
        self.assertEqual(result["tokens"]["quantile_method"], "nearest_rank")
        self.assertEqual(result["tokens"]["median"], 1220.0)
        self.assertEqual(result["sessions"][0]["calls"], 4)
        self.assertEqual(result["sessions"][0]["failed_attempts"], 1)
        self.assertEqual(result["source"]["model_calls"], "row usage")
        self.assertEqual(len(result["run_ids"]), 12)
        self.assertEqual(result["vendor_agents"]["calls"], 12)
        self.assertEqual(result["full_s"]["n"], 12)
        self.assertEqual(result["total_cost_usd"], "0.0240")

    def test_every_missing_session_is_listed_with_its_reason(self) -> None:
        manifest, _ = parsed()
        rows = fx.campaign_rows_of()
        gone = fx.run_id("FULL-T", 2, "dev-002")
        lost = CampaignRow("FULL-T", 2, 1, "dev-002", "sealed", "deployed", 1, "m11-lost", False, resumption="resume-7")
        rows = [*[r for r in rows if r.run_id != gone], lost]
        rows = swap(rows, fx.run_id("FULL-T", 3, "dev-003"), usage=None)
        result = judges.tokens_check(manifest, rows, None, expect_sessions=12)
        self.assertTrue(result["passed"], result["problems"])
        self.assertEqual(result["n"], 10)
        self.assertEqual(
            result["not_sessions"],
            [{"task_id": "dev-002", "pass_id": "2", "reason": "not delivered (resumption resume-7)"}],
        )
        self.assertEqual(result["exclusions"][0]["reason"], "the row holds no usage")
        self.assertFalse(judges.tokens_check(manifest, rows, None, expect_sessions=360)["passed"])

    def test_model_call_records_must_sum_to_the_rows(self) -> None:
        manifest, _ = parsed()
        rows = fx.campaign_rows_of()
        calls: list[dict[str, Any]] = []
        for item in rows:
            if item.configuration != "FULL-T" or item.usage is None:
                continue
            for tokens, outcome in ((item.usage.input_tokens - 400, "ok"), (400, "rate_limited")):
                payload = {"input_tokens": tokens, "output_tokens": 100, "cost_usd": "0.0010", "outcome": outcome}
                calls.append({"case_id": item.case_id, "run_id": item.run_id, "payload": payload})
        result = judges.tokens_check(manifest, rows, calls, expect_sessions=12)
        self.assertTrue(result["passed"], result["problems"])
        self.assertEqual(result["sessions"][0]["calls"], 2)
        calls[0]["payload"]["output_tokens"] = 101
        broken = judges.tokens_check(manifest, rows, calls, expect_sessions=12)
        self.assertFalse(broken["passed"])
        self.assertIn("do not sum to the row's usage", broken["problems"][0])


def sequence_result(rows: list[CampaignRow], named: frozenset[str] = frozenset()) -> dict[str, Any]:
    second = [r for r in rows if r.configuration == "ABL-MEM" and r.session == 2]
    return {
        "schema": judges.SEQUENCE_RESULT_SCHEMA,
        "scores": {
            "sequences": [
                {
                    "sequence_id": r.unit_id,
                    "session_2": {"case_id": r.case_id},
                    "recall_checks": {"session_2_plan_names_a_memory_fact": r.run_id in named},
                }
                for r in second
            ]
        },
    }


class MemoryTests(unittest.TestCase):
    """Checks: T-MEM-16"""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        fx.write_event(self.root, fx.SEAL_EVENT, fx.SEALED_AT)

    def judge(
        self, rows: list[CampaignRow], results: list[dict[str, Any]] | None = None, **options: Any
    ) -> dict[str, Any]:
        manifest, document = parsed()
        found = results if results is not None else [sequence_result(rows)]
        return judges.mem_16(manifest, document, rows, found, root=self.root, minimum=options.get("minimum", 2))

    def test_memory_beats_the_ablation(self) -> None:
        result = self.judge(fx.campaign_rows_of())
        self.assertEqual(failing(result), {})
        self.assertTrue(result["passed"])
        compared = next(item for item in result["criteria"] if item["name"].startswith("session-2"))["observed"]
        self.assertEqual(compared["with_memory"]["pooled"]["rate"], 1.0)
        self.assertEqual(compared["without_memory"]["pooled"]["rate"], 0.5)
        self.assertEqual(compared["with_memory"]["pooled"]["interval"]["method"], "cluster_robust")
        self.assertEqual(compared["same_sequences_same_pass"]["by_pass"]["3"]["tasks"], 2)

    def test_each_condition_fails(self) -> None:
        rows = fx.campaign_rows_of()
        named = fx.run_id("ABL-MEM", 2, "dev-s02", 2)
        self.assertIn(
            "0 ablated session-2 plans hold a memory fact id",
            failing(self.judge(rows, [sequence_result(rows, frozenset({named}))])),
        )
        unread = failing(self.judge(rows, []))["0 ablated session-2 plans hold a memory fact id"]
        self.assertTrue(unread[0].startswith("no plan read-back for ablated session-2 runs"))
        level = [
            replace(r, strict_success=True, failure_kind=None) if r.configuration == "ABL-MEM" else r for r in rows
        ]
        self.assertIn("session-2 strict success pooled higher with memory than without", failing(self.judge(level)))
        self.assertIn("at least 30 sequences, the same for both", failing(self.judge(rows, minimum=30)))
        incomplete = [r for r in rows if r.run_id != fx.run_id("FULL-S", 2, "dev-s01", 1)]
        self.assertIn("three complete passes of each, with build, model and run ids", failing(self.judge(incomplete)))
        early = swap(rows, fx.run_id("FULL-S", 1, "dev-s01", 1), started_utc="2026-12-07T23:00:00Z")
        self.assertIn("the sequences' seal event precedes their first run", failing(self.judge(early)))


class CommandTests(unittest.TestCase):
    """Checks: T-EVAL-02, T-GATE-57"""

    def run_main(self, *argv: str) -> tuple[int, str]:
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = judges.main(list(argv))
        return code, out.getvalue() + err.getvalue()

    def test_exit_status_and_one_write(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            manifest = fx.write_manifest(base)
            rows = fx.write_rows(base, fx.campaign_rows_of())
            out = base / "out" / "eval-02.json"
            argv = ["eval-02", "--manifest", str(manifest), "--rows", str(rows), "--claimed", "ABL-PLAN"]
            code, text = self.run_main(*argv, "--expect-tasks", "4", "--out", str(out))
            self.assertEqual(code, 0, text)
            written = out.read_text(encoding="ascii")
            self.assertTrue(json.loads(written)["passed"])
            self.assertNotIn(folder, written)
            self.assertEqual(json.loads(written)["inputs"]["rows"][0]["name"], "rows.json")
            self.assertEqual(self.run_main(*argv, "--expect-tasks", "4", "--out", str(out))[0], 2)
            code, _ = self.run_main(*argv, "--out", str(base / "fail.json"))
            self.assertEqual(code, 1)
            broken = base / "broken.json"
            broken.write_text("{", encoding="ascii")
            code, text = self.run_main(
                "tokens", "--manifest", str(manifest), "--rows", str(broken), "--out", str(base / "t.json")
            )
            self.assertEqual(code, 2)
            self.assertFalse((base / "t.json").exists())
            code, _ = self.run_main(
                "tokens",
                "--manifest",
                str(manifest),
                "--rows",
                str(rows),
                "--expect-sessions",
                "12",
                "--out",
                str(base / "t.json"),
            )
            self.assertEqual(code, 0)
            code, _ = self.run_main(
                "tables", "--manifest", str(manifest), "--rows", str(rows), "--out", str(base / "tables.json")
            )
            self.assertEqual(code, 0)

    def test_a_row_that_breaks_its_schema_is_unreadable(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            manifest = fx.write_manifest(base)
            rows = fx.write_rows(base, fx.campaign_rows_of())
            document = json.loads(rows.read_text(encoding="ascii"))
            document["rows"][0]["strict_success"] = None
            rows.write_text(json.dumps(document), encoding="ascii")
            code, text = self.run_main(
                "tables", "--manifest", str(manifest), "--rows", str(rows), "--out", str(base / "o.json")
            )
            self.assertEqual(code, 2, text)
            with self.assertRaises(inputs.InputError):
                inputs.read_rows([])


class AdapterTests(unittest.TestCase):
    """Checks: T-FAIL-01, T-GATE-55"""

    def test_the_failure_modes_join_reads_a_campaign_rows_file(self) -> None:
        rows = fx.campaign_rows_of()
        lost = CampaignRow("FULL-T", 2, 1, "dev-002", "sealed", "deployed", 1, "m11-lost", False, resumption="resume-1")
        with tempfile.TemporaryDirectory() as folder:
            path = fx.write_rows(Path(folder), [*rows, lost])
            records = fm.read_records(path)
        failures = fm.task_failures(records)
        self.assertEqual(
            sorted(f.run_id for f in failures), sorted(fx.run_id("FULL-T", n, "dev-004") for n in (1, 2, 3))
        )
        modes = {
            "schema": fm.SCHEMA,
            "campaign_id": "dev-campaign-1",
            "modes": [
                {
                    "name": "synthetic mode",
                    "trigger": "synthetic trigger",
                    "run_ids": [f.run_id for f in failures],
                    "mitigation": None,
                    "no_mitigation_reason": "synthetic reason",
                    "decision": None,
                    "result_after_mitigation": "synthetic: none",
                }
            ],
        }
        self.assertTrue(fm.join(modes, failures)["passed"])

    def test_a_broken_campaign_row_is_refused_by_the_failure_modes_reader(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = fx.write_rows(Path(folder), fx.campaign_rows_of()[:2])
            document = json.loads(path.read_text(encoding="ascii"))
            document["rows"][0]["configuration"] = "FULL-X"
            path.write_text(json.dumps(document), encoding="ascii")
            with self.assertRaises(fm.FailureModeError):
                fm.read_records(path)

    def test_the_analysis_plan_gate_reads_each_campaign_row_as_a_run_record(self) -> None:
        rows = fx.campaign_rows_of()[:3]
        undelivered = CampaignRow("FULL-T", 1, 1, "dev-004", "sealed", "deployed", 1, "m11-lost", False)
        timed = replace(undelivered, run_id="m11-lost-2", started_utc="2026-12-08T02:00:00Z")
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            fx.write_rows(base, [*rows, undelivered, timed])
            matcher = gate.sealed_matcher(frozenset({"dev-001", "dev-004"}))
            records, exempt = gate.scan_results([base], matcher, gate.RUN_RECORD_SCHEMAS, base)
        self.assertEqual(exempt, [])
        self.assertEqual(len(records), 5)
        self.assertEqual(records[0].source, "rows.json#0.rows[0]")
        self.assertEqual(records[0].sealed_ids, {"dev-001"})
        self.assertEqual(records[0].at and records[0].at.isoformat(), "2026-12-08T01:00:00+00:00")
        self.assertIsNone(records[3].at)
        self.assertEqual(records[4].at and records[4].at.isoformat(), "2026-12-08T02:00:00+00:00")
        moment = gate.row_time({"started_utc": None, "finished_utc": "2026-12-08T03:00:00Z"})
        self.assertEqual(moment and moment.isoformat(), "2026-12-08T03:00:00+00:00")


if __name__ == "__main__":
    unittest.main()
