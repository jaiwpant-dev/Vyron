"""Local wake-word detection (Alpha 0.11): "hey VYRON", on-device only.

Engine choice (researched December 2026): sherpa-onnx open-vocabulary
keyword spotting with the English Zipformer model
``sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01``.

- openWakeWord ships only fixed pretrained phrases ("hey jarvis",
  "alexa", ...); a custom "hey vyron" model needs a synthetic-data
  training pipeline, which is heavy and currently fragile.
- Vosk's small English model (~40 MB) is a general recogniser; the
  invented word "vyron" is outside its vocabulary, so grammar-based
  spotting cannot target it directly.
- sherpa-onnx keyword spotting is open-vocabulary: the phrase is
  tokenised into the model's BPE units, so "HEY VYRON" works with no
  training. It installs with pip on Windows, the int8 model files are
  about 5 MB, and inference is a small streaming transducer that runs
  comfortably on a laptop CPU.

Privacy master rule: standby audio never leaves this machine. The
microphone stream is fed straight into the local spotter and
discarded chunk by chunk; nothing is recorded, written to disk, or
sent anywhere. Only after a detection does VYRON record a command,
and only that command audio goes to Groq Whisper, exactly as with
push-to-talk. Wake listening is off by default and only starts when
the user turns the toggle on; the UI shows a visible indicator while
it is on.

Honest limits: "vyron" is an invented word, so detection is
best-effort. A few close pronunciations are spotted as well
("hey viran", "hey viron", "hey byron") to raise the chance of being
heard, which also means similar-sounding speech can occasionally
trigger a false wake. A false wake only opens a short command
recording that times out on silence; it never runs anything by
itself. Push-to-talk (Speak / F9) remains available at all times.

The model archive (~17 MB) is downloaded once, on first enable, from
the sherpa-onnx GitHub release, verified against a pinned SHA-256,
and extracted (only the int8 files VYRON needs) into the per-user
data directory. After that, wake detection is fully offline.
"""

from __future__ import annotations

import array
import hashlib
import io
import queue
import tarfile
import threading
import urllib.request
from pathlib import Path
from typing import Callable, Optional, Protocol

SAMPLE_RATE = 16000

MODEL_NAME = "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"
MODEL_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/"
    f"kws-models/{MODEL_NAME}.tar.bz2"
)
# SHA-256 of the release archive, pinned so a corrupted or substituted
# download is rejected instead of being loaded as a model.
MODEL_SHA256 = (
    "f170013b4716e41b62b9bfd809687c207cef798ef9bc6534d524e17af9b6561a"
)
_MODEL_FILES = (
    "tokens.txt",
    "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
    "decoder-epoch-12-avg-2-chunk-16-left-64.onnx",
    "joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
)

# Keyword lines for the spotter: BPE tokens, boosting score (:) and
# trigger threshold (#), then an @tag. Generated from the phrases
# "HEY VYRON", "VYRON", "HEY VIRAN", "HEY VIRON", "HEY BYRON" with
# the model's own bpe.model (SentencePiece encoding). The invented
# word gets a lower threshold and higher boost than the defaults
# because the acoustic model has never seen it in training; the
# near-pronunciation variants catch how the name is actually said.
KEYWORD_LINES = (
    "▁HE Y ▁ V Y RO N :2.0 #0.20 @HEY_VYRON",
    "▁ V Y RO N :2.0 #0.20 @VYRON",
    "▁HE Y ▁VI RA N :2.0 #0.20 @HEY_VIRAN",
    "▁HE Y ▁VI RO N :2.0 #0.20 @HEY_VIRON",
    "▁HE Y ▁BY RO N :1.5 #0.25 @HEY_BYRON",
)
WAKE_PHRASES = ("hey VYRON", "VYRON")

_INSTALL_FIX = (
    "Wake word support is not installed in VYRON's Python "
    "environment. Fix: run '.venv\\Scripts\\python.exe -m pip "
    "install -r requirements.txt' in the VYRON folder, then restart "
    "VYRON. Push-to-talk (Speak / F9) still works."
)


class WakeWordError(Exception):
    """Wake detection could not start. Message is user-safe."""


class WakeWordDetector(Protocol):
    """Detector seam (fakes implement this in tests)."""

    @property
    def is_running(self) -> bool: ...

    def start(self, on_detected: Callable[[], None]) -> None:
        """Begin listening locally. Raise WakeWordError on failure."""
        ...

    def stop(self) -> None:
        """Stop listening and close the microphone. Never raises."""
        ...


