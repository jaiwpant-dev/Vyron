"""Free-tier LLM provider adapters (stdlib HTTP only, no SDK dependency).

Both providers expose an OpenAI-compatible chat-completions endpoint:

- Gemini (primary): Google AI Studio free tier,
  ``https://generativelanguage.googleapis.com/v1beta/openai``
- Groq (fallback): GroqCloud free plan,
  ``https://api.groq.com/openai/v1``

Only the user's command text and the tool schemas are ever sent. API keys
are passed in by the caller (from environment/.env), used solely in the
auth header, and never logged or included in error messages.

Auth styles differ per provider: Groq takes ``Authorization: Bearer``.
Gemini must NOT: Google's newer AQ. auth keys reject Bearer on the
OpenAI-compatible endpoint with HTTP 400 ("Multiple authentication
credentials received" / "Invalid Auth key"), while the
``x-goog-api-key`` header alone works for both AIza and AQ. keys.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Callable, Optional, Protocol


class ProviderError(Exception):
    """A provider call failed. ``kind`` is safe to show to the user."""

    def __init__(
        self,
        provider: str,
        kind: str,
        detail: str = "",
        status: int | None = None,
    ) -> None:
        self.provider = provider
        self.kind = kind  # quota | auth | network | timeout | http | bad_response
        self.detail = detail
        self.status = status
        super().__init__(f"{provider}: {kind}" + (f" ({detail})" if detail else ""))


class ChatProvider(Protocol):
    name: str
    model: str

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        """Return the model's reply text, or raise ProviderError."""
        ...


# Transport seam for tests: (url, headers, payload_bytes, timeout) -> bytes
Transport = Callable[[str, dict, bytes, float], bytes]


def _urllib_transport(url: str, headers: dict, payload: bytes, timeout: float) -> bytes:
    request = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def _extract_error_message(body: object) -> str:
    """Pull a provider error message from dict/list/str shaped bodies.

    Handles ``{"error": {"message": ...}}``, ``{"error": "..."}``,
    list-wrapped ``[{"error": {...}}]`` (Gemini), ``{"message": ...}``
    and a bare string body. Returns "" when nothing usable is found.
    """
    if isinstance(body, list):
        for item in body:
            message = _extract_error_message(item)
            if message:
                return message
        return ""
    if isinstance(body, str):
        return body.strip()
    if isinstance(body, dict):
        error = body.get("error")
        if isinstance(error, dict):
            message = error.get("message") or error.get("status") or ""
            return str(message).strip()
        if isinstance(error, str):
            return error.strip()
        message = body.get("message")
        if isinstance(message, str):
            return message.strip()
    return ""


class OpenAICompatibleProvider:
    """Chat-completions client shared by the Gemini and Groq adapters."""

    def __init__(
        self,
        name: str,
        base_url: str,
        api_key: str,
        model: str,
        timeout_seconds: float = 20.0,
        json_mode: bool = False,
        transport: Optional[Transport] = None,
        auth_style: str = "bearer",  # "bearer" | "x-goog-api-key"
    ) -> None:
        self.name = name
        self.model = model
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._timeout = timeout_seconds
        self._json_mode = json_mode
        self._transport = transport or _urllib_transport
        self._auth_style = auth_style

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        body: dict = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0,
        }
        if self._json_mode:
            body["response_format"] = {"type": "json_object"}
        headers = {"Content-Type": "application/json"}
        if self._auth_style == "x-goog-api-key":
            # Gemini: key ONLY here, never also as Bearer (AQ. keys 400).
            headers["x-goog-api-key"] = self._api_key
        else:
            headers["Authorization"] = f"Bearer {self._api_key}"
        url = f"{self._base_url}/chat/completions"
        try:
            raw = self._transport(
                url, headers, json.dumps(body).encode("utf-8"), self._timeout
            )
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                kind = "quota"
            elif exc.code in (401, 403):
                kind = "auth"
            else:
                kind = "http"
            # Extract only the provider's error message for diagnostics.
            # It is sanitised again before display; the raw body and the
            # request (which carries the key) are never echoed.
            message = ""
            try:
                raw_error = exc.read().decode("utf-8", "replace")
                try:
                    message = _extract_error_message(json.loads(raw_error))
                except ValueError:
                    message = raw_error.strip()[:300]
            except Exception:
                message = ""
            detail = f"HTTP {exc.code}" + (f": {message}" if message else "")
            raise ProviderError(
                self.name, kind, detail, status=exc.code
            ) from None
        except TimeoutError:
            raise ProviderError(self.name, "timeout") from None
        except urllib.error.URLError as exc:
            kind = "timeout" if isinstance(exc.reason, TimeoutError) else "network"
            raise ProviderError(self.name, kind) from None
        except OSError:
            raise ProviderError(self.name, "network") from None

        try:
            data = json.loads(raw.decode("utf-8"))
            content = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise ProviderError(self.name, "bad_response") from None
        if not isinstance(content, str) or not content.strip():
            raise ProviderError(self.name, "bad_response", "empty reply")
        return content


class GeminiProvider(OpenAICompatibleProvider):
    """Gemini free tier via Google AI Studio (primary brain)."""

    def __init__(self, api_key: str, model: str, **kwargs) -> None:
        super().__init__(
            name="Gemini",
            base_url="https://generativelanguage.googleapis.com/v1beta/openai",
            api_key=api_key,
            model=model,
            json_mode=False,  # prompt-constrained JSON; validated locally
            auth_style="x-goog-api-key",
            **kwargs,
        )


class GroqProvider(OpenAICompatibleProvider):
    """Groq free plan (fallback brain)."""

    def __init__(self, api_key: str, model: str, **kwargs) -> None:
        super().__init__(
            name="Groq",
            base_url="https://api.groq.com/openai/v1",
            api_key=api_key,
            model=model,
            json_mode=True,
            **kwargs,
        )
