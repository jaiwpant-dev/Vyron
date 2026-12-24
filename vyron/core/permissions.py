"""Permission gate: risk tiers and confirmation policy."""

from __future__ import annotations

from enum import Enum

from vyron.core.models import RiskTier, ToolSpec


class PermissionDecision(str, Enum):
    ALLOW = "allow"
    CONFIRM = "confirm"
    STRONG_CONFIRM = "strong_confirm"
    DENY = "deny"


def evaluate(tier: RiskTier, *, tool_registered: bool = True) -> PermissionDecision:
    """Decide what a step needs before it may run.

    Unregistered tools are always denied: VYRON can only do what a
    registered, allowlisted tool explicitly permits.
    """
    if not tool_registered:
        return PermissionDecision.DENY
    if tier in (RiskTier.READ_ONLY, RiskTier.LOW):
        return PermissionDecision.ALLOW
    if tier is RiskTier.CONSEQUENTIAL:
        return PermissionDecision.CONFIRM
    return PermissionDecision.STRONG_CONFIRM


def requires_confirmation(decision: PermissionDecision) -> bool:
    return decision in (PermissionDecision.CONFIRM, PermissionDecision.STRONG_CONFIRM)


def step_requires_confirmation(spec: ToolSpec) -> bool:
    """Whether the runner must ask before this tool's step runs.

    A tool that confirms "during" execution (at the consequential
    moment, e.g. before submitting a filled form) must not also be
    gated before the step, or the user would be asked twice.
    """
    if spec.confirmation_mode == "during":
        return False
    if spec.requires_confirmation:
        return True
    return requires_confirmation(evaluate(spec.risk_tier, tool_registered=True))
