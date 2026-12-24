"""Tool registry: the allowlist of everything VYRON can do.

A capability exists only if a tool is registered here with a typed schema.
Argument validation happens before execution, every time, regardless of
whether the plan came from the deterministic router or (in a later phase)
an LLM planner.
"""

from __future__ import annotations

import threading
from typing import Any, Callable, Mapping, Protocol

from vyron.core.cancellation import CancellationToken
from vyron.core.models import ToolResult, ToolSpec


class Tool(Protocol):
    """A callable tool implementation."""

    def __call__(
        self, arguments: Mapping[str, Any], token: CancellationToken
    ) -> ToolResult: ...


class RegistryError(ValueError):
    """Raised for unknown tools or invalid arguments."""


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, tuple[ToolSpec, Tool]] = {}
        self._lock = threading.Lock()

    def register(self, spec: ToolSpec, tool: Tool) -> None:
        with self._lock:
            if spec.name in self._tools:
                raise RegistryError(f"Tool already registered: {spec.name}")
            self._tools[spec.name] = (spec, tool)

    def is_registered(self, name: str) -> bool:
        return name in self._tools

    def get_spec(self, name: str) -> ToolSpec:
        try:
            return self._tools[name][0]
        except KeyError:
            raise RegistryError(f"Unknown tool: {name}") from None

    def get_tool(self, name: str) -> Tool:
        try:
            return self._tools[name][1]
        except KeyError:
            raise RegistryError(f"Unknown tool: {name}") from None

    def list_specs(self) -> list[ToolSpec]:
        return [spec for spec, _ in self._tools.values()]

    def validate_arguments(
        self, name: str, arguments: Mapping[str, Any]
    ) -> dict[str, Any]:
        """Validate arguments against the tool schema. Returns a clean dict."""
        spec = self.get_spec(name)
        unknown = set(arguments) - set(spec.input_schema)
        if unknown:
            raise RegistryError(
                f"Tool {name} got unknown argument(s): {sorted(unknown)}"
            )
        clean: dict[str, Any] = {}
        for arg_name, arg_spec in spec.input_schema.items():
            if arg_name not in arguments:
                if arg_spec.required:
                    raise RegistryError(
                        f"Tool {name} is missing required argument: {arg_name}"
                    )
                continue
            value = arguments[arg_name]
            # bool is a subclass of int; reject it where int is expected.
            if arg_spec.type is int and isinstance(value, bool):
                raise RegistryError(f"Argument {arg_name} must be int, got bool")
            if not isinstance(value, arg_spec.type):
                raise RegistryError(
                    f"Argument {arg_name} must be {arg_spec.type.__name__}, "
                    f"got {type(value).__name__}"
                )
            if (
                arg_spec.allowed_values is not None
                and value not in arg_spec.allowed_values
            ):
                raise RegistryError(
                    f"Argument {arg_name}={value!r} is not in the allowlist "
                    f"{sorted(map(repr, arg_spec.allowed_values))}"
                )
            if isinstance(value, str) and (
                arg_spec.non_empty or arg_spec.max_length is not None
            ):
                value = value.strip()
                if arg_spec.non_empty and not value:
                    raise RegistryError(
                        f"Argument {arg_name} must not be empty"
                    )
                if (
                    arg_spec.max_length is not None
                    and len(value) > arg_spec.max_length
                ):
                    raise RegistryError(
                        f"Argument {arg_name} is too long "
                        f"(maximum {arg_spec.max_length} characters)"
                    )
            clean[arg_name] = value
        return clean


# Convenience alias for simple function tools.
ToolFn = Callable[[Mapping[str, Any], CancellationToken], ToolResult]
