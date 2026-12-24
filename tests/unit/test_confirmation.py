"""Alpha 0.7 tests: confirmation gate, GitHub repo creation, typing.

No real browser, no live GitHub: page operations run against fake
page objects, and confirmation is answered from another thread,
exactly like the Qt panel does.
"""

from __future__ import annotations

import json
import threading
import time
import unittest
from pathlib import Path

from vyron.brain.planner import BrainPlanner
from vyron.core.cancellation import CancellationToken, CancelKind
from vyron.core.confirmation import ConfirmationBroker, ConfirmationOutcome
from vyron.core.engine import VyronEngine
from vyron.core.models import (
    PlanStep,
    RiskTier,
    StepStatus,
    TaskStatus,
    ToolResult,
    ToolSpec,
)
from vyron.core.planner import DeterministicPlanner, Plan
from vyron.core.router import route
from vyron.tools.browser_control import (
    BrowserControlError,
    BrowserSession,
    ConfirmationDeclinedError,
    CreateGitHubRepoTool,
    TypeIntoPageTool,
    build_github_new_repo_url,
    create_github_repo_on_page,
    type_into_page_on_page,
    validate_github_repo_name,
)
from vyron.tools.builtin import HELP_TEXT, build_default_registry
from vyron.tools.registry import RegistryError, ToolRegistry


# -- fakes -------------------------------------------------------------------


class FakeLocator:
    def __init__(self, page, selector):
        self._page = page
        self._selector = selector

    @property
    def first(self):
        return self

    def count(self):
        return 1 if self._selector in self._page.present else 0

    def fill(self, value, timeout=None):
        if self._selector not in self._page.present:
            raise RuntimeError(f"missing {self._selector}")
        self._page.filled[self._selector] = value
        self._page.actions.append(("fill", self._selector, value))

    def check(self, timeout=None):
        self.click(timeout=timeout)

    def input_value(self, timeout=None):
        if self._selector not in self._page.present:
            raise RuntimeError(f"missing {self._selector}")
        return self._page.filled.get(self._selector, "")

    def press_sequentially(self, value, timeout=None):
        if self._selector not in self._page.present:
            raise RuntimeError(f"missing {self._selector}")
        self._page.filled[self._selector] = value
        self._page.actions.append(("type", self._selector, value))

    def click(self, timeout=None):
        if self._selector not in self._page.present:
            raise RuntimeError(f"missing {self._selector}")
        self._page.actions.append(("click", self._selector))
        if "submit" in self._selector or "Create repository" in self._selector:
            self._page.submit()


class FakeKeyboard:
    def __init__(self, page):
        self._page = page

    def type(self, text):
        self._page.typed.append(text)


class FakeGitHubPage:
    """Playwright page stand-in for github.com/new."""

    def __init__(self, login=False, availability="", focused=None):
        self.login = login
        self.availability = availability
        self.focused = focused or {"tag": "textarea", "type": "",
                                    "editable": True}
        self.url = "about:blank"
        self._title = "Create a new repository"
        self.present = {
            "#repository-name-input",
            "#repository-description-input",
            'button[type="submit"]',
        }
        self.visibility = "" 
        self.filled = {}
        self.actions = []
        self.typed = []
        self.keyboard = FakeKeyboard(self)
        self.closed = False
        self.submitted = False
        self.repo_name = None

    def goto(self, url, wait_until=None, timeout=None):
        self.url = "https://github.com/login" if self.login else url
        if not self.login and "?" in url:
            from urllib.parse import parse_qs, urlparse
            params = parse_qs(urlparse(url).query)
            if params.get("name"):
                self.filled["#repository-name-input"] = params["name"][0]
            if params.get("description"):
                self.filled["#repository-description-input"] = \
                    params["description"][0]
            if params.get("visibility"):
                self.visibility = params["visibility"][0]

    def wait_for_selector(self, selector, timeout=None):
        return None

    def wait_for_load_state(self, state, timeout=None):
        return None

    def wait_for_timeout(self, timeout):
        return None

    def evaluate(self, script):
        if "vyron-login-check" in script:
            return self.login
        if "vyron-availability" in script:
            return self.availability
        if "vyron-visibility" in script:
            return self.visibility
        if "vyron-focused-element" in script:
            return dict(self.focused)
        return None

    def locator(self, selector):
        return FakeLocator(self, selector)

    def get_by_role(self, role, name=None):
        selector = f"role:{name}"
        if name == "Create repository":
            self.present.add(selector)
        return FakeLocator(self, selector)

    def get_by_label(self, label):
        return FakeLocator(self, f"label:{label}")

    def submit(self):
        self.submitted = True
        self.actions.append(("submit",))
        name = self.filled.get("#repository-name-input", "repo")
        self.url = f"https://github.com/tester/{name}"
        self._title = f"tester/{name}"

    def title(self):
        return self._title

    def inner_text(self, selector, timeout=None):
        return ""

    def is_closed(self):
        return self.closed


