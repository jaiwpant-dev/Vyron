"""Pasteable self-check (Alpha 0.12.1).

Run: .venv\\Scripts\\python.exe -m vyron.self_check
Checks version, core text command path, voice wiring and wake
detector construction without opening the microphone or using any
key value. Safe to paste into a bug report.
"""
from __future__ import annotations

import platform
import sys


def main() -> int:
    from vyron import __version__

    print(f"VYRON self check ({__version__})")
    print(f"Python: {platform.python_version()} on {sys.platform}")
    problems = 0
    try:
        from vyron.config.settings import Settings
        from vyron.main import build_engine

        engine = build_engine(Settings.from_env())
        task = engine.wait_for_task(engine.submit("status batao").id, timeout=15)
        print(f"Text command path: task status {task.status.value}")
        engine.shutdown()
    except Exception as exc:  # surface, never traceback-only
        problems += 1
        print(f"Text command path: FAILED ({type(exc).__name__}: {exc})")
    try:
        from vyron.config.settings import Settings
        from vyron.voice.controller import build_default_voice_controller

        controller = build_default_voice_controller(Settings.from_env())
        ready, line = controller.voice_status()
        print(f"Voice: {'ready' if ready else 'not ready'} - {line}")
        print(f"Wake detector built: {controller.wake_available}")
        controller.shutdown()
    except Exception as exc:
        problems += 1
        print(f"Voice wiring: FAILED ({type(exc).__name__}: {exc})")
    try:
        import PySide6

        print(f"PySide6: present ({PySide6.__version__})")
    except Exception:
        problems += 1
        print("PySide6: MISSING - run the .venv pip install command")
    print(
        "Result: all checks passed."
        if not problems
        else f"Result: {problems} problem(s). Paste this output."
    )
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
