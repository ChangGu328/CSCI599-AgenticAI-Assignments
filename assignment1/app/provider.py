"""Streaming OpenAI adapter with a fixed endpoint and no implicit remote tracing."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, aclosing
from typing import Self, cast

import httpx
from langchain_core.language_models import LanguageModelInput
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, message_chunk_to_message
from langchain_core.runnables import Runnable
from langchain_core.tools import BaseTool
from langchain_openai import ChatOpenAI
from langsmith import tracing_context
from openai import (
    APIConnectionError,
    APIError,
    APITimeoutError,
    AuthenticationError,
    RateLimitError,
)

from app.agent import OUTPUT_TRUNCATED, answer_deadline
from app.errors import ServiceError
from app.settings import Settings

ENDPOINT = "https://api.openai.com/v1"
NO_REASONING_MODELS = frozenset({"gpt-5.6-sol", "gpt-5.4-mini-2026-03-17"})


def _budget_truncated_text(reply: AIMessage) -> bool:
    """Only text cut by the output budget is usable; a cut-off tool call never runs."""
    details = reply.response_metadata.get("incomplete_details")
    return (
        reply.response_metadata.get("status") == "incomplete"
        and isinstance(details, dict)
        and details.get("reason") == "max_output_tokens"
        and not reply.tool_calls
        and not reply.invalid_tool_calls
        and bool(reply.text.strip())
    )


def _deadline_answer(merged: AIMessageChunk | None) -> AIMessage:
    """Keep text streamed before the soft deadline; a partial tool call is never usable."""
    timeout = ServiceError("request_timeout", 504, "The request exceeded its time limit.")
    if merged is None or merged.tool_call_chunks:
        raise timeout
    partial = message_chunk_to_message(merged)
    if (
        not isinstance(partial, AIMessage)
        or partial.tool_calls
        or partial.invalid_tool_calls
        or not partial.text.strip()
    ):
        raise timeout
    return AIMessage(
        content=partial.content,
        response_metadata={
            "status": "incomplete",
            "incomplete_details": {"reason": "turn_deadline"},
            OUTPUT_TRUNCATED: True,
        },
    )


class OpenAIChatModel:
    """Own both HTTP clients and close them with the application lifespan."""

    def __init__(
        self,
        model: Runnable[LanguageModelInput, AIMessage],
        sync_client: httpx.Client,
        async_client: httpx.AsyncClient,
    ) -> None:
        self._model = model
        self._sync = sync_client
        self._async = async_client

    @classmethod
    async def create(cls, settings: Settings, tools: list[BaseTool] | None = None) -> Self:
        """Transfer client ownership only after the complete provider is initialized."""
        for name in ("openai", "httpx", "httpcore", "langsmith"):
            logging.getLogger(name).setLevel(logging.CRITICAL)
        async with AsyncExitStack() as cleanup:
            sync_client = httpx.Client(trust_env=False, timeout=settings.model_timeout_seconds)
            cleanup.callback(sync_client.close)
            async_client = httpx.AsyncClient(
                trust_env=False, timeout=settings.model_timeout_seconds
            )
            cleanup.push_async_callback(async_client.aclose)
            model = ChatOpenAI(
                model=settings.model,
                api_key=settings.openai_key,
                base_url=ENDPOINT,
                openai_proxy="",
                http_client=sync_client,
                http_async_client=async_client,
                use_responses_api=True,
                use_previous_response_id=False,
                store=False,
                max_retries=0,
                timeout=settings.model_timeout_seconds,
                max_completion_tokens=settings.max_output_tokens,
                reasoning_effort="none" if settings.model in NO_REASONING_MODELS else None,
                callbacks=[],
                verbose=False,
                cache=False,
            )
            # Retain optional MCP schema fields; the gateway validates each real invocation.
            active = (
                model.bind_tools(tools, tool_choice="auto", strict=False, parallel_tool_calls=False)
                if tools
                else model
            )
            provider = cls(active, sync_client, async_client)
            cleanup.pop_all()
            return provider

    async def complete(self, messages: list[BaseMessage]) -> AIMessage:
        """Stream one response; the model timeout bounds inactivity between chunks."""
        deadline = answer_deadline()
        timer = asyncio.timeout(None if deadline is None else max(0.0, deadline - time.monotonic()))
        merged: AIMessageChunk | None = None
        try:
            with tracing_context(enabled=False, parent=False):
                stream = cast(
                    AsyncGenerator[AIMessage],
                    self._model.astream(messages, config={"callbacks": []}),
                )
                async with aclosing(stream), timer:
                    async for chunk in stream:
                        if not isinstance(chunk, AIMessageChunk):
                            raise ServiceError(
                                "invalid_model_response",
                                502,
                                "The model returned an invalid response.",
                            )
                        merged = chunk if merged is None else merged + chunk
        except TimeoutError:
            if not timer.expired():
                raise ServiceError("model_timeout", 504, "The model response timed out.") from None
            return _deadline_answer(merged)
        except APITimeoutError:
            raise ServiceError("model_timeout", 504, "The model response timed out.") from None
        except (AuthenticationError, RateLimitError, APIConnectionError):
            raise ServiceError(
                "model_unavailable", 503, "The model service is unavailable."
            ) from None
        except APIError:
            raise ServiceError(
                "model_failure", 502, "The model request could not be completed."
            ) from None
        reply = message_chunk_to_message(merged) if merged is not None else None
        if not isinstance(reply, AIMessage):
            raise ServiceError(
                "invalid_model_response", 502, "The model returned an invalid response."
            )
        metadata = reply.response_metadata
        if metadata.get("status") == "completed" and not metadata.get("incomplete_details"):
            return reply
        if _budget_truncated_text(reply):
            return reply.model_copy(
                update={"response_metadata": {**metadata, OUTPUT_TRUNCATED: True}}
            )
        raise ServiceError(
            "incomplete_model_response", 502, "The model did not complete its answer."
        )

    async def aclose(self) -> None:
        try:
            await self._async.aclose()
        finally:
            self._sync.close()
