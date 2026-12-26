"""Alpha 0.13 conversational layer tests. Providers mocked."""

from __future__ import annotations

import json
import unittest

from vyron.brain.planner import BrainPlanner
from vyron.brain.providers import ProviderError
from vyron.core.engine import VyronEngine
from vyron.core.models import TaskStatus
from vyron.core.planner import Plan, Refusal
from vyron.core.router import route
from vyron.tools.app_launcher import LaunchOutcome
from vyron.tools.builtin import build_default_registry


class FakeAdapter:
    def __init__(self):
        self.launched = []

    def launch(self, app_id):
        self.launched.append(app_id)
        return LaunchOutcome(True, f"Started {app_id}.", pid=123)

    def is_running(self, app_id, pid):
        return True


class FakeProvider:
    """Replies from a queue; records prompts."""

    def __init__(self, name="Groq", replies=(), error=None):
        self.name = name
        self.model = "fake-model"
        self.replies = list(replies)
        self.error = error
        self.calls = []

    def complete(self, system_prompt, user_prompt, **kwargs):
        self.calls.append((system_prompt, user_prompt, kwargs))
        if self.error is not None:
            raise self.error
        return self.replies.pop(0)


def envelope(kind, steps=(), reply="", refusal=""):
    return json.dumps({
        "kind": kind,
        "steps": list(steps),
        "reply": reply,
        "refusal": refusal,
    })


