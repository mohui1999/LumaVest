"""Planner 动作守门器：模型可以选择动作，但不能绕过系统边界。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from .protocol import Action, RunState


@dataclass(frozen=True)
class GuardResult:
    allowed: bool
    reason: str = ""
    requires_approval: bool = False


class PlannerGuard:
    def __init__(self, *, tools: Iterable[str] = (), workflows: Iterable[str] = (),
                 protected_workflows: Iterable[str] = (),
                 tool_schemas: dict[str, dict[str, Any]] | None = None,
                 skill_tools: Iterable[str] = ()) -> None:
        self.tools = set(tools)
        self.workflows = set(workflows)
        self.protected_workflows = set(protected_workflows)
        self.tool_schemas = dict(tool_schemas or {})
        self.skill_tools = set(skill_tools)

    def _validate_tool_args(self, name: str, args: dict[str, Any]) -> GuardResult:
        schema = self.tool_schemas.get(name) or {}
        required = schema.get("required") or []
        missing = [key for key in required if key not in args]
        if missing:
            return GuardResult(False, f"missing tool arguments: {', '.join(map(str, missing))}")
        properties = schema.get("properties") or {}
        for key, value in args.items():
            expected = (properties.get(key) or {}).get("type")
            valid = (
                expected is None
                or (expected == "string" and isinstance(value, str))
                or (expected == "boolean" and isinstance(value, bool))
                or (expected == "integer" and isinstance(value, int) and not isinstance(value, bool))
                or (expected == "number" and isinstance(value, (int, float)) and not isinstance(value, bool))
                or (expected == "array" and isinstance(value, list))
                or (expected == "object" and isinstance(value, dict))
            )
            if not valid:
                return GuardResult(False, f"invalid tool argument type: {name}.{key}")
        return GuardResult(True)

    def validate(self, action: Action, state: RunState) -> GuardResult:
        if not action.name:
            return GuardResult(False, "action name is required")
        if action.kind == "tool":
            # Skill-declared tools that never landed in the registry are a
            # distinct failure mode from "tool not in allowlist".
            if action.name not in self.tools:
                if action.name in self.skill_tools:
                    return GuardResult(False, f"skill tool is not registered: {action.name}")
                return GuardResult(False, f"tool is not available: {action.name}")
            return self._validate_tool_args(action.name, action.args)
        if action.kind == "workflow" and action.name not in self.workflows:
            return GuardResult(False, f"workflow is not available: {action.name}")
        if action.kind == "workflow" and action.name in self.protected_workflows:
            return GuardResult(True, "protected workflow entry", requires_approval=False)
        if action.kind == "finish" and state.active_workflow:
            return GuardResult(False, "active workflow must reach a terminal node first")
        if action.kind == "ask_user":
            return GuardResult(True, "user input required")
        return GuardResult(True)
