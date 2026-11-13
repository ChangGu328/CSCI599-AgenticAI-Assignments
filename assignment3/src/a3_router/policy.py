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
RULE_PRIVACY_EXCEEDS_LOCAL_WINDOW = "privacy_sensitive_exceeds_local_window"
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
REASONING_MODEL_RULES = frozenset(
    {RULE_REASONING, RULE_LONG_CONTEXT, RULE_PRIVACY_EXCEEDS_LOCAL_WINDOW}
)

# When a local attempt fails and the cloud answers instead, the result is
# logged under the matching "local unavailable" name (ADR 0005).
LOCAL_FAILOVER_REASONS: dict[str, str] = {
    RULE_PRIVACY: RULE_PRIVACY_LOCAL_UNAVAILABLE,
    RULE_SIMPLE: RULE_SIMPLE_LOCAL_UNAVAILABLE,
}

# The documented private-task policy (ADR 0005; ADR 0034 item D3 added the size
# clause). The README quotes this sentence.
PRIVACY_POLICY_SENTENCE = (
    "A request with an explicit privacy marker is answered by the local model "
    "when it is available and the estimated prompt fits the router working "
    "window; when the local model is unavailable the request is answered by the "
    "cloud model and logged as privacy_sensitive_local_unavailable, and when the "
    "estimated prompt is above the router working window the request is answered "
    "by the cloud model and logged as privacy_sensitive_exceeds_local_window."
)

# What a simple_task turn on the local model is sent without (ADR 0034 item T4
# option A part 3). The README quotes this sentence; the rule itself is applied
# in ``service`` and ``rewrite``.
SIMPLE_LOCAL_NO_TOOLS_SENTENCE = (
    f"A turn decided as {RULE_SIMPLE} and sent to the local model is sent without "
    "tool definitions, so the local model cannot call a tool on that turn; the "
    "tools are kept when the request already holds a tool call or the output of "
    "one, when the request demands a tool call, and on every other route and "
    f"reason, including a {RULE_SIMPLE} turn that is answered by the cloud."
)

# Every case in which text the user marked private can reach the cloud backend,
# as (name, description). The README lists exactly these and the tests assert
# each one by name (T-ROUTE-06). This describes the behaviour; it does not
# configure it. "Decided" means the call for which the service runs ``decide``:
# the first call of a turn, or a later call whose pinned route was lost.
PRIVATE_TEXT_CLOUD_CASES: tuple[tuple[str, str], ...] = (
    (
        "private_turn_exceeds_local_window",
        "A turn with a privacy marker in its latest or in an earlier user message has, "
        "on the call that decides the turn, an estimated prompt above the router working "
        "window. The deciding call is normally the first call of the turn; it is a later "
        "call when the route of the turn is no longer remembered (expired, evicted, or "
        "the proxy restarted), and a turn that began on the local model can then move to "
        "the cloud. The deciding call and the calls after it go to the cloud with the "
        f"whole conversation, logged as {RULE_PRIVACY_EXCEEDS_LOCAL_WINDOW}, whether the "
        "local model is available or not.",
    ),
    (
        "private_turn_local_unavailable",
        "A turn with a privacy marker in its latest or in an earlier user message, and "
        "with an estimated prompt inside the router working window, is decided while "
        "the local model is unavailable. Every call of that turn goes to the cloud "
        f"with the whole conversation, logged as {RULE_PRIVACY_LOCAL_UNAVAILABLE}.",
    ),
    (
        "private_turn_local_failed",
        "The local model was chosen for a marked turn, but before that call or a later "
        "call of the turn the local model had been reported unavailable (failed probes, "
        "or a failed local call of any request), or the local call itself failed before "
        "any byte of its reply reached the caller. That call and the rest of the turn "
        "are answered by the cloud with the whole conversation; the route_result line "
        f"shows {RULE_PRIVACY_LOCAL_UNAVAILABLE} with failover true.",
    ),
    (
        "auxiliary_call_without_local",
        "A helper call (for example title generation) made on a conversation that holds "
        "private text goes to the cloud when the local model is unavailable or its call "
        f"failed, logged as {RULE_AUXILIARY}. The privacy marker is not consulted for "
        "helper calls.",
    ),
    (
        "unmarked_private_text",
        "Only user messages present in the request are checked for a marker. Private "
        "content in tool output, email, web pages, assistant text or the system prompt, "
        "user wording without a marker, and a marked message the caller no longer sends "
        "are not recognized and follow the other rules, which can choose the cloud.",
    ),
)

# Rule table in evaluation order: (rule, condition, target). For the README.
RULE_TABLE: tuple[tuple[str, str, str], ...] = (
    (RULE_AUXILIARY, "helper call: no tools and a short system prompt", "local if up, else cloud"),
    (
        RULE_PRIVACY_EXCEEDS_LOCAL_WINDOW,
        "privacy marker in the latest or an earlier user message; estimated prompt "
        "tokens above the local working window",
        "cloud",
    ),
    (RULE_PRIVACY, "same marker; prompt inside the local working window; local up", "local"),
    (
        RULE_PRIVACY_LOCAL_UNAVAILABLE,
        "same marker; prompt inside the local working window; local down",
        "cloud",
    ),
    (RULE_LONG_CONTEXT, "estimated prompt tokens above the local prompt budget", "cloud"),
    (RULE_REASONING, "reasoning cue or a long user message", "cloud"),
    (RULE_TOOL_TASK, "mail, calendar, search, weather or reminder wording", "cloud"),
    (
        RULE_CLOUD_RATE_LIMITED,
        "cloud-bound work while a 429 cooldown is active; local up and the prompt fits "
        f"the local working window (logged as {RULE_RATE_LIMIT_SIMULATED} when the "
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
        # ADR 0034 item D3: the threshold is the working window, not the budget.
        if props.est_prompt_tokens > settings.local_context_tokens:
            return CLOUD, RULE_PRIVACY_EXCEEDS_LOCAL_WINDOW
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
    the router working window (``local_context_tokens``, ADR 0034 item D4).
    ``*_local_unavailable`` routes stay on the cloud because there is nowhere
    else to go, and a marked turn above the working window stays there because
    it does not fit.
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
