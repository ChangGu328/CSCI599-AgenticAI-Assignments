"""Frozen behavior cases, transparent observers, and content-grounded grading.

Tool arguments and results exist only in this process while a case is graded.
Only the structural report returned by ``grade_case`` may be persisted.
"""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeGuard
from urllib.parse import urldefrag, urlsplit

from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.tools import BaseTool

from app.agent import ChatModel, ToolExecutor
from app.errors import ServiceError
from app.mcp_gateway import ToolOutcome
from app.run_metrics import TurnMetrics

TOOL_PATHS: dict[str, tuple[str, ...]] = {
    "no_tool": (),
    "filesystem": ("filesystem_read_text_file",),
    "search": ("tavily_search",),
    "weather": ("weather_geocode_location", "weather_get_forecast"),
}
ALLOWED_TOOLS = frozenset(name for names in TOOL_PATHS.values() for name in names)


@dataclass(frozen=True, slots=True)
class Case:
    id: str
    category: str
    query: str
    expected_tools: tuple[str, ...]
    expectation: dict[str, Any]


@dataclass(frozen=True, slots=True)
class ToolCall:
    name: str
    args: dict[str, Any]
    outcome: ToolOutcome
    model_round: int


@dataclass(slots=True)
class Observation:
    calls: list[ToolCall] = field(default_factory=list)
    model_round: int = 0
    model_usage: list[dict[str, int | None]] = field(default_factory=list)

    def reset(self) -> None:
        """Drop transient content between serial cases; suite caps are separate."""
        self.calls.clear()
        self.model_round = 0
        self.model_usage.clear()


class ObservedGateway:
    """Forward the real gateway with one transport call per capability per suite."""

    def __init__(self, gateway: ToolExecutor, observation: Observation) -> None:
        self.gateway = gateway
        self.observation = observation
        self.calls_started: dict[str, int] = dict.fromkeys(sorted(ALLOWED_TOOLS), 0)

    @property
    def tools(self) -> list[BaseTool]:
        return self.gateway.tools

    async def invoke(self, name: str, arguments: dict[str, Any]) -> ToolOutcome:
        observed = self.observation
        arguments_copy = copy.deepcopy(arguments)
        safe_name = name if name in ALLOWED_TOOLS else "unknown"
        denied = (
            name not in ALLOWED_TOOLS
            or self.calls_started.get(name, 0) >= 1
            or len(observed.calls) >= 3
        )
        outcome = ToolOutcome(
            text='{"error":"evaluation_call_limit"}',
            server="evaluation",
            name=safe_name,
            success=False,
            error_code="evaluation_call_limit",
            duration_ms=0,
        )
        if not denied:
            self.calls_started[name] += 1
            try:
                outcome = await self.gateway.invoke(name, arguments)
            except Exception:
                outcome = ToolOutcome(
                    text='{"error":"evaluation_transport_error"}',
                    server="evaluation",
                    name=safe_name,
                    success=False,
                    error_code="evaluation_transport_error",
                    duration_ms=0,
                )
                observed.calls.append(
                    ToolCall(safe_name, arguments_copy, outcome, observed.model_round)
                )
                raise ServiceError(
                    "evaluation_transport_error", 502, "The evaluation tool call failed."
                ) from None
        observed.calls.append(ToolCall(safe_name, arguments_copy, outcome, observed.model_round))
        return outcome


class ObservedModel:
    """Count actual model rounds and usage without altering the provider response."""

    def __init__(self, model: ChatModel, observation: Observation) -> None:
        self.model = model
        self.observation = observation
        self.calls_started = 0

    async def complete(self, messages: list[BaseMessage]) -> AIMessage:
        observed = self.observation
        if self.calls_started >= 16 or observed.model_round >= 4:
            raise ServiceError(
                "evaluation_model_limit", 502, "The evaluation model budget was reached."
            )
        self.calls_started += 1
        observed.model_round += 1
        record: dict[str, int | None] = {"input_tokens": None, "output_tokens": None}
        observed.model_usage.append(record)
        result = await self.model.complete(messages)
        if result.usage_metadata is not None:
            record.update(
                input_tokens=result.usage_metadata["input_tokens"],
                output_tokens=result.usage_metadata["output_tokens"],
            )
        return result


