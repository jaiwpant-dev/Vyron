"""Chat history, fixed sidebar, window fit (Alpha 0.15)."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover
    QApplication = None  # type: ignore[assignment]

from tests.unit.test_ui_smoke import UiSmokeTests


class ChatRepositoryTests(unittest.TestCase):
    def _repo(self, path=":memory:"):
        from vyron.storage.db import Database
        from vyron.storage.repositories import ChatRepository

        return ChatRepository(Database(path))

    def test_title_from_first_message_and_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "vyron.db")
            repo = self._repo(path)
            cid = repo.create_conversation()
            repo.add_message(cid, "user", "calculator kholo please")
            repo.add_message(cid, "vyron", "Ho gaya bhai.")
            # Reopen: history survives restart.
            repo2 = self._repo(path)
            conversations = repo2.list_conversations()
            self.assertEqual(len(conversations), 1)
            self.assertEqual(
                conversations[0]["title"], "calculator kholo please"
            )
            self.assertEqual(
                repo2.list_messages(cid),
                [
                    ("user", "calculator kholo please"),
                    ("vyron", "Ho gaya bhai."),
                ],
            )

    def test_switch_delete_clear_and_redaction(self):
        repo = self._repo()
        first = repo.create_conversation()
        repo.add_message(first, "user", "pehli chat")
        second = repo.create_conversation()
        repo.add_message(second, "user", "doosri chat")
        self.assertEqual(len(repo.list_conversations()), 2)
        repo.delete_conversation(first)
        remaining = repo.list_conversations()
        self.assertEqual([c["id"] for c in remaining], [second])
        # Type/send command text is never stored.
        repo.add_message(
            second, "user", "type karo hello secret message"
        )
        stored = str(repo.list_messages(second))
        self.assertNotIn("secret message", stored)
        repo.clear_all()
        self.assertEqual(repo.list_conversations(), [])


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class ChatHistoryUiTests(UiSmokeTests):
    def test_history_sidebar_flow(self):
        window = self.window
        # Clean start: no instructional welcome clutter.
        self.assertEqual(window.chat.messages, [])
        self.assertEqual(
            window.input.placeholderText(), "Type your message..."
        )
        # Process hidden by default; confirmation lives in chat.
        self.assertFalse(window.process_panel.isVisible())

        self._submit_and_wait("status")
        self.assertEqual(window.conversation_list.count(), 1)
        first_id = window._conversation_id
        self.assertIsNotNone(first_id)
        titles = [
            window.conversation_list.item(i).text()
            for i in range(window.conversation_list.count())
        ]
        self.assertIn("status", titles)

        # New chat: clean window, history kept in sidebar.
        window.new_chat_button.click()
        self.app.processEvents()
        self.assertEqual(window.chat.messages, [])
        self._submit_and_wait("help")
        self.assertEqual(window.conversation_list.count(), 2)

        # Switch back to the first conversation.
        window.open_conversation(first_id)
        self.assertIn(("user", "status"), window.chat.messages)

        # Delete current, then clear all.
        window.delete_current_chat()
        self.assertEqual(window.conversation_list.count(), 1)
        window.clear_chat_history()
        self.assertEqual(window.conversation_list.count(), 0)
        self.assertEqual(window.chat.messages, [])

    def test_sidebar_toggle_and_window_fit(self):
        window = self.window
        self.assertTrue(window.sidebar_open)
        self.assertTrue(window.sidebar.isVisible())
        window.set_sidebar_open(False, animate=False)
        self.assertFalse(window.sidebar.isVisible())
        window.set_sidebar_open(True, animate=False)
        self.app.processEvents()
        self.assertTrue(window.sidebar_open)
        self.assertTrue(window.sidebar.isVisible())
        # Window fits the available work area; composer visible.
        from PySide6.QtGui import QGuiApplication

        available = QGuiApplication.primaryScreen().availableGeometry()
        self.assertLessEqual(window.width(), available.width())
        self.assertLessEqual(window.height(), available.height())
        self.assertTrue(window.composer.isVisible())
        self.assertLessEqual(window.minimumWidth(), 800)
        self.assertLessEqual(window.minimumHeight(), 560)


if __name__ == "__main__":
    unittest.main()
