"""Alpha 0.5 tools expansion tests: apps, folders, system info."""

from __future__ import annotations

import json
import unittest
from datetime import datetime, timezone
from pathlib import Path

from vyron.brain.planner import BrainPlanner
from vyron.core.models import TaskStatus
from vyron.core.planner import Plan, Refusal
from vyron.core.router import route
from vyron.core.engine import VyronEngine
from vyron.tools.app_launcher import (
    ALLOWED_APP_IDS,
    ALLOWED_FOLDER_IDS,
    LaunchOutcome,
    UnsupportedPlatformFolderOpener,
    UnsupportedPlatformLauncher,
    folder_path,
    windows_launch_candidates,
)
from vyron.tools.builtin import HELP_TEXT, build_default_registry
from vyron.tools.registry import RegistryError
from vyron.tools.system_info import BatteryState, format_system_info


class FakeAppAdapter:
    def __init__(self):
        self.launched = []

    def launch(self, app_id):
        self.launched.append(app_id)
        return LaunchOutcome(True, f"Started {app_id}.", pid=1)

    def is_running(self, app_id, pid):
        return True


class FakeFolderAdapter:
    def __init__(self):
        self.opened = []

    def open_folder(self, folder_id):
        self.opened.append(folder_id)
        return LaunchOutcome(True, f"Opened the {folder_id} folder.", pid=2)

    def is_open(self, folder_id, pid):
        return None


class FakeProvider:
    name = "Groq"
    model = "fake-model"

    def __init__(self, steps):
        self.reply = json.dumps({"steps": steps, "reply": "", "refusal": ""})
        self.calls = []

    def complete(self, system_prompt, user_prompt):
        self.calls.append((system_prompt, user_prompt))
        return self.reply


def make_registry():
    apps, folders = FakeAppAdapter(), FakeFolderAdapter()
    registry = build_default_registry(
        app_adapter=apps,
        folder_adapter=folders,
        system_info_provider=lambda topic: f"info:{topic}",
    )
    return registry, apps, folders


class RouterAppsTest(unittest.TestCase):
    def test_new_app_aliases(self):
        cases = [
            ("chrome kholo", "chrome"),
            ("open chrome", "chrome"),
            ("browser kholo", "chrome"),  # browser = Chrome (documented)
            ("edge kholo", "edge"),
            ("microsoft edge", "edge"),
            ("vscode kholo", "vscode"),
            ("vs code chalao", "vscode"),
            ("code editor kholo", "vscode"),
            ("file explorer kholo", "explorer"),
            ("my computer kholo", "explorer"),
            ("settings kholo", "settings"),
            ("paint kholo", "paint"),
            ("task manager kholo", "task_manager"),
            ("vyron chrome open karo bhai", "chrome"),
        ]
        for text, app_id in cases:
            result = route(text)
            self.assertTrue(result.matched, text)
            self.assertEqual(result.tool_name, "open_app", text)
            self.assertEqual(result.arguments, {"app_id": app_id}, text)

    def test_unlisted_and_ambiguous_still_refused(self):
        for text in [
            "spotify kholo",
            "chrome aur edge kholo",
            "settings band karo",
        ]:
            self.assertFalse(route(text).matched, text)


class RouterFoldersTest(unittest.TestCase):
    def test_folder_aliases(self):
        cases = [
            ("downloads kholo", "downloads"),
            ("mera downloads folder", "downloads"),
            ("documents kholo", "documents"),
            ("mera documents folder kholo", "documents"),
            ("desktop kholo", "desktop"),
            ("pictures kholo", "pictures"),
            ("photos kholo", "pictures"),
            ("music kholo", "music"),
            ("videos kholo", "videos"),
            ("home kholo", "home"),
        ]
        for text, folder_id in cases:
            result = route(text)
            self.assertTrue(result.matched, text)
            self.assertEqual(result.tool_name, "open_folder", text)
            self.assertEqual(result.arguments, {"folder_id": folder_id}, text)

    def test_folder_path_mapping(self):
        home = Path("/home/tester")
        self.assertEqual(folder_path("downloads", home), home / "Downloads")
        self.assertEqual(folder_path("home", home), home)
        self.assertIsNone(folder_path("../../etc", home))


class RouterSystemInfoTest(unittest.TestCase):
    def test_system_info_phrases(self):
        cases = [
            ("time kya hai", "time"),
            ("kitne baje hain", "time"),
            ("samay batao", "time"),
            ("what time is it", "time"),
            ("date kya hai", "time"),
            ("battery kitni hai", "battery"),
            ("battery percentage", "battery"),
            ("charge kitna hai", "battery"),
            ("system info", "all"),
            ("laptop info", "all"),
        ]
        for text, topic in cases:
            result = route(text)
            self.assertTrue(result.matched, text)
            self.assertEqual(result.tool_name, "system_info", text)
            self.assertEqual(result.arguments, {"topic": topic}, text)


