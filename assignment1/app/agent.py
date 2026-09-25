"""Bounded local conversation service using LangGraph's native checkpointer."""

from __future__ import annotations

import asyncio
import math
from dataclasses import dataclass, field
from typing import Annotated, Protocol, TypedDict

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langsmith import tracing_context

from app.errors import ServiceError

SYSTEM_INSTRUCTION = (
    "You are a helpful course assistant. Answer truthfully and concisely in English. "
    "Use the conversation history to answer follow-up questions. "
    "No tools are available in this local milestone. Do not claim to search the web, "
    "read files, query databases, or perform actions. Acknowledge uncertainty and "
    "unavailable information rather than inventing results."
)


class ChatModel(Protocol):
    """Small provider boundary; implementations return a native assistant message."""

    async def complete(self, messages: list[BaseMessage]) -> AIMessage: ...


@dataclass(frozen=True, slots=True)
class ChatResult:
    response: str
    input_tokens: int | None
    output_tokens: int | None
    turns: int


class ConversationState(TypedDict, total=False):
    messages: Annotated[list[BaseMessage], add_messages]
    pending_query: str
    turns: int


@dataclass(slots=True)
class _Session:
    """Admission metadata only; conversation history belongs to LangGraph."""

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    attempts: int = 0


def _answer(message: AIMessage, max_chars: int) -> AIMessage:
    """Keep only supported text and usage; discard provider response metadata."""
    if (
        message.tool_calls
        or message.invalid_tool_calls
        or message.additional_kwargs.get("tool_calls")
        or message.additional_kwargs.get("function_call")
    ):
        raise ServiceError(
            "invalid_model_response", 502, "The model returned an unsupported answer."
        )
    content = message.content
    if isinstance(content, str):
        text = content
    else:
        parts: list[str] = []
        for block in content:
            if isinstance(block, str):
                parts.append(block)
            elif block.get("type") == "text" and isinstance(block.get("text"), str):
                parts.append(block["text"])
            else:
                raise ServiceError(
                    "invalid_model_response", 502, "The model returned an unsupported answer."
                )
        text = "".join(parts)
    text = text.strip()
    if not text:
        raise ServiceError("invalid_model_response", 502, "The model returned an empty answer.")
    if len(text) > max_chars:
        raise ServiceError(
            "response_too_large", 502, "The model answer exceeded the response limit."
        )
    return AIMessage(content=text, usage_metadata=message.usage_metadata)


class ConversationAgent:
    """One process-lifetime graph with finite, non-evicting native session memory.

    Call from one asyncio event loop. The in-flight limit includes callers waiting
    for a session lock. A session has at most twice max_turns invocation attempts,
    bounding native checkpoint growth even when the provider repeatedly fails.
    Full sessions are rejected, never silently reset or trimmed. Restarting the
    process clears memory. Session IDs are routing keys, not authentication.
    """

    def __init__(
        self,
        model: ChatModel,
        *,
        max_sessions: int = 128,
        max_turns: int = 32,
        max_concurrent_requests: int = 8,
        request_timeout_seconds: float = 60.0,
        max_response_chars: int = 12000,
    ) -> None:
        for value in (max_sessions, max_turns, max_concurrent_requests, max_response_chars):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError("Conversation capacity limits must be positive integers.")
        if (
            isinstance(request_timeout_seconds, bool)
            or not math.isfinite(request_timeout_seconds)
            or request_timeout_seconds <= 0
        ):
            raise ValueError("The request timeout must be finite and positive.")
        self._model = model
        self._max_sessions = max_sessions
        self._max_turns = max_turns
        self._max_attempts = 2 * max_turns
        self._max_concurrent_requests = max_concurrent_requests
        self._request_timeout_seconds = request_timeout_seconds
        self._max_response_chars = max_response_chars
        self._sessions: dict[str, _Session] = {}
        self._in_flight = 0
        self.checkpointer = InMemorySaver()
        builder = StateGraph(ConversationState)
        builder.add_node("answer", self._complete)
        builder.add_edge(START, "answer")
        builder.add_edge("answer", END)
        self.graph = builder.compile(checkpointer=self.checkpointer)

    async def _complete(self, state: ConversationState) -> ConversationState:
        human = HumanMessage(content=state["pending_query"])
        history = state.get("messages", [])
        try:
            # Copies prevent a provider implementation from mutating checkpoint messages.
            messages: list[BaseMessage] = [SystemMessage(content=SYSTEM_INSTRUCTION)]
            messages.extend(message.model_copy(deep=True) for message in history)
            messages.append(human.model_copy(deep=True))
            result = await self._model.complete(messages)
            if not isinstance(result, AIMessage):
                raise ServiceError(
                    "invalid_model_response", 502, "The model returned an unsupported answer."
                )
            answer = _answer(result, self._max_response_chars)
        except ServiceError:
            raise
        except Exception:
            raise ServiceError(
                "model_unavailable", 502, "The model request could not be completed."
            ) from None
        # Failed requests do not append either message to successful conversation history.
        return {
            "messages": [human, answer],
            "pending_query": "",
            "turns": state.get("turns", 0) + 1,
        }

    async def reply(self, query: str, session_id: str) -> ChatResult:
        if self._in_flight >= self._max_concurrent_requests:
            raise ServiceError("service_busy", 503, "The service is busy. Please retry later.")
        session = self._sessions.get(session_id)
        if session is None:
            if len(self._sessions) >= self._max_sessions:
                raise ServiceError(
                    "session_capacity", 503, "The service has reached its session limit."
                )
            session = _Session()
            self._sessions[session_id] = session
        self._in_flight += 1
        config: RunnableConfig = {"configurable": {"thread_id": session_id}}
        try:
            async with asyncio.timeout(self._request_timeout_seconds), session.lock:
                snapshot = await self.graph.aget_state(config)
                turns = snapshot.values.get("turns", 0)
                if turns >= self._max_turns:
                    raise ServiceError(
                        "session_full", 409, "This session has reached its turn limit."
                    )
                if session.attempts >= self._max_attempts:
                    raise ServiceError(
                        "session_attempt_limit",
                        409,
                        "This session has reached its request attempt limit.",
                    )
                session.attempts += 1
                # An inherited tracing environment must not export private conversations.
                with tracing_context(enabled=False, parent=False):
                    state = await self.graph.ainvoke({"pending_query": query}, config=config)
                answer = state["messages"][-1]
                usage = answer.usage_metadata
                return ChatResult(
                    response=str(answer.content),
                    input_tokens=usage["input_tokens"] if usage is not None else None,
                    output_tokens=usage["output_tokens"] if usage is not None else None,
                    turns=state["turns"],
                )
        except TimeoutError:
            raise ServiceError(
                "request_timeout", 504, "The request exceeded its time limit."
            ) from None
        except ServiceError:
            raise
        except Exception:
            raise ServiceError(
                "agent_unavailable", 503, "The conversation could not be completed."
            ) from None
        finally:
            self._in_flight -= 1
