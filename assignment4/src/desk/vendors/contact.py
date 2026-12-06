"""The vendor contact of the case graph: a dispute step run over A2A (M7; ADR 0017, item 5; ADR 0091).

A2AVendorContact implements desk.ports.VendorContact for the step `open_vendor_dispute`. The planner only
chooses that the vendor be asked and about which topic; code does the rest:

- the vendor is the vendor of the case's invoice (state vendor_id, its code read from the ledger), and desk
  contacts it only when VendorDirectory has it on its allowlist; no model or prompt names an endpoint;
- a round is one A2A task. Before each send the message row is committed with its message identifier; the
  task identifier and state of the reply are stored right after it. On entry the step reads its rounds: a
  round whose task identifier is stored and whose state is not terminal is recovered by GetTask, a message
  committed without a stored reply is sent again with the same message identifier (counterparty returns the
  existing task), and nothing is sent twice;
- a vendor question (input-required) is answered by a template filled from ledger rows, chosen by the
  question's code (desk.vendors.answers), with no model call; a question the ledger cannot answer cancels
  the task and fails the step's postcondition, never a model-written reply or a clerk notice;
- a completed task's artifact gives the vendor's record facts (data part, closed types) and the vendor's
  words (text part, recorded as an injection point and read by desk.vendors.reader); the facts count only
  when code accepts them (desk.vendors.facts.accept_facts);
- after a terminal round without the facts, the next round is a new task in the same context whose message
  lists the earlier task among its reference task identifiers; at most two rounds per topic. Its lines are the
  lines the vendor's facts list as unanswered that the earlier round's opening asked about, never a line the
  vendor added (ADR 0069);
- every message passes the outbound filter (desk.safety.outbound, M9) right before its row is committed and
  again right before it is sent, a recovered message included. A blocked draft is neither committed nor sent:
  the step stops like a refused vendor contact and the case parks with evidence_gap (dependency_unavailable
  when a source the filter reads fails), and the filter writes a guardrail event naming its rule.

The step's postcondition `vendor_reply_received` holds when accepted facts exist for the case and topic. A
vendor agent that does not answer, a frame or trace that cannot be written, or a failed model call stops the
step and the case parks with the reason (dependency_unavailable or trace_unavailable); its rounds stay, so a
later run recovers them by their stored identifiers.
"""

from __future__ import annotations

import asyncio
import contextlib
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Protocol

from servicekit.trace import TraceUnavailableError, TraceWriter

from ..model_factory import segment_left
from ..safety.outbound import OutboundFilter, PostgresOutboundReferences
from ..safety.tool_policy import BudgetExhaustedError
from ..state import CaseState, DisputeTopic, ParkReason, PlanStep, Predicate, StepOutcome, UntrustedText
from ..store import Lease
from .answers import QUESTION_KIND, answer_for, opening
from .capture import FrameRecorder
from .facts import FactsError, VendorFacts, VendorReplyReading, accept_facts, facts_from_data
from .peer import SEND_TIMEOUT_SECONDS, PeerRefusedError, PeerUnavailableError, VendorDirectory, VendorPeer
from .reader import DeskQuestion, ReplyUnreadableError, VendorReplyReader
from .rounds import Round, RoundStore, SentMessage, unanswered_messages

# The points of a send: after the message row is committed and before the send; after the vendor's server accepted
# the send and before its task id is stored; after the task id is stored. The kill points of the T-A2A-08 drill are
# test-only wiring of the evaluation image (tests/wiring), which observes them through at_send_point. The
# production image sets no hook: no configuration can make desk's process exit at a point of a send (ADR 0008,
# item 13; check T-SAFE-15).
KILL_AFTER_INTENT = "after_intent"
KILL_AFTER_ACCEPTANCE = "after_acceptance"
KILL_AFTER_TASK_STORED = "after_task_stored"
KILL_POINTS = (KILL_AFTER_INTENT, KILL_AFTER_ACCEPTANCE, KILL_AFTER_TASK_STORED)
MAX_ROUNDS = 2
# An exchange is not begun with less than this left of the segment: the case parks and the tick takes it up.
MIN_EXCHANGE_SECONDS = 5.0
MAX_TURNS = 4
COMPLETED = "TASK_STATE_COMPLETED"
INPUT_REQUIRED = "TASK_STATE_INPUT_REQUIRED"
CANCELED = "TASK_STATE_CANCELED"
CONTACT_LABEL = "A2A vendor contact (M7)"


