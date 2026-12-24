"""Alpha 0.9 tests: send_message with confirmation.

No real browser: page operations run against a fake chat page, and
confirmation is answered from another thread, exactly like the Qt
panel does. The safety contract under test: nothing is sent before
Confirm, Cancel/timeout/Stop never sends, Confirm sends exactly
once, password/no-focus/existing-draft are refused, and the message
text never reaches events, activity, or SQLite history.
"""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from vyron.brain.planner import BrainPlanner
from vyron.core.cancellation import CancellationToken
from vyron.core.confirmation import ConfirmationBroker, ConfirmationOutcome
from vyron.core.engine import VyronEngine
from vyron.core.models import RiskTier, TaskStatus, VerificationStatus
from vyron.core.planner import Plan
from vyron.core.router import route
from vyron.storage.db import Database
from vyron.storage.repositories import TaskRepository
from vyron.tools.browser_control import (
    BrowserControlError,
    BrowserSession,
    ConfirmationDeclinedError,
    SendMessageTool,
    message_confirmation_summary,
    send_message_on_page,
)
from vyron.tools.builtin import HELP_TEXT, build_default_registry
from vyron.tools.registry import RegistryError


# -- fakes -------------------------------------------------------------------


class FakeKeyboard:
    def __init__(self, page):
        self._page = page

    def type(self, text):
        self._page.typed.append(text)
        self._page.value += text

    def press(self, key):
        self._page.pressed.append(key)
        if key == "Enter":
            self._page.send()


class FakeLocator:
    def __init__(self, page, selector):
        self._page = page
        self._selector = selector

    @property
    def first(self):
        return self

    def count(self):
        return 1 if self._selector in self._page.present else 0

    def click(self, timeout=None):
        if self._selector not in self._page.present:
            raise RuntimeError(f"missing {self._selector}")
        self._page.clicks.append(self._selector)
        if self._page.click_fails:
            raise RuntimeError("click intercepted")
        if "send-button" in self._selector:
            self._page.send()


class FakeChatPage:
    """Playwright page stand-in for a chat with a focused message box."""

    def __init__(
        self,
        focused=None,
        value="",
        send_button=True,
        clear_on_send=True,
        click_fails=False,
    ):
        self.focused = focused or {
            "tag": "div", "type": "", "editable": True,
        }
        self.value = value
        self.send_button = send_button
        self.clear_on_send = clear_on_send
        self.click_fails = click_fails
        self.url = "https://web.whatsapp.com/"
        self._title = "WhatsApp"
        self.present = set()
        self.typed = []
        self.pressed = []
        self.clicks = []
        self.sent = 0
        self.keyboard = FakeKeyboard(self)
        self.closed = False

    def evaluate(self, script):
        if "vyron-message-target" in script:
            state = dict(self.focused)
            state["value"] = self.value
            return state
        if "vyron-message-value" in script:
            return self.value
        if "vyron-send-button" in script:
            if self.send_button:
                self.present.add('[data-vyron-send-button="1"]')
                return True
            return False
        if "vyron-focused-element" in script:
            return dict(self.focused)
        return None

    def locator(self, selector):
        return FakeLocator(self, selector)

    def send(self):
        self.sent += 1
        if self.clear_on_send:
            self.value = ""

    def title(self):
        return self._title

    def wait_for_timeout(self, timeout):
        return None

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


def make_session(test, page, prime=True):
    session = BrowserSession(
        profile=Path("/tmp/vyron-test-profile"),
        playwright_factory=lambda: FakePlaywright(page),
    )
    test.addCleanup(session.close)
    if prime:
        session._submit(lambda: session._ensure_page(), timeout=5)
    return session


# -- page operation ------------------------------------------------------------


