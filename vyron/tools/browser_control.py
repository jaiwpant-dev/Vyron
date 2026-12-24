"""Controlled-browser tools (Alpha 0.6): actions inside the page.

VYRON drives the user's installed Chrome (Microsoft Edge as fallback)
through Playwright's ``channel="chrome"`` / ``channel="msedge"`` mode.
That mode uses the already-installed branded browser, so no
``playwright install`` browser download is needed; only the Playwright
Python package itself must be installed (``pip install -r
requirements.txt``). The browser is always headed/visible.

A persistent profile directory keeps the user's own logins between
runs. VYRON never fills in credentials: if a site asks for a login,
the user logs in themselves in the visible window once.

Alpha 0.7 adds the first confirmation-gated inside action: creating a
GitHub repository. The form is filled in the visible browser, then
VYRON asks for explicit confirmation in its own window and only
submits after the user confirms. ``type_into_page`` types a draft
into the focused text box without pressing Enter/send, and refuses
password fields. Alpha 0.9 adds ``send_message``: the exact text is
typed as a draft into the focused message box, the user confirms the
exact text and page in VYRON, and only then is it sent (visible Send
button if one is found, otherwise Enter). Cancel, timeout, or Stop
leaves the draft unsent. Deleting, settings changes, payments and
login/password entry remain unavailable. Page text read by
``read_current_page`` and text typed or sent by ``type_into_page`` /
``send_message`` stay on this machine: they are shown only in the
Response/confirmation UI, never sent to the brain as page content,
and not written to events, the activity log, or task history.

Playwright's sync API is bound to the thread that created it, while
the task runner executes each step on a fresh thread. The browser
therefore lives on one dedicated worker thread owned by
:class:`BrowserSession`; tool calls submit work to that thread and
wait with timeout and cancellation checkpoints.
"""

from __future__ import annotations

import os
import queue
import re
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence
from urllib.parse import parse_qs, urlencode, urlparse

from vyron.core.cancellation import CancellationToken
from vyron.core.confirmation import ConfirmationBroker, ConfirmationOutcome
from vyron.core.models import (
    ArgumentSpec,
    RiskTier,
    ToolResult,
    ToolSpec,
    VerificationStatus,
)
from vyron.tools.browser import MAX_QUERY_LENGTH, build_search_url

INSTALL_HINT = (
    "Browser control needs the Playwright package. In the VS Code "
    "terminal, in the project folder, run 'pip install -r "
    "requirements.txt', then restart VYRON. No 'playwright install' "
    "download is needed: VYRON drives your installed Chrome (or Edge)."
)

NO_PAGE_MESSAGE = (
    "No controlled browser page is open yet. Ask me to play something "
    "first, for example 'arijit singh song play karo', and then I can "
    "read that page. Pages opened with 'youtube kholo' are in your "
    "regular Chrome window, which I cannot read."
)

MAX_PAGE_TEXT_LENGTH = 1500

NO_MESSAGE_PAGE_MESSAGE = (
    "No controlled browser page is open yet, so there is no message "
    "box to send from. Start VYRON's browser first (for example ask "
    "me to play a song), open your chat in that browser window, "
    "click into the message box, and then ask me again. Pages "
    "opened with 'whatsapp kholo' are in your regular Chrome "
    "window, which I cannot type into."
)

_NAV_TIMEOUT_MS = 30_000
_CLICK_TIMEOUT_MS = 8_000
_CONSENT_TIMEOUT_MS = 1_500

# Candidate extraction runs in the page; all filtering/selection logic
# stays in Python below so it is unit-testable with fake pages.
_YOUTUBE_CANDIDATES_JS = """
() => Array.from(document.querySelectorAll(
  'ytd-video-renderer a#video-title, ytd-rich-item-renderer a#video-title, '
  + 'a#video-title, a[href*="/watch?v="]'
)).map(a => ({href: a.href, title: (a.title || a.textContent || '').trim()}))
"""

_GOOGLE_CANDIDATES_JS = """
() => Array.from(document.querySelectorAll('#search a h3, #rso a h3, a h3'))
  .map(h => {
    const a = h.closest('a');
    return a ? {href: a.href, title: (h.textContent || '').trim()} : null;
  })
  .filter(Boolean)
"""

_ENSURE_PLAYING_JS = """
() => {
  const v = document.querySelector('video');
  if (!v) return 'no-video';
  if (v.paused) { const p = v.play(); if (p) p.catch(() => {}); return 'played'; }
  return 'playing';
}
"""


class BrowserControlError(RuntimeError):
    """Honest, user-facing browser-control failure."""


def profile_dir(
    environ: Optional[Mapping[str, str]] = None,
    platform: Optional[str] = None,
) -> Path:
    """Persistent browser profile directory (user data, never in repo)."""
    env = os.environ if environ is None else environ
    plat = sys.platform if platform is None else platform
    if plat.startswith("win"):
        base = env.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "VYRON" / "browser-profile"
    if plat == "darwin":
        return (
            Path.home() / "Library" / "Application Support" / "VYRON"
            / "browser-profile"
        )
    base = env.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "vyron" / "browser-profile"


# -- pure selection / formatting logic (unit-tested with fakes) ----------


def _candidate_parts(candidate: Any) -> tuple[str, str]:
    if isinstance(candidate, Mapping):
        return str(candidate.get("href") or ""), str(candidate.get("title") or "")
    return str(getattr(candidate, "href", "") or ""), str(
        getattr(candidate, "title", "") or ""
    )


def is_watch_url(url: str) -> bool:
    parsed = urlparse(url or "")
    return parsed.path == "/watch" and bool(parse_qs(parsed.query).get("v"))


def pick_first_video(
    candidates: Sequence[Any],
) -> Optional[dict[str, str]]:
    """First real YouTube video result, skipping ads and Shorts."""
    seen: set[str] = set()
    for candidate in candidates:
        href, title = _candidate_parts(candidate)
        if not href or href in seen:
            continue
        seen.add(href)
        lowered = href.lower()
        if "/shorts/" in lowered or "googleadservices" in lowered \
                or "/pagead/" in lowered or "doubleclick" in lowered:
            continue
        if is_watch_url(href):
            return {"href": href, "title": title.strip()}
    return None


_GOOGLE_OWN_HOSTS = (
    "google.com", "google.co.in", "accounts.google.com", "support.google.com",
    "policies.google.com", "maps.google.com", "youtube.com",
)


def pick_first_google_result(
    candidates: Sequence[Any],
) -> Optional[dict[str, str]]:
    """First organic Google result (not Google's own pages or ads)."""
    seen: set[str] = set()
    for candidate in candidates:
        href, title = _candidate_parts(candidate)
        if not href or href in seen:
            continue
        seen.add(href)
        parsed = urlparse(href)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            continue
        host = parsed.netloc.lower().removeprefix("www.")
        if any(host == own or host.endswith("." + own)
               for own in _GOOGLE_OWN_HOSTS):
            continue
        if "googleadservices" in href.lower() or "/aclk" in parsed.path:
            continue
        return {"href": href, "title": title.strip()}
    return None