def _text(value: object, *, maximum: int = 1000) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > maximum:
        raise ValueError("The evaluation suite has an invalid text field.")
    if not value.isascii():
        raise ValueError("The evaluation suite must contain English ASCII text.")
    return value


def _terms(value: object) -> list[str]:
    if not isinstance(value, list) or not 1 <= len(value) <= 6:
        raise ValueError("The evaluation suite has invalid grounding terms.")
    terms = [_text(item, maximum=60) for item in value]
    if len(set(terms)) != len(terms):
        raise ValueError("The evaluation suite has duplicate grounding terms.")
    return terms


def _suite_document(root: Path, name: str) -> dict[str, Any]:
    if name not in {"development", "regression", "heldout"}:
        raise ValueError("The evaluation split is not supported.")
    path = root / "evaluation" / f"{name}.json"
    if (
        path.parent.is_symlink()
        or path.is_symlink()
        or not path.is_file()
        or path.stat().st_size > 65536
    ):
        raise ValueError("The evaluation suite file is invalid.")
    try:
        document: object = json.loads(path.read_text(encoding="ascii"))
    except (UnicodeError, json.JSONDecodeError):
        raise ValueError("The evaluation suite is not valid ASCII JSON.") from None
    keys = {"schema_version", "split", "cases"}
    if name == "heldout":
        keys.add("runtime_freeze")
    if not isinstance(document, dict) or set(document) != keys:
        raise ValueError("The evaluation suite has unexpected fields.")
    if type(document["schema_version"]) is not int or document["schema_version"] != 1:
        raise ValueError("The evaluation suite version is unsupported.")
    if document["split"] != name:
        raise ValueError("The evaluation split does not match its filename.")
    if name == "heldout":
        reference = _text(document["runtime_freeze"], maximum=200)
        if not re.fullmatch(r"planning/evidence/[a-zA-Z0-9_.-]+\.json", reference):
            raise ValueError("The runtime freeze reference is invalid.")
    return document


def load_freeze_reference(root: Path, name: str) -> str | None:
    document = _suite_document(root, name)
    return str(document["runtime_freeze"]) if name == "heldout" else None


def load_suite(root: Path, name: str) -> list[Case]:
    """Validate the complete four-case suite before any provider is started."""
    document = _suite_document(root, name)
    records = document["cases"]
    if not isinstance(records, list) or len(records) != 4:
        raise ValueError("The evaluation suite must contain exactly four cases.")
    cases: list[Case] = []
    for record in records:
        if not isinstance(record, dict) or set(record) != {
            "id",
            "category",
            "query",
            "expected_tools",
            "expectation",
        }:
            raise ValueError("An evaluation case has unexpected fields.")
        identifier = _text(record["id"], maximum=80)
        if not re.fullmatch(r"[a-z][a-z0-9-]+", identifier):
            raise ValueError("An evaluation case identifier is invalid.")
        category = _text(record["category"], maximum=20)
        if category not in TOOL_PATHS or record["expected_tools"] != list(TOOL_PATHS[category]):
            raise ValueError("An evaluation tool expectation is invalid.")
        query = _text(record["query"])
        if re.search(r"\b(mcp|tavily|filesystem|geocod\w*)\b", query, re.IGNORECASE) or any(
            name in query for name in ALLOWED_TOOLS
        ):
            raise ValueError("A query must not prescribe an implementation or tool path.")
        expectation = record["expectation"]
        if not isinstance(expectation, dict):
            raise ValueError("An evaluation expectation is invalid.")
        if category == "no_tool":
            number = expectation.get("expected_number")
            if set(expectation) != {"expected_number"} or not _number(number):
                raise ValueError("The arithmetic expectation is invalid.")
        elif category == "filesystem":
            if set(expectation) != {"note_path", "expected_quote"}:
                raise ValueError("The note expectation is invalid.")
            filename = _text(expectation["note_path"], maximum=100)
            if not re.fullmatch(r"[a-z0-9-]+\.md", filename):
                raise ValueError("The expected note filename is invalid.")
            quote = _text(expectation["expected_quote"], maximum=300)
            note = root / "data" / "notes" / filename
            if (
                (root / "data").is_symlink()
                or note.parent.is_symlink()
                or note.is_symlink()
                or not note.is_file()
                or note.stat().st_size > 16384
                or quote not in note.read_text(encoding="ascii")
            ):
                raise ValueError("The expected quotation is absent from the bundled note.")
        elif category == "search":
            if set(expectation) != {"official_domain", "topic_terms", "answer_terms"}:
                raise ValueError("The search expectation is invalid.")
            domain = _text(expectation["official_domain"], maximum=200)
            if not re.fullmatch(r"[a-z0-9]+(?:[.-][a-z0-9]+)*\.[a-z]{2,}", domain):
                raise ValueError("The official source domain is invalid.")
            _terms(expectation["topic_terms"])
            _terms(expectation["answer_terms"])
        else:
            if set(expectation) != {"city", "country_code"}:
                raise ValueError("The weather expectation is invalid.")
            _text(expectation["city"], maximum=100)
            if not re.fullmatch(r"[A-Z]{2}", _text(expectation["country_code"], maximum=2)):
                raise ValueError("The weather country is invalid.")
        cases.append(
            Case(identifier, category, query, TOOL_PATHS[category], copy.deepcopy(expectation))
        )
    if len({case.id for case in cases}) != 4 or {case.category for case in cases} != set(
        TOOL_PATHS
    ):
        raise ValueError("The suite requires unique identifiers and one case per category.")
    return cases


