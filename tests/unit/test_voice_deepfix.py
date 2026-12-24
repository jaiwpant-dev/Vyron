"""Alpha 0.11.1 voice deep-fix tests.

All fakes: no microphone, no network, no model download. Covers
the reported laptop failure (UI arrived, voice not listening, orb
just spinning): microphone sample-rate fallback with resampling,
download progress/failure/retry, wake worker repeated-exception
stop, adaptive silence threshold, STT provider error detail, TTS
hang watchdog, the voice_check diagnostic, and the UI level bar /
transcribing orb state.
"""

from __future__ import annotations

import array
import hashlib
import io
import json
import os
import tarfile
import tempfile
import threading
import time
import unittest
import urllib.error
import wave
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from vyron.voice import wake_word
from vyron.voice.audio import PcmResampler, open_microphone, pcm_rms
from vyron.voice.controller import (
    VoiceController,
    VoiceState,
    adaptive_speech_threshold,
)
from vyron.voice.recorder import RecordingError, SoundDeviceRecorder, pcm_to_wav
from vyron.voice.stt import GROQ_TRANSCRIPTIONS_URL, GroqWhisperSTT, SttError
from vyron.voice.tts import WindowsSpeechTTS
from vyron.voice.wake_word import (
    SherpaWakeWordDetector,
    WakeWordError,
    ensure_model,
    model_dir_for,
)

WAV = pcm_to_wav(b"\x00\x00" * 16000)