def clean_youtube_title(title: str) -> str:
    cleaned = re.sub(r"\s+", " ", (title or "")).strip()
    cleaned = re.sub(r"^\(\d+\)\s*", "", cleaned)  # notification count
    if cleaned.lower().endswith("- youtube"):
        cleaned = cleaned[: -len("- youtube")].rstrip(" -")
    return cleaned


def truncate_page_text(text: str, limit: int = MAX_PAGE_TEXT_LENGTH) -> str:
    lines = [re.sub(r"\s+", " ", line).strip() for line in (text or "").splitlines()]
    cleaned = "\n".join(line for line in lines if line)
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[:limit].rstrip() + " …"


def format_page_reading(title: str, url: str, text: str) -> str:
    heading = (title or "").strip() or "Untitled page"
    body = truncate_page_text(text)
    if not body:
        body = "I could not read any visible text on this page."
    return f"{heading}\n{url}\n\n{body}"


# -- page operations (run on the browser worker thread) -------------------


def _check_cancelled(token: Optional[CancellationToken]) -> None:
    if token is not None and token.stop_requested:
        raise BrowserControlError("Stopped before finishing the browser action.")


def dismiss_consent(page: Any) -> bool:
    """Best-effort cookie/consent dialog dismissal. Never raises."""
    for label in ("Accept all", "Reject all", "I agree", "Accept"):
        try:
            button = page.get_by_role("button", name=label)
            if button.count() > 0:
                button.first.click(timeout=_CONSENT_TIMEOUT_MS)
                return True
        except Exception:
            continue
    return False


def _goto(page: Any, url: str) -> None:
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=_NAV_TIMEOUT_MS)
    except Exception as exc:
        raise BrowserControlError(
            f"The page did not load in time ({url}). "
            "Check your internet connection and try again."
        ) from exc


def _wait_best_effort(page: Any, selector: str, timeout_ms: int = 15_000) -> None:
    try:
        page.wait_for_selector(selector, timeout=timeout_ms)
    except Exception:
        pass  # extraction below decides honestly whether results exist


def _click_candidate(page: Any, href: str) -> None:
    """Click the chosen result; fall back to direct navigation.

    The href always comes from a result already on the page (never
    from user/model text), so navigating to it is the same destination
    the click would have reached.
    """
    parsed = urlparse(href)
    video_id = parse_qs(parsed.query).get("v", [""])[0]
    if video_id:
        selector = f'a[href*="/watch?v={video_id}"]'
    else:
        selector = f'a[href="{href}"]'
    try:
        page.locator(selector).first.click(timeout=_CLICK_TIMEOUT_MS)
        try:
            page.wait_for_load_state("domcontentloaded", timeout=_NAV_TIMEOUT_MS)
        except Exception:
            pass
        return
    except Exception:
        pass
    _goto(page, href)


def play_youtube_on_page(
    page: Any, query: str, token: Optional[CancellationToken] = None
) -> dict[str, str]:
    """Search YouTube and play the first real video. Returns title/url."""
    _check_cancelled(token)
    _goto(page, build_search_url("youtube", query))
    dismiss_consent(page)
    _wait_best_effort(page, 'a#video-title, a[href*="/watch?v="]')
    _check_cancelled(token)
    try:
        candidates = page.evaluate(_YOUTUBE_CANDIDATES_JS) or []
    except Exception as exc:
        raise BrowserControlError(
            "I opened YouTube search but could not read the results. "
            "The page is left open for you."
        ) from exc
    chosen = pick_first_video(candidates)
    if chosen is None:
        raise BrowserControlError(
            f"No playable video found for '{query}' on YouTube. "
            "The search page is left open for you."
        )
    _check_cancelled(token)
    _click_candidate(page, chosen["href"])
    _wait_best_effort(page, "video", timeout_ms=10_000)
    try:
        page.evaluate(_ENSURE_PLAYING_JS)
    except Exception:
        pass
    url = str(getattr(page, "url", "") or "")
    if not is_watch_url(url):
        raise BrowserControlError(
            "I clicked the first result but did not reach a video page. "
            "The browser is left open for you."
        )
    try:
        title = clean_youtube_title(page.title())
    except Exception:
        title = ""
    return {"title": title or chosen["title"] or query, "url": url}


def browser_search_open_on_page(
    page: Any, query: str, token: Optional[CancellationToken] = None
) -> dict[str, str]:
    """Google-search and open the first organic result."""
    _check_cancelled(token)
    _goto(page, build_search_url("google", query))
    dismiss_consent(page)
    url = str(getattr(page, "url", "") or "")
    if "/sorry/" in url:
        raise BrowserControlError(
            "Google is showing a verification/captcha page, so I cannot "
            "open the first result automatically. The page is left open "
            "for you to complete the check."
        )
    _wait_best_effort(page, "#search a h3, #rso a h3")
    _check_cancelled(token)
    try:
        candidates = page.evaluate(_GOOGLE_CANDIDATES_JS) or []
    except Exception as exc:
        raise BrowserControlError(
            "I opened Google search but could not read the results. "
            "The page is left open for you."
        ) from exc
    chosen = pick_first_google_result(candidates)
    if chosen is None:
        raise BrowserControlError(
            f"No openable first result found for '{query}' on Google. "
            "The search page is left open for you."
        )
    _check_cancelled(token)
    _click_candidate(page, chosen["href"])
    final_url = str(getattr(page, "url", "") or "")
    if not final_url or "google." in urlparse(final_url).netloc \
            and "/search" in urlparse(final_url).path:
        raise BrowserControlError(
            "I clicked the first result but the page did not change. "
            "The browser is left open for you."
        )
    try:
        title = re.sub(r"\s+", " ", page.title() or "").strip()
    except Exception:
        title = ""
    return {"title": title or chosen["title"] or query, "url": final_url}


def read_page(page: Any) -> dict[str, str]:
    """Title + visible text of a page. Caller checks a page exists."""
    try:
        title = page.title()
    except Exception:
        title = ""
    text = ""
    try:
        text = page.inner_text("body", timeout=5_000)
    except Exception:
        try:
            text = page.evaluate(
                "() => document.body ? document.body.innerText : ''"
            ) or ""
        except Exception as exc:
            raise BrowserControlError(
                "I could not read the current page. It may still be loading."
            ) from exc
    return {
        "title": str(title or ""),
        "url": str(getattr(page, "url", "") or ""),
        "text": str(text or ""),
    }


# -- session: one dedicated browser worker thread -------------------------


