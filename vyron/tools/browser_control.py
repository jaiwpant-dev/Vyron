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

Safety scope for this phase: play the first YouTube result for a
query, open the first Google result for a query, and read the current
page aloud in the Response panel. There are deliberately no
create/submit/send/login/password actions; those arrive later behind
explicit confirmation. Page text read by ``read_current_page`` stays
on this machine: it is shown in the Response panel, never sent to the
brain, and not written to task history.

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
from urllib.parse import parse_qs, urlparse

from vyron.core.cancellation import CancellationToken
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
