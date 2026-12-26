"""Alpha 0.13.1 spoken-reply regression tests."""

from __future__ import annotations

import json
import unittest

from vyron.brain.planner import BrainPlanner, _system_prompt
from vyron.core.router import route
from vyron.tools.builtin import build_default_registry
from vyron.voice.stt import looks_garbled
from vyron.voice.tts import spoken_chat_reply, spoken_summary


class SpokenReplyTests(unittest.TestCase):
    def test_greeting_is_chat_never_status(self):
        for phrase in ("kya haal hai", "kaisa hai", "kaisa hai tu",
                       "haal batao", "kaise ho", "how are you"):
            result = route(phrase)
            self.assertEqual(result.intent, "chat_reply", phrase)
            self.assertNotIn("alpha", result.arguments["text"].lower())

    def test_explicit_status_still_status(self):
        self.assertEqual(route("status batao").intent, "status")

    def test_spoken_chat_is_reply_only_no_metadata(self):
        spoken = spoken_chat_reply(
            "Done. Main badhiya hoon bhai (0.13.0-alpha). Tu bata?"
        )
        self.assertNotIn("alpha", spoken.lower())
        self.assertNotIn("done", spoken.lower())
        self.assertIn("Main badhiya hoon bhai", spoken)

    def test_spoken_status_never_says_alpha(self):
        spoken = spoken_summary(
            "Ho gaya.", "VYRON 0.13.1-alpha is standby."
        )
        self.assertNotIn("alpha", spoken.lower())
        self.assertNotIn("0.13", spoken)

    def test_prompt_constraints(self):
        registry = build_default_registry()
        prompt = _system_prompt(registry)
        self.assertIn('"kind": "plan" | "chat" | "unsupported"', prompt)
        self.assertIn("NEVER the status tool", prompt)
        self.assertIn("Never ", prompt)
        self.assertIn("mention version, alpha, beta", prompt)
        self.assertIn("EXACT question", prompt)
        self.assertNotIn("general chat/questions", prompt)
        self.assertNotIn("- chat_reply(", prompt)

    def test_model_chat_reply_step_becomes_chat(self):
        class Provider:
            name = "Groq"; model = "fake"
            def complete(self, system, user, **kw):
                return json.dumps({
                    "kind": "plan",
                    "steps": [{"tool": "chat_reply",
                               "arguments": {"text": "Badhiaya bhai, tu bata?"},
                               "description": "Reply"}],
                    "reply": "", "refusal": "",
                })
        planner = BrainPlanner(build_default_registry(), [Provider()])
        result = planner.plan("aur batao kaisa chal raha hai sab")
        self.assertEqual(result.intent, "chat_reply")
        self.assertIn("tu bata", result.steps[0].arguments["text"])

    def test_garbled_detection(self):
        self.assertTrue(looks_garbled("@@ ##"))
        self.assertTrue(looks_garbled("x"))
        self.assertFalse(looks_garbled("kaise ho"))
        self.assertFalse(looks_garbled("status"))
        self.assertFalse(looks_garbled("hi"))


if __name__ == "__main__":
    unittest.main()