class BrowserSession:
    """Owns the controlled browser on a single dedicated thread."""

    def __init__(
        self,
        profile: Optional[Path] = None,
        playwright_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self._profile = profile or profile_dir()
        # Injectable for tests: returns a sync_playwright-like object.
        self._playwright_factory = playwright_factory
        self._queue: queue.Queue = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        # Worker-thread-only state:
        self._playwright: Any = None
        self._context: Any = None
        self._page: Any = None
        self._started = False

    @property
    def is_started(self) -> bool:
        return self._started

    @property
    def profile_path(self) -> Path:
        return self._profile

    # -- public API (any thread) -------------------------------------------

    def play_youtube(
        self, query: str, token: Optional[CancellationToken] = None
    ) -> dict[str, str]:
        return self._submit(
            lambda: play_youtube_on_page(self._ensure_page(), query, token),
            timeout=55.0,
            token=token,
        )

    def search_open(
        self, query: str, token: Optional[CancellationToken] = None
    ) -> dict[str, str]:
        return self._submit(
            lambda: browser_search_open_on_page(
                self._ensure_page(), query, token
            ),
            timeout=55.0,
            token=token,
        )

    def read_current_page(
        self, token: Optional[CancellationToken] = None
    ) -> dict[str, str]:
        def _read() -> dict[str, str]:
            page = self._current_page()
            if page is None:
                raise BrowserControlError(NO_PAGE_MESSAGE)
            return read_page(page)

        return self._submit(_read, timeout=15.0, token=token)

    def create_github_repo(
        self,
        name: str,
        visibility: str,
        description: str,
        confirm: Callable[[str], Any],
        token: Optional[CancellationToken] = None,
    ) -> dict[str, str]:
        # Long timeout: includes up to 120s waiting for confirmation.
        return self._submit(
            lambda: create_github_repo_on_page(
                self._ensure_page(),
                name,
                visibility,
                description,
                confirm,
                token,
            ),
            timeout=240.0,
            token=token,
        )

    def type_into_page(
        self, text: str, token: Optional[CancellationToken] = None
    ) -> dict[str, Any]:
        def _type() -> dict[str, Any]:
            page = self._current_page()
            if page is None:
                raise BrowserControlError(NO_PAGE_MESSAGE)
            return type_into_page_on_page(page, text, token)

        return self._submit(_type, timeout=20.0, token=token)

    def send_message(
        self,
        text: str,
        confirm: Callable[[str], Any],
        token: Optional[CancellationToken] = None,
    ) -> dict[str, Any]:
        def _send() -> dict[str, Any]:
            page = self._current_page()
            if page is None:
                raise BrowserControlError(NO_MESSAGE_PAGE_MESSAGE)
            return send_message_on_page(page, text, confirm, token)

        # Long timeout: includes up to 120s waiting for confirmation.
        return self._submit(_send, timeout=240.0, token=token)

    def close(self) -> None:
        """Close the browser cleanly. Safe to call when never started."""
        if self._thread is None:
            return
        try:
            self._submit(self._close_on_worker, timeout=10.0)
        except Exception:
            pass
        with self._lock:
            self._queue.put(None)  # stop sentinel
            thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout=5.0)
        self._started = False

    # -- worker plumbing -----------------------------------------------------

    def _submit(
        self,
        fn: Callable[[], Any],
        timeout: float,
        token: Optional[CancellationToken] = None,
    ) -> Any:
        self._ensure_thread()
        done = threading.Event()
        holder: dict[str, Any] = {}

        def job() -> None:
            try:
                holder["result"] = fn()
            except BaseException as exc:  # reported to the caller thread
                holder["error"] = exc
            finally:
                done.set()

        self._queue.put(job)
        deadline = time.monotonic() + timeout
        while not done.wait(0.05):
            if token is not None and token.stop_requested:
                raise BrowserControlError(
                    "Stopped while the browser action was running. "
                    "The browser is left open."
                )
            if time.monotonic() >= deadline:
                raise BrowserControlError(
                    "The browser action timed out. The browser is left "
                    "open; check your connection and try again."
                )
        if "error" in holder:
            error = holder["error"]
            if isinstance(error, BrowserControlError):
                raise error
            raise BrowserControlError(
                f"Browser action failed: {type(error).__name__}: {error}"
            ) from error
        return holder.get("result")

    def _ensure_thread(self) -> None:
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._work_loop, name="vyron-browser", daemon=True
                )
                self._thread.start()

    def _work_loop(self) -> None:
        while True:
            job = self._queue.get()
            if job is None:
                return
            job()

    # -- worker-thread-only browser lifecycle --------------------------------

    def _load_playwright(self) -> Any:
        if self._playwright_factory is not None:
            return self._playwright_factory()
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise BrowserControlError(INSTALL_HINT) from exc
        return sync_playwright()

    def _ensure_page(self) -> Any:
        page = self._current_page()
        if page is not None:
            return page
        self._close_on_worker()
        playwright = self._load_playwright()
        try:
            self._playwright = playwright.start()
        except Exception as exc:
            raise BrowserControlError(
                f"Could not start browser control. {INSTALL_HINT}"
            ) from exc
        self._profile.mkdir(parents=True, exist_ok=True)
        last_error: Optional[Exception] = None
        for channel, display in (("chrome", "Chrome"), ("msedge", "Edge")):
            try:
                self._context = self._playwright.chromium.launch_persistent_context(
                    str(self._profile),
                    channel=channel,
                    headless=False,
                )
                break
            except Exception as exc:  # browser not installed / profile busy
                last_error = exc
                self._context = None
        if self._context is None:
            self._close_on_worker()
            raise BrowserControlError(
                "Could not open Chrome or Edge for browser control. "
                "Make sure Google Chrome (or Microsoft Edge) is "
                "installed, and close any VYRON browser window left "
                f"from a previous run. Details: {last_error}"
            )
        pages = list(getattr(self._context, "pages", []) or [])
        self._page = pages[0] if pages else self._context.new_page()
        self._started = True
        return self._page

    def _current_page(self) -> Optional[Any]:
        if self._context is None or self._page is None:
            return None
        try:
            if self._page.is_closed():
                pages = [
                    p for p in (getattr(self._context, "pages", []) or [])
                    if not p.is_closed()
                ]
                self._page = pages[0] if pages else None
                if self._page is None:
                    self._started = False
                return self._page
        except Exception:
            self._started = False
            return None
        return self._page

    def _close_on_worker(self) -> None:
        for obj, method in (
            (self._context, "close"),
            (self._playwright, "stop"),
        ):
            if obj is not None:
                try:
                    getattr(obj, method)()
                except Exception:
                    pass
        self._context = None
        self._playwright = None
        self._page = None
        self._started = False


_default_session: Optional[BrowserSession] = None
_default_lock = threading.Lock()


def default_browser_session() -> BrowserSession:
    """Process-wide session shared by the browser-control tools."""
    global _default_session
    with _default_lock:
        if _default_session is None:
            _default_session = BrowserSession()
        return _default_session


def close_default_browser_session() -> None:
    global _default_session
    with _default_lock:
        session, _default_session = _default_session, None
    if session is not None:
        session.close()


# -- tools ------------------------------------------------------------------


def _verified(
    arguments: Mapping[str, Any], result: ToolResult
) -> VerificationStatus:
    # The tool itself checks the final URL/title before claiming success.
    return VerificationStatus.VERIFIED if result.success \
        else VerificationStatus.FAILED