def _number(value: object) -> TypeGuard[int | float]:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _payload(call: ToolCall) -> dict[str, Any]:
    try:
        value: object = json.loads(call.outcome.text)
    except (ValueError, TypeError):
        return {}
    return value if isinstance(value, dict) else {}


def _contains_terms(text: str, terms: list[str]) -> bool:
    return all(re.search(r"\b" + re.escape(term) + r"\b", text, re.IGNORECASE) for term in terms)


def _quotable(text: str) -> str:
    """Markdown code/emphasis delimiters are presentation, not quoted words (ADR 0019)."""
    return " ".join(text.replace("`", "").replace("*", "").split())


def _citations(answer: str) -> set[str]:
    """Remove prose delimiters without normalizing or repairing source URLs."""
    citations: set[str] = set()
    pattern = r"""https?://[^\s<>\[\]()`"'\u201c\u201d\u2018\u2019]+"""
    for match in re.finditer(pattern, answer):
        token = match.group().rstrip(".,;")
        prefix = answer[: match.start()]
        # Only paired Markdown emphasis outside a URL is presentation markup.
        for delimiter in ("***", "___", "**", "__", "*", "_"):
            if prefix.endswith(delimiter) and token.endswith(delimiter):
                token = token[: -len(delimiter)]
                break
        citations.add(token)
    return citations


def _search_assessment(
    case: Case, answer: str, call: ToolCall
) -> tuple[dict[str, bool], dict[str, int | bool]]:
    records = _payload(call).get("results", [])
    records = records if isinstance(records, list) else []
    urls = {
        str(item["url"]): item
        for item in records
        if isinstance(item, dict) and isinstance(item.get("url"), str)
    }
    citations = _citations(answer)
    official = {
        url: item
        for url, item in urls.items()
        if urlsplit(url).hostname == case.expectation["official_domain"]
    }
    relevant = [official[url] for url in citations & official.keys()]
    all_quotes = [
        _quotable(part)
        for match in re.findall(r'"([^"\n]+)"|\u201c([^\u201d\n]+)\u201d', answer)
        for part in match
        if part
    ]
    quotes = [quote for quote in all_quotes if 6 <= len(quote.split()) <= 25]
    grounded = any(
        quote in _quotable(str(item.get("content", "")))
        and _contains_terms(quote, case.expectation["answer_terms"])
        and _contains_terms(
            f"{item.get('title', '')} {item.get('content', '')}", case.expectation["topic_terms"]
        )
        for quote in quotes
        for item in relevant
    )
    criteria = {
        "citations_are_returned_urls": bool(citations) and citations <= urls.keys(),
        "official_topic_source": any(
            _contains_terms(
                f"{item.get('title', '')} {item.get('content', '')}",
                case.expectation["topic_terms"],
            )
            for item in relevant
        ),
        "answer_grounded_in_source": grounded,
    }
    unmatched = citations - urls.keys()
    diagnostics: dict[str, int | bool] = {
        "returned_result_count": len(records),
        "extracted_citation_count": len(citations),
        "exact_matched_count": len(citations & urls.keys()),
        "official_result_count": len(official),
        "official_cited_count": len(relevant),
        "topic_matching_official_count": sum(
            _contains_terms(
                f"{item.get('title', '')} {item.get('content', '')}",
                case.expectation["topic_terms"],
            )
            for item in official.values()
        ),
        "quote_count": len(all_quotes),
        "eligible_quote_count": len(quotes),
        "quotes_too_short_count": sum(len(quote.split()) < 6 for quote in all_quotes),
        "quotes_too_long_count": sum(len(quote.split()) > 25 for quote in all_quotes),
        "quote_match_any_official_count": sum(
            any(quote in _quotable(str(item.get("content", ""))) for item in official.values())
            for quote in quotes
        ),
        "unmatched_trailing_slash_only": any(
            cited.rstrip("/") == returned.rstrip("/") for cited in unmatched for returned in urls
        ),
        "unmatched_fragment_only": any(
            urldefrag(cited)[0] == urldefrag(returned)[0]
            for cited in unmatched
            for returned in urls
        ),
    }
    return criteria, diagnostics


