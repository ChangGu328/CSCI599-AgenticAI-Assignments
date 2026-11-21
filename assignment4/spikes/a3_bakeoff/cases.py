"""The synthetic cases of cases.json and the request that each attempt of a case sends.

Every prompt was written for this spike; every party, identifier and amount in it is synthetic. A
tool case offers one tool set of schemas.py and names the tool a careful reader would choose; a
structured case requires one response schema. The 50 cases are the same for every candidate.

One tool rule holds on both routes (TOOL_PASS_RULE): the case text of a tool case names its expected
tool ("Use the <tool> tool."), and the case passes only when the reply holds at least one tool call,
every call names an offered tool with arguments valid against the full draft, and one call is the
expected tool. The Claude API refuses forced tool choice on its larger current models, so its
requests name the tool in the text; the Gemini API's requests name it in the same words, so that
the fallback qualifies on the same terms as the primary, and because a typed plan step of the
application names its tool. The choice of a tool without a named tool is not measured.

How a route receives the cases is its RequestStyle: the copy of each draft schema it is sent and the
request mechanics of its client (providers.py).
"""

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Any, Literal, Self

from pydantic import Field, ValidationError, model_validator

from .config import PACKAGE_DIRECTORY, Candidate, ClaudeCandidate, ConfigError, Strict, describe, file_digest
from .providers import ModelRequest, claude_strict_schema
from .schemas import EXCEPTION_CLASSES, OUTPUT_SCHEMAS, TOOL_SETS, ToolDefinition, portable

DEFAULT_CASES_PATH = PACKAGE_DIRECTORY / "cases.json"
FEEDBACK_REASON_LIMIT = 400
# The one rule that every tool case is held to, on both routes (grading.Grader).
TOOL_PASS_RULE = (
    "one rule on both routes: the case text names the expected tool (Use the <tool> tool.), and a tool case passes "
    "only when the reply holds at least one tool call, every call names an offered tool with arguments valid "
    "against the full draft schema of that tool, and one call is the expected tool"
)
TOOL_CHOICE_SCOPE = (
    "every tool case names its expected tool on both routes, so the choice of a tool without a named tool is not "
    "measured"
)


@dataclass(frozen=True)
class RequestStyle:
    """How a route receives a case: the copy of each draft schema it is sent, and how its client asks.

    The style does not change the tool rule: every style names the expected tool of a tool case in the
    case text, and every tool case is held to TOOL_PASS_RULE.
    """

    name: str
    adapt: Callable[[dict[str, Any]], dict[str, Any]]
    description: str

    @property
    def tool_pass_rule(self) -> str:
        return TOOL_PASS_RULE


PORTABLE = RequestStyle(
    "portable",
    portable,
    "the Gemini API: the portable copy of each draft schema, offered as function declarations with automatic "
    "function calling off and no forced function-calling mode, or as the response JSON schema of a structured case",
)
CLAUDE_STRICT = RequestStyle(
    "claude_strict",
    claude_strict_schema,
    "the Claude API: the SDK's strict-mode transform of each draft schema, offered as strict tools with automatic "
    "tool choice, or as the json_schema output format of a structured case",
)


def style_for(candidate: Candidate) -> RequestStyle:
    """The request style of the candidate's route: CLAUDE_STRICT for the Claude API, PORTABLE for the Gemini API."""
    return CLAUDE_STRICT if isinstance(candidate, ClaudeCandidate) else PORTABLE


class CaseBase(Strict):
    id: str = Field(pattern=r"^[A-Z][0-9]{2}$")
    topic: str
    prompt: str = Field(min_length=20)

    @model_validator(mode="after")
    def _topic_is_an_exception_class(self) -> Self:
        if self.topic not in EXCEPTION_CLASSES:
            raise ValueError(f"case {self.id}: topic {self.topic!r} is not one of the twelve exception classes")
        return self


class ToolCase(CaseBase):
    mode: Literal["tool"]
    tool_set: str
    expected_tool: str


