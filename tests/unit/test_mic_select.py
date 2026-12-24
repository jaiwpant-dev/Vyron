"""Alpha 0.11.2 microphone-selection tests (all fakes)."""

from __future__ import annotations

import array
import io
import tempfile
import unittest
import wave
from pathlib import Path

from vyron.voice.audio import PcmResampler, normalize_pcm, pcm_rms
from vyron.voice.mic_select import (
    MicChoice,
    best_choice,
    candidate_devices,
    channel_rms,
    is_loopback_name,
    load_choice,
    probe_devices,
    resolve_choice,
    save_choice,
)
from vyron.voice.recorder import SoundDeviceRecorder


class FakeStream:
    def __init__(self, callback, feed_pcm=b""):
        self.callback = callback
        self.feed_pcm = feed_pcm
        self.started = False

    def start(self):
        self.started = True
        if self.feed_pcm:
            self.callback(self.feed_pcm, len(self.feed_pcm) // 2,
                          None, None)

    def stop(self):
        self.started = False

    def close(self):
        pass


class MultiDeviceFake:
    """Devices: silent 4ch array, loud Realtek, loopbacks."""

    __version__ = "fake"

    def __init__(self):
        self.devices = [
            {"name": "Microsoft Sound Mapper - Input",
             "max_input_channels": 2, "default_samplerate": 44100.0},
            {"name": "Microphone Array (Intel Smart Sound)",
             "max_input_channels": 4, "default_samplerate": 44100.0},
            {"name": "Stereo Mix (Realtek HD Audio Stereo input)",
             "max_input_channels": 2, "default_samplerate": 48000.0},
            {"name": "PC Speaker (Realtek HD Audio output)",
             "max_input_channels": 2, "default_samplerate": 48000.0},
            {"name": "Microphone (Realtek HD Audio Mic input)",
             "max_input_channels": 2, "default_samplerate": 44100.0},
        ]
        self.opened = []

    def query_devices(self, device=None, kind=None):
        if kind == "input":
            return self.devices[1]
        if device is not None:
            return self.devices[device]
        return list(self.devices)

    def RawInputStream(self, samplerate, channels, dtype, blocksize,
                       callback, device=None):
        self.opened.append((device, samplerate, channels))
        if device == 1:
            # Array: speech only on channel 2.
            frame = [0, 0, 9000, 0]
            pcm = array.array("h", frame * 4410).tobytes()
            # Trim/pad to requested channel count.
            samples = array.array("h")
            samples.frombytes(pcm)
            if channels != 4:
                pcm = array.array(
                    "h", [0] * (4410 * channels)).tobytes()
            return FakeStream(callback, pcm)
        if device == 4:
            pcm = array.array("h", [3000] * (4410 * channels)).tobytes()
            return FakeStream(callback, pcm)
        return FakeStream(callback, b"\x00\x00" * 4410 * channels)