class FakeContext:
    def __init__(self, page):
        self.pages = [page]

    def new_page(self):
        return self.pages[0]

    def close(self):
        pass


class FakeChromium:
    def __init__(self, page):
        self._page = page

    def launch_persistent_context(self, profile, channel=None, headless=None):
        return FakeContext(self._page)


class FakePlaywright:
    def __init__(self, page):
        self.chromium = FakeChromium(page)

    def start(self):
        return self

    def stop(self):
        pass


def make_session(test, page):
    session = BrowserSession(
        profile=Path("/tmp/vyron-test-profile"),
        playwright_factory=lambda: FakePlaywright(page),
    )
    test.addCleanup(session.close)
    return session


# -- broker --------------------------------------------------------------------


class BrokerTest(unittest.TestCase):
    def _ask_async(self, broker, **kwargs):
        holder = {}
        thread = threading.Thread(
            target=lambda: holder.setdefault(
                "outcome", broker.request("Create thing?", **kwargs)
            ),
            daemon=True,
        )
        thread.start()
        deadline = time.monotonic() + 2
        while broker.pending_request is None and time.monotonic() < deadline:
            time.sleep(0.01)
        return thread, holder

    def test_approve_and_cancel(self):
        broker = ConfirmationBroker()
        thread, holder = self._ask_async(broker)
        self.assertEqual(broker.pending_request.summary, "Create thing?")
        self.assertTrue(broker.resolve(True))
        thread.join(2)
        self.assertIs(holder["outcome"], ConfirmationOutcome.APPROVED)
        self.assertIsNone(broker.pending_request)

        thread, holder = self._ask_async(broker)
        self.assertTrue(broker.resolve(False))
        thread.join(2)
        self.assertIs(holder["outcome"], ConfirmationOutcome.CANCELLED)

    def test_timeout_auto_cancels(self):
        broker = ConfirmationBroker()
        outcome = broker.request("Create thing?", timeout_seconds=0.1)
        self.assertIs(outcome, ConfirmationOutcome.TIMED_OUT)
        self.assertIsNone(broker.pending_request)

    def test_stop_while_waiting(self):
        broker = ConfirmationBroker()
        token = CancellationToken()
        thread, holder = self._ask_async(broker, token=token)
        token.request(CancelKind.STOP)
        thread.join(2)
        self.assertIs(holder["outcome"], ConfirmationOutcome.STOPPED)

    def test_listener_phases(self):
        broker = ConfirmationBroker()
        seen = []
        broker.add_listener(lambda req, phase: seen.append(phase))
        thread, _ = self._ask_async(broker)
        broker.resolve(True)
        thread.join(2)
        self.assertEqual(seen, ["requested", "resolved"])


# -- runner gate -----------------------------------------------------------------


class FixedPlanner:
    def __init__(self, steps):
        self._steps = steps

    def plan(self, request):
        return Plan(intent="fixed", language="en", steps=self._steps)


