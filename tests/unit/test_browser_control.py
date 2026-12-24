"""Alpha 0.6 tests: browser operation (play, first result, read page).

No real browser and no live sites: page operations run against fake
page objects, and the session runs against a fake Playwright factory.
"""

from __future__ import annotations

import json
import sys
import unittest
from unittest import mock
from pathlib import Path

from vyron.brain.planner import BrainPlanner
from vyron.core.cancellation import CancellationToken
from vyron.core.router import route
from vyron.tools.browser_control import (
    INSTALL_HINT,
    MAX_PAGE_TEXT_LENGTH,
    BrowserControlError,
    BrowserSearchOpenTool,
    BrowserSession,
    PlayYouTubeTool,
    ReadCurrentPageTool,
    browser_search_open_on_page,
    clean_youtube_title,
    format_page_reading,
    is_watch_url,
    pick_first_google_result,
    pick_first_video,
    play_youtube_on_page,
    profile_dir,
    read_page,
    truncate_page_text,
)
from vyron.tools.builtin import HELP_TEXT, build_default_registry
from vyron.tools.registry import RegistryError


class FakeLocator:
    def __init__(self, page, selector):
        self._page = page
        self._selector = selector

    @property
    def first(self):
        return self

    def count(self):
        return 1 if self._selector in self._page.clickable else 0

    def click(self, timeout=None):
        self._page.clicked.append(self._selector)
        target = self._page.clickable.get(self._selector)
        if target is None:
            raise RuntimeError(f"not clickable: {self._selector}")
        self._page.url, self._page._title = target


class FakeRoleLocator(FakeLocator):
    pass


class FakePage:
    """Minimal Playwright page stand-in."""

    def __init__(self, candidates=None, title="", url="about:blank",
                 body_text="", consent=False):
        self.candidates = candidates or []
        self._title = title
        self.url = url
        self.body_text = body_text
        self.consent = consent
        self.visited = []
        self.clicked = []
        self.clickable = {}  # selector -> (url, title)
        self.closed = False
        self.evaluated = []

    def goto(self, url, wait_until=None, timeout=None):
        self.visited.append(url)
        self.url = url

    def wait_for_selector(self, selector, timeout=None):
        return None

    def wait_for_load_state(self, state, timeout=None):
        return None

    def evaluate(self, script):
        self.evaluated.append(script)
        if "video-title" in script or "a h3" in script:
            return list(self.candidates)
        return "playing"

    def locator(self, selector):
        return FakeLocator(self, selector)

    def get_by_role(self, role, name=None):
        locator = FakeRoleLocator(self, f"role:{name}")
        if self.consent and name == "Accept all":
            self.clickable[f"role:{name}"] = (self.url, self._title)
        return locator

    def title(self):
        return self._title

    def inner_text(self, selector, timeout=None):
        return self.body_text

    def is_closed(self):
        return self.closed


def youtube_page():
    page = FakePage(candidates=[
        {"href": "https://www.youtube.com/shorts/abc", "title": "A short"},
        {"href": "https://googleadservices.com/pagead/x", "title": "Ad"},
        {"href": "https://www.youtube.com/watch?v=vid1",
         "title": "Arijit Singh Hits"},
        {"href": "https://www.youtube.com/watch?v=vid2", "title": "Second"},
    ], consent=True)
    page.clickable['a[href*="/watch?v=vid1"]'] = (
        "https://www.youtube.com/watch?v=vid1",
        "(3) Arijit Singh Hits - YouTube",
    )
    return page


class RouterPlayTest(unittest.TestCase):
    def test_play_variants(self):
        cases = [
            ("play arijit singh song", "arijit singh song"),
            ("arijit singh song play karo", "arijit singh song"),
            ("youtube par lofi music play karo", "lofi music"),
            ("youtube mein lofi music chalao", "lofi music"),
            ("lofi music chalao", "lofi music"),
            ("lofi music bajao", "lofi music"),
            ("vyron play lofi music bhai", "lofi music"),
        ]
        for text, query in cases:
            result = route(text)
            self.assertTrue(result.matched, text)
            self.assertEqual(result.tool_name, "play_youtube", text)
            self.assertEqual(result.arguments, {"query": query}, text)

    def test_open_and_search_behaviour_unchanged(self):
        self.assertEqual(route("youtube chalao").tool_name, "open_website")
        self.assertEqual(route("notepad chalao").tool_name, "open_app")
        self.assertEqual(
            route("youtube par lofi music search karo").tool_name,
            "web_search",
        )
        self.assertEqual(route("chrome kholo").tool_name, "open_app")

    def test_play_refusals(self):
        for text in [
            "play karo",
            "youtube play karo",
            "lofi aur arijit play karo",
            "spotify par lofi play karo aur status batao",
        ]:
            # Two-thing / empty-query requests stay unmatched (brain).
            self.assertNotEqual(route(text).tool_name, "play_youtube", text)


