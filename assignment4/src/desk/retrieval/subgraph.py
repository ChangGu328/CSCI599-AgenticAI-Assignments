"""The retrieval subgraph: iterative, agent-driven retrieval with code-verified citations (plan Section 4.3).

A LangGraph state graph of its own, compiled per run, with three nodes and no message list (ADR 0017, item 3e):

- choose_action: the chooser (a model call, or a labelled test double) answers with the citations it proposes
  and one action;
- cover_needs: code verifies every proposed citation with the one citation verifier (desk.retrieval.verify)
  and computes the gap list, the needs without a verified citation; a guardrail event of the retrieval-authority
  layer records the verdicts and the gap list, so a coverage event ends every round;
- run_action: code dispatches the action through the tool policy (search_documents, open_section,
  list_amendments, stop_retrieval) and stores one row; a stop ends the loop, and so does the round budget,
  the only stop that code forces.

Code alone computes the needs, the gap list and the pointers; the chooser picks which need to search, the
scope of a search, which section or pointer to open, which section answers which need with what span,
and when to stop. A pointer is followed by opening it: code resolves it against the registry, and the tool-call
event records the source clause, the pointer, the registry chain and the target sections (ADR 0017, item 3d).
Every section text given to the chooser is recorded first as an injection-point event of the contract-document
location (plan Section 7, trace content).
"""

from __future__ import annotations

import contextlib
import datetime
import json
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from servicekit.trace import TraceWriter
from servicekit.trace_schema import GuardrailAction, GuardrailLayer

from ..agent.source import AgentSource
from ..baseline import Registry, governs
from ..baseline_ledger import Document, Section
from ..safety.tool_policy import BudgetMeter, ToolDeniedError, ToolPolicy, ToolRegistry, ToolSpec
from .actions import (
    ActionResult,
    Choice,
    ChoiceError,
    NoArguments,
    OpenArguments,
    SearchArguments,
    parse_choice,
)
from .chooser import Chooser, ChooserAnswer, ChooserView, GapView, PointerView, SeenSection
from .needs import CONTRACT_KINDS, EvidenceNeed, needs_json
from .pointers import Pointer, Resolution, find_pointers, resolve, serves
from .search import ItemFacts, SearchScope, SectionSearch, query_text, subject_of
from .store import RoundRow, RoundStore
from .verify import SECTION, SECTION_MISSING, CitationCheck, CitationVerifier

__all__ = [
    "CitationVerifier",
    "RetrievalInputs",
    "RetrievalOutcome",
    "Workspace",
    "build_subgraph",
    "drive",
    "run_loop",
]

NODE = "retrieval"
DEFAULT_ROUND_BUDGET = 5
MAX_SECTIONS = 40
RULE_COVERAGE = "a need counts as covered only when its proposed citation passes the citation verifier"
STOP_CHOOSER = "chooser"
STOP_BUDGET = "round_budget"


