"""Speech-to-text interface (Alpha 0.5).

Planned provider: Groq free-tier Whisper with a local faster-whisper
offline fallback (architecture doc section 8.1). Not implemented yet.
"""

from __future__ import annotations

from typing import Protocol


class SpeechToText(Protocol):
    def transcribe(self, audio: bytes, languages: tuple[str, ...] = ("hi", "en")) -> str:
        """Transcribe a bounded audio recording to text."""
        ...


class NotImplementedSpeechToText:
    """Honest placeholder: raises instead of pretending to listen."""

    def transcribe(self, audio: bytes, languages: tuple[str, ...] = ("hi", "en")) -> str:
        raise NotImplementedError("Speech-to-text arrives in Alpha 0.5.")
