"""Alpha 0.5.1 tests: open_website and web_search tools."""

from __future__ import annotations

import json
import unittest

from vyron.brain.planner import BrainPlanner
from vyron.core.cancellation import CancellationToken
from vyron.core.engine import VyronEngine
from vyron.core.models import TaskStatus, VerificationStatus
from vyron.core.planner import Plan, Refusal
from vyron.core.router import route
from vyron.tools.app_launcher import LaunchOutcome
from vyron.tools.browser import (
    ALLOWED_SITE_IDS,
    MAX_QUERY_LENGTH,
    SITE_URLS,
    OpenWebsiteTool,
    UnsupportedPlatformBrowserOpener,
    WebSearchTool,
    WindowsBrowserOpener,
    build_search_url,
    website_url,
)
from vyron.tools.builtin import HELP_TEXT, build_default_registry
from vyron.tools.registry import RegistryError


class FakeBrowserAdapter:
    def __init__(self):
        self.opened = []  # (url, display)

    def open_url(self, url, display):
        self.opened.append((url, display))
        return LaunchOutcome(True, f"Opened {display}.", pid=3)


class FakeProvider:
    name = "Groq"
    model = "fake-model"

    def __init__(self, steps):
        self.reply = json.dumps({"steps": steps, "reply": "", "refusal": ""})
        self.calls = []

    def complete(self, system_prompt, user_prompt):
        self.calls.append((system_prompt, user_prompt))
        return self.reply


def make_registry():
    browser = FakeBrowserAdapter()
    registry = build_default_registry(browser_adapter=browser)
    return registry, browser


class RouterWebsiteTest(unittest.TestCase):
    def test_site_aliases(self):
        cases = [
            ("youtube kholo", "youtube"),
            ("youtube chalao", "youtube"),
            ("open youtube", "youtube"),
            ("gmail kholo", "gmail"),
            ("github kholo", "github"),
            ("google kholo", "google"),
            ("chatgpt kholo", "chatgpt"),
            ("chat gpt kholo", "chatgpt"),
            ("whatsapp kholo", "whatsapp_web"),
            ("whatsapp web kholo", "whatsapp_web"),
            ("instagram kholo", "instagram"),
            ("linkedin kholo", "linkedin"),
        ]
        for text, site_id in cases:
            result = route(text)
            self.assertTrue(result.matched, text)
            self.assertEqual(result.tool_name, "open_website", text)
            self.assertEqual(result.arguments, {"site_id": site_id}, text)

    def test_chrome_mein_youtube_opens_youtube_not_chrome(self):
        for text in [
            "chrome mein youtube kholo",
            "chrome me youtube open karo",
            "chrome par youtube chalao",
            "youtube chrome mein kholo",
            "vyron chrome mein gmail kholo bhai",
        ]:
            result = route(text)
            self.assertTrue(result.matched, text)
            self.assertEqual(result.tool_name, "open_website", text)
        self.assertEqual(
            route("chrome mein youtube kholo").arguments,
            {"site_id": "youtube"},
        )
        # Plain Chrome / Google Chrome still open the app.
        self.assertEqual(route("chrome kholo").tool_name, "open_app")
        self.assertEqual(
            route("google chrome kholo").arguments, {"app_id": "chrome"}
        )

    def test_unlisted_and_two_thing_still_refused(self):
        for text in [
            "spotify kholo",
            "youtube aur gmail kholo",
            "chrome aur youtube kholo",
            "calculator mein 2+2 karo",
            "lofi music chalao",  # no search word: brain's job
        ]:
            self.assertFalse(route(text).matched, text)


class RouterSearchTest(unittest.TestCase):
    def test_search_variants(self):
        cases = [
            ("google par python search karo", "python", "google"),
            ("python search karo", "python", "google"),
            ("lofi music search karo", "lofi music", "google"),
            ("python dhoondo", "python", "google"),
            ("search python tutorial", "python tutorial", "google"),
            ("youtube par lofi music search karo", "lofi music", "youtube"),
            ("youtube par lofi music chalao", "lofi music", "youtube"),
            ("youtube mein arijit singh search karo", "arijit singh", "youtube"),
        ]
        for text, query, engine in cases:
            result = route(text)
            self.assertTrue(result.matched, text)
            self.assertEqual(result.tool_name, "web_search", text)
            self.assertEqual(
                result.arguments, {"query": query, "engine": engine}, text
            )

    def test_empty_search_refused(self):
        for text in ["search karo", "youtube par search karo"]:
            self.assertFalse(route(text).matched, text)


