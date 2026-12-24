"""Safe application and folder launching.

Only allowlisted application/folder IDs can be opened. The ID-to-target
mapping lives in the platform adapters; user or model text never supplies
a raw path or shell string, and no shell is involved in launching.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional, Protocol

from vyron.core.cancellation import CancellationToken
from vyron.core.models import (
    ArgumentSpec,
    RiskTier,
    ToolResult,
    ToolSpec,
    VerificationStatus,
)

ALLOWED_APP_IDS = frozenset(
    {
        "calculator",
        "notepad",
        "chrome",
        "edge",
        "vscode",
        "explorer",
        "settings",
        "paint",
        "task_manager",
    }
)

APP_DISPLAY_NAMES = {
    "calculator": "Calculator",
    "notepad": "Notepad",
    "chrome": "Google Chrome",
    "edge": "Microsoft Edge",
    "vscode": "Visual Studio Code",
    "explorer": "File Explorer",
    "settings": "Settings",
    "paint": "Paint",
    "task_manager": "Task Manager",
}

ALLOWED_FOLDER_IDS = frozenset(
    {"downloads", "documents", "desktop", "pictures", "music", "videos", "home"}
)

FOLDER_DISPLAY_NAMES = {
    "downloads": "Downloads",
    "documents": "Documents",
    "desktop": "Desktop",
    "pictures": "Pictures",
    "music": "Music",
    "videos": "Videos",
    "home": "Home folder",
}

# Fixed allowlist of launch targets: candidate argument vectors tried in
# order. Bare executable names resolved by Windows, or fixed install paths
# built from Windows environment variables ({PF}=Program Files,
# {PF86}=Program Files (x86), {LOCAL}=%LocalAppData%). Never user input.
_WINDOWS_TARGETS: dict[str, list[list[str]]] = {
    "calculator": [["calc.exe"]],
    "notepad": [["notepad.exe"]],
    "chrome": [
        [r"{PF}\Google\Chrome\Application\chrome.exe"],
        [r"{PF86}\Google\Chrome\Application\chrome.exe"],
        [r"{LOCAL}\Google\Chrome\Application\chrome.exe"],
        ["chrome.exe"],
    ],
    "edge": [
        [r"{PF86}\Microsoft\Edge\Application\msedge.exe"],
        [r"{PF}\Microsoft\Edge\Application\msedge.exe"],
        ["msedge.exe"],
    ],
    "vscode": [
        [r"{LOCAL}\Programs\Microsoft VS Code\Code.exe"],
        [r"{PF}\Microsoft VS Code\Code.exe"],
        [r"{PF86}\Microsoft VS Code\Code.exe"],
        ["code.cmd"],
    ],
    "explorer": [["explorer.exe"]],
    "settings": [["explorer.exe", "ms-settings:"]],
    "paint": [["mspaint.exe"]],
    "task_manager": [["taskmgr.exe"]],
}


def _expand(template: str, environ: Mapping[str, str]) -> str:
    return (
        template.replace("{PF86}", environ.get("ProgramFiles(x86)", ""))
        .replace("{PF}", environ.get("ProgramFiles", ""))
        .replace("{LOCAL}", environ.get("LOCALAPPDATA", ""))
    )


def windows_launch_candidates(
    app_id: str, environ: Optional[Mapping[str, str]] = None
) -> list[list[str]]:
    """Fixed candidate argument vectors for an allowlisted app ID."""
    env = os.environ if environ is None else environ
    return [
        [_expand(part, env) for part in candidate]
        for candidate in _WINDOWS_TARGETS.get(app_id, [])
    ]


def folder_path(folder_id: str, home: Optional[Path] = None) -> Optional[Path]:
    """Known user-profile folder for an allowlisted folder ID."""
    base = Path.home() if home is None else home
    mapping = {
        "downloads": base / "Downloads",
        "documents": base / "Documents",
        "desktop": base / "Desktop",
        "pictures": base / "Pictures",
        "music": base / "Music",
        "videos": base / "Videos",
        "home": base,
    }
    return mapping.get(folder_id)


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


class FolderOpenerAdapter(Protocol):
    """Platform boundary for opening allowlisted folders."""

    def open_folder(self, folder_id: str) -> LaunchOutcome: ...

    def is_open(self, folder_id: str, pid: Optional[int]) -> Optional[bool]:
        """True/False if known, None if it cannot be determined."""
        ...


class WindowsAppLauncher:
    """Windows adapter. Uses fixed targets only, never a shell."""

    def __init__(self) -> None:
        self._processes: dict[str, subprocess.Popen] = {}

    def launch(self, app_id: str) -> LaunchOutcome:
        candidates = windows_launch_candidates(app_id)
        if not candidates:
            return LaunchOutcome(False, f"Application is not allowlisted: {app_id}")
        display = APP_DISPLAY_NAMES.get(app_id, app_id)
        last_error: Optional[OSError] = None
        for argv in candidates:
            if os.path.isabs(argv[0]) and not os.path.exists(argv[0]):
                continue
            try:
                process = subprocess.Popen(argv, shell=False)
            except OSError as exc:
                last_error = exc
                continue
            self._processes[app_id] = process
            # Some Windows apps hand off to an existing instance and the
            # launcher exits immediately; that does not prove failure.
            time.sleep(0.2)
            return LaunchOutcome(True, f"Started {display}.", pid=process.pid)
        if last_error is not None:
            return LaunchOutcome(False, f"Could not start {display}: {last_error}")
        return LaunchOutcome(
            False, f"{display} does not appear to be installed on this computer."
        )

    def is_running(self, app_id: str, pid: Optional[int]) -> Optional[bool]:
        process = self._processes.get(app_id)
        if process is None:
            return None
        if process.poll() is None:
            return True
        # Launcher exited: app may have handed off; report unknown honestly.
        return None


class WindowsFolderOpener:
    """Opens allowlisted user-profile folders in File Explorer."""

    def __init__(self) -> None:
        self._processes: dict[str, subprocess.Popen] = {}

    def open_folder(self, folder_id: str) -> LaunchOutcome:
        path = folder_path(folder_id)
        if path is None:
            return LaunchOutcome(False, f"Folder is not allowlisted: {folder_id}")
        display = FOLDER_DISPLAY_NAMES.get(folder_id, folder_id)
        if not path.is_dir():
            return LaunchOutcome(
                False, f"The {display} folder was not found on this computer."
            )
        try:
            process = subprocess.Popen(["explorer.exe", str(path)], shell=False)
        except OSError as exc:
            return LaunchOutcome(False, f"Could not open the {display} folder: {exc}")
        self._processes[folder_id] = process
        time.sleep(0.2)
        return LaunchOutcome(True, f"Opened the {display} folder.", pid=process.pid)

    def is_open(self, folder_id: str, pid: Optional[int]) -> Optional[bool]:
        # Explorer hands off to the existing shell process, so whether the
        # folder window is open cannot be confirmed from here.
        return None


class UnsupportedPlatformLauncher:
    """Used on non-Windows platforms: fails honestly instead of pretending."""

    def launch(self, app_id: str) -> LaunchOutcome:
        display = APP_DISPLAY_NAMES.get(app_id, app_id)
        return LaunchOutcome(
            False, f"Opening {display} is only supported on Windows in this version."
        )

    def is_running(self, app_id: str, pid: Optional[int]) -> Optional[bool]:
        return None


class UnsupportedPlatformFolderOpener:
    def open_folder(self, folder_id: str) -> LaunchOutcome:
        display = FOLDER_DISPLAY_NAMES.get(folder_id, folder_id)
        return LaunchOutcome(
            False,
            f"Opening the {display} folder is only supported on Windows "
            "in this version.",
        )

    def is_open(self, folder_id: str, pid: Optional[int]) -> Optional[bool]:
        return None


def default_adapter() -> AppLauncherAdapter:
    if sys.platform.startswith("win"):
        return WindowsAppLauncher()
    return UnsupportedPlatformLauncher()


def default_folder_adapter() -> FolderOpenerAdapter:
    if sys.platform.startswith("win"):
        return WindowsFolderOpener()
    return UnsupportedPlatformFolderOpener()


class OpenAppTool:
    """Tool: open an allowlisted application by ID."""

    def __init__(self, adapter: Optional[AppLauncherAdapter] = None) -> None:
        self._adapter = adapter or default_adapter()

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="open_app",
            description=(
                "Open an allowlisted desktop application by ID "
                "(calculator, notepad, chrome, edge, vscode, explorer, "
                "settings, paint, task_manager). 'Browser' means chrome."
            ),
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


class OpenFolderTool:
    """Tool: open an allowlisted user folder by ID."""

    def __init__(self, adapter: Optional[FolderOpenerAdapter] = None) -> None:
        self._adapter = adapter or default_folder_adapter()

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="open_folder",
            description=(
                "Open an allowlisted user folder by ID (downloads, "
                "documents, desktop, pictures, music, videos, home) "
                "in File Explorer."
            ),
            input_schema={
                "folder_id": ArgumentSpec(
                    type=str,
                    required=True,
                    allowed_values=ALLOWED_FOLDER_IDS,
                    description="Allowlisted folder ID.",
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
        folder_id = str(arguments["folder_id"])
        outcome = self._adapter.open_folder(folder_id)
        if not outcome.started:
            return ToolResult.fail(outcome.detail)
        return ToolResult.ok(outcome.detail, folder_id=folder_id, pid=outcome.pid)

    def _verify(
        self, arguments: Mapping[str, Any], result: ToolResult
    ) -> VerificationStatus:
        is_open = self._adapter.is_open(
            str(arguments.get("folder_id", "")), result.data.get("pid")
        )
        if is_open is True:
            return VerificationStatus.VERIFIED
        if is_open is False:
            return VerificationStatus.FAILED
        return VerificationStatus.NOT_VERIFIED
