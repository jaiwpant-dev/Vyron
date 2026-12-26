"""Alpha 0.15 UI specification: shell, pages, persistence."""

from __future__ import annotations

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover
    QApplication = None  # type: ignore[assignment]

from tests.unit.test_ui_smoke import UiSmokeTests


class ThemeAndGreetingTests(unittest.TestCase):
    def test_light_tokens_and_greeting(self):
        from vyron.app.pages import greeting_for_hour
        from vyron.app.theme import DARK_THEME, LIGHT_THEME

        self.assertEqual(LIGHT_THEME.background, "#F7F7FF")
        self.assertEqual(LIGHT_THEME.surface_muted, "#F0EFFF")
        self.assertEqual(LIGHT_THEME.text, "#171333")
        self.assertEqual(LIGHT_THEME.accent, "#7138F5")
        self.assertEqual(LIGHT_THEME.accent_blue, "#438BFF")
        self.assertNotEqual(DARK_THEME.background, LIGHT_THEME.background)
        self.assertEqual(greeting_for_hour(9), "Good morning")
        self.assertEqual(greeting_for_hour(14), "Good afternoon")
        self.assertEqual(greeting_for_hour(20), "Good evening")


class ChatRepositoryArchiveTests(unittest.TestCase):
    def test_rename_archive_preview(self):
        from vyron.storage.db import Database
        from vyron.storage.repositories import ChatRepository

        repo = ChatRepository(Database(":memory:"))
        cid = repo.create_conversation()
        repo.add_message(cid, "user", "pehli chat")
        repo.add_message(cid, "vyron", "jawab")
        repo.rename_conversation(cid, "Meri chat")
        conversation = repo.list_conversations()[0]
        self.assertEqual(conversation["title"], "Meri chat")
        self.assertEqual(conversation["preview"], "jawab")
        self.assertFalse(conversation["archived"])
        repo.set_archived(cid, True)
        self.assertTrue(repo.list_conversations()[0]["archived"])
        self.assertEqual(
            repo.list_conversations(include_archived=False), []
        )


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class UiSpecTests(UiSmokeTests):
    def test_shell_welcome_and_quick_action(self):
        window = self.window
        self.assertEqual(window.current_page, "chat")
        self.assertTrue(window.sidebar.isVisible())
        self.assertEqual(
            set(window.nav_buttons),
            {"chat", "tasks", "history", "settings"},
        )
        self.assertIn("Ready to assist", window.ready_label.text())
        self.assertFalse(window.model_combo.isEnabled())
        self.assertIn("placeholder", window.model_combo.currentText())
        # Welcome state: prominent orb + greeting + quick actions.
        self.assertIs(
            window._chat_stack.currentWidget(), window.welcome
        )
        self.assertEqual(len(window.welcome.quick_buttons), 4)
        window.welcome.quick_buttons[3].click()
        self.app.processEvents()
        self.assertEqual(window.input.text(), "Search the web for: ")
        window.input.clear()
        # Mode pills start inactive (truthful state).
        for label in window.mode_labels.values():
            self.assertEqual(label.objectName(), "modePill")
        window._set_state_text("Working on it…")
        self.assertEqual(
            window.mode_labels["Execute"].objectName(),
            "modePillActive",
        )
        window._set_state_text("Standby")

    def test_pages_tasks_history_settings_and_persistence(self):
        window = self.window
        self._submit_and_wait("status")
        # Conversation state replaces welcome.
        self.assertIs(window._chat_stack.currentWidget(), window.chat)
        # Tasks page shows the real task; filters/search work.
        window.show_page("tasks")
        self.app.processEvents()
        self.assertGreaterEqual(window.tasks_page.task_list.count(), 1)
        window.tasks_page.set_filter("Completed")
        self.assertGreaterEqual(
            len(window.tasks_page.visible_tasks()), 1
        )
        window.tasks_page.set_filter("Failed")
        self.assertEqual(window.tasks_page.visible_tasks(), [])
        window.tasks_page.set_filter("All")
        window.tasks_page.search_input.setText("status")
        self.assertGreaterEqual(
            len(window.tasks_page.visible_tasks()), 1
        )
        window.tasks_page.search_input.clear()
        # Detail opens dedicated monitor with separate verification.
        task_id = window.tasks_page.visible_tasks()[0]["id"]
        window.open_task_detail(task_id)
        self.assertEqual(window.current_page, "monitor")
        self.assertIn(
            "Verification", window.monitor.verification_label.text()
        )
        self.assertFalse(window.monitor.stop_button.isEnabled())
        # History page: search/open/archive.
        window.show_page("history")
        self.app.processEvents()
        self.assertGreaterEqual(
            window.history_page.history_list.count(), 1
        )
        cid = window._conversation_id
        window._history_archive(cid, True)
        self.assertEqual(
            window.history_page.visible_conversations(), []
        )
        window.history_page.show_archived.setChecked(True)
        self.assertEqual(
            len(window.history_page.visible_conversations()), 1
        )
        window._history_archive(cid, False)
        # Settings page persists choices.
        window.show_page("settings")
        self.app.processEvents()
        dialog = window.settings_page
        index = dialog.language_combo.findData("hi")
        dialog.language_combo.setCurrentIndex(index)
        self.assertEqual(window._preference("voice_language"), "hi")
        window.set_theme("dark")
        self.assertEqual(window.theme_name, "dark")
        self.assertEqual(window._preference("theme"), "dark")
        window.set_theme("light")
        self.assertEqual(window._preference("theme"), "light")
        window.show_page("chat")


if __name__ == "__main__":
    unittest.main()