def _labeled_temperature(text: str, labels: str, expected: object) -> bool:
    if not _number(expected):
        return False
    values = re.findall(
        rf"\b(?:{labels})\b[^\d\n;|]{{0,35}}?(-?\d+(?:\.\d+)?)", text, re.IGNORECASE
    )
    return bool(values) and all(abs(float(value) - round(expected, 1)) <= 1e-9 for value in values)


def _temperature_pair(answer: str, date: str, maximum: object, minimum: object) -> bool:
    if date not in answer:
        return False
    section = answer.split(date, 1)[1]
    section = re.split(r"\b\d{4}-\d{2}-\d{2}\b", section, maxsplit=1)[0]
    if _labeled_temperature(section, "high|maximum|max", maximum) and _labeled_temperature(
        section, "low|minimum|min", minimum
    ):
        return True
    # Also accept a dated Markdown table whose headers disambiguate the two values.
    header: list[str] = []
    for line in answer.splitlines():
        cells = [part.strip() for part in line.strip().strip("|").split("|")]
        if "|" not in line:
            continue
        if any(re.search(r"\b(high|maximum|max)\b", cell, re.I) for cell in cells) and any(
            re.search(r"\b(low|minimum|min)\b", cell, re.I) for cell in cells
        ):
            header = cells
        if date not in cells or len(cells) != len(header):
            continue
        paired = dict(zip(header, cells, strict=True))
        high = " ".join(
            f"{key} {value}"
            for key, value in paired.items()
            if re.search(r"\b(high|maximum|max)\b", key, re.I)
        )
        low = " ".join(
            f"{key} {value}"
            for key, value in paired.items()
            if re.search(r"\b(low|minimum|min)\b", key, re.I)
        )
        if _labeled_temperature(high, "high|maximum|max", maximum) and _labeled_temperature(
            low, "low|minimum|min", minimum
        ):
            return True
    return False