class MicSelectTests(unittest.TestCase):
    def test_loopbacks_and_aliases_excluded(self):
        self.assertTrue(is_loopback_name("Stereo Mix (Realtek)"))
        self.assertTrue(is_loopback_name("PC Speaker (output)"))
        self.assertFalse(is_loopback_name("Microphone Array"))
        names = [d["name"] for d in candidate_devices(MultiDeviceFake())]
        self.assertEqual(len(names), 2)
        self.assertTrue(any("Array" in n for n in names))
        self.assertTrue(any("Realtek HD Audio Mic" in n for n in names))

    def test_channel_rms_finds_loud_channel(self):
        pcm = array.array("h", [0, 0, 9000, 0] * 1000).tobytes()
        levels = channel_rms(pcm, 4)
        self.assertEqual(levels[0], 0.0)
        self.assertGreater(levels[2], 0.25)
        self.assertEqual(max(range(4), key=lambda i: levels[i]), 2)

    def test_probe_ranks_loudest_device_and_channel(self):
        sd = MultiDeviceFake()
        results = probe_devices(sd, seconds_each=1.0,
                                sleep=lambda s: None)
        self.assertEqual(results[0].device_index, 1)  # array ch2
        self.assertEqual(results[0].best_channel, 2)
        choice = best_choice(results)
        self.assertIsNotNone(choice)
        self.assertEqual(choice.channel, 2)
        # Loopbacks never opened.
        self.assertTrue(all(d in (1, 4) for d, _, _ in sd.opened))

    def test_probe_all_silent_no_choice(self):
        class Silent(MultiDeviceFake):
            def RawInputStream(self, **kwargs):
                return FakeStream(kwargs["callback"], b"\x00\x00" * 100)

        results = probe_devices(Silent(), sleep=lambda s: None)
        self.assertIsNone(best_choice(results))

    def test_choice_persist_and_resolve_by_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            choice = MicChoice(99, "Microphone (Realtek HD Audio Mic input)",
                               1, 0.05)
            save_choice(Path(tmp), choice)
            loaded = load_choice(Path(tmp))
            self.assertEqual(loaded.device_name, choice.device_name)
            resolved = resolve_choice(MultiDeviceFake(), loaded)
            self.assertEqual(resolved.device_index, 4)  # name match
            self.assertEqual(resolved.channel, 1)

    def test_resampler_loudest_channel_multichannel(self):
        resampler = PcmResampler(16000, channels=4)
        pcm = array.array("h", [0, 0, 8000, 0] * 1600).tobytes()
        out = resampler.process(pcm)
        self.assertGreater(pcm_rms(out), 0.2)

    def test_resampler_fixed_channel(self):
        resampler = PcmResampler(16000, channels=4, channel=1)
        pcm = array.array("h", [0, 7000, 0, 0] * 1600).tobytes()
        self.assertGreater(pcm_rms(resampler.process(pcm)), 0.2)

    def test_gain_normalization_quiet_only(self):
        quiet = array.array("h", [300] * 16000).tobytes()
        boosted = normalize_pcm(quiet)
        self.assertGreater(pcm_rms(boosted), pcm_rms(quiet) * 3)
        silence = b"\x00\x00" * 16000
        self.assertEqual(normalize_pcm(silence), silence)
        loud = array.array("h", [20000] * 16000).tobytes()
        self.assertEqual(normalize_pcm(loud), loud)

    def test_recorder_uses_saved_choice_and_boosts(self):
        sd = MultiDeviceFake()
        choice = MicChoice(4, "Microphone (Realtek HD Audio Mic input)",
                           0, 0.09)
        recorder = SoundDeviceRecorder(sounddevice_module=sd,
                                       mic_choice=choice)
        recorder.start()
        self.assertEqual(recorder.open_result.device_index, 4)
        wav_bytes = recorder.stop()
        with wave.open(io.BytesIO(wav_bytes), "rb") as wav:
            self.assertEqual(wav.getnchannels(), 1)
            self.assertGreater(wav.getnframes(), 0)

    def test_voice_check_probe_saves_choice(self):
        from vyron.voice_check import build_report

        with tempfile.TemporaryDirectory() as tmp:
            report, code = build_report(
                quick=False,
                sounddevice_module=MultiDeviceFake(),
                sherpa_module=type("S", (), {"__version__": "1"})(),
                environ={"GROQ_API_KEY": "gsk_" + "x" * 40},
                data_dir=Path(tmp),
                platform="win32",
                sleep=lambda s: None,
                emit=lambda line: None,
            )
            self.assertEqual(code, 0, report)
            self.assertIn("probe [1]", report)
            self.assertIn("ch2", report)
            self.assertIn("Saved microphone choice", report)
            saved = load_choice(Path(tmp))
            self.assertIsNotNone(saved)
            self.assertEqual(saved.channel, 2)


if __name__ == "__main__":
    unittest.main()
