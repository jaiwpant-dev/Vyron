"""Alpha 0.14 UI overhaul: chat bubbles, attach, settings, process."""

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


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class UiOverhaulTests(UiSmokeTests):
    def test_chat_bubbles_for_user_and_vyron(self):
        self._submit_and_wait("status")
        messages = self.window.chat.messages
        self.assertIn(("user", "status"), messages)
        vyron = [text for role, text in messages if role == "vyron"]
        self.assertTrue(any("Brain:" in text for text in vyron))
        # Composer carries attach, Speak and Send.
        self.assertTrue(self.window.attach_button.isVisible())
        self.assertIn("Speak", self.window.mic_button.text())
        self.assertEqual(self.window.send_button.text(), "Send")

    def test_text_attachment_included_only_on_send(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "notes.txt"
            path.write_text("secret plan alpha-123", encoding="utf-8")
            attachment = self.window.attach_file(str(path))
            self.assertTrue(attachment.readable)
            self.assertTrue(
                self.window.composer.attachment_chip.isVisible()
            )
            # Nothing submitted yet: no task, excerpt nowhere in chat.
            self.assertIsNone(self.window._current_task_id)
            self.assertNotIn(
                "alpha-123", str(self.window.chat.messages)
            )
            task = self._submit_and_wait("is file mein kya hai")
            self.assertIn("alpha-123", task.original_request)
            self.assertIsNone(self.window.attachment)
            self.assertFalse(
                self.window.composer.attachment_chip.isVisible()
            )
            # Excerpt is not echoed into the visible chat bubbles.
            self.assertNotIn(
                "alpha-123", str(self.window.chat.messages)
            )

    def test_image_attachment_is_honest(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "photo.png"
            path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32)
            attachment = self.window.attach_file(str(path))
            self.assertFalse(attachment.readable)
            self.assertIn("cannot view images", attachment.note)
            self.assertIn(
                "cannot view images",
                self.window.composer.attachment_label.text(),
            )

    def test_settings_dialog_applies_choices(self):
        self.window._open_settings()
        dialog = self.window._settings_dialog
        self.assertIsNotNone(dialog)
        self.assertTrue(dialog.isVisible())
        self.assertIn("Brain:", dialog.brain_label.text())
        # Voice language Hindi.
        index = dialog.language_combo.findData("hi")
        dialog.language_combo.setCurrentIndex(index)
        self.assertEqual(
            self.window.voice_controller.voice_language, "hi"
        )
        self.assertEqual(
            self.window.voice_controller.effective_language(), "hi"
        )
        # Spoken replies off/on.
        dialog.voice_replies_checkbox.setChecked(False)
        self.assertTrue(self.window.voice_controller.muted)
        dialog.voice_replies_checkbox.setChecked(True)
        self.assertFalse(self.window.voice_controller.muted)
        # Speech engine preference recorded.
        index = dialog.tts_combo.findData("sapi")
        dialog.tts_combo.setCurrentIndex(index)
        self.assertEqual(self.window.voice_controller.tts_engine, "sapi")
        self.window.show_page("chat")

    def test_process_panel_toggle_and_rail(self):
        # Alpha 0.15: Execution Monitor is a dedicated view opened
        # explicitly; Chat is the default page.
        self.assertEqual(self.window.current_page, "chat")
        self.assertFalse(self.window.process_panel.isVisible())
        self.window.nav_process_button.click()
        self.app.processEvents()
        self.assertEqual(self.window.current_page, "monitor")
        self.assertTrue(self.window.process_panel.isVisible())
        self.window.nav_chat_button.click()
        self.app.processEvents()
        self.assertEqual(self.window.current_page, "chat")
        self.assertFalse(self.window.process_panel.isVisible())
        self.assertTrue(self.window.nav_settings_button.isVisible())
        self.assertTrue(self.window.nav_chat_button.isVisible())

    def test_orb_states_paint(self):
        from vyron.core.models import SessionState

        for state in SessionState:
            self.window.orb.set_state(state)
            self.app.processEvents()
            pixmap = self.window.orb.grab()
            self.assertFalse(pixmap.isNull())
        self.window.orb.set_outcome("done")
        self.assertEqual(self.window.orb.display_text, "DONE")


class AttachmentUnitTests(unittest.TestCase):
    def test_excerpt_cap_and_binary(self):
        from vyron.app.attachments import load_attachment

        with tempfile.TemporaryDirectory() as tmp:
            big = Path(tmp) / "big.txt"
            big.write_text("x" * 10000, encoding="utf-8")
            attachment = load_attachment(big)
            self.assertLessEqual(len(attachment.excerpt), 4100)
            self.assertIn("truncated", attachment.excerpt)
            binary = Path(tmp) / "data.bin"
            binary.write_bytes(b"\x00\x01\x02")
            self.assertFalse(load_attachment(binary).readable)
            missing = load_attachment(Path(tmp) / "nope.txt")
            self.assertFalse(missing.readable)


if __name__ == "__main__":
    unittest.main()