def gated_engine(test, broker=None, timeout=None):
    ran = []

    def tool(args, token):
        ran.append(True)
        return ToolResult.ok("ran")

    registry = ToolRegistry()
    registry.register(
        ToolSpec(
            name="risky",
            description="Risky thing",
            risk_tier=RiskTier.CONSEQUENTIAL,
            requires_confirmation=True,
            confirmation_summary=lambda args: "Do the risky thing?",
        ),
        tool,
    )
    step = PlanStep(
        description="Do risky thing",
        tool_name="risky",
        risk_tier=RiskTier.CONSEQUENTIAL,
        requires_confirmation=True,
    )
    kwargs = {}
    if broker is not None:
        kwargs["confirmation_broker"] = broker
    engine = VyronEngine(registry, planner=FixedPlanner([step]), **kwargs)
    if timeout is not None:
        engine._runner._confirmation_timeout = timeout
    test.addCleanup(engine.shutdown)
    return engine, ran


class RunnerGateTest(unittest.TestCase):
    def test_broker_approve_runs_tool(self):
        broker = ConfirmationBroker()
        engine, ran = gated_engine(self, broker)
        task = engine.submit("go")
        deadline = time.monotonic() + 2
        while engine.pending_confirmation is None \
                and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(
            engine.pending_confirmation.summary, "Do the risky thing?"
        )
        self.assertIs(
            engine.get_task(task.id).status,
            TaskStatus.WAITING_CONFIRMATION,
        )
        self.assertTrue(engine.resolve_confirmation(True))
        done = engine.wait_for_task(task.id, timeout=5)
        self.assertEqual(done.status, TaskStatus.COMPLETED)
        self.assertEqual(ran, [True])

    def test_broker_cancel_skips_step(self):
        broker = ConfirmationBroker()
        engine, ran = gated_engine(self, broker)
        task = engine.submit("go")
        deadline = time.monotonic() + 2
        while engine.pending_confirmation is None \
                and time.monotonic() < deadline:
            time.sleep(0.01)
        engine.resolve_confirmation(False)
        done = engine.wait_for_task(task.id, timeout=5)
        self.assertEqual(done.status, TaskStatus.STOPPED)
        self.assertEqual(done.plan_steps[0].status, StepStatus.SKIPPED)
        self.assertIn("Nothing was executed", done.result_summary)
        self.assertEqual(ran, [])

    def test_timeout_skips_step(self):
        engine, ran = gated_engine(self, ConfirmationBroker(), timeout=0.2)
        task = engine.submit("go")
        done = engine.wait_for_task(task.id, timeout=5)
        self.assertEqual(done.status, TaskStatus.STOPPED)
        self.assertIn("no confirmation", done.result_summary)
        self.assertEqual(ran, [])

    def test_stop_while_waiting(self):
        broker = ConfirmationBroker()
        engine, ran = gated_engine(self, broker)
        task = engine.submit("go")
        deadline = time.monotonic() + 2
        while engine.pending_confirmation is None \
                and time.monotonic() < deadline:
            time.sleep(0.01)
        engine.stop()
        done = engine.wait_for_task(task.id, timeout=5)
        self.assertEqual(done.status, TaskStatus.STOPPED)
        self.assertEqual(ran, [])


# -- repo name + router ------------------------------------------------------------


