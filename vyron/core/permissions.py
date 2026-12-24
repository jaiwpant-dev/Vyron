"""Permission gate: risk tiers and confirmation policy."""

from __future__ import annotations

from enum import Enum

from vyron.core.models import RiskTier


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
