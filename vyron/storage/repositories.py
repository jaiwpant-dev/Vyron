"""Persistence for tasks, steps, events, and preferences."""

from __future__ import annotations

import json
from typing import Any, Optional

from vyron.core.events import Event
from vyron.core.models import Task
from vyron.core.router import route
from vyron.storage.db import Database

# Tools whose content is local-only and must never be persisted.
_LOCAL_ONLY_TOOLS = ("read_current_page", "type_into_page", "send_message")
# Tools whose text argument / original request must never be stored.
_TEXT_TOOLS = ("type_into_page", "send_message")
_SAFE_DESCRIPTIONS = {
    "read_current_page": "Read the current browser page",
    "type_into_page": "Type a draft into the current page",
    "send_message": (
        "Send a message in the current browser chat "
        "(confirmation required)"
    ),
}


class TaskRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def save_task(self, task: Task) -> None:
        """Insert or update a task and its plan steps.

        Local-only content (page text from read_current_page, draft
        text from type_into_page, message text from send_message) is
        never persisted: it is shown in the Response/confirmation UI
        only and stays out of history, including the original
        request and step arguments. A task is also saved before its
        plan exists, so a deterministic type/send command is
        recognised from the request itself and redacted from the
        very first save; later saves overwrite the request column,
        which also redacts brain-planned type/send tasks once their
        steps are known.
        """
        local_only = any(
            step.tool_name in _LOCAL_ONLY_TOOLS
            for step in task.plan_steps
        )
        text_tool = next(
            (s.tool_name for s in task.plan_steps
             if s.tool_name in _TEXT_TOOLS),
            None,
        )
        if text_tool is None and not task.plan_steps:
            routed = route(task.original_request)
            if routed.matched and routed.tool_name in _TEXT_TOOLS:
                text_tool = routed.tool_name
        stored_request = (
            f"{text_tool} command (text not stored)"
            if text_tool is not None
            else task.original_request
        )
        stored_summary = (
            "Local-only browser action (content not stored)."
            if local_only
            else task.result_summary
        )
        with self._db.lock:
            conn = self._db.connection
            conn.execute(
                """
                INSERT INTO tasks (id, original_request, interpreted_intent,
                    language, status, created_at, updated_at, result_summary,
                    verification_result)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    original_request=excluded.original_request,
                    interpreted_intent=excluded.interpreted_intent,
                    language=excluded.language,
                    status=excluded.status,
                    updated_at=excluded.updated_at,
                    result_summary=excluded.result_summary,
                    verification_result=excluded.verification_result
                """,
                (
                    task.id,
                    stored_request,
                    task.interpreted_intent,
                    task.language,
                    task.status.value,
                    task.created_at.isoformat(),
                    task.updated_at.isoformat(),
                    stored_summary,
                    task.verification_result.value,
                ),
            )
            conn.execute("DELETE FROM plan_steps WHERE task_id=?", (task.id,))
            for position, step in enumerate(task.plan_steps):
                conn.execute(
                    """
                    INSERT INTO plan_steps (id, task_id, position, description,
                        tool_name, arguments_json, status, risk_tier,
                        requires_confirmation, cancellable, output_summary,
                        error, verification)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        step.id,
                        task.id,
                        position,
                        _SAFE_DESCRIPTIONS.get(
                            step.tool_name, step.description
                        ),
                        step.tool_name,
                        json.dumps(
                            {}
                            if step.tool_name in _TEXT_TOOLS
                            else step.arguments,
                            default=str,
                        ),
                        step.status.value,
                        int(step.risk_tier),
                        int(step.requires_confirmation),
                        int(step.cancellable),
                        "Local-only content not stored."
                        if step.tool_name in _LOCAL_ONLY_TOOLS
                        else step.output_summary,
                        step.error,
                        step.verification.value,
                    ),
                )
            conn.commit()

    def save_event(self, event: Event) -> None:
        with self._db.lock:
            self._db.connection.execute(
                "INSERT INTO events (task_id, step_id, type, message, timestamp)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    event.task_id,
                    event.step_id,
                    event.type.value,
                    event.message,
                    event.timestamp.isoformat(),
                ),
            )
            self._db.connection.commit()

    def list_tasks(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._db.lock:
            rows = self._db.connection.execute(
                "SELECT * FROM tasks ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(row) for row in rows]

    def get_task(self, task_id: str) -> Optional[dict[str, Any]]:
        with self._db.lock:
            row = self._db.connection.execute(
                "SELECT * FROM tasks WHERE id=?", (task_id,)
            ).fetchone()
            if row is None:
                return None
            steps = self._db.connection.execute(
                "SELECT * FROM plan_steps WHERE task_id=? ORDER BY position",
                (task_id,),
            ).fetchall()
        result = dict(row)
        result["plan_steps"] = [dict(step) for step in steps]
        return result

    def clear_history(self) -> None:
        """Delete all task history. Preferences are kept."""
        with self._db.lock:
            conn = self._db.connection
            conn.execute("DELETE FROM events")
            conn.execute("DELETE FROM plan_steps")
            conn.execute("DELETE FROM tasks")
            conn.commit()


class PreferenceRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    def get(self, key: str, default: Optional[str] = None) -> Optional[str]:
        with self._db.lock:
            row = self._db.connection.execute(
                "SELECT value FROM preferences WHERE key=?", (key,)
            ).fetchone()
        return row[0] if row else default

    def set(self, key: str, value: str) -> None:
        with self._db.lock:
            self._db.connection.execute(
                "INSERT INTO preferences (key, value) VALUES (?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )
            self._db.connection.commit()


class ChatRepository:
    """Local chat history: conversations and their messages.

    Stored only in the local SQLite database. The same redaction
    rules as task history apply: type/send-message command text is
    never persisted, and callers pass display text only, so attached
    file excerpts never reach storage either.
    """

    _MAX_TEXT = 12000
    _MAX_TITLE = 48

    def __init__(self, db: Database) -> None:
        self._db = db

    @staticmethod
    def _now() -> str:
        from datetime import datetime, timezone

        return datetime.now(timezone.utc).isoformat()

    @classmethod
    def _title_from(cls, text: str) -> str:
        title = " ".join(text.split())
        # Drop the attachment marker line from the title.
        title = title.split("📎")[0].strip()
        if len(title) > cls._MAX_TITLE:
            title = title[: cls._MAX_TITLE - 1].rstrip() + "…"
        return title or "New chat"

    @staticmethod
    def _redact(role: str, text: str) -> str:
        if role == "user":
            routed = route(text)
            if routed.matched and routed.tool_name in _TEXT_TOOLS:
                return f"{routed.tool_name} command (text not stored)"
        return text

    def create_conversation(self) -> str:
        import uuid

        conversation_id = uuid.uuid4().hex
        now = self._now()
        with self._db.lock:
            self._db.connection.execute(
                "INSERT INTO conversations (id, title, created_at,"
                " updated_at) VALUES (?, 'New chat', ?, ?)",
                (conversation_id, now, now),
            )
            self._db.connection.commit()
        return conversation_id

    def list_conversations(
        self, limit: int = 100, include_archived: bool = True
    ) -> list[dict[str, Any]]:
        with self._db.lock:
            rows = self._db.connection.execute(
                "SELECT c.id, c.title, c.created_at, c.updated_at,"
                " c.archived, COUNT(m.id) AS message_count,"
                " (SELECT text FROM chat_messages"
                "   WHERE conversation_id=c.id ORDER BY id DESC"
                "   LIMIT 1) AS preview"
                " FROM conversations c"
                " LEFT JOIN chat_messages m"
                "   ON m.conversation_id = c.id"
                " GROUP BY c.id"
                " HAVING message_count > 0"
                + ("" if include_archived else " AND c.archived=0")
                + " ORDER BY c.updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def rename_conversation(self, conversation_id: str, title: str) -> None:
        title = " ".join((title or "").split())[:80]
        if not title:
            return
        with self._db.lock:
            self._db.connection.execute(
                "UPDATE conversations SET title=?, updated_at=?"
                " WHERE id=?",
                (title, self._now(), conversation_id),
            )
            self._db.connection.commit()

    def set_archived(self, conversation_id: str, archived: bool) -> None:
        with self._db.lock:
            self._db.connection.execute(
                "UPDATE conversations SET archived=?, updated_at=?"
                " WHERE id=?",
                (1 if archived else 0, self._now(), conversation_id),
            )
            self._db.connection.commit()

    def list_messages(
        self, conversation_id: str
    ) -> list[tuple[str, str]]:
        with self._db.lock:
            rows = self._db.connection.execute(
                "SELECT role, text FROM chat_messages"
                " WHERE conversation_id=? ORDER BY id",
                (conversation_id,),
            ).fetchall()
        return [(row[0], row[1]) for row in rows]

    def add_message(
        self, conversation_id: str, role: str, text: str
    ) -> None:
        role = "user" if role == "user" else "vyron"
        stored = self._redact(role, (text or "").strip())[: self._MAX_TEXT]
        if not stored:
            return
        now = self._now()
        with self._db.lock:
            conn = self._db.connection
            first = conn.execute(
                "SELECT COUNT(*) FROM chat_messages"
                " WHERE conversation_id=?",
                (conversation_id,),
            ).fetchone()[0] == 0
            conn.execute(
                "INSERT INTO chat_messages"
                " (conversation_id, role, text, created_at)"
                " VALUES (?, ?, ?, ?)",
                (conversation_id, role, stored, now),
            )
            if first and role == "user":
                conn.execute(
                    "UPDATE conversations SET title=?, updated_at=?"
                    " WHERE id=?",
                    (self._title_from(stored), now, conversation_id),
                )
            else:
                conn.execute(
                    "UPDATE conversations SET updated_at=? WHERE id=?",
                    (now, conversation_id),
                )
            conn.commit()

    def delete_conversation(self, conversation_id: str) -> None:
        with self._db.lock:
            conn = self._db.connection
            conn.execute(
                "DELETE FROM chat_messages WHERE conversation_id=?",
                (conversation_id,),
            )
            conn.execute(
                "DELETE FROM conversations WHERE id=?",
                (conversation_id,),
            )
            conn.commit()

    def clear_all(self) -> None:
        """Delete every stored conversation. Preferences are kept."""
        with self._db.lock:
            conn = self._db.connection
            conn.execute("DELETE FROM chat_messages")
            conn.execute("DELETE FROM conversations")
            conn.commit()
