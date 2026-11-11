"""The routing policy: ordered rules of ADR 0021 section 5 as one pure function.

``decide`` reads only the task properties, a snapshot of the router state and
the settings. It performs no I/O, so every rule is covered by table tests.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from a3_router.classify import TaskProperties
from a3_router.config import Settings

Target = Literal["local", "cloud"]
LOCAL: Target = "local"
CLOUD: Target = "cloud"

RULE_AUXILIARY = "auxiliary_task"
RULE_PRIVACY = "privacy_sensitive"
RULE_PRIVACY_LOCAL_UNAVAILABLE = "privacy_sensitive_local_unavailable"
RULE_LONG_CONTEXT = "long_context"
RULE_REASONING = "reasoning_heavy"
RULE_TOOL_TASK = "tool_task"
RULE_CLOUD_RATE_LIMITED = "cloud_rate_limited"
RULE_RATE_LIMIT_SIMULATED = "rate_limit_simulated"
RULE_SIMPLE = "simple_task"
RULE_SIMPLE_LOCAL_UNAVAILABLE = "simple_task_local_unavailable"
RULE_DEFAULT_CLOUD = "default_cloud"

# Rules whose cloud leg uses the reasoning model; every other rule uses the
# general model.
REASONING_MODEL_RULES = frozenset({RULE_REASONING, RULE_LONG_CONTEXT})

# When a local attempt fails and the cloud answers instead, the result is
# logged under the matching "local unavailable" name (ADR 0005).
LOCAL_FAILOVER_REASONS: dict[str, str] = {
    RULE_PRIVACY: RULE_PRIVACY_LOCAL_UNAVAILABLE,
    RULE_SIMPLE: RULE_SIMPLE_LOCAL_UNAVAILABLE,
}

# The documented private-task policy (ADR 0005). The README quotes this sentence.
PRIVACY_POLICY_SENTENCE = (
    "A request with an explicit privacy marker is answered by the local model "
    "when it is available; when the local model is unavailable the request is "
    "answered by the cloud model and logged as privacy_sensitive_local_unavailable."
)

# Rule table in evaluation order: (rule, condition, target). For the README.
RULE_TABLE: tuple[tuple[str, str, str], ...] = (
    (RULE_AUXILIARY, "helper call: no tools and a short system prompt", "local if up, else cloud"),
    (RULE_PRIVACY, "privacy marker in the latest or an earlier user message; local up", "local"),
    (RULE_PRIVACY_LOCAL_UNAVAILABLE, "same marker; local down", "cloud"),
    (RULE_LONG_CONTEXT, "estimated prompt tokens above the local prompt budget", "cloud"),
    (RULE_REASONING, "reasoning cue or a long user message", "cloud"),
    (RULE_TOOL_TASK, "mail, calendar, search, weather or reminder wording", "cloud"),
    (
        RULE_CLOUD_RATE_LIMITED,
        "cloud-bound work while a 429 cooldown is active; local up and the prompt fits "
        f"the local context window (logged as {RULE_RATE_LIMIT_SIMULATED} when the "
        "simulation switch is the cause)",
        "local",
    ),
    (RULE_SIMPLE, "short greeting, arithmetic or one-line fact question; local up", "local"),
    (RULE_SIMPLE_LOCAL_UNAVAILABLE, "same; local down", "cloud"),
    (RULE_DEFAULT_CLOUD, "anything else", "cloud"),
)


@dataclass(frozen=True)
class StateSnapshot:
    """The router state a decision depends on."""

    local_available: bool
    cloud_cooldown: bool
    simulate_429: bool


@dataclass(frozen=True)
class Decision:
    """Where a turn goes, why, and which model name is sent upstream.

    ``cloud_bound_rule`` is set only when a rate-limit rule redirected work that
    another rule had sent to the cloud; it names that other rule.
    """

    target: Target
    rule: str
    model: str
    cloud_bound_rule: str = ""


def cloud_model_for(rule: str, requested_model: str, settings: Settings) -> str:
    """Pick the cloud model for a rule; an unset setting keeps the caller's model."""
    if rule in REASONING_MODEL_RULES:
        configured = settings.cloud_reasoning_model
    else:
        configured = settings.cloud_general_model
    return configured or requested_model


def _base_rule(props: TaskProperties, local_up: bool, settings: Settings) -> tuple[Target, str]:
    """First matching rule, before the rate-limit redirect is considered."""
    if props.is_auxiliary:
        return (LOCAL if local_up else CLOUD), RULE_AUXILIARY
    if props.privacy or props.privacy_in_history:
        if local_up:
            return LOCAL, RULE_PRIVACY
        return CLOUD, RULE_PRIVACY_LOCAL_UNAVAILABLE
    if props.est_prompt_tokens > settings.local_prompt_budget_tokens:
        return CLOUD, RULE_LONG_CONTEXT
    if props.reasoning_heavy:
        return CLOUD, RULE_REASONING
    if props.tool_task:
        return CLOUD, RULE_TOOL_TASK
    if props.simple:
        if local_up:
            return LOCAL, RULE_SIMPLE
        return CLOUD, RULE_SIMPLE_LOCAL_UNAVAILABLE
    return CLOUD, RULE_DEFAULT_CLOUD


def decide(props: TaskProperties, state: StateSnapshot, settings: Settings) -> Decision:
    """Apply the ordered rules and return the route for a new turn.

    The rate-limit rule sits after the rules that bind work to the cloud
    (``long_context``, ``reasoning_heavy``, ``tool_task``) and before
    ``simple_task``: it redirects cloud-bound work to the local model while the
    cloud is rate limited, provided the local model is up and the prompt fits
    its context window. ``*_local_unavailable`` routes stay on the cloud because
    there is nowhere else to go.
    """
    target, rule = _base_rule(props, state.local_available, settings)
    if target == LOCAL:
        return Decision(LOCAL, rule, settings.local_model)

    cloud_blocked = state.simulate_429 or state.cloud_cooldown
    fits_local = props.est_prompt_tokens <= settings.local_context_tokens
    if cloud_blocked and state.local_available and fits_local:
        redirect = RULE_RATE_LIMIT_SIMULATED if state.simulate_429 else RULE_CLOUD_RATE_LIMITED
        return Decision(LOCAL, redirect, settings.local_model, cloud_bound_rule=rule)
    return Decision(CLOUD, rule, cloud_model_for(rule, props.requested_model, settings))
