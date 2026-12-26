"""Alpha 0.8 voice tests: Groq Whisper STT, recording state machine,
Windows TTS summary/injection safety, graceful degradation, and an
offscreen UI smoke with a fake recorder (no microphone, no network).
"""

from __future__ import annotations

import io
import json
import os
import time
import unittest
import urllib.error
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from vyron.brain.providers import USER_AGENT
from vyron.voice.controller import VoiceController, VoiceState
from vyron.voice.recorder import RecordingError, pcm_to_wav
from vyron.voice.stt import (
    GROQ_TRANSCRIPTIONS_URL,
    GroqWhisperSTT,
    SttError,
    build_multipart,
)
from vyron.voice.tts import (
    WindowsSpeechTTS,
    build_speech_command,
    spoken_summary,
)

FAKE_KEY = "test-key-not-real"
WAV = pcm_to_wav(b"\x00\x00" * 16000)  # 1s of silence


def http_error(code):
    return urllib.error.HTTPError(
        GROQ_TRANSCRIPTIONS_URL, code, "error", hdrs=None, fp=io.BytesIO(b"{}")
    )


class SttRequestTests(unittest.TestCase):
    def test_multipart_request_shape_and_user_agent(self):
        seen = {}

        def transport(url, headers, payload, timeout):
            seen.update(url=url, headers=headers, payload=payload)
            return json.dumps({"text": "  calculator kholo  "}).encode()

        stt = GroqWhisperSTT(FAKE_KEY, transport=transport)
        self.assertTrue(stt.available())
        self.assertEqual(stt.transcribe(WAV), "calculator kholo")
        self.assertEqual(seen["url"], GROQ_TRANSCRIPTIONS_URL)
        headers = seen["headers"]
        # Cloudflare 1010 guard: the VYRON agent is mandatory.
        self.assertEqual(headers["User-Agent"], USER_AGENT)
        self.assertEqual(headers["Authorization"], f"Bearer {FAKE_KEY}")
        self.assertTrue(
            headers["Content-Type"].startswith(
                "multipart/form-data; boundary=vyron-"
            )
        )
        payload = seen["payload"]
        self.assertIn(b'name="model"', payload)
        self.assertIn(b"whisper-large-v3", payload)
        self.assertIn(b'name="response_format"', payload)
        self.assertIn(b'name="file"; filename="vyron-voice.wav"', payload)
        self.assertIn(b"Content-Type: audio/wav", payload)
        self.assertIn(WAV, payload)
        # Alpha 0.16.1: language pinned (auto -> hi) so Hinglish is
        # never mis-detected as Turkish; verbose_json for detection.
        self.assertIn(b'name="language"', payload)
        self.assertIn(b"verbose_json", payload)
        boundary = headers["Content-Type"].split("boundary=")[1]
        self.assertTrue(payload.endswith(f"--{boundary}--\r\n".encode()))

    def test_build_multipart_exact_shape(self):
        body = build_multipart(
            {"model": "m"}, "file", "a.wav", "audio/wav", b"DATA", "B"
        )
        self.assertEqual(
            body,
            b'--B\r\nContent-Disposition: form-data; name="model"\r\n'
            b"\r\nm\r\n"
            b'--B\r\nContent-Disposition: form-data; name="file"; '
            b'filename="a.wav"\r\nContent-Type: audio/wav\r\n\r\n'
            b"DATA\r\n--B--\r\n",
        )

    def test_missing_key_is_honest_and_never_calls_transport(self):
        def transport(*args):  # pragma: no cover - must not run
            raise AssertionError("transport called without a key")

        stt = GroqWhisperSTT(None, transport=transport)
        self.assertFalse(stt.available())
        with self.assertRaises(SttError) as ctx:
            stt.transcribe(WAV)
        self.assertEqual(ctx.exception.kind, "not_configured")
        self.assertIn("Groq API key", ctx.exception.user_message)
        self.assertIn("Typed commands still work", ctx.exception.user_message)

    def test_error_mapping(self):
        cases = [
            (http_error(401), "auth"),
            (http_error(403), "auth"),
            (http_error(429), "quota"),
            (http_error(500), "http"),
            (TimeoutError(), "timeout"),
            (urllib.error.URLError("down"), "network"),
            (OSError("boom"), "network"),
        ]
        for exc, kind in cases:
            def transport(url, headers, payload, timeout, exc=exc):
                raise exc

            stt = GroqWhisperSTT(FAKE_KEY, transport=transport)
            with self.assertRaises(SttError) as ctx:
                stt.transcribe(WAV)
            self.assertEqual(ctx.exception.kind, kind, exc)
            self.assertNotIn(FAKE_KEY, ctx.exception.user_message)

    def test_bad_and_empty_responses(self):
        for raw, kind in [
            (b"not json", "bad_response"),
            (json.dumps({"nope": 1}).encode(), "bad_response"),
            (json.dumps({"text": "   "}).encode(), "empty"),
            (json.dumps({"text": 42}).encode(), "bad_response"),
        ]:
            stt = GroqWhisperSTT(
                FAKE_KEY, transport=lambda *a, raw=raw: raw
            )
            with self.assertRaises(SttError) as ctx:
                stt.transcribe(WAV)
            self.assertEqual(ctx.exception.kind, kind, raw)


