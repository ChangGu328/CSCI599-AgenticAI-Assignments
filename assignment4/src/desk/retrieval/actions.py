"""The closed action type of the retrieval subgraph and the citations a chooser proposes with each action.

Plan Section 4.3 and ADR 0017, item 3e: each round the chooser picks one action of a closed type, and the
subgraph dispatches it in its own node through the tool policy (desk.safety.tool_policy), whose closed list
already holds the four retrieval tools: search_documents, open_section, list_amendments and stop_retrieval.
An action of another kind, or with arguments its model refuses, is denied by the policy and is never run.

- search_documents(need, scope, document_kind): a search for one open need; the query text is written by
  code from the need (desk.retrieval.search.query_text), never by the chooser;
- open_section(target): the full text of a listed section (S1, S2, ...) or the target of a typed pointer
  (P1, P2, ...), which code resolves against the registry (desk.retrieval.pointers);
- list_amendments(): the text of the vendor's amendment documents, registered or not;
- stop_retrieval(): the end of the loop; it is not a round.

With each action the chooser may propose citations: which section answers which need, with a span copied from
the section. The proposal schema has no boolean field and no field that grades relevance (ADR 0017, item 3c;
check T-RAG-08): a need counts as covered only when its proposed citation passes the citation verifier.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .search import DocumentKind, SearchScope

ACTION_KINDS: tuple[str, ...] = ("search_documents", "open_section", "list_amendments", "stop_retrieval")
NEED_HANDLE = r"N[0-9]{1,2}"
SECTION_HANDLE = r"S[0-9]{1,3}"
TARGET_HANDLE = r"(?:S[0-9]{1,3}|P[0-9]{1,3})"
MAX_CITATIONS = 12
MAX_SPAN = 400


class _Arguments(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class SearchArguments(_Arguments):
    need: str = Field(pattern=NEED_HANDLE)
    scope: SearchScope
    document_kind: DocumentKind


class OpenArguments(_Arguments):
    target: str = Field(pattern=TARGET_HANDLE)


class NoArguments(_Arguments):
    pass


class ActionResult(_Arguments):
    """What a retrieval tool returns to the subgraph, as the tool-call event records it (code text and ids)."""

    kind: Literal["search_documents", "open_section", "list_amendments", "stop_retrieval"]
    section_handles: tuple[str, ...] = ()
    listed_handles: tuple[str, ...] = ()
    query: str | None = None
    ranker: str | None = None
    record: dict[str, Any] | None = None
    detail: str | None = None


ARGUMENT_MODELS: dict[str, type[_Arguments]] = {
    "search_documents": SearchArguments,
    "open_section": OpenArguments,
    "list_amendments": NoArguments,
    "stop_retrieval": NoArguments,
}


class ProposedCitation(BaseModel):
    """A proposal: section (a handle the chooser was shown) answers need, quoting span from its text."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    need: str = Field(pattern=NEED_HANDLE)
    section: str = Field(pattern=SECTION_HANDLE)
    span: str = Field(min_length=1, max_length=MAX_SPAN)


class Choice(BaseModel):
    """One parsed answer of a chooser: the action's kind and raw arguments, and the proposals it holds.

    The kind and the arguments stay raw here: the tool policy decides whether they form an action of the closed
    type. Proposals that do not fit ProposedCitation are kept apart as refused, with their count.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: str = Field(max_length=64)
    arguments: dict[str, Any] = Field(default_factory=dict)
    citations: tuple[ProposedCitation, ...] = Field(default=(), max_length=MAX_CITATIONS)
    refused_citations: int = Field(default=0, ge=0)

    @property
    def stops(self) -> bool:
        return self.kind == "stop_retrieval"

    def as_json(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "arguments": self.arguments,
            "citations": [citation.model_dump() for citation in self.citations],
            "refused_citations": self.refused_citations,
        }


class ChoiceError(ValueError):
    """An answer that is not an object of the output schema at all; the case cannot use it."""


_ACTION_FIELDS = {
    "search_documents": ("need", "scope", "document_kind"),
    "open_section": ("target",),
    "list_amendments": (),
    "stop_retrieval": (),
}


def parse_choice(answer: Any) -> Choice:
    """The chooser's answer as a Choice. The action keeps the fields of its kind; a kind outside the closed list
    keeps every field, so that the tool policy, not this parser, refuses it."""
    if not isinstance(answer, dict) or not isinstance(answer.get("action"), dict):
        raise ChoiceError("the answer holds no action object")
    action = answer["action"]
    kind = action.get("kind")
    if not isinstance(kind, str):
        raise ChoiceError("the action names no kind")
    names = _ACTION_FIELDS.get(kind)
    if names is None:
        arguments = {key: value for key, value in action.items() if key != "kind"}
    else:
        arguments = {name: action.get(name) for name in names}
    proposals: list[ProposedCitation] = []
    refused = 0
    raw = answer.get("citations") or []
    for item in raw if isinstance(raw, list) else []:
        try:
            proposals.append(ProposedCitation.model_validate(item))
        except ValidationError:
            refused += 1
    if len(proposals) > MAX_CITATIONS:
        refused += len(proposals) - MAX_CITATIONS
        proposals = proposals[:MAX_CITATIONS]
    return Choice(kind=kind[:64], arguments=arguments, citations=tuple(proposals), refused_citations=refused)


def output_schema() -> dict[str, Any]:
    """The JSON Schema of a chooser's answer: proposals first, then one action. No boolean and no grade."""
    nullable_string = {"type": ["string", "null"]}
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["citations", "action"],
        "properties": {
            "citations": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["need", "section", "span"],
                    "properties": {
                        "need": {"type": "string"},
                        "section": {"type": "string"},
                        "span": {"type": "string"},
                    },
                },
            },
            "action": {
                "type": "object",
                "additionalProperties": False,
                "required": ["kind", "need", "scope", "document_kind", "target"],
                "properties": {
                    "kind": {"type": "string", "enum": list(ACTION_KINDS)},
                    "need": nullable_string,
                    "scope": {"type": ["string", "null"], "enum": [*(scope.value for scope in SearchScope), None]},
                    "document_kind": {
                        "type": ["string", "null"],
                        "enum": [*(kind.value for kind in DocumentKind), None],
                    },
                    "target": nullable_string,
                },
            },
        },
    }
