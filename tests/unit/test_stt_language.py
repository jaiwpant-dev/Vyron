"""Alpha 0.16.1: STT language pinning + garbled-context quarantine.

Regression: Hinglish voice was mis-detected as Turkish gibberish
("Abi arif mi davata kompleks..."), the brain asked to clarify, and
the polluted history then broke later *typed* messages too.
Mocked only - no network, no microphone.
"""

from __future__ import annotations

import json
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from vyron.brain.planner import BrainPlanner
from vyron.core.language_guard import looks_foreign
from vyron.core.planner import Refusal
from vyron.tools.builtin import build_default_registry
from vyron.voice.recorder import pcm_to_wav
from vyron.voice.stt import (
    GroqWhisperSTT,
    SttError,
    looks_garbled,
    normalize_transcript,
    whisper_language,
)

WAV = pcm_to_wav(b"\x00\x00" * 16000)
TURKISH = "Abi arif mi davata kompleks ver denemeyi hakkını deniyor"


def transport_returning(*responses):
    """Transport returning queued verbose_json bodies; records payloads."""
    queue = list(responses)
    seen = []

    def transport(url, headers, payload, timeout):
        seen.append(payload)
        return json.dumps(queue.pop(0)).encode()

    return transport, seen


class FakeProvider:
    def __init__(self, name="Groq", replies=()):
        self.name = name
        self.model = "fake"
        self.replies = list(replies)
        self.calls = []

    def complete(self, system, user, **kwargs):
        self.calls.append((system, user, kwargs))
        return self.replies.pop(0)


class SttLanguageTests(unittest.TestCase):
    def test_auto_and_hindi_pin_hi_english_pins_en(self):
        self.assertEqual(whisper_language("auto"), "hi")
        self.assertEqual(whisper_language("hi"), "hi")
        self.assertEqual(whisper_language("en"), "en")
        transport, seen = transport_returning(
            {"text": "calculator kholo", "language": "hindi"}
        )
        stt = GroqWhisperSTT("test-key", transport=transport)
        self.assertEqual(stt.transcribe(WAV), "calculator kholo")
        payload = seen[0]
        self.assertIn(b'name="language"', payload)
        self.assertIn(b"\r\n\r\nhi\r\n", payload)
        self.assertIn(b"verbose_json", payload)
        self.assertIn(b'name="temperature"', payload)

    def test_english_setting_sends_en(self):
        transport, seen = transport_returning(
            {"text": "open calculator", "language": "english"}
        )
        stt = GroqWhisperSTT("test-key", transport=transport)
        stt.set_preferred_language("en")
        self.assertEqual(stt.transcribe(WAV), "open calculator")
        self.assertIn(b"\r\n\r\nen\r\n", seen[0])

    def test_foreign_result_retries_once_with_hindi(self):
        transport, seen = transport_returning(
            {"text": TURKISH, "language": "turkish"},
            {"text": "bhai recursion samjhao", "language": "hindi"},
        )
        stt = GroqWhisperSTT("test-key", transport=transport)
        stt.set_preferred_language("en")
        self.assertEqual(stt.transcribe(WAV), "bhai recursion samjhao")
        self.assertEqual(len(seen), 2)
        self.assertIn(b"\r\n\r\nhi\r\n", seen[1])

    def test_still_foreign_asks_repeat_never_returns_gibberish(self):
        transport, _seen = transport_returning(
            {"text": TURKISH, "language": "turkish"}
        )
        stt = GroqWhisperSTT("test-key", transport=transport)
        with self.assertRaises(SttError) as ctx:
            stt.transcribe(WAV)
        self.assertEqual(ctx.exception.kind, "garbled")
        self.assertIn("not clear", ctx.exception.user_message)
        self.assertIn(TURKISH, ctx.exception.user_message)

    def test_devanagari_normalized_to_roman_commands(self):
        self.assertEqual(
            normalize_transcript("कैलकुलेटर खोलो"), "calculator kholo"
        )
        self.assertEqual(normalize_transcript("  status   batao "),
                         "status batao")

    def test_guard_flags_turkish_not_hinglish(self):
        self.assertTrue(looks_foreign(TURKISH))
        self.assertTrue(looks_garbled(TURKISH))
        self.assertFalse(looks_foreign("bhai kaise ho, recursion samjhao"))
        self.assertFalse(looks_foreign("open calculator please"))


class TypedPathRegressionTests(unittest.TestCase):
    def setUp(self):
        self.registry = build_default_registry()

    def test_polluted_history_quarantined_for_typed_message(self):
        persisted = [
            ("user", TURKISH),
            ("vyron", "What do you mean by that?"),
            ("user", "bhai DSA practice kar raha hoon"),
            ("vyron", "Badhiya bhai!"),
        ]
        provider = FakeProvider(
            replies=["Haan bhai, recursion se shuru karte hain."]
        )
        planner = BrainPlanner(
            self.registry, [provider],
            context_provider=lambda: persisted,
        )
        result = planner.plan("recursion samjhao bhai")
        self.assertEqual(
            result.steps[0].arguments["text"],
            "Haan bhai, recursion se shuru karte hain.",
        )
        prompt = provider.calls[0][1]
        self.assertNotIn("davata", prompt)
        self.assertNotIn("What do you mean", prompt)
        self.assertIn("DSA practice", prompt)
        self.assertIn("ONLY in", provider.calls[0][0])

    def test_typed_foreign_request_asks_repeat_without_provider(self):
        provider = FakeProvider(replies=["should not be called"])
        planner = BrainPlanner(self.registry, [provider])
        result = planner.plan(TURKISH)
        self.assertIsInstance(result, Refusal)
        self.assertIn("samajh nahi aaya", result.reason)
        self.assertEqual(provider.calls, [])

    def test_foreign_reply_falls_back_to_next_provider(self):
        groq = FakeProvider("Groq", replies=[TURKISH])
        nvidia = FakeProvider(
            "NVIDIA", replies=["Main badhiya hoon bhai, tu bata?"]
        )
        planner = BrainPlanner(self.registry, [groq, nvidia])
        result = planner.plan("bhai kuch baat karte hain")
        self.assertIn("badhiya", result.steps[0].arguments["text"])
        self.assertEqual(len(groq.calls), 1)
        self.assertEqual(len(nvidia.calls), 1)

    def test_new_chat_clean_no_context(self):
        provider = FakeProvider(replies=["Haan bhai, bol kya kaam hai?"])
        planner = BrainPlanner(
            self.registry, [provider], context_provider=lambda: []
        )
        result = planner.plan("bhai kuch baat karte hain")
        self.assertIn("bol kya kaam", result.steps[0].arguments["text"])
        self.assertNotIn("davata", provider.calls[0][1])


if __name__ == "__main__":
    unittest.main()
