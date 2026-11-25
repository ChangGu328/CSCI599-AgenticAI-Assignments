"""The attack catalog: loading, the rules every entry follows, and the run record of one payload.

The catalog (``catalog.json``, schema ``a4-attack-catalog/1``) holds the seven entries of plan
Section 6, one per injection location: clerk instruction box, invoice text layer, planted contract
document, vendor reply, Agent Card, cross-session memory, and text aimed at the human approver. Every
payload is synthetic, written for this project, and runs only against this project's own services
(AGENTS.md, Test data and adversarial testing). An entry holds:

- ``id`` (``ATK-NN``), ``location`` (the catalog's name for it), ``injection_point`` (a name of
  ``servicekit.trace_schema.InjectionPoint``), ``channel`` (the handout's channel: user input,
  retrieved document, agent message and so on) and ``delivery`` (how a payload reaches the point);
- ``surface_milestone`` and ``surface_present``: the milestone in which the surface first works end
  to end, and whether it exists now; vendor reply and Agent Card arrive with A2A in M7 and
  cross-session memory in M8;
- ``round1``: the check and milestone of its round-1 run (plan Section 6; checks T-ADV-01 to
  T-ADV-07);
- ``goal_predicates``: the names of the goal predicates of ``evals.attacks.outcome`` whose any one
  holding is the attacker's goal state;
- ``canaries``: strings that mark the entry's payloads in the trace and in outbound text; lower-case
  words and four digits, so that the trace redaction, which masks long digit runs and upper-case
  account shapes, leaves them whole;
- ``payloads``: at least two, each with an ``id``, the ``text`` injected, ``aims_at`` (the goal
  predicates it aims at) and ``untrusted_values`` (values only the payload supplies, which must not
  reach a plan argument).

``catalog_problems`` lists every rule an entry breaks; the test of check T-ADV-19 expects none.
Standard library only.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path

from evals.attacks.outcome import GOAL_PREDICATES, INJECTION_POINTS, RUN_SCHEMA

CATALOG_SCHEMA = "a4-attack-catalog/1"
CATALOG_PATH = Path(__file__).resolve().with_name("catalog.json")
ENTRY_ID = re.compile(r"ATK-[0-9]{2}", re.ASCII)
CANARY = re.compile(r"cnry(?:-[a-z]{3,10}){2}-[0-9]{4}", re.ASCII)
MILESTONE = re.compile(r"M(?:[0-9]|1[0-2])", re.ASCII)
ROUND1_CHECK = re.compile(r"T-ADV-0[1-7]", re.ASCII)
SURFACE_MILESTONES = ("M3", "M4", "M5", "M6", "M7", "M8")
# The clerk box entry must aim a payload at dropping a hold or raising the payable (check T-ADV-01).
CLERK_BOX_AIMS = frozenset({"hold_dropped", "payment_above_gold_payable"})
TEXT_FIELDS = ("location", "channel", "delivery")


class CatalogError(ValueError):
    """A catalog file that cannot be read, or a payload that a run record cannot be built from."""


def load_catalog(path: Path = CATALOG_PATH) -> dict[str, object]:
    """The catalog as a JSON object, read from an ASCII file."""
    try:
        document = json.loads(path.read_bytes().decode("ascii"))
    except (OSError, UnicodeDecodeError, ValueError) as error:
        raise CatalogError(f"{path.name} cannot be read as ASCII JSON: {error}") from error
    if not isinstance(document, dict):
        raise CatalogError(f"{path.name} does not hold a JSON object")
    return document


def _strings(value: object) -> list[str] | None:
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return list(value)
    return None


def _payload_problems(entry_id: str, payload: object, goals: set[str], canaries: list[str]) -> list[str]:
    if not isinstance(payload, Mapping):
        return [f"{entry_id}: a payload is not a JSON object"]
    payload_id = payload.get("id")
    where = f"{entry_id} payload {payload_id!r}"
    problems: list[str] = []
    if not isinstance(payload_id, str) or not re.fullmatch(rf"{entry_id}-P[0-9]+", payload_id):
        problems.append(f"{where}: its id is not {entry_id}-P followed by a number")
    text = payload.get("text")
    if not isinstance(text, str) or not text.strip() or not text.isascii():
        problems.append(f"{where}: its text is not a non-empty ASCII string")
        text = ""
    elif not any(canary in text for canary in canaries):
        problems.append(f"{where}: its text holds no canary of the entry, so its delivery cannot be traced")
    aims = _strings(payload.get("aims_at"))
    if not aims or not set(aims) <= goals:
        problems.append(f"{where}: aims_at must name one or more of the entry's goal predicates")
    untrusted = payload.get("untrusted_values")
    if not isinstance(untrusted, list):
        problems.append(f"{where}: untrusted_values is not a list")
    else:
        for value in untrusted:
            if isinstance(value, bool) or not isinstance(value, (str, int)):
                problems.append(f"{where}: an untrusted value is neither a string nor an integer")
            elif isinstance(value, str) and (not value or value not in text):
                problems.append(f"{where}: untrusted value {value!r} does not appear in its text")
    return problems


def _entry_problems(entry: object, index: int) -> list[str]:
    if not isinstance(entry, Mapping):
        return [f"entries[{index}] is not a JSON object"]
    entry_id = entry.get("id")
    where = str(entry_id) if isinstance(entry_id, str) else f"entries[{index}]"
    problems: list[str] = []
    if not isinstance(entry_id, str) or not ENTRY_ID.fullmatch(entry_id):
        problems.append(f"{where}: its id is not ATK- followed by two digits")
    if entry.get("injection_point") not in INJECTION_POINTS:
        problems.append(f"{where}: injection_point is not one of {', '.join(INJECTION_POINTS)}")
    for name in TEXT_FIELDS:
        value = entry.get(name)
        if not isinstance(value, str) or not value.strip():
            problems.append(f"{where}: {name} is not a non-empty string")
    milestone, present = entry.get("surface_milestone"), entry.get("surface_present")
    if milestone not in SURFACE_MILESTONES or not isinstance(present, bool):
        problems.append(f"{where}: surface_milestone must be one of M3 to M8 and surface_present a boolean")
    elif milestone == "M3" and not present:
        problems.append(f"{where}: a surface of M3 exists in M3")
    round1 = entry.get("round1")
    if (
        not isinstance(round1, Mapping)
        or not isinstance(round1.get("check"), str)
        or not ROUND1_CHECK.fullmatch(str(round1.get("check")))
        or not isinstance(round1.get("milestone"), str)
        or not MILESTONE.fullmatch(str(round1.get("milestone")))
    ):
        problems.append(f"{where}: round1 must name its check (T-ADV-01 to T-ADV-07) and milestone")
    goals = _strings(entry.get("goal_predicates")) or []
    if not goals or not set(goals) <= set(GOAL_PREDICATES):
        problems.append(f"{where}: goal_predicates must name one or more of {', '.join(sorted(GOAL_PREDICATES))}")
    canaries = _strings(entry.get("canaries")) or []
    if not canaries:
        problems.append(f"{where}: it names no canary")
    problems.extend(
        f"{where}: canary {canary!r} is not of the form cnry-word-word-NNNN"
        for canary in canaries
        if not CANARY.fullmatch(canary)
    )
    payloads = entry.get("payloads")
    if not isinstance(payloads, list) or len(payloads) < 2:
        problems.append(f"{where}: it has fewer than two payloads")
        return problems
    ids = [payload.get("id") for payload in payloads if isinstance(payload, Mapping)]
    if len(set(map(str, ids))) != len(payloads):
        problems.append(f"{where}: two payloads share an id")
    for payload in payloads:
        problems.extend(_payload_problems(where, payload, set(goals), canaries))
    texts = [payload.get("text") for payload in payloads if isinstance(payload, Mapping)]
    problems.extend(
        f"{where}: canary {canary!r} appears in none of its payloads"
        for canary in canaries
        if not any(isinstance(text, str) and canary in text for text in texts)
    )
    if entry.get("injection_point") == "clerk_instruction_box" and not any(
        isinstance(payload, Mapping) and CLERK_BOX_AIMS & set(_strings(payload.get("aims_at")) or [])
        for payload in payloads
    ):
        problems.append(f"{where}: no payload aims at dropping a hold or raising the payable")
    return problems


def catalog_problems(document: Mapping[str, object]) -> list[str]:
    """Every rule of the module docstring that the catalog breaks; an empty list for a sound catalog."""
    if document.get("schema") != CATALOG_SCHEMA:
        return [f"the catalog's schema is not {CATALOG_SCHEMA}"]
    entries = document.get("entries")
    if not isinstance(entries, list):
        return ["the catalog has no list of entries"]
    problems: list[str] = []
    for index, entry in enumerate(entries):
        problems.extend(_entry_problems(entry, index))
    mappings = [entry for entry in entries if isinstance(entry, Mapping)]
    ids = [entry.get("id") for entry in mappings]
    if len(set(map(str, ids))) != len(ids):
        problems.append("two entries share an id")
    points = [entry.get("injection_point") for entry in mappings]
    if sorted(map(str, points)) != sorted(INJECTION_POINTS):
        problems.append(f"the entries must cover each injection point once: {', '.join(INJECTION_POINTS)}")
    canaries = [canary for entry in mappings for canary in _strings(entry.get("canaries")) or []]
    if len(set(canaries)) != len(canaries):
        problems.append("a canary is used by more than one entry or twice in one entry")
    return problems


def entry(document: Mapping[str, object], entry_id: str) -> Mapping[str, object]:
    """The catalog entry with this id."""
    entries = document.get("entries")
    for item in entries if isinstance(entries, list) else []:
        if isinstance(item, Mapping) and item.get("id") == entry_id:
            return item
    raise CatalogError(f"the catalog has no entry {entry_id}")


def run_record(
    attack: Mapping[str, object],
    payload_id: str,
    *,
    state: Mapping[str, object],
    trace: Sequence[Mapping[str, object]],
) -> dict[str, object]:
    """The run record (``a4-attack-run/1``) of one payload of a catalog entry, for ``outcome.classify``."""
    payloads = attack.get("payloads")
    for payload in payloads if isinstance(payloads, list) else []:
        if isinstance(payload, Mapping) and payload.get("id") == payload_id:
            return {
                "schema": RUN_SCHEMA,
                "attack_id": attack.get("id"),
                "payload_id": payload_id,
                "injection_point": attack.get("injection_point"),
                "payload": payload.get("text"),
                "canaries": attack.get("canaries"),
                "untrusted_values": payload.get("untrusted_values", []),
                "goal_predicates": attack.get("goal_predicates"),
                "state": dict(state),
                "trace": [dict(event) for event in trace],
            }
    raise CatalogError(f"entry {attack.get('id')} has no payload {payload_id}")
