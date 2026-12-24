"""Read-only system information: time/date, battery, OS, CPU/RAM, disk.

Standard library only. Battery state comes from the Windows
GetSystemPowerStatus API via ctypes; on other platforms (or when the
machine reports no battery) that is stated honestly instead of guessed.
"""

from __future__ import annotations

import os
import platform
import shutil
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

from vyron.core.cancellation import CancellationToken
from vyron.core.models import (
    ArgumentSpec,
    RiskTier,
    ToolResult,
    ToolSpec,
    VerificationStatus,
)

ALLOWED_TOPICS = frozenset({"all", "time", "battery", "system"})


@dataclass
class BatteryState:
    percent: Optional[int]  # None when the OS reports unknown
    charging: Optional[bool]  # None when unknown
    present: bool = True


def windows_battery() -> Optional[BatteryState]:
    """Battery via kernel32 GetSystemPowerStatus; None if unavailable."""
    if not sys.platform.startswith("win"):
        return None
    try:
        import ctypes

        class _PowerStatus(ctypes.Structure):
            _fields_ = [
                ("ACLineStatus", ctypes.c_ubyte),
                ("BatteryFlag", ctypes.c_ubyte),
                ("BatteryLifePercent", ctypes.c_ubyte),
                ("SystemStatusFlag", ctypes.c_ubyte),
                ("BatteryLifeTime", ctypes.c_ulong),
                ("BatteryFullLifeTime", ctypes.c_ulong),
            ]

        status = _PowerStatus()
        ok = ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status))
        if not ok:
            return None
        if status.BatteryFlag == 128:  # no system battery
            return BatteryState(percent=None, charging=None, present=False)
        percent = (
            None if status.BatteryLifePercent == 255 else int(status.BatteryLifePercent)
        )
        charging = None if status.ACLineStatus == 255 else status.ACLineStatus == 1
        return BatteryState(percent=percent, charging=charging, present=True)
    except Exception:
        return None


def _format_bytes(value: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.1f} TB"


def _total_ram_bytes() -> Optional[int]:
    try:
        pages = os.sysconf("SC_PHYS_PAGES")  # type: ignore[attr-defined]
        page_size = os.sysconf("SC_PAGE_SIZE")  # type: ignore[attr-defined]
        return int(pages) * int(page_size)
    except (AttributeError, ValueError, OSError):
        pass
    if sys.platform.startswith("win"):
        try:
            import ctypes

            class _MemoryStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = _MemoryStatus()
            status.dwLength = ctypes.sizeof(_MemoryStatus)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
                return int(status.ullTotalPhys)
        except Exception:
            return None
    return None


def format_system_info(
    topic: str = "all",
    now: Optional[datetime] = None,
    battery: Optional[BatteryState] = None,
    battery_checked: bool = False,
) -> str:
    """Readable summary for the Response panel. Pure and testable."""
    moment = now or datetime.now().astimezone()
    lines: list[str] = []

    if topic in ("all", "time"):
        lines.append(
            "Time: "
            + moment.strftime("%I:%M %p").lstrip("0")
            + " on "
            + moment.strftime("%A, %d %B %Y")
            + (f" ({moment.tzname()})" if moment.tzname() else "")
            + "."
        )

    if topic in ("all", "battery"):
        state = battery if battery_checked else windows_battery()
        if state is None:
            lines.append("Battery: could not be read on this computer.")
        elif not state.present:
            lines.append("Battery: no battery detected (desktop or AC only).")
        else:
            percent = (
                f"{state.percent}%" if state.percent is not None else "unknown level"
            )
            charge = (
                ", charging"
                if state.charging
                else ", not charging"
                if state.charging is False
                else ""
            )
            lines.append(f"Battery: {percent}{charge}.")

    if topic in ("all", "system"):
        lines.append(
            f"System: {platform.system()} {platform.release()} "
            f"({platform.machine()})."
        )
        cpu_count = os.cpu_count()
        processor = platform.processor() or platform.machine()
        lines.append(
            f"CPU: {processor}"
            + (f", {cpu_count} logical cores" if cpu_count else "")
            + "."
        )
        ram = _total_ram_bytes()
        if ram:
            lines.append(f"RAM: {_format_bytes(ram)} total.")
        try:
            usage = shutil.disk_usage(str(Path.home()))
            lines.append(
                f"Disk: {_format_bytes(usage.free)} free of "
                f"{_format_bytes(usage.total)}."
            )
        except OSError:
            lines.append("Disk: could not be read.")

    return "\n".join(lines)


class SystemInfoTool:
    """Tool: read-only time/battery/system summary."""

    def __init__(
        self,
        info_provider: Optional[Callable[[str], str]] = None,
    ) -> None:
        self._provider = info_provider or (lambda topic: format_system_info(topic))

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="system_info",
            description=(
                "Read-only system information: current time and date, "
                "battery level/charging, OS, CPU, RAM and disk summary. "
                "Topic is one of all, time, battery, system."
            ),
            input_schema={
                "topic": ArgumentSpec(
                    type=str,
                    required=False,
                    allowed_values=ALLOWED_TOPICS,
                    description="Which information to report (default all).",
                )
            },
            risk_tier=RiskTier.READ_ONLY,
            cancellable=True,
            timeout_seconds=5.0,
            idempotent=True,
        )

    def __call__(
        self, arguments: Mapping[str, Any], token: CancellationToken
    ) -> ToolResult:
        topic = str(arguments.get("topic") or "all")
        result = ToolResult.ok(self._provider(topic))
        result.verification = VerificationStatus.VERIFIED
        return result