class PlayYouTubeTool:
    """Tool: play the first YouTube result for a query."""

    def __init__(self, session: Optional[BrowserSession] = None) -> None:
        self._session = session

    @property
    def _browser(self) -> BrowserSession:
        return self._session or default_browser_session()

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="play_youtube",
            description=(
                "Play a song or video on YouTube: search for the query "
                "in VYRON's controlled browser and play the first real "
                "video result. Use for requests like 'arijit singh "
                "song play karo' or 'play lofi music'. This is one "
                "step; do not also open YouTube or Chrome separately."
            ),
            input_schema={
                "query": ArgumentSpec(
                    type=str,
                    required=True,
                    description="Song or video search text (not a URL).",
                    non_empty=True,
                    max_length=MAX_QUERY_LENGTH,
                )
            },
            risk_tier=RiskTier.LOW,
            cancellable=True,
            timeout_seconds=60.0,
            idempotent=False,
            verify=_verified,
        )

    def __call__(
        self, arguments: Mapping[str, Any], token: CancellationToken
    ) -> ToolResult:
        query = str(arguments.get("query", "")).strip()
        try:
            outcome = self._browser.play_youtube(query, token)
        except BrowserControlError as exc:
            return ToolResult.fail(str(exc))
        result = ToolResult.ok(
            f"Playing on YouTube: {outcome['title']}",
            query=query,
            title=outcome["title"],
            url=outcome["url"],
        )
        result.verification = VerificationStatus.VERIFIED
        return result


class BrowserSearchOpenTool:
    """Tool: Google-search and open the first organic result."""

    def __init__(self, session: Optional[BrowserSession] = None) -> None:
        self._session = session

    @property
    def _browser(self) -> BrowserSession:
        return self._session or default_browser_session()

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="browser_search_open",
            description=(
                "Search Google for the query in VYRON's controlled "
                "browser and open the first result page. Use only "
                "when the user asks to open the first result, for "
                "example 'python tutorial ka pehla result kholo'. "
                "For plain searches use web_search instead."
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
                    allowed_values=frozenset({"google"}),
                    description="Search engine; only google in this version.",
                ),
            },
            risk_tier=RiskTier.LOW,
            cancellable=True,
            timeout_seconds=60.0,
            idempotent=False,
            verify=_verified,
        )

    def __call__(
        self, arguments: Mapping[str, Any], token: CancellationToken
    ) -> ToolResult:
        query = str(arguments.get("query", "")).strip()
        try:
            outcome = self._browser.search_open(query, token)
        except BrowserControlError as exc:
            return ToolResult.fail(str(exc))
        result = ToolResult.ok(
            f"Opened the first Google result for '{query}': "
            f"{outcome['title']} ({outcome['url']})",
            query=query,
            title=outcome["title"],
            url=outcome["url"],
        )
        result.verification = VerificationStatus.VERIFIED
        return result


class ReadCurrentPageTool:
    """Tool: read the controlled browser's current page (local only)."""

    def __init__(self, session: Optional[BrowserSession] = None) -> None:
        self._session = session

    @property
    def _browser(self) -> BrowserSession:
        return self._session or default_browser_session()

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="read_current_page",
            description=(
                "Read the title and visible text of the page currently "
                "open in VYRON's controlled browser, for requests like "
                "'page par kya hai' or 'is page ko padho'. The text "
                "stays on this computer and is only shown to the user."
            ),
            input_schema={},
            risk_tier=RiskTier.READ_ONLY,
            cancellable=True,
            timeout_seconds=20.0,
            idempotent=True,
            verify=_verified,
        )

    def __call__(
        self, arguments: Mapping[str, Any], token: CancellationToken
    ) -> ToolResult:
        try:
            page = self._browser.read_current_page(token)
        except BrowserControlError as exc:
            return ToolResult.fail(str(exc))
        result = ToolResult.ok(
            format_page_reading(page["title"], page["url"], page["text"]),
            title=page["title"],
            url=page["url"],
            local_only=True,
        )
        result.verification = VerificationStatus.VERIFIED
        return result

# -- Alpha 0.7: confirmation-gated inside actions ---------------------------

GITHUB_NEW_REPO_URL = "https://github.com/new"
MAX_REPO_NAME_LENGTH = 100
MAX_REPO_DESCRIPTION_LENGTH = 350
MAX_TYPE_TEXT_LENGTH = 500
MAX_MESSAGE_LENGTH = 500

GITHUB_LOGIN_MESSAGE = (
    "GitHub is asking for a login in VYRON's browser window. Log in "
    "yourself there (VYRON never fills in credentials), then ask me "
    "again. The login is remembered in VYRON's browser profile."
)

_REPO_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

# Marker comments let unit-test fakes recognise each script.
_GITHUB_LOGIN_JS = """
() => { /* vyron-login-check */
  return !!document.querySelector('input[type="password"]')
    || location.pathname.startsWith('/login');
}
"""

_GITHUB_AVAILABILITY_JS = """
() => { /* vyron-availability */
  const text = document.body ? document.body.innerText : '';
  const match = text.match(
    /[^\\n]*(already exists|is available|already taken|name is)[^\\n]*/i);
  return match ? match[0].trim() : '';
}
"""

_GITHUB_VISIBILITY_JS = """
() => { /* vyron-visibility */
  const checked = document.querySelector(
    'input[type="radio"][value="private"]:checked,'
    + 'input[type="radio"][value="public"]:checked');
  if (checked) return checked.value;
  const aria = document.querySelector('[aria-checked="true"]');
  if (aria && /private/i.test(aria.textContent || '')) return 'private';
  if (aria && /public/i.test(aria.textContent || '')) return 'public';
  const buttons = Array.from(document.querySelectorAll('button'));
  for (const b of buttons) {
    const t = (b.textContent || '').trim();
    if (/^private\b/i.test(t)) return 'private';
    if (/^public\b/i.test(t)) return 'public';
  }
  return '';
}
"""

_FOCUSED_ELEMENT_JS = """
() => { /* vyron-focused-element */
  const el = document.activeElement;
  if (!el) return {tag: '', type: '', editable: false};
  const tag = (el.tagName || '').toLowerCase();
  const type = (el.getAttribute && el.getAttribute('type') || '').toLowerCase();
  const editable = !!el.isContentEditable || tag === 'textarea'
    || (tag === 'input' && !['password','checkbox','radio','submit',
        'button','file','hidden'].includes(type));
  return {tag, type, editable};
}
"""

# Alpha 0.9 message sending. The focused message box is tagged so the
# exact same element can be re-read after sending (verification: the
# box cleared). A visible Send/Bhejo button near the box is tagged
# the same way and clicked through Playwright, so the click is a real
# user-style click, not a script-dispatched one.
_MESSAGE_TARGET_JS = """
() => { /* vyron-message-target */
  const el = document.activeElement;
  if (!el) return {tag: '', type: '', editable: false, value: ''};
  const tag = (el.tagName || '').toLowerCase();
  const type = (el.getAttribute && el.getAttribute('type') || '').toLowerCase();
  const editable = !!el.isContentEditable || tag === 'textarea'
    || (tag === 'input' && !['password','checkbox','radio','submit',
        'button','file','hidden'].includes(type));
  let value = '';
  if (tag === 'input' || tag === 'textarea') value = el.value || '';
  else if (el.isContentEditable) value = el.innerText || '';
  if (editable && type !== 'password') {
    document.querySelectorAll('[data-vyron-message-box]')
      .forEach(e => e.removeAttribute('data-vyron-message-box'));
    el.setAttribute('data-vyron-message-box', '1');
  }
  return {tag, type, editable, value};
}
"""