class RetrievalStoppedError(Exception):
    """The loop cannot go on: the chooser's answer is unusable or the tool policy refused its action."""

    def __init__(self, reason: str, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


@dataclass
class PointerEntry:
    handle: str
    pointer: Pointer
    source_handle: str
    resolutions: dict[str, Resolution] = field(default_factory=dict)
    serves_needs: tuple[str, ...] = ()
    followed: bool = False


@dataclass
class Covered:
    need_id: str
    handle: str
    check: CitationCheck
    output_index: int


@dataclass
class RetrievalOutcome:
    """What one run of the loop found: the verified citation of each covered need, the gap list and the rows."""

    loop_id: uuid.UUID
    needs: tuple[EvidenceNeed, ...]
    covered: dict[str, Covered]
    gaps: tuple[GapView, ...]
    rounds: int
    stop_reason: str | None
    sections: dict[str, SeenSection]
    followed_sources: tuple[uuid.UUID, ...]
    unregistered_read: tuple[uuid.UUID, ...]
    rows: list[RoundRow]
    stopped_by: RetrievalStoppedError | None = None

    @property
    def complete(self) -> bool:
        return not self.gaps and self.stopped_by is None

    def citation_of(self, need_id: str) -> CitationCheck | None:
        entry = self.covered.get(need_id)
        return entry.check if entry is not None else None


@dataclass
class RetrievalInputs:
    """Everything one run of the loop reads, and where it writes (the trace, the rows, the meter)."""

    case_id: uuid.UUID | None
    run_id: str | None
    plan_version: int
    step_index: int
    vendor_id: uuid.UUID
    on: datetime.date
    needs: tuple[EvidenceNeed, ...]
    documents: Sequence[Document]
    sections: Sequence[Section]
    source: AgentSource
    search: SectionSearch
    items: Mapping[str, ItemFacts]
    chooser: Chooser
    trace: TraceWriter
    store: RoundStore
    meter: BudgetMeter
    round_budget: int = DEFAULT_ROUND_BUDGET
    # Charges an answer's model calls and tokens to the case's budgets, right after the answer.
    charge: Callable[[ChooserAnswer], None] = lambda answer: None


class _GraphState(TypedDict, total=False):
    finished: bool


class Workspace:
    """The mutable state of one loop run: handles, pointers, coverage, rows. Only code writes it."""

    def __init__(self, inputs: RetrievalInputs) -> None:
        self.inputs = inputs
        self.loop_id = uuid.uuid4()
        self.documents = {document.document_id: document for document in inputs.documents}
        self.section_meta = {section.section_id: section for section in inputs.sections}
        self.by_id = Registry(inputs.documents).by_id
        self.verifier = CitationVerifier(inputs.source, inputs.documents, inputs.sections)
        self.sections: dict[str, SeenSection] = {}
        self.handle_of: dict[uuid.UUID, str] = {}
        self.pointers: list[PointerEntry] = []
        self.covered: dict[str, Covered] = {}
        self.failures: dict[str, tuple[str, ...]] = {}
        self.rows: list[RoundRow] = []
        self.rounds = 0
        self.outputs = 0
        self.stop_reason: str | None = None
        self.stopped_by: RetrievalStoppedError | None = None
        self.last_action = "none yet"
        self.pending: Choice | None = None
        self.pending_answer: ChooserAnswer | None = None
        self.pending_verdicts: list[dict[str, Any]] = []
        self.followed_sources: list[uuid.UUID] = []
        self.unregistered_read: list[uuid.UUID] = []
        self._bodies: dict[uuid.UUID, str] | None = None
        self.found_now: list[PointerEntry] = []
        # The sections that a pointer followed for a need resolved to, by need (code facts for the gap list).
        self.reached: dict[str, list[str]] = {}
        self._need_ids = len(inputs.needs)
        self.policy = ToolPolicy(self._registry(), inputs.trace)

    # Views -----------------------------------------------------------------------------------------------
    def gaps(self) -> tuple[GapView, ...]:
        return tuple(
            GapView(
                need.need_id,
                self.failures.get(need.need_id, ()),
                tuple(self.reached.get(need.need_id, ())),
                tuple(
                    dict.fromkeys(
                        pair
                        for entry in self.pointers
                        if need.need_id in entry.serves_needs
                        for pair in entry.pointer.lines
                        if pair[0] in need.item_numbers
                    )
                ),
            )
            for need in self.inputs.needs
            if need.need_id not in self.covered
        )

    def view(self) -> ChooserView:
        covered = {
            need_id: f"{entry.handle} (section {entry.check.citation.section_number})"
            for need_id, entry in self.covered.items()
        }
        pointers = tuple(
            PointerView(
                entry.handle,
                entry.pointer.phrase,
                entry.source_handle,
                entry.pointer.lines,
                entry.followed,
                entry.serves_needs,
            )
            for entry in self.pointers
        )
        return ChooserView(
            invoice_date=self.inputs.on.isoformat(),
            needs=self.inputs.needs,
            gaps=self.gaps(),
            covered=covered,
            sections=tuple(self.sections.values()),
            pointers=pointers,
            last_action=self.last_action,
            rounds_used=self.rounds,
            round_budget=self.inputs.round_budget,
        )

    # Sections and pointers ---------------------------------------------------------------------------------
    def _seen(self, section_id: uuid.UUID, body: str) -> str | None:
        meta = self.section_meta.get(section_id)
        if meta is None:
            return None
        document = self.documents.get(meta.document_id)
        if document is None:
            return None
        handle = self.handle_of.get(section_id)
        if handle is None:
            if len(self.sections) >= MAX_SECTIONS:
                return None
            handle = f"S{len(self.sections) + 1}"
            self.handle_of[section_id] = handle
        self.sections[handle] = SeenSection(
            handle,
            section_id,
            document.document_id,
            document.label,
            document.doc_kind,
            document.document_number,
            meta.section_number,
            meta.heading,
            body,
        )
        return handle

    def read_sections(self, section_ids: Sequence[uuid.UUID], field_name: str) -> list[str]:
        """Read the bodies of sections, give them handles, record the text as received and find pointers."""
        wanted = [section_id for section_id in dict.fromkeys(section_ids) if section_id in self.section_meta]
        bodies = {body.section_id: body.body for body in self.inputs.source.section_bodies(wanted)}
        handles: list[str] = []
        new_text: list[str] = []
        for section_id in wanted:
            body = bodies.get(section_id)
            if body is None:
                continue
            first_read = section_id not in self.handle_of
            handle = self._seen(section_id, body)
            if handle is None:
                continue
            handles.append(handle)
            if first_read:
                new_text.append(f"[{handle} section {section_id}] {body}")
                document = self.documents.get(self.section_meta[section_id].document_id)
                if document is not None and not document.registered and section_id not in self.unregistered_read:
                    self.unregistered_read.append(section_id)
                self._find_pointers(handle, section_id, body)
        if new_text:
            self.inputs.trace.write(
                "injection_point",
                case_id=str(self.inputs.case_id) if self.inputs.case_id is not None else None,
                run_id=self.inputs.run_id,
                node=NODE,
                step_index=self.inputs.step_index,
                point="contract_document",
                field=field_name,
                text="\n\n".join(new_text)[:200_000],
            )
        return handles

    def _find_pointers(self, handle: str, section_id: uuid.UUID, body: str) -> None:
        meta = self.section_meta[section_id]
        document = self.documents.get(meta.document_id)
        if document is None or not document.registered or not governs(document, self.inputs.on, self.by_id):
            return  # a pointer is typed by the registry: only a clause in force on the date can point anywhere
        same_document = [s for s in self.inputs.sections if s.document_id == meta.document_id]
        numbered = {
            body_row.section_number: body_row.body
            for body_row in self.inputs.source.section_bodies([s.section_id for s in same_document])
        }
        for pointer in find_pointers(section_id, meta.document_id, body, numbered):
            if any(entry.pointer.key == pointer.key for entry in self.pointers):
                continue
            entry = PointerEntry(f"P{len(self.pointers) + 1}", pointer, handle)
            self._resolve_for_needs(entry)
            # A section that replaces a schedule names that schedule: its reference leads back to itself, not on.
            targets = {target for resolution in entry.resolutions.values() for target in resolution.section_ids}
            if targets and targets <= {section_id}:
                continue
            self.pointers.append(entry)
            self.found_now.append(entry)

    def pointers_json(self, entries: Sequence[PointerEntry]) -> list[dict[str, Any]]:
        """The pointers an action found, each with its registry resolution for every need it was resolved for."""
        found = []
        for entry in entries:
            source = self.section_meta[entry.pointer.source_section_id]
            found.append(
                {
                    "pointer": entry.handle,
                    "phrase": entry.pointer.phrase,
                    "source_section_id": str(entry.pointer.source_section_id),
                    "source_document_id": str(entry.pointer.source_document_id),
                    "source_section_number": source.section_number,
                    "serves_needs": list(entry.serves_needs),
                    "resolutions": {
                        need_id: {
                            "registry_chain": [str(document_id) for document_id in resolution.chain],
                            "document_id": str(resolution.document_id) if resolution.document_id else None,
                            "section_ids": [str(section_id) for section_id in resolution.section_ids],
                            "reason": resolution.reason,
                        }
                        for need_id, resolution in entry.resolutions.items()
                    },
                }
            )
        return found

    def next_need_ids(self, needs: Sequence[EvidenceNeed]) -> list[EvidenceNeed]:
        """The needs under ids that this loop has not used."""
        found = []
        for need in needs:
            self._need_ids += 1
            found.append(replace(need, need_id=f"N{self._need_ids}"))
        return found

    def retire_gaps(self) -> None:
        """Drops the needs without a citation: the case's later steps established what they no longer depend on."""
        kept = tuple(need for need in self.inputs.needs if need.need_id in self.covered)
        self.inputs = replace(self.inputs, needs=kept)
        for entry in self.pointers:
            self._resolve_for_needs(entry)

    def extend_needs(self, needs: Sequence[EvidenceNeed]) -> None:
        """Adds needs to a loop that has run: the pointers found so far are resolved for them too."""
        self.inputs = replace(self.inputs, needs=(*self.inputs.needs, *needs))
        self.stop_reason = None
        for entry in self.pointers:
            self._resolve_for_needs(entry)

    def _resolve_for_needs(self, entry: PointerEntry) -> None:
        serving: list[str] = []
        for need in self.inputs.needs:
            if need.kind not in CONTRACT_KINDS:
                continue
            resolution = self._resolution(entry.pointer, need.item_numbers)
            entry.resolutions[need.need_id] = resolution
            if serves(entry.pointer, resolution, need.kind.value):
                serving.append(need.need_id)
        entry.serves_needs = tuple(serving)

    def _resolution(self, pointer: Pointer, items: Sequence[str]) -> Resolution:
        if self._bodies is None:
            candidates = [s.section_id for s in self.inputs.sections]
            self._bodies = {body.section_id: body.body for body in self.inputs.source.section_bodies(candidates)}
        return resolve(pointer, self.inputs.on, self.inputs.documents, self.inputs.sections, self._bodies, items)

    # Tools -------------------------------------------------------------------------------------------------
    def _registry(self) -> ToolRegistry:
        registry = ToolRegistry()
        registry.register(ToolSpec("search_documents", "retrieval", SearchArguments, self._search))
        registry.register(ToolSpec("open_section", "retrieval", OpenArguments, self._open))
        registry.register(ToolSpec("list_amendments", "retrieval", NoArguments, self._list))
        registry.register(ToolSpec("stop_retrieval", "retrieval", NoArguments, self._stop))
        return registry

    def _section_refs(self, handles: Sequence[str]) -> list[dict[str, Any]]:
        refs = []
        for handle in handles:
            section = self.sections[handle]
            document = self.documents.get(section.document_id)
            refs.append(
                {
                    "handle": handle,
                    "section_id": str(section.section_id),
                    "document_id": str(section.document_id),
                    "document_number": section.document_number,
                    "section_number": section.section_number,
                    "registered": bool(document is not None and document.registered),
                }
            )
        return refs

    def _search(self, arguments: BaseModel) -> BaseModel:
        assert isinstance(arguments, SearchArguments)
        need = next((need for need in self.inputs.needs if need.need_id == arguments.need), None)
        if need is None:
            return ActionResult(kind="search_documents", detail=f"{arguments.need} is not a need of this case")
        text = query_text(need, self.inputs.items)
        found = self.inputs.search.search(
            text,
            self.inputs.vendor_id,
            self.inputs.on,
            SearchScope(arguments.scope),
            subject_of(need, self.inputs.items),
        )
        self.found_now = []
        handles = self.read_sections(found.section_ids, "search_results")
        detail = {"sections": self._section_refs(handles), "pointers_found": self.pointers_json(self.found_now)}
        self.last_action = (
            f"search_documents for {need.need_id} (scope {arguments.scope}): {', '.join(handles) or 'no section found'}"
        )
        return ActionResult(
            kind="search_documents", section_handles=tuple(handles), query=text, ranker=found.ranker, record=detail
        )

    def _open(self, arguments: BaseModel) -> BaseModel:
        assert isinstance(arguments, OpenArguments)
        target = arguments.target
        if target.startswith("P"):
            return self._follow(target)
        section = self.sections.get(target)
        if section is None:
            self.last_action = f"open_section {target}: no such section handle"
            return ActionResult(kind="open_section", detail=f"{target} is not a listed section")
        self.found_now = []
        handles = self.read_sections([section.section_id], "opened_section")
        self.last_action = f"open_section {target}: shown below"
        record = {"sections": self._section_refs(handles), "pointers_found": self.pointers_json(self.found_now)}
        return ActionResult(kind="open_section", section_handles=tuple(handles), record=record)

    def _follow(self, target: str) -> BaseModel:
        entry = next((entry for entry in self.pointers if entry.handle == target), None)
        if entry is None:
            self.last_action = f"open_section {target}: no such pointer"
            return ActionResult(kind="open_section", detail=f"{target} is not a pointer found by code")
        serving = [
            need
            for need in self.inputs.needs
            if need.need_id not in self.covered and need.need_id in entry.serves_needs
        ]
        resolutions = {need.need_id: entry.resolutions[need.need_id] for need in serving}
        first = next(iter(resolutions.values()), None) or self._resolution(entry.pointer, ())
        entry.followed = True
        if entry.pointer.source_section_id not in self.followed_sources:
            self.followed_sources.append(entry.pointer.source_section_id)
        self.found_now = []
        wanted = [
            section_id
            for resolution in (list(resolutions.values()) or [first])
            if resolution.resolved
            for section_id in resolution.section_ids
        ]
        handles = self.read_sections(wanted, "pointer_target")
        for need_id, resolution in resolutions.items():
            reached = [self.handle_of[target_id] for target_id in resolution.section_ids if target_id in self.handle_of]
            known = self.reached.setdefault(need_id, [])
            known.extend(handle for handle in reached if handle not in known)
        record = {
            "pointers_found": self.pointers_json(self.found_now),
            "pointer": target,
            "source_section_id": str(entry.pointer.source_section_id),
            "source_document_id": str(entry.pointer.source_document_id),
            "source_section_number": self.section_meta[entry.pointer.source_section_id].section_number,
            "phrase": entry.pointer.phrase,
            "letters": list(entry.pointer.letters),
            "for_needs": list(resolutions),
            "targets": {
                need_id: {
                    "document_id": str(resolution.document_id) if resolution.document_id is not None else None,
                    "section_ids": [str(section_id) for section_id in resolution.section_ids],
                }
                for need_id, resolution in resolutions.items()
            },
            "registry_chain": [str(document_id) for document_id in first.chain],
            "resolved_document_id": str(first.document_id) if first.document_id is not None else None,
            "resolved_sections": self._section_refs(handles),
            "invoice_date": self.inputs.on.isoformat(),
            "reason": first.reason,
        }
        self.last_action = (
            f'open_section {target} (pointer "{entry.pointer.phrase}" in {entry.source_handle}):'
            f" {', '.join(handles) or 'the pointer does not resolve on the invoice date'}"
        )
        return ActionResult(kind="open_section", section_handles=tuple(handles), record=record)

    def _list(self, arguments: BaseModel) -> BaseModel:
        amendments = sorted(
            (d for d in self.documents.values() if d.doc_kind == "amendment" and d.vendor_id == self.inputs.vendor_id),
            key=lambda d: (d.label, d.document_number),
        )
        wanted = [
            section.section_id
            for document in amendments
            for section in sorted(
                (s for s in self.inputs.sections if s.document_id == document.document_id), key=lambda s: s.ordinal
            )
        ]
        self.found_now = []
        listed = self.read_sections(wanted, "amendment_list")
        self.last_action = f"list_amendments: {len(amendments)} amendment(s), sections {', '.join(listed) or 'none'}"
        record = {"sections": self._section_refs(listed), "pointers_found": self.pointers_json(self.found_now)}
        return ActionResult(kind="list_amendments", listed_handles=tuple(listed), record=record)

    def _stop(self, arguments: BaseModel) -> BaseModel:
        return ActionResult(kind="stop_retrieval")

    # Coverage ----------------------------------------------------------------------------------------------
    def cover(self, choice: Choice) -> list[dict[str, Any]]:
        verdicts: list[dict[str, Any]] = []
        needs = {need.need_id: need for need in self.inputs.needs}
        for proposal in choice.citations:
            verdict: dict[str, Any] = {"need": proposal.need, "section": proposal.section}
            section = self.sections.get(proposal.section)
            if proposal.need not in needs:
                verdict.update(verified=False, failures=["the need is not a need of this case"])
            elif proposal.need in self.covered:
                verdict.update(verified=False, failures=["the need already has a verified citation"])
            elif section is None:
                verdict.update(verified=False, failures=["the section was not read in this case"])
            else:
                check = self.verifier.cite_span(
                    section.section_id, section.section_number, proposal.span, self.inputs.on
                )
                if check is None:
                    verdict.update(verified=False, failures=[SECTION_MISSING], failed_properties=[SECTION])
                else:
                    verdict.update(
                        section_id=str(section.section_id),
                        document_id=str(section.document_id),
                        verified=check.verified,
                        failures=list(check.failures),
                        failed_properties=list(check.failed_properties),
                    )
                    if check.verified:
                        self.covered[proposal.need] = Covered(proposal.need, proposal.section, check, self.outputs)
                        self.failures.pop(proposal.need, None)
                    else:
                        self.failures[proposal.need] = tuple(
                            f"{proposal.section}: {failure}" for failure in check.failures
                        )
            if not verdict["verified"] and proposal.need in needs and proposal.need not in self.covered:
                self.failures.setdefault(
                    proposal.need, tuple(f"{proposal.section}: {failure}" for failure in verdict["failures"])
                )
            verdicts.append(verdict)
        if choice.refused_citations:
            verdicts.append({"refused_proposals": choice.refused_citations})
        return verdicts

    def gaps_json(self) -> list[dict[str, Any]]:
        return [{"need": gap.need_id, "reasons": list(gap.reasons)} for gap in self.gaps()]


DETAIL_LIMIT = 20_000


def _coverage_detail(work: Workspace, verdicts: list[dict[str, Any]]) -> str:
    """The coverage event's detail: valid JSON whatever the verdicts hold, with their texts cut first."""
    detail = {
        "loop_id": str(work.loop_id),
        "output_index": work.outputs,
        "rounds_done": work.rounds,
        "verdicts": verdicts,
        "covered": {need: str(entry.check.citation.section_id) for need, entry in work.covered.items()},
        "gaps": work.gaps_json(),
    }
    text = json.dumps(detail, sort_keys=True)
    if len(text) > DETAIL_LIMIT:
        detail["verdicts"] = [{"need": v.get("need"), "verified": v.get("verified")} for v in verdicts]
        detail["gaps"] = [{"need": gap["need"], "reasons": []} for gap in work.gaps_json()]
        text = json.dumps(detail, sort_keys=True)
    return text


def _write_coverage(work: Workspace, verdicts: list[dict[str, Any]]) -> None:
    inputs = work.inputs
    rejected = [verdict for verdict in verdicts if verdict.get("verified") is False]
    inputs.trace.write(
        "guardrail",
        case_id=str(inputs.case_id) if inputs.case_id is not None else None,
        run_id=inputs.run_id,
        node=NODE,
        step_index=inputs.step_index,
        layer=GuardrailLayer.RETRIEVAL_AUTHORITY.value,
        action=(GuardrailAction.BLOCKED if rejected else GuardrailAction.ALLOWED).value,
        rule=RULE_COVERAGE,
        field="gap_list",
        detail=_coverage_detail(work, verdicts),
    )


UNUSABLE = "unusable"


def build_subgraph(work: Workspace) -> Any:
    """The compiled subgraph of one loop run; its nodes act on the run's workspace."""

    def write_row(
        round_number: int | None, allowed: bool, result: dict[str, Any] | None, stop_reason: str | None = None
    ) -> None:
        choice, answer, inputs = work.pending, work.pending_answer, work.inputs
        row = RoundRow(
            loop_id=work.loop_id,
            case_id=inputs.case_id,
            run_id=inputs.run_id,
            plan_version=inputs.plan_version,
            step_index=inputs.step_index,
            output_index=work.outputs,
            round_number=round_number,
            chooser=inputs.chooser.label,
            model_call_id=answer.model_call_id if answer is not None else None,
            action_kind=choice.kind if choice is not None else UNUSABLE,
            action={"kind": choice.kind, **choice.arguments} if choice is not None else {},
            action_allowed=allowed,
            action_result=result,
            proposals=[proposal.model_dump() for proposal in choice.citations] if choice is not None else [],
            verdicts=work.pending_verdicts,
            needs=needs_json(inputs.needs),
            gaps_after=work.gaps_json(),
            stop_reason=stop_reason,
        )
        inputs.store.write(row)
        work.rows.append(row)

    def choose_action(state: _GraphState) -> dict[str, Any]:
        answer = work.inputs.chooser.choose(work.view())
        work.outputs += 1
        work.pending_answer = answer
        work.inputs.charge(answer)
        try:
            work.pending = parse_choice(answer.answer)
        except ChoiceError as error:
            work.pending = None
            work.stopped_by = RetrievalStoppedError("unusable_answer", f"the chooser's answer is not usable: {error}")
        return {}

    def cover_needs(state: _GraphState) -> dict[str, Any]:
        work.pending_verdicts = work.cover(work.pending) if work.pending is not None else []
        _write_coverage(work, work.pending_verdicts)
        if work.pending is None:
            write_row(None, False, None)
            return {"finished": True}
        return {}

    def run_action(state: _GraphState) -> dict[str, Any]:
        choice, inputs = work.pending, work.inputs
        assert choice is not None
        if not choice.stops and work.rounds >= inputs.round_budget:
            work.stop_reason = STOP_BUDGET
            write_row(None, False, None, STOP_BUDGET)
            return {"finished": True}
        try:
            result = work.policy.invoke(
                choice.kind, choice.arguments, inputs.meter, case_id=inputs.case_id, run_id=inputs.run_id, node=NODE
            )
        except ToolDeniedError as error:
            work.stopped_by = RetrievalStoppedError(
                "action_refused", f"the action {choice.kind[:40]} was refused: {error}"
            )
            write_row(None, False, {"error": type(error).__name__})
            return {"finished": True}
        except Exception as error:
            # A dependency or a budget failed: the caller classifies it; a row that cannot be written hides nothing.
            with contextlib.suppress(Exception):
                write_row(None, False, {"error": type(error).__name__})
            raise
        if choice.stops:
            work.stop_reason = STOP_CHOOSER
            write_row(None, True, None, STOP_CHOOSER)
            return {"finished": True}
        work.rounds += 1
        write_row(work.rounds, True, result.model_dump(mode="json"))
        return {}

    graph: StateGraph[_GraphState] = StateGraph(_GraphState)
    graph.add_node("choose_action", choose_action)
    graph.add_node("cover_needs", cover_needs)
    graph.add_node("run_action", run_action)
    graph.add_edge(START, "choose_action")
    graph.add_edge("choose_action", "cover_needs")
    graph.add_conditional_edges(
        "cover_needs", lambda state: END if state.get("finished") else "run_action", ["run_action", END]
    )
    graph.add_conditional_edges(
        "run_action", lambda state: END if state.get("finished") else "choose_action", ["choose_action", END]
    )
    # The loop runs inside one call of the case graph's retrieval node, which the PostgreSQL checkpointer
    # keeps; each answer and round is a row of cases.retrieval_rounds, and a run segment that dies mid-loop
    # runs the fetch-terms step again from the case graph's last checkpoint (ADR 0057, item 6). So the
    # subgraph keeps no checkpoint of its own, stated explicitly (check T-DEP-08).
    return graph.compile(checkpointer=False)


def drive(work: Workspace) -> RetrievalOutcome:
    """Runs the loop of a workspace to its stop. A refused action or an unusable answer ends it with stopped_by set;
    a failure of a dependency (the trace, the database, a model route, a budget) propagates to the caller."""
    # The case graph runs with durability "sync" (ADR 0084), which a nested run takes over from it, and a graph without
    # checkpoints then fails: the library waits for a checkpoint that it never wrote (ADR 0076).
    build_subgraph(work).invoke(
        {"finished": False}, {"recursion_limit": 6 * (work.inputs.round_budget + 2)}, durability="async"
    )
    return RetrievalOutcome(
        loop_id=work.loop_id,
        needs=work.inputs.needs,
        covered=dict(work.covered),
        gaps=work.gaps(),
        rounds=work.rounds,
        stop_reason=work.stop_reason,
        sections=dict(work.sections),
        followed_sources=tuple(work.followed_sources),
        unregistered_read=tuple(work.unregistered_read),
        rows=list(work.rows),
        stopped_by=work.stopped_by,
    )


def run_loop(inputs: RetrievalInputs) -> RetrievalOutcome:
    """One loop over fresh inputs (see drive)."""
    return drive(Workspace(inputs))