def model_dir_for(data_dir: Path) -> Path:
    return Path(data_dir) / "models" / MODEL_NAME


def model_ready(data_dir: Path) -> bool:
    directory = model_dir_for(data_dir)
    return all((directory / name).is_file() for name in _MODEL_FILES)


def _download(url: str, timeout: float = 120.0) -> bytes:
    request = urllib.request.Request(
        url, headers={"User-Agent": "VYRON wake-word model download"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def ensure_model(
    data_dir: Path,
    downloader: Callable[[str], bytes] = _download,
    on_status: Optional[Callable[[str], None]] = None,
) -> Path:
    """Return the local model directory, downloading it once if needed.

    The archive is hash-verified before anything is extracted, and
    only the four files VYRON loads are written, under fixed names,
    so a hostile archive cannot write outside the model directory.
    """
    directory = model_dir_for(data_dir)
    if model_ready(data_dir):
        _write_keywords(directory)
        return directory
    if on_status is not None:
        on_status(
            "Downloading the local wake-word model (about 17 MB, "
            "one time only)..."
        )
    try:
        archive = downloader(MODEL_URL)
    except Exception:
        raise WakeWordError(
            "I could not download the wake-word model. Check your "
            "internet connection and turn the wake word on again. "
            "Push-to-talk (Speak / F9) still works."
        ) from None
    if hashlib.sha256(archive).hexdigest() != MODEL_SHA256:
        raise WakeWordError(
            "The downloaded wake-word model did not pass its "
            "integrity check, so I discarded it. Please try turning "
            "the wake word on again. Push-to-talk (Speak / F9) "
            "still works."
        )
    try:
        extracted: dict[str, bytes] = {}
        with tarfile.open(fileobj=io.BytesIO(archive), mode="r:bz2") as tar:
            for member in tar.getmembers():
                name = Path(member.name).name
                if name in _MODEL_FILES and member.isfile():
                    handle = tar.extractfile(member)
                    if handle is not None:
                        extracted[name] = handle.read()
    except Exception:
        raise WakeWordError(
            "The wake-word model archive could not be read. Please "
            "try turning the wake word on again. Push-to-talk "
            "(Speak / F9) still works."
        ) from None
    missing = [name for name in _MODEL_FILES if name not in extracted]
    if missing:
        raise WakeWordError(
            "The wake-word model archive was incomplete. Please try "
            "turning the wake word on again. Push-to-talk (Speak / "
            "F9) still works."
        )
    directory.mkdir(parents=True, exist_ok=True)
    for name, data in extracted.items():
        (directory / name).write_bytes(data)
    _write_keywords(directory)
    return directory


def _write_keywords(directory: Path) -> None:
    (directory / "keywords.txt").write_text(
        "\n".join(KEYWORD_LINES) + "\n", encoding="utf-8"
    )


def pcm16_to_floats(pcm: bytes) -> list[float]:
    """Mono 16-bit PCM bytes -> float samples in [-1, 1]."""
    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) - (len(pcm) % 2)])
    return [value / 32768.0 for value in samples]