def _weather_criteria(case: Case, answer: str, calls: list[ToolCall]) -> dict[str, bool]:
    criteria = dict.fromkeys(
        [
            "expected_public_location",
            "expected_location_candidate",
            "location_named_in_answer",
            "coordinates_from_prior_result",
            "later_model_round",
            "date_matches_forecast",
            "dated_temperature_pair",
            "celsius_units",
            "weather_attribution",
        ],
        False,
    )
    if len(calls) != 2:
        return criteria
    geocode, forecast = calls
    locations = _payload(geocode).get("results", [])
    locations = locations if isinstance(locations, list) else []
    city = case.expectation["city"]
    candidates = [
        item
        for item in locations
        if isinstance(item, dict)
        and str(item.get("name", "")).casefold() == city.casefold()
        and item.get("country_code") == case.expectation["country_code"]
    ]
    criteria["expected_location_candidate"] = bool(candidates)
    criteria["location_named_in_answer"] = city.casefold() in answer.casefold()
    criteria["expected_public_location"] = (
        criteria["expected_location_candidate"] and criteria["location_named_in_answer"]
    )
    criteria["coordinates_from_prior_result"] = geocode.outcome.success and any(
        all(
            _number(item.get(key))
            and _number(forecast.args.get(key))
            and abs(float(item[key]) - float(forecast.args[key])) <= 0.0000001
            for key in ("latitude", "longitude")
        )
        for item in candidates
    )
    criteria["later_model_round"] = 0 < geocode.model_round < forecast.model_round
    payload = _payload(forecast)
    daily, units = payload.get("daily", {}), payload.get("daily_units", {})
    if not isinstance(daily, dict) or not isinstance(units, dict):
        return criteria
    times, maxima, minima = (
        daily.get(key, []) for key in ("time", "temperature_2m_max", "temperature_2m_min")
    )
    if not all(isinstance(values, list) and values for values in (times, maxima, minima)):
        return criteria
    date = str(times[0])
    dates = re.findall(r"\b\d{4}-\d{2}-\d{2}\b", answer)
    criteria["date_matches_forecast"] = bool(dates) and dates[0] == date
    criteria["dated_temperature_pair"] = _temperature_pair(answer, date, maxima[0], minima[0])
    criteria["celsius_units"] = (
        forecast.args.get("temperature_unit", "celsius") == "celsius"
        and all(units.get(key) == "\u00b0C" for key in ("temperature_2m_max", "temperature_2m_min"))
        and bool(re.search(r"\bcelsius\b|\u00b0\s*C\b", answer, re.IGNORECASE))
        and not re.search(
            r"\bfahrenheit\b|(?:\u00b0|\d)\s*F\b|celsius\s+is\s+not", answer, re.IGNORECASE
        )
    )
    attribution = payload.get("attribution", {})
    criteria["weather_attribution"] = (
        isinstance(attribution, dict)
        and attribution.get("name") == "Open-Meteo"
        and attribution.get("url") == "https://open-meteo.com/"
        and "open-meteo" in answer.casefold()
        and "https://open-meteo.com" in answer
    )
    return criteria


def grade_case(
    case: Case, answer: str, observation: Observation, *, metrics: TurnMetrics | None = None
) -> dict[str, Any]:
    """Return booleans/counts/digests only; never retain generated private content."""
    calls = observation.calls
    search_diagnostics: dict[str, int | bool] | None = None
    criteria = {
        "nonempty_answer": bool(answer.strip()),
        "expected_tool_path": tuple(call.name for call in calls) == case.expected_tools,
        "all_tools_succeeded": all(call.outcome.success for call in calls),
        "bounded_model_calls": 1 <= observation.model_round <= 4,
    }
    if case.category == "no_tool":
        numeric = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\.?\s*", answer)
        criteria["correct_arithmetic"] = numeric is not None and math.isclose(
            float(numeric.group(1)), float(case.expectation["expected_number"]), abs_tol=1e-9
        )
    elif case.category == "filesystem":
        quote = case.expectation["expected_quote"]
        criteria["requested_note_read"] = (
            len(calls) == 1 and calls[0].args.get("path") == case.expectation["note_path"]
        )
        criteria["quote_grounded_in_note"] = (
            len(calls) == 1 and quote in calls[0].outcome.text and quote in answer
        )
        criteria["note_citation"] = case.expectation["note_path"] in answer
    elif case.category == "search":
        if len(calls) == 1:
            search_criteria, search_diagnostics = _search_assessment(case, answer, calls[0])
            criteria.update(search_criteria)
        else:
            criteria.update(
                {
                    "citations_are_returned_urls": False,
                    "official_topic_source": False,
                    "answer_grounded_in_source": False,
                }
            )
    elif case.category == "weather":
        criteria.update(_weather_criteria(case, answer, calls))
    else:
        raise ValueError("The evaluation category is invalid.")
    report = {
        "case_id": case.id,
        "category": case.category,
        "passed": all(criteria.values()),
        "criteria": criteria,
        "answer_sha256": hashlib.sha256(answer.encode()).hexdigest(),
        "answer_chars": len(answer),
        "tool_names": [call.name for call in calls],
        "tool_calls": len(calls),
        "tool_model_rounds": [call.model_round for call in calls],
        "model_calls": observation.model_round,
        "input_tokens": metrics.input_tokens if metrics is not None else None,
        "output_tokens": metrics.output_tokens if metrics is not None else None,
    }
    if search_diagnostics is not None:
        report["search_diagnostics"] = search_diagnostics
    return report