def wait_until(predicate, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


class FakeStream:
    def __init__(self, callback):
        self.callback = callback
        self.started = False
        self.closed = False

    def start(self):
        self.started = True

    def stop(self):
        self.started = False

    def close(self):
        self.closed = True

    def feed(self, pcm: bytes):
        self.callback(pcm, len(pcm) // 2, None, None)


class FakeSoundDevice:
    """sounddevice stand-in rejecting rates outside ``accepted``."""

    __version__ = "0.5.0-fake"

    def __init__(self, accepted=((48000, 1),), default_rate=48000,
                 channels=2):
        self.accepted = set(accepted)
        self.default_rate = default_rate
        self.channels = channels
        self.attempts = []
        self.streams = []

    def query_devices(self, kind=None):
        device = {
            "name": "Fake USB Microphone",
            "max_input_channels": self.channels,
            "default_samplerate": float(self.default_rate),
        }
        if kind == "input":
            return device
        return [device]

    def RawInputStream(self, samplerate, channels, dtype, blocksize,
                       callback):
        self.attempts.append((samplerate, channels))
        if (samplerate, channels) not in self.accepted:
            raise RuntimeError(
                f"Invalid sample rate {samplerate} [PaErrorCode -9997]"
            )
        stream = FakeStream(callback)
        self.streams.append(stream)
        return stream


class MicFallbackTests(unittest.TestCase):
    def test_resampler_48k_stereo_to_16k_mono(self):
        resampler = PcmResampler(48000, channels=2)
        pcm = array.array("h", [1000, 3000] * 4800).tobytes()
        out = resampler.process(pcm)  # 0.1 s in, 0.1 s out
        self.assertEqual(len(out) // 2, 1600)
        samples = array.array("h")
        samples.frombytes(out)
        self.assertTrue(all(abs(v - 2000) <= 1 for v in samples))

    def test_resampler_chunked_44100_keeps_duration(self):
        resampler = PcmResampler(44100, channels=1)
        chunk = array.array("h", [500] * 4410).tobytes()
        out = b"".join(resampler.process(chunk) for _ in range(10))
        self.assertAlmostEqual(len(out) // 2, 16000, delta=2)

    def test_open_microphone_falls_back_to_device_rate(self):
        sd = FakeSoundDevice(accepted={(48000, 1)})
        received = []
        result = open_microphone(
            sd, lambda pcm, frames, t, s: received.append(pcm)
        )
        self.assertEqual(sd.attempts[0], (16000, 1))  # tried first
        self.assertEqual(result.sample_rate, 48000)
        self.assertIn("resampled to 16000", result.describe)
        # 0.1 s of 48 kHz mono arrives as 0.1 s of 16 kHz mono.
        sd.streams[-1].feed(array.array("h", [2000] * 4800).tobytes())
        self.assertEqual(sum(len(c) for c in received) // 2, 1600)

    def test_open_microphone_all_rejected_lists_attempts(self):
        sd = FakeSoundDevice(accepted=set())
        with self.assertRaises(Exception) as ctx:
            open_microphone(sd, lambda *a: None)
        self.assertIn("16000 Hz/1ch rejected", str(ctx.exception))
        self.assertGreaterEqual(len(sd.attempts), 4)

    def test_recorder_fallback_wav_always_16k_mono(self):
        sd = FakeSoundDevice(accepted={(48000, 2)})
        recorder = SoundDeviceRecorder(sounddevice_module=sd)
        recorder.start()
        self.assertEqual(recorder.open_result.sample_rate, 48000)
        self.assertEqual(recorder.open_result.channels, 2)
        # One second of 48 kHz stereo speech-level audio.
        sd.streams[-1].feed(
            array.array("h", [6000, 6000] * 48000).tobytes()
        )
        self.assertGreater(recorder.recent_rms(), 0.1)
        self.assertGreater(recorder.peak_rms, 0.1)
        wav_bytes = recorder.stop()
        with wave.open(io.BytesIO(wav_bytes), "rb") as wav:
            self.assertEqual(wav.getframerate(), 16000)
            self.assertEqual(wav.getnchannels(), 1)
            self.assertAlmostEqual(wav.getnframes(), 16000, delta=4)

    def test_recorder_open_failure_is_honest(self):
        sd = FakeSoundDevice(accepted=set())
        recorder = SoundDeviceRecorder(sounddevice_module=sd)
        with self.assertRaises(RecordingError) as ctx:
            recorder.start()
        message = str(ctx.exception)
        self.assertIn("any sample rate", message)
        self.assertIn("voice_check", message)
        self.assertIn("Typed commands still work", message)
        self.assertFalse(recorder.is_recording)


def make_model_archive():
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:bz2") as tar:
        for name in wake_word._MODEL_FILES:
            payload = b"model-bytes"
            info = tarfile.TarInfo(f"{wake_word.MODEL_NAME}/{name}")
            info.size = len(payload)
            tar.addfile(info, io.BytesIO(payload))
    return buffer.getvalue()


class DownloadTests(unittest.TestCase):
    def test_download_progress_reported_as_percent(self):
        archive = make_model_archive()
        statuses = []

        def downloader(url, on_progress=None):
            total = len(archive)
            for done in (total // 4, (total + 1) // 2, total):
                on_progress(done, total)
            return archive

        original = wake_word.MODEL_SHA256
        wake_word.MODEL_SHA256 = hashlib.sha256(archive).hexdigest()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                ensure_model(
                    Path(tmp), downloader=downloader,
                    on_status=statuses.append,
                )
        finally:
            wake_word.MODEL_SHA256 = original
        joined = " | ".join(statuses)
        self.assertIn("Downloading", joined)
        self.assertIn("50%", joined)
        self.assertIn("100%", joined)
        self.assertIn("verifying", joined)

    def test_download_failure_retries_once_then_honest_error(self):
        calls = []
        statuses = []

        def downloader(url):
            calls.append(url)
            raise urllib.error.URLError(TimeoutError("stalled"))

        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(WakeWordError) as ctx:
                ensure_model(
                    Path(tmp), downloader=downloader,
                    on_status=statuses.append,
                )
        self.assertEqual(len(calls), 2)  # one retry, no more
        self.assertIn("retrying once", " | ".join(statuses))
        message = str(ctx.exception)
        self.assertIn("could not download", message)
        self.assertIn("stalled", message)
        self.assertIn("Speak / F9", message)

    def test_download_retry_can_succeed(self):
        archive = make_model_archive()
        calls = []

        def downloader(url):
            calls.append(url)
            if len(calls) == 1:
                raise OSError("connection reset")
            return archive

        original = wake_word.MODEL_SHA256
        wake_word.MODEL_SHA256 = hashlib.sha256(archive).hexdigest()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                directory = ensure_model(
                    Path(tmp), downloader=downloader
                )
                self.assertTrue((directory / "tokens.txt").is_file())
        finally:
            wake_word.MODEL_SHA256 = original
        self.assertEqual(len(calls), 2)

    def test_chunked_download_stall_timeout_and_progress(self):
        class FakeResponse:
            headers = {"Content-Length": "10"}

            def __init__(self):
                self.chunks = [b"12345", b"67890", b""]

            def read(self, size):
                return self.chunks.pop(0)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        seen = {}
        progress = []

        def opener(request, timeout):
            seen["timeout"] = timeout
            return FakeResponse()

        data = wake_word._download(
            "https://example.invalid/model",
            timeout=60.0,
            on_progress=lambda done, total: progress.append((done, total)),
            opener=opener,
        )
        self.assertEqual(data, b"1234567890")
        self.assertEqual(seen["timeout"], 60.0)  # stall timeout
        self.assertEqual(progress, [(5, 10), (10, 10)])


class FakeSpotter:
    def __init__(self, explode=False):
        self.explode = explode
        self.stream = self

    def create_stream(self):
        return self

    def accept_waveform(self, rate, samples):
        if self.explode:
            raise RuntimeError("spotter exploded")

    def is_ready(self, stream):
        return False

    def decode_stream(self, stream):
        pass

    def get_result(self, stream):
        return ""

    def reset_stream(self, stream):
        pass


def detector_with_model(tmp, **kwargs):
    directory = model_dir_for(Path(tmp))
    directory.mkdir(parents=True)
    for name in wake_word._MODEL_FILES:
        (directory / name).write_bytes(b"x")
    return SherpaWakeWordDetector(Path(tmp), **kwargs)


class WakeWorkerTests(unittest.TestCase):
    def test_repeated_worker_exceptions_stop_detector(self):
        errors = []
        mic = FakeStream(lambda *a: None)
        with tempfile.TemporaryDirectory() as tmp:
            detector = detector_with_model(
                tmp,
                spotter_factory=lambda d: FakeSpotter(explode=True),
                stream_factory=lambda cb: mic,
                on_error=errors.append,
                max_consecutive_errors=3,
            )
            detector.start(lambda: None)
            self.assertTrue(detector.is_running)
            for _ in range(5):
                detector._audio_callback(
                    b"\x00\x00" * 1600, 1600, None, None
                )
            self.assertTrue(wait_until(lambda: bool(errors)))
            self.assertFalse(detector.is_running)
            self.assertIn("kept failing", errors[0])
            self.assertIn("spotter exploded", errors[0])
            self.assertIn("Speak / F9", errors[0])
            detector.stop()

    def test_detector_recent_rms_and_fallback_mic(self):
        sd = FakeSoundDevice(accepted={(48000, 1)})
        with tempfile.TemporaryDirectory() as tmp:
            detector = detector_with_model(
                tmp,
                spotter_factory=lambda d: FakeSpotter(),
                sounddevice_module=sd,
            )
            detector.start(lambda: None)
            self.assertEqual(detector.open_result.sample_rate, 48000)
            sd.streams[-1].feed(
                array.array("h", [8000] * 4800).tobytes()
            )
            self.assertTrue(
                wait_until(lambda: detector.recent_rms() > 0.2)
            )
            self.assertGreaterEqual(detector.chunks_received, 1)
            detector.stop()
            self.assertEqual(detector.recent_rms(), 0.0)


class FakeRecorder:
    def __init__(self, levels=None):
        self.levels = list(levels or [])
        self.started = 0
        self.is_recording = False

    def start(self):
        self.started += 1
        self.is_recording = True

    def stop(self):
        self.is_recording = False
        return WAV

    def recent_rms(self, seconds=0.3):
        if self.levels:
            return self.levels.pop(0)
        return 0.0


class FakeSTT:
    def __init__(self, text="status"):
        self.text = text

    def available(self):
        return True

    def transcribe(self, audio_wav):
        return self.text


class AdaptiveSilenceTests(unittest.TestCase):
    def test_threshold_bounds(self):
        self.assertEqual(adaptive_speech_threshold(0.0), 0.004)
        self.assertAlmostEqual(adaptive_speech_threshold(0.002), 0.006)
        self.assertEqual(adaptive_speech_threshold(0.1), 0.05)

    def test_quiet_voice_below_old_fixed_threshold_is_heard(self):
        # Noise floor 0.001, quiet speech 0.006: below the old fixed
        # 0.012 threshold (which cancelled as "no speech"), above
        # the adaptive threshold (~0.004).
        levels = [0.001] * 6 + [0.006] * 8 + [0.0] * 60
        recorder = FakeRecorder(levels)
        transcripts, errors = [], []
        controller = VoiceController(
            recorder, FakeSTT("status"), silence_seconds=0.3,
            push_no_speech_seconds=3.0,
        )
        controller.on_transcript = transcripts.append
        controller.on_error = errors.append
        self.assertTrue(controller.toggle())
        self.assertTrue(wait_until(lambda: bool(transcripts)))
        self.assertEqual(transcripts, ["status"])
        self.assertEqual(errors, [])
        self.assertLess(controller.speech_threshold, 0.012)
        controller.shutdown()

    def test_noisy_room_still_stops_after_speech(self):
        # Floor 0.02 (fan/TV), speech 0.15, back to floor: the old
        # fixed threshold never saw silence; adaptive (~0.05) does.
        levels = [0.02] * 6 + [0.15] * 8 + [0.02] * 80
        recorder = FakeRecorder(levels)
        transcripts = []
        controller = VoiceController(
            recorder, FakeSTT("status"), silence_seconds=0.3,
            push_no_speech_seconds=5.0,
        )
        controller.on_transcript = transcripts.append
        self.assertTrue(controller.toggle())
        self.assertTrue(wait_until(lambda: bool(transcripts)))
        self.assertGreater(controller.speech_threshold, 0.012)
        controller.shutdown()

    def test_mic_level_and_stage_elapsed(self):
        recorder = FakeRecorder([0.123] * 50)
        controller = VoiceController(recorder, FakeSTT())
        self.assertEqual(controller.mic_level(), 0.0)  # idle
        controller.toggle()
        self.assertAlmostEqual(controller.mic_level(), 0.123)
        self.assertGreaterEqual(controller.stage_elapsed(), 0.0)
        controller.shutdown()


class SttDetailTests(unittest.TestCase):
    def test_http_error_includes_sanitised_provider_detail(self):
        body = json.dumps(
            {"error": {"message": "Invalid API Key provided"}}
        ).encode()

        def transport(url, headers, payload, timeout):
            raise urllib.error.HTTPError(
                GROQ_TRANSCRIPTIONS_URL, 401, "error",
                hdrs=None, fp=io.BytesIO(body),
            )

        stt = GroqWhisperSTT("test-key-not-real", transport=transport)
        with self.assertRaises(SttError) as ctx:
            stt.transcribe(WAV)
        self.assertEqual(ctx.exception.kind, "auth")
        self.assertIn("HTTP 401", ctx.exception.user_message)
        self.assertIn("Invalid API Key", ctx.exception.user_message)
        self.assertNotIn("test-key-not-real", ctx.exception.user_message)

    def test_http_detail_never_leaks_key(self):
        key = "gsk_fakefakefake"
        body = json.dumps(
            {"error": {"message": f"key {key} rejected Bearer {key}"}}
        ).encode()

        def transport(url, headers, payload, timeout):
            raise urllib.error.HTTPError(
                GROQ_TRANSCRIPTIONS_URL, 400, "error",
                hdrs=None, fp=io.BytesIO(body),
            )

        stt = GroqWhisperSTT(key, transport=transport)
        with self.assertRaises(SttError) as ctx:
            stt.transcribe(WAV)
        self.assertNotIn(key, ctx.exception.user_message)
        self.assertIn("HTTP 400", ctx.exception.user_message)


class TtsWatchdogTests(unittest.TestCase):
    def test_blocked_stdin_write_is_terminated(self):
        release = threading.Event()

        class BlockingStdin:
            def write(self, chunk):
                release.wait(10)

            def close(self):
                pass

        class FakeProcess:
            def __init__(self):
                self.stdin = BlockingStdin()
                self.terminated = False

            def poll(self):
                return -15 if self.terminated else None

            def terminate(self):
                self.terminated = True
                release.set()

        process = FakeProcess()
        tts = WindowsSpeechTTS(
            popen_factory=lambda argv, **kw: process,
            platform="win32",
            write_timeout=0.1,
        )
        started = time.monotonic()
        self.assertFalse(tts.speak("hello"))
        self.assertLess(time.monotonic() - started, 3.0)
        self.assertTrue(process.terminated)


class VoiceCheckTests(unittest.TestCase):
    def test_quick_report_with_fakes(self):
        from vyron.voice_check import build_report

        sd = FakeSoundDevice()
        sherpa = type("S", (), {"__version__": "1.10-fake"})()
        with tempfile.TemporaryDirectory() as tmp:
            report, code = build_report(
                quick=True,
                sounddevice_module=sd,
                sherpa_module=sherpa,
                environ={"GROQ_API_KEY": "gsk_" + "x" * 40},
                data_dir=Path(tmp),
                platform="win32",
            )
        self.assertEqual(code, 0, report)
        self.assertIn("sounddevice: present", report)
        self.assertIn("Fake USB Microphone", report)
        self.assertIn("Default microphone:", report)
        self.assertIn("skipped (--quick)", report)
        self.assertIn("Groq API key: present", report)
        self.assertNotIn("gsk_", report)  # value never printed
        self.assertIn("sherpa-onnx (wake word): present", report)
        self.assertIn("not downloaded yet", report)
        self.assertIn("Windows SAPI", report)

    def test_report_problems_exit_code_1(self):
        from vyron.voice_check import build_report

        with tempfile.TemporaryDirectory() as tmp:
            report, code = build_report(
                quick=True,
                sounddevice_module=None,
                sherpa_module=None,
                environ={},
                data_dir=Path(tmp),
                platform="win32",
            )
        self.assertEqual(code, 1)
        self.assertIn("sounddevice: MISSING", report)
        self.assertIn("Groq API key: MISSING", report)
        self.assertIn("problem(s) found", report)

    def test_level_test_reports_peak(self):
        from vyron.voice_check import build_report

        class LevelRecorder:
            open_result = None
            peak_rms = 0.083

            def start(self):
                pass

            def stop(self):
                return WAV

        prompts = []
        with tempfile.TemporaryDirectory() as tmp:
            report, code = build_report(
                quick=False,
                sounddevice_module=FakeSoundDevice(),
                sherpa_module=type("S", (), {"__version__": "1"})(),
                environ={"GROQ_API_KEY": "gsk_" + "x" * 40},
                data_dir=Path(tmp),
                platform="win32",
                recorder_factory=LevelRecorder,
                sleep=lambda s: None,
                emit=prompts.append,
            )
        self.assertEqual(code, 0, report)
        self.assertTrue(any("Speak now" in p for p in prompts))
        self.assertIn("peak RMS 0.0830", report)
        self.assertIn("healthy", report)


try:
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover
    QApplication = None  # type: ignore[assignment]


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class VoiceUiDeepFixTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from vyron.app.main_window import MainWindow
        from vyron.app.theme import THEME
        from vyron.core.engine import VyronEngine
        from vyron.tools.builtin import build_default_registry

        self.app.setStyleSheet(THEME.stylesheet())
        self.recorder = FakeRecorder([0.09] * 500)
        self.controller = VoiceController(self.recorder, FakeSTT())
        self.engine = VyronEngine(build_default_registry())
        self.window = MainWindow(
            self.engine, voice_controller=self.controller
        )
        self.window.show()

    def tearDown(self):
        self.window.close()
        self.engine.shutdown()
        self.app.processEvents()

    def pump(self, seconds=0.35):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)

    def test_level_bar_moves_and_transcribing_orb_distinct(self):
        from vyron.core.models import SessionState

        window = self.window
        self.assertEqual(window.mic_level_bar.value(), 0)
        window.mic_button.click()  # start recording
        self.pump(0.4)
        self.assertIs(self.controller.state, VoiceState.RECORDING)
        self.assertGreater(window.mic_level_bar.value(), 30)
        self.assertIn("Microphone level: 0.090",
                      window.mic_level_label.text())
        self.assertIs(window.orb.state, SessionState.LISTENING)

        # Transcribing gets its own orb state + elapsed label.
        window._on_voice_state(VoiceState.TRANSCRIBING.value)
        self.assertIs(window.orb.state, SessionState.THINKING)
        window._voice_tick()
        self.assertIn("Transcribing", window.state_label_text)
        self.assertIn("s", window.state_label_text)

        window._on_voice_state(VoiceState.IDLE.value)
        self.assertIs(window.orb.state, SessionState.STANDBY)
        self.assertEqual(window.mic_level_bar.value(), 0)


if __name__ == "__main__":
    unittest.main()
