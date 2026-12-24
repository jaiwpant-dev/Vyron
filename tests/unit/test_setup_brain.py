"""Foolproof brain key setup: robust .env loading + setup helper."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from vyron.config.dotenv import (
    candidate_env_files,
    load_dotenv,
    parse_env_text,
)
from vyron.config.secrets import get_secret
from vyron.brain.providers import ProviderError
from vyron.setup_brain import (
    check_report,
    main,
    sanitize_diagnostic,
    self_test_report,
    validate_key,
    write_key,
)

GEMINI_KEY = "AIza" + "A" * 35
AQ_GEMINI_KEY = "AQ." + "C" * 47
GROQ_KEY = "gsk_" + "B" * 40


class RobustDotenvTests(unittest.TestCase):
    def test_bom_crlf_spaces_quotes_lowercase(self):
        text = (
            "\ufeff# comment\r\n"
            f'  gemini_api_key = "{GEMINI_KEY}" \r\n'
            f"export groq_key='{GROQ_KEY}'\r\n"
        )
        values = parse_env_text(text)
        self.assertEqual(values["GEMINI_API_KEY"], GEMINI_KEY)
        self.assertEqual(values["GROQ_API_KEY"], GROQ_KEY)

    def test_aliases(self):
        values = parse_env_text(
            f"GOOGLE_API_KEY={GEMINI_KEY}\nGROQ_KEY={GROQ_KEY}\n"
        )
        self.assertEqual(values["GEMINI_API_KEY"], GEMINI_KEY)
        self.assertEqual(values["GROQ_API_KEY"], GROQ_KEY)
        values = parse_env_text(f"GEMINI_KEY={GEMINI_KEY}\n")
        self.assertEqual(values["GEMINI_API_KEY"], GEMINI_KEY)

    def test_bare_pasted_keys(self):
        values = parse_env_text(f"{GEMINI_KEY}\n{GROQ_KEY}\n")
        self.assertEqual(values["GEMINI_API_KEY"], GEMINI_KEY)
        self.assertEqual(values["GROQ_API_KEY"], GROQ_KEY)

    def test_placeholder_and_junk_ignored(self):
        values = parse_env_text(
            "GEMINI_API_KEY=your-gemini-api-key-here\n"
            "random words here\n"
            "\n"
        )
        self.assertNotIn("GEMINI_API_KEY", values)

    def test_env_txt_and_multi_file_merge_first_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # First file exists but lacks the Gemini key (the reported
            # failure); the key lives in .env.txt instead.
            (root / ".env").write_text(
                f"GROQ_API_KEY={GROQ_KEY}\n", encoding="utf-8"
            )
            (root / ".env.txt").write_text(
                f"{GEMINI_KEY}\n", encoding="utf-8-sig"
            )
            env: dict[str, str] = {}
            loaded = load_dotenv(
                candidate_env_files(cwd=root, root=root), environ=env
            )
            self.assertEqual(len(loaded), 2)
            self.assertEqual(env["GEMINI_API_KEY"], GEMINI_KEY)
            self.assertEqual(env["GROQ_API_KEY"], GROQ_KEY)

    def test_first_value_wins_and_env_not_overridden(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env").write_text(
                f"GEMINI_API_KEY={GEMINI_KEY}\n", encoding="utf-8"
            )
            (root / ".env.txt").write_text(
                "GEMINI_API_KEY=AIza" + "C" * 35 + "\n", encoding="utf-8"
            )
            env = {"GROQ_API_KEY": "already-set"}
            load_dotenv(candidate_env_files(cwd=root, root=root), environ=env)
            self.assertEqual(env["GEMINI_API_KEY"], GEMINI_KEY)
            self.assertEqual(env["GROQ_API_KEY"], "already-set")

    def test_get_secret_alias_and_case(self):
        self.assertEqual(
            get_secret("GEMINI_API_KEY", {"google_api_key": GEMINI_KEY}),
            GEMINI_KEY,
        )
        self.assertEqual(
            get_secret("GROQ_API_KEY", {"GROQ_KEY": f' "{GROQ_KEY}" '}),
            GROQ_KEY,
        )
        self.assertIsNone(
            get_secret("GEMINI_API_KEY", {"GEMINI_API_KEY": "your-key-here"})
        )


class SetupHelperTests(unittest.TestCase):
    def test_write_key_creates_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = write_key(f'  "{GEMINI_KEY}"  ', root=root)
            self.assertEqual(path, root / ".env")
            self.assertEqual(
                path.read_text(encoding="utf-8"),
                f"GEMINI_API_KEY={GEMINI_KEY}\n",
            )

    def test_write_key_updates_preserving_other_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env").write_text(
                "# keep me\n"
                f"GROQ_API_KEY={GROQ_KEY}\n"
                "GEMINI_API_KEY=your-gemini-api-key-here\n"
                f"GOOGLE_API_KEY={'AIza' + 'D' * 35}\n"
                f"{'AIza' + 'E' * 35}\n",
                encoding="utf-8",
            )
            write_key(GEMINI_KEY, root=root)
            text = (root / ".env").read_text(encoding="utf-8")
            self.assertIn("# keep me", text)
            self.assertIn(f"GROQ_API_KEY={GROQ_KEY}", text)
            self.assertEqual(text.count("GEMINI_API_KEY="), 1)
            self.assertIn(f"GEMINI_API_KEY={GEMINI_KEY}", text)
            self.assertNotIn("GOOGLE_API_KEY", text)
            self.assertNotIn("D" * 35, text)
            self.assertNotIn("E" * 35, text)

    def test_validate_key_rejects_empty_placeholder_spaces(self):
        for bad in ("", "   ", "your-gemini-api-key-here", "two words"):
            with self.assertRaises(ValueError):
                validate_key(bad)

    def test_validate_key_accepts_aiza_and_aq_formats(self):
        self.assertEqual(validate_key(GEMINI_KEY), GEMINI_KEY)
        self.assertEqual(validate_key(AQ_GEMINI_KEY), AQ_GEMINI_KEY)
        self.assertEqual(
            validate_key(GROQ_KEY, "GROQ_API_KEY"), GROQ_KEY
        )

    def test_repeated_paste_extracts_one_key(self):
        # The reported failure: the key pasted over and over into the
        # setup prompt produced a 529-character stored value.
        repeated = (GEMINI_KEY * 14)[:529]
        self.assertEqual(len(repeated), 529)
        self.assertEqual(validate_key(repeated), GEMINI_KEY)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = write_key(repeated, root=root)
            self.assertEqual(
                path.read_text(encoding="utf-8"),
                f"GEMINI_API_KEY={GEMINI_KEY}\n",
            )

    def test_paste_with_surrounding_text_extracts_key(self):
        self.assertEqual(
            validate_key(f"Your API key is {GEMINI_KEY} - keep it safe"),
            GEMINI_KEY,
        )
        self.assertEqual(
            validate_key(f"{AQ_GEMINI_KEY} {AQ_GEMINI_KEY}"),
            AQ_GEMINI_KEY,
        )

    def test_long_junk_rejected_and_nothing_written(self):
        junk = "x" * 529
        with self.assertRaises(ValueError) as ctx:
            validate_key(junk)
        self.assertIn("529", str(ctx.exception))
        self.assertIn("expected about 39", str(ctx.exception))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(ValueError):
                write_key(junk, root=root)
            self.assertFalse((root / ".env").exists())

    def test_get_secret_rejects_long_junk_recovers_repeated(self):
        self.assertIsNone(
            get_secret("GEMINI_API_KEY", {"GEMINI_API_KEY": "x" * 529})
        )
        self.assertEqual(
            get_secret(
                "GEMINI_API_KEY",
                {"GEMINI_API_KEY": (GEMINI_KEY * 14)[:529]},
            ),
            GEMINI_KEY,
        )

    def test_check_report_flags_long_wrong_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env").write_text(
                "GEMINI_API_KEY=" + "x" * 529 + "\n", encoding="utf-8"
            )
            report = check_report(root=root, cwd=root, environ={})
            self.assertIn("present but looks wrong", report)
            self.assertIn("length 529", report)
            self.assertIn("expected about 39", report)
            self.assertIn("Brain configured: no", report)

    def test_check_report_flags_repeated_key_but_recovers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env").write_text(
                "GEMINI_API_KEY=" + (GEMINI_KEY * 14)[:529] + "\n",
                encoding="utf-8",
            )
            report = check_report(root=root, cwd=root, environ={})
            self.assertIn("present but looks wrong", report)
            self.assertIn("length 529", report)
            self.assertIn("Brain configured: yes", report)
            self.assertNotIn(GEMINI_KEY, report)

    def test_check_report_never_shows_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_key(GEMINI_KEY, root=root)
            report = check_report(root=root, cwd=root, environ={})
            self.assertNotIn(GEMINI_KEY, report)
            self.assertIn("Gemini key: present", report)
            self.assertIn(f"length {len(GEMINI_KEY)}", report)
            self.assertIn("Brain configured: yes", report)
            self.assertIn("not found", report)  # .env.txt candidates

    def test_check_report_not_configured(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = check_report(root=root, cwd=root, environ={})
            self.assertIn("Brain configured: no", report)
            self.assertIn("vyron.setup_brain", report)

    def test_main_prompt_flow_no_echo(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output: list[str] = []
            code = main(
                [], prompt_fn=lambda: GEMINI_KEY, root=root, out=output.append
            )
            self.assertEqual(code, 0)
            joined = "\n".join(output)
            self.assertNotIn(GEMINI_KEY, joined)
            self.assertIn("status", joined)
            env: dict[str, str] = {}
            load_dotenv([root / ".env"], environ=env)
            self.assertEqual(env["GEMINI_API_KEY"], GEMINI_KEY)

    def test_main_check_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_key(GEMINI_KEY, root=root)
            output: list[str] = []
            code = main(["--check"], root=root, out=output.append)
            self.assertEqual(code, 0)
            self.assertNotIn(GEMINI_KEY, "\n".join(output))

    def test_main_rejects_placeholder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output: list[str] = []
            code = main(
                [],
                prompt_fn=lambda: "your-gemini-api-key-here",
                root=root,
                out=output.append,
            )
            self.assertEqual(code, 2)
            self.assertFalse((root / ".env").exists())

    def test_main_groq_writes_preserving_gemini_no_leak(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_key(AQ_GEMINI_KEY, root=root)
            output: list[str] = []
            code = main(
                ["--groq"],
                prompt_fn=lambda: GROQ_KEY,
                root=root,
                out=output.append,
            )
            self.assertEqual(code, 0)
            joined = "\n".join(output)
            self.assertNotIn(GROQ_KEY, joined)
            self.assertNotIn(AQ_GEMINI_KEY, joined)
            self.assertIn("--test", joined)
            self.assertIn("console.groq.com/keys", joined)
            text = (root / ".env").read_text(encoding="utf-8")
            self.assertEqual(text.count("GROQ_API_KEY="), 1)
            self.assertIn(f"GROQ_API_KEY={GROQ_KEY}", text)
            self.assertIn(f"GEMINI_API_KEY={AQ_GEMINI_KEY}", text)
            env: dict[str, str] = {}
            load_dotenv([root / ".env"], environ=env)
            self.assertEqual(env["GROQ_API_KEY"], GROQ_KEY)
            self.assertEqual(env["GEMINI_API_KEY"], AQ_GEMINI_KEY)

    def test_main_groq_replaces_old_groq_lines_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".env").write_text(
                f"GEMINI_API_KEY={GEMINI_KEY}\n"
                f"GROQ_API_KEY={'gsk_' + 'D' * 40}\n"
                f"GROQ_KEY={'gsk_' + 'E' * 40}\n"
                f"{'gsk_' + 'F' * 40}\n",
                encoding="utf-8",
            )
            code = main(
                ["--groq"],
                prompt_fn=lambda: GROQ_KEY,
                root=root,
                out=lambda _line: None,
            )
            self.assertEqual(code, 0)
            text = (root / ".env").read_text(encoding="utf-8")
            self.assertEqual(text.count("GROQ_API_KEY="), 1)
            self.assertIn(f"GROQ_API_KEY={GROQ_KEY}", text)
            self.assertIn(f"GEMINI_API_KEY={GEMINI_KEY}", text)
            for stale in ("D" * 40, "E" * 40, "F" * 40):
                self.assertNotIn(stale, text)

    def test_groq_validation_requires_gsk_prefix(self):
        self.assertEqual(validate_key(GROQ_KEY, "GROQ_API_KEY"), GROQ_KEY)
        # Surrounding paste text is reduced to the gsk_ token.
        self.assertEqual(
            validate_key(f"Your Groq key is {GROQ_KEY} - keep it safe", "GROQ_API_KEY"),
            GROQ_KEY,
        )
        for bad in (GEMINI_KEY, AQ_GEMINI_KEY, "x" * 44, "your-groq-api-key-here"):
            with self.assertRaises(ValueError):
                validate_key(bad, "GROQ_API_KEY")

    def test_main_groq_rejects_invalid_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            write_key(GEMINI_KEY, root=root)
            before = (root / ".env").read_text(encoding="utf-8")
            output: list[str] = []
            code = main(
                ["--groq"],
                prompt_fn=lambda: GEMINI_KEY,
                root=root,
                out=output.append,
            )
            self.assertEqual(code, 2)
            self.assertIn("gsk_", "\n".join(output))
            self.assertNotIn(GEMINI_KEY, "\n".join(output))
            self.assertEqual(
                (root / ".env").read_text(encoding="utf-8"), before
            )


class _FakeProvider:
    def __init__(self, name, reply=None, error=None):
        self.name = name
        self.model = f"{name.lower()}-test-model"
        self.reply = reply
        self.error = error
        self.calls = []

    def complete(self, system_prompt, user_prompt):
        self.calls.append(user_prompt)
        if self.error is not None:
            raise self.error
        return self.reply


_PLAN = (
    '{"steps": [{"tool": "open_app", "arguments": {"app_id": "notepad"},'
    ' "description": "Open Notepad"}], "reply": "", "refusal": ""}'
)


class SelfTestTests(unittest.TestCase):
    def test_success_plans_without_executing_or_leaking(self):
        provider = _FakeProvider("Gemini", reply=_PLAN)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report, code = self_test_report(
                root=root,
                cwd=root,
                environ={"GEMINI_API_KEY": GEMINI_KEY},
                providers=[provider],
            )
        self.assertEqual(code, 0)
        self.assertIn("Brain configured: yes", report)
        self.assertIn("Provider order: Gemini", report)
        self.assertIn(f"length {len(GEMINI_KEY)}", report)
        self.assertIn("SUCCESS", report)
        self.assertIn("open_app", report)
        self.assertIn("notepad", report)
        self.assertNotIn(GEMINI_KEY, report)
        self.assertEqual(provider.calls, ["mujhe kuch likhna hai"])

    def test_primary_failure_reports_status_and_tries_fallback(self):
        primary = _FakeProvider(
            "Gemini",
            error=ProviderError(
                "Gemini",
                "http",
                f"HTTP 404: model not found for key {GEMINI_KEY}",
                status=404,
            ),
        )
        fallback = _FakeProvider("Groq", reply=_PLAN)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report, code = self_test_report(
                root=root,
                cwd=root,
                environ={"GEMINI_API_KEY": GEMINI_KEY, "GROQ_API_KEY": GROQ_KEY},
                providers=[primary, fallback],
            )
        self.assertEqual(code, 0)
        self.assertIn("FAILED", report)
        self.assertIn("HTTP 404", report)
        self.assertIn("category: http", report)
        self.assertIn("Trying fallback", report)
        self.assertIn("Groq", report)
        self.assertNotIn(GEMINI_KEY, report)
        self.assertNotIn(GROQ_KEY, report)

    def test_all_fail_no_fallback_exit_nonzero(self):
        primary = _FakeProvider(
            "Gemini",
            error=ProviderError("Gemini", "auth", "HTTP 401: bad key", status=401),
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report, code = self_test_report(
                root=root,
                cwd=root,
                environ={"GEMINI_API_KEY": GEMINI_KEY},
                providers=[primary],
            )
        self.assertEqual(code, 1)
        self.assertIn("category: auth", report)
        self.assertIn("No fallback provider configured", report)
        self.assertIn("Result: FAILED", report)

    def test_no_key_fails_without_calling(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report, code = self_test_report(
                root=root, cwd=root, environ={}, providers=[]
            )
        self.assertEqual(code, 1)
        self.assertIn("Brain configured: no", report)
        self.assertIn("no usable API key", report)

    def test_sanitize_strips_key_like_tokens_and_truncates(self):
        text = f"error {GEMINI_KEY} and {GROQ_KEY} Bearer abc123 " + "x" * 500
        cleaned = sanitize_diagnostic(text)
        self.assertNotIn(GEMINI_KEY, cleaned)
        self.assertNotIn(GROQ_KEY, cleaned)
        self.assertNotIn("abc123", cleaned)
        self.assertIn("[redacted]", cleaned)
        self.assertLessEqual(len(cleaned), 300)

    def test_main_test_mode_no_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            output: list[str] = []
            # Empty root + no env keys in this process for GEMINI/GROQ is
            # not guaranteed, so only assert it runs and prints a report.
            code = main(["--test"], root=root, out=output.append)
            self.assertIn(code, (0, 1))
            self.assertIn("self-test", "\n".join(output))


if __name__ == "__main__":
    unittest.main()
