"""Speech-to-text via Groq Whisper (Alpha 0.8; wake word 0.11).

The recording (WAV bytes, held in memory) is uploaded as a multipart
form to Groq's OpenAI-compatible transcription endpoint using only
the standard library, with the same transport seam and User-Agent as
the brain providers. Cloudflare in front of api.groq.com blocks
urllib's default agent (HTTP 403, error 1010), so the VYRON
User-Agent header is required, exactly as for the brain.

No ``language`` field is sent, so Whisper auto-detects English,
Hindi, and Hinglish (Roman-script Hindi). A short prompt biases
transcription towards command-style Hinglish spelling.

Privacy: audio is sent to Groq only for a command the user chose to
record - push-to-talk, or after the local wake word was heard.
Standby wake-word audio is processed on-device and never sent. The
API key comes
from the existing config/.env loader and is used solely in the auth
header; it never appears in errors or logs.
"""

from __future__ import annotations

import json
import re
import urllib.error
import uuid
from typing import Optional, Protocol

from vyron.brain.providers import USER_AGENT, Transport, _urllib_transport

GROQ_TRANSCRIPTIONS_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
DEFAULT_STT_MODEL = "whisper-large-v3"
_TRANSCRIPTION_PROMPT = (
    "VYRON conversation and desktop commands in English, Hindi, "
    "or Hinglish (Roman Hindi), for example: hey vyron, kaise ho, "
    "kaisa hai, kya haal hai, calculator kholo, chrome kholo, "
    "downloads kholo, battery kitni hai, status batao, "
    "recursion kya hota hai, bhai aaj DSA mein maza aaya."
)


def looks_garbled(text: str) -> bool:
    """True for transcripts too broken to act on confidently.

    Alpha 0.13.1: a garbled transcript produced a confident wrong
    reply. Symbol-heavy or fragment text asks the user to repeat
    instead. Normal short commands ("status", "help", "bye", "hi")
    are fine.
    """
    cleaned = (text or "").strip()
    if not cleaned:
        return True
    letters = sum(ch.isalpha() for ch in cleaned)
    if letters == 0 or letters / max(len(cleaned), 1) < 0.5:
        return True
    words = cleaned.split()
    return (
        len(words) == 1
        and len(words[0]) <= 2
        and words[0].lower() not in {"hi", "ok", "bye"}
    )


class SttError(Exception):
    """Transcription failed. ``user_message`` is safe to show."""

    def __init__(self, kind: str, user_message: str) -> None:
        self.kind = kind  # not_configured | auth | quota | network |
        # timeout | http | bad_response | empty
        self.user_message = user_message
        super().__init__(f"stt: {kind}")


class SpeechToText(Protocol):
    def available(self) -> bool:
        """True when transcription is configured (key present)."""
        ...

    def transcribe(self, audio_wav: bytes) -> str:
        """Transcribe WAV bytes to text, or raise SttError."""
        ...


def build_multipart(
    fields: dict[str, str],
    file_field: str,
    filename: str,
    content_type: str,
    data: bytes,
    boundary: str,
) -> bytes:
    """Build a multipart/form-data body (stdlib only, testable)."""
    parts: list[bytes] = []
    for name, value in fields.items():
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"\r\n'
                f"\r\n{value}\r\n"
            ).encode("utf-8")
        )
    parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{file_field}"; '
            f'filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8")
        + data
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts)


