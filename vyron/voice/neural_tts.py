"""Neural TTS via Microsoft Edge voices (Alpha 0.13.1).

Why: the built-in Windows SAPI voice is an English voice reading
Roman Hinglish, so pronunciation was neither proper English nor
proper Hindi. Edge neural voices fix that: hi-IN for Hindi/Hinglish
replies, en-IN for English, no API key needed.

Privacy: neural synthesis is online - the short reply text (never
microphone audio, never standby audio) is sent to Microsoft's Edge
speech service. Set VYRON_TTS_ENGINE=sapi for fully offline speech.
Any failure (offline, package missing, service error) falls back to
the offline Windows SAPI voice automatically.

Hinglish replies are transliterated to Devanagari for synthesis
only (a hi-IN voice pronounces Devanagari correctly); the screen
always keeps the original Roman text. Common acks are cached on
disk so "Haan, sun raha hoon" plays instantly after first use.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable, Optional

from vyron.voice.tts import WindowsSpeechTTS, detect_language

VOICE_HINDI = "hi-IN-MadhurNeural"
VOICE_ENGLISH = "en-IN-PrabhatNeural"
_MAX_CHARS = 300

# Common Hinglish words -> Devanagari, for TTS pronunciation only.
# Unknown Roman words are left as-is: the hi-IN neural voice reads
# embedded English words acceptably (code-switching is normal).
_HINGLISH_DEVANAGARI = {
    "haan": "हाँ", "nahi": "नहीं", "nahin": "नहीं", "kya": "क्या",
    "hai": "है", "hain": "हैं", "ho": "हो", "hoon": "हूँ",
    "kaise": "कैसे", "kaisa": "कैसा", "kaisi": "कैसी",
    "haal": "हाल", "bhai": "भाई", "yaar": "यार", "tu": "तू",
    "tum": "तुम", "aap": "आप", "mera": "मेरा", "meri": "मेरी",
    "mujhe": "मुझे", "tera": "तेरा", "teri": "तेरी", "yeh": "यह",
    "ye": "ये", "woh": "वह", "wo": "वो", "bata": "बता",
    "batao": "बताओ", "bol": "बोल", "bolo": "बोलो",
    "boliye": "बोलिए", "sun": "सुन", "raha": "रहा",
    "rahi": "रही", "rahe": "रहे", "kar": "कर", "karo": "करो",
    "karna": "करना", "karke": "करके", "gaya": "गया",
    "gayi": "गई", "aaya": "आया", "aaj": "आज", "kal": "कल",
    "abhi": "अभी", "phir": "फिर", "bhi": "भी", "aur": "और",
    "lekin": "लेकिन", "kyunki": "क्योंकि", "matlab": "मतलब",
    "theek": "ठीक", "thik": "ठीक", "badhiya": "बढ़िया",
    "mast": "मस्त", "shukriya": "शुक्रिया", "dhanyavaad": "धन्यवाद",
    "namaste": "नमस्ते", "arre": "अरे", "accha": "अच्छा",
    "acha": "अच्छा", "bahut": "बहुत", "zyada": "ज़्यादा",
    "thoda": "थोड़ा", "kuch": "कुछ", "koi": "कोई",
    "sab": "सब", "sabhi": "सभी", "chal": "चल", "chalo": "चलो",
    "chalao": "चलाओ", "kholo": "खोलो", "khol": "खोल",
    "band": "बंद", "ruko": "रुको", "ruk": "रुक", "bas": "बस",
    "chup": "चुप", "samjha": "समझा", "samjhao": "समझाओ",
    "hota": "होता", "hoti": "होती", "hoga": "होगा",
    "chahiye": "चाहिए", "sakta": "सकता", "sakti": "सकती",
    "sakte": "सकते", "wala": "वाला", "wali": "वाली",
    "mein": "में", "par": "पर", "se": "से", "ko": "को",
    "ka": "का", "ki": "की", "ke": "के", "ne": "ने",
    "ek": "एक", "do": "दो", "teen": "तीन", "chaar": "चार",
    "paanch": "पाँच", "din": "दिन", "raat": "रात",
    "subah": "सुबह", "shaam": "शाम", "neend": "नींद",
    "chai": "चाय", "kaam": "काम", "baat": "बात",
    "baatcheet": "बातचीत", "sawaal": "सवाल", "jawaab": "जवाब",
    "jawab": "जवाब", "madad": "मदद", "zaroorat": "ज़रूरत",
    "dhyaan": "ध्यान", "rakhna": "रखना", "milte": "मिलते",
    "khul": "खुल", "gayaa": "गया", "ready": "रेडी",
    "full": "फुल", "wait": "वेट", "command": "कमांड",
    "vyron": "वायरन", "viron": "वायरन", "main": "मैं",
    "hum": "हम", "aapka": "आपका", "apna": "अपना",
}


def transliterate_hinglish(text: str) -> str:
    """Roman Hinglish -> Devanagari for TTS only (screen unchanged)."""
    def replace(match: re.Match) -> str:
        word = match.group(0)
        return _HINGLISH_DEVANAGARI.get(word.lower(), word)
    return re.sub(r"[A-Za-z]+", replace, text or "")


def voice_for_text(
    text: str, preferred_language: str = "auto"
) -> tuple[str, str]:
    """(voice, spoken_text): hi-IN+Devanagari for Hinglish/Hindi."""
    language = (
        preferred_language
        if preferred_language in ("hi", "en")
        else detect_language(text)
    )
    if language == "hi":
        return VOICE_HINDI, transliterate_hinglish(text)
    return VOICE_ENGLISH, text


def _default_synth(text: str, voice: str, out_path: Path) -> None:
    import edge_tts  # optional dependency, imported lazily

    async def run() -> None:
        communicate = edge_tts.Communicate(text, voice)
        await communicate.save(str(out_path))

    asyncio.run(run())


_PLAY_SCRIPT = (
    "$path = [Console]::In.ReadToEnd().Trim(); "
    "Add-Type -AssemblyName PresentationCore; "
    "$player = New-Object System.Windows.Media.MediaPlayer; "
    "$player.Open([Uri]$path); $player.Play(); "
    "Start-Sleep -Milliseconds 300; "
    "while ($player.Position -lt $player.NaturalDuration.TimeSpan) "
    "{ Start-Sleep -Milliseconds 200 }; $player.Close()"
)


class NeuralTTS:
    """Edge neural voices with cache + offline SAPI fallback."""

    def __init__(
        self,
        cache_dir: Optional[Path] = None,
        fallback=None,
        synth: Optional[Callable] = None,
        player: Optional[Callable] = None,
        platform: str = sys.platform,
        timeout_seconds: float = 12.0,
    ) -> None:
        self._cache_dir = Path(cache_dir) if cache_dir else None
        self._fallback = fallback if fallback is not None else WindowsSpeechTTS()
        self._synth = synth or _default_synth
        self._player = player  # callable(path)->process-like or None
        self._platform = platform
        self._timeout = timeout_seconds
        self._process = None
        self._speaking = False
        self._lock = threading.Lock()
        self.last_voice: Optional[str] = None
        self.preferred_language = "auto"
        self.last_spoken_text: Optional[str] = None

    @property
    def available(self) -> bool:
        return True  # fallback covers every failure

    def set_preferred_language(self, language: str) -> None:
        if language in ("auto", "hi", "en"):
            self.preferred_language = language

    @property
    def is_speaking(self) -> bool:
        if self._process is not None:
            return self._process.poll() is None
        if self._speaking:
            return True
        return bool(getattr(self._fallback, "is_speaking", False))

    def _cache_path(self, voice: str, spoken: str) -> Optional[Path]:
        if self._cache_dir is None:
            return None
        digest = hashlib.sha256(
            f"{voice}\n{spoken}".encode("utf-8")
        ).hexdigest()[:24]
        return self._cache_dir / f"{digest}.mp3"

    def _synthesise(self, voice: str, spoken: str) -> Optional[Path]:
        path = self._cache_path(voice, spoken)
        if path is not None and path.exists() and path.stat().st_size > 0:
            return path
        if path is None:
            import tempfile
            fd, name = tempfile.mkstemp(suffix=".mp3", prefix="vyron-tts-")
            os.close(fd)
            path = Path(name)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
        # Synthesis with a hard timeout on a daemon thread: a hung
        # network call must never hang speech; fallback speaks.
        error: list[Exception] = []

        def run() -> None:
            try:
                self._synth(spoken, voice, path)
            except Exception as exc:  # offline/package/service
                error.append(exc)

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        worker.join(self._timeout)
        if worker.is_alive() or error or not path.exists() \
                or path.stat().st_size == 0:
            return None
        return path

    def _play(self, path: Path) -> bool:
        if self._player is not None:
            self._process = self._player(path)
            return self._process is not None
        if self._platform != "win32":
            return False
        kwargs: dict = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            process = subprocess.Popen(
                ["powershell.exe", "-NoProfile", "-NonInteractive",
                 "-Command", _PLAY_SCRIPT], **kwargs)
            process.stdin.write(str(path).encode("utf-8"))
            process.stdin.close()
        except OSError:
            return False
        self._process = process
        return True

    def speak(self, text: str) -> bool:
        text = " ".join((text or "").split()).strip()[:_MAX_CHARS]
        if not text:
            return False
        self.stop()
        voice, spoken = voice_for_text(text, self.preferred_language)
        self.last_voice = voice
        self.last_spoken_text = spoken
        with self._lock:
            self._speaking = True
        try:
            path = self._synthesise(voice, spoken)
            if path is not None and self._play(path):
                return True
        finally:
            with self._lock:
                self._speaking = False
        # Offline/package/service failure: SAPI speaks the original.
        return bool(self._fallback.speak(text))

    def warm_up(self) -> None:
        """Cache ack phrases + warm the fallback, in background."""
        warm = getattr(self._fallback, "warm_up", None)
        if callable(warm):
            warm()

        def run() -> None:
            for phrase in ("Haan, sun raha hoon.", "Boliye.",
                           "Ji, boliye.", "Ho gaya.",
                           "Yes, I'm listening.", "Done."):
                voice, spoken = voice_for_text(phrase)
                self._synthesise(voice, spoken)

        threading.Thread(
            target=run, name="vyron-neural-tts-warm", daemon=True
        ).start()

    def stop(self) -> None:
        process, self._process = self._process, None
        if process is not None and process.poll() is None:
            try:
                process.terminate()
            except OSError:
                pass
        stop = getattr(self._fallback, "stop", None)
        if callable(stop):
            stop()
