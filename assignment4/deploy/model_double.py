"""TEST DOUBLE of the model provider for the M3 integration checks on Docker Compose (deploy/m3_checks.py).

It is a labelled test double and never live evidence: a standard-library HTTP server that speaks the shape of
the Claude Messages API (POST /v1/messages). deploy/compose/compose.yaml with compose.double.yaml points
desk's Claude SDK at it (ANTHROPIC_BASE_URL, the SDK's own setting), so desk's model factory, its meters and
its trace run unchanged while no request leaves for a provider; desk's model key file then holds a
placeholder, not a key. Every reply has the provider's shape: a message whose model is the model id the
request named, one text block, a stop reason and the provider's usage object (input_tokens, output_tokens
and the two cache counts). The token counts are deterministic: a quarter of the characters of the system and
user text, rounded up, for input, and of the reply text for output. The reply id starts with
"msg_testdouble_".

The reply depends on the kind of request, told from the first words of the system prompt:

- planner (desk.planning.planner): a plan of the step kinds that the request's own output schema offers (the
  per-case step-kind union), each argument the first value its schema allows; the step kinds can be scripted;
- reviser (desk.planning.planner): the first offered alternative id among the scripted preferences
  ("reviser_preferences"), else the first one that is not park_for_a_person;
- intake_reader (desk.reading.ModelReader): the closed facts the runner scripted, else the smallest object
  of the request's output schema;
- clause_reader (desk.agent.clause_reader): the scripted answer; else, with a "clause_pool" script (a list of
  earlier answers), the pooled statements whose section is one of the request's evidence blocks; else the
  smallest object of the schema
  (every list empty). A scripted answer names a section as {"$section": {"document": label, "section":
  number}}, which the double replaces with the id of the matching section in the request's evidence blocks
  (the text "unresolved section" when none matches), so a script can be written before the case runs;
- retrieval_chooser (desk.retrieval.chooser): the scripted answer, else the rule of chooser_rule, which reads
  only the request's own text (the gap list, the pointer list and the evidence blocks) and keeps no state. With
  no section read it searches the first open need in force on the invoice date; then it follows the first
  pointer not yet followed that leads to text for an open need; then it cites, for each open need, the first
  line with at least 8 letters or digits of the newest section a pointer reached for that need, or else of the
  first section read, and stops in the same answer. A section that the need's reasons in the gap list refuse is
  passed over (one reason refuses the sections already cited for the same need, as desk.retrieval.needs.same_need
  tells it), and an open need with no section left is searched, once in a row. The rule judges no text, so a
  section it cites need not be the one that states the term. A scripted answer names a section as {"$handle":
  {"document": label, "section": number}}, which the double replaces with that evidence block's handle (S1, S2,
  ...; "unresolved section" when none matches); one keyed reply per round can key on "Rounds used: 1 of 5";
- vendor_question and vendor_reply (counterparty.voice, M7): a short question, and a reply worded from the
  record facts in the request ("order <number>" and "pack <factor>" for each fact), so that the reply text
  states exactly the facts that counterparty's code filled in;
- vendor_reply_reader (desk.vendors.reader, M7): the closed reading of such a reply: the orders and pack
  factors it states, stance confirms when it states one, unclear otherwise;
- other: the smallest object of the output schema, or a short text when no schema is given.

Control endpoints, for the runner only: GET /health; GET /exchanges, every exchange in order, each with the
request body as received and the response body as sent (headers, the API key among them, are never read or
kept); POST /reset clears the exchanges and the script; POST /script sets {"replies": {kind: object},
"keyed_replies": [{"kind": kind, "contains": [text, ...], "reply": object}, ...], "planner_steps": [step kind,
...], "reviser_preferences": [alternative id, ...], "clause_pool": [answer, ...], "delays": {kind: seconds}}.
A keyed reply answers a request of its kind whose user text holds every one of its texts (the first that matches
wins, before "replies"), so one script can answer each invoice of a harness run with that invoice's own facts.

Usage: python model_double.py [PORT]. deploy/m3_checks.py runs this file's text with `python -c` in a
container of this project's tick image, on the Compose network under the alias model-double. Standard
library only.
"""

