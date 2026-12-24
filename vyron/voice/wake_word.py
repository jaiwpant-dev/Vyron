"""Local wake-word interface (Alpha 0.6).

The wake phrase is "VYRON!". Detection runs locally; standby microphone
audio is never streamed to a cloud service. Not implemented yet.
"""

from __future__ import annotations

from typing import Callable, Protocol


class WakeWordDetector(Protocol):
    def start(self, on_detected: Callable[[], None]) -> None: ...

    def stop(self) -> None: ...


class NotImplementedWakeWordDetector:
    def start(self, on_detected: Callable[[], None]) -> None:
        raise NotImplementedError("Wake-word detection arrives in Alpha 0.6.")

    def stop(self) -> None:
        return None
