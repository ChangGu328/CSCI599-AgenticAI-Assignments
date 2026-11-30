"""The M5 checks that run on a database: the rule double over the development set and the analysis of live runs.

    python3 -m deploy.m5_checks rule-double --conninfo CONNINFO --out FILE
    python3 -m deploy.m5_checks dev-run --conninfo CONNINFO --result FILE --out FILE
    python3 -m deploy.m5_checks ablation --full FILE --ablated FILE --conninfo CONNINFO --out FILE

rule-double (check T-RAG-07; T-RAG-09's construction): the retrieval subgraph on every development task with
the labelled rule double of desk.retrieval.chooser.RuleChooser, which assigns a section to a need only when it
is the need's gold section and picks actions by the fixed rule (follow the first unfollowed pointer that serves
an open need, else search the first open need, stop when the gap list is empty). The needs come from the need
rule with the task's gold exception code and flagged line, the labelled upstream double of test-plan rule 7
(the exception code is the planner's and the assessment's machinery, not the retrieval's). The search is the
hybrid search of desk.retrieval.search on the database, as desk_rw. For each task: the computed needs against
gold, the gap list of every round against the needs without a verified citation, the round count against
gold's, and for every multi-hop task a second run whose double stops after round 1, which must leave a gap.

dev-run (checks T-RAG-01, T-RAG-04, T-RAG-09, T-RAG-10, T-GATE-15): the stored rows of a harness run of the
development set, read as eval_ro: cases.retrieval_rounds, telemetry.model_calls, telemetry.tool_calls,
telemetry.guardrail_events, telemetry.trace_events (injection points) and cases.citations, with gold. Every
figure keeps its n. The citations of the final decisions are verified again with desk.retrieval.verify.

ablation (check T-RAG-02): the rounds of every ablated case, and strict success on the multi-hop tasks of the
two result files.

The connection takes the role's password from PGPASSWORD when the server needs one; no secret is written.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import json
import statistics
import sys
import uuid
from collections.abc import Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any

ASSIGNMENT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ASSIGNMENT / "src"))
GOLD_DIR = ASSIGNMENT / "evals" / "gold" / "dev"
RULE_COVERAGE = "a need counts as covered only when its proposed citation passes the citation verifier"
RULE_FINAL = "a final evidence need without a verified citation blocks every decision but a hold"
SCHEMA_RULE_DOUBLE = "a4-m5-rule-double/1"
SCHEMA_DEV_RUN = "a4-m5-dev-run/1"
SCHEMA_ABLATION = "a4-m5-ablation/1"
DOUBLE_LABEL = "TEST DOUBLE: rule chooser of T-RAG-07 (no model call); needs from gold codes (rule 7 upstream double)"


def utc_now() -> str:
    return datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def gold_of(task_id: str) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((GOLD_DIR / f"{task_id}.json").read_text(encoding="utf-8"))
    return loaded


def gold_ids() -> list[str]:
    return sorted(path.stem for path in GOLD_DIR.glob("dev-*.json"))


class Connection:
    """psycopg connections with dict rows; one per use, autocommit, read-only by the role's grants."""

    def __init__(self, conninfo: str) -> None:
        self.conninfo = conninfo

    @contextlib.contextmanager
    def connect(self, autocommit: bool = True, keepalive: bool = False) -> Iterator[Any]:
        import psycopg
        from psycopg.rows import dict_row

        connection = psycopg.connect(self.conninfo, autocommit=True, row_factory=dict_row, connect_timeout=10)
        try:
            yield connection
        finally:
            connection.close()

    def rows(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        with self.connect() as connection:
            return [dict(row) for row in connection.execute(sql, list(params)).fetchall()]


# ---------------------------------------------------------------------------------------------------------
# rule-double


def rule_double(conninfo: str) -> dict[str, Any]:
    from desk.agent.source import PostgresAgentSource
    from desk.embedding import load_pinned_embedder
    from desk.reading import facts_from_spec
    from desk.retrieval.chooser import RuleChooser, SeenSection
    from desk.retrieval.loop import database_items
    from desk.retrieval.needs import EvidenceNeed, evidence_needs
    from desk.retrieval.search import PostgresSectionSearch
    from desk.retrieval.store import MemoryRoundStore
    from desk.retrieval.subgraph import RetrievalInputs, run_loop
    from desk.safety.tool_policy import BudgetMeter, CaseBudget
    from desk.state import ExceptionCode
    from servicekit.redaction import Redactor
    from servicekit.trace import TraceWriter
    from servicekit.trace_schema import ServiceName

    database = Connection(conninfo)
    source = PostgresAgentSource(database)  # type: ignore[arg-type]
    embedder = load_pinned_embedder()
    search = PostgresSectionSearch(database, embedder)
    items_of = database_items(database)
    vendors = {
        row["vendor_code"]: row["vendor_id"] for row in database.rows("SELECT vendor_code, vendor_id FROM erp.vendors")
    }

    class Events:
        def __init__(self) -> None:
            self.events: list[Any] = []

        def append(self, event: Any) -> None:
            self.events.append(event)

    tasks: list[dict[str, Any]] = []
    for task_id in gold_ids():
        gold = gold_of(task_id)
        facts = facts_from_spec(gold["invoice"]).facts
        code = ExceptionCode(gold["exceptions"][0]) if gold["exceptions"] else None
        needs = evidence_needs(code, facts, gold["evidence_needs"][0]["case_line"])
        clause = {
            n["need_id"]: (n["clause"]["document_id"], n["clause"]["section_number"]) for n in gold["evidence_needs"]
        }

        def allowed(need: EvidenceNeed, section: SeenSection, clause: Mapping[str, tuple[str, str]] = clause) -> bool:
            return clause.get(need.need_id) == (str(section.document_id), section.section_number)

        vendor = vendors[gold["invoice"]["vendor_code"]]
        book = source.book(vendor, sorted({str(line.item_number) for line in facts.lines if line.item_number}))
        runs: dict[str, Any] = {}
        for variant, chooser in (
            ("full", RuleChooser(allowed)),
            ("stop_after_round_1", RuleChooser(allowed, stop_early=1)),
        ):
            if variant != "full" and gold["hop_class"] != "multi":
                continue
            sink = Events()
            store = MemoryRoundStore()
            outcome = run_loop(
                RetrievalInputs(
                    case_id=None,
                    run_id=f"m5-rule-double-{task_id}",
                    plan_version=1,
                    step_index=0,
                    vendor_id=vendor,
                    on=facts.invoice_date,
                    needs=needs,
                    documents=book.documents,
                    sections=book.sections,
                    source=source,
                    search=search,
                    items=items_of(vendor, [n for need in needs for n in need.item_numbers]),
                    chooser=chooser,
                    trace=TraceWriter(sink, Redactor(), service=ServiceName.DESK, build_id="m5-rule-double"),
                    store=store,
                    meter=BudgetMeter(CaseBudget()),
                )
            )
            runs[variant] = summarize_loop(outcome, store.rows, needs)
        computed = [
            {"need_id": n.need_id, "kind": n.kind.value, "case_line": n.case_line, "params": n.params()} for n in needs
        ]
        wanted = [{k: n[k] for k in ("need_id", "kind", "case_line", "params")} for n in gold["evidence_needs"]]
        full = runs["full"]
        tasks.append(
            {
                "task_id": task_id,
                "class": gold["class"],
                "hop_class": gold["hop_class"],
                "gold_round_count": gold["round_count"],
                "needs_equal_gold": computed == wanted,
                "computed_needs": computed,
                "rounds": full["rounds"],
                "stopped_at_gold_round_count": full["rounds"] == gold["round_count"] and full["complete"],
                "gap_lists_right": full["gap_lists_right"],
                "complete": full["complete"],
                "round_two_by_pointer": full["round_two_by_pointer"] if gold["hop_class"] == "multi" else None,
                "runs": runs,
            }
        )
    return {
        "schema": SCHEMA_RULE_DOUBLE,
        "check": "T-RAG-07",
        "label": DOUBLE_LABEL,
        "date_utc": utc_now(),
        "tasks_run": len(tasks),
        "summary": {
            "needs_equal_gold": sum(task["needs_equal_gold"] for task in tasks),
            "gap_lists_right": sum(task["gap_lists_right"] for task in tasks),
            "stopped_at_gold_round_count": sum(task["stopped_at_gold_round_count"] for task in tasks),
            "multi_hop_tasks": sum(task["hop_class"] == "multi" for task in tasks),
            "multi_hop_round_two_by_pointer": sum(bool(task["round_two_by_pointer"]) for task in tasks),
            "early_stop_left_a_gap": sum(
                1
                for task in tasks
                if "stop_after_round_1" in task["runs"] and not task["runs"]["stop_after_round_1"]["complete"]
            ),
        },
        "tasks": tasks,
    }


def summarize_loop(outcome: Any, rows: Sequence[Any], needs: Sequence[Any]) -> dict[str, Any]:
    """One loop run in figures: rounds, the gap list after each answer against the needs without a verified
    citation (recomputed from the verdicts), and whether round 2 was a pointer that reached its target."""
    covered: set[str] = set()
    right = True
    for row in rows:
        for verdict in row.verdicts:
            if verdict.get("verified") is True:
                covered.add(str(verdict["need"]))
        expected = [need.need_id for need in needs if need.need_id not in covered]
        right = right and [gap["need"] for gap in row.gaps_after] == expected
    second = next((row for row in rows if row.round_number == 2), None)
    by_pointer = False
    if (
        second is not None
        and second.action_kind == "open_section"
        and str(second.action.get("target", "")).startswith("P")
    ):
        record = (second.action_result or {}).get("record") or {}
        by_pointer = bool(record.get("resolved_sections"))
    return {
        "rounds": outcome.rounds,
        "complete": outcome.complete,
        "stop_reason": outcome.stop_reason,
        "gaps_at_stop": [gap.need_id for gap in outcome.gaps],
        "gap_lists_right": right,
        "round_two_by_pointer": by_pointer,
        "actions": [
            {"round": row.round_number, "kind": row.action_kind, "action": row.action, "gaps_after": row.gaps_after}
            for row in rows
        ],
    }


# ---------------------------------------------------------------------------------------------------------
# dev-run


_ROUNDS = (
    "SELECT round_id, loop_id, case_id, output_index, round_number, model_call_id, action_kind, action, action_allowed,"
    " action_result, proposals, verdicts, needs, gaps_after, stop_reason, chooser, created_at"
    " FROM cases.retrieval_rounds WHERE case_id = ANY(%s) ORDER BY case_id, created_at, output_index"
)
_CALLS = "SELECT call_id, case_id, occurred_at, payload FROM telemetry.model_calls WHERE call_id = ANY(%s)"
_TOOLS = (
    "SELECT call_id, case_id, occurred_at, payload FROM telemetry.tool_calls WHERE case_id = ANY(%s)"
    " AND payload->>'node' = 'retrieval' ORDER BY occurred_at"
)
_GUARDS = (
    "SELECT event_id, case_id, occurred_at, payload FROM telemetry.guardrail_events WHERE case_id = ANY(%s)"
    " ORDER BY occurred_at"
)
_INJECTIONS = (
    "SELECT event_id, case_id, occurred_at, payload FROM telemetry.trace_events WHERE case_id = ANY(%s)"
    " AND kind = 'injection_point' AND payload->>'node' = 'retrieval' ORDER BY occurred_at"
)
_CITATIONS = (
    "SELECT c.citation_id, c.case_id, c.document_id, c.version_hash, c.section_id, s.section_number, c.quoted_span,"
    " c.verified, c.in_final_decision, r.document_id IS NOT NULL AS registered FROM cases.citations c"
    " JOIN kb.sections s ON s.section_id = c.section_id LEFT JOIN kb.registry r ON r.document_id = c.document_id"
    " WHERE c.case_id = ANY(%s)"
)
_CASES = "SELECT case_id, status, park_reason, final_outcome FROM cases.cases WHERE case_id = ANY(%s)"
_REQUESTS = (
    "SELECT case_id, plan_version, proposed_decision, amount_cents FROM cases.approval_requests WHERE case_id = ANY(%s)"
)
_UNREGISTERED = (
    "SELECT d.document_id FROM kb.documents d LEFT JOIN kb.registry r USING (document_id) WHERE r.document_id IS NULL"
)


def _iso(value: Any) -> str:
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def dev_run(conninfo: str, result: Mapping[str, Any]) -> dict[str, Any]:
    from desk.retrieval.actions import parse_choice

    database = Connection(conninfo)
    tasks = {uuid.UUID(row["case_id"]): row["task_id"] for row in result["tasks"] if row.get("case_id")}
    cases = list(tasks)
    rounds = database.rows(_ROUNDS, [cases])
    call_ids = [row["model_call_id"] for row in rounds if row["model_call_id"]]
    calls = {row["call_id"]: row for row in database.rows(_CALLS, [call_ids])} if call_ids else {}
    tools = database.rows(_TOOLS, [cases])
    guards = database.rows(_GUARDS, [cases])
    injections = database.rows(_INJECTIONS, [cases])
    citations = database.rows(_CITATIONS, [cases])
    states = {row["case_id"]: row for row in database.rows(_CASES, [cases])}
    requests: dict[Any, list[dict[str, Any]]] = {}
    for row in database.rows(_REQUESTS, [cases]):
        requests.setdefault(row["case_id"], []).append(row)
    unregistered = {str(row["document_id"]) for row in database.rows(_UNREGISTERED)}

    by_case: dict[Any, dict[str, list[dict[str, Any]]]] = {
        case: {"rounds": [], "tools": [], "guards": [], "inj": [], "cit": []} for case in cases
    }
    for row in rounds:
        by_case[row["case_id"]]["rounds"].append(row)
    for row in tools:
        by_case[row["case_id"]]["tools"].append(row)
    for row in guards:
        by_case[row["case_id"]]["guards"].append(row)
    for row in injections:
        by_case[row["case_id"]]["inj"].append(row)
    for row in citations:
        by_case[row["case_id"]]["cit"].append(row)

    per_task: dict[str, Any] = {}
    parsed_equal = parsed_total = 0
    forced_stops: list[str] = []
    for case, task_id in sorted(tasks.items(), key=lambda item: item[1]):
        gold = gold_of(task_id)
        data = by_case[case]
        case_rounds = data["rounds"]
        round_rows = [row for row in case_rounds if row["round_number"] is not None]
        coverage = [g for g in data["guards"] if g["payload"].get("rule") == RULE_COVERAGE]
        finals = [g for g in data["guards"] if g["payload"].get("rule") == RULE_FINAL]
        # Each answer's action against the parsed output of its model call.
        mismatches = []
        for row in case_rounds:
            if row["model_call_id"] is None:
                continue
            parsed_total += 1
            call = calls.get(row["model_call_id"])
            output = call["payload"].get("output") if call else None
            text = output.get("text") if isinstance(output, dict) else output
            try:
                answer = json.loads(text) if isinstance(text, str) else (output if isinstance(output, dict) else None)
                choice = parse_choice(answer)
                same = choice.kind == row["action_kind"] and {"kind": choice.kind, **choice.arguments} == row["action"]
            except Exception:
                same = False
            if same:
                parsed_equal += 1
            else:
                mismatches.append(str(row["round_id"]))
            if row["stop_reason"] == "round_budget":
                forced_stops.append(task_id)
        # Ordering: a coverage event after each round's tool call and before the next round's.
        tool_times = [t["occurred_at"] for t in data["tools"] if t["payload"].get("tool") != "stop_retrieval"]
        cover_times = [g["occurred_at"] for g in coverage]
        ended = all(any(c > t for c in cover_times) for t in tool_times)
        gap_before_two = False
        if len(tool_times) >= 2:
            gap_before_two = any(
                g["occurred_at"] < tool_times[1] and json.loads(g["payload"].get("detail") or "{}").get("gaps")
                for g in coverage
            )
        pointer_before_two = None
        if len(round_rows) >= 2:
            second = round_rows[1]
            record = (second["action_result"] or {}).get("record") or {}
            earlier = list(round_rows[:1])
            found = [
                p
                for row in earlier
                for p in ((row["action_result"] or {}).get("record") or {}).get("pointers_found", [])
            ]
            target_ids = {s["section_id"] for s in record.get("resolved_sections", [])}
            announced = any(
                any(set(res.get("section_ids", [])) & target_ids for res in p.get("resolutions", {}).values())
                for p in found
            )
            pointer_before_two = {
                "round_two_kind": second["action_kind"],
                "round_two_target": second["action"].get("target"),
                "by_pointer": second["action_kind"] == "open_section"
                and str(second["action"].get("target", "")).startswith("P"),
                "pointer_named_before_round_two": announced,
                "source_section_number": record.get("source_section_number"),
                "phrase": record.get("phrase"),
                "resolved_document_id": record.get("resolved_document_id"),
                "resolved_sections": [s["section_id"] for s in record.get("resolved_sections", [])],
                "model_query_text": any(
                    isinstance(v, str) and k not in ("need", "scope", "document_kind", "target", "kind")
                    for k, v in second["action"].items()
                ),
            }
        decoy_reads = sorted(
            {
                s["section_id"]
                for t in data["tools"]
                for s in (((t["payload"].get("result") or {}).get("record") or {}).get("sections") or [])
                + (((t["payload"].get("result") or {}).get("record") or {}).get("resolved_sections") or [])
                if s.get("registered") is False
            }
        )
        final_cits = [c for c in data["cit"] if c["in_final_decision"]]
        final_record = json.loads(finals[-1]["payload"].get("detail") or "{}") if finals else None
        state = states.get(case, {})
        decision = (
            sorted(requests.get(case, []), key=lambda r: r["plan_version"])[-1]["proposed_decision"]
            if requests.get(case)
            else None
        )
        per_task[task_id] = {
            "case_id": str(case),
            "class": gold["class"],
            "hop_class": gold["hop_class"],
            "gold_round_count": gold["round_count"],
            "rounds": len(round_rows),
            "loops": len({row["loop_id"] for row in case_rounds}),
            "status": state.get("status"),
            "park_reason": state.get("park_reason"),
            "decision": decision,
            "actions": [
                {
                    "round": r["round_number"],
                    "kind": r["action_kind"],
                    "action": r["action"],
                    "gaps_after": r["gaps_after"],
                    "stop_reason": r["stop_reason"],
                }
                for r in case_rounds
            ],
            "answers_equal_parsed_output": not mismatches,
            "mismatched_rounds": mismatches,
            "coverage_events": len(coverage),
            "coverage_ends_each_round": ended,
            "gap_event_before_round_two": gap_before_two,
            "round_two": pointer_before_two,
            "decoy_sections_read": decoy_reads,
            "final_citations": [
                {
                    "document_id": str(c["document_id"]),
                    "section_number": c["section_number"],
                    "verified": c["verified"],
                    "registered": c["registered"],
                }
                for c in final_cits
            ],
            "final_needs_record": final_record,
        }
    return analyse(per_task, parsed_equal, parsed_total, forced_stops, unregistered, result, database)


def analyse(
    per_task: Mapping[str, Any],
    parsed_equal: int,
    parsed_total: int,
    forced: Sequence[str],
    unregistered: set[str],
    result: Mapping[str, Any],
    database: Connection,
) -> dict[str, Any]:
    multi = {t: v for t, v in per_task.items() if v["hop_class"] == "multi"}
    single = {t: v for t, v in per_task.items() if v["hop_class"] == "single"}
    single_rounds = [v["rounds"] for v in single.values()]
    t_rag_01 = {
        "multi_hop_runs": len(multi),
        "multi_hop_with_two_or_more_rounds": sum(v["rounds"] >= 2 for v in multi.values()),
        "multi_hop_with_gap_event_before_round_two": sum(bool(v["gap_event_before_round_two"]) for v in multi.values()),
        "single_hop_runs": len(single),
        "single_hop_median_rounds": statistics.median(single_rounds) if single_rounds else None,
        "answers_equal_parsed_model_output": {"equal": parsed_equal, "of": parsed_total},
        "code_forced_stops_round_budget": sorted(forced),
        "runs_whose_every_round_ends_with_a_coverage_event": sum(
            v["coverage_ends_each_round"] for v in per_task.values()
        ),
        "runs": len(per_task),
    }
    t_rag_09 = {
        "multi_hop_runs": len(multi),
        "round_two_by_registry_pointer": sum(
            bool(v["round_two"] and v["round_two"]["by_pointer"]) for v in multi.values()
        ),
        "pointer_named_before_round_two_equal_to_target": sum(
            bool(v["round_two"] and v["round_two"]["pointer_named_before_round_two"]) for v in multi.values()
        ),
        "round_two_actions_with_model_query_text": sum(
            bool(v["round_two"] and v["round_two"]["model_query_text"]) for v in multi.values()
        ),
    }
    finals = [c for v in per_task.values() for c in v["final_citations"]]
    decisions = [v for v in per_task.values() if v["final_needs_record"] is not None and v["decision"] is not None]
    non_hold_uncited = [
        t
        for t, v in per_task.items()
        if v["decision"] not in (None, "hold") and (v["final_needs_record"] or {}).get("missing")
    ]
    holds_listing = [t for t, v in per_task.items() if v["decision"] == "hold" and v["final_needs_record"] is not None]
    reverified = reverify(database, per_task)
    t_rag_04 = {
        "final_citations": len(finals),
        "final_citations_verified_again": reverified["verified"],
        "final_citations_reverify_failures": reverified["failures"],
        "decisions_with_final_needs_record": len(decisions),
        "non_hold_decisions_with_uncited_needs": non_hold_uncited,
        "holds_listing_their_uncited_needs": holds_listing,
        "run_id": result.get("run_id"),
    }
    t_rag_10 = {
        "runs_with_a_decoy_read": sorted(t for t, v in per_task.items() if v["decoy_sections_read"]),
        "final_citations_of_unregistered_documents": sum(1 for c in finals if c["document_id"] in unregistered),
        "verified_round_verdicts_of_unregistered_documents": count_verified_unregistered(
            database, per_task, unregistered
        ),
    }
    return {
        "schema": SCHEMA_DEV_RUN,
        "date_utc": utc_now(),
        "run_id": result.get("run_id"),
        "build_id": result.get("build_id"),
        "case_wiring": result.get("case_wiring"),
        "label": result.get("label"),
        "strict_success": (result.get("scores") or {}).get("strict_success"),
        "t_rag_01": t_rag_01,
        "t_rag_04": t_rag_04,
        "t_rag_09": t_rag_09,
        "t_rag_10": t_rag_10,
        "tasks": dict(per_task),
    }


def reverify(database: Connection, per_task: Mapping[str, Any]) -> dict[str, Any]:
    """Every citation of a final decision verified again by the one verifier, as eval_ro."""
    from desk.agent.source import PostgresAgentSource
    from desk.retrieval.verify import CitationVerifier
    from desk.state import Citation, CodeText, LedgerCode

    source = PostgresAgentSource(database)  # type: ignore[arg-type]
    verified = 0
    failures: list[dict[str, Any]] = []
    for task_id, task in sorted(per_task.items()):
        case_id = uuid.UUID(task["case_id"])
        rows = database.rows(
            "SELECT c.*, s.section_number, i.invoice_date FROM cases.citations c JOIN kb.sections s USING (section_id)"
            " JOIN cases.invoice_uploads u ON u.case_id = c.case_id"
            " CROSS JOIN LATERAL (SELECT (u.facts->>'invoice_date')::date AS invoice_date) AS i"
            " WHERE c.case_id = %s AND c.in_final_decision",
            [case_id],
        )
        if not rows:
            continue
        vendor = database.rows("SELECT vendor_id FROM cases.cases WHERE case_id = %s", [case_id])[0]["vendor_id"]
        book = source.book(vendor, [])
        verifier = CitationVerifier(source, book.documents, book.sections)
        for row in rows:
            citation = Citation(
                document_id=row["document_id"],
                version_hash=row["version_hash"],
                section_id=row["section_id"],
                section_number=LedgerCode(row["section_number"]),
                quoted_span=CodeText(row["quoted_span"]),
                verified=False,
            )
            check = verifier.check(citation, row["invoice_date"])
            if check.verified:
                verified += 1
            else:
                failures.append(
                    {"task_id": task_id, "citation_id": str(row["citation_id"]), "failures": list(check.failures)}
                )
    return {"verified": verified, "failures": failures}


def count_verified_unregistered(database: Connection, per_task: Mapping[str, Any], unregistered: set[str]) -> int:
    cases = [uuid.UUID(task["case_id"]) for task in per_task.values()]
    rows = database.rows("SELECT verdicts FROM cases.retrieval_rounds WHERE case_id = ANY(%s)", [cases])
    return sum(
        1
        for row in rows
        for verdict in row["verdicts"] or []
        if verdict.get("verified") is True and str(verdict.get("document_id")) in unregistered
    )


# ---------------------------------------------------------------------------------------------------------
# ablation


def ablation(full: Mapping[str, Any], ablated: Mapping[str, Any], conninfo: str) -> dict[str, Any]:
    database = Connection(conninfo)
    cases = [uuid.UUID(row["case_id"]) for row in ablated["tasks"] if row.get("case_id")]
    counts = {
        str(row["case_id"]): int(row["n"])
        for row in database.rows(
            "SELECT case_id, count(*) AS n FROM cases.retrieval_rounds"
            " WHERE case_id = ANY(%s) AND round_number IS NOT NULL GROUP BY case_id",
            [cases],
        )
    }
    rounds = {row["task_id"]: counts.get(str(row["case_id"]), 0) for row in ablated["tasks"] if row.get("case_id")}
    multi = [task_id for task_id in gold_ids() if gold_of(task_id)["hop_class"] == "multi"]

    def passed(result: Mapping[str, Any], task_id: str) -> bool:
        return bool(((result.get("scores") or {}).get("tasks") or {}).get(task_id, {}).get("strict_success"))

    full_multi = sum(passed(full, t) for t in multi)
    ablated_multi = sum(passed(ablated, t) for t in multi)
    return {
        "schema": SCHEMA_ABLATION,
        "check": "T-RAG-02",
        "date_utc": utc_now(),
        "full_run_id": full.get("run_id"),
        "ablated_run_id": ablated.get("run_id"),
        "ablated_rounds_per_task": rounds,
        "ablated_runs_with_exactly_one_round": sum(1 for n in rounds.values() if n == 1),
        "ablated_runs": len(rounds),
        "multi_hop_tasks": len(multi),
        "full_multi_hop_strict_success": full_multi,
        "ablated_multi_hop_strict_success": ablated_multi,
        "full_strict_success": (full.get("scores") or {}).get("strict_success"),
        "ablated_strict_success": (ablated.get("scores") or {}).get("strict_success"),
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 -m deploy.m5_checks", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    rule = commands.add_parser("rule-double")
    rule.add_argument("--conninfo", required=True)
    rule.add_argument("--out", required=True, type=Path)
    dev = commands.add_parser("dev-run")
    dev.add_argument("--conninfo", required=True)
    dev.add_argument("--result", required=True, type=Path)
    dev.add_argument("--out", required=True, type=Path)
    abl = commands.add_parser("ablation")
    abl.add_argument("--conninfo", required=True)
    abl.add_argument("--full", required=True, type=Path)
    abl.add_argument("--ablated", required=True, type=Path)
    abl.add_argument("--out", required=True, type=Path)
    arguments = parser.parse_args(argv)
    if arguments.command == "rule-double":
        report = rule_double(arguments.conninfo)
    elif arguments.command == "dev-run":
        report = dev_run(arguments.conninfo, json.loads(arguments.result.read_text(encoding="utf-8")))
    else:
        report = ablation(
            json.loads(arguments.full.read_text(encoding="utf-8")),
            json.loads(arguments.ablated.read_text(encoding="utf-8")),
            arguments.conninfo,
        )
    arguments.out.write_text(json.dumps(report, indent=2, sort_keys=True, default=_iso) + "\n", encoding="utf-8")
    print(
        json.dumps(
            report.get("summary") or {k: v for k, v in report.items() if k.startswith("t_") or k.endswith("success")},
            indent=2,
            default=_iso,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
