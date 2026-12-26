"""Alpha 0.12 tests: active wake, clean voice, follow-up, barge-in."""

from __future__ import annotations

import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from tests.unit.test_wake_word import (
    FakeDetector,
    FakeRecorder,
    FakeSTT,
    FakeTTS,
    FakeTimer,
    wait_until,
)
from vyron.voice.controller import VoiceController, VoiceState
from vyron.voice.tts import (
    WindowsSpeechTTS,
    choose_voice,
    completion_ack,
    detect_language,
    wake_ack,
)
from vyron.voice.wake_word import KEYWORD_LINES


class SpeakingTTS(FakeTTS):
    def __init__(self):
        super().__init__()
        self.is_speaking = False
        self.warmed = 0

    def speak(self, text):
        self.is_speaking = True
        return super().speak(text)

    def stop(self):
        self.is_speaking = False
        super().stop()

    def warm_up(self):
        self.warmed += 1


class ActiveWakeTests(unittest.TestCase):
    def setUp(self):
        FakeTimer.instances = []
        self.now = [1000.0]
        self.transcripts = []
        self.earcons = []

    def make(self, tts=None, detector=None, stt=None, **kwargs):
        controller = VoiceController(
            FakeRecorder(),
            stt or FakeSTT(),
            tts=tts or SpeakingTTS(),
            timer_factory=FakeTimer,
            wake_detector=detector or FakeDetector(),
            clock=lambda: self.now[0],
            ack_sound=lambda: self.earcons.append(1),
            **kwargs,
        )
        controller.on_transcript = self.transcripts.append
        return controller

    def enable(self, controller):
        self.assertTrue(controller.set_wake_enabled(True))
        self.assertTrue(wait_until(
            lambda: controller.state is VoiceState.WAKE_LISTENING))

    def test_sensitive_keyword_thresholds(self):
        for line in KEYWORD_LINES:
            self.assertIn(":2.", line)
        self.assertIn("#0.18", KEYWORD_LINES[0])

    def test_instant_ack_earcon_and_rotation(self):
        tts, detector = SpeakingTTS(), FakeDetector()
        controller = self.make(tts=tts, detector=detector)
        self.enable(controller)
        self.assertEqual(tts.warmed, 1)  # pre-warmed on enable
        detector.fire()
        self.assertEqual(self.earcons, [1])  # immediate sound
        self.assertTrue(controller.wait_announce(5))
        self.assertEqual(tts.spoken, ["Yes, I'm listening."])
        controller.shutdown()

    def test_ack_matches_hinglish_and_rotates(self):
        self.assertEqual(detect_language("calculator kholo"), "hi")
        self.assertEqual(detect_language("open youtube"), "en")
        self.assertEqual(wake_ack("hi", 0), "Haan, sun raha hoon.")
        self.assertEqual(wake_ack("hi", 1), "Boliye.")
        self.assertEqual(completion_ack("hi"), "Ho gaya.")
        self.assertEqual(completion_ack("en"), "Done.")

    def test_barge_in_wake_stops_speech(self):
        tts, detector = SpeakingTTS(), FakeDetector()
        controller = self.make(tts=tts, detector=detector)
        self.enable(controller)
        tts.is_speaking = True
        detector.fire()
        self.assertGreaterEqual(tts.stops, 1)
        self.assertIs(controller.state, VoiceState.RECORDING)
        controller.shutdown()

    def test_stop_word_transcript_not_submitted(self):
        tts = SpeakingTTS()
        controller = self.make(
            tts=tts, stt=FakeSTT(text="ruko"))
        self.assertTrue(controller.toggle())
        self.assertTrue(controller.toggle())
        self.assertTrue(controller.wait_idle(5))
        self.assertEqual(self.transcripts, [])
        self.assertGreaterEqual(tts.stops, 1)

    def test_followup_window_records_without_wake(self):
        tts, detector = SpeakingTTS(), FakeDetector()
        controller = self.make(tts=tts, detector=detector)
        self.enable(controller)
        # Reply spoken, then follow-up listening opens by itself.
        self.assertTrue(controller.announce("Ho gaya.", followup=True))
        tts.is_speaking = False
        self.assertTrue(wait_until(
            lambda: controller.state is VoiceState.RECORDING))
        self.assertTrue(controller.stop_recording())
        self.assertTrue(controller.wait_idle(5))
        self.assertEqual(self.transcripts, ["calculator kholo"])
        self.assertEqual(controller.last_language, "hi")
        controller.shutdown()

    def test_followup_requires_wake_enabled(self):
        controller = self.make()
        self.assertFalse(controller.begin_followup())


class VoiceChoiceTests(unittest.TestCase):
    def test_prefers_indian_and_natural_voices(self):
        voices = [
            ("Microsoft David Desktop", "en-US"),
            ("Microsoft Heera Desktop", "en-IN"),
            ("Microsoft Zira Desktop", "en-US"),
        ]
        self.assertEqual(
            choose_voice(voices), "Microsoft Heera Desktop")
        voices.append(("Microsoft Kalpana Desktop", "hi-IN"))
        self.assertEqual(
            choose_voice(voices), "Microsoft Kalpana Desktop")
        self.assertIsNone(choose_voice([]))

    def test_speak_passes_voice_via_env_not_argv(self):
        calls = []

        class Proc:
            class stdin:
                @staticmethod
                def write(data):
                    pass

                @staticmethod
                def close():
                    pass

            def poll(self):
                return None

            def terminate(self):
                pass

        def popen(argv, **kwargs):
            calls.append((argv, kwargs))
            return Proc()

        tts = WindowsSpeechTTS(popen_factory=popen, platform="win32")
        tts.voice_name = "Microsoft Heera Desktop"
        self.assertTrue(tts.speak("Ho gaya."))
        argv, kwargs = calls[0]
        self.assertNotIn("Heera", " ".join(argv))
        self.assertEqual(
            kwargs["env"]["VYRON_TTS_VOICE"],
            "Microsoft Heera Desktop")
        tts.stop()


if __name__ == "__main__":
    unittest.main()


class Regression0121Tests(ActiveWakeTests):
    """0.12.1: follow-up/announce must never swallow commands."""

    def test_no_bare_vyron_keyword(self):
        for line in KEYWORD_LINES:
            self.assertIn("HE Y", line)  # "hey" always required

    def test_wake_ack_not_queued_behind_followup_wait(self):
        tts, detector = SpeakingTTS(), FakeDetector()
        controller = self.make(tts=tts, detector=detector)
        self.enable(controller)
        # Long reply with follow-up: speech still in progress.
        controller.announce("Done.", followup=True)
        self.assertTrue(wait_until(lambda: tts.spoken == ["Done."]))
        # Wake ack must speak immediately, not after the reply.
        detector.fire()
        self.assertTrue(wait_until(lambda: len(tts.spoken) >= 2))
        tts.is_speaking = False
        controller.shutdown()

    def test_speak_from_wake_listening_stops_detector_first(self):
        detector = FakeDetector()
        controller = self.make(detector=detector)
        self.enable(controller)
        self.assertTrue(controller.toggle())  # Speak while wake on
        self.assertIs(controller.state, VoiceState.RECORDING)
        self.assertFalse(detector.is_running)
        self.assertTrue(controller.stop_recording())
        self.assertTrue(controller.wait_idle(5))
        self.assertEqual(self.transcripts, ["calculator kholo"])
        controller.shutdown()
