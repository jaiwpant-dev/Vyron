"""VYRON entry point: build the core, build the UI, wire them together."""

from __future__ import annotations

import sys

from vyron.brain.planner import BrainPlanner
from vyron.brain.providers import (
    ChatProvider, GeminiProvider, GroqProvider, NvidiaProvider,
)
from vyron.config.secrets import get_secret
from vyron.config.settings import Settings
from vyron.core.confirmation import ConfirmationBroker
from vyron.core.engine import VyronEngine
from vyron.storage.db import Database
from vyron.storage.repositories import (
    ChatRepository,
    PreferenceRepository,
    TaskRepository,
)
from vyron.tools.builtin import (
    HELP_TEXT_NO_BRAIN,
    HELP_TEXT_WITH_BRAIN,
    build_default_registry,
)


def build_providers(settings: Settings) -> list[ChatProvider]:
    """Configured brain providers, in order. Missing keys are skipped.

    Keys come from the environment/.env only and are never logged.
    With no keys the list is empty and VYRON runs on built-in commands.
    """
    available: dict[str, ChatProvider] = {}
    gemini_key = get_secret("GEMINI_API_KEY")
    if gemini_key:
        available["gemini"] = GeminiProvider(
            gemini_key,
            settings.gemini_model,
            timeout_seconds=settings.brain_timeout_seconds,
        )
    groq_key = get_secret("GROQ_API_KEY")
    if groq_key:
        available["groq"] = GroqProvider(
            groq_key,
            settings.groq_model,
            timeout_seconds=settings.brain_timeout_seconds,
        )
    nvidia_key = get_secret("NVIDIA_API_KEY")
    if nvidia_key:
        available["nvidia"] = NvidiaProvider(
            nvidia_key,
            settings.nvidia_model,
            timeout_seconds=settings.brain_timeout_seconds,
        )
    providers: list[ChatProvider] = []
    for name in settings.brain_providers.split(","):
        provider = available.pop(name.strip().lower(), None)
        if provider is not None:
            providers.append(provider)
    providers.extend(available.values())  # any configured but unlisted
    return providers


def build_engine(settings: Settings | None = None) -> VyronEngine:
    """Build a fully wired engine (also used by tests and future CLI)."""
    settings = settings or Settings.from_env()
    repository: TaskRepository | None = None
    chat_repository: ChatRepository | None = None
    preference_repository: PreferenceRepository | None = None
    if settings.history_enabled:
        try:
            database = Database(settings.database_path)
            repository = TaskRepository(database)
            chat_repository = ChatRepository(database)
            preference_repository = PreferenceRepository(database)
        except Exception:
            # A corrupt or unwritable history database must never
            # stop VYRON from starting: run without history instead.
            # The error text is not shown (it may contain local
            # paths); commands, voice, and confirmation all still work.
            print(
                "VYRON: task history is unavailable (the local "
                "history database could not be opened); continuing "
                "without history.",
                file=sys.stderr,
            )
            repository = None
            chat_repository = None
            preference_repository = None

    engine_holder: dict[str, VyronEngine] = {}

    def status_provider() -> str:
        engine = engine_holder.get("engine")
        return engine.status_summary() if engine else "VYRON core is running."

    providers = build_providers(settings)

    def help_provider() -> str:
        return HELP_TEXT_WITH_BRAIN if providers else HELP_TEXT_NO_BRAIN

    # One broker shared by confirmation-gated tools, the runner, the
    # engine, and the UI confirmation panel.
    broker = ConfirmationBroker()
    registry = build_default_registry(
        status_provider=status_provider,
        help_provider=help_provider,
        confirmation_broker=broker,
    )
    def persisted_context():
        if chat_repository is None:
            return []
        conversations = chat_repository.list_conversations(limit=1)
        if not conversations:
            return []
        return chat_repository.list_messages(conversations[0]["id"])

    planner = BrainPlanner(
        registry, providers, context_provider=persisted_context
    )

    def on_task_change(task) -> None:
        if repository is not None:
            repository.save_task(task)

    engine = VyronEngine(
        registry,
        planner=planner,
        on_task_change=on_task_change,
        brain_status=planner.status_text,
        confirmation_broker=broker,
    )
    engine_holder["engine"] = engine
    # Local chat history for the UI sidebar (same database).
    engine.chat_repository = chat_repository
    engine.task_repository = repository
    engine.preference_repository = preference_repository
    if repository is not None:
        engine.bus.subscribe(repository.save_event)
    return engine


def main(argv: list[str] | None = None) -> int:
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        print(
            "VYRON could not start: PySide6 is not installed. Run "
            "'pip install -r requirements.txt' in the VYRON folder "
            "(with the project virtual environment active), then "
            "start VYRON again.",
            file=sys.stderr,
        )
        return 1

    from vyron.app.main_window import MainWindow

    def _excepthook(exc_type, exc, tb):
        # Never die silently: print a pasteable line. The window
        # may survive callback errors; startup errors show here.
        print(
            f"VYRON error: {exc_type.__name__}: {exc}. "
            "Run '.venv\\Scripts\\python.exe -m vyron.self_check' "
            "and paste its output.",
            file=sys.stderr,
        )

    sys.excepthook = _excepthook

    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName("VYRON")
    from vyron.app.theme import THEME

    app.setStyleSheet(THEME.stylesheet())
    settings = Settings.from_env()
    engine = build_engine(settings)
    from vyron.voice.controller import build_default_voice_controller

    window = MainWindow(
        engine, voice_controller=build_default_voice_controller(settings)
    )
    window.show()
    exit_code = app.exec()
    engine.shutdown()
    # Close the controlled browser cleanly so its profile is saved.
    from vyron.tools.browser_control import close_default_browser_session

    close_default_browser_session()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