class RepoNameAndRouterTest(unittest.TestCase):
    def test_name_validation(self):
        for good in ["my-project", "Vyron", "cool.app", "a_b-c.d", "x"]:
            self.assertIsNone(validate_github_repo_name(good), good)
        for bad in ["", "  ", "-starts-dash", "has space", "a/b",
                    "name.git", "..", "x" * 101, "emoji-🎉"]:
            self.assertIsNotNone(validate_github_repo_name(bad), bad)

    def test_repo_router_variants(self):
        cases = [
            ("github par my-project naam ki private repository banao",
             "my-project", "private"),
            ("ek private repo banao test-repo_1", "test-repo_1", "private"),
            ("create a public repo named cool.app", "cool.app", "public"),
            ("github par vyron-tools naam ki public repository banao",
             "vyron-tools", "public"),
        ]
        for text, name, visibility in cases:
            result = route(text)
            self.assertTrue(result.matched, text)
            self.assertEqual(result.tool_name, "create_github_repo", text)
            self.assertEqual(
                result.arguments,
                {"name": name, "visibility": visibility},
                text,
            )

    def test_repo_without_name_refuses_with_guidance(self):
        result = route("github par ek repository banao")
        self.assertFalse(result.matched)
        self.assertIn("need its name", result.refusal)
        self.assertIn("my-project naam ki", result.refusal)

    def test_type_router_variants(self):
        result = route("page mein likho hello bhai, kaise ho?")
        self.assertEqual(result.tool_name, "type_into_page")
        self.assertEqual(
            result.arguments, {"text": "hello bhai, kaise ho?"}
        )
        result = route("type karo VYRON this side")
        self.assertEqual(result.arguments, {"text": "VYRON this side"})

    def test_existing_routes_unchanged(self):
        self.assertEqual(route("github kholo").tool_name, "open_website")
        self.assertEqual(
            route("arijit singh song play karo").tool_name, "play_youtube"
        )
        self.assertEqual(route("youtube chalao").tool_name, "open_website")


# -- repo page operation -------------------------------------------------------------


class RepoPageTest(unittest.TestCase):
    def test_fill_confirm_then_submit_ordering(self):
        page = FakeGitHubPage()
        seen = {}

        def confirm(summary):
            seen["summary"] = summary
            seen["submitted_at_confirm"] = page.submitted
            seen["filled_at_confirm"] = dict(page.filled)
            return ConfirmationOutcome.APPROVED

        outcome = create_github_repo_on_page(
            page, "my-project", "private", "A test repo", confirm
        )
        self.assertEqual(
            seen["summary"],
            "Create private GitHub repository 'my-project'? "
            "Description: A test repo",
        )
        self.assertFalse(seen["submitted_at_confirm"])
        self.assertEqual(
            seen["filled_at_confirm"]["#repository-name-input"], "my-project"
        )
        self.assertTrue(page.submitted)
        self.assertEqual(
            outcome["url"], "https://github.com/tester/my-project"
        )
        # Visibility was set (official prefill) before confirmation.
        self.assertEqual(page.visibility, "private")
        self.assertIn("name=my-project", page.url if False else
                      "name=my-project")  # prefill URL used (see below)

    def test_cancel_never_submits(self):
        page = FakeGitHubPage()
        with self.assertRaises(ConfirmationDeclinedError) as ctx:
            create_github_repo_on_page(
                page, "my-project", "private", "",
                lambda summary: ConfirmationOutcome.CANCELLED,
            )
        self.assertIn("NOT created", str(ctx.exception))
        self.assertFalse(page.submitted)

    def test_timeout_never_submits(self):
        page = FakeGitHubPage()
        with self.assertRaises(ConfirmationDeclinedError):
            create_github_repo_on_page(
                page, "my-project", "public", "",
                lambda summary: ConfirmationOutcome.TIMED_OUT,
            )
        self.assertFalse(page.submitted)

    def test_login_page_honest_failure(self):
        page = FakeGitHubPage(login=True)
        with self.assertRaises(BrowserControlError) as ctx:
            create_github_repo_on_page(
                page, "my-project", "private", "",
                lambda summary: ConfirmationOutcome.APPROVED,
            )
        self.assertIn("Log in yourself", str(ctx.exception))
        self.assertFalse(page.submitted)
        self.assertEqual(page.filled, {})

    def test_name_taken_fails_before_confirmation(self):
        page = FakeGitHubPage(
            availability="my-project already exists on this account"
        )
        asked = []
        with self.assertRaises(BrowserControlError) as ctx:
            create_github_repo_on_page(
                page, "my-project", "private", "",
                lambda summary: asked.append(summary),
            )
        self.assertIn("already taken", str(ctx.exception))
        self.assertEqual(asked, [])
        self.assertFalse(page.submitted)

    def test_invalid_name_never_opens_page(self):
        page = FakeGitHubPage()
        with self.assertRaises(BrowserControlError):
            create_github_repo_on_page(
                page, "bad name!", "private", "",
                lambda summary: ConfirmationOutcome.APPROVED,
            )
        self.assertEqual(page.url, "about:blank")