_MESSAGE_VALUE_JS = """
() => { /* vyron-message-value */
  const el = document.querySelector('[data-vyron-message-box="1"]');
  if (!el) return null;
  const tag = (el.tagName || '').toLowerCase();
  if (tag === 'input' || tag === 'textarea') return el.value || '';
  return el.innerText || '';
}
"""

_SEND_BUTTON_JS = """
() => { /* vyron-send-button */
  const labelOf = el => (
    (el.getAttribute && (el.getAttribute('aria-label')
      || el.getAttribute('title') || el.getAttribute('value')))
    || el.innerText || el.textContent || '').trim();
  const usable = el => {
    const rect = el.getBoundingClientRect();
    const style = getComputedStyle(el);
    return rect.width > 0 && rect.height > 0
      && style.visibility !== 'hidden' && style.display !== 'none'
      && !el.disabled
      && el.getAttribute('aria-disabled') !== 'true';
  };
  const candidates = Array.from(document.querySelectorAll(
    'button, [role="button"], input[type="submit"], input[type="button"]'
  )).filter(el => usable(el) && /^(send|bhejo)\\b/i.test(labelOf(el)));
  if (!candidates.length) return false;
  // Prefer the candidate closest to the message box: the smallest
  // ancestor of the box that also contains a Send button.
  const target = document.querySelector('[data-vyron-message-box="1"]');
  let chosen = null;
  let node = target;
  for (let depth = 0; depth < 10 && node && !chosen; depth++) {
    chosen = candidates.find(
      el => node.contains && node.contains(el)) || null;
    node = node.parentElement;
  }
  chosen = chosen || candidates[0];
  document.querySelectorAll('[data-vyron-send-button]')
    .forEach(e => e.removeAttribute('data-vyron-send-button'));
  chosen.setAttribute('data-vyron-send-button', '1');
  return true;
}
"""


class ConfirmationDeclinedError(BrowserControlError):
    """User did not approve; the consequential action did not happen."""


def validate_github_repo_name(name: str) -> Optional[str]:
    """GitHub repository-name rules. Returns an error or None."""
    cleaned = (name or "").strip()
    if not cleaned:
        return "A repository name is required."
    if len(cleaned) > MAX_REPO_NAME_LENGTH:
        return (
            f"Repository names can be at most {MAX_REPO_NAME_LENGTH} "
            "characters."
        )
    if cleaned in (".", "..") or cleaned.endswith(".git"):
        return f"'{cleaned}' is not a valid GitHub repository name."
    if not _REPO_NAME_RE.match(cleaned):
        return (
            f"'{cleaned}' is not a valid GitHub repository name. Use "
            "letters, numbers, hyphens, underscores and periods, "
            "starting with a letter or number."
        )
    return None


def github_repo_confirmation_summary(
    name: str, visibility: str, description: str = ""
) -> str:
    summary = f"Create {visibility} GitHub repository '{name}'?"
    if description.strip():
        summary += f" Description: {description.strip()}"
    return summary


def is_github_login_page(page: Any) -> bool:
    url = str(getattr(page, "url", "") or "")
    path = urlparse(url).path.lower()
    if path.startswith("/login") or path.startswith("/session"):
        return True
    try:
        return bool(page.evaluate(_GITHUB_LOGIN_JS))
    except Exception:
        return False


# Current GitHub /new is a React form: the old Rails ids
# (#repository_name) may be absent, and visibility is a dropdown
# rather than radios. Official query-parameter prefill
# (github.com/new?name=..&visibility=private) does most of the work;
# the selectors below only verify/correct it, with short probe
# timeouts so a miss fails fast with a specific message instead of
# silently waiting through several 8s timeouts.
_REPO_NAME_SELECTORS = (
    "#repository-name-input",
    "#repository_name",
    'input[name="repository[name]"]',
    'input[aria-label*="Repository name"]',
    'input[id*="repository"][id*="name"]',
)
_REPO_DESCRIPTION_SELECTORS = (
    "#repository-description-input",
    "#repository_description",
    'input[name="repository[description]"]',
    'textarea[name="repository[description]"]',
    'input[aria-label*="Description"]',
)
_PROBE_TIMEOUT_MS = 2_500


def build_github_new_repo_url(
    name: str, visibility: str, description: str = ""
) -> str:
    """Official GitHub prefill URL for the new-repository form."""
    params = {"name": name, "visibility": visibility}
    if description.strip():
        params["description"] = description.strip()
    return f"{GITHUB_NEW_REPO_URL}?{urlencode(params)}"


def _present(locator: Any) -> bool:
    try:
        return locator.count() > 0
    except Exception:
        return False


def _locator_value(locator: Any) -> str:
    try:
        return str(locator.input_value(timeout=1_000) or "")
    except Exception:
        return ""


def _fill_locator(locator: Any, value: str) -> bool:
    """Fill one field and verify the value actually stuck."""
    if _locator_value(locator) == value:
        return True
    try:
        locator.fill(value, timeout=_PROBE_TIMEOUT_MS)
    except Exception:
        pass
    if _locator_value(locator) == value:
        return True
    # React forms sometimes ignore fill(); type like a human.
    try:
        locator.click(timeout=_PROBE_TIMEOUT_MS)
        locator.fill("", timeout=_PROBE_TIMEOUT_MS)
        locator.press_sequentially(value, timeout=5_000)
    except Exception:
        return False
    return _locator_value(locator) == value


def _fill_first(
    page: Any, selectors: Sequence[str], value: str,
    label: Optional[str] = None,
) -> bool:
    for selector in selectors:
        locator = page.locator(selector).first
        if _present(locator) and _fill_locator(locator, value):
            return True
    if label:
        try:
            locator = page.get_by_label(
                re.compile(label, re.IGNORECASE)
            ).first
        except Exception:
            locator = None
        if locator is not None and _present(locator) \
                and _fill_locator(locator, value):
            return True
    return False


def _wait_for_any(
    page: Any, selectors: Sequence[str], timeout_ms: int = 10_000
) -> bool:
    waited = 0
    while True:
        if any(_present(page.locator(sel).first) for sel in selectors):
            return True
        if waited >= timeout_ms:
            return False
        try:
            page.wait_for_timeout(250)
        except Exception:
            return False
        waited += 250


def _current_visibility(page: Any) -> str:
    try:
        return str(page.evaluate(_GITHUB_VISIBILITY_JS) or "").strip().lower()
    except Exception:
        return ""


