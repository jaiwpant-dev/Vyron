"""Voice self-test diagnostic (Alpha 0.11.2).

Run from the VYRON folder:

    .venv\\Scripts\\python.exe -m vyron.voice_check
    .venv\\Scripts\\python.exe -m vyron.voice_check --quick

The output is safe to paste into a bug report: it reports whether
packages, devices, the wake-word model, and the Groq key are
present, but never prints the key value or any audio. The full
run probes every real input device (loopbacks excluded) for about
one second each while you keep speaking, measures every channel,
saves the loudest device + channel for VYRON to use, and discards
the audio. ``--quick`` skips the recording.

Exit code 0 means every core check passed; 1 means at least one
problem was found (each problem line says how to fix it).
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path
from typing import Optional

from vyron import __version__

_AUTO = object()  # sentinel: import the real package


def _import(name: str, injected):
    if injected is not _AUTO:
        return injected
    try:
        return __import__(name)
    except Exception:
        return None


def _device_lines(sd) -> tuple[list[str], bool]:
    lines: list[str] = []
    try:
        devices = list(sd.query_devices())
    except Exception as exc:
        return [f"Input devices: could not list ({type(exc).__name__})"], False
    inputs = [
        (index, device)
        for index, device in enumerate(devices)
        if int(device.get("max_input_channels", 0) or 0) >= 1
    ]
    if not inputs:
        lines.append(
            "Input devices: NONE FOUND - connect a microphone and "
            "allow desktop apps to use it (Settings > Privacy & "
            "security > Microphone)."
        )
        return lines, False
    lines.append(f"Input devices ({len(inputs)}):")
    for index, device in inputs:
        try:
            rate = int(round(float(device.get("default_samplerate", 0))))
        except Exception:
            rate = 0
        lines.append(
            f"  [{index}] {device.get('name', 'unknown')} - "
            f"{device.get('max_input_channels', '?')} channel(s), "
            f"default {rate} Hz"
        )
    try:
        default = sd.query_devices(kind="input")
    except Exception:
        default = None
    if default:
        try:
            rate = int(round(float(default.get("default_samplerate", 0))))
        except Exception:
            rate = 0
        lines.append(
            f"Default microphone: {default.get('name', 'unknown')} "
            f"({rate} Hz default)"
        )
        return lines, True
    lines.append(
        "Default microphone: NONE - set one as the Windows "
        "default input device (Settings > System > Sound)."
    )
    return lines, False


def _level_verdict(peak: float) -> tuple[str, bool]:
    if peak >= 0.01:
        return "microphone level looks healthy", True
    if peak >= 0.002:
        return (
            "microphone is very quiet - move closer or raise the "
            "Windows input volume (Settings > System > Sound)",
            False,
        )
    return (
        "microphone heard almost nothing - check it is not muted, "
        "is the Windows default input device, and that desktop "
        "apps may use it (Settings > Privacy & security > "
        "Microphone)",
        False,
    )


def build_report(
    quick: bool = False,
    seconds: float = 2.0,
    sounddevice_module=_AUTO,
    sherpa_module=_AUTO,
    environ: Optional[dict] = None,
    data_dir: Optional[Path] = None,
    platform: str = sys.platform,
    recorder_factory=None,
    sleep=time.sleep,
    emit=print,
) -> tuple[str, int]:
    """Return (report text, exit code). Seams exist for tests."""
    lines: list[str] = []
    problems: list[str] = []

    def add(line: str = "") -> None:
        lines.append(line)

    def problem(line: str) -> None:
        lines.append(line)
        problems.append(line)

    add(f"VYRON voice check ({__version__})")
    add(
        "Python: "
        f"{sys.version_info.major}.{sys.version_info.minor}."
        f"{sys.version_info.micro} on {platform}"
    )

    # -- sounddevice + devices -------------------------------------
    sd = _import("sounddevice", sounddevice_module)
    if sd is None:
        problem(
            "sounddevice: MISSING - run "
            "'.venv\\Scripts\\python.exe -m pip install -r "
            "requirements.txt' in the VYRON folder."
        )
    else:
        version = getattr(sd, "__version__", "unknown version")
        add(f"sounddevice: present ({version})")
        device_lines, devices_ok = _device_lines(sd)
        for line in device_lines:
            if devices_ok or not line.startswith(("Input", "Default")):
                add(line)
            else:
                problem(line)

    # -- microphone probe: find a device/channel that hears ------
    if quick:
        add("Microphone level test: skipped (--quick)")
    elif sd is None:
        add("Microphone level test: skipped (sounddevice missing)")
    elif recorder_factory is not None:
        # Test seam: single-recorder level test.
        recorder = recorder_factory()
        emit(
            f"Speak now for {seconds:.0f} seconds "
            "(say 'hey VYRON, calculator kholo')..."
        )
        try:
            recorder.start()
        except Exception as exc:
            problem(f"Microphone level test: FAILED - {exc}")
        else:
            opened = getattr(recorder, "open_result", None)
            if opened is not None:
                add(f"Microphone open: {opened.describe}")
            sleep(seconds)
            peak = float(getattr(recorder, "peak_rms", 0.0) or 0.0)
            try:
                recorder.stop()
            except Exception:
                pass
            verdict, level_ok = _level_verdict(peak)
            line = (
                f"Microphone level test: peak RMS {peak:.4f} - "
                f"{verdict}"
            )
            if level_ok:
                add(line)
            else:
                problem(line)
    else:
        from vyron.voice.mic_select import (
            best_choice,
            candidate_devices,
            probe_devices,
            save_choice,
        )

        candidates = candidate_devices(sd)
        if not candidates:
            problem(
                "Microphone probe: no usable input device found "
                "(loopbacks excluded). Connect a microphone and "
                "allow desktop apps to use it (Settings > "
                "Privacy & security > Microphone)."
            )
        else:
            emit(
                "Keep speaking continuously (repeat 'hey VYRON, "
                f"calculator kholo') for about "
                f"{len(candidates)} seconds while each "
                "microphone is probed..."
            )
            results = probe_devices(
                sd, seconds_each=1.0, sleep=sleep, emit=emit
            )
            for result in results:
                if result.error:
                    add(
                        f"  probe [{result.device_index}] "
                        f"{result.device_name}: could not open "
                        f"({result.error})"
                    )
                else:
                    channels = ", ".join(
                        f"ch{i} {level:.4f}"
                        for i, level in enumerate(
                            result.channel_peaks
                        )
                    )
                    add(
                        f"  probe [{result.device_index}] "
                        f"{result.device_name}: {channels}"
                    )
            choice = best_choice(results)
            if choice is None:
                loudest = results[0].peak_rms if results else 0.0
                problem(
                    "Microphone probe: every device heard almost "
                    f"nothing (loudest peak RMS {loudest:.4f}). "
                    "Check the microphone is not muted (keyboard "
                    "mic-mute key / Windows sound settings), is "
                    "enabled, and desktop apps may use it "
                    "(Settings > Privacy & security > "
                    "Microphone), then run this check again "
                    "while speaking."
                )
            else:
                verdict, level_ok = _level_verdict(choice.peak_rms)
                add(
                    f"Microphone probe: loudest is "
                    f"{choice.describe()} - {verdict}"
                )
                if not level_ok:
                    add(
                        "  (quiet but usable: VYRON applies gain "
                        "normalization to recordings)"
                    )
                try:
                    if data_dir is None:
                        from vyron.config.settings import Settings

                        save_dir = Settings.from_env(
                            load_env_file=environ is None
                        ).data_dir
                    else:
                        save_dir = Path(data_dir)
                    save_choice(save_dir, choice)
                    add(
                        "Saved microphone choice: VYRON will use "
                        f"{choice.device_name}, channel "
                        f"{choice.channel}. Restart VYRON to "
                        "apply."
                    )
                except Exception as exc:
                    problem(
                        "Could not save microphone choice "
                        f"({type(exc).__name__}); VYRON will keep "
                        "using the Windows default device."
                    )

    # -- Groq key (presence only, never the value) -------------------
    try:
        if environ is None:
            from vyron.config.settings import Settings

            Settings.from_env()  # loads .env like the app does
        from vyron.config.secrets import get_secret

        key_present = get_secret("GROQ_API_KEY", environ) is not None
    except Exception:
        key_present = False
    if key_present:
        add("Groq API key: present (value not shown)")
    else:
        problem(
            "Groq API key: MISSING - voice transcription needs "
            "one. Run '.venv\\Scripts\\python.exe -m "
            "vyron.setup_brain --groq' and restart VYRON."
        )

    # -- wake-word engine + model ------------------------------------
    sherpa = _import("sherpa_onnx", sherpa_module)
    if sherpa is None:
        problem(
            "sherpa-onnx (wake word): MISSING - run "
            "'.venv\\Scripts\\python.exe -m pip install -r "
            "requirements.txt'. Push-to-talk does not need it."
        )
    else:
        version = getattr(sherpa, "__version__", "unknown version")
        add(f"sherpa-onnx (wake word): present ({version})")
    try:
        from vyron.voice.wake_word import MODEL_NAME, model_ready

        if data_dir is None:
            from vyron.config.settings import Settings

            data_dir = Settings.from_env(
                load_env_file=environ is None
            ).data_dir
        if model_ready(Path(data_dir)):
            add(f"Wake-word model: downloaded ({MODEL_NAME})")
        else:
            add(
                "Wake-word model: not downloaded yet - it "
                "downloads once (about 17 MB, with progress) the "
                "first time the wake word is turned on."
            )
    except Exception:
        add("Wake-word model: could not check")

    # -- text-to-speech ----------------------------------------------
    if platform == "win32":
        add(
            "Text-to-speech: neural Edge voices hi-IN/en-IN "
            "(online, reply text to Microsoft; "
            "VYRON_TTS_ENGINE=sapi for offline), "
            "Windows SAPI fallback"
        )
        try:
            from vyron.voice.neural_tts import voice_for_text

            for sample in ("Haan bhai, main badhiya hoon. Tu bata?",
                           "All good here. How is your day going?"):
                voice, spoken = voice_for_text(sample)
                add(f"Voice sample [{voice}]: {spoken}")
        except Exception:
            pass
    else:
        add(
            f"Text-to-speech: not available on {platform} "
            "(VYRON speaks through built-in Windows voices; "
            "replies still appear on screen)"
        )

    add("")
    if problems:
        add(
            f"Result: {len(problems)} problem(s) found. Fix the "
            "lines above, then run this check again. This output "
            "is safe to paste into a bug report."
        )
        return "\n".join(lines), 1
    add(
        "Result: all core voice checks passed. If voice still "
        "misbehaves, paste this output into a bug report and say "
        "what the microphone level bar did while you spoke."
    )
    return "\n".join(lines), 0


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vyron.voice_check",
        description=(
            "VYRON voice self-test: packages, microphone, level, "
            "Groq key presence, wake-word model, and TTS. Output "
            "is safe to paste into a bug report."
        ),
    )
    parser.add_argument(
        "--quick",
        action="store_true",
        help="skip the 2-second microphone level recording",
    )
    parser.add_argument(
        "--seconds",
        type=float,
        default=2.0,
        help="microphone level test duration (default 2)",
    )
    args = parser.parse_args(argv)
    report, code = build_report(
        quick=args.quick,
        seconds=max(0.5, min(10.0, args.seconds)),
    )
    print(report)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
