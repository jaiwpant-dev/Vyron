"""Planning: turn a request into a validated plan, or refuse honestly.

The deterministic planner handles known commands locally. The Alpha 0.3
brain planner (vyron.brain) wraps it and adds free-tier LLM planning for
free-form requests behind this same interface; LLM output goes through
the identical registry validation and permission gate.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from vyron.core import permissions
from vyron.core.models import PlanStep
from vyron.core.router import route
from vyron.tools.registry import RegistryError, ToolRegistry


@dataclass
class Plan:
    intent: str
    language: str
    steps: list[PlanStep] = field(default_factory=list)
    # Optional short reply from the planner, shown before step results.
    reply: str = ""


@dataclass
class Refusal:
    reason: str
    language: str = "en"


class Planner(Protocol):
    def plan(self, request: str) -> Plan | Refusal: ...


class DeterministicPlanner:
    """Plans only what the deterministic router understands."""

    def __init__(self, registry: ToolRegistry) -> None:
        self._registry = registry

    def plan(self, request: str) -> Plan | Refusal:
        routed = route(request)
        if not routed.matched:
            return Refusal(reason=routed.refusal, language=routed.language)
        if not self._registry.is_registered(routed.tool_name):
            return Refusal(
                reason=f"The '{routed.tool_name}' capability is not available.",
                language=routed.language,
            )
        try:
            arguments = self._registry.validate_arguments(
                routed.tool_name, routed.arguments
            )
        except RegistryError as exc:
            return Refusal(reason=str(exc), language=routed.language)
        spec = self._registry.get_spec(routed.tool_name)
        decision = permissions.evaluate(spec.risk_tier, tool_registered=True)
        if decision is permissions.PermissionDecision.DENY:
            return Refusal(
                reason="That action is not permitted.", language=routed.language
            )
        step = PlanStep(
            description=routed.description,
            tool_name=routed.tool_name,
            arguments=arguments,
            risk_tier=spec.risk_tier,
            requires_confirmation=permissions.step_requires_confirmation(spec),
            cancellable=spec.cancellable,
        )
        return Plan(intent=routed.intent, language=routed.language, steps=[step])
