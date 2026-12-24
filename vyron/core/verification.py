"""Post-action verification and honest result labelling."""

from __future__ import annotations

from typing import Any, Mapping

from vyron.core.models import ToolResult, ToolSpec, VerificationStatus


def plain_verification_label(status: VerificationStatus) -> str:
    """Plain-language verification wording for user-facing messages.

    Raw values such as "verified"/"not_verified" are core vocabulary and
    must never be shown to the user (Alpha 0.4 wording rule).
    """
    return {
        VerificationStatus.VERIFIED: "checked",
        VerificationStatus.NOT_VERIFIED: "could not confirm",
        VerificationStatus.FAILED: "check failed",
        VerificationStatus.NOT_APPLICABLE: "no check needed",
    }[status]


def verify_step(
    spec: ToolSpec, arguments: Mapping[str, Any], result: ToolResult
) -> VerificationStatus:
    """Decide what VYRON may claim about a finished step.

    A tool returning without an exception is not automatically success.
    Without a verify hook, a claimed success is reported as not_verified.
    """
    if not result.success:
        return VerificationStatus.FAILED
    if result.verification is not VerificationStatus.NOT_APPLICABLE:
        return result.verification
    if spec.verify is None:
        return VerificationStatus.NOT_VERIFIED
    try:
        return spec.verify(arguments, result)
    except Exception:
        return VerificationStatus.NOT_VERIFIED