class SendPageTest(unittest.TestCase):
    def test_draft_then_confirm_sends_exactly_once_via_button(self):
        page = FakeChatPage()
        seen = {}

        def confirm(summary):
            seen["summary"] = summary
            seen["sent_at_confirm"] = page.sent
            seen["draft_at_confirm"] = page.value
            return ConfirmationOutcome.APPROVED

        outcome = send_message_on_page(page, "hello bhai", confirm)
        self.assertEqual(seen["sent_at_confirm"], 0)  # gate holds
        self.assertEqual(seen["draft_at_confirm"], "hello bhai")
        self.assertIn('"hello bhai"', seen["summary"])
        self.assertIn("WhatsApp (web.whatsapp.com)", seen["summary"])
        self.assertEqual(page.sent, 1)
        self.assertEqual(page.pressed, [])  # button preferred
        self.assertEqual(outcome["method"], "Send button")
        self.assertTrue(outcome["verified"])
        self.assertEqual(page.value, "")

    def test_enter_fallback_when_no_send_button(self):
        page = FakeChatPage(send_button=False)
        outcome = send_message_on_page(
            page, "hello", lambda summary: ConfirmationOutcome.APPROVED
        )
        self.assertEqual(page.sent, 1)
        self.assertEqual(page.pressed, ["Enter"])
        self.assertEqual(outcome["method"], "Enter")
        self.assertTrue(outcome["verified"])

    def test_cancel_timeout_stop_never_send_draft_remains(self):
        for outcome in (
            ConfirmationOutcome.CANCELLED,
            ConfirmationOutcome.TIMED_OUT,
            ConfirmationOutcome.STOPPED,
        ):
            page = FakeChatPage()
            with self.assertRaises(ConfirmationDeclinedError) as ctx:
                send_message_on_page(
                    page, "hello bhai", lambda summary, o=outcome: o
                )
            self.assertIn("NOT sent", str(ctx.exception))
            self.assertIn("draft remains unsent", str(ctx.exception))
            self.assertNotIn("hello bhai", str(ctx.exception))
            self.assertEqual(page.sent, 0)
            self.assertEqual(page.pressed, [])
            self.assertEqual(page.clicks, [])
            self.assertEqual(page.value, "hello bhai")  # draft remains

    def test_password_field_refused(self):
        page = FakeChatPage(
            focused={"tag": "input", "type": "password", "editable": False}
        )
        with self.assertRaises(BrowserControlError) as ctx:
            send_message_on_page(
                page, "secret", lambda summary: ConfirmationOutcome.APPROVED
            )
        self.assertIn("password", str(ctx.exception))
        self.assertEqual(page.typed, [])
        self.assertEqual(page.sent, 0)

    def test_no_focused_message_box_refused_with_guidance(self):
        page = FakeChatPage(
            focused={"tag": "body", "type": "", "editable": False}
        )
        with self.assertRaises(BrowserControlError) as ctx:
            send_message_on_page(
                page, "hello", lambda summary: ConfirmationOutcome.APPROVED
            )
        self.assertIn("Click into the message box first", str(ctx.exception))
        self.assertEqual(page.typed, [])
        self.assertEqual(page.sent, 0)

    def test_existing_draft_refused_nothing_typed(self):
        page = FakeChatPage(value="already typed by user")
        with self.assertRaises(BrowserControlError) as ctx:
            send_message_on_page(
                page, "hello", lambda summary: ConfirmationOutcome.APPROVED
            )
        self.assertIn("already contains text", str(ctx.exception))
        self.assertEqual(page.typed, [])
        self.assertEqual(page.value, "already typed by user")
        self.assertEqual(page.sent, 0)

    def test_newline_refused_before_typing(self):
        # A typed newline could act as Enter and send before Confirm.
        page = FakeChatPage()
        with self.assertRaises(BrowserControlError) as ctx:
            send_message_on_page(
                page, "line one\nline two",
                lambda summary: ConfirmationOutcome.APPROVED,
            )
        self.assertIn("single-line", str(ctx.exception))
        self.assertEqual(page.typed, [])
        self.assertEqual(page.sent, 0)

    def test_empty_and_too_long_refused(self):
        page = FakeChatPage()
        for text in ("", "   ", "x" * 501):
            with self.assertRaises(BrowserControlError):
                send_message_on_page(
                    page, text,
                    lambda summary: ConfirmationOutcome.APPROVED,
                )
        self.assertEqual(page.typed, [])
        self.assertEqual(page.sent, 0)

    def test_unverified_when_box_does_not_clear_no_retry(self):
        page = FakeChatPage(clear_on_send=False)
        outcome = send_message_on_page(
            page, "hello", lambda summary: ConfirmationOutcome.APPROVED
        )
        self.assertEqual(page.sent, 1)  # exactly one attempt
        self.assertFalse(outcome["verified"])

    def test_send_click_failure_no_enter_fallback(self):
        page = FakeChatPage(click_fails=True)
        with self.assertRaises(BrowserControlError) as ctx:
            send_message_on_page(
                page, "hello", lambda summary: ConfirmationOutcome.APPROVED
            )
        self.assertIn("could not confirm", str(ctx.exception))
        self.assertIn("not sent twice", str(ctx.exception))
        self.assertEqual(len(page.clicks), 1)
        self.assertEqual(page.pressed, [])  # never falls back to Enter

    def test_summary_shows_exact_text_and_page(self):
        summary = message_confirmation_summary(
            "kal 5 baje milte hain", "WhatsApp", "web.whatsapp.com"
        )
        self.assertIn('"kal 5 baje milte hain"', summary)
        self.assertIn("WhatsApp (web.whatsapp.com)", summary)
        self.assertIn("only be sent if you press Confirm", summary)


