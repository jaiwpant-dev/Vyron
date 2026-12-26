"""Alpha 0.13.1 neural TTS tests (synthesis/playback mocked)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from vyron.voice.neural_tts import (
    VOICE_ENGLISH, VOICE_HINDI, NeuralTTS, transliterate_hinglish,
    voice_for_text,
)


class FakeFallback:
    def __init__(self):
        self.spoken = []
        self.is_speaking = False
    def speak(self, text):
        self.spoken.append(text)
        return True
    def stop(self):
        pass


class FakeProcess:
    def poll(self):
        return None
    def terminate(self):
        pass


class NeuralTtsTests(unittest.TestCase):
    def test_hinglish_uses_hindi_voice_and_devanagari(self):
        voice, spoken = voice_for_text("Haan bhai, main badhiya hoon.")
        self.assertEqual(voice, VOICE_HINDI)
        self.assertIn("हाँ", spoken)
        self.assertIn("भाई", spoken)
        self.assertNotIn("bhai", spoken)

    def test_english_uses_indian_english_voice(self):
        voice, spoken = voice_for_text("All good here, thanks.")
        self.assertEqual(voice, VOICE_ENGLISH)
        self.assertEqual(spoken, "All good here, thanks.")

    def test_transliteration_keeps_english_words(self):
        spoken = transliterate_hinglish("bhai calculator kholo")
        self.assertIn("भाई", spoken)
        self.assertIn("calculator", spoken)
        self.assertIn("खोलो", spoken)

    def test_speak_synthesises_plays_and_caches(self):
        calls = []
        def synth(text, voice, path):
            calls.append((text, voice))
            Path(path).write_bytes(b"mp3")
        played = []
        with tempfile.TemporaryDirectory() as tmp:
            tts = NeuralTTS(
                cache_dir=Path(tmp), fallback=FakeFallback(),
                synth=synth,
                player=lambda p: played.append(p) or FakeProcess(),
                platform="win32",
            )
            self.assertTrue(tts.speak("Haan bhai, ho gaya."))
            self.assertTrue(tts.speak("Haan bhai, ho gaya."))
            # Second time served from cache: one synthesis only.
            self.assertEqual(len(calls), 1)
            self.assertEqual(len(played), 2)
            self.assertEqual(tts.last_voice, VOICE_HINDI)

    def test_failure_falls_back_to_sapi_original_text(self):
        fallback = FakeFallback()
        def synth(text, voice, path):
            raise OSError("offline")
        with tempfile.TemporaryDirectory() as tmp:
            tts = NeuralTTS(
                cache_dir=Path(tmp), fallback=fallback, synth=synth,
                player=lambda p: FakeProcess(), platform="win32",
            )
            self.assertTrue(tts.speak("Haan bhai, ho gaya."))
            self.assertEqual(fallback.spoken, ["Haan bhai, ho gaya."])


if __name__ == "__main__":
    unittest.main()