def _select_visibility(page: Any, visibility: str) -> bool:
    """Ensure Public/Private is selected and verify it.

    Prefill usually sets it; otherwise try radios, then the
    "Choose visibility" dropdown + menu item.
    """
    if _current_visibility(page) == visibility:
        return True
    label = "Private" if visibility == "private" else "Public"
    for selector in (
        f'input[type="radio"][value="{visibility}"]',
        f'input[name="repository[visibility]"][value="{visibility}"]',
    ):
        locator = page.locator(selector).first
        if not _present(locator):
            continue
        for action in ("check", "click"):
            try:
                getattr(locator, action)(timeout=_PROBE_TIMEOUT_MS)
            except Exception:
                continue
            if _current_visibility(page) == visibility:
                return True
    # Dropdown form: open it, then click the matching option.
    try:
        toggle = page.get_by_role(
            "button",
            name=re.compile(r"visibility|public|private", re.IGNORECASE),
        ).first
        if _present(toggle):
            toggle.click(timeout=_PROBE_TIMEOUT_MS)
            for role in ("menuitem", "option", "button", "radio"):
                try:
                    option = page.get_by_role(
                        role, name=re.compile(rf"^{label}\b", re.IGNORECASE)
                    ).first
                except Exception:
                    continue
                if not _present(option):
                    continue
                try:
                    option.click(timeout=_PROBE_TIMEOUT_MS)
                except Exception:
                    continue
                if _current_visibility(page) == visibility:
                    return True
    except Exception:
        pass
    try:
        locator = page.get_by_label(label).first
        if _present(locator):
            locator.click(timeout=_PROBE_TIMEOUT_MS)
            return _current_visibility(page) == visibility
    except Exception:
        pass
    return _current_visibility(page) == visibility


def _availability_message(page: Any) -> str:
    try:
        page.wait_for_timeout(1_200)
    except Exception:
        pass
    try:
        return str(page.evaluate(_GITHUB_AVAILABILITY_JS) or "").strip()
    except Exception:
        return ""


def _declined_message(outcome: ConfirmationOutcome, name: str) -> str:
    if outcome is ConfirmationOutcome.TIMED_OUT:
        return (
            f"Cancelled: no confirmation to create repository "
            f"'{name}' within the time limit, so it was NOT created. "
            "The filled GitHub form is left open in the browser."
        )
    if outcome is ConfirmationOutcome.STOPPED:
        return (
            f"Stopped before creating repository '{name}'; it was "
            "NOT created. The filled GitHub form is left open."
        )
    return (
        f"Cancelled by you: repository '{name}' was NOT created. "
        "The filled GitHub form is left open in the browser if you "
        "want to finish it yourself."
    )


def create_github_repo_on_page(
    page: Any,
    name: str,
    visibility: str,
    description: str,
    confirm: Callable[[str], Any],
    token: Optional[CancellationToken] = None,
) -> dict[str, str]:
    """Fill GitHub's new-repo form, ask, and only then submit.

    ``confirm`` receives the exact summary and returns a
    ConfirmationOutcome (or bool). Nothing is submitted unless it
    approves.
    """
    error = validate_github_repo_name(name)
    if error:
        raise BrowserControlError(error)
    if visibility not in ("private", "public"):
        raise BrowserControlError(
            "Repository visibility must be 'private' or 'public'."
        )
    _check_cancelled(token)
    _goto(page, build_github_new_repo_url(name, visibility, description))
    dismiss_consent(page)
    if is_github_login_page(page):
        raise BrowserControlError(GITHUB_LOGIN_MESSAGE)
    _wait_for_any(page, _REPO_NAME_SELECTORS, timeout_ms=10_000)
    _check_cancelled(token)
    filled = _fill_first(
        page, _REPO_NAME_SELECTORS, name, label="Repository name"
    )
    if not filled:
        if is_github_login_page(page):
            raise BrowserControlError(GITHUB_LOGIN_MESSAGE)
        raise BrowserControlError(
            "I opened GitHub's new-repository page but could not find "
            "the repository name field (GitHub may have changed the "
            "form). Nothing was created; the page is left open for you."
        )
    if description.strip():
        _fill_first(
            page, _REPO_DESCRIPTION_SELECTORS, description.strip(),
            label="Description",
        )  # best effort: description is optional on GitHub
    if not _select_visibility(page, visibility):
        raise BrowserControlError(
            f"I filled the repository name but could not select "
            f"'{visibility}' visibility, so I did not create "
            "anything. The form is left open for you."
        )
    availability = _availability_message(page)
    lowered = availability.lower()
    if "already exists" in lowered or "already taken" in lowered:
        raise BrowserControlError(
            f"GitHub says the name '{name}' is already taken on your "
            "account. Nothing was created; try another name. "
            f"({availability})"
        )
    _check_cancelled(token)
    summary = github_repo_confirmation_summary(name, visibility, description)
    raw_outcome = confirm(summary)
    if isinstance(raw_outcome, ConfirmationOutcome):
        outcome = raw_outcome
    else:
        outcome = (
            ConfirmationOutcome.APPROVED
            if raw_outcome
            else ConfirmationOutcome.CANCELLED
        )
    if not outcome.approved:
        raise ConfirmationDeclinedError(_declined_message(outcome, name))
    _check_cancelled(token)
    # Submit only now, after explicit confirmation.
    submitted = False
    try:
        page.get_by_role(
            "button", name="Create repository"
        ).first.click(timeout=_CLICK_TIMEOUT_MS)
        submitted = True
    except Exception:
        try:
            page.locator('button[type="submit"]').first.click(
                timeout=_CLICK_TIMEOUT_MS
            )
            submitted = True
        except Exception:
            submitted = False
    if not submitted:
        raise BrowserControlError(
            "You confirmed, but I could not find GitHub's 'Create "
            "repository' button. The filled form is left open so you "
            "can click it yourself."
        )
    # Verify navigation to the new repository page.
    for _ in range(30):
        url = str(getattr(page, "url", "") or "")
        parsed = urlparse(url)
        parts = [p for p in parsed.path.split("/") if p]
        if (
            parsed.netloc.endswith("github.com")
            and len(parts) == 2
            and parts[1].lower() == name.lower()
        ):
            try:
                title = re.sub(r"\s+", " ", page.title() or "").strip()
            except Exception:
                title = ""
            return {"name": name, "url": url, "title": title}
        try:
            page.wait_for_timeout(500)
        except Exception:
            break
    raise BrowserControlError(
        "I submitted the form but could not confirm the repository "
        "page opened. Check the browser window; the repository may "
        "or may not have been created."
    )


def _focused_state(page: Any, script: str) -> Mapping[str, Any]:
    try:
        state = page.evaluate(script) or {}
    except Exception as exc:
        raise BrowserControlError(
            "I could not inspect the current page to type into it."
        ) from exc
    return state if isinstance(state, Mapping) else {}


def _require_focused_editable(state: Mapping[str, Any], box: str) -> None:
    """Refuse password fields and missing focus. ``box`` names the box
    in guidance ("text box" for drafts, "message box" for sending)."""
    field_type = str(state.get("type") or "").lower()
    if field_type == "password":
        raise BrowserControlError(
            "The focused field is a password field. I will not type "
            "into password fields; enter credentials yourself."
        )
    if not state.get("editable"):
        raise BrowserControlError(
            f"No {box} is focused in VYRON's browser. Click into "
            f"the {box} first (open the chat in VYRON's browser "
            "window if it is not open yet), then ask me again."
        )