# -- tool / registry -------------------------------------------------------------


class SendToolTest(unittest.TestCase):
    def test_spec_is_consequential_during_confirmation(self):
        registry = build_default_registry()
        spec = registry.get_spec("send_message")
        self.assertEqual(spec.risk_tier, RiskTier.CONSEQUENTIAL)
        self.assertTrue(spec.requires_confirmation)
        self.assertEqual(spec.confirmation_mode, "during")
        # Spec summary is generic: no message text can leak through it.
        self.assertNotIn("hello", spec.confirmation_summary({"text": "hello"}))
        for args in ({"text": ""}, {"text": "x" * 501}, {}):
            with self.assertRaises(RegistryError):
                registry.validate_arguments("send_message", args)
        self.assertEqual(
            registry.validate_arguments("send_message", {"text": " hi "}),
            {"text": "hi"},
        )

    def test_tool_without_broker_refuses_nothing_typed(self):
        page = FakeChatPage()
        tool = SendMessageTool(make_session(self, page))
        result = tool({"text": "hello"}, CancellationToken())
        self.assertFalse(result.success)
        self.assertIn("confirmation", result.error)
        self.assertEqual(page.typed, [])
        self.assertEqual(page.sent, 0)

    def test_tool_no_controlled_page_guidance(self):
        page = FakeChatPage()
        session = make_session(self, page, prime=False)
        tool = SendMessageTool(session, ConfirmationBroker())
        result = tool({"text": "hello"}, CancellationToken())
        self.assertFalse(result.success)
        self.assertIn("click into the message box", result.error)
        self.assertEqual(page.sent, 0)

    def test_tool_end_to_end_with_broker(self):
        page = FakeChatPage()
        session = make_session(self, page)
        broker = ConfirmationBroker()
        tool = SendMessageTool(session, broker)
        holder = {}
        thread = threading.Thread(
            target=lambda: holder.setdefault(
                "result",
                tool({"text": "hello bhai"}, CancellationToken()),
            ),
            daemon=True,
        )
        thread.start()
        deadline = time.monotonic() + 5
        while broker.pending_request is None and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertIsNotNone(broker.pending_request)
        self.assertIn('"hello bhai"', broker.pending_request.summary)
        self.assertEqual(page.sent, 0)  # gate holds before send
        self.assertEqual(page.value, "hello bhai")  # draft typed
        broker.resolve(True)
        thread.join(5)
        result = holder["result"]
        self.assertTrue(result.success, result.error)
        self.assertEqual(result.verification, VerificationStatus.VERIFIED)
        self.assertIn("Message sent on web.whatsapp.com",
                      result.output_summary)
        self.assertNotIn("hello bhai", result.output_summary)
        self.assertEqual(page.sent, 1)

    def test_tool_unverified_wording(self):
        page = FakeChatPage(clear_on_send=False)
        session = make_session(self, page)
        broker = ConfirmationBroker()
        tool = SendMessageTool(session, broker)
        holder = {}
        thread = threading.Thread(
            target=lambda: holder.setdefault(
                "result", tool({"text": "hello"}, CancellationToken())
            ),
            daemon=True,
        )
        thread.start()
        deadline = time.monotonic() + 5
        while broker.pending_request is None and time.monotonic() < deadline:
            time.sleep(0.01)
        broker.resolve(True)
        thread.join(5)
        result = holder["result"]
        self.assertTrue(result.success, result.error)
        self.assertEqual(
            result.verification, VerificationStatus.NOT_VERIFIED
        )
        self.assertIn("could not confirm", result.output_summary)
        self.assertIn("not sent twice", result.output_summary)
        self.assertEqual(page.sent, 1)

    def test_help_mentions_send_with_confirmation(self):
        self.assertIn("message bhejo hello bhai", HELP_TEXT)
        self.assertIn("only send after you press Confirm", HELP_TEXT)