class RouterFirstResultAndReadTest(unittest.TestCase):
    def test_first_result_variants(self):
        cases = [
            ("python tutorial ka pehla result kholo", "python tutorial"),
            ("google par python ka pehla result kholo", "python"),
            ("python first result open karo", "python"),
        ]
        for text, query in cases:
            result = route(text)
            self.assertTrue(result.matched, text)
            self.assertEqual(result.tool_name, "browser_search_open", text)
            self.assertEqual(
                result.arguments, {"query": query, "engine": "google"}, text
            )

    def test_read_page_variants(self):
        for text in [
            "page par kya hai",
            "is page ko padho",
            "page padho",
            "read current page",
        ]:
            result = route(text)
            self.assertTrue(result.matched, text)
            self.assertEqual(result.tool_name, "read_current_page", text)
            self.assertEqual(result.arguments, {}, text)

    def test_plain_search_still_lists(self):
        result = route("google par python search karo")
        self.assertEqual(result.tool_name, "web_search")


class SelectionLogicTest(unittest.TestCase):
    def test_pick_first_video_skips_shorts_and_ads(self):
        chosen = pick_first_video(youtube_page().candidates)
        self.assertEqual(chosen["href"], "https://www.youtube.com/watch?v=vid1")
        self.assertIsNone(pick_first_video([
            {"href": "https://www.youtube.com/shorts/x", "title": "s"},
        ]))
        self.assertTrue(is_watch_url("https://www.youtube.com/watch?v=x"))
        self.assertFalse(is_watch_url("https://www.youtube.com/results?q=x"))

    def test_pick_first_google_result_skips_google_and_ads(self):
        chosen = pick_first_google_result([
            {"href": "https://www.google.com/search?q=python", "title": "g"},
            {"href": "https://googleadservices.com/aclk?x=1", "title": "ad"},
            {"href": "https://docs.python.org/3/tutorial/", "title": "Tutorial"},
        ])
        self.assertEqual(chosen["href"], "https://docs.python.org/3/tutorial/")

    def test_title_and_text_formatting(self):
        self.assertEqual(
            clean_youtube_title("(12)  Lofi Beats - YouTube"), "Lofi Beats"
        )
        long_text = "word " * 1000
        truncated = truncate_page_text(long_text)
        self.assertLessEqual(len(truncated), MAX_PAGE_TEXT_LENGTH + 2)
        reading = format_page_reading("Title", "https://example.com", "hello")
        self.assertIn("Title", reading)
        self.assertIn("hello", reading)

    def test_profile_dir_windows_and_linux(self):
        win = profile_dir({"LOCALAPPDATA": r"C:\Users\t\AppData\Local"}, "win32")
        self.assertEqual(
            win, Path(r"C:\Users\t\AppData\Local") / "VYRON" / "browser-profile"
        )
        linux = profile_dir({"XDG_DATA_HOME": "/tmp/data"}, "linux")
        self.assertEqual(linux, Path("/tmp/data") / "vyron" / "browser-profile")


class PageOperationTest(unittest.TestCase):
    def test_play_youtube_clicks_first_video_and_verifies(self):
        page = youtube_page()
        outcome = play_youtube_on_page(page, "arijit singh song")
        self.assertEqual(outcome["title"], "Arijit Singh Hits")
        self.assertTrue(is_watch_url(outcome["url"]))
        self.assertIn("youtube.com/results", page.visited[0])
        self.assertIn('a[href*="/watch?v=vid1"]', page.clicked)
        self.assertIn("role:Accept all", page.clicked)  # consent dismissed

    def test_play_youtube_no_video_fails_honestly(self):
        page = FakePage(candidates=[
            {"href": "https://www.youtube.com/shorts/x", "title": "s"},
        ])
        with self.assertRaises(BrowserControlError) as ctx:
            play_youtube_on_page(page, "nothing")
        self.assertIn("No playable video", str(ctx.exception))

    def test_search_open_clicks_first_result(self):
        page = FakePage(candidates=[
            {"href": "https://www.google.com/search?q=x", "title": "g"},
            {"href": "https://example.com/python", "title": "Python"},
        ])
        page.clickable['a[href="https://example.com/python"]'] = (
            "https://example.com/python", "Python Tutorial",
        )
        outcome = browser_search_open_on_page(page, "python tutorial")
        self.assertEqual(outcome["title"], "Python Tutorial")
        self.assertEqual(outcome["url"], "https://example.com/python")

    def test_search_open_captcha_fails_honestly(self):
        page = FakePage()

        def goto(url, wait_until=None, timeout=None):
            page.url = "https://www.google.com/sorry/index?continue=x"

        page.goto = goto
        with self.assertRaises(BrowserControlError) as ctx:
            browser_search_open_on_page(page, "python")
        self.assertIn("captcha", str(ctx.exception))

    def test_read_page_truncates(self):
        page = FakePage(title="Example", url="https://example.com",
                        body_text="hello world\n" * 500)
        reading = read_page(page)
        self.assertEqual(reading["title"], "Example")
        formatted = format_page_reading(
            reading["title"], reading["url"], reading["text"]
        )
        self.assertLess(len(formatted), MAX_PAGE_TEXT_LENGTH + 200)


