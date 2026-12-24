"""Post-action verification and honest result labelling."""

from __future__ import annotations

from typing import Any, Mapping

from vyron.core.models import ToolResult, ToolSpec, VerificationStatus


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