# -- router ------------------------------------------------------------------------


class SendRouterTest(unittest.TestCase):
    def test_router_variants(self):
        cases = [
            ("message bhejo hello bhai, kaise ho?", "hello bhai, kaise ho?"),
            ("bhej do kal milte hain", "kal milte hain"),
            ("send message hello there", "hello there"),
            ("send a message hi", "hi"),
            ("vyron, message bhejo namaste", "namaste"),
            ("message send karo hello", "hello"),
        ]
        for text, expected in cases:
            result = route(text)
            self.assertTrue(result.matched, text)
            self.assertEqual(result.tool_name, "send_message", text)
            self.assertEqual(result.arguments, {"text": expected}, text)
            # Description must never carry the message text.
            self.assertNotIn(expected, result.description)

    def test_empty_text_guidance_refusal(self):
        for text in ("message bhejo", "bhej do", "send message"):
            result = route(text)
            self.assertFalse(result.matched, text)
            self.assertIn("need the message text", result.refusal)
            self.assertIn("message bhejo hello bhai", result.refusal)

    def test_too_long_guidance_refusal(self):
        result = route("message bhejo " + "x" * 501)
        self.assertFalse(result.matched)
        self.assertIn("at most 500 characters", result.refusal)

    def test_existing_routes_unchanged(self):
        self.assertEqual(
            route("page mein likho bhej do hello").tool_name,
            "type_into_page",
        )
        self.assertEqual(
            route("page mein likho hello").arguments, {"text": "hello"}
        )
        self.assertEqual(route("python search karo").tool_name, "web_search")
        self.assertEqual(
            route("arijit singh song play karo").tool_name, "play_youtube"
        )
        self.assertEqual(
            route("github par my-project naam ki private repository banao")
            .tool_name,
            "create_github_repo",
        )
        # Not a chat message: stays refused, never send_message.
        result = route("send an email to my boss")
        self.assertFalse(result.matched)
        # Message text containing other command words is sent as text.
        result = route("message bhejo repo banao please")
        self.assertEqual(result.tool_name, "send_message")
        self.assertEqual(result.arguments, {"text": "repo banao please"})


# -- brain ---------------------------------------------------------------------------