class RecorderTests(unittest.TestCase):
    def test_pcm_to_wav_is_16khz_mono(self):
        with wave.open(io.BytesIO(WAV), "rb") as wav:
            self.assertEqual(wav.getnchannels(), 1)
            self.assertEqual(wav.getsampwidth(), 2)
            self.assertEqual(wav.getframerate(), 16000)
            self.assertEqual(wav.getnframes(), 16000)

    def test_missing_sounddevice_or_mic_degrades_honestly(self):
        # In this environment sounddevice/PortAudio or a microphone
        # is absent; either way start() must raise RecordingError
        # with a helpful message, never crash. (Skipped only if a
        # real microphone actually opens.)
        from vyron.voice.recorder import SoundDeviceRecorder

        recorder = SoundDeviceRecorder()
        try:
            recorder.start()
        except RecordingError as exc:
            self.assertIn("Typed commands still work", str(exc))
            self.assertFalse(recorder.is_recording)
        else:  # pragma: no cover - real microphone present
            recorder.stop()
            self.skipTest("real microphone available")


class FakeRecorder:
    def __init__(self, wav=WAV, fail_start=False):
        self.wav = wav
        self.fail_start = fail_start
        self.started = 0
        self.stopped = 0
        self.is_recording = False

    def start(self):
        if self.fail_start:
            raise RecordingError(
                "I could not open the microphone. Typed commands "
                "still work."
            )
        self.started += 1
        self.is_recording = True

    def stop(self):
        self.stopped += 1
        self.is_recording = False
        return self.wav


class FakeSTT:
    def __init__(self, text="calculator kholo", error=None, key=True):
        self.text = text
        self.error = error
        self.key = key
        self.received = []

    def available(self):
        return self.key

    def transcribe(self, audio_wav):
        self.received.append(audio_wav)
        if self.error:
            raise self.error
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