class GroqWhisperSTT:
    """Groq free-plan Whisper transcription client."""

    def __init__(
        self,
        api_key: Optional[str],
        model: str = DEFAULT_STT_MODEL,
        timeout_seconds: float = 20.0,
        transport: Optional[Transport] = None,
    ) -> None:
        self._api_key = api_key
        self.model = model
        self._timeout = timeout_seconds
        self._transport = transport or _urllib_transport

    def available(self) -> bool:
        return bool(self._api_key)

    def transcribe(self, audio_wav: bytes) -> str:
        if not self._api_key:
            raise SttError(
                "not_configured",
                "Voice input needs a free Groq API key (the same key "
                "the Groq brain uses). Add one with "
                "'python -m vyron.setup_brain --groq' and restart "
                "VYRON. Typed commands still work.",
            )
        boundary = f"vyron-{uuid.uuid4().hex}"
        payload = build_multipart(
            fields={
                "model": self.model,
                "response_format": "json",
                "temperature": "0",
                "prompt": _TRANSCRIPTION_PROMPT,
            },
            file_field="file",
            filename="vyron-voice.wav",
            content_type="audio/wav",
            data=audio_wav,
            boundary=boundary,
        )
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Authorization": f"Bearer {self._api_key}",
        }
        try:
            raw = self._transport(
                GROQ_TRANSCRIPTIONS_URL, headers, payload, self._timeout
            )
        except urllib.error.HTTPError as exc:
            detail = self._http_error_detail(exc)
            raise self._map_http_error(exc.code, detail) from None
        except TimeoutError:
            raise SttError(
                "timeout",
                "Transcription timed out. Check your internet "
                "connection and try again, or type the command.",
            ) from None
        except urllib.error.URLError as exc:
            kind = "timeout" if isinstance(exc.reason, TimeoutError) else "network"
            raise SttError(
                kind,
                "I could not reach the transcription service. Check "
                "your internet connection and try again, or type "
                "the command.",
            ) from None
        except OSError:
            raise SttError(
                "network",
                "I could not reach the transcription service. Check "
                "your internet connection and try again, or type "
                "the command.",
            ) from None
        try:
            data = json.loads(raw.decode("utf-8"))
            text = data["text"]
        except (ValueError, KeyError, TypeError, AttributeError):
            raise SttError(
                "bad_response",
                "The transcription service sent an unexpected reply. "
                "Please try again, or type the command.",
            ) from None
        if not isinstance(text, str):
            raise SttError(
                "bad_response",
                "The transcription service sent an unexpected reply. "
                "Please try again, or type the command.",
            )
        if not text.strip():
            raise SttError(
                "empty",
                "I could not understand that recording. Please try "
                "again a little closer to the microphone, or type "
                "the command.",
            )
        return text.strip()

    def _http_error_detail(self, exc) -> str:
        """Short sanitised provider detail from an HTTP error body.

        Alpha 0.11 discarded the body, so every failure looked the
        same. The provider message (for example "Invalid API Key"
        or a model error) is now shown, sanitised: the API key and
        any bearer token are stripped, control characters removed,
        and the text truncated.
        """
        try:
            raw = exc.read(4096) if hasattr(exc, "read") else b""
        except Exception:
            raw = b""
        if not raw:
            return ""
        text = ""
        try:
            data = json.loads(raw.decode("utf-8", "replace"))
            if isinstance(data, dict):
                error = data.get("error")
                if isinstance(error, dict):
                    text = str(error.get("message") or "")
                if not text:
                    text = str(
                        data.get("message") or data.get("detail") or ""
                    )
        except (ValueError, AttributeError):
            text = raw.decode("utf-8", "replace")
        text = re.sub(r"<[^>]+>", " ", text)  # strip any HTML
        if self._api_key:
            text = text.replace(self._api_key, "[key hidden]")
        text = re.sub(
            r"(?i)bearer\s+[A-Za-z0-9._\-]+", "Bearer [hidden]", text
        )
        text = re.sub(r"[^\x20-\x7e]+", " ", text)
        return " ".join(text.split())[:160]

    @staticmethod
    def _map_http_error(code: int, detail: str = "") -> SttError:
        suffix = f" (HTTP {code}: {detail})" if detail else f" (HTTP {code})"
        if code in (401, 403):
            return SttError(
                "auth",
                "Groq rejected the API key for transcription"
                f"{suffix}. Check the GROQ_API_KEY in your .env "
                "file (see the README), or type the command.",
            )
        if code == 429:
            return SttError(
                "quota",
                "The free Groq transcription quota is exhausted "
                f"for now{suffix}. Please try again later, or "
                "type the command.",
            )
        return SttError(
            "http",
            f"Transcription failed{suffix}. Please try again, "
            "or type the command.",
        )