class FakeContext:
    def __init__(self, page):
        self.pages = [page]
        self.closed = False

    def new_page(self):
        return self.pages[0]

    def close(self):
        self.closed = True


class FakeChromium:
    def __init__(self, page, fail_channels=()):
        self._page = page
        self._fail = fail_channels
        self.launches = []

    def launch_persistent_context(self, profile, channel=None, headless=None):
        self.launches.append((profile, channel, headless))
        if channel in self._fail:
            raise RuntimeError(f"{channel} not installed")
        return FakeContext(self._page)


class FakePlaywright:
    def __init__(self, page, fail_channels=()):
        self.chromium = FakeChromium(page, fail_channels)
        self.stopped = False

    def start(self):
        return self

    def stop(self):
        self.stopped = True


class SessionTest(unittest.TestCase):
    def make_session(self, page, fail_channels=()):
        fake = FakePlaywright(page, fail_channels)
        session = BrowserSession(
            profile=Path("/tmp/vyron-test-profile"),
            playwright_factory=lambda: fake,
        )
        self.addCleanup(session.close)
        return session, fake

    def test_session_plays_and_reuses_page(self):
        page = youtube_page()
        session, fake = self.make_session(page)
        outcome = session.play_youtube("arijit singh song")
        self.assertEqual(outcome["title"], "Arijit Singh Hits")
        self.assertTrue(session.is_started)
        # Headed Chrome channel, persistent profile, no download.
        profile, channel, headless = fake.chromium.launches[0]
        self.assertEqual(channel, "chrome")
        self.assertFalse(headless)
        self.assertIn("vyron-test-profile", profile)
        reading = session.read_current_page()
        self.assertEqual(reading["title"], "(3) Arijit Singh Hits - YouTube")

    def test_session_falls_back_to_edge(self):
        page = youtube_page()
        session, fake = self.make_session(page, fail_channels=("chrome",))
        session.play_youtube("arijit singh song")
        channels = [launch[1] for launch in fake.chromium.launches]
        self.assertEqual(channels, ["chrome", "msedge"])

    def test_read_without_page_fails_honestly(self):
        session, _ = self.make_session(FakePage())
        with self.assertRaises(BrowserControlError) as ctx:
            session.read_current_page()
        self.assertIn("No controlled browser page", str(ctx.exception))

    def test_missing_playwright_gives_install_hint(self):
        def missing():
            raise BrowserControlError(INSTALL_HINT)

        session = BrowserSession(
            profile=Path("/tmp/vyron-test-profile"),
            playwright_factory=missing,
        )
        self.addCleanup(session.close)
        with self.assertRaises(BrowserControlError) as ctx:
            session.play_youtube("lofi")
        self.assertIn("pip install -r requirements.txt", str(ctx.exception))
        self.assertIn("No 'playwright install'", str(ctx.exception))


class MissingPlaywrightImportTest(unittest.TestCase):
    def test_real_import_failure_gives_install_hint(self):
        session = BrowserSession(profile=Path("/tmp/vyron-test-profile"))
        self.addCleanup(session.close)
        with mock.patch.dict(sys.modules, {"playwright.sync_api": None}):
            with self.assertRaises(BrowserControlError) as ctx:
                session.play_youtube("lofi")
        self.assertIn("pip install -r requirements.txt", str(ctx.exception))


