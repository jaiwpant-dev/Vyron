"""Alpha 0.11 tests: local wake word, anti-stuck voice, short replies.

All fakes: no microphone, no network, no model download. The real
sherpa-onnx spotter was verified separately against the pinned
model (loads, no false trigger on unrelated speech or silence);
accuracy with a real voice can only be confirmed on the laptop.
"""

from __future__ import annotations

import hashlib
import io
import os
import tarfile
import tempfile
import threading
import time
import unittest
import unittest.mock
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from vyron.voice import wake_word
from vyron.voice.controller import VoiceController, VoiceState
from vyron.voice.recorder import pcm_to_wav
from vyron.voice.tts import WindowsSpeechTTS, spoken_summary
from vyron.voice.wake_word import (
    KEYWORD_LINES,
    SherpaWakeWordDetector,
    WakeWordError,
    ensure_model,
    model_dir_for,
    pcm16_to_floats,
)

WAV = pcm_to_wav(b"\x00\x00" * 16000)


class FakeTimer:
    instances = []

    def __init__(self, interval, function):
        self.interval = interval
        self.function = function
        self.daemon = False
        self.cancelled = False
        FakeTimer.instances.append(self)

    def start(self):
        pass

    def cancel(self):
        self.cancelled = True

    def fire(self):
        if not self.cancelled:
            self.function()


class FakeRecorder:
    def __init__(self, wav=WAV, rms=None):
        self.wav = wav
        self.rms = rms  # None: no level reporting (manual stop)
        self.started = 0
        self.stopped = 0
        self.is_recording = False

    def start(self):
        self.started += 1
        self.is_recording = True

    def stop(self):
        self.stopped += 1
        self.is_recording = False
        return self.wav


class LevelRecorder(FakeRecorder):
    """Recorder whose RMS level follows a script of values."""

    def __init__(self, levels, wav=WAV):
        super().__init__(wav)
        self.levels = list(levels)
        self.calls = 0

    def recent_rms(self, seconds=0.3):
        self.calls += 1
        if self.levels:
            return self.levels.pop(0)
        return 0.0


class FakeSTT:
    def __init__(self, text="calculator kholo", key=True, block=None):
        self.text = text
        self.key = key
        self.block = block
        self.received = []

    def available(self):
        return self.key

    def transcribe(self, audio_wav):
        self.received.append(audio_wav)
        if self.block is not None:
            self.block.wait(10)
        return self.text


class FakeTTS:
    def __init__(self):
        self.spoken = []
        self.stops = 0

    def speak(self, text):
        self.spoken.append(text)
        return True

    def stop(self):
        self.stops += 1


class FakeDetector:
    def __init__(self, fail=False):
        self.fail = fail
        self.starts = 0
        self.stops = 0
        self.is_running = False
        self.on_detected = None

    def start(self, on_detected):
        if self.fail:
            raise WakeWordError("Wake-word listening could not start.")
        self.starts += 1
        self.is_running = True
        self.on_detected = on_detected

    def stop(self):
        self.stops += 1
        self.is_running = False

    def fire(self):
        assert self.on_detected is not None
        self.on_detected()


def wait_until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