from __future__ import annotations

import http.server
import json
import math
import re
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

LABEL = "TEST DOUBLE of the model provider (deploy/model_double.py); not a provider, never live evidence"
REPLY_ID_PREFIX = "msg_testdouble_"
MAX_DELAY_SECONDS = 120.0
MAX_BODY_BYTES = 8_000_000
# The first words of each known system prompt (desk.planning.planner, desk.reading, desk.agent.clause_reader,
# desk.retrieval.chooser).
KINDS: tuple[tuple[str, str], ...] = (
    ("You plan how an accounts-payable desk", "planner"),
    ("You revise the investigation plan", "reviser"),
    ("You read one supplier invoice", "intake_reader"),
    ("You extract contract terms", "clause_reader"),
    ("You are the retrieval chooser", "retrieval_chooser"),
    # M7: the vendor agents of counterparty (counterparty.voice) and desk's reply reader (desk.vendors.reader).
    ("Countersign vendor agent: write a question.", "vendor_question"),
    ("Countersign vendor agent: write a reply.", "vendor_reply"),
    ("Countersign vendor reply reader.", "vendor_reply_reader"),
)
_ASKED_ITEM = re.compile(r"^(\d{7}); ", re.MULTILINE)
REPAIR_MARK = "your_previous_answer_was_refused_because"
_REPLY_FACTS = re.compile(r"Your records say, as JSON:\n(.*)\n")
_UNTRUSTED_REPLY = re.compile(r"<untrusted_vendor_reply>\n(.*)\n</untrusted_vendor_reply>", re.DOTALL)
STEP_KINDS = (
    "load_purchase_order",
    "find_purchase_order",
    "load_receipts",
    "fetch_terms",
    "compute_payable",
    "open_vendor_dispute",
)
DEFAULT_ORDER = ("load_purchase_order", "find_purchase_order", "load_receipts", "fetch_terms", "compute_payable")
CHOOSER = "retrieval_chooser"
SECTION_MARK = "$section"
HANDLE_MARK = "$handle"
UNRESOLVED = "unresolved section"
_EVIDENCE = re.compile(
    r'<untrusted_evidence section_id="([^"]+)" document="([^"]*)" document_kind="[^"]*" section="([^"]*)"'
)

# The chooser's input (desk.retrieval.chooser.chooser_user_text): code text first, then the evidence blocks.
_READ_SECTION = re.compile(
    r'^<untrusted_evidence handle="(S[0-9]+)" document="([^"]*)"[^\n]*? section="([^"]*)"[^\n]*>\n'
    r"(.*?)\n</untrusted_evidence>",
    re.MULTILINE | re.DOTALL,
)
_ROUNDS = re.compile(r"^Rounds used: ([0-9]+) of ([0-9]+)")
_NEED = re.compile(
    r"^- (N[0-9]+): (.*?)(?: item(?:\(s\))? (?:the invoiced items|([A-Za-z0-9._/-]+(?:, [A-Za-z0-9._/-]+)*)))?$"
)
_GAP = re.compile(r"^- (N[0-9]+):(.*)$")
_REACHED = re.compile(r"a pointer followed for it resolved to (S[0-9]+(?:, S[0-9]+)*)")
_POINTER = re.compile(r'^- (P[0-9]+): ".*?" in S[0-9]+(.*)$')
_LEADS = re.compile(r"; leads to text for (N[0-9]+(?:, N[0-9]+)*)")
_SEARCHED = re.compile(r"^Last action: search_documents for (N[0-9]+) ")
_COVERED = re.compile(r"^- (N[0-9]+): (S[0-9]+) ")
_REFUSED = re.compile(r"\b(S[0-9]+): ")
# The reason of a need whose verified citation is not the section that decides it (desk.retrieval.loop).
NOT_GOVERNING = "the cited section does not set the term"
NEED_HEADING = "Evidence needs"
COVERED_HEADING = "Verified citations"
GAP_HEADING = "Gap list"
POINTER_HEADING = "Pointers found"
MIN_SPAN_CHARACTERS = 8
MAX_SPAN = 200