class EngineReadPageTest(unittest.TestCase):
    def test_page_text_in_result_but_not_events_or_history(self):
        from vyron.core.engine import VyronEngine
        from vyron.storage.db import Database
        from vyron.storage.repositories import TaskRepository
        import tempfile

        page = youtube_page()
        page.body_text = "secret visible page text"
        fake = FakePlaywright(page)
        session = BrowserSession(
            profile=Path("/tmp/vyron-test-profile"),
            playwright_factory=lambda: fake,
        )
        self.addCleanup(session.close)
        registry = build_default_registry(browser_session=session)
        engine = VyronEngine(registry)
        self.addCleanup(engine.shutdown)
        events = []
        engine.bus.subscribe(lambda e: events.append(e.message))
        task = engine.submit("arijit singh song play karo")
        engine.wait_for_task(task.id, timeout=10)
        task = engine.submit("page par kya hai")
        finished = engine.wait_for_task(task.id, timeout=10)
        self.assertIn("secret visible page text", finished.result_summary)
        self.assertNotIn(
            "secret visible page text", "\n".join(events)
        )
        with tempfile.TemporaryDirectory() as tmp:
            repo = TaskRepository(Database(Path(tmp) / "vyron.db"))
            repo.save_task(finished)
            stored = repo.get_task(finished.id)
            self.assertNotIn("secret visible", stored["result_summary"])
            self.assertNotIn(
                "secret visible",
                stored["plan_steps"][0]["output_summary"],
            )


class ToolAndRegistryTest(unittest.TestCase):
    def test_registry_validation(self):
        registry = build_default_registry()
        for tool, args in [
            ("play_youtube", {"query": ""}),
            ("play_youtube", {"query": "x" * 201}),
            ("play_youtube", {}),
            ("browser_search_open", {"query": "x", "engine": "bing"}),
            ("browser_search_open", {"query": "  "}),
            ("read_current_page", {"url": "https://example.com"}),
        ]:
            with self.assertRaises(RegistryError, msg=f"{tool} {args}"):
                registry.validate_arguments(tool, args)
        names = {spec.name for spec in registry.list_specs()}
        self.assertTrue(
            {"play_youtube", "browser_search_open", "read_current_page"}
            <= names
        )
        for spec in registry.list_specs():
            if spec.name in ("create_github_repo", "send_message"):
                # Consequential, but confirmation-gated (0.7 / 0.9).
                self.assertEqual(int(spec.risk_tier), 2)
                self.assertTrue(spec.requires_confirmation)
            else:
                self.assertLessEqual(int(spec.risk_tier), 1, spec.name)

    def test_tools_with_fake_session(self):
        page = youtube_page()
        fake = FakePlaywright(page)
        session = BrowserSession(
            profile=Path("/tmp/vyron-test-profile"),
            playwright_factory=lambda: fake,
        )
        self.addCleanup(session.close)
        token = CancellationToken()
        result = PlayYouTubeTool(session)({"query": "arijit singh"}, token)
        self.assertTrue(result.success)
        self.assertIn("Playing on YouTube: Arijit Singh Hits",
                      result.output_summary)
        page.body_text = "visible page text"
        result = ReadCurrentPageTool(session)({}, token)
        self.assertTrue(result.success)
        self.assertIn("visible page text", result.output_summary)
        self.assertTrue(result.data["local_only"])

    def test_help_mentions_play_and_read(self):
        self.assertIn("play karo", HELP_TEXT)
        self.assertIn("page par kya hai", HELP_TEXT)


class FakeProvider:
    name = "Groq"
    model = "fake-model"

    def __init__(self, steps):
        self.reply = json.dumps({"steps": steps, "reply": "", "refusal": ""})
        self.calls = []

    def complete(self, system_prompt, user_prompt):
        self.calls.append((system_prompt, user_prompt))
        return self.reply


class BrainPlayTest(unittest.TestCase):
    def test_mocked_brain_play_plan(self):
        provider = FakeProvider([{
            "tool": "play_youtube",
            "arguments": {"query": "arijit singh song"},
            "description": "Play Arijit Singh on YouTube",
        }])
        planner = BrainPlanner(build_default_registry(), [provider])
        # Free-form phrasing the router does not claim.
        plan = planner.plan("bhai kuch arijit singh ka gaana suna do")
        self.assertEqual(len(plan.steps), 1)
        self.assertEqual(plan.steps[0].tool_name, "play_youtube")
        prompt = provider.calls[0][0]
        self.assertIn("play_youtube", prompt)
        self.assertIn("explicit confirmation", prompt)

    def test_brain_invalid_play_arguments_refused(self):
        provider = FakeProvider([{
            "tool": "play_youtube",
            "arguments": {"query": ""},
            "description": "Play",
        }])
        planner = BrainPlanner(build_default_registry(), [provider])
        result = planner.plan("bhai kuch suna do")
        self.assertFalse(hasattr(result, "steps") and result.steps)


if __name__ == "__main__":
    unittest.main()