class ControllerTests(unittest.TestCase):
    def setUp(self):
        FakeTimer.instances = []
        self.states = []
        self.transcripts = []
        self.errors = []

    def make(self, recorder=None, stt=None, tts=None, **kwargs):
        controller = VoiceController(
            recorder or FakeRecorder(),
            stt or FakeSTT(),
            tts=tts,
            timer_factory=FakeTimer,
            **kwargs,
        )
        controller.on_state_change = self.states.append
        controller.on_transcript = self.transcripts.append
        controller.on_error = self.errors.append
        return controller

    def test_toggle_record_stop_transcribe_routes_transcript(self):
        recorder, stt = FakeRecorder(), FakeSTT("downloads kholo")
        controller = self.make(recorder, stt)
        self.assertTrue(controller.toggle())
        self.assertIs(controller.state, VoiceState.RECORDING)
        self.assertEqual(FakeTimer.instances[-1].interval, 30.0)
        self.assertTrue(controller.toggle())
        self.assertTrue(controller.wait_idle(5))
        self.assertIs(controller.state, VoiceState.IDLE)
        self.assertEqual(self.transcripts, ["downloads kholo"])
        self.assertEqual(stt.received, [WAV])
        self.assertEqual(
            self.states,
            [VoiceState.RECORDING, VoiceState.TRANSCRIBING, VoiceState.IDLE],
        )
        self.assertEqual(self.errors, [])

    def test_auto_stop_timer_transcribes(self):
        controller = self.make()
        controller.start_recording()
        FakeTimer.instances[-1].fire()  # 30s limit reached
        self.assertTrue(controller.wait_idle(5))
        self.assertEqual(self.transcripts, ["calculator kholo"])
        self.assertIs(controller.state, VoiceState.IDLE)

    def test_manual_stop_cancels_timer(self):
        controller = self.make()
        controller.start_recording()
        recording_timer = FakeTimer.instances[-1]
        controller.stop_recording()
        # Recording cap cancelled; a transcription watchdog (the
        # anti-stuck timer) replaces it.
        self.assertTrue(recording_timer.cancelled)
        self.assertEqual(FakeTimer.instances[-1].interval, 22.0)
        controller.wait_idle(5)

    def test_no_groq_key_never_opens_microphone(self):
        recorder = FakeRecorder()
        controller = self.make(recorder, FakeSTT(key=False))
        self.assertFalse(controller.toggle())
        self.assertEqual(recorder.started, 0)
        self.assertIs(controller.state, VoiceState.IDLE)
        self.assertIn("Groq API key", self.errors[-1])

    def test_missing_microphone_degrades(self):
        controller = self.make(FakeRecorder(fail_start=True))
        self.assertFalse(controller.toggle())
        self.assertIs(controller.state, VoiceState.IDLE)
        self.assertIn("microphone", self.errors[-1])

    def test_stt_error_returns_to_idle_with_message(self):
        error = SttError("network", "I could not reach the service.")
        controller = self.make(stt=FakeSTT(error=error))
        controller.toggle()
        controller.toggle()
        self.assertTrue(controller.wait_idle(5))
        self.assertEqual(self.transcripts, [])
        self.assertEqual(self.errors, ["I could not reach the service."])
        self.assertIs(controller.state, VoiceState.IDLE)

    def test_silence_is_not_sent_for_transcription(self):
        stt = FakeSTT()
        controller = self.make(FakeRecorder(wav=pcm_to_wav(b"")), stt)
        controller.toggle()
        controller.toggle()
        self.assertTrue(controller.wait_idle(5))
        self.assertEqual(stt.received, [])
        self.assertIn("did not hear anything", self.errors[-1])

    def test_double_start_and_idle_stop_are_noops(self):
        controller = self.make()
        self.assertFalse(controller.stop_recording())
        self.assertTrue(controller.start_recording())
        self.assertFalse(controller.start_recording())
        controller.stop_recording()
        controller.wait_idle(5)

    def test_mute_and_announce(self):
        tts = FakeTTS()
        controller = self.make(tts=tts)
        self.assertTrue(controller.announce("Done."))
        self.assertTrue(controller.wait_announce(5))
        controller.set_muted(True)
        self.assertGreaterEqual(tts.stops, 1)  # muting stops speech
        self.assertFalse(controller.announce("Done again."))
        self.assertEqual(tts.spoken, ["Done."])
        controller.set_muted(False)
        controller.stop_speaking()
        self.assertGreaterEqual(tts.stops, 2)

    def test_announce_without_tts_is_safe(self):
        controller = self.make(tts=None)
        self.assertFalse(controller.announce("Done."))
        controller.stop_speaking()  # must not raise


