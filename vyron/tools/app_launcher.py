"""Safe application launching.

Only allowlisted application IDs can be launched. The ID-to-executable
mapping lives in the platform adapter; user or model text never supplies a
raw path or shell string, and no shell is involved in launching.
"""

from __future__ import annotations

import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Any, Mapping, Optional, Protocol

from vyron.core.cancellation import CancellationToken
from vyron.core.models import (
    ArgumentSpec,
    RiskTier,
    ToolResult,
    ToolSpec,
    VerificationStatus,
)

ALLOWED_APP_IDS = frozenset({"calculator", "notepad"})

# Fixed allowlist mapping. Values are executable names resolved by Windows,
# never user input.
_WINDOWS_EXECUTABLES = {
    "calculator": "calc.exe",
    "notepad": "notepad.exe",
}


@dataclass
class LaunchOutcome:
    started: bool
    detail: str
    pid: Optional[int] = None


class AppLauncherAdapter(Protocol):
    """Platform boundary for launching allowlisted applications."""

    def launch(self, app_id: str) -> LaunchOutcome: ...

    def is_running(self, app_id: str, pid: Optional[int]) -> Optional[bool]:
        """True/False if known, None if it cannot be determined."""
        ...


class WindowsAppLauncher:
    """Windows adapter. Uses fixed executable names, never a shell."""

    def __init__(self) -> None:
        self._processes: dict[str, subprocess.Popen] = {}

    def launch(self, app_id: str) -> LaunchOutcome:
        executable = _WINDOWS_EXECUTABLES.get(app_id)
        if executable is None:
            return LaunchOutcome(False, f"Application is not allowlisted: {app_id}")
        try:
            process = subprocess.Popen([executable], shell=False)
        except OSError as exc:
            return LaunchOutcome(False, f"Could not start {app_id}: {exc}")
        self._processes[app_id] = process
        # Give the process a brief moment; some Windows apps hand off to an
        # existing instance and the launcher process exits immediately, so
        # an exited launcher does not prove failure.
        time.sleep(0.2)
        return LaunchOutcome(True, f"Started {app_id}.", pid=process.pid)

    def is_running(self, app_id: str, pid: Optional[int]) -> Optional[bool]:
        process = self._processes.get(app_id)
        if process is None:
            return None
        if process.poll() is None:
            return True
        # Launcher exited: the app may have handed off to another process.
        # That cannot be confirmed from here, so report unknown honestly.
        return None


class UnsupportedPlatformLauncher:
    """Used on non-Windows platforms: fails honestly instead of pretending."""

    def launch(self, app_id: str) -> LaunchOutcome:
        return LaunchOutcome(
            False,
            f"Opening {app_id} is only supported on Windows in this version.",
        )

    def is_running(self, app_id: str, pid: Optional[int]) -> Optional[bool]:
        return None


def default_adapter() -> AppLauncherAdapter:
    if sys.platform.startswith("win"):
        return WindowsAppLauncher()
    return UnsupportedPlatformLauncher()


class OpenAppTool:
    """Tool: open an allowlisted application by ID."""

    def __init__(self, adapter: Optional[AppLauncherAdapter] = None) -> None:
        self._adapter = adapter or default_adapter()

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="open_app",
            description="Open an allowlisted desktop application by ID.",
            input_schema={
                "app_id": ArgumentSpec(
                    type=str,
                    required=True,
                    allowed_values=ALLOWED_APP_IDS,
                    description="Allowlisted application ID.",
                )
            },
            risk_tier=RiskTier.LOW,
            cancellable=False,
            timeout_seconds=15.0,
            idempotent=False,
            verify=self._verify,
        )

    def __call__(
        self, arguments: Mapping[str, Any], token: CancellationToken
    ) -> ToolResult:
        app_id = str(arguments["app_id"])
        outcome = self._adapter.launch(app_id)
        if not outcome.started:
            return ToolResult.fail(outcome.detail)
        return ToolResult.ok(outcome.detail, app_id=app_id, pid=outcome.pid)

    def _verify(
        self, arguments: Mapping[str, Any], result: ToolResult
    ) -> VerificationStatus:
        running = self._adapter.is_running(
            str(arguments.get("app_id", "")), result.data.get("pid")
        )
        if running is True:
            return VerificationStatus.VERIFIED
        if running is False:
            return VerificationStatus.FAILED
        return VerificationStatus.NOT_VERIFIED
