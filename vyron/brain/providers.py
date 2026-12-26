"""Free-tier LLM provider adapters (stdlib HTTP only, no SDK dependency).

- Gemini (primary): Google AI Studio free tier via Google's NATIVE
  ``generateContent`` endpoint,
  ``https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent``
- Groq (fallback): GroqCloud free plan, OpenAI-compatible
  ``https://api.groq.com/openai/v1``

Only the user's command text and the tool schemas are ever sent. API keys
are passed in by the caller (from environment/.env), used solely in the
auth header, and never logged or included in error messages.

Auth differs per provider: Groq takes ``Authorization: Bearer``.
Gemini uses the ``x-goog-api-key`` header on the native endpoint,
which works for both legacy AIza keys and newer AQ. auth keys.
Google's OpenAI-compatible endpoint is unusable with AQ. keys
(Bearer => HTTP 400; x-goog-api-key alone => HTTP 400 "Missing or
invalid Authorization header"), so it is not used.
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

    def complete(
        self, system_prompt: str, user_prompt: str,
        json_mode: bool | None = None, temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> str:
        """Return the model's reply text, or raise ProviderError.

        ``json_mode=None`` keeps the provider default (JSON for the
        planner); chat passes ``json_mode=False`` for natural text
        inside the JSON envelope the planner still expects... in
        practice the envelope stays JSON, so this only relaxes the
        provider-side forced-JSON setting when asked.
        """
        ...


# Transport seam for tests: (url, headers, payload_bytes, timeout) -> bytes
Transport = Callable[[str, dict, bytes, float], bytes]

# A real application User-Agent is required: Cloudflare in front of
# api.groq.com blocks urllib's default "Python-urllib/3.x" agent with
# HTTP 403 error code 1010 (Browser Integrity Check).
USER_AGENT = "VYRON/0.16.0 (+https://github.com/jaiwpant-dev/Vyron)"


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


def _post_json(provider_name, url, headers, body, timeout, transport):
    """POST JSON, mapping transport/HTTP failures to ProviderError."""
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
        **headers,
    }
    try:
        return transport(url, headers, json.dumps(body).encode("utf-8"), timeout)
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
        raise ProviderError(provider_name, kind, detail, status=exc.code) from None
    except TimeoutError:
        raise ProviderError(provider_name, "timeout") from None
    except urllib.error.URLError as exc:
        kind = "timeout" if isinstance(exc.reason, TimeoutError) else "network"
        raise ProviderError(provider_name, kind) from None
    except OSError:
        raise ProviderError(provider_name, "network") from None


class OpenAICompatibleProvider:
    """Chat-completions client (Groq adapter)."""

    def __init__(
        self,
        name: str,
        base_url: str,
        api_key: str,
        model: str,
        timeout_seconds: float = 20.0,
        json_mode: bool = False,
        transport: Optional[Transport] = None,
    ) -> None:
        self.name = name
        self.model = model
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._timeout = timeout_seconds
        self._json_mode = json_mode
        self._transport = transport or _urllib_transport

    def complete(
        self, system_prompt: str, user_prompt: str,
        json_mode: bool | None = None, temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> str:
        return self.complete_messages(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            json_mode=json_mode, temperature=temperature,
            max_tokens=max_tokens,
        )

    def complete_messages(
        self, messages, json_mode: bool | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> str:
        body: dict = {
            "model": self.model,
            "messages": list(messages),
            "temperature": 0 if temperature is None else temperature,
        }
        if max_tokens:
            body["max_tokens"] = int(max_tokens)
        if self._json_mode if json_mode is None else json_mode:
            body["response_format"] = {"type": "json_object"}
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self._api_key}",
        }
        raw = _post_json(
            self.name, f"{self._base_url}/chat/completions",
            headers, body, self._timeout, self._transport,
        )
        try:
            data = json.loads(raw.decode("utf-8"))
            content = data["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise ProviderError(self.name, "bad_response") from None
        if not isinstance(content, str) or not content.strip():
            raise ProviderError(self.name, "bad_response", "empty reply")
        return content


class GeminiProvider:
    """Gemini free tier via Google's native generateContent endpoint.

    Native (not OpenAI-compatible) because AQ. auth keys fail on the
    compatibility endpoint both with and without Bearer auth; the
    native endpoint accepts them via ``x-goog-api-key``.
    """

    name = "Gemini"
    _BASE = "https://generativelanguage.googleapis.com/v1beta/models"

    def __init__(
        self,
        api_key: str,
        model: str,
        timeout_seconds: float = 20.0,
        transport: Optional[Transport] = None,
    ) -> None:
        self.model = model
        self._api_key = api_key
        self._timeout = timeout_seconds
        self._transport = transport or _urllib_transport

    def complete(
        self, system_prompt: str, user_prompt: str,
        json_mode: bool | None = None, temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> str:
        return self.complete_messages(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            json_mode=json_mode, temperature=temperature,
            max_tokens=max_tokens,
        )

    def complete_messages(
        self, messages, json_mode: bool | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> str:
        generation: dict = {
            "temperature": 0 if temperature is None else temperature,
        }
        if max_tokens:
            generation["maxOutputTokens"] = int(max_tokens)
        if json_mode is None or json_mode:
            generation["responseMimeType"] = "application/json"
        system_text = "\n".join(
            str(m.get("content", "")) for m in messages
            if m.get("role") == "system"
        )
        contents = [
            {
                "role": "model" if m.get("role") == "assistant" else "user",
                "parts": [{"text": str(m.get("content", ""))}],
            }
            for m in messages if m.get("role") != "system"
        ] or [{"role": "user", "parts": [{"text": ""}]}]
        body = {
            "systemInstruction": {"parts": [{"text": system_text}]},
            "contents": contents,
            "generationConfig": generation,
        }
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self._api_key,
        }
        url = f"{self._BASE}/{self.model}:generateContent"
        raw = _post_json(
            self.name, url, headers, body, self._timeout, self._transport
        )
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, AttributeError):
            raise ProviderError(self.name, "bad_response") from None
        if not isinstance(data, dict):
            raise ProviderError(self.name, "bad_response")
        candidates = data.get("candidates")
        if isinstance(candidates, list) and candidates:
            candidate = candidates[0] if isinstance(candidates[0], dict) else {}
            parts = (candidate.get("content") or {}).get("parts") or []
            text = "".join(
                part["text"]
                for part in parts
                if isinstance(part, dict) and isinstance(part.get("text"), str)
            )
            if text.strip():
                return text
            finish = candidate.get("finishReason")
            detail = f"empty reply (finishReason: {finish})" if finish else "empty reply"
            raise ProviderError(self.name, "bad_response", detail)
        feedback = data.get("promptFeedback") or {}
        block = feedback.get("blockReason") if isinstance(feedback, dict) else None
        detail = f"blocked (blockReason: {block})" if block else "empty reply"
        raise ProviderError(self.name, "bad_response", detail)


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


class NvidiaProvider(OpenAICompatibleProvider):
    """NVIDIA Build free/prototyping endpoint (second brain).

    A larger hosted model than the Groq default, useful as fallback
    when Groq is rate-limited and for longer answers. Trial access
    is for prototyping/evaluation, not production.
    """

    def __init__(self, api_key: str, model: str, **kwargs) -> None:
        super().__init__(
            name="NVIDIA",
            base_url="https://integrate.api.nvidia.com/v1",
            api_key=api_key,
            model=model,
            json_mode=False,
            **kwargs,
        )
