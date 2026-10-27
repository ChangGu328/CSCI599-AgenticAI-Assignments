"""A LangChain chat model whose every call goes through the router (`LLMExecutor`).

LCEL chains take a chat model. `RoutedChatModel` is that model for one call site:
each invocation asks the router for a decision, hands the decision to `on_route`
(which emits the `llm_route` trace event) before the provider is called, falls back
on failure, and reports the completed call to `on_result`. The M2 chain
(`src.rag.chain.build_rag_chain`) and the agents' LCEL steps use it, so no model
call bypasses the router.

`bind_tools` passes tool schemas through to the executor, which binds them on
whichever provider the router picks. A call that every provider fails raises
`LLMCallFailed`; the agent or graph node captures it in state.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
from collections.abc import Callable, Sequence
from typing import Any

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import Runnable
from pydantic import ConfigDict

from src.llm.executor import LLMExecutor, LLMResult, RouteListener
from src.llm.signals import CallSite, RouteSignals

ResultListener = Callable[[LLMResult], None]


class RoutedChatModel(BaseChatModel):
    """Route, call, and fall back through `LLMExecutor` for one call site."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    executor: LLMExecutor
    call_site: CallSite
    signals: RouteSignals = RouteSignals()
    on_route: RouteListener | None = None
    on_result: ResultListener | None = None
    deadline: float | None = None

    @property
    def _llm_type(self) -> str:
        return "routed-chat-model"

    @property
    def _identifying_params(self) -> dict[str, Any]:
        return {"call_site": self.call_site.value}

    def bind_tools(  # type: ignore[override]
        self, tools: Sequence[Any], **kwargs: Any
    ) -> Runnable[Any, BaseMessage]:
        return self.bind(tools=list(tools), **kwargs)

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        result = await self.executor.ainvoke(
            self.call_site,
            self.signals,
            messages,
            tools=kwargs.get("tools"),
            on_route=self.on_route,
            deadline=self.deadline,
        )
        if self.on_result is not None:
            self.on_result(result)
        return ChatResult(generations=[ChatGeneration(message=result.message)])

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        """Synchronous callers (for example a sync LCEL `invoke`) run the async path
        on a private event loop in a worker thread."""
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(asyncio.run, self._agenerate(messages, stop, None, **kwargs))
            return future.result()