class SpokenSummaryTests(unittest.TestCase):
    def test_short_body_is_spoken_with_headline(self):
        self.assertEqual(
            spoken_summary("Done — checked", "Started Calculator."),
            "Done — checked. Started Calculator.",
        )

    def test_long_help_dump_is_not_spoken(self):
        help_text = "I can currently: " + "many things, " * 60
        self.assertEqual(
            spoken_summary("Done — checked", help_text),
            "Done — checked. Details are on screen.",
        )

    def test_multiline_status_is_not_spoken(self):
        self.assertEqual(
            spoken_summary("Done — checked", "Line one\nLine two"),
            "Done — checked. Details are on screen.",
        )

    def test_headline_only_and_refusal(self):
        self.assertEqual(spoken_summary("Stopped", ""), "Stopped")
        self.assertEqual(
            spoken_summary("Failed", "I cannot open Spotify yet."),
            "Failed. I cannot open Spotify yet.",
        )

    def test_summary_is_length_capped(self):
        text = spoken_summary("Done", "word " * 100)
        # Alpha 0.11: at most two short sentences (~150 chars).
        self.assertLessEqual(len(text), 151)
        self.assertEqual(text, "Done. Details are on screen.")


class _CaptureStdin:
    def __init__(self):
        self.data = b""

    def write(self, chunk):
        self.data += chunk

    def close(self):
        pass


class FakeProcess:
    def __init__(self):
        self.stdin = _CaptureStdin()
        self.terminated = False
        self._poll = None

    def poll(self):
        return self._poll

    def terminate(self):
        self.terminated = True
        self._poll = -15


class WindowsTtsTests(unittest.TestCase):
    def test_text_travels_on_stdin_never_in_argv(self):
        calls = []
        process = FakeProcess()

        def popen(argv, **kwargs):
            calls.append((argv, kwargs))
            return process

        tts = WindowsSpeechTTS(popen_factory=popen, platform="win32")
        hostile = '"; Remove-Item C:\\ -Recurse; $(calc) `whoami`'
        self.assertTrue(tts.speak(hostile))
        argv, kwargs = calls[0]
        self.assertEqual(argv, build_speech_command())
        self.assertNotIn(hostile, " ".join(argv))
        self.assertNotIn("Remove-Item", " ".join(argv))
        self.assertEqual(process.stdin.data.decode(), hostile)
        self.assertTrue(tts.is_speaking)
        tts.stop()
        self.assertTrue(process.terminated)
        self.assertFalse(tts.is_speaking)

    def test_non_windows_and_empty_text_are_safe_noops(self):
        def popen(*args, **kwargs):  # pragma: no cover - must not run
            raise AssertionError("spawned on non-Windows")

        tts = WindowsSpeechTTS(popen_factory=popen, platform="linux")
        self.assertFalse(tts.available)
        self.assertFalse(tts.speak("hello"))
        win = WindowsSpeechTTS(popen_factory=popen, platform="win32")
        self.assertFalse(win.speak("   "))

    def test_spawn_failure_returns_false(self):
        def popen(*args, **kwargs):
            raise OSError("powershell missing")

        tts = WindowsSpeechTTS(popen_factory=popen, platform="win32")
        self.assertFalse(tts.speak("hello"))



class VoiceStatusTests(unittest.TestCase):
    """Alpha 0.10.2: readiness is visible before any click."""

    def test_ready_when_key_and_recorder_ok(self):
        controller = VoiceController(FakeRecorder(), FakeSTT("status"))
        ready, text = controller.voice_status()
        self.assertTrue(ready)
        self.assertIn("Voice ready", text)

    def test_missing_key_names_exact_fix(self):
        controller = VoiceController(FakeRecorder(), FakeSTT(key=False))
        ready, text = controller.voice_status()
        self.assertFalse(ready)
        self.assertIn("Voice not ready", text)
        self.assertIn(r".venv\Scripts\python.exe", text)
        self.assertIn("setup_brain --groq", text)

    def test_missing_microphone_support_names_venv_install(self):
        class NoMicRecorder(FakeRecorder):
            def availability(self):
                return False, (
                    "Microphone support is not installed. Fix: run "
                    r"'.venv\Scripts\python.exe -m pip install -r "
                    "requirements.txt'."
                )

        controller = VoiceController(NoMicRecorder(), FakeSTT("status"))
        ready, text = controller.voice_status()
        self.assertFalse(ready)
        self.assertIn(r".venv\Scripts\python.exe -m pip install", text)

    def test_recorder_availability_never_raises(self):
        from vyron.voice.recorder import SoundDeviceRecorder

        ready, text = SoundDeviceRecorder().availability()
        self.assertIsInstance(ready, bool)
        self.assertTrue(text)
        if not ready:
            self.assertTrue(
                "pip install" in text or "microphone" in text.lower()
            )