class WakeControllerTests(unittest.TestCase):
    def setUp(self):
        FakeTimer.instances = []
        self.states = []
        self.transcripts = []
        self.errors = []
        self.notices = []
        self.wake_changes = []
        self.now = [1000.0]

    def make(self, recorder=None, stt=None, tts=None, detector=None,
             **kwargs):
        controller = VoiceController(
            recorder or FakeRecorder(),
            stt or FakeSTT(),
            tts=tts if tts is not None else FakeTTS(),
            timer_factory=FakeTimer,
            wake_detector=detector if detector is not None
            else FakeDetector(),
            clock=lambda: self.now[0],
            **kwargs,
        )
        controller.on_state_change = self.states.append
        controller.on_transcript = self.transcripts.append
        controller.on_error = self.errors.append
        controller.on_notice = self.notices.append
        controller.on_wake_change = (
            lambda enabled, msg: self.wake_changes.append((enabled, msg))
        )
        return controller

    def enable(self, controller):
        self.assertTrue(controller.set_wake_enabled(True))
        self.assertTrue(
            wait_until(
                lambda: controller.state is VoiceState.WAKE_LISTENING
            )
        )

    def test_wake_flow_detection_record_command_resume(self):
        recorder, detector, tts = FakeRecorder(), FakeDetector(), FakeTTS()
        controller = self.make(recorder, tts=tts, detector=detector)
        # Off by default: microphone closed, detector never started.
        self.assertFalse(controller.wake_enabled)
        self.assertEqual(detector.starts, 0)
        listening, text = controller.wake_status()
        self.assertFalse(listening)
        self.assertIn("microphone closed", text)

        self.enable(controller)
        listening, text = controller.wake_status()
        self.assertTrue(listening)
        self.assertIn("hey VYRON", text)
        self.assertIn("never leaves", text)

        detector.fire()  # "hey VYRON" heard locally
        self.assertIs(controller.state, VoiceState.RECORDING)
        self.assertFalse(detector.is_running)  # mic handed over
        self.assertTrue(controller.wait_announce(5))
        self.assertEqual(tts.spoken, ["Yes, I'm listening."])
        self.assertEqual(recorder.started, 0)  # brief "Yes?" pause

        # 0.12.1: recording starts after the ack finishes speaking
        # (never records VYRON's own ack into the command).
        self.assertTrue(wait_until(lambda: recorder.started == 1))
        self.assertTrue(controller.stop_recording())
        self.assertTrue(controller.wait_idle(5))
        self.assertEqual(self.transcripts, ["calculator kholo"])
        # Back to wake listening automatically.
        self.assertTrue(
            wait_until(
                lambda: controller.state is VoiceState.WAKE_LISTENING
            )
        )
        self.assertEqual(detector.starts, 2)
        self.assertEqual(self.errors, [])

    def test_cooldown_ignores_double_detection(self):
        detector = FakeDetector()
        controller = self.make(detector=detector)
        self.enable(controller)
        detector.fire()
        FakeTimer.instances[-1].fire()
        controller.stop_recording()
        controller.wait_idle(5)
        self.assertTrue(
            wait_until(
                lambda: controller.state is VoiceState.WAKE_LISTENING
            )
        )
        # Same instant: inside the 3s cooldown, ignored.
        detector.fire()
        self.assertIs(controller.state, VoiceState.WAKE_LISTENING)
        # After the cooldown it works again.
        self.now[0] += 4.0
        detector.fire()
        self.assertIs(controller.state, VoiceState.RECORDING)
        controller.shutdown()

    def test_toggle_off_stops_mic_and_pending_recording(self):
        recorder, detector = FakeRecorder(), FakeDetector()
        controller = self.make(recorder, detector=detector)
        self.enable(controller)
        self.assertTrue(controller.set_wake_enabled(False))
        self.assertFalse(detector.is_running)
        self.assertIs(controller.state, VoiceState.IDLE)
        # Detection after toggle-off does nothing.
        detector.fire()
        self.assertIs(controller.state, VoiceState.IDLE)
        self.assertEqual(recorder.started, 0)

        # Toggle off during the "Yes?" pause cancels the recording.
        self.enable(controller)
        self.now[0] += 10.0
        detector.fire()
        self.assertIs(controller.state, VoiceState.RECORDING)
        controller.set_wake_enabled(False)
        self.assertIs(controller.state, VoiceState.IDLE)
        FakeTimer.instances[-1].fire()  # cancelled: no recording
        self.assertEqual(recorder.started, 0)

    def test_wake_enable_without_groq_key_refused(self):
        detector = FakeDetector()
        controller = self.make(stt=FakeSTT(key=False), detector=detector)
        self.assertFalse(controller.set_wake_enabled(True))
        self.assertFalse(controller.wake_enabled)
        self.assertEqual(detector.starts, 0)
        self.assertIn("Groq API key", self.errors[-1])

    def test_detector_failure_is_honest_and_recovers(self):
        detector = FakeDetector(fail=True)
        controller = self.make(detector=detector)
        self.assertTrue(controller.set_wake_enabled(True))
        self.assertTrue(wait_until(lambda: bool(self.errors)))
        self.assertFalse(controller.wake_enabled)
        self.assertIs(controller.state, VoiceState.IDLE)
        # Push-to-talk still works after a wake failure.
        self.assertTrue(controller.toggle())
        self.assertTrue(controller.toggle())
        self.assertTrue(controller.wait_idle(5))
        self.assertEqual(self.transcripts, ["calculator kholo"])

    def test_transcription_watchdog_recovers_and_discards_late(self):
        block = threading.Event()
        stt = FakeSTT(block=block)
        controller = self.make(stt=stt)
        controller.toggle()
        controller.toggle()  # transcribing; STT hangs
        self.assertIs(controller.state, VoiceState.TRANSCRIBING)
        watchdog = FakeTimer.instances[-1]
        self.assertEqual(watchdog.interval, 22.0)
        watchdog.fire()  # hard timeout: back to Ready, honest message
        self.assertIs(controller.state, VoiceState.IDLE)
        self.assertIn("took too long", self.errors[-1])
        self.assertIn("Ready", self.errors[-1])
        block.set()  # late result must be discarded, not executed
        controller.wait_idle(5)
        time.sleep(0.1)
        self.assertEqual(self.transcripts, [])
        # And voice works again afterwards.
        stt.block = None
        controller.toggle()
        controller.toggle()
        self.assertTrue(controller.wait_idle(5))
        self.assertEqual(self.transcripts, ["calculator kholo"])

    def test_silence_after_speech_stops_recording_by_itself(self):
        # Loud for a few polls, then quiet: no button press needed.
        recorder = LevelRecorder([0.2] * 3 + [0.0] * 50)
        controller = VoiceController(
            recorder, FakeSTT("status"), tts=FakeTTS(),
            silence_seconds=0.3,
        )
        controller.on_transcript = self.transcripts.append
        controller.on_error = self.errors.append
        self.assertTrue(controller.toggle())
        self.assertTrue(wait_until(lambda: bool(self.transcripts), 5))
        self.assertEqual(self.transcripts, ["status"])
        self.assertIs(controller.state, VoiceState.IDLE)
        controller.shutdown()

    def test_wake_no_speech_times_out_back_to_listening(self):
        recorder = LevelRecorder([0.0] * 200)
        detector = FakeDetector()
        controller = VoiceController(
            recorder, FakeSTT(), tts=FakeTTS(),
            wake_detector=detector, wake_no_speech_seconds=1.0,
            wake_reply_delay=0.0,
        )
        controller.on_transcript = self.transcripts.append
        controller.on_notice = self.notices.append
        controller.on_error = self.errors.append
        self.assertTrue(controller.set_wake_enabled(True))
        self.assertTrue(
            wait_until(
                lambda: controller.state is VoiceState.WAKE_LISTENING
            )
        )
        detector.fire()
        # No command follows: recording cancels itself, nothing is
        # transcribed, and wake listening resumes.
        self.assertTrue(wait_until(lambda: bool(self.notices), 6))
        self.assertIn("no command followed", self.notices[-1])
        self.assertEqual(self.transcripts, [])
        self.assertTrue(
            wait_until(
                lambda: controller.state is VoiceState.WAKE_LISTENING
            )
        )
        controller.shutdown()


