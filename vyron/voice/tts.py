"""Text-to-speech interface (Alpha 0.5).

Planned provider: Piper local voices (Hindi + English). Speech must be
interruptible by STOP. Not implemented yet.
"""

from __future__ import annotations

from typing import Protocol


class TextToSpeech(Protocol):
    def speak(self, text: str, language: str = "en") -> None: ...

    def stop(self) -> None:
        """Immediately halt speech (STOP semantics)."""
        ...


class NotImplementedTextToSpeech:
    def speak(self, text: str, language: str = "en") -> None:
        raise NotImplementedError("Text-to-speech arrives in Alpha 0.5.")

    def stop(self) -> None:
        return None
