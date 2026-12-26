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

Alpha 0.11.1 deep-fix: the microphone opens through the shared
sample-rate fallback helper (many Windows devices reject 16 kHz),
the model download reports progress with a stall timeout and one
retry, and repeated audio-processing failures stop the detector
with an honest error instead of leaving a deaf, spinning orb.

The model archive (~17 MB) is downloaded once, on first enable, from
the sherpa-onnx GitHub release, verified against a pinned SHA-256,
and extracted (only the int8 files VYRON needs) into the per-user
data directory. After that, wake detection is fully offline.
"""

from __future__ import annotations

import array
import hashlib
import inspect
import io
import queue
import tarfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Optional, Protocol

from vyron.voice.audio import MicOpenError, open_microphone, pcm_rms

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
# Alpha 0.12 lowered this to #0.15 and added a bare "VYRON"
# keyword; on a real laptop that false-woke constantly, keeping
# VYRON stuck in recording windows and swallowing real commands
# (0.12.1 regression fix). Back near the proven 0.11.x setting,
# "hey" required, 30 ms chunks keep it feeling instant.
KEYWORD_LINES = (
    "▁HE Y ▁ V Y RO N :2.2 #0.18 @HEY_VYRON",
    "▁HE Y ▁VI RA N :2.2 #0.18 @HEY_VIRAN",
    "▁HE Y ▁VI RO N :2.2 #0.18 @HEY_VIRON",
    "▁HE Y ▁BY RO N :2.0 #0.20 @HEY_BYRON",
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


def _download(
    url: str,
    timeout: float = 60.0,
    on_progress: Optional[Callable[[int, int], None]] = None,
    opener: Optional[Callable] = None,
) -> bytes:
    """Download in chunks with a stall timeout and progress.

    ``timeout`` is the per-read socket timeout: if no bytes arrive
    for that long the download is treated as stalled and fails,
    instead of hanging for minutes behind a spinning orb (the
    Alpha 0.11 behaviour: one blocking 17 MB read, no progress).
    ``on_progress(downloaded, total)`` fires as chunks arrive;
    total is 0 when the server sends no Content-Length.
    """
    request = urllib.request.Request(
        url, headers={"User-Agent": "VYRON wake-word model download"}
    )
    open_url = opener or urllib.request.urlopen
    chunks: list[bytes] = []
    downloaded = 0
    with open_url(request, timeout=timeout) as response:
        try:
            total = int(response.headers.get("Content-Length") or 0)
        except Exception:
            total = 0
        while True:
            chunk = response.read(65536)
            if not chunk:
                break
            chunks.append(chunk)
            downloaded += len(chunk)
            if on_progress is not None:
                try:
                    on_progress(downloaded, total)
                except Exception:
                    pass
    return b"".join(chunks)


def _call_downloader(downloader, url, on_progress, stall_timeout):
    """Call a downloader, passing progress/timeout when supported.

    Test fakes historically accept just ``(url)``; the real
    :func:`_download` accepts ``(url, timeout, on_progress)``.
    """
    try:
        params = list(inspect.signature(downloader).parameters.values())
    except (TypeError, ValueError):
        params = []
    positional = [
        p for p in params
        if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
    ]
    names = {p.name for p in params}
    kwargs = {}
    if "on_progress" in names:
        kwargs["on_progress"] = on_progress
    if "timeout" in names:
        kwargs["timeout"] = stall_timeout
    if kwargs:
        return downloader(url, **kwargs)
    if len(positional) >= 2 or any(
        p.kind == p.VAR_POSITIONAL for p in params
    ):
        return downloader(url, on_progress)
    return downloader(url)


def _download_failure_reason(exc: Exception) -> str:
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code}"
    if isinstance(exc, (TimeoutError,)):
        return "the connection stalled"
    reason = getattr(exc, "reason", None)
    if isinstance(reason, TimeoutError):
        return "the connection stalled"
    text = " ".join(str(reason or exc).split())[:100]
    return text or type(exc).__name__


def ensure_model(
    data_dir: Path,
    downloader: Callable = _download,
    on_status: Optional[Callable[[str], None]] = None,
    stall_timeout: float = 60.0,
    attempts: int = 2,
) -> Path:
    """Return the local model directory, downloading it once if needed.

    The archive is hash-verified before anything is extracted, and
    only the four files VYRON loads are written, under fixed names,
    so a hostile archive cannot write outside the model directory.
    Download progress is reported through ``on_status`` as a
    percentage, a stalled connection fails after ``stall_timeout``
    seconds without data, and one automatic retry is made before
    giving up with an honest message.
    """
    directory = model_dir_for(data_dir)
    if model_ready(data_dir):
        _write_keywords(directory)
        return directory

    def status(message: str) -> None:
        if on_status is not None:
            try:
                on_status(message)
            except Exception:
                pass

    last_percent = [-10]

    def on_progress(downloaded: int, total: int) -> None:
        if total > 0:
            percent = int(downloaded * 100 / total)
            if percent >= last_percent[0] + 5 or percent >= 100:
                last_percent[0] = percent
                status(
                    "Downloading the local wake-word model: "
                    f"{percent}% ({downloaded / 1048576:.1f} of "
                    f"{total / 1048576:.1f} MB, one time only)..."
                )
        elif downloaded and downloaded % (2 * 1048576) < 65536:
            status(
                "Downloading the local wake-word model: "
                f"{downloaded / 1048576:.1f} MB so far..."
            )

    archive: Optional[bytes] = None
    last_error: Optional[Exception] = None
    for attempt in range(1, max(1, attempts) + 1):
        status(
            "Downloading the local wake-word model (about 17 MB, "
            "one time only)..."
            if attempt == 1
            else "Download interrupted; retrying once..."
        )
        last_percent[0] = -10
        try:
            archive = _call_downloader(
                downloader, MODEL_URL, on_progress, stall_timeout
            )
            break
        except Exception as exc:  # network, stall, HTTP, ...
            last_error = exc
            archive = None
    if archive is None:
        reason = (
            _download_failure_reason(last_error)
            if last_error is not None else "unknown error"
        )
        raise WakeWordError(
            "I could not download the wake-word model "
            f"({reason}). Check your internet connection and turn "
            "the wake word on again. Push-to-talk (Speak / F9) "
            "still works."
        )
    status("Wake-word model downloaded; verifying it...")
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
    status("Wake-word model ready.")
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
        downloader: Callable = _download,
        on_status: Optional[Callable[[str], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
        sounddevice_module=None,
        max_consecutive_errors: int = 10,
    ) -> None:
        self._data_dir = Path(data_dir)
        self._spotter_factory = spotter_factory
        self._stream_factory = stream_factory
        self._downloader = downloader
        self.on_status = on_status
        # Called (worker thread) when listening stops by itself
        # after repeated audio-processing failures, so the UI can
        # show the reason instead of spinning forever.
        self.on_error = on_error
        self._sd_module = sounddevice_module
        self._max_consecutive_errors = max(1, int(max_consecutive_errors))
        self.open_result = None
        self._recent_rms = 0.0
        self._last_audio_at: Optional[float] = None
        self._chunks_received = 0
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
        if self._stream_factory is None and self._sd_module is None:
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
            if self._stream_factory is not None:
                self._stream = self._stream_factory(
                    self._audio_callback
                )
                self._stream.start()
            else:
                # Shared fallback helper: 16 kHz first, then the
                # device native rate resampled to 16 kHz. The
                # returned stream is already started.
                self._stream = self._open_microphone()
        except WakeWordError:
            self._stream = None
            raise
        except MicOpenError as exc:
            self._stream = None
            raise WakeWordError(
                "I could not open the microphone for wake-word "
                f"listening at any sample rate ({exc}). Check "
                "that a microphone is connected, set as the "
                "Windows default input device, and that Windows "
                "allows desktop apps to use it (Settings > "
                "Privacy & security > Microphone). Run "
                "'.venv\\Scripts\\python.exe -m "
                "vyron.voice_check' for a full diagnosis. "
                "Push-to-talk (Speak / F9) still works."
            ) from None
        except Exception:
            self._stream = None
            raise WakeWordError(
                "I could not open the microphone for wake-word "
                "listening. Check that a microphone is connected "
                "and that Windows allows desktop apps to use it "
                "(Settings > Privacy & security > Microphone). "
                "Push-to-talk (Speak / F9) still works."
            ) from None
        self._recent_rms = 0.0
        self._chunks_received = 0
        self._last_audio_at = None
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
        self._recent_rms = pcm_rms(chunk)
        self._last_audio_at = time.monotonic()
        self._chunks_received += 1
        try:
            self._queue.put_nowait(chunk)
        except queue.Full:
            try:
                self._queue.get_nowait()
                self._queue.put_nowait(chunk)
            except Exception:
                pass

    def recent_rms(self) -> float:
        """RMS level of the latest standby audio chunk (UI meter)."""
        return self._recent_rms if self._running else 0.0

    @property
    def chunks_received(self) -> int:
        return self._chunks_received

    def _worker_loop(self) -> None:
        # Alpha 0.11 swallowed every processing exception forever:
        # the thread stayed alive but deaf, orb pulsing, nothing
        # ever heard and no error shown. Now repeated failures
        # stop the detector and report honestly.
        consecutive_errors = 0
        last_error: Optional[Exception] = None
        while not self._stop_event.is_set():
            try:
                chunk = self._queue.get(timeout=0.05)
            except queue.Empty:
                continue
            try:
                detected = self.process_pcm(chunk)
                consecutive_errors = 0
            except Exception as exc:
                detected = None
                consecutive_errors += 1
                last_error = exc
                if consecutive_errors >= self._max_consecutive_errors:
                    self._fail_from_worker(last_error)
                    return
            if detected and not self._stop_event.is_set():
                try:
                    self._on_detected()
                except Exception:
                    pass

    def _fail_from_worker(self, error: Optional[Exception]) -> None:
        detail = (
            f"{type(error).__name__}: "
            + " ".join(str(error).split())[:100]
            if error is not None else "unknown error"
        )
        message = (
            "Wake-word listening stopped because audio processing "
            f"kept failing ({detail}). Push-to-talk (Speak / F9) "
            "still works. Run '.venv\\Scripts\\python.exe -m "
            "vyron.voice_check' and share its output, or turn the "
            "wake word on again to retry."
        )
        self.stop()
        callback = self.on_error or self.on_status
        if callback is not None:
            try:
                callback(message)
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
        if self._sd_module is not None:
            sd = self._sd_module
        else:
            import sounddevice as sd

        from vyron.voice.mic_select import load_choice, resolve_choice

        choice = resolve_choice(sd, load_choice(self._data_dir))
        result = open_microphone(
            sd,
            self._audio_callback,
            target_rate=SAMPLE_RATE,
            device_index=choice.device_index if choice else None,
            device_name=choice.device_name if choice else None,
            channel=choice.channel if choice else None,
            # Alpha 0.12: 30 ms chunks (was 100 ms) so detection
            # reacts almost as soon as the phrase ends.
            blocksize_ms=30,
        )
        self.open_result = result
        return result.stream