class SherpaWakeWordDetector:
    """Streaming local keyword spotter over the microphone.

    Audio flows microphone -> queue -> spotter on a worker thread and
    is discarded immediately. ``spotter_factory`` and
    ``stream_factory`` are seams for tests; the defaults build the
    real sherpa-onnx spotter and a sounddevice input stream.
    """

    def __init__(
        self,
        data_dir: Path,
        spotter_factory: Optional[Callable[[Path], object]] = None,
        stream_factory: Optional[Callable[[Callable], object]] = None,
        downloader: Callable[[str], bytes] = _download,
        on_status: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._data_dir = Path(data_dir)
        self._spotter_factory = spotter_factory
        self._stream_factory = stream_factory
        self._downloader = downloader
        self.on_status = on_status
        self._running = False
        self._stop_event = threading.Event()
        self._queue: "queue.Queue[bytes]" = queue.Queue(maxsize=64)
        self._worker: Optional[threading.Thread] = None
        self._stream = None
        self._spotter = None
        self._spotter_stream = None
        self._on_detected: Callable[[], None] = lambda: None

    @property
    def is_running(self) -> bool:
        return self._running

    def availability(self) -> tuple[bool, str]:
        """(ready, plain reason) without opening the microphone."""
        if self._spotter_factory is None:
            try:
                import sherpa_onnx  # noqa: F401
            except Exception:
                return False, _INSTALL_FIX
        if self._stream_factory is None:
            try:
                import sounddevice  # noqa: F401
            except Exception:
                return False, _INSTALL_FIX
        if not model_ready(self._data_dir):
            return True, (
                "Wake word ready to enable; the local model "
                "(about 17 MB) downloads once on first use."
            )
        return True, "Wake word ready."

    # -- lifecycle ---------------------------------------------------------

    def start(self, on_detected: Callable[[], None]) -> None:
        if self._running:
            return
        ready, reason = self.availability()
        if not ready:
            raise WakeWordError(reason)
        directory = ensure_model(
            self._data_dir,
            downloader=self._downloader,
            on_status=self.on_status,
        )
        try:
            self._spotter = (
                self._spotter_factory(directory)
                if self._spotter_factory is not None
                else self._build_spotter(directory)
            )
            self._spotter_stream = self._spotter.create_stream()
        except WakeWordError:
            raise
        except Exception:
            raise WakeWordError(
                "I could not start the local wake-word engine. "
                "Push-to-talk (Speak / F9) still works."
            ) from None
        self._on_detected = on_detected
        self._stop_event.clear()
        # Drop any audio queued by a previous session: standby audio
        # is never kept.
        self._drain_queue()
        try:
            self._stream = (
                self._stream_factory(self._audio_callback)
                if self._stream_factory is not None
                else self._open_microphone()
            )
            self._stream.start()
        except WakeWordError:
            raise
        except Exception:
            self._stream = None
            raise WakeWordError(
                "I could not open the microphone for wake-word "
                "listening. Check that a microphone is connected "
                "and that Windows allows desktop apps to use it "
                "(Settings > Privacy & security > Microphone). "
                "Push-to-talk (Speak / F9) still works."
            ) from None
        self._running = True
        self._worker = threading.Thread(
            target=self._worker_loop, name="vyron-wake-word", daemon=True
        )
        self._worker.start()

    def stop(self) -> None:
        self._running = False
        self._stop_event.set()
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
        worker, self._worker = self._worker, None
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=2.0)
        # Discard queued standby audio.
        self._drain_queue()

    def _drain_queue(self) -> None:
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                return

    # -- audio path ----------------------------------------------------------

    def _audio_callback(self, indata, frames, time_info, status) -> None:
        # Runs on PortAudio's thread: copy bytes, never block, and
        # never let an exception escape into the audio callback. If
        # the spotter falls behind, drop the oldest chunk rather
        # than growing memory with standby audio.
        try:
            chunk = bytes(indata)
        except Exception:
            return
        try:
            self._queue.put_nowait(chunk)
        except queue.Full:
            try:
                self._queue.get_nowait()
                self._queue.put_nowait(chunk)
            except Exception:
                pass

    def _worker_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                chunk = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                detected = self.process_pcm(chunk)
            except Exception:
                detected = None
            if detected and not self._stop_event.is_set():
                try:
                    self._on_detected()
                except Exception:
                    pass

    def process_pcm(self, pcm: bytes) -> Optional[str]:
        """Feed one PCM chunk to the spotter; return the keyword hit."""
        spotter, stream = self._spotter, self._spotter_stream
        if spotter is None or stream is None:
            return None
        stream.accept_waveform(SAMPLE_RATE, pcm16_to_floats(pcm))
        hit: Optional[str] = None
        while spotter.is_ready(stream):
            spotter.decode_stream(stream)
            result = spotter.get_result(stream)
            if result:
                hit = str(result)
                spotter.reset_stream(stream)
        return hit

    # -- real backends (lazy imports; never at module load) ------------------

    @staticmethod
    def _build_spotter(directory: Path):
        import sherpa_onnx

        return sherpa_onnx.KeywordSpotter(
            tokens=str(directory / "tokens.txt"),
            encoder=str(
                directory
                / "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx"
            ),
            decoder=str(
                directory / "decoder-epoch-12-avg-2-chunk-16-left-64.onnx"
            ),
            joiner=str(
                directory
                / "joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx"
            ),
            keywords_file=str(directory / "keywords.txt"),
            num_threads=2,
        )

    def _open_microphone(self):
        import sounddevice

        return sounddevice.RawInputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="int16",
            blocksize=1600,  # 100 ms chunks
            callback=self._audio_callback,
        )