class ConversationTests(unittest.TestCase):
    def setUp(self):
        self.adapter = FakeAdapter()
        self.registry = build_default_registry(app_adapter=self.adapter)

    def make_engine(self, providers):
        planner = BrainPlanner(self.registry, providers)
        engine = VyronEngine(self.registry, planner=planner)
        self.addCleanup(engine.shutdown)
        return engine, planner

    def test_open_chat_uses_brain_and_executes_nothing(self):
        provider = FakeProvider(replies=[envelope(
            "chat",
            reply="Arre wah bhai, DSA toh solid chal raha hai tera. "
                  "Aaj kaunsa topic kiya?",
        )])
        engine, _ = self.make_engine([provider])
        task = engine.wait_for_task(
            engine.submit("bhai aaj DSA mein bahut maza aaya").id)
        self.assertEqual(task.status, TaskStatus.COMPLETED)
        self.assertEqual(task.interpreted_intent, "chat_reply")
        self.assertIn("DSA toh solid", task.result_summary)
        self.assertEqual(self.adapter.launched, [])
        system_prompt = provider.calls[0][0]
        self.assertIn("You are VYRON", system_prompt)
        self.assertIn("Hinglish", system_prompt)

    def test_question_answered_not_refused(self):
        provider = FakeProvider(replies=[envelope(
            "chat",
            reply="Recursion matlab function khud ko chhoti problem "
                  "ke saath bulata hai, base case tak. Example dun?",
        )])
        engine, _ = self.make_engine([provider])
        task = engine.wait_for_task(
            engine.submit("recursion kya hota hai samjha").id)
        self.assertEqual(task.status, TaskStatus.COMPLETED)
        self.assertIn("base case", task.result_summary)

    def test_command_precedence_zero_cloud_for_known(self):
        provider = FakeProvider(replies=[envelope("chat", reply="hi")])
        engine, _ = self.make_engine([provider])
        task = engine.wait_for_task(engine.submit("calculator kholo").id)
        self.assertEqual(task.status, TaskStatus.COMPLETED)
        self.assertEqual(provider.calls, [])
        self.assertEqual(self.adapter.launched, ["calculator"])

    def test_action_plan_still_executes_via_brain(self):
        provider = FakeProvider(replies=[envelope(
            "plan",
            steps=[{"tool": "open_app",
                    "arguments": {"app_id": "notepad"},
                    "description": "Open Notepad"}],
            reply="Notepad khol raha hoon bhai.",
        )])
        engine, _ = self.make_engine([provider])
        task = engine.wait_for_task(
            engine.submit("mujhe kuch notes likhne hain").id)
        self.assertEqual(task.status, TaskStatus.COMPLETED)
        self.assertEqual(self.adapter.launched, ["notepad"])

    def test_unsupported_action_honest_no_fake_done(self):
        provider = FakeProvider(replies=[envelope(
            "unsupported",
            refusal="Bhai, file delete karna abhi mere paas nahi hai. "
                    "Main apps/folders khol sakta hoon, search aur "
                    "message bhej sakta hoon confirmation ke saath.",
        )])
        engine, _ = self.make_engine([provider])
        task = engine.wait_for_task(
            engine.submit("downloads wali file delete kar do").id)
        self.assertEqual(task.status, TaskStatus.FAILED)
        self.assertIn("delete karna abhi", task.result_summary)
        self.assertEqual(self.adapter.launched, [])

    def test_conversation_memory_followup_and_clear(self):
        provider = FakeProvider(replies=[
            envelope("chat", reply="Badminton best hai bhai."),
            envelope("chat", reply="Haan, wahi badminton wala plan."),
        ])
        engine, planner = self.make_engine([provider])
        engine.wait_for_task(
            engine.submit("mera favourite game badminton hai").id)
        engine.wait_for_task(
            engine.submit("yaad hai mera favourite game?").id)
        second_prompt = provider.calls[1][1]
        self.assertIn("badminton hai", second_prompt)
        self.assertIn("Recent conversation", second_prompt)
        self.assertEqual(len(planner.history), 2)
        task = engine.wait_for_task(
            engine.submit("conversation clear karo").id)
        self.assertEqual(task.status, TaskStatus.COMPLETED)
        self.assertEqual(planner.history, [])

    def test_memory_capped_at_eight_turns(self):
        provider = FakeProvider(replies=[
            envelope("chat", reply=f"reply {i}") for i in range(10)
        ])
        planner = BrainPlanner(self.registry, [provider])
        for i in range(10):
            result = planner.plan(f"sawaal number {i} batao")
            self.assertIsInstance(result, Plan)
        self.assertEqual(len(planner.history), 8)
        self.assertIn("number 9", planner.history[-1][0])

    def test_greetings_local_varied_and_offline(self):
        first = route("kaise ho").arguments["text"]
        second = route("kaise ho").arguments["text"]
        self.assertNotEqual(first, second)
        self.assertIn("bhai", first)
        english = route("how are you").arguments["text"]
        self.assertIn("great", english)
        # No provider configured: greeting still works end to end.
        engine, _ = self.make_engine([])
        task = engine.wait_for_task(engine.submit("hello").id)
        self.assertEqual(task.status, TaskStatus.COMPLETED)
        self.assertEqual(task.interpreted_intent, "chat_reply")

    def test_offline_open_chat_honest(self):
        engine, _ = self.make_engine([])
        task = engine.wait_for_task(
            engine.submit("mujhe ek kahani sunao").id)
        self.assertEqual(task.status, TaskStatus.FAILED)
        self.assertIn("brain is not configured", task.result_summary)

    def test_provider_failure_falls_back_then_honest(self):
        failing = FakeProvider(
            "Gemini", error=ProviderError("Gemini", "auth"))
        working = FakeProvider(replies=[envelope(
            "chat", reply="Haan bhai, main yahin hoon.")])
        engine, _ = self.make_engine([failing, working])
        task = engine.wait_for_task(
            engine.submit("bhai kuch baat karte hain").id)
        self.assertEqual(task.status, TaskStatus.COMPLETED)
        self.assertIn("main yahin hoon", task.result_summary)

    def test_bare_reply_envelope_is_chat(self):
        provider = FakeProvider(replies=[json.dumps(
            {"steps": [], "reply": "Haan bhai bolo.", "refusal": ""})])
        planner = BrainPlanner(self.registry, [provider])
        result = planner.plan("kuch naya batao")
        self.assertIsInstance(result, Plan)
        self.assertEqual(result.intent, "chat_reply")


if __name__ == "__main__":
    unittest.main()
