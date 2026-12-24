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