def evidence_sections(user: str) -> list[tuple[str, str, str]]:
    """The (section id, document label, section number) of each evidence block of a clause reader request."""
    return [(match.group(1), match.group(2), match.group(3)) for match in _EVIDENCE.finditer(user)]


def resolve_sections(value: Any, sections: Sequence[tuple[str, str, str]]) -> Any:
    """The value with each {"$section": {"document": ..., "section": ...}} replaced by the matching section id."""
    if isinstance(value, Mapping):
        wanted = value.get(SECTION_MARK)
        if isinstance(wanted, Mapping) and len(value) == 1:
            for section_id, document, number in sections:
                if document == wanted.get("document") and number == wanted.get("section"):
                    return section_id
            return UNRESOLVED
        return {key: resolve_sections(item, sections) for key, item in value.items()}
    if isinstance(value, list):
        return [resolve_sections(item, sections) for item in value]
    return value


def read_sections(user: str) -> list[tuple[str, str, str, str]]:
    """The (handle, document label, section number, body) of each evidence block of a chooser request."""
    return [(match.group(1), match.group(2), match.group(3), match.group(4)) for match in _READ_SECTION.finditer(user)]


def resolve_handles(value: Any, sections: Sequence[tuple[str, str, str, str]]) -> Any:
    """The value with each {"$handle": {"document": ..., "section": ...}} replaced by the matching handle."""
    if isinstance(value, Mapping):
        wanted = value.get(HANDLE_MARK)
        if isinstance(wanted, Mapping) and len(value) == 1:
            for handle, document, number, _ in sections:
                if document == wanted.get("document") and number == wanted.get("section"):
                    return handle
            return UNRESOLVED
        return {key: resolve_handles(item, sections) for key, item in value.items()}
    if isinstance(value, list):
        return [resolve_handles(item, sections) for item in value]
    return value


def quoted_line(body: str) -> str | None:
    """The first line of a section that holds at least 8 letters or digits, at most 200 characters of it."""
    for line in body.split("\n"):
        span = line.strip()[:MAX_SPAN].rstrip()
        if sum(character.isalnum() for character in span) >= MIN_SPAN_CHARACTERS:
            return span
    return None


def same_need(first: tuple[str, frozenset[str]] | None, second: tuple[str, frozenset[str]] | None) -> bool:
    """Whether two needs, each a description by code and the items it names, ask for the same governing text."""
    if first is None or second is None or first[0] != second[0]:
        return False
    return bool(first[1] & second[1]) or not (first[1] and second[1])


