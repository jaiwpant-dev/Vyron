"""Authorised-speaker check interface (Alpha 0.6).

Speaker authorisation is separate from wake-word detection and is a
convenience/security signal, never sole proof of identity for sensitive
actions. Not implemented yet.
"""

from __future__ import annotations

from typing import Protocol


class SpeakerAuthoriser(Protocol):
    def is_authorised(self, audio: bytes) -> bool: ...


class NotImplementedSpeakerAuthoriser:
    def is_authorised(self, audio: bytes) -> bool:
        raise NotImplementedError("Speaker authorisation arrives in Alpha 0.6.")