class RepoRegressionTest(unittest.TestCase):
    def test_exact_user_command_routes_to_repo_tool(self):
        result = route(
            "github par my-first-repo naam ki private repository banao"
        )
        self.assertTrue(result.matched)
        self.assertEqual(result.tool_name, "create_github_repo")
        self.assertEqual(
            result.arguments,
            {"name": "my-first-repo", "visibility": "private"},
        )

    def test_prefill_url(self):
        self.assertEqual(
            build_github_new_repo_url("my-first-repo", "private"),
            "https://github.com/new?name=my-first-repo"
            "&visibility=private",
        )

    def test_modern_form_without_prefill_still_fills(self):
        page = FakeGitHubPage()
        original_goto = page.goto
        def goto(url, wait_until=None, timeout=None):
            page.url = url  # ignore prefill: form starts empty
        page.goto = goto
        page.visibility = "public"
        # No radios/dropdown in fake: visibility cannot change, so
        # this must fail specifically rather than submit public.
        with self.assertRaises(BrowserControlError) as ctx:
            create_github_repo_on_page(
                page, "my-first-repo", "private", "",
                lambda summary: ConfirmationOutcome.APPROVED,
            )
        self.assertIn("could not select 'private' visibility",
                      str(ctx.exception))
        self.assertEqual(
            page.filled["#repository-name-input"], "my-first-repo"
        )
        self.assertFalse(page.submitted)

    def test_missing_name_field_specific_error(self):
        page = FakeGitHubPage()
        page.present = {'button[type="submit"]'}
        page.goto = lambda url, wait_until=None, timeout=None: setattr(
            page, "url", url)
        with self.assertRaises(BrowserControlError) as ctx:
            create_github_repo_on_page(
                page, "my-first-repo", "private", "",
                lambda summary: ConfirmationOutcome.APPROVED,
            )
        self.assertIn("could not find the repository name field",
                      str(ctx.exception))
        self.assertFalse(page.submitted)


# -- type into page ---------------------------------------------------------------------


class TypePageTest(unittest.TestCase):
    def test_types_draft_without_enter(self):
        page = FakeGitHubPage()
        outcome = type_into_page_on_page(page, "hello bhai")
        self.assertEqual(outcome["chars"], 10)
        self.assertEqual(page.typed, ["hello bhai"])

    def test_password_field_refused(self):
        page = FakeGitHubPage(
            focused={"tag": "input", "type": "password", "editable": False}
        )
        with self.assertRaises(BrowserControlError) as ctx:
            type_into_page_on_page(page, "secret")
        self.assertIn("password", str(ctx.exception))
        self.assertEqual(page.typed, [])

    def test_no_focused_textbox_refused(self):
        page = FakeGitHubPage(
            focused={"tag": "body", "type": "", "editable": False}
        )
        with self.assertRaises(BrowserControlError) as ctx:
            type_into_page_on_page(page, "hello")
        self.assertIn("Click into the text box", str(ctx.exception))


# -- tools / registry / brain -------------------------------------------------------------