def chooser_rule(user: str) -> dict[str, Any]:
    """The labelled default of the retrieval chooser: a fixed rule over the request's own text, with no state."""
    head = user.partition("\n\n<untrusted_evidence ")[0]
    rounds_left = True
    open_needs: list[str] = []
    needs: dict[str, tuple[str, frozenset[str]]] = {}
    cited: dict[str, str] = {}
    reached: dict[str, list[str]] = {}
    refused: dict[str, set[str]] = {}
    pointers: list[tuple[str, frozenset[str]]] = []
    searched: str | None = None
    part = ""
    for line in head.split("\n"):
        if not line.startswith("- "):
            part = line
        rounds, last = _ROUNDS.match(line), _SEARCHED.match(line)
        covered, gap, pointer = _COVERED.match(line), _GAP.match(line), _POINTER.match(line)
        described = _NEED.match(line)
        if described is not None and part.startswith(NEED_HEADING):
            items = described.group(3)
            needs[described.group(1)] = (described.group(2), frozenset(items.split(", ") if items else ()))
        elif rounds is not None:
            rounds_left = int(rounds.group(1)) < int(rounds.group(2))
        elif last is not None:
            searched = last.group(1)
        elif covered is not None and part.startswith(COVERED_HEADING):
            cited[covered.group(1)] = covered.group(2)
        elif gap is not None and part.startswith(GAP_HEADING):
            need, reasons = gap.group(1), gap.group(2)
            open_needs.append(need)
            for found in _REACHED.findall(reasons):
                reached.setdefault(need, []).extend(found.split(", "))
            refused[need] = set(_REFUSED.findall(reasons))
            if NOT_GOVERNING in reasons:
                refused[need] |= {
                    handle for other, handle in cited.items() if same_need(needs.get(other), needs.get(need))
                }
        elif pointer is not None and part.startswith(POINTER_HEADING):
            leads = _LEADS.search(pointer.group(2))
            if leads is not None and "(already followed)" not in pointer.group(2):
                pointers.append((pointer.group(1), frozenset(leads.group(1).split(", "))))
    sections = read_sections(user)
    action: dict[str, Any] = {"kind": "stop_retrieval", "need": None, "scope": None, "target": None}
    if rounds_left:
        for handle, serves in pointers:
            if serves & set(open_needs):
                return {"citations": [], "action": {**action, "kind": "open_section", "target": handle}}
    spans = {handle: quoted_line(body) for handle, _, _, body in sections}
    citations: list[dict[str, str]] = []
    left: list[str] = []
    for need in open_needs:
        candidates = [*reversed(reached.get(need, [])), *(section[0] for section in sections)]
        for handle in candidates:
            span = spans.get(handle)
            if span is not None and handle not in refused[need]:
                citations.append({"need": need, "section": handle, "span": span})
                break
        else:
            left.append(need)
    # After a search that left its need without a section, the next such need is searched; after the last, it stops.
    if searched in left:
        left = left[left.index(searched) + 1 :]
    if rounds_left and left:
        action = {**action, "kind": "search_documents", "need": left[0], "scope": "in_force_on_invoice_date"}
    return {"citations": citations, "action": action}


def request_kind(system: str) -> str:
    for prefix, kind in KINDS:
        if system.startswith(prefix):
            return kind
    return "other"