class RegistryValidationTest(unittest.TestCase):
    def test_allowlist_contents(self):
        self.assertEqual(
            ALLOWED_APP_IDS,
            frozenset(
                {
                    "calculator", "notepad", "chrome", "edge", "vscode",
                    "explorer", "settings", "paint", "task_manager",
                }
            ),
        )
        self.assertIn("downloads", ALLOWED_FOLDER_IDS)

    def test_invalid_arguments_refused(self):
        registry, _, _ = make_registry()
        for tool, args in [
            ("open_app", {"app_id": "spotify"}),
            ("open_app", {"app_id": "C:\\evil.exe"}),
            ("open_folder", {"folder_id": "../../etc"}),
            ("open_folder", {"folder_id": "system32"}),
            ("system_info", {"topic": "passwords"}),
        ]:
            with self.assertRaises(RegistryError, msg=f"{tool} {args}"):
                registry.validate_arguments(tool, args)

    def test_tools_registered_with_low_or_readonly_risk(self):
        registry, _, _ = make_registry()
        names = {spec.name for spec in registry.list_specs()}
        self.assertEqual(
            names,
            {"help", "status", "open_app", "open_folder", "system_info",
             "open_website", "web_search", "play_youtube",
             "browser_search_open", "read_current_page",
             "create_github_repo", "type_into_page", "send_message",
             "chat_reply"},
        )
        for spec in registry.list_specs():
            if spec.name in ("create_github_repo", "send_message"):
                self.assertEqual(int(spec.risk_tier), 2, spec.name)
                self.assertTrue(spec.requires_confirmation)
            else:
                self.assertLessEqual(int(spec.risk_tier), 1, spec.name)


class LauncherMappingTest(unittest.TestCase):
    def test_windows_candidates_fixed(self):
        env = {
            "ProgramFiles": r"C:\Program Files",
            "ProgramFiles(x86)": r"C:\Program Files (x86)",
            "LOCALAPPDATA": r"C:\Users\tester\AppData\Local",
        }
        chrome = windows_launch_candidates("chrome", env)
        self.assertEqual(
            chrome[0], [r"C:\Program Files\Google\Chrome\Application\chrome.exe"]
        )
        vscode = windows_launch_candidates("vscode", env)
        self.assertIn("Microsoft VS Code", vscode[0][0])
        self.assertEqual(
            windows_launch_candidates("settings", env),
            [["explorer.exe", "ms-settings:"]],
        )
        self.assertEqual(windows_launch_candidates("spotify", env), [])

    def test_unsupported_platform_fails_honestly(self):
        outcome = UnsupportedPlatformLauncher().launch("chrome")
        self.assertFalse(outcome.started)
        self.assertIn("only supported on Windows", outcome.detail)
        outcome = UnsupportedPlatformFolderOpener().open_folder("downloads")
        self.assertFalse(outcome.started)
        self.assertIn("only supported on Windows", outcome.detail)


class SystemInfoFormatTest(unittest.TestCase):
    def test_time_and_battery_formatting(self):
        now = datetime(2026, 12, 24, 17, 45, tzinfo=timezone.utc)
        text = format_system_info(
            "time", now=now, battery=None, battery_checked=True
        )
        self.assertIn("5:45 PM", text)
        self.assertIn("24 December 2026", text)
        text = format_system_info(
            "battery",
            now=now,
            battery=BatteryState(percent=82, charging=True),
            battery_checked=True,
        )
        self.assertEqual(text, "Battery: 82%, charging.")
        text = format_system_info(
            "battery", now=now, battery=None, battery_checked=True
        )
        self.assertIn("could not be read", text)
        text = format_system_info(
            "battery",
            now=now,
            battery=BatteryState(percent=None, charging=None, present=False),
            battery_checked=True,
        )
        self.assertIn("no battery detected", text)

    def test_system_topic_lines(self):
        text = format_system_info(
            "system", battery=None, battery_checked=True
        )
        self.assertIn("System:", text)
        self.assertIn("CPU:", text)


class BrainPlansTest(unittest.TestCase):
    def test_brain_plan_chrome_downloads_battery(self):
        registry, apps, folders = make_registry()
        provider = FakeProvider(
            [
                {"tool": "open_app", "arguments": {"app_id": "chrome"},
                 "description": "Open Chrome"},
                {"tool": "open_folder", "arguments": {"folder_id": "downloads"},
                 "description": "Open Downloads"},
                {"tool": "system_info", "arguments": {"topic": "battery"},
                 "description": "Battery"},
            ]
        )
        planner = BrainPlanner(registry, [provider])
        plan = planner.plan("browser khol ke downloads aur battery dikha")
        self.assertIsInstance(plan, Plan)
        self.assertEqual(
            [step.tool_name for step in plan.steps],
            ["open_app", "open_folder", "system_info"],
        )
        # Brain prompt advertises the new tools.
        prompt = provider.calls[0][0]
        self.assertIn("open_folder", prompt)
        self.assertIn("system_info", prompt)
        self.assertIn("'chrome'", prompt)

    def test_brain_invalid_folder_refused(self):
        registry, _, _ = make_registry()
        provider = FakeProvider(
            [
                {"tool": "open_folder",
                 "arguments": {"folder_id": "system32"},
                 "description": "Open system folder"}
            ]
        )
        planner = BrainPlanner(registry, [provider])
        self.assertIsInstance(planner.plan("system folder kholo"), Refusal)

    def test_engine_end_to_end_new_tools(self):
        registry, apps, folders = make_registry()
        engine = VyronEngine(registry)
        try:
            task = engine.wait_for_task(engine.submit("chrome kholo").id)
            self.assertEqual(task.status, TaskStatus.COMPLETED)
            self.assertEqual(apps.launched, ["chrome"])
            task = engine.wait_for_task(engine.submit("downloads kholo").id)
            self.assertEqual(task.status, TaskStatus.COMPLETED)
            self.assertEqual(folders.opened, ["downloads"])
            task = engine.wait_for_task(engine.submit("battery kitni hai").id)
            self.assertEqual(task.status, TaskStatus.COMPLETED)
            self.assertIn("info:battery", task.result_summary)
        finally:
            engine.shutdown()


class HelpTextTest(unittest.TestCase):
    def test_help_lists_new_capabilities(self):
        for fragment in ["Chrome", "VS Code", "downloads kholo",
                         "battery kitni hai", "browser kholo"]:
            self.assertIn(fragment, HELP_TEXT)


if __name__ == "__main__":
    unittest.main()