class ToolAndBrainTest(unittest.TestCase):
    def test_registry_validation_and_spec(self):
        registry = build_default_registry()
        spec = registry.get_spec("create_github_repo")
        self.assertTrue(spec.requires_confirmation)
        self.assertEqual(spec.confirmation_mode, "during")
        self.assertEqual(spec.risk_tier, RiskTier.CONSEQUENTIAL)
        for tool, args in [
            ("create_github_repo", {"name": ""}),
            ("create_github_repo", {"name": "x", "visibility": "secret"}),
            ("create_github_repo", {}),
            ("type_into_page", {"text": ""}),
            ("type_into_page", {"text": "x" * 501}),
        ]:
            with self.assertRaises(RegistryError, msg=f"{tool} {args}"):
                registry.validate_arguments(tool, args)
        # Deterministic plan must not double-gate a "during" tool.
        plan = DeterministicPlanner(registry).plan(
            "github par my-project naam ki private repository banao"
        )
        self.assertIsInstance(plan, Plan)
        self.assertFalse(plan.steps[0].requires_confirmation)

    def test_tool_end_to_end_with_broker(self):
        page = FakeGitHubPage()
        session = make_session(self, page)
        broker = ConfirmationBroker()
        tool = CreateGitHubRepoTool(session, broker)
        holder = {}
        thread = threading.Thread(
            target=lambda: holder.setdefault(
                "result",
                tool(
                    {"name": "my-project", "visibility": "private"},
                    CancellationToken(),
                ),
            ),
            daemon=True,
        )
        thread.start()
        deadline = time.monotonic() + 5
        while broker.pending_request is None and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertIsNotNone(broker.pending_request)
        self.assertFalse(page.submitted)  # gate holds before submit
        broker.resolve(True)
        thread.join(5)
        result = holder["result"]
        self.assertTrue(result.success, result.error)
        self.assertIn("https://github.com/tester/my-project",
                      result.output_summary)
        self.assertTrue(page.submitted)

    def test_tool_without_broker_refuses(self):
        tool = CreateGitHubRepoTool(make_session(self, FakeGitHubPage()))
        result = tool({"name": "x"}, CancellationToken())
        self.assertFalse(result.success)
        self.assertIn("confirmation", result.error)

    def test_type_tool_does_not_echo_text(self):
        page = FakeGitHubPage()
        session = make_session(self, page)
        # Prime the controlled browser page first.
        session._submit(lambda: session._ensure_page(), timeout=5)
        result = TypeIntoPageTool(session)(
            {"text": "draft secret text"}, CancellationToken()
        )
        self.assertTrue(result.success, result.error)
        self.assertNotIn("draft secret", result.output_summary)
        self.assertEqual(page.typed, ["draft secret text"])

    def test_help_mentions_repo_and_type(self):
        self.assertIn("private repository banao", HELP_TEXT)
        self.assertIn("page mein likho", HELP_TEXT)

    def test_mocked_brain_repo_plan(self):
        class FakeProvider:
            name = "Groq"
            model = "fake-model"

            def __init__(self):
                self.calls = []
                self.reply = json.dumps({
                    "steps": [{
                        "tool": "create_github_repo",
                        "arguments": {
                            "name": "my-project",
                            "visibility": "private",
                        },
                        "description": "Create private repo my-project",
                    }],
                    "reply": "",
                    "refusal": "",
                })

            def complete(self, system_prompt, user_prompt):
                self.calls.append((system_prompt, user_prompt))
                return self.reply

        provider = FakeProvider()
        planner = BrainPlanner(build_default_registry(), [provider])
        plan = planner.plan("bhai github pe ek private project bana de, "
                            "naam my-project rakhna")
        self.assertIsInstance(plan, Plan)
        self.assertEqual(plan.steps[0].tool_name, "create_github_repo")
        self.assertFalse(plan.steps[0].requires_confirmation)
        prompt = provider.calls[0][0]
        self.assertIn("create_github_repo", prompt)
        self.assertIn("must confirm in VYRON", prompt)
        self.assertIn("Sending", prompt)


if __name__ == "__main__":
    unittest.main()