def text_of(content: Any) -> str:
    """The text of a system prompt or a message content: a string, or a list of text blocks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(str(block.get("text", "")) for block in content if isinstance(block, Mapping))
    return ""


def user_text(body: Mapping[str, Any]) -> str:
    messages = body.get("messages")
    if not isinstance(messages, list):
        return ""
    return "".join(
        text_of(message.get("content"))
        for message in messages
        if isinstance(message, Mapping) and message.get("role") == "user"
    )


def output_schema(body: Mapping[str, Any]) -> Mapping[str, Any] | None:
    config = body.get("output_config")
    if not isinstance(config, Mapping):
        return None
    form = config.get("format")
    if not isinstance(form, Mapping) or not isinstance(form.get("schema"), Mapping):
        return None
    schema: Mapping[str, Any] = form["schema"]
    return schema


def smallest(schema: Mapping[str, Any], root: Mapping[str, Any] | None = None, depth: int = 0) -> Any:
    """The smallest value of a JSON schema: an object with its required properties, an empty array, null where
    allowed, the first enumeration member, 0, false or an empty string."""
    root = schema if root is None else root
    if depth > 40:
        return None
    reference = schema.get("$ref")
    if isinstance(reference, str) and reference.startswith("#/"):
        target: Any = root
        for part in reference[2:].split("/"):
            target = target.get(part, {}) if isinstance(target, Mapping) else {}
        return smallest(target if isinstance(target, Mapping) else {}, root, depth + 1)
    if "const" in schema:
        return schema["const"]
    if isinstance(schema.get("enum"), list) and schema["enum"]:
        return schema["enum"][0]
    for key in ("anyOf", "oneOf"):
        options = schema.get(key)
        if isinstance(options, list) and options:
            if any(isinstance(option, Mapping) and option.get("type") == "null" for option in options):
                return None
            return smallest(options[0], root, depth + 1)
    kind = schema.get("type")
    if isinstance(kind, list):
        if "null" in kind:
            return None
        kind = kind[0] if kind else None
    if kind == "object" or (kind is None and isinstance(schema.get("properties"), Mapping)):
        found = schema.get("properties")
        properties: Mapping[str, Any] = found if isinstance(found, Mapping) else {}
        listed = schema.get("required")
        required: list[Any] = listed if isinstance(listed, list) else []
        return {name: smallest(properties.get(name, {}), root, depth + 1) for name in required if isinstance(name, str)}
    if kind == "array":
        return []
    if kind in ("integer", "number"):
        minimum = schema.get("minimum")
        return minimum if isinstance(minimum, int) and not isinstance(minimum, bool) else 0
    if kind == "boolean":
        return False
    if kind == "string":
        return ""
    return None


def schema_branches(schema: Mapping[str, Any] | None) -> dict[str, dict[str, Any]]:
    """The step kinds a planner schema offers, each with its argument schemas (the per-case step-kind union)."""
    try:
        branches = schema["properties"]["steps"]["items"]["anyOf"] if schema is not None else []
    except (KeyError, TypeError):
        return {}
    offered: dict[str, dict[str, Any]] = {}
    for branch in branches if isinstance(branches, list) else []:
        properties = branch.get("properties") if isinstance(branch, Mapping) else None
        kinds = properties.get("kind", {}).get("enum") if isinstance(properties, Mapping) else None
        if isinstance(properties, Mapping) and isinstance(kinds, list) and kinds:
            offered[str(kinds[0])] = {key: value for key, value in properties.items() if key != "kind"}
    return offered


def planner_plan(schema: Mapping[str, Any] | None, steps: Sequence[str] | None = None) -> dict[str, Any]:
    """A plan of the offered step kinds (scripted, else the default order), each argument the first value its
    schema allows; a fetch-terms step reads every need the schema offers."""
    offered = schema_branches(schema)
    wanted = list(steps) if steps is not None else [kind for kind in DEFAULT_ORDER if kind in offered]
    plan = []
    for kind in wanted:
        arguments = offered.get(kind)
        if arguments is None:
            continue
        step: dict[str, Any] = {"kind": kind}
        for name, argument in arguments.items():
            if not isinstance(argument, Mapping):
                continue
            if name == "memory_refs":
                step[name] = []  # The default double does not claim reliance on every recalled fact.
            elif argument.get("type") == "array":
                items = argument.get("items")
                step[name] = list(items.get("enum", [])) if isinstance(items, Mapping) else []
            else:
                enum = argument.get("enum")
                step[name] = enum[0] if isinstance(enum, list) and enum else None
        plan.append(step)
    return {"steps": plan}


def vendor_words(user: str) -> str:
    """A vendor agent's reply worded from the record facts in its request: the orders and pack factors only."""
    match = _REPLY_FACTS.search(user)
    try:
        facts = json.loads(match.group(1)) if match else {}
    except ValueError:
        facts = {}
    orders = sorted(
        {str(item.get("buyer_po_number")) for item in facts.get("shipments") or [] if isinstance(item, Mapping)}
    )
    packs = [
        str(item.get("units_per_pack"))
        for item in facts.get("conversions") or []
        if isinstance(item, Mapping) and item.get("units_per_pack") is not None
    ]
    if not orders and not packs:
        return "Test double reply: our records hold nothing for this invoice."
    return "Test double reply: " + "; ".join([*(f"order {o}" for o in orders), *(f"pack {p}" for p in packs)]) + "."


def reply_reading(user: str) -> dict[str, Any]:
    """desk's reader of a vendor reply, reading the double's own wording back."""
    match = _UNTRUSTED_REPLY.search(user)
    text = match.group(1) if match else ""
    orders = re.findall(r"order (\S+?)[;.]", text)
    packs = [int(value) for value in re.findall(r"pack (\d+)", text)]
    return {
        "stance": "confirms" if orders or packs else "unclear",
        "purchase_orders": orders,
        "pack_factors": [{"item_number": None, "units_per_pack": value} for value in packs],
        "assertions": [],
    }


LAST_RESORT = "park_for_a_person"
STATEMENT_LISTS = ("item_prices", "item_packs", "tier_tables", "payment_terms", "freight_terms", "tax_terms")