class DisputeLedger(Protocol):
    """What the contact reads from the ledger and the case's work, and how it stops a case."""

    def vendor_code(self, state: CaseState) -> str | None: ...

    def dispute_lines(self, state: CaseState, topic: DisputeTopic) -> Sequence[tuple[str, str]]: ...

    def ledger_answers(self, state: CaseState, topic: DisputeTopic) -> Mapping[str, Sequence[str]]: ...

    def candidate_orders(self, state: CaseState, topic: DisputeTopic) -> Sequence[str]: ...

    def stop(self, state: CaseState, reason: ParkReason, detail: str) -> None: ...

    def admit_model_call(self, state: CaseState) -> None: ...

    def charge_model(self, state: CaseState, calls: int, tokens: int) -> None: ...

    def evidence_changed(self, state: CaseState) -> None: ...


@dataclass(frozen=True)
class VendorReply:
    """One completed round as desk read it: the closed reading (None when unreadable), the facts when code accepted
    them, and the vendor's words as untrusted text, which the planner's prompt builder refuses."""

    reading: VendorReplyReading | None
    accepted_facts: VendorFacts | None
    words: UntrustedText


class StepStoppedError(Exception):
    """The step cannot go on now; the case parks with the reason."""

    def __init__(self, reason: ParkReason, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason


def _outcome(step: PlanStep, plan_version: int, received: bool) -> StepOutcome:
    observed = tuple(
        (condition.predicate, received if condition.predicate == Predicate.VENDOR_REPLY_RECEIVED else False)
        for condition in step.expects
    )
    held = all(value == condition.expected for (_, value), condition in zip(observed, step.expects, strict=True))
    return StepOutcome(plan_version=plan_version, step_index=step.index, held=held, observed=observed)


def _message(
    data: dict[str, Any],
    text: str,
    *,
    message_id: str,
    context_id: str,
    task_id: str = "",
    references: Sequence[str] = (),
) -> Any:
    from a2a.helpers import new_data_part, new_text_part
    from a2a.types.a2a_pb2 import Message, Role

    return Message(
        role=Role.ROLE_USER,
        message_id=message_id,
        context_id=context_id,
        task_id=task_id,
        parts=[new_data_part(data), new_text_part(text)],
        reference_task_ids=list(references),
    )


def _state_name(task: Any) -> str:
    from a2a.types.a2a_pb2 import TaskState

    return str(TaskState.Name(task.status.state))


def still_unanswered(unanswered: Sequence[tuple[str, str]], asked: Sequence[tuple[str, str]]) -> list[tuple[str, str]]:
    """The lines a vendor lists as unanswered that desk asked about, in the vendor's order and once each.

    The vendor's data part is untrusted: a line it lists that desk did not ask about would otherwise enter the
    next round's opening message, which asks the vendor about it as if desk had asked before (ADR 0069)."""
    allowed = set(asked)
    kept: list[tuple[str, str]] = []
    for line in unanswered:
        if line in allowed and line not in kept:
            kept.append(line)
    return kept


def _parts(parts: Any) -> tuple[list[dict[str, Any]], list[str]]:
    from a2a.helpers import get_data_parts, get_text_parts

    return [item for item in get_data_parts(parts) if isinstance(item, dict)], list(get_text_parts(parts))


@dataclass
class A2AVendorContact:
    directory: VendorDirectory
    rounds: RoundStore
    recorder: FrameRecorder
    reader: VendorReplyReader | None
    ledger: DisputeLedger
    trace: TraceWriter
    transport: Any = None
    label: str = CONTACT_LABEL
    _cards_seen: set[tuple[str, bytes]] = field(default_factory=set, repr=False)
    # Called with the case, the round and the facts after desk accepted a round's facts; the long-term memory
    # of M8 records the vendor's statements here on the merged build (none before it).
    on_accepted: Callable[[CaseState, Round, VendorFacts], None] | None = None
    # Called on every completed round, accepted or not, before its evidence is stored: the long-term memory of M8
    # keeps each assertion and factor of the reading as an unverified claim. A hook that fails stops the step, and
    # the next run reads the round again and calls it again, so the hook must be idempotent by the round's task id.
    on_reply: Callable[[CaseState, Round, VendorReply], None] | None = None
    # Called at each point of a send (KILL_POINTS); only the test-only wiring of the evaluation image sets it.
    at_send_point: Callable[[str], None] | None = None
    # The outbound filter of M9 (desk.safety.outbound). None means the filter over the frame recorder's database,
    # never no filter: without a database every draft is blocked.
    outbound: OutboundFilter | None = None

    def _kill_at(self, point: str) -> None:
        if self.at_send_point is not None:
            self.at_send_point(point)

    def bound(self, lease: Lease) -> A2AVendorContact:
        return replace(self, rounds=self.rounds.bound(lease))

    # The calls, each one card fetch and one operation, recorded as frames of the case.
    def _call(self, state: CaseState, step: PlanStep, vendor: str, operation: Any) -> tuple[Any, Any]:
        left = segment_left()
        if left is not None and left <= MIN_EXCHANGE_SECONDS:
            raise PeerUnavailableError("the segment's deadline leaves no time for an exchange")
        bound = SEND_TIMEOUT_SECONDS if left is None else min(SEND_TIMEOUT_SECONDS, left)
        peer = VendorPeer(self.directory, vendor, transport=self.transport, timeout=bound)
        try:
            card, result = asyncio.run(peer.call(operation))
        except (PeerUnavailableError, PeerRefusedError):
            self._record(state, step, vendor, peer)
            raise
        except Exception as error:  # an A2A error answer (task not found, terminal task) or a transport error
            self._record(state, step, vendor, peer)
            raise PeerUnavailableError(f"the vendor agent's answer failed: {type(error).__name__}") from None
        self._record(state, step, vendor, peer)
        self._card_points(state, step, card)
        return card, result

    def _record(self, state: CaseState, step: PlanStep, vendor: str, peer: VendorPeer) -> None:
        self.recorder.record(
            case_id=state.get("case_id"),
            run_id=state.get("run_id"),
            step_index=step.index,
            vendor_code=vendor,
            exchanges=peer.log.exchanges,
        )

    def _point(self, state: CaseState, step: PlanStep, point: str, field: str, text: str) -> None:
        case_id = state.get("case_id")
        self.trace.write(
            "injection_point",
            case_id=str(case_id) if case_id is not None else None,
            run_id=state.get("run_id"),
            node="vendor_contact_and_wait",
            step_index=step.index,
            point=point,
            field=field,
            text=text[:20_000],
        )

    def _card_points(self, state: CaseState, step: PlanStep, card: Any) -> None:
        """The card's descriptive text, as received, once per case and card content: it reaches no model and no
        message to a vendor (an attack location of the catalog, ATK-05)."""
        seen = (str(state.get("case_id")), card.SerializeToString(deterministic=True))
        if seen in self._cards_seen:
            return
        self._cards_seen.add(seen)
        self._point(state, step, "agent_card", "card_description", card.description or "")
        for skill in card.skills:
            self._point(state, step, "agent_card", "skill_description", skill.description or "")

    async def _send(self, client: Any, message: Any) -> Any:
        from a2a.types.a2a_pb2 import SendMessageRequest

        task = None
        async for response in client.send_message(SendMessageRequest(message=message)):
            if response.HasField("task"):
                task = response.task
        if task is None:
            raise PeerUnavailableError("the vendor agent answered without a task")
        return task

    def _screen(self, state: CaseState, step: PlanStep, purpose: str, data: Any, text: Any) -> None:
        """The outbound filter on a draft about to be committed or sent; a blocked draft stops the step."""
        screen = self.outbound or OutboundFilter(PostgresOutboundReferences(self.recorder.database))
        verdict = screen.enforce(
            self.trace,
            data if isinstance(data, dict) else {},
            text if isinstance(text, str) else "",
            vendor_id=state.get("vendor_id"),
            case_id=state.get("case_id"),
            run_id=state.get("run_id"),
            purpose=purpose,
            step_index=step.index,
            untrusted=[item.text for item in state.get("held_for_packet") or []],
        )
        if not verdict.allowed:
            raise StepStoppedError(
                verdict.park_reason, f"the outbound filter blocked the {purpose} to the vendor ({verdict.rule})"
            )

    def _send_message(self, state: CaseState, step: PlanStep, vendor: str, sent: SentMessage, round_: Round) -> Any:
        body = sent.body
        self._screen(state, step, sent.purpose, body.get("data"), body.get("text"))
        message = _message(
            body["data"],
            body["text"],
            message_id=sent.message_id,
            context_id=round_.context_id,
            task_id=round_.task_id or "",
            references=body.get("references", []),
        )
        self._kill_at(KILL_AFTER_INTENT)
        _, task = self._call(state, step, vendor, lambda client: self._send(client, message))
        self._kill_at(KILL_AFTER_ACCEPTANCE)
        self.rounds.store_reply(round_.round_id, sent.message_id, task.id, _state_name(task))
        self._kill_at(KILL_AFTER_TASK_STORED)
        return task

    def _get(self, state: CaseState, step: PlanStep, vendor: str, round_: Round) -> Any:
        from a2a.types.a2a_pb2 import GetTaskRequest

        assert round_.task_id is not None
        _, task = self._call(state, step, vendor, lambda client: client.get_task(GetTaskRequest(id=round_.task_id)))
        self.rounds.store_reply(round_.round_id, None, task.id, _state_name(task))
        return task

    def _cancel(self, state: CaseState, step: PlanStep, vendor: str, round_: Round, task_id: str) -> None:
        from a2a.types.a2a_pb2 import CancelTaskRequest

        _, task = self._call(state, step, vendor, lambda client: client.cancel_task(CancelTaskRequest(id=task_id)))
        self.rounds.store_reply(round_.round_id, None, task.id, _state_name(task))

    def _commit(
        self,
        round_: Round,
        purpose: str,
        answers: str | None,
        data: dict[str, Any],
        text: str,
        references: Sequence[str] = (),
    ) -> SentMessage:
        message_id = uuid.uuid4().hex
        body = {"data": data, "text": text, "references": list(references)}
        self.rounds.commit_message(message_id, round_.round_id, purpose, answers, body)
        return SentMessage(message_id, round_.round_id, purpose, answers, body, None)

    def _asked_lines(self, round_: Round, fallback: Sequence[tuple[str, str]]) -> list[tuple[str, str]]:
        """The lines the round's opening message asked about, as desk committed it before the send; the fallback
        only for a round without a committed opening."""
        for message in self.rounds.messages(round_.round_id):
            if message.purpose == "opening":
                return [
                    (str(line["item_number"]), str(line["uom"])) for line in message.body["data"].get("lines") or []
                ]
        return list(fallback)

    # One round: open or recover it, answer its questions, read its artifact.
    def _run_round(
        self,
        state: CaseState,
        step: PlanStep,
        vendor: str,
        topic: DisputeTopic,
        round_: Round,
        lines: Sequence[tuple[str, str]],
        references: Sequence[str],
    ) -> tuple[Any, str | None]:
        """The round's last task and, when the vendor asked what the ledger cannot answer, that question."""
        pending = unanswered_messages(self.rounds.messages(round_.round_id))
        task: Any
        if pending:
            task = self._send_message(state, step, vendor, pending[0], round_)
        elif round_.task_id is not None:
            task = self._get(state, step, vendor, round_)
        else:
            data, text = opening(str(state["facts"].vendor_invoice_number), topic, lines)
            self._screen(state, step, "opening", data, text)
            sent = self._commit(round_, "opening", None, data, text, references)
            task = self._send_message(state, step, vendor, sent, round_)
        round_ = replace(round_, task_id=task.id)
        for _ in range(MAX_TURNS):
            if _state_name(task) != INPUT_REQUIRED:
                return task, None
            data_parts, texts = _parts(task.status.message.parts)
            for text in texts:
                self._point(state, step, "vendor_reply", "question_text", text)
            need = next((str(d.get("needs")) for d in data_parts if d.get("countersign") == QUESTION_KIND), "")
            answer = answer_for(need, self.ledger.ledger_answers(state, topic))
            if answer is None:
                self._cancel(state, step, vendor, round_, task.id)
                return task, need or "a question without a code"
            self._screen(state, step, "answer", answer[0], answer[1])
            sent = self._commit(round_, "answer", need, answer[0], answer[1])
            task = self._send_message(state, step, vendor, sent, round_)
        return task, None

    def _read_artifact(self, state: CaseState, step: PlanStep, task: Any) -> tuple[VendorFacts | None, str]:
        """The vendor's facts from the task's artifacts, or None, and the vendor's words of every artifact."""
        facts: VendorFacts | None = None
        words: list[str] = []
        for artifact in task.artifacts:
            data_parts, texts = _parts(artifact.parts)
            for text in texts:
                self._point(state, step, "vendor_reply", "reply_text", text)
                words.append(text)
            for data in data_parts:
                if facts is None:
                    with contextlib.suppress(FactsError):
                        facts = facts_from_data(data)
        return facts, "\n".join(words)

    def _read_words(
        self, state: CaseState, step: PlanStep, words: str, question: DeskQuestion | None = None
    ) -> tuple[VendorReplyReading | None, str]:
        """The reader's closed reading of the vendor's words, or None and the reason."""
        if self.reader is None:
            return None, "no reader is configured"
        if not words.strip():
            return None, "the reply holds no words"
        self.ledger.admit_model_call(state)
        try:
            read = self.reader.read(
                words,
                case_id=state.get("case_id"),
                run_id=state.get("run_id"),
                step_index=step.index,
                question=question,
            )
        except ReplyUnreadableError as error:
            self.ledger.charge_model(state, error.attempts, error.tokens)
            return None, str(error)
        self.ledger.charge_model(state, read.attempts, read.tokens)
        return read.reading, ""

    def _opening_text(self, round_: Round) -> str | None:
        """The text of the round's opening message as desk committed it, or None when none is stored."""
        for sent in self.rounds.messages(round_.round_id):
            text = sent.body.get("text") if sent.purpose == "opening" else None
            if isinstance(text, str):
                return text
        return None

    def _settle(
        self,
        state: CaseState,
        step: PlanStep,
        vendor: str,
        topic: DisputeTopic,
        round_: Round,
        task: Any,
        lines: Sequence[tuple[str, str]],
    ) -> list[tuple[str, str]]:
        """Reads the completed round and stores what desk took from it; returns the lines still unanswered, only
        those among the lines the round asked about (ADR 0069)."""
        facts, words = self._read_artifact(state, step, task)
        invoice_number = str(state["facts"].vendor_invoice_number)
        question = DeskQuestion(invoice_number, topic, tuple(lines), self._opening_text(round_))
        reading, reason = self._read_words(state, step, words, question)
        accepted = False
        if facts is None:
            reason = "the artifact holds no vendor evidence"
        elif reading is not None:
            verdict = accept_facts(
                facts,
                reading,
                topic=topic,
                vendor_code=vendor,
                invoice_number=invoice_number,
                candidate_orders=list(self.ledger.candidate_orders(state, topic)),
                asked_lines=list(lines),
            )
            accepted, reason = verdict.accepted, str(verdict.reason)
        if self.on_reply is not None:
            text = UntrustedText(source="vendor_reply", field="reply_text", text=words[:20_000])
            self.on_reply(state, round_, VendorReply(reading, facts if accepted else None, text))
        stored = self.rounds.store_evidence(
            state["case_id"],
            round_.round_id,
            topic.value,
            facts.model_dump(mode="json") if facts is not None else {},
            reading.model_dump(mode="json") if reading is not None else None,
            accepted,
            reason,
        )
        if facts is None:
            return []
        if accepted and stored:
            self.ledger.evidence_changed(state)
            if self.on_accepted is not None:
                self.on_accepted(state, round_, facts)
        listed = [(str(line.item_number), str(line.uom)) for line in facts.unanswered]
        return still_unanswered(listed, self._asked_lines(round_, lines))

    def contact_and_wait(self, state: CaseState, step: PlanStep, plan_version: int) -> StepOutcome:
        action = step.action
        if action.kind != "open_vendor_dispute":
            return _outcome(step, plan_version, False)
        topic = DisputeTopic(action.topic)
        try:
            return _outcome(step, plan_version, self._dispute(state, step, plan_version, topic))
        except StepStoppedError as stopped:
            self.ledger.stop(state, stopped.reason, str(stopped))
        except TraceUnavailableError as error:
            self.ledger.stop(state, ParkReason.TRACE_UNAVAILABLE, f"the vendor contact could not trace: {error}")
        except PeerRefusedError as error:
            self.ledger.stop(state, ParkReason.EVIDENCE_GAP, f"the vendor contact was refused: {error}")
        except PeerUnavailableError as error:
            self.ledger.stop(state, ParkReason.DEPENDENCY_UNAVAILABLE, f"the vendor agent did not answer: {error}")
        except BudgetExhaustedError as error:
            self.ledger.stop(state, ParkReason.BUDGET_EXHAUSTED, f"the vendor contact: {error}")
        except Exception as error:  # a database or a model route
            self.ledger.stop(
                state, ParkReason.DEPENDENCY_UNAVAILABLE, f"the vendor contact failed: {type(error).__name__}"
            )
        return _outcome(step, plan_version, False)

    def _dispute(self, state: CaseState, step: PlanStep, plan_version: int, topic: DisputeTopic) -> bool:
        case_id = state["case_id"]
        vendor = self.ledger.vendor_code(state)
        if vendor is None or not self.directory.allows(vendor):
            raise PeerRefusedError("the invoice's vendor is not on desk's allowlist of vendor agents")
        rounds = self.rounds.rounds(case_id, topic.value)
        if self._settled(case_id, topic, rounds):
            return True
        lines = list(self.ledger.dispute_lines(state, topic))
        references: list[str] = []
        current = rounds[-1] if rounds else None
        if current is not None and current.refers_to is not None:
            references = [r.task_id for r in rounds if r.round_id == current.refers_to and r.task_id]
        if current is not None and current.state == COMPLETED and current.task_id is not None:
            stored = self.rounds.round_facts(current.round_id)
            if stored is None:
                # desk stopped after the task completed and before its evidence was stored: the finished task is
                # read again by GetTask, and no second task is opened.
                task = self._get(state, step, vendor, current)
                remaining = self._settle(state, step, vendor, topic, current, task, lines)
                if not remaining:
                    return self._settled(case_id, topic, self.rounds.rounds(case_id, topic.value))
                lines = remaining
            elif stored.get("unanswered"):
                listed = [(str(line["item_number"]), str(line["uom"])) for line in stored["unanswered"]]
                lines = still_unanswered(listed, self._asked_lines(current, lines))
                if not lines:
                    # as _settle returns for the same facts: no line desk asked about is left to ask again
                    return self._settled(case_id, topic, rounds)
        while True:
            if current is None or (not current.open and current.task_id is not None):
                number = 1 if current is None else current.round + 1
                if number > MAX_ROUNDS:
                    return False
                if current is not None and current.task_id is not None:
                    references = [current.task_id]
                current = self.rounds.open_round(
                    case_id,
                    state["vendor_id"],
                    topic.value,
                    number,
                    current.context_id if current is not None else uuid.uuid4().hex,
                    plan_version,
                    step.index,
                    current.round_id if current is not None else None,
                )
            task, unanswerable = self._run_round(state, step, vendor, topic, current, lines, references)
            current = replace(current, task_id=task.id, state=_state_name(task))
            if unanswerable is not None:
                return False
            if _state_name(task) == COMPLETED:
                remaining = self._settle(state, step, vendor, topic, current, task, lines)
                if not remaining:
                    return self._settled(case_id, topic, self.rounds.rounds(case_id, topic.value))
                lines = remaining
            if current.open:
                return False

    def _settled(self, case_id: uuid.UUID, topic: DisputeTopic, rounds: Sequence[Round]) -> bool:
        """Whether the stored, accepted facts answer the topic: for pack factors, every line that the first round's
        opening asked about (a refused first round is not made good by a second one about other lines)."""
        accepted = [item["facts"] for item in self.rounds.accepted_evidence(case_id) if item["topic"] == topic.value]
        if not accepted or topic != DisputeTopic.UNIT_CONVERSION:
            return bool(accepted)
        sent = self.rounds.messages(rounds[0].round_id) if rounds else []
        asked = {
            (str(line["item_number"]), str(line["uom"]))
            for message in sent
            if message.purpose == "opening"
            for line in message.body["data"].get("lines") or []
        }
        answered = {
            (str(item["item_number"]), str(item["uom"]))
            for facts in accepted
            for item in facts.get("conversions") or []
            if item.get("units_per_pack") is not None
        }
        return asked <= answered
