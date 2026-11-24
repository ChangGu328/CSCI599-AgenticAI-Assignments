"""The A2A client side of spike A-1, run by the desk-like service against the gate-like service.

Each scenario uses the SDK's own client: it resolves the agent card, creates a JSON-RPC client from
it with streaming off (so every send is a blocking SendMessage), and records every exchange on the
wire. The scenarios:

- round-trip: send, the task parks in input-required; follow-up message, completed; GetTask.
- park: send, the task parks in input-required (the probe then forces a new revision of gate).
- resume: GetTask on the parked task (read back from the database by the new revision), follow-up
  message, completed, GetTask.
- cancel: send, the task parks; CancelTask, canceled; GetTask.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from importlib import metadata
from typing import Any

import httpx
from a2a.client import A2ACardResolver, Client, ClientConfig, ClientFactory
from a2a.types.a2a_pb2 import (
    CancelTaskRequest,
    GetTaskRequest,
    Message,
    Part,
    Role,
    SendMessageRequest,
    Task,
    TaskState,
)
from a2a.utils.errors import A2AError

from .capture import WireCapture

SCENARIOS = ("round-trip", "park", "resume", "cancel")
REQUEST_TEXT = "Confirm the delivery for invoice INV-SPIKE-0001."
FOLLOW_UP_TEXT = "DN-SPIKE-0001"
INPUT_REQUIRED = TaskState.Name(TaskState.TASK_STATE_INPUT_REQUIRED)
COMPLETED = TaskState.Name(TaskState.TASK_STATE_COMPLETED)
CANCELED = TaskState.Name(TaskState.TASK_STATE_CANCELED)


class ScenarioError(Exception):
    """A step returned something other than what the scenario expects."""


@dataclass
class ScenarioResult:
    scenario: str
    passed: bool = False
    task_id: str | None = None
    context_id: str | None = None
    states: list[str] = field(default_factory=list)
    error: str | None = None
    exchanges: list[dict[str, Any]] = field(default_factory=list)
    sdk_version: str = field(default_factory=lambda: metadata.version("a2a-sdk"))

    def as_dict(self) -> dict[str, Any]:
        return {
            "scenario": self.scenario,
            "passed": self.passed,
            "task_id": self.task_id,
            "context_id": self.context_id,
            "states": self.states,
            "error": self.error,
            "exchanges": self.exchanges,
            "client_sdk_version": self.sdk_version,
        }


def _message(text: str, task_id: str = "", context_id: str = "") -> SendMessageRequest:
    return SendMessageRequest(
        message=Message(
            role=Role.ROLE_USER,
            message_id=uuid.uuid4().hex,
            parts=[Part(text=text)],
            task_id=task_id,
            context_id=context_id,
        )
    )


class _Steps:
    """The client calls of one scenario, each checked against the state it must reach."""

    def __init__(self, client: Client, result: ScenarioResult) -> None:
        self._client = client
        self._result = result

    def _expect(self, task: Task, state: str) -> Task:
        name = TaskState.Name(task.status.state)
        self._result.states.append(name)
        if name != state:
            raise ScenarioError(f"expected {state}, got {name}")
        return task

    async def send(self, text: str, state: str, task_id: str = "", context_id: str = "") -> Task:
        async for response in self._client.send_message(_message(text, task_id, context_id)):
            if response.HasField("task"):
                task = self._expect(response.task, state)
                self._result.task_id = task.id
                self._result.context_id = task.context_id
                return task
            raise ScenarioError("the agent answered with a message instead of a task")
        raise ScenarioError("the agent sent no response")

    async def get(self, task_id: str, state: str) -> Task:
        return self._expect(await self._client.get_task(GetTaskRequest(id=task_id)), state)

    async def cancel(self, task_id: str, state: str) -> Task:
        return self._expect(await self._client.cancel_task(CancelTaskRequest(id=task_id)), state)


async def _play(steps: _Steps, scenario: str, task_id: str, context_id: str) -> None:
    if scenario == "round-trip":
        task = await steps.send(REQUEST_TEXT, INPUT_REQUIRED)
        await steps.send(FOLLOW_UP_TEXT, COMPLETED, task.id, task.context_id)
        await steps.get(task.id, COMPLETED)
    elif scenario == "park":
        await steps.send(REQUEST_TEXT, INPUT_REQUIRED)
    elif scenario == "resume":
        parked = await steps.get(task_id, INPUT_REQUIRED)
        await steps.send(FOLLOW_UP_TEXT, COMPLETED, parked.id, context_id or parked.context_id)
        await steps.get(parked.id, COMPLETED)
    elif scenario == "cancel":
        task = await steps.send(REQUEST_TEXT, INPUT_REQUIRED)
        await steps.cancel(task.id, CANCELED)
        await steps.get(task.id, CANCELED)
    else:
        raise ScenarioError(f"unknown scenario {scenario!r}")


async def run_scenario(
    scenario: str,
    gate_url: str,
    http: httpx.AsyncClient,
    capture: WireCapture,
    *,
    task_id: str = "",
    context_id: str = "",
) -> ScenarioResult:
    """Runs one scenario against the A2A server at gate_url. `http` carries the caller's identity
    and the capture's hooks; the SDK adds the A2A-Version header to it."""
    result = ScenarioResult(scenario, task_id=task_id or None, context_id=context_id or None)
    try:
        card = await A2ACardResolver(http, gate_url).get_agent_card()
        client = ClientFactory(ClientConfig(httpx_client=http, streaming=False, polling=False)).create(card)
        await _play(_Steps(client, result), scenario, task_id, context_id)
        result.passed = True
    except (A2AError, ScenarioError, ValueError) as error:
        # Kept whole, never cut here: the message can name gate's URL, and only the local probe knows
        # every identifier, so it redacts the message first and cuts it after (a2a_link.probe).
        result.error = f"{type(error).__name__}: {error}"
    result.exchanges = capture.records()
    return result