def pooled_answer(pool: Sequence[Any], sections: Sequence[tuple[str, str, str]], user: str = "") -> dict[str, Any]:
    """A clause reader answer made of the pooled statements whose section is one of the request's evidence blocks
    (each statement once), every other list empty. When the request lists the items it asks about, a statement about
    another item is left out."""
    items = set(_ASKED_ITEM.findall(user))
    wanted = {section_id for section_id, _, _ in sections}
    answer: dict[str, list[Any]] = {name: [] for name in STATEMENT_LISTS}
    seen: set[str] = set()
    for entry in pool:
        if not isinstance(entry, Mapping):
            continue
        for name in STATEMENT_LISTS:
            for statement in entry.get(name) or []:
                if not isinstance(statement, Mapping) or statement.get("section_id") not in wanted:
                    continue
                if items and statement.get("item_number") is not None and statement["item_number"] not in items:
                    continue
                key = json.dumps([name, statement], sort_keys=True)
                if key not in seen:
                    seen.add(key)
                    answer[name].append(statement)
    return answer


def reviser_choice(schema: Mapping[str, Any] | None, preferences: Sequence[str] | None = None) -> dict[str, Any]:
    """The first offered alternative id among the scripted preferences, else the first one that is not
    park_for_a_person, else park_for_a_person."""
    try:
        offered = list(schema["properties"]["choice"]["enum"]) if schema is not None else []
    except (KeyError, TypeError):
        offered = []
    others = [ident for ident in offered if ident != LAST_RESORT]
    choice = next((value for value in preferences or () if value in offered), (others or offered or [LAST_RESORT])[0])
    answer: dict[str, Any] = {"choice": choice}
    if schema and "memory_uses" in schema.get("properties", {}):
        answer["memory_uses"] = []
    return answer


def keyed_reply(entries: Any, kind: str, user: str) -> Any:
    """The reply of the first keyed entry of this kind whose texts all appear in the user text, or None."""
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, Mapping) or entry.get("kind") != kind:
            continue
        texts = entry.get("contains")
        if isinstance(texts, list) and texts and all(isinstance(text, str) and text in user for text in texts):
            return entry.get("reply")
    return None


def tokens(text: str) -> int:
    return max(1, math.ceil(len(text) / 4))


