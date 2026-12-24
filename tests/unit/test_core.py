import unittest

from vyron.core.cancellation import CancellationToken, CancelKind
from vyron.core.models import (
    ArgumentSpec,
    IllegalTransitionError,
    PlanStep,
    RiskTier,
    StepStatus,
    Task,
    TaskStatus,
    ToolSpec,
)
from vyron.core.permissions import PermissionDecision, evaluate
from vyron.core.router import route
from vyron.tools.registry import RegistryError, ToolRegistry


class TestStateMachines(unittest.TestCase):
    def test_task_legal_transitions(self):
        task = Task(original_request="help")
        task.transition(TaskStatus.PLANNING)
        task.transition(TaskStatus.RUNNING)
        task.transition(TaskStatus.COMPLETED)
        self.assertTrue(task.status.is_terminal)

    def test_task_illegal_transition_rejected(self):
        task = Task(original_request="help")
        with self.assertRaises(IllegalTransitionError):
            task.transition(TaskStatus.COMPLETED)

    def test_terminal_task_cannot_move(self):
        task = Task(original_request="help")
        task.transition(TaskStatus.STOPPED)
        with self.assertRaises(IllegalTransitionError):
            task.transition(TaskStatus.RUNNING)

    def test_step_illegal_transition_rejected(self):
        step = PlanStep(description="x", tool_name="help")
        with self.assertRaises(IllegalTransitionError):
            step.transition(StepStatus.COMPLETED)


class TestRouter(unittest.TestCase):
    def test_help_and_status(self):
        self.assertEqual(route("help").tool_name, "help")
        self.assertEqual(route("status").tool_name, "status")

    def test_open_app_english(self):
        result = route("open calculator")
        self.assertTrue(result.matched)
        self.assertEqual(result.arguments, {"app_id": "calculator"})

    def test_open_app_hinglish(self):
        for text, app in [("calculator kholo", "calculator"),
                          ("notepad kholo", "notepad"),
                          ("notepad chalao please", "notepad")]:
            result = route(text)
            self.assertTrue(result.matched, text)
            self.assertEqual(result.arguments["app_id"], app)
            self.assertEqual(result.language, "hi-Latn")

    def test_unknown_command_refused(self):
        result = route("delete all my files")
        self.assertFalse(result.matched)
        self.assertIn("cannot do that yet", result.refusal)

    def test_empty_command_refused(self):
        self.assertFalse(route("   ").matched)

    def test_unlisted_app_refused(self):
        self.assertFalse(route("open chrome").matched)

    def test_help_variants(self):
        for text in ["help me", "madad", "madad karo", "commands", "menu",
                     "what can you do", "kya kar sakte ho",
                     "vyron help", "hey vyron, madad karo bhai"]:
            result = route(text)
            self.assertTrue(result.matched, text)
            self.assertEqual(result.tool_name, "help", text)

    def test_status_variants(self):
        for text in ["system status", "status batao", "stithi",
                     "kya haal hai", "vyron status batao na"]:
            result = route(text)
            self.assertTrue(result.matched, text)
            self.assertEqual(result.tool_name, "status", text)

    def test_bare_app_name_opens(self):
        for text, app in [("calculator", "calculator"), ("calc", "calculator"),
                          ("notepad", "notepad")]:
            result = route(text)
            self.assertTrue(result.matched, text)
            self.assertEqual(result.arguments["app_id"], app)

    def test_natural_open_phrasing(self):
        cases = [("calculator open karo bhai", "calculator"),
                 ("vyron calculator kholo", "calculator"),
                 ("open the calculator please", "calculator"),
                 ("notepad chalao na", "notepad"),
                 ("calc khol do", "calculator"),
                 ("zara notepad kholo yaar", "notepad"),
                 ("hey vyron, open notepad please", "notepad")]
        for text, app in cases:
            result = route(text)
            self.assertTrue(result.matched, text)
            self.assertEqual(result.arguments["app_id"], app, text)

    def test_ambiguous_commands_refused(self):
        for text in ["calculator aur notepad kholo",
                     "open calculator and notepad",
                     "calculator mein 2+2 karo",
                     "notepad mein kuch likho",
                     "help calculator"]:
            result = route(text)
            self.assertFalse(result.matched, text)
            self.assertIn("calculator kholo", result.refusal)


class TestRegistry(unittest.TestCase):
    def setUp(self):
        self.registry = ToolRegistry()
        spec = ToolSpec(
            name="demo",
            description="demo",
            input_schema={
                "count": ArgumentSpec(type=int),
                "mode": ArgumentSpec(
                    type=str, required=False,
                    allowed_values=frozenset({"fast", "slow"}),
                ),
            },
        )
        self.registry.register(spec, lambda args, token: None)

    def test_valid_arguments(self):
        clean = self.registry.validate_arguments("demo", {"count": 2, "mode": "fast"})
        self.assertEqual(clean, {"count": 2, "mode": "fast"})

    def test_missing_required_rejected(self):
        with self.assertRaises(RegistryError):
            self.registry.validate_arguments("demo", {})

    def test_wrong_type_rejected(self):
        with self.assertRaises(RegistryError):
            self.registry.validate_arguments("demo", {"count": "two"})

    def test_bool_is_not_int(self):
        with self.assertRaises(RegistryError):
            self.registry.validate_arguments("demo", {"count": True})

    def test_unknown_argument_rejected(self):
        with self.assertRaises(RegistryError):
            self.registry.validate_arguments("demo", {"count": 1, "shell": "rm"})

    def test_allowlist_enforced(self):
        with self.assertRaises(RegistryError):
            self.registry.validate_arguments("demo", {"count": 1, "mode": "evil"})

    def test_unknown_tool_rejected(self):
        with self.assertRaises(RegistryError):
            self.registry.get_spec("nope")

    def test_duplicate_registration_rejected(self):
        with self.assertRaises(RegistryError):
            self.registry.register(
                ToolSpec(name="demo", description="again"),
                lambda args, token: None,
            )


class TestPermissions(unittest.TestCase):
    def test_tiers(self):
        self.assertIs(evaluate(RiskTier.READ_ONLY), PermissionDecision.ALLOW)
        self.assertIs(evaluate(RiskTier.LOW), PermissionDecision.ALLOW)
        self.assertIs(evaluate(RiskTier.CONSEQUENTIAL), PermissionDecision.CONFIRM)
        self.assertIs(evaluate(RiskTier.SENSITIVE), PermissionDecision.STRONG_CONFIRM)

    def test_unregistered_tool_denied(self):
        self.assertIs(
            evaluate(RiskTier.READ_ONLY, tool_registered=False),
            PermissionDecision.DENY,
        )


class TestCancellation(unittest.TestCase):
    def test_stop_wins_over_abort(self):
        token = CancellationToken()
        token.request(CancelKind.ABORT)
        token.request(CancelKind.STOP)
        self.assertTrue(token.stop_requested)

    def test_abort_does_not_downgrade_stop(self):
        token = CancellationToken()
        token.request(CancelKind.STOP)
        token.request(CancelKind.ABORT)
        self.assertTrue(token.stop_requested)


if __name__ == "__main__":
    unittest.main()