class UrlBuildingTest(unittest.TestCase):
    def test_fixed_site_urls(self):
        self.assertEqual(
            ALLOWED_SITE_IDS,
            frozenset({"youtube", "google", "gmail", "github", "chatgpt",
                       "whatsapp_web", "instagram", "linkedin"}),
        )
        self.assertEqual(website_url("youtube"), "https://www.youtube.com/")
        self.assertEqual(
            website_url("whatsapp_web"), "https://web.whatsapp.com/"
        )
        self.assertIsNone(website_url("spotify"))
        self.assertIsNone(website_url("https://evil.example/"))
        for url in SITE_URLS.values():
            self.assertTrue(url.startswith("https://"), url)

    def test_search_url_exact_and_encoded(self):
        self.assertEqual(
            build_search_url("google", "lofi music"),
            "https://www.google.com/search?q=lofi+music",
        )
        self.assertEqual(
            build_search_url("youtube", "lofi music"),
            "https://www.youtube.com/results?search_query=lofi+music",
        )
        # Host/URL-looking query text is encoded, never navigated to.
        url = build_search_url("google", "https://evil.example/x?y=1&z=2")
        self.assertTrue(url.startswith("https://www.google.com/search?q="))
        self.assertNotIn("evil.example/x", url)
        self.assertIn("evil.example%2Fx", url)

    def test_search_url_rejects_bad_input(self):
        for engine, query in [
            ("bing", "python"),
            ("google", ""),
            ("google", "   "),
            ("google", "x" * (MAX_QUERY_LENGTH + 1)),
        ]:
            with self.assertRaises(ValueError, msg=f"{engine} {query!r}"):
                build_search_url(engine, query)


class RegistryValidationTest(unittest.TestCase):
    def test_invalid_arguments_refused(self):
        registry, _ = make_registry()
        for tool, args in [
            ("open_website", {"site_id": "spotify"}),
            ("open_website", {"site_id": "https://evil.example/"}),
            ("web_search", {"query": "", "engine": "google"}),
            ("web_search", {"query": "   "}),
            ("web_search", {"query": "x" * (MAX_QUERY_LENGTH + 1)}),
            ("web_search", {"query": "python", "engine": "bing"}),
            ("web_search", {"engine": "google"}),
        ]:
            with self.assertRaises(RegistryError, msg=f"{tool} {args}"):
                registry.validate_arguments(tool, args)

    def test_query_stripped_and_engine_optional(self):
        registry, _ = make_registry()
        clean = registry.validate_arguments(
            "web_search", {"query": "  python  "}
        )
        self.assertEqual(clean, {"query": "python"})


class LauncherTest(unittest.TestCase):
    def test_chrome_argument_construction(self):
        calls = []

        class FakeProcess:
            pid = 42

        def fake_popen(argv, shell=False):
            calls.append((argv, shell))
            return FakeProcess()

        env = {"ProgramFiles": r"C:\Program Files",
               "ProgramFiles(x86)": "", "LOCALAPPDATA": ""}
        opener = WindowsBrowserOpener(
            popen=fake_popen, environ=env, path_exists=lambda p: True
        )
        outcome = opener.open_url("https://www.youtube.com/", "YouTube")
        self.assertTrue(outcome.started)
        self.assertEqual(
            calls,
            [([r"C:\Program Files\Google\Chrome\Application\chrome.exe",
               "https://www.youtube.com/"], False)],
        )
        self.assertIn("could not confirm", outcome.detail)

    def test_default_browser_fallback(self):
        started = []

        def failing_popen(argv, shell=False):
            raise OSError("not found")

        opener = WindowsBrowserOpener(
            popen=failing_popen,
            startfile=started.append,
            environ={"ProgramFiles": "", "ProgramFiles(x86)": "",
                     "LOCALAPPDATA": ""},
            path_exists=lambda p: False,
        )
        outcome = opener.open_url("https://mail.google.com/", "Gmail")
        self.assertTrue(outcome.started)
        self.assertEqual(started, ["https://mail.google.com/"])
        self.assertIn("default browser", outcome.detail)

    def test_no_browser_honest_failure(self):
        def failing_popen(argv, shell=False):
            raise OSError("not found")

        opener = WindowsBrowserOpener(
            popen=failing_popen,
            startfile=None,
            environ={"ProgramFiles": "", "ProgramFiles(x86)": "",
                     "LOCALAPPDATA": ""},
            path_exists=lambda p: False,
        )
        opener._startfile = None  # no default-browser route either
        outcome = opener.open_url("https://www.youtube.com/", "YouTube")
        self.assertFalse(outcome.started)

    def test_unsupported_platform_fails_honestly(self):
        outcome = UnsupportedPlatformBrowserOpener().open_url(
            "https://www.youtube.com/", "YouTube"
        )
        self.assertFalse(outcome.started)
        self.assertIn("only supported on Windows", outcome.detail)

    def test_tool_verification_is_not_verified(self):
        browser = FakeBrowserAdapter()
        tool = OpenWebsiteTool(browser)
        result = tool({"site_id": "youtube"}, CancellationToken())
        self.assertTrue(result.success)
        self.assertEqual(
            tool.spec.verify({"site_id": "youtube"}, result),
            VerificationStatus.NOT_VERIFIED,
        )
        search = WebSearchTool(browser)
        result = search({"query": "lofi"}, CancellationToken())  # no engine
        self.assertTrue(result.success)
        self.assertEqual(
            browser.opened[-1][0],
            "https://www.google.com/search?q=lofi",
        )