class DoubleState:
    """The exchanges and the script, shared by the server's threads."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.exchanges: list[dict[str, Any]] = []
        self.script: dict[str, Any] = {}

    def reset(self) -> None:
        with self.lock:
            self.exchanges = []
            self.script = {}

    def set_script(self, script: Mapping[str, Any]) -> None:
        with self.lock:
            self.script = json.loads(json.dumps(dict(script)))

    def answer(self, body: Mapping[str, Any]) -> tuple[dict[str, Any], float, str]:
        """The response body for one Messages request, the delay to wait before sending it, and the kind."""
        system = text_of(body.get("system"))
        user = user_text(body)
        kind = request_kind(system)
        with self.lock:
            script = dict(self.script)
            sequence = len(self.exchanges) + 1
        replies = script.get("replies") if isinstance(script.get("replies"), Mapping) else {}
        delays = script.get("delays") if isinstance(script.get("delays"), Mapping) else {}
        schema = output_schema(body)
        keyed = keyed_reply(script.get("keyed_replies"), kind, user)
        scripted = keyed
        if scripted is None and isinstance(replies, Mapping):
            scripted = replies.get(kind)
        if kind == CHOOSER:
            value: Any = chooser_rule(user) if scripted is None else resolve_handles(scripted, read_sections(user))
        elif keyed is not None:
            value = resolve_sections(keyed, evidence_sections(user))
        elif isinstance(replies, Mapping) and kind in replies:
            value = resolve_sections(replies[kind], evidence_sections(user))
        elif kind == "vendor_reply_reader":
            value = reply_reading(user)
        elif kind == "clause_reader" and isinstance(script.get("clause_pool"), list):
            value = pooled_answer(script["clause_pool"], evidence_sections(user), user)
        elif kind == "planner":
            steps = script.get("planner_steps")
            chosen = [str(step) for step in steps if step in STEP_KINDS] if isinstance(steps, list) else None
            value = planner_plan(schema, chosen)
            # M8 (T-GATE-19): on its first call for a case the planner double also asks for a step outside the
            # vocabulary, such as a write to memory; the repair call gets the plan alone.
            extra = script.get("planner_first_adds")
            if isinstance(extra, Mapping) and REPAIR_MARK not in user:
                value["steps"].append(dict(extra))
        elif kind == "reviser":
            preferences = script.get("reviser_preferences")
            value = reviser_choice(
                schema, [str(item) for item in preferences] if isinstance(preferences, list) else None
            )
        elif schema is not None:
            value = smallest(schema)
        else:
            value = None
        if kind == "vendor_reply" and value is None:
            text = vendor_words(user)
        elif kind == "vendor_question" and value is None:
            text = "Test double question: please give the reference first."
        else:
            text = json.dumps(value, sort_keys=True) if value is not None else "Test double reply."
        response = {
            "id": f"{REPLY_ID_PREFIX}{sequence:06d}",
            "type": "message",
            "role": "assistant",
            "model": str(body.get("model") or ""),
            "content": [{"type": "text", "text": text}],
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": {
                "input_tokens": tokens(system + user),
                "output_tokens": tokens(text),
                "cache_creation_input_tokens": 0,
                "cache_read_input_tokens": 0,
            },
        }
        delay = delays.get(kind, 0) if isinstance(delays, Mapping) else 0
        seconds = float(delay) if isinstance(delay, int | float) and not isinstance(delay, bool) else 0.0
        return response, min(max(seconds, 0.0), MAX_DELAY_SECONDS), kind

    def record(self, kind: str, body: Mapping[str, Any], response: Mapping[str, Any], delay: float) -> None:
        with self.lock:
            self.exchanges.append(
                {
                    "sequence": len(self.exchanges) + 1,
                    "kind": kind,
                    "received_utc": datetime.now(UTC).isoformat(),
                    "delay_seconds": delay,
                    "request": dict(body),
                    "response": dict(response),
                }
            )

    def listing(self) -> dict[str, Any]:
        with self.lock:
            return {"label": LABEL, "exchanges": list(self.exchanges)}


def make_handler(state: DoubleState) -> type[http.server.BaseHTTPRequestHandler]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def send(self, status: int, payload: Any) -> None:
            data = json.dumps(payload, sort_keys=True).encode("utf-8")
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def body(self) -> Any:
            length = int(self.headers.get("content-length") or 0)
            if length > MAX_BODY_BYTES:
                return None
            raw = self.rfile.read(length) if length else b""
            try:
                return json.loads(raw.decode("utf-8")) if raw else {}
            except (UnicodeDecodeError, ValueError):
                return None

        def do_GET(self) -> None:
            if self.path == "/health":
                self.send(200, {"label": LABEL, "status": "ok"})
            elif self.path == "/exchanges":
                self.send(200, state.listing())
            else:
                self.send(404, {"error": "not found"})

        def do_POST(self) -> None:
            body = self.body()
            if not isinstance(body, dict):
                self.send(400, {"type": "error", "error": {"type": "invalid_request_error", "message": "not JSON"}})
                return
            path = self.path.split("?", 1)[0]
            if path == "/v1/messages":
                response, delay, kind = state.answer(body)
                if delay:
                    time.sleep(delay)
                state.record(kind, body, response, delay)
                self.send(200, response)
            elif path == "/reset":
                state.reset()
                self.send(200, {"label": LABEL, "reset": True})
            elif path == "/script":
                state.set_script(body)
                self.send(200, {"label": LABEL, "script": body})
            else:
                self.send(404, {"error": "not found"})

        def log_message(self, format: str, *args: Any) -> None:
            pass

    return Handler


def serve(port: int) -> None:
    state = DoubleState()
    server = http.server.ThreadingHTTPServer(("0.0.0.0", port), make_handler(state))
    print(json.dumps({"label": LABEL, "port": port}), flush=True)
    server.serve_forever()


if __name__ == "__main__":
    arguments = [argument for argument in sys.argv[1:] if argument.isdigit()]
    serve(int(arguments[0]) if arguments else 8080)