def _require_single_line(text: str) -> None:
    # A newline typed into a chat box can act as Enter and send the
    # message before confirmation, so multi-line text is refused.
    if "\n" in text or "\r" in text:
        raise BrowserControlError(
            "I can only type or send a single-line message in this "
            "version, so nothing was typed. Please give the message "
            "in one line."
        )


def _type_draft(
    page: Any, text: str, token: Optional[CancellationToken]
) -> None:
    _check_cancelled(token)
    try:
        page.keyboard.type(text)
    except Exception as exc:
        raise BrowserControlError(
            "Typing into the page failed. The browser is left open."
        ) from exc


def type_into_page_on_page(
    page: Any, text: str, token: Optional[CancellationToken] = None
) -> dict[str, Any]:
    """Type a draft into the focused editable element. Never sends."""
    _check_cancelled(token)
    _require_single_line(text)
    state = _focused_state(page, _FOCUSED_ELEMENT_JS)
    _require_focused_editable(state, "text box")
    _type_draft(page, text, token)
    return {"chars": len(text)}


def message_confirmation_summary(text: str, title: str, host: str) -> str:
    """Exact-action summary shown only in the confirmation panel.

    It contains the message text, so it must never be written to
    events, the activity log, or task history.
    """
    where = title.strip() or "the current page"
    if host:
        where = f"{where} ({host})"
    return (
        f"Send this message on {where}?\n\n"
        f'"{text}"\n\n'
        "The message is typed as a draft in the message box. It "
        "will only be sent if you press Confirm. Cancel leaves the "
        "draft unsent in the box."
    )


def _message_declined_message(outcome: ConfirmationOutcome) -> str:
    if outcome is ConfirmationOutcome.TIMED_OUT:
        return (
            "Cancelled: no confirmation within the time limit, so "
            "the message was NOT sent. The draft remains unsent in "
            "the message box."
        )
    if outcome is ConfirmationOutcome.STOPPED:
        return (
            "Stopped before sending; the message was NOT sent. The "
            "draft remains unsent in the message box."
        )
    return (
        "Cancelled by you: the message was NOT sent. The draft "
        "remains unsent in the message box if you want to send it "
        "yourself."
    )


def _message_box_value(page: Any) -> Optional[str]:
    try:
        value = page.evaluate(_MESSAGE_VALUE_JS)
    except Exception:
        return None
    return None if value is None else str(value)


def send_message_on_page(
    page: Any,
    text: str,
    confirm: Callable[[str], Any],
    token: Optional[CancellationToken] = None,
) -> dict[str, Any]:
    """Type a draft, ask for confirmation, and only then send it.

    Order is the safety contract: focus/password/empty-box checks,
    type the exact text as a draft, verify the draft in the box,
    confirmation gate showing the exact text and page, then exactly
    one send attempt (visible Send/Bhejo button near the box if one
    exists - this also covers text areas where Enter means newline -
    otherwise a single Enter key press). Verification is best
    effort: the message box clearing means the send is verified;
    anything else is reported as could-not-confirm, never retried,
    so the message cannot be sent twice by VYRON.
    """
    _check_cancelled(token)
    _require_single_line(text)
    if not text.strip():
        raise BrowserControlError(
            "I need the message text. Say it like this: 'message "
            "bhejo hello bhai'."
        )
    if len(text) > MAX_MESSAGE_LENGTH:
        raise BrowserControlError(
            f"Messages can be at most {MAX_MESSAGE_LENGTH} "
            "characters in this version, so nothing was typed."
        )
    state = _focused_state(page, _MESSAGE_TARGET_JS)
    _require_focused_editable(state, "message box")
    if str(state.get("value") or "") != "":
        raise BrowserControlError(
            "The message box already contains text, so I did not "
            "type or send anything - sending would have included "
            "that text too. Clear the box yourself (or send that "
            "draft yourself), click into the empty message box, "
            "and ask me again."
        )
    _type_draft(page, text, token)
    draft = _message_box_value(page)
    if draft is not None and draft.strip() != text.strip():
        raise BrowserControlError(
            "I typed the draft, but the message box does not show "
            "exactly that text (the page may have changed it), so "
            "I did not ask to send it. Nothing was sent; please "
            "check the draft in the message box yourself."
        )
    _check_cancelled(token)
    try:
        title = re.sub(r"\s+", " ", page.title() or "").strip()
    except Exception:
        title = ""
    host = urlparse(str(getattr(page, "url", "") or "")).netloc
    summary = message_confirmation_summary(text, title, host)
    raw_outcome = confirm(summary)
    if isinstance(raw_outcome, ConfirmationOutcome):
        outcome = raw_outcome
    else:
        outcome = (
            ConfirmationOutcome.APPROVED
            if raw_outcome
            else ConfirmationOutcome.CANCELLED
        )
    if not outcome.approved:
        raise ConfirmationDeclinedError(_message_declined_message(outcome))
    _check_cancelled(token)
    # Send exactly once, only now, after explicit confirmation.
    method = "Enter"
    try:
        has_button = bool(page.evaluate(_SEND_BUTTON_JS))
    except Exception:
        has_button = False
    try:
        if has_button:
            method = "Send button"
            page.locator(
                '[data-vyron-send-button="1"]'
            ).first.click(timeout=_CLICK_TIMEOUT_MS)
        else:
            page.keyboard.press("Enter")
    except Exception as exc:
        raise BrowserControlError(
            "You confirmed, but the send action itself failed, so "
            "I could not confirm whether the message was sent. "
            "Please check the chat before trying again, so the "
            "message is not sent twice."
        ) from exc
    # Best-effort verification: a cleared message box means sent.
    try:
        page.wait_for_timeout(700)
    except Exception:
        pass
    value = _message_box_value(page)
    verified = value is not None and value.strip() == ""
    return {
        "chars": len(text),
        "method": method,
        "verified": verified,
        "host": host,
    }