class StructuredCase(CaseBase):
    mode: Literal["structured"]
    output_schema: str


Case = ToolCase | StructuredCase


class CaseFile(Strict):
    schema_id: Literal["a4-a3-bakeoff-cases/1"] = Field(alias="schema")
    note: str
    system_instruction: str
    tool_instruction: str
    structured_instruction: str
    cases: tuple[Annotated[Case, Field(discriminator="mode")], ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _references_resolve(self) -> Self:
        ids = [case.id for case in self.cases]
        repeated = sorted({case_id for case_id in ids if ids.count(case_id) > 1})
        if repeated:
            raise ValueError(f"case ids must be unique; repeated: {', '.join(repeated)}")
        for case in self.cases:
            if isinstance(case, ToolCase):
                if case.tool_set not in TOOL_SETS:
                    raise ValueError(f"case {case.id}: unknown tool set {case.tool_set!r}")
                if case.expected_tool not in {tool.name for tool in TOOL_SETS[case.tool_set]}:
                    raise ValueError(f"case {case.id}: {case.expected_tool!r} is not in tool set {case.tool_set!r}")
            elif case.output_schema not in OUTPUT_SCHEMAS:
                raise ValueError(f"case {case.id}: unknown response schema {case.output_schema!r}")
        return self

    def case(self, case_id: str) -> Case:
        for case in self.cases:
            if case.id == case_id:
                return case
        raise ConfigError(f"no case has the id {case_id!r}")


def load_cases(path: Path) -> tuple[CaseFile, str]:
    """The validated case file and the SHA-256 digest of the file it was read from."""
    try:
        data = path.read_bytes()
    except OSError as error:
        raise ConfigError(f"cannot read the cases {path}: {error.strerror}") from None
    try:
        case_file = CaseFile.model_validate_json(data)
    except ValidationError as error:
        raise ConfigError(f"the cases {path} are not valid: {describe(error)}") from None
    return case_file, file_digest(data)


def feedback_text(reason: str) -> str:
    """The note that the next attempt appends to the case text after a rejected reply."""
    if len(reason) > FEEDBACK_REASON_LIMIT:
        reason = reason[: FEEDBACK_REASON_LIMIT - 3] + "..."
    return f"Your previous reply was rejected: {reason}. Reply again and follow the instructions exactly."


def tool_steer(case: ToolCase) -> str:
    """The sentence that names the expected tool, the same on every route."""
    return f"Use the {case.expected_tool} tool."


def build_request(
    case_file: CaseFile,
    case: Case,
    feedback: str | None = None,
    style: RequestStyle = PORTABLE,
    max_output_tokens: int | None = None,
) -> ModelRequest:
    """The request of one attempt in the route's style.

    A tool case names its expected tool after the case text, in every style. A structured case also
    states its full draft schema in the instructions, so that every provider sees the formats that
    its copy leaves to the descriptions. max_output_tokens replaces the candidate's own output bound
    when it is given (the sustained-rate probe).
    """
    parts = [case.prompt]
    if isinstance(case, ToolCase):
        parts.append(tool_steer(case))
    if feedback is not None:
        parts.append(feedback)
    user = "\n\n".join(parts)
    if isinstance(case, ToolCase):
        tools = tuple(
            ToolDefinition(tool.name, tool.description, style.adapt(tool.parameters))
            for tool in TOOL_SETS[case.tool_set]
        )
        return ModelRequest(
            system=f"{case_file.system_instruction}\n\n{case_file.tool_instruction}",
            user=user,
            tools=tools,
            max_output_tokens=max_output_tokens,
        )
    schema = OUTPUT_SCHEMAS[case.output_schema]
    system = (
        f"{case_file.system_instruction}\n\n{case_file.structured_instruction}\n"
        f"{json.dumps(schema, separators=(',', ':'))}"
    )
    return ModelRequest(
        system=system,
        user=user,
        output_name=case.output_schema,
        output_schema=style.adapt(schema),
        max_output_tokens=max_output_tokens,
    )