try:
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover - environment dependent
    QApplication = None  # type: ignore[assignment]


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class VoiceUiSmokeTests(unittest.TestCase):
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
        self.controller = VoiceController(
            self.recorder, FakeSTT("status"), tts=self.tts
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

    def _pump_until(self, predicate, timeout=10):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return True
            time.sleep(0.01)
        return False

    def test_mic_button_listening_state_and_transcript_submission(self):
        window = self.window
        self.assertIn("Speak (F9)", window.mic_button.text())
        self.assertIn("Voice replies: On", window.mute_button.text())

        window.mic_button.click()
        self.assertTrue(
            self._pump_until(
                lambda: window.state_label_text == "Listening…"
            )
        )
        self.assertEqual(window.orb.display_text, "LISTENING")
        self.assertIn("Stop listening", window.mic_button.text())
        self.assertEqual(window.response.headline_text, "Listening…")

        window.mic_button.click()  # stop -> transcribe -> submit "status"
        self.assertTrue(
            self._pump_until(
                lambda: window._current_task_id is not None
                and self.engine.get_task(
                    window._current_task_id
                ).status.is_terminal
            )
        )
        self.assertTrue(
            self._pump_until(
                lambda: window.response.headline_text.startswith("Done")
            )
        )
        # Transcript went through the same engine path as typed text.
        task = self.engine.get_task(window._current_task_id)
        self.assertEqual(task.original_request, "status")
        self.assertIn("status", window.monitor.header_text)
        self.assertIn("Speak (F9)", window.mic_button.text())
        self.assertTrue(window.mic_button.isEnabled())
        # A short spoken summary was announced.
        self.assertTrue(
            self._pump_until(lambda: len(self.tts.spoken) == 1)
        )
        self.assertTrue(self.tts.spoken[0].startswith("Done"))

    def test_voice_status_label_and_chips(self):
        window = self.window
        self.assertIn("Voice ready", window.voice_status_label.text())
        self.assertTrue(window.mic_button.isVisible())
        self.assertTrue(window.mic_button.isEnabled())
        self.assertGreaterEqual(window.mic_button.height(), 48)
        # Alpha 0.14.1: suggestion chips removed; typed status works.
        window.input.setText("status")
        window.send_button.click()
        self.assertTrue(
            self._pump_until(
                lambda: window.response.headline_text.startswith("Done")
            )
        )

    def test_mute_toggle_and_missing_key_message(self):
        window = self.window
        window.mute_button.click()
        self.assertTrue(self.controller.muted)
        self.assertIn("Voice replies: Off", window.mute_button.text())
        window.mute_button.click()
        self.assertFalse(self.controller.muted)

        # No Groq key: honest panel message, mic never opens,
        # typed commands still work.
        self.controller._stt = FakeSTT(key=False)
        window.mic_button.click()
        self.assertTrue(
            self._pump_until(
                lambda: window.response.headline_text
                == "Voice input unavailable"
            )
        )
        self.assertIn("Groq API key", window.response.body_text)
        self.assertEqual(self.recorder.started, 0)
        window.input.setText("help")
        window._submit()
        self.assertTrue(
            self._pump_until(
                lambda: window.response.headline_text.startswith("Done")
            )
        )


if __name__ == "__main__":
    unittest.main()
