"""SQLite setup and migrations. Local only; no secrets are stored."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Union

_MIGRATIONS: list[str] = [
    """
    CREATE TABLE IF NOT EXISTS tasks (
        id TEXT PRIMARY KEY,
        original_request TEXT NOT NULL,
        interpreted_intent TEXT NOT NULL DEFAULT '',
        language TEXT NOT NULL DEFAULT 'en',
        status TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        result_summary TEXT NOT NULL DEFAULT '',
        verification_result TEXT NOT NULL DEFAULT 'not_applicable'
    );
    CREATE TABLE IF NOT EXISTS plan_steps (
        id TEXT PRIMARY KEY,
        task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
        position INTEGER NOT NULL,
        description TEXT NOT NULL,
        tool_name TEXT NOT NULL,
        arguments_json TEXT NOT NULL DEFAULT '{}',
        status TEXT NOT NULL,
        risk_tier INTEGER NOT NULL DEFAULT 0,
        requires_confirmation INTEGER NOT NULL DEFAULT 0,
        cancellable INTEGER NOT NULL DEFAULT 1,
        output_summary TEXT NOT NULL DEFAULT '',
        error TEXT NOT NULL DEFAULT '',
        verification TEXT NOT NULL DEFAULT 'not_applicable'
    );
    CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        task_id TEXT,
        step_id TEXT,
        type TEXT NOT NULL,
        message TEXT NOT NULL DEFAULT '',
        timestamp TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS preferences (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    """,
    # Alpha 0.14.1: local chat history (conversations + messages).
    """
    CREATE TABLE IF NOT EXISTS conversations (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL DEFAULT 'New chat',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS chat_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        conversation_id TEXT NOT NULL
            REFERENCES conversations(id) ON DELETE CASCADE,
        role TEXT NOT NULL,
        text TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_chat_messages_conversation
        ON chat_messages(conversation_id, id);
    """,
    # Alpha 0.15: archived conversations (History page).
    """
    ALTER TABLE conversations ADD COLUMN archived INTEGER NOT NULL DEFAULT 0;
    """,
]


class Database:
    """Thread-safe SQLite wrapper with WAL mode and versioned migrations."""

    def __init__(self, path: Union[str, Path] = ":memory:") -> None:
        self._path = str(path)
        if self._path != ":memory:":
            Path(self._path).parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(self._path, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._connection.execute("PRAGMA journal_mode=WAL")
            self._connection.execute("PRAGMA foreign_keys=ON")
            self._migrate()

    def _migrate(self) -> None:
        version = self._connection.execute("PRAGMA user_version").fetchone()[0]
        for index, migration in enumerate(_MIGRATIONS):
            if version <= index:
                self._connection.executescript(migration)
                self._connection.execute(f"PRAGMA user_version={index + 1}")
        self._connection.commit()

    @property
    def connection(self) -> sqlite3.Connection:
        return self._connection

    @property
    def lock(self) -> threading.Lock:
        return self._lock

    def close(self) -> None:
        with self._lock:
            self._connection.close()
