"""UI-ready formatting derived from core models. No business logic."""

from __future__ import annotations

from vyron.core.models import PlanStep, Task

_STEP_ICONS = {
    "pending": "[ ]",
    "running": "[>]",
    "completed": "[x]",
    "failed": "[!]",
    "skipped": "[-]",
}


def format_step(step: PlanStep) -> str:
    icon = _STEP_ICONS.get(step.status.value, "[ ]")
    line = f"{icon} {step.description}  (tool: {step.tool_name})"
    if step.status.value == "completed":
        line += f"  - verification: {step.verification.value}"
    if step.error:
        line += f"  - {step.error}"
    return line


def format_task_header(task: Task) -> str:
    return f"{task.original_request}  [{task.status.value}]"
