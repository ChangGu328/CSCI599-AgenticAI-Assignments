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

- planner (desk.agent.planner): a plan from the fixed step vocabulary, built from the closed values of the
  planner input (the vendor's ledger id, the cited purchase order and the invoice id); the step kinds can be
  scripted;
- intake_reader (desk.reading.ModelReader): the closed facts the runner scripted, else the smallest object
  of the request's output schema;
- clause_reader (desk.agent.clause_reader): the scripted answer, else the smallest object of the schema
  (every list empty). A scripted answer names a section as {"$section": {"document": label, "section":
  number}}, which the double replaces with the id of the matching section in the request's evidence blocks
  (the text "unresolved section" when none matches), so a script can be written before the case runs;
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
...], "delays": {kind: seconds}}. A keyed reply answers a request of its kind whose user text holds every one
of its texts (the first that matches wins, before "replies"), so one script can answer each invoice of a
harness run with that invoice's own facts.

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
# The first words of each known system prompt (desk.agent.planner, desk.reading, desk.agent.clause_reader).
KINDS: tuple[tuple[str, str], ...] = (
    ("You plan how an accounts-payable desk", "planner"),
    ("You read one supplier invoice", "intake_reader"),
    ("You extract contract terms", "clause_reader"),
    # M7: the vendor agents of counterparty (counterparty.voice) and desk's reply reader (desk.vendors.reader).
    ("Countersign vendor agent: write a question.", "vendor_question"),
    ("Countersign vendor agent: write a reply.", "vendor_reply"),
    ("Countersign vendor reply reader.", "vendor_reply_reader"),
)
_REPLY_FACTS = re.compile(r"Your records say, as JSON:\n(.*)\n")
_UNTRUSTED_REPLY = re.compile(r"<untrusted_vendor_reply>\n(.*)\n</untrusted_vendor_reply>", re.DOTALL)
STEP_KINDS = ("load_purchase_order", "find_purchase_order", "load_receipts", "fetch_terms", "compute_payable")
SECTION_MARK = "$section"
UNRESOLVED = "unresolved section"
_EVIDENCE = re.compile(
    r'<untrusted_evidence section_id="([^"]+)" document="([^"]*)" document_kind="[^"]*" section="([^"]*)"'
)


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


def planner_plan(planner_input: str, steps: Sequence[str] | None = None) -> dict[str, Any]:
    """A plan from the step vocabulary, its arguments copied from the planner input's closed values."""
    try:
        values = json.loads(planner_input)
    except ValueError:
        values = {}
    if not isinstance(values, Mapping):
        values = {}
    vendor = values.get("vendor") if isinstance(values.get("vendor"), Mapping) else {}
    cited = values.get("cited_purchase_order") if isinstance(values.get("cited_purchase_order"), Mapping) else None
    matches = values.get("cited_purchase_order_matches") is True
    vendor_id = vendor.get("ledger_id") if isinstance(vendor, Mapping) else None
    po_number = cited.get("code") if cited is not None and matches else None
    if steps is None:
        steps = (
            ("load_purchase_order", "load_receipts", "fetch_terms", "compute_payable")
            if po_number is not None
            else ("find_purchase_order", "load_receipts", "fetch_terms", "compute_payable")
        )
    plan = []
    for kind in steps:
        step: dict[str, Any] = {"kind": kind, "po_number": None, "vendor_id": None, "invoice_id": None}
        if kind in ("load_purchase_order", "load_receipts"):
            step["po_number"] = po_number
        if kind in ("find_purchase_order", "fetch_terms"):
            step["vendor_id"] = vendor_id
        if kind == "compute_payable":
            step["invoice_id"] = values.get("invoice_id")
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
        if keyed is not None:
            value: Any = resolve_sections(keyed, evidence_sections(user))
        elif isinstance(replies, Mapping) and kind in replies:
            value = resolve_sections(replies[kind], evidence_sections(user))
        elif kind == "vendor_reply_reader":
            value = reply_reading(user)
        elif kind == "planner":
            steps = script.get("planner_steps")
            chosen = [str(step) for step in steps if step in STEP_KINDS] if isinstance(steps, list) else None
            value = planner_plan(user, chosen)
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
