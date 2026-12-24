"""Built-in read-only tools: help and status."""

from __future__ import annotations

from typing import Any, Callable, Mapping, Optional

from vyron.core.cancellation import CancellationToken
from vyron.core.models import RiskTier, ToolResult, ToolSpec, VerificationStatus
from vyron.tools.app_launcher import AppLauncherAdapter, OpenAppTool
from vyron.tools.registry import ToolRegistry

HELP_TEXT = (
    "I can currently: show this help ('help'), report status ('status'), "
    "open Calculator ('open calculator' or 'calculator kholo'), and open "
    "Notepad ('open notepad' or 'notepad kholo'). Voice and free-form "
    "commands arrive in later versions."
)


def _help_tool(
    arguments: Mapping[str, Any], token: CancellationToken
) -> ToolResult:
    result = ToolResult.ok(HELP_TEXT)
    result.verification = VerificationStatus.VERIFIED
    return result


def help_spec() -> ToolSpec:
    return ToolSpec(
        name="help",
        description="Show available commands.",
        risk_tier=RiskTier.READ_ONLY,
        cancellable=True,
        timeout_seconds=5.0,
        idempotent=True,
    )


def status_spec() -> ToolSpec:
    return ToolSpec(
        name="status",
        description="Report VYRON status.",
        risk_tier=RiskTier.READ_ONLY,
        cancellable=True,
        timeout_seconds=5.0,
        idempotent=True,
    )


def build_default_registry(
    status_provider: Optional[Callable[[], str]] = None,
    app_adapter: Optional[AppLauncherAdapter] = None,
) -> ToolRegistry:
    """Registry with the Alpha 0.2 tool set.

    ``status_provider`` is wired after engine creation (the engine needs
    the registry first); until then status reports a basic line.
    """
    registry = ToolRegistry()
    registry.register(help_spec(), _help_tool)

    def _status_tool(
        arguments: Mapping[str, Any], token: CancellationToken
    ) -> ToolResult:
        text = status_provider() if status_provider else "VYRON core is running."
        result = ToolResult.ok(text)
        result.verification = VerificationStatus.VERIFIED
        return result

    registry.register(status_spec(), _status_tool)
    open_app = OpenAppTool(app_adapter)
    registry.register(open_app.spec, open_app)
    return registry