class SendBrainTest(unittest.TestCase):
    def test_mocked_brain_send_plan_and_prompt(self):
        class FakeProvider:
            name = "Groq"
            model = "fake-model"

            def __init__(self):
                self.calls = []
                self.reply = json.dumps({
                    "steps": [{
                        "tool": "send_message",
                        "arguments": {"text": "hello bhai"},
                        # Model echoing the text in the description
                        # must be redacted by the planner.
                        "description": "Send 'hello bhai' to the chat",
                    }],
                    "reply": "",
                    "refusal": "",
                })

            def complete(self, system_prompt, user_prompt):
                self.calls.append((system_prompt, user_prompt))
                return self.reply

        provider = FakeProvider()
        planner = BrainPlanner(build_default_registry(), [provider])
        plan = planner.plan("bhai chat mein hello bhai bhej de please")
        self.assertIsInstance(plan, Plan)
        self.assertEqual(plan.steps[0].tool_name, "send_message")
        self.assertEqual(plan.steps[0].arguments, {"text": "hello bhai"})
        # "during" confirmation: runner must not double-gate.
        self.assertFalse(plan.steps[0].requires_confirmation)
        self.assertNotIn("hello bhai", plan.steps[0].description)
        prompt = provider.calls[0][0]
        self.assertIn("send_message", prompt)
        self.assertIn("must confirm in VYRON", prompt)
        self.assertIn("already have the chat open", prompt)
        # Still refused capabilities stay in the prompt.
        self.assertIn("deleting", prompt)
        self.assertIn("changing settings", prompt)
        self.assertIn("logging in", prompt)
        self.assertIn("paying or purchasing", prompt)


# -- redaction end to end --------------------------------------------------------------


class SendRedactionTest(unittest.TestCase):
    def test_text_not_in_events_or_sqlite(self):
        secret = "kal ka secret plan xyzzy"
        page = FakeChatPage()
        session = make_session(self, page)
        broker = ConfirmationBroker()
        registry = build_default_registry(
            browser_session=session, confirmation_broker=broker
        )
        engine = VyronEngine(registry, confirmation_broker=broker)
        self.addCleanup(engine.shutdown)
        events = []
        engine.bus.subscribe(lambda e: events.append(e.message))
        with tempfile.TemporaryDirectory() as tmp:
            repo = TaskRepository(Database(Path(tmp) / "vyron.db"))
            engine.bus.subscribe(repo.save_event)
            task = engine.submit(f"message bhejo {secret}")
            deadline = time.monotonic() + 5
            while broker.pending_request is None \
                    and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertIsNotNone(broker.pending_request)
            # Confirmation panel (UI only) shows the exact text...
            self.assertIn(secret, broker.pending_request.summary)
            self.assertEqual(page.sent, 0)
            broker.resolve(True)
            done = engine.wait_for_task(task.id, timeout=10)
            self.assertEqual(done.status, TaskStatus.COMPLETED)
            self.assertEqual(page.sent, 1)
            self.assertNotIn(secret, done.result_summary)
            # ...but events/activity never contain it.
            self.assertNotIn(secret, "\n".join(events))
            # SQLite: task, steps, and events are all redacted,
            # including the original request.
            repo.save_task(done)
            stored = repo.get_task(done.id)
            self.assertNotIn(secret, stored["original_request"])
            self.assertIn("text not stored", stored["original_request"])
            self.assertNotIn(secret, stored["result_summary"])
            step = stored["plan_steps"][0]
            self.assertNotIn(secret, step["description"])
            self.assertNotIn(secret, step["arguments_json"])
            self.assertNotIn(secret, step["output_summary"])
            rows = repo._db.connection.execute(
                "SELECT message FROM events"
            ).fetchall()
            self.assertNotIn(secret, "\n".join(r[0] for r in rows))

    def test_cancel_end_to_end_never_sends(self):
        page = FakeChatPage()
        session = make_session(self, page)
        broker = ConfirmationBroker()
        registry = build_default_registry(
            browser_session=session, confirmation_broker=broker
        )
        engine = VyronEngine(registry, confirmation_broker=broker)
        self.addCleanup(engine.shutdown)
        task = engine.submit("message bhejo hello bhai")
        deadline = time.monotonic() + 5
        while broker.pending_request is None and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertIsNotNone(broker.pending_request)
        broker.resolve(False)
        done = engine.wait_for_task(task.id, timeout=10)
        self.assertEqual(page.sent, 0)
        self.assertEqual(page.value, "hello bhai")  # draft remains
        self.assertIn("NOT sent", done.result_summary)


if __name__ == "__main__":
    unittest.main()
