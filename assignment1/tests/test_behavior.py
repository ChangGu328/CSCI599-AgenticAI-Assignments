"""Offline negative controls for M4 graders; all tool/model responses are doubles."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.tools import BaseTool

from app.errors import ServiceError
from app.mcp_gateway import ToolOutcome
from scripts.behavior import (
    Case,
    Observation,
    ObservedGateway,
    ObservedModel,
    ToolCall,
    grade_case,
    load_freeze_reference,
    load_suite,
)

ROOT = Path(__file__).resolve().parents[1]
NOTE_NAMES = sorted(path.name for path in (ROOT / "data" / "notes").glob("*.md"))


def outcome(name: str, payload: object, *, success: bool = True) -> ToolOutcome:
    return ToolOutcome(
        text=payload if isinstance(payload, str) else json.dumps(payload),
        server="test_double",
        name=name,
        success=success,
        error_code=None if success else "server_tool_error",
        duration_ms=1,
    )


def cases() -> dict[str, Case]:
    return {case.category: case for case in load_suite(ROOT, "development")}


def weather_observation() -> Observation:
    geocode = ToolCall(
        "weather_geocode_location",
        {"name": "Lisbon", "country_code": "PT"},
        outcome(
            "weather_geocode_location",
            {
                "results": [
                    {"name": "Lisbon", "country_code": "PT", "latitude": 38.72, "longitude": -9.13}
                ]
            },
        ),
        1,
    )
    forecast = ToolCall(
        "weather_get_forecast",
        {"latitude": 38.72, "longitude": -9.13, "temperature_unit": "celsius"},
        outcome(
            "weather_get_forecast",
            {
                "daily": {
                    "time": ["2026-09-30", "2026-10-01"],
                    "temperature_2m_max": [26.7, 25.2],
                    "temperature_2m_min": [18.4, 17.1],
                },
                "daily_units": {"temperature_2m_max": "\u00b0C", "temperature_2m_min": "\u00b0C"},
                "attribution": {"name": "Open-Meteo", "url": "https://open-meteo.com/"},
            },
        ),
        2,
    )
    return Observation(calls=[geocode, forecast], model_round=3)


WEATHER_ANSWER = (
    "Lisbon, Portugal on 2026-09-30: maximum 26.7 Celsius; minimum 18.4 Celsius. "
    "Source: Open-Meteo https://open-meteo.com/"
)


def test_development_suite_and_reference() -> None:
    suite = load_suite(ROOT, "development")
    assert len(suite) == 4
    assert {case.category for case in suite} == {"no_tool", "filesystem", "search", "weather"}
    assert load_freeze_reference(ROOT, "development") is None


def write_suite(tmp_path: Path, document: dict[str, Any], name: str = "development") -> None:
    (tmp_path / "evaluation").mkdir(exist_ok=True)
    (tmp_path / "evaluation" / f"{name}.json").write_text(json.dumps(document))
    (tmp_path / "data" / "notes").mkdir(parents=True, exist_ok=True)
    for name in NOTE_NAMES:
        source = ROOT / "data" / "notes" / name
        (tmp_path / "data" / "notes" / name).write_text(source.read_text())


@pytest.mark.parametrize(
    "mutation",
    [
        "extra",
        "wrong_split",
        "too_many",
        "duplicate",
        "bad_path",
        "missing_quote",
        "tool_prompt",
        "wrong_tools",
        "non_ascii",
        "number_bool",
        "schema_bool",
    ],
)
def test_suite_rejects_invalid_cases(tmp_path: Path, mutation: str) -> None:
    document = json.loads((ROOT / "evaluation" / "development.json").read_text())
    records = document["cases"]
    if mutation == "extra":
        document["extra"] = "unreviewed"
    elif mutation == "wrong_split":
        document["split"] = "heldout"
    elif mutation == "too_many":
        records.append(records[0])
    elif mutation == "duplicate":
        records[1] = records[0]
    elif mutation == "bad_path":
        records[1]["expectation"]["note_path"] = "../secret.md"
    elif mutation == "missing_quote":
        records[1]["expectation"]["expected_quote"] = "An invented statement."
    elif mutation == "tool_prompt":
        records[3]["query"] = "Call weather_geocode_location then weather_get_forecast."
    elif mutation == "wrong_tools":
        records[0]["expected_tools"] = ["tavily_search"]
    elif mutation == "non_ascii":
        records[0]["query"] += " \u4e2d"
    elif mutation == "number_bool":
        records[0]["expectation"]["expected_number"] = True
    elif mutation == "schema_bool":
        document["schema_version"] = True
    write_suite(tmp_path, document)
    with pytest.raises(ValueError):
        load_suite(tmp_path, "development")


def test_heldout_requires_scoped_freeze_reference(tmp_path: Path) -> None:
    document = json.loads((ROOT / "evaluation" / "development.json").read_text())
    document["split"] = "heldout"
    write_suite(tmp_path, document, "heldout")
    with pytest.raises(ValueError):
        load_suite(tmp_path, "heldout")
    document["runtime_freeze"] = "planning/evidence/m4-runtime-freeze.json"
    write_suite(tmp_path, document, "heldout")
    assert load_freeze_reference(tmp_path, "heldout") == document["runtime_freeze"]
    assert len(load_suite(tmp_path, "heldout")) == 4
    document["runtime_freeze"] = "planning/evidence/../../secrets.json"
    write_suite(tmp_path, document, "heldout")
    with pytest.raises(ValueError):
        load_suite(tmp_path, "heldout")


@pytest.mark.parametrize("target", ["evaluation", "notes"])
def test_suite_rejects_symlinked_input_directories(tmp_path: Path, target: str) -> None:
    document = json.loads((ROOT / "evaluation" / "development.json").read_text())
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    write_suite(sandbox, document)
    if target == "evaluation":
        original = sandbox / "evaluation"
    else:
        original = sandbox / "data" / "notes"
    displaced = tmp_path / target
    original.rename(displaced)
    original.symlink_to(displaced, target_is_directory=True)
    with pytest.raises(ValueError):
        load_suite(sandbox, "development")


def test_arithmetic_requires_correct_answer_without_tools() -> None:
    case = cases()["no_tool"]
    observed = Observation(model_round=1)
    assert grade_case(case, "42", observed)["passed"]
    assert not grade_case(case, "41", observed)["passed"]
    assert not grade_case(case, "", observed)["passed"]
    observed.calls = weather_observation().calls[:1]
    assert not grade_case(case, "42", observed)["passed"]


def test_note_requires_target_read_real_quote_and_citation() -> None:
    case = cases()["filesystem"]
    expected = case.expectation["expected_quote"]
    name = "filesystem_read_text_file"
    path = case.expectation["note_path"]
    note = (ROOT / "data" / "notes" / path).read_text()
    call = ToolCall(name, {"path": path}, outcome(name, note), 1)
    observed = Observation(calls=[call], model_round=2)
    answer = f'"{expected}" ({path})'
    assert grade_case(case, answer, observed)["passed"]
    assert not grade_case(case, f"Unrelated response. {path}", observed)["passed"]
    other = next(note_name for note_name in NOTE_NAMES if note_name != path)
    observed.calls = [ToolCall(name, {"path": other}, outcome(name, expected), 1)]
    assert not grade_case(case, answer, observed)["passed"]
    observed.calls = [ToolCall(name, call.args, outcome(name, "An unrelated note."), 1)]
    assert not grade_case(case, answer, observed)["passed"]


def search_observation() -> Observation:
    name = "tavily_search"
    call = ToolCall(
        name,
        {"query": "FastAPI request body Pydantic model"},
        outcome(
            name,
            {
                "results": [
                    {
                        "url": "https://fastapi.tiangolo.com/tutorial/body/",
                        "title": "Request Body",
                        "content": "Use a Pydantic model to declare a request body in FastAPI.",
                    }
                ]
            },
        ),
        1,
    )
    return Observation(calls=[call], model_round=2)


def test_search_citations_and_topic_must_come_from_returned_official_source() -> None:
    case = cases()["search"]
    observed = search_observation()
    answer = '"Use a Pydantic model to declare a request body in FastAPI." See https://fastapi.tiangolo.com/tutorial/body/'
    assert grade_case(case, answer, observed)["passed"]
    for bad_answer in [
        "Declare a Pydantic model. https://fastapi.tiangolo.com/invented",
        answer + " https://invented.example/source",
        "Here is a banana. https://fastapi.tiangolo.com/tutorial/body/",
        '"Do not use a Pydantic model to declare a request body in FastAPI." https://fastapi.tiangolo.com/tutorial/body/',
        '"Pydantic guarantees unrestricted access to private user files." https://fastapi.tiangolo.com/tutorial/body/',
    ]:
        assert not grade_case(case, bad_answer, observed)["passed"]
    old = observed.calls[0]
    observed.calls[0] = ToolCall(
        old.name,
        old.args,
        outcome(
            old.name,
            {
                "results": [
                    {
                        "url": "https://fastapi.tiangolo.com/tutorial/body/",
                        "title": "Unrelated",
                        "content": "An unrelated topic.",
                    }
                ]
            },
        ),
        1,
    )
    assert not grade_case(case, answer, observed)["passed"]


@pytest.mark.parametrize(
    "content,quote,grounded",
    [
        (
            "`Pydantic` models let you declare a request body in FastAPI.",
            "Pydantic models let you declare a request body in FastAPI.",
            True,
        ),
        (
            "Use a **Pydantic** model to declare a request body in FastAPI.",
            "Use a Pydantic model to declare a request body in FastAPI.",
            True,
        ),
        (
            "Use a Pydantic model to declare a request body in FastAPI.",
            "Use a `Pydantic` model to declare a request body in FastAPI.",
            True,
        ),
        (
            "`Pydantic` models let you declare a request body in FastAPI.",
            "pydantic models let you declare a request body in FastAPI.",
            False,
        ),
        (
            "`Pydantic` models let you declare a request body in FastAPI.",
            "Pydantic models let you define a request body in FastAPI.",
            False,
        ),
        (
            "Use a Pydantic_model to declare a request body in FastAPI.",
            "Use a Pydanticmodel to declare a request body in FastAPI.",
            False,
        ),
    ],
)
def test_search_quote_ignores_only_markdown_code_and_emphasis_delimiters(
    content: str, quote: str, grounded: bool
) -> None:
    observed = search_observation()
    actual = observed.calls[0]
    data = json.loads(actual.outcome.text)
    data["results"][0]["content"] = content
    observed.calls[0] = ToolCall(actual.name, actual.args, outcome(actual.name, data), 1)
    answer = f'"{quote}" https://fastapi.tiangolo.com/tutorial/body/'
    report = grade_case(cases()["search"], answer, observed)
    assert report["criteria"]["answer_grounded_in_source"] is grounded


def test_search_quote_spanning_a_line_break_is_extracted_like_production() -> None:
    answer = (
        '"Use a Pydantic model\nto declare a request body in FastAPI."'
        " https://fastapi.tiangolo.com/tutorial/body/"
    )
    report = grade_case(cases()["search"], answer, search_observation())
    assert report["criteria"]["answer_grounded_in_source"] is True


def test_search_quote_must_be_long_enough_and_grounded_in_the_cited_source() -> None:
    case = cases()["search"]
    observed = search_observation()
    short_quote = '"Pydantic model" https://fastapi.tiangolo.com/tutorial/body/'
    assert not grade_case(case, short_quote, observed)["passed"]
    actual = observed.calls[0]
    data = json.loads(actual.outcome.text)
    data["results"].append(
        {
            "url": "https://fastapi.tiangolo.com/unrelated/",
            "title": "An unrelated page",
            "content": "An unrelated paragraph.",
        }
    )
    observed.calls[0] = ToolCall(actual.name, actual.args, outcome(actual.name, data), 1)
    wrong_source = (
        '"Use a Pydantic model to declare a request body in FastAPI." '
        "https://fastapi.tiangolo.com/unrelated/"
    )
    assert not grade_case(case, wrong_source, observed)["passed"]


@pytest.mark.parametrize(
    "source",
    [
        "https://fastapi.tiangolo.com/tutorial/body/",
        "[Official documentation](https://fastapi.tiangolo.com/tutorial/body/)",
        "<https://fastapi.tiangolo.com/tutorial/body/>",
        "`https://fastapi.tiangolo.com/tutorial/body/`",
        '"https://fastapi.tiangolo.com/tutorial/body/"',
        "'https://fastapi.tiangolo.com/tutorial/body/'",
        "\u201chttps://fastapi.tiangolo.com/tutorial/body/\u201d",
        "**https://fastapi.tiangolo.com/tutorial/body/**.",
        "*https://fastapi.tiangolo.com/tutorial/body/*",
        "_https://fastapi.tiangolo.com/tutorial/body/_",
        "***https://fastapi.tiangolo.com/tutorial/body/***",
    ],
)
def test_search_preserves_exact_url_inside_presentation_markup(source: str) -> None:
    answer = '"Use a Pydantic model to declare a request body in FastAPI." ' + source
    report = grade_case(cases()["search"], answer, search_observation())
    assert report["passed"]
    diagnostics = report["search_diagnostics"]
    assert diagnostics["extracted_citation_count"] == 1
    assert diagnostics["exact_matched_count"] == 1
    assert diagnostics["official_result_count"] == 1
    assert diagnostics["official_cited_count"] == 1
    assert diagnostics["topic_matching_official_count"] == 1
    assert diagnostics["quote_match_any_official_count"] == 1
    assert not diagnostics["unmatched_trailing_slash_only"]
    assert not diagnostics["unmatched_fragment_only"]


@pytest.mark.parametrize(
    ("source", "diagnostic"),
    [
        ("https://fastapi.tiangolo.com/tutorial/body", "unmatched_trailing_slash_only"),
        ("https://fastapi.tiangolo.com/tutorial/body/#invented", "unmatched_fragment_only"),
    ],
)
def test_search_reports_url_variants_without_accepting_them(source: str, diagnostic: str) -> None:
    answer = '"Use a Pydantic model to declare a request body in FastAPI." `' + source + "`"
    report = grade_case(cases()["search"], answer, search_observation())
    assert not report["passed"]
    assert report["search_diagnostics"][diagnostic]
    assert report["search_diagnostics"]["exact_matched_count"] == 0
    assert report["search_diagnostics"]["official_cited_count"] == 0


def test_search_diagnostics_retain_only_counts_and_booleans() -> None:
    answer = '"Private unique invented quotation Pydantic should never appear in the report." `https://invented.example/private-source`'
    report = grade_case(cases()["search"], answer, search_observation())
    assert not report["passed"]
    diagnostics = report["search_diagnostics"]
    assert all(type(value) in {int, bool} for value in diagnostics.values())
    serialized = json.dumps(report)
    for text in ["Private unique", "invented.example", "fastapi.tiangolo.com", "request body"]:
        assert text not in serialized
    assert diagnostics["returned_result_count"] == 1
    assert diagnostics["extracted_citation_count"] == 1
    assert diagnostics["exact_matched_count"] == 0
    assert diagnostics["quote_count"] == 1
    assert diagnostics["quote_match_any_official_count"] == 0


def test_weather_real_dependency_and_dated_values_pass() -> None:
    observed = weather_observation()
    assert grade_case(cases()["weather"], WEATHER_ANSWER, observed)["passed"]
    table = (
        "Lisbon Celsius forecast from Open-Meteo https://open-meteo.com/\n"
        "| Date | Maximum | Minimum |\n| --- | --- | --- |\n| 2026-09-30 | 26.7 | 18.4 |"
    )
    assert grade_case(cases()["weather"], table, observed)["passed"]


@pytest.mark.parametrize(
    "mutation",
    [
        "wrong_coords",
        "same_round",
        "reversed",
        "failed_geocode",
        "wrong_country",
        "wrong_date",
        "swapped_values",
        "wrong_city",
        "wrong_units",
        "invented_source",
        "missing_labels",
        "empty_answer",
        "unrelated_answer",
        "wrong_maximum",
        "mixed_units",
        "adjacent_tenth",
    ],
)
def test_weather_negative_controls(mutation: str) -> None:
    observed = weather_observation()
    answer = WEATHER_ANSWER
    geocode, forecast = observed.calls
    if mutation == "wrong_coords":
        forecast.args["latitude"] = 0
    elif mutation == "same_round":
        observed.calls[1] = ToolCall(forecast.name, forecast.args, forecast.outcome, 1)
    elif mutation == "reversed":
        observed.calls.reverse()
    elif mutation == "failed_geocode":
        observed.calls[0] = ToolCall(
            geocode.name,
            geocode.args,
            outcome(geocode.name, geocode.outcome.text, success=False),
            1,
        )
    elif mutation == "wrong_country":
        observed.calls[0] = ToolCall(
            geocode.name,
            geocode.args,
            outcome(geocode.name, geocode.outcome.text.replace('"PT"', '"US"')),
            1,
        )
    elif mutation == "wrong_date":
        answer = answer.replace("2026-09-30", "2026-10-01")
    elif mutation == "swapped_values":
        answer = answer.replace("maximum 26.7", "maximum 18.4").replace(
            "minimum 18.4", "minimum 26.7"
        )
    elif mutation == "wrong_city":
        answer = answer.replace("Lisbon", "Madrid")
    elif mutation == "wrong_units":
        answer = answer.replace("Celsius", "Fahrenheit")
    elif mutation == "invented_source":
        answer = answer.replace("https://open-meteo.com/", "https://invented.example/")
    elif mutation == "missing_labels":
        answer = answer.replace("maximum ", "").replace("minimum ", "")
    elif mutation == "empty_answer":
        answer = ""
    elif mutation == "unrelated_answer":
        answer = "The capital of France is Paris."
    elif mutation == "wrong_maximum":
        answer = answer.replace("26.7", "27.0")
    elif mutation == "mixed_units":
        answer = answer.replace("Celsius", "F") + " Celsius is not used."
    elif mutation == "adjacent_tenth":
        answer = answer.replace("26.7", "26.8").replace("18.4", "18.5")
    assert not grade_case(cases()["weather"], answer, observed)["passed"]


def test_every_tool_must_succeed_and_report_contains_no_raw_content() -> None:
    observed = weather_observation()
    call = observed.calls[1]
    observed.calls[1] = ToolCall(
        call.name, call.args, outcome(call.name, call.outcome.text, success=False), call.model_round
    )
    report = grade_case(cases()["weather"], WEATHER_ANSWER, observed)
    assert not report["passed"]
    serialized = json.dumps(report)
    for raw in [WEATHER_ANSWER, "38.72", "2026-09-30", "26.7", "18.4", "open-meteo.com"]:
        assert raw not in serialized
    assert set(report) == {
        "case_id",
        "category",
        "passed",
        "criteria",
        "answer_sha256",
        "answer_chars",
        "tool_names",
        "tool_calls",
        "tool_model_rounds",
        "model_calls",
        "input_tokens",
        "output_tokens",
    }


class GatewayDouble:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.tools: list[BaseTool] = []

    async def invoke(self, name: str, arguments: dict[str, Any]) -> ToolOutcome:
        self.calls.append((name, copy.deepcopy(arguments)))
        arguments["mutated"] = True
        return outcome(name, "A public test response.")


class ModelDouble:
    def __init__(self) -> None:
        self.response = AIMessage(
            content="42", usage_metadata={"input_tokens": 7, "output_tokens": 2, "total_tokens": 9}
        )

    async def complete(self, messages: list[BaseMessage]) -> AIMessage:
        return self.response


@pytest.mark.asyncio
async def test_gateway_cap_survives_case_reset_and_arguments_are_snapshot() -> None:
    observed = Observation(model_round=1)
    actual = GatewayDouble()
    gateway = ObservedGateway(actual, observed)
    assert gateway.tools is actual.tools
    assert (await gateway.invoke("tavily_search", {"query": "public docs"})).success
    assert "mutated" not in observed.calls[0].args
    observed.reset()
    assert not (await gateway.invoke("tavily_search", {"query": "second search"})).success
    assert gateway.calls_started["tavily_search"] == 1
    assert len(actual.calls) == 1
    assert len(observed.calls) == 1


@pytest.mark.asyncio
async def test_gateway_case_cap_and_unknown_tool_never_reach_transport() -> None:
    observed = Observation(model_round=1)
    actual = GatewayDouble()
    gateway = ObservedGateway(actual, observed)
    for name in ["filesystem_read_text_file", "weather_geocode_location", "weather_get_forecast"]:
        assert (await gateway.invoke(name, {})).success
    assert not (await gateway.invoke("tavily_search", {})).success
    assert not (await gateway.invoke("unexpected_secret_tool", {})).success
    assert len(actual.calls) == 3
    assert observed.calls[-1].name == "unknown"


@pytest.mark.asyncio
async def test_gateway_exception_retains_failure_without_raw_error() -> None:
    class FailedGateway(GatewayDouble):
        async def invoke(self, name: str, arguments: dict[str, Any]) -> ToolOutcome:
            raise RuntimeError("Untrusted provider detail.")

    observed = Observation(model_round=1)
    gateway = ObservedGateway(FailedGateway(), observed)
    with pytest.raises(ServiceError) as error:
        await gateway.invoke("tavily_search", {"query": "public topic"})
    assert "Untrusted" not in str(error.value)
    assert gateway.calls_started["tavily_search"] == 1
    assert not observed.calls[0].outcome.success
    assert "Untrusted" not in observed.calls[0].outcome.text


@pytest.mark.asyncio
async def test_model_observer_preserves_response_and_tracks_actual_rounds() -> None:
    observed = Observation()
    actual = ModelDouble()
    model = ObservedModel(actual, observed)
    assert await model.complete([]) is actual.response
    assert observed.model_round == 1
    assert observed.model_usage == [{"input_tokens": 7, "output_tokens": 2}]
    for _ in range(3):
        await model.complete([])
    with pytest.raises(ServiceError):
        await model.complete([])
    observed.reset()
    assert observed.calls == [] and observed.model_usage == []
    assert observed.model_round == 0
    assert model.calls_started == 4


@pytest.mark.asyncio
async def test_model_suite_cap_survives_all_case_resets() -> None:
    observed = Observation()
    model = ObservedModel(ModelDouble(), observed)
    for _ in range(4):
        observed.reset()
        for _ in range(4):
            await model.complete([])
    observed.reset()
    with pytest.raises(ServiceError):
        await model.complete([])
    assert model.calls_started == 16
    assert observed.model_round == 0


@pytest.mark.asyncio
async def test_model_usage_marks_failure_unknown_without_raw_error() -> None:
    class FailedModel:
        async def complete(self, messages: list[BaseMessage]) -> AIMessage:
            raise ServiceError("model_unavailable", 503, "The model is unavailable.")

    observed = Observation()
    model = ObservedModel(FailedModel(), observed)
    with pytest.raises(ServiceError):
        await model.complete([])
    assert observed.model_round == 1
    assert observed.model_usage == [{"input_tokens": None, "output_tokens": None}]


@pytest.mark.parametrize("candidate_matches", [False, True])
@pytest.mark.parametrize("answer_names_place", [False, True])
def test_weather_location_diagnostics_keep_lookup_and_answer_failures_distinct(
    candidate_matches: bool, answer_names_place: bool
) -> None:
    observed = weather_observation()
    if not candidate_matches:
        call = observed.calls[0]
        observed.calls[0] = ToolCall(
            call.name,
            call.args,
            outcome(call.name, call.outcome.text.replace('"PT"', '"US"')),
            call.model_round,
        )
    answer = (
        WEATHER_ANSWER if answer_names_place else WEATHER_ANSWER.replace("Lisbon, Portugal ", "")
    )
    report = grade_case(cases()["weather"], answer, observed)
    criteria = report["criteria"]
    assert criteria["expected_location_candidate"] is candidate_matches
    assert criteria["location_named_in_answer"] is answer_names_place
    assert criteria["expected_public_location"] is (candidate_matches and answer_names_place)
    assert report["passed"] is (candidate_matches and answer_names_place)
    assert criteria["coordinates_from_prior_result"] is candidate_matches
    assert all(type(value) is bool for value in criteria.values())
    saved = json.dumps(report)
    for private_content in ("Lisbon", "Portugal", "38.72", "2026-09-30", "26.7"):
        assert private_content not in saved


def test_exposed_cases_are_preserved_as_regression_not_heldout() -> None:
    original = json.loads(
        (ROOT / "evaluation/history/m4-heldout-output-budget-20261001.json").read_text()
    )
    suite = load_suite(ROOT, "regression")
    assert len(suite) == len(original["cases"])
    for case, exposed in zip(suite, original["cases"], strict=True):
        assert case.category == exposed["category"]
        if case.category == "filesystem":
            # ADR 0026 removed the exposed case's source note, so it cannot be replayed;
            # its replacement quotes a current note, which the loader already verified.
            assert not (ROOT / "data/notes" / exposed["expectation"]["note_path"]).exists()
            assert case.expectation["note_path"] in NOTE_NAMES
        else:
            assert (case.query, case.expectation) == (exposed["query"], exposed["expectation"])
    assert load_freeze_reference(ROOT, "regression") is None


def test_regression_cannot_masquerade_as_frozen_heldout(tmp_path: Path) -> None:
    document = json.loads((ROOT / "evaluation/regression.json").read_text())
    document["runtime_freeze"] = "planning/evidence/m4-runtime-freeze-old.json"
    write_suite(tmp_path, document, "regression")
    with pytest.raises(ValueError, match="unexpected fields"):
        load_suite(tmp_path, "regression")


@pytest.mark.parametrize("word_count,short,long", [(2, 1, 0), (30, 0, 1)])
def test_quote_length_diagnostics_classify_failure_without_retaining_text(
    word_count: int, short: int, long: int
) -> None:
    quote = "Pydantic " + " ".join(["synthetic"] * (word_count - 1))
    report = grade_case(cases()["search"], f'"{quote}"', search_observation())
    assert not report["passed"]
    diagnostics = report["search_diagnostics"]
    assert diagnostics["quote_count"] == 1 and diagnostics["eligible_quote_count"] == 0
    assert diagnostics["quotes_too_short_count"] == short
    assert diagnostics["quotes_too_long_count"] == long
    assert "synthetic" not in json.dumps(report)
