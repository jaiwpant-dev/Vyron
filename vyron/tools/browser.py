"""Website and web-search tools (Alpha 0.5.1).

Only allowlisted site IDs can be opened, each mapped to a fixed HTTPS
URL in this module. Web search builds a fixed search-URL template plus
a URL-encoded query. User or model text never supplies a raw URL or
host, and no shell is involved in launching the browser.

Pages open in Chrome when it is installed (the URL is passed as an
argument to the fixed Chrome executable candidates), otherwise in the
Windows default browser. Verification is honest: VYRON can confirm the
browser was launched, not that the page finished loading.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from typing import Any, Callable, Mapping, Optional, Protocol
from urllib.parse import quote_plus

from vyron.core.cancellation import CancellationToken
from vyron.core.models import (
    ArgumentSpec,
    RiskTier,
    ToolResult,
    ToolSpec,
    VerificationStatus,
)
from vyron.tools.app_launcher import LaunchOutcome, windows_launch_candidates

ALLOWED_SITE_IDS = frozenset(
    {"youtube", "google", "gmail", "github", "chatgpt",
     "whatsapp_web", "instagram", "linkedin"}
)

SITE_DISPLAY_NAMES = {
    "youtube": "YouTube",
    "google": "Google",
    "gmail": "Gmail",
    "github": "GitHub",
    "chatgpt": "ChatGPT",
    "whatsapp_web": "WhatsApp Web",
    "instagram": "Instagram",
    "linkedin": "LinkedIn",
}

# Fixed allowlist of site URLs. Never user or model input.
SITE_URLS = {
    "youtube": "https://www.youtube.com/",
    "google": "https://www.google.com/",
    "gmail": "https://mail.google.com/",
    "github": "https://github.com/",
    "chatgpt": "https://chatgpt.com/",
    "whatsapp_web": "https://web.whatsapp.com/",
    "instagram": "https://www.instagram.com/",
    "linkedin": "https://www.linkedin.com/",
}

ALLOWED_SEARCH_ENGINES = frozenset({"google", "youtube"})
SEARCH_DISPLAY_NAMES = {"google": "Google", "youtube": "YouTube"}

# Fixed search templates; only the encoded query is appended.
SEARCH_URL_TEMPLATES = {
    "google": "https://www.google.com/search?q={query}",
    "youtube": "https://www.youtube.com/results?search_query={query}",
}

MAX_QUERY_LENGTH = 200


def website_url(site_id: str) -> Optional[str]:
    """Fixed URL for an allowlisted site ID, or None."""
    return SITE_URLS.get(site_id)


def build_search_url(engine: str, query: str) -> str:
    """Fixed-template search URL with a safely encoded query.

    Raises ValueError for an unlisted engine or an empty/over-long
    query. The query is always percent-encoded, so text that looks
    like a URL or host can never change where the browser goes.
    """
    template = SEARCH_URL_TEMPLATES.get(engine)
    if template is None:
        raise ValueError(f"Search engine is not allowlisted: {engine}")
    cleaned = query.strip()
    if not cleaned:
        raise ValueError("Search query must not be empty.")
    if len(cleaned) > MAX_QUERY_LENGTH:
        raise ValueError(
            f"Search query is too long (maximum {MAX_QUERY_LENGTH} characters)."
        )
    return template.format(query=quote_plus(cleaned))


class BrowserAdapter(Protocol):
    """Platform boundary for opening a fixed URL in a browser."""

    def open_url(self, url: str, display: str) -> LaunchOutcome: ...


class WindowsBrowserOpener:
    """Opens URLs in Chrome if installed, else the default browser."""

    def __init__(
        self,
        popen: Callable[..., Any] = subprocess.Popen,
        startfile: Optional[Callable[[str], Any]] = None,
        environ: Optional[Mapping[str, str]] = None,
        path_exists: Callable[[str], bool] = os.path.exists,
    ) -> None:
        self._popen = popen
        self._startfile = startfile or getattr(os, "startfile", None)
        self._environ = environ
        self._path_exists = path_exists
        self._processes: list[Any] = []

    def open_url(self, url: str, display: str) -> LaunchOutcome:
        # Chrome first: fixed executable candidates + URL argument.
        for argv in windows_launch_candidates("chrome", self._environ):
            if os.path.isabs(argv[0]) and not self._path_exists(argv[0]):
                continue
            try:
                process = self._popen([*argv, url], shell=False)
            except OSError:
                continue
            self._processes.append(process)
            time.sleep(0.2)
            return LaunchOutcome(
                True,
                f"Opened {display} in Chrome. "
                "I could not confirm the page finished loading.",
                pid=getattr(process, "pid", None),
            )
        # Fallback: Windows default browser.
        if self._startfile is not None:
            try:
                self._startfile(url)
            except OSError as exc:
                return LaunchOutcome(
                    False, f"Could not open {display} in a browser: {exc}"
                )
            return LaunchOutcome(
                True,
                f"Opened {display} in your default browser. "
                "I could not confirm the page finished loading.",
            )
        return LaunchOutcome(
            False,
            f"Could not open {display}: Chrome does not appear to be "
            "installed and no default browser is available.",
        )


class UnsupportedPlatformBrowserOpener:
    """Used on non-Windows platforms: fails honestly instead of pretending."""

    def open_url(self, url: str, display: str) -> LaunchOutcome:
        return LaunchOutcome(
            False,
            f"Opening {display} is only supported on Windows in this version.",
        )


def default_browser_adapter() -> BrowserAdapter:
    if sys.platform.startswith("win"):
        return WindowsBrowserOpener()
    return UnsupportedPlatformBrowserOpener()


def _not_verified(
    arguments: Mapping[str, Any], result: ToolResult
) -> VerificationStatus:
    # The browser launch can be confirmed; page loading cannot.
    return VerificationStatus.NOT_VERIFIED


class OpenWebsiteTool:
    """Tool: open an allowlisted website by ID."""

    def __init__(self, adapter: Optional[BrowserAdapter] = None) -> None:
        self._adapter = adapter or default_browser_adapter()

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="open_website",
            description=(
                "Open an allowlisted website by ID (youtube, google, "
                "gmail, github, chatgpt, whatsapp_web, instagram, "
                "linkedin) in the browser. Use this alone for requests "
                "like 'chrome mein youtube kholo' - do not also open "
                "Chrome separately."
            ),
            input_schema={
                "site_id": ArgumentSpec(
                    type=str,
                    required=True,
                    allowed_values=ALLOWED_SITE_IDS,
                    description="Allowlisted website ID.",
                )
            },
            risk_tier=RiskTier.LOW,
            cancellable=False,
            timeout_seconds=15.0,
            idempotent=False,
            verify=_not_verified,
        )

    def __call__(
        self, arguments: Mapping[str, Any], token: CancellationToken
    ) -> ToolResult:
        site_id = str(arguments["site_id"])
        url = website_url(site_id)
        if url is None:
            return ToolResult.fail(f"Website is not allowlisted: {site_id}")
        display = SITE_DISPLAY_NAMES.get(site_id, site_id)
        outcome = self._adapter.open_url(url, display)
        if not outcome.started:
            return ToolResult.fail(outcome.detail)
        return ToolResult.ok(
            outcome.detail, site_id=site_id, url=url, pid=outcome.pid
        )


class WebSearchTool:
    """Tool: search Google or YouTube for a query."""

    def __init__(self, adapter: Optional[BrowserAdapter] = None) -> None:
        self._adapter = adapter or default_browser_adapter()

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="web_search",
            description=(
                "Search the web for a query on Google (default) or "
                "YouTube, opening the results in the browser. Use for "
                "requests like 'google par python search karo' or "
                "'youtube par lofi music search karo'."
            ),
            input_schema={
                "query": ArgumentSpec(
                    type=str,
                    required=True,
                    description="Search query text (not a URL).",
                    non_empty=True,
                    max_length=MAX_QUERY_LENGTH,
                ),
                "engine": ArgumentSpec(
                    type=str,
                    required=False,
                    allowed_values=ALLOWED_SEARCH_ENGINES,
                    description="Search engine ID; defaults to google.",
                ),
            },
            risk_tier=RiskTier.LOW,
            cancellable=False,
            timeout_seconds=15.0,
            idempotent=False,
            verify=_not_verified,
        )

    def __call__(
        self, arguments: Mapping[str, Any], token: CancellationToken
    ) -> ToolResult:
        engine = str(arguments.get("engine") or "google")
        query = str(arguments.get("query", "")).strip()
        try:
            url = build_search_url(engine, query)
        except ValueError as exc:
            return ToolResult.fail(str(exc))
        display = f"{SEARCH_DISPLAY_NAMES.get(engine, engine)} search for '{query}'"
        outcome = self._adapter.open_url(url, display)
        if not outcome.started:
            return ToolResult.fail(outcome.detail)
        return ToolResult.ok(
            outcome.detail, engine=engine, query=query, url=url, pid=outcome.pid
        )
