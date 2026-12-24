"""VYRON entry point: build the core, build the UI, wire them together."""

from __future__ import annotations

import sys

from vyron.config.settings import Settings
from vyron.core.engine import VyronEngine
from vyron.storage.db import Database
from vyron.storage.repositories import TaskRepository
from vyron.tools.builtin import build_default_registry


def build_engine(settings: Settings | None = None) -> VyronEngine:
    """Build a fully wired engine (also used by tests and future CLI)."""
    settings = settings or Settings.from_env()
    repository: TaskRepository | None = None
    if settings.history_enabled:
        repository = TaskRepository(Database(settings.database_path))

    engine_holder: dict[str, VyronEngine] = {}

    def status_provider() -> str:
        engine = engine_holder.get("engine")
        return engine.status_summary() if engine else "VYRON core is running."

    registry = build_default_registry(status_provider=status_provider)

    def on_task_change(task) -> None:
        if repository is not None:
            repository.save_task(task)

    engine = VyronEngine(registry, on_task_change=on_task_change)
    engine_holder["engine"] = engine
    if repository is not None:
        engine.bus.subscribe(repository.save_event)
    return engine


def main(argv: list[str] | None = None) -> int:
    from PySide6.QtWidgets import QApplication

    from vyron.app.main_window import MainWindow

    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName("VYRON")
    from vyron.app.theme import THEME

    app.setStyleSheet(THEME.stylesheet())
    engine = build_engine()
    window = MainWindow(engine)
    window.show()
    exit_code = app.exec()
    engine.shutdown()
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