class CreateGitHubRepoTool:
    """Tool: create a GitHub repository, confirmation-gated."""

    def __init__(
        self,
        session: Optional[BrowserSession] = None,
        broker: Optional[ConfirmationBroker] = None,
    ) -> None:
        self._session = session
        self._broker = broker

    @property
    def _browser(self) -> BrowserSession:
        return self._session or default_browser_session()

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="create_github_repo",
            description=(
                "Create a new GitHub repository in VYRON's controlled "
                "browser. The form is filled, then the user must "
                "confirm in VYRON before anything is submitted. Use "
                "for requests like 'github par my-project naam ki "
                "private repository banao' or 'create a public repo "
                "named my-project'. A name is required; if the user "
                "did not give one, ask for it instead of inventing "
                "one. Default visibility is private unless the user "
                "says public."
            ),
            input_schema={
                "name": ArgumentSpec(
                    type=str,
                    required=True,
                    description=(
                        "Repository name: letters, numbers, hyphens, "
                        "underscores, periods."
                    ),
                    non_empty=True,
                    max_length=MAX_REPO_NAME_LENGTH,
                ),
                "visibility": ArgumentSpec(
                    type=str,
                    required=False,
                    allowed_values=frozenset({"private", "public"}),
                    description="private (default) or public.",
                ),
                "description": ArgumentSpec(
                    type=str,
                    required=False,
                    description="Optional repository description.",
                    max_length=MAX_REPO_DESCRIPTION_LENGTH,
                ),
            },
            risk_tier=RiskTier.CONSEQUENTIAL,
            cancellable=True,
            timeout_seconds=300.0,
            idempotent=False,
            verify=_verified,
            requires_confirmation=True,
            confirmation_mode="during",
            confirmation_summary=lambda args: (
                github_repo_confirmation_summary(
                    str(args.get("name", "")),
                    str(args.get("visibility", "private")),
                    str(args.get("description", "")),
                )
            ),
        )

    def __call__(
        self, arguments: Mapping[str, Any], token: CancellationToken
    ) -> ToolResult:
        name = str(arguments.get("name", "")).strip()
        visibility = str(arguments.get("visibility", "private"))
        description = str(arguments.get("description", "") or "")
        error = validate_github_repo_name(name)
        if error:
            return ToolResult.fail(error)
        if self._broker is None:
            return ToolResult.fail(
                "Creating a repository needs the confirmation dialog, "
                "which is not available in this run. Nothing was "
                "created."
            )
        broker = self._broker

        def confirm(summary: str) -> ConfirmationOutcome:
            return broker.request(summary, token=token)

        try:
            outcome = self._browser.create_github_repo(
                name, visibility, description, confirm, token
            )
        except BrowserControlError as exc:
            return ToolResult.fail(str(exc))
        result = ToolResult.ok(
            f"Created {visibility} GitHub repository '{name}': "
            f"{outcome['url']}",
            name=name,
            visibility=visibility,
            url=outcome["url"],
        )
        result.verification = VerificationStatus.VERIFIED
        return result


class TypeIntoPageTool:
    """Tool: type a draft into the focused page text box (no send)."""

    def __init__(self, session: Optional[BrowserSession] = None) -> None:
        self._session = session

    @property
    def _browser(self) -> BrowserSession:
        return self._session or default_browser_session()

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="type_into_page",
            description=(
                "Type text into the currently focused text box in "
                "VYRON's controlled browser, as a draft only: it "
                "never presses Enter and never sends or submits. "
                "Use for requests like 'page mein likho hello' or "
                "'type karo hello'. Refuses password fields. To "
                "actually send a message, use send_message instead."
            ),
            input_schema={
                "text": ArgumentSpec(
                    type=str,
                    required=True,
                    description="Draft text to type (not sent).",
                    non_empty=True,
                    max_length=MAX_TYPE_TEXT_LENGTH,
                )
            },
            risk_tier=RiskTier.LOW,
            cancellable=True,
            timeout_seconds=30.0,
            idempotent=False,
            verify=_verified,
        )

    def __call__(
        self, arguments: Mapping[str, Any], token: CancellationToken
    ) -> ToolResult:
        text = str(arguments.get("text", ""))
        try:
            outcome = self._browser.type_into_page(text, token)
        except BrowserControlError as exc:
            return ToolResult.fail(str(exc))
        # The typed text itself is not echoed into summaries/logs.
        result = ToolResult.ok(
            f"Typed {outcome['chars']} characters into the page as "
            "a draft. I did not press Enter or send anything.",
            chars=outcome["chars"],
            local_only=True,
        )
        result.verification = VerificationStatus.VERIFIED
        return result


class SendMessageTool:
    """Tool: send a message from the focused chat box, gated.

    The exact text is typed as a draft first; the user then sees the
    exact text and page in the confirmation panel and must press
    Confirm before anything is sent.
    """

    def __init__(
        self,
        session: Optional[BrowserSession] = None,
        broker: Optional[ConfirmationBroker] = None,
    ) -> None:
        self._session = session
        self._broker = broker

    @property
    def _browser(self) -> BrowserSession:
        return self._session or default_browser_session()

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(
            name="send_message",
            description=(
                "Send a message in the chat currently open in "
                "VYRON's controlled browser. The user must already "
                "have the chat open with the empty message box "
                "clicked/focused; this tool cannot choose a person "
                "or open a chat. The exact text is typed as a "
                "draft, then the user must confirm the exact text "
                "and page in VYRON before anything is sent, so it "
                "is safe to plan when the user explicitly asks to "
                "send, for example 'message bhejo hello bhai', "
                "'bhej do hello' or 'send message hello'. Use the "
                "exact text the user gave; never invent or change "
                "it. Single line only. Refuses password fields. "
                "Not for email, login, payment, deleting, or "
                "settings actions."
            ),
            input_schema={
                "text": ArgumentSpec(
                    type=str,
                    required=True,
                    description=(
                        "Exact single-line message text to send."
                    ),
                    non_empty=True,
                    max_length=MAX_MESSAGE_LENGTH,
                )
            },
            risk_tier=RiskTier.CONSEQUENTIAL,
            cancellable=True,
            timeout_seconds=300.0,
            idempotent=False,
            verify=_verified,
            requires_confirmation=True,
            confirmation_mode="during",
            # Generic on purpose: the exact text and page are shown
            # by the tool itself at confirmation time, in the panel
            # only, and must never reach events or history.
            confirmation_summary=lambda args: (
                "Send a message in the current browser chat? The "
                "exact message and page will be shown for "
                "confirmation after it is typed as a draft."
            ),
        )

    def __call__(
        self, arguments: Mapping[str, Any], token: CancellationToken
    ) -> ToolResult:
        text = str(arguments.get("text", ""))
        if self._broker is None:
            return ToolResult.fail(
                "Sending a message needs the confirmation dialog, "
                "which is not available in this run. Nothing was "
                "typed or sent."
            )
        broker = self._broker

        def confirm(summary: str) -> ConfirmationOutcome:
            return broker.request(summary, token=token)

        try:
            outcome = self._browser.send_message(text, confirm, token)
        except BrowserControlError as exc:
            return ToolResult.fail(str(exc))
        # The message text itself is not echoed into summaries/logs.
        where = f" on {outcome['host']}" if outcome["host"] else ""
        if outcome["verified"]:
            result = ToolResult.ok(
                f"Message sent{where}. I checked that the message "
                "box cleared after sending.",
                chars=outcome["chars"],
                method=outcome["method"],
                host=outcome["host"],
                local_only=True,
            )
            result.verification = VerificationStatus.VERIFIED
        else:
            result = ToolResult.ok(
                f"I pressed {outcome['method']}{where}, but I "
                "could not confirm the message was sent because "
                "the message box did not clear. Please check the "
                "chat before trying again, so the message is not "
                "sent twice.",
                chars=outcome["chars"],
                method=outcome["method"],
                host=outcome["host"],
                local_only=True,
            )
            result.verification = VerificationStatus.NOT_VERIFIED
        return result