class DetectorTests(unittest.TestCase):
    def test_pcm_conversion_and_keyword_lines(self):
        self.assertEqual(pcm16_to_floats(b"\x00\x00\xff\x7f"), [0.0, 32767 / 32768])
        self.assertTrue(any("@HEY_VYRON" in line for line in KEYWORD_LINES))
        self.assertTrue(any("@HEY_VYRON" in line for line in KEYWORD_LINES))

    def test_process_pcm_with_fake_spotter(self):
        class FakeStream:
            def __init__(self):
                self.chunks = []

            def accept_waveform(self, rate, samples):
                self.chunks.append((rate, samples))

        class FakeSpotter:
            def __init__(self):
                self.stream = FakeStream()
                self.ready = [True, False]
                self.reset = 0

            def create_stream(self):
                return self.stream

            def is_ready(self, stream):
                return self.ready.pop(0) if self.ready else False

            def decode_stream(self, stream):
                pass

            def get_result(self, stream):
                return "HEY_VYRON"

            def reset_stream(self, stream):
                self.reset += 1

        spotter = FakeSpotter()

        class FakeMic:
            def start(self):
                pass

            def stop(self):
                pass

            def close(self):
                pass

        with tempfile.TemporaryDirectory() as tmp:
            directory = model_dir_for(Path(tmp))
            directory.mkdir(parents=True)
            for name in wake_word._MODEL_FILES:
                (directory / name).write_bytes(b"x")
            detector = SherpaWakeWordDetector(
                Path(tmp),
                spotter_factory=lambda d: spotter,
                stream_factory=lambda cb: FakeMic(),
            )
            hits = []
            detector.start(lambda: hits.append(True))
            self.assertTrue(detector.is_running)
            self.assertEqual(
                detector.process_pcm(b"\x00\x00" * 1600), "HEY_VYRON"
            )
            self.assertEqual(spotter.reset, 1)
            detector.stop()
            self.assertFalse(detector.is_running)

    def test_ensure_model_hash_check_and_safe_extract(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            # Wrong hash: rejected, nothing written.
            with self.assertRaises(WakeWordError):
                ensure_model(data_dir, downloader=lambda url: b"junk")
            self.assertFalse(model_dir_for(data_dir).exists())

            # Valid archive (hash pinned to the fixture): only the
            # needed files are extracted, under fixed names.
            buffer = io.BytesIO()
            with tarfile.open(fileobj=buffer, mode="w:bz2") as tar:
                for name in wake_word._MODEL_FILES + ("evil.sh",):
                    payload = b"model-bytes"
                    info = tarfile.TarInfo(f"{wake_word.MODEL_NAME}/{name}")
                    info.size = len(payload)
                    tar.addfile(info, io.BytesIO(payload))
            archive = buffer.getvalue()
            original = wake_word.MODEL_SHA256
            wake_word.MODEL_SHA256 = hashlib.sha256(archive).hexdigest()
            try:
                directory = ensure_model(
                    data_dir, downloader=lambda url: archive
                )
            finally:
                wake_word.MODEL_SHA256 = original
            for name in wake_word._MODEL_FILES:
                self.assertTrue((directory / name).is_file())
            self.assertFalse((directory / "evil.sh").exists())
            keywords = (directory / "keywords.txt").read_text(
                encoding="utf-8"
            )
            self.assertIn("@HEY_VYRON", keywords)
            # Second call: already present, no download.
            ensure_model(
                data_dir,
                downloader=lambda url: (_ for _ in ()).throw(
                    AssertionError("downloaded again")
                ),
            )


class ShortReplyTests(unittest.TestCase):
    def test_spoken_summary_at_most_two_sentences(self):
        text = spoken_summary(
            "Done — checked",
            "Started Calculator. It is on your screen now. "
            "Anything else?",
        )
        self.assertEqual(text, "Done — checked. Started Calculator.")
        long_body = "I can currently: " + "many things, " * 60
        self.assertEqual(
            spoken_summary("Done", long_body),
            "Done. Details are on screen.",
        )
        self.assertLessEqual(
            len(spoken_summary("Done", "word " * 100)), 151
        )

    def test_tts_hard_caps_text_and_time(self):
        FakeTimer.instances = []

        class CaptureStdin:
            def __init__(self):
                self.data = b""

            def write(self, chunk):
                self.data += chunk

            def close(self):
                pass

        class FakeProcess:
            def __init__(self):
                self.stdin = CaptureStdin()
                self.terminated = False
                self._poll = None

            def poll(self):
                return self._poll

            def terminate(self):
                self.terminated = True
                self._poll = -15

        process = FakeProcess()
        tts = WindowsSpeechTTS(
            popen_factory=lambda argv, **kw: process,
            platform="win32",
            timer_factory=FakeTimer,
        )
        self.assertTrue(tts.speak("hello " * 100))
        self.assertLessEqual(len(process.stdin.data.decode()), 150)
        self.assertEqual(FakeTimer.instances[-1].interval, 25.0)
        FakeTimer.instances[-1].fire()  # watchdog kills stuck speech
        self.assertTrue(process.terminated)


class ChatReplyTests(unittest.TestCase):
    def test_greetings_route_to_short_replies(self):
        from vyron.core.router import route

        for text in ("hey vyron", "hello", "namaste vyron", "suno"):
            result = route(text)
            self.assertTrue(result.matched, text)
            self.assertEqual(result.intent, "chat_reply")
            self.assertTrue(result.arguments["text"].strip())
        result = route("kaise ho")
        self.assertEqual(result.intent, "chat_reply")
        self.assertIn("bhai", result.arguments["text"])
        self.assertEqual(route("thank you").intent, "chat_reply")
        self.assertEqual(route("tum kaun ho").intent, "chat_reply")
        # Commands still win over chat.
        self.assertEqual(
            route("hey vyron calculator kholo").intent, "open_app"
        )
        # Alpha 0.13.1: greeting, never status (was spoken "alpha").
        self.assertEqual(route("kya haal hai").intent, "chat_reply")

    def test_chat_end_to_end_spoken_naturally(self):
        from vyron.app.view_models import response_body
        from vyron.core.engine import VyronEngine
        from vyron.tools.builtin import build_default_registry

        engine = VyronEngine(build_default_registry())
        try:
            task = engine.submit("kaise ho")
            engine.wait_for_task(task.id, 5)
            self.assertEqual(task.interpreted_intent, "chat_reply")
            spoken = spoken_summary("", response_body(task))
            self.assertTrue(spoken.strip())
        finally:
            engine.shutdown()

    def test_wake_setting_off_by_default_env_opt_in(self):
        from vyron.config.settings import Settings

        self.assertFalse(Settings().wake_word_enabled)
        with unittest.mock.patch.dict(
            os.environ, {"VYRON_WAKE_WORD": "1"}
        ):
            self.assertTrue(
                Settings.from_env(load_env_file=False).wake_word_enabled
            )


try:
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover
    QApplication = None  # type: ignore[assignment]


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class WakeUiSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from vyron.app.main_window import MainWindow
        from vyron.app.theme import THEME
        from vyron.core.engine import VyronEngine
        from vyron.tools.builtin import build_default_registry

        self.app.setStyleSheet(THEME.stylesheet())
        self.recorder = FakeRecorder()
        self.tts = FakeTTS()
        self.detector = FakeDetector()
        self.controller = VoiceController(
            self.recorder, FakeSTT("status"), tts=self.tts,
            wake_detector=self.detector, wake_reply_delay=0.05,
        )
        self.engine = VyronEngine(build_default_registry())
        self.window = MainWindow(
            self.engine, voice_controller=self.controller
        )
        self.window.show()

    def tearDown(self):
        self.window.close()
        self.engine.shutdown()
        self.app.processEvents()

    def pump_until(self, predicate, timeout=8):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return True
            time.sleep(0.01)
        return predicate()

    def test_wake_toggle_indicator_and_flow(self):
        window = self.window
        # Default OFF, clearly labelled, microphone closed.
        self.assertEqual(window.wake_button.text(), "Wake word: Off")
        self.assertIn("microphone closed", window.wake_status_label.text())

        window.wake_button.click()
        self.assertTrue(
            self.pump_until(
                lambda: window.wake_button.text() == "Wake word: On"
                and window.state_label_text == "Waiting for wake word"
            )
        )
        self.assertEqual(window.orb.display_text, "WAITING FOR WAKE WORD")
        self.assertIn("Listening for 'hey VYRON'",
                      window.wake_status_label.text())
        self.assertIn("never leaves", window.wake_status_label.text())

        self.detector.fire()  # user says "hey VYRON"
        self.assertTrue(
            self.pump_until(
                lambda: window.state_label_text == "Listening…"
            )
        )
        self.assertTrue(
            self.pump_until(lambda: self.recorder.started == 1)
        )
        window.mic_button.click()  # stop -> "status" -> done
        self.assertTrue(
            self.pump_until(
                lambda: window.response.headline_text.startswith("Done")
            )
        )
        self.assertTrue(self.pump_until(lambda: len(self.tts.spoken) >= 2))
        self.assertEqual(self.tts.spoken[0], "Yes, I'm listening.")
        self.assertTrue(self.tts.spoken[-1].startswith("Done"))
        self.assertLessEqual(len(self.tts.spoken[-1]), 151)
        # Alpha 0.12: follow-up window listens briefly after the
        # reply; stopping it returns to wake listening.
        self.assertTrue(
            self.pump_until(
                lambda: self.controller.state
                is VoiceState.RECORDING
            )
        )
        self.controller.stop_recording()
        self.assertTrue(
            self.pump_until(
                lambda: self.controller.state
                is VoiceState.WAKE_LISTENING
            )
        )

        window.wake_button.click()  # off: microphone closed again
        self.assertTrue(
            self.pump_until(
                lambda: window.wake_button.text() == "Wake word: Off"
                and not self.detector.is_running
            )
        )
        self.assertIn("microphone closed", window.wake_status_label.text())


if __name__ == "__main__":
    unittest.main()