class BrainPlansTest(unittest.TestCase):
    def test_brain_chrome_mein_youtube_single_step(self):
        registry, _ = make_registry()
        provider = FakeProvider(
            [{"tool": "open_website", "arguments": {"site_id": "youtube"},
              "description": "Open YouTube"}]
        )
        planner = BrainPlanner(registry, [provider])
        # Free-form phrasing the router does not claim.
        plan = planner.plan("bhai zara chrome khol ke usme youtube chala de")
        self.assertIsInstance(plan, Plan)
        self.assertEqual([s.tool_name for s in plan.steps], ["open_website"])
        prompt = provider.calls[0][0]
        self.assertIn("open_website", prompt)
        self.assertIn("web_search", prompt)
        self.assertIn("chrome mein youtube kholo", prompt)
        self.assertIn("'youtube'", prompt)

    def test_brain_youtube_search_plan(self):
        registry, _ = make_registry()
        provider = FakeProvider(
            [{"tool": "web_search",
              "arguments": {"query": "lofi music", "engine": "youtube"},
              "description": "Search YouTube for lofi music"}]
        )
        planner = BrainPlanner(registry, [provider])
        plan = planner.plan("kuch lofi sunna hai youtube pe laga de")
        self.assertIsInstance(plan, Plan)
        self.assertEqual(plan.steps[0].tool_name, "web_search")
        self.assertEqual(plan.steps[0].arguments["engine"], "youtube")

    def test_brain_invalid_site_and_query_refused(self):
        registry, _ = make_registry()
        for steps in [
            [{"tool": "open_website",
              "arguments": {"site_id": "https://evil.example/"},
              "description": "Open site"}],
            [{"tool": "web_search",
              "arguments": {"query": "", "engine": "google"},
              "description": "Search"}],
            [{"tool": "web_search",
              "arguments": {"query": "x" * (MAX_QUERY_LENGTH + 1)},
              "description": "Search"}],
        ]:
            planner = BrainPlanner(registry, [FakeProvider(steps)])
            self.assertIsInstance(
                planner.plan("kuch ajeeb sa request hai ye"), Refusal
            )

    def test_engine_end_to_end(self):
        registry, browser = make_registry()
        engine = VyronEngine(registry)
        try:
            task = engine.wait_for_task(
                engine.submit("chrome mein youtube kholo").id
            )
            self.assertEqual(task.status, TaskStatus.COMPLETED)
            self.assertEqual(
                browser.opened[-1][0], "https://www.youtube.com/"
            )
            task = engine.wait_for_task(
                engine.submit("youtube par lofi music search karo").id
            )
            self.assertEqual(task.status, TaskStatus.COMPLETED)
            self.assertEqual(
                browser.opened[-1][0],
                "https://www.youtube.com/results?search_query=lofi+music",
            )
        finally:
            engine.shutdown()


class HelpTextTest(unittest.TestCase):
    def test_help_lists_websites_and_search(self):
        for fragment in ["YouTube", "chrome mein youtube kholo",
                         "gmail kholo", "google par python search karo",
                         "youtube par lofi music search karo"]:
            self.assertIn(fragment, HELP_TEXT)


if __name__ == "__main__":
    unittest.main()
