"""模型驱动的动态 Action 规划层。

Planner 只产生结构化意图；是否允许执行由 PlannerGuard 决定。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable, Iterable

from .guard import GuardResult, PlannerGuard
from .protocol import Action, ActionKind, RunState
from .trace import digest


@dataclass(frozen=True)
class PlannerPolicy:
    max_turns: int = 32
    max_repeated_actions: int = 2
    max_tool_errors: int = 3
    max_actions: int = 64


@dataclass(frozen=True)
class PlannerDecision:
    action: Action
    raw: dict[str, Any]
    action_id: str = ""
    budget_remaining: int | None = None


class PlannerError(ValueError):
    pass


class DynamicPlanner:
    def __init__(self, decide: Callable[[dict[str, Any]], Any], guard: PlannerGuard,
                 policy: PlannerPolicy | None = None) -> None:
        self._decide = decide
        self.guard = guard
        self.policy = policy or PlannerPolicy()
        if self.policy.max_turns < 1 or self.policy.max_actions < 1:
            raise ValueError("planner budgets must be positive")
        if self.policy.max_repeated_actions < 1 or self.policy.max_tool_errors < 0:
            raise ValueError("planner loop limits are invalid")

    def available_actions(self, state: RunState, *, tools: Iterable[str] = (),
                          workflows: Iterable[str] = ()) -> dict[str, Any]:
        return {
            "tools": sorted(set(tools) & self.guard.tools),
            "workflows": sorted(set(workflows) & self.guard.workflows),
            "special": ["ask_user", "finish"] if not state.active_workflow else ["ask_user"],
            "activeWorkflow": state.active_workflow,
            "currentNode": state.current_node,
        }

    def decide(self, state: RunState, *, tools: Iterable[str] = (),
               workflows: Iterable[str] = ()) -> PlannerDecision:
        values = state.values if isinstance(state.values, dict) else {}
        history = [entry for entry in (values.get("action_history") or [])
                   if isinstance(entry, dict)]
        turn = max(0, int(values.get("planner_turns") or 0))
        if turn >= self.policy.max_turns or len(history) >= self.policy.max_actions:
            reason = "planner turn budget exhausted" if turn >= self.policy.max_turns \
                else "planner action budget exhausted"
            action = Action(
                kind="ask_user", name="ask_user",
                args={"question": "规划预算已用尽，请确认是否继续。"}, reason=reason,
            )
            return self._decision(action, reason=reason, budget_remaining=0)
        feedback = values.get("planner_feedback") or {}
        if not isinstance(feedback, dict):
            feedback = {"type": "invalid_feedback", "value": str(feedback)}
        envelope = {
            "state": values,
            "actions": self.available_actions(state, tools=tools, workflows=workflows),
            "feedback": feedback,
            "budget": {
                "turn": turn, "maxTurns": self.policy.max_turns,
                "actionsUsed": len(history), "maxActions": self.policy.max_actions,
                "remainingTurns": max(0, self.policy.max_turns - turn),
                "remainingActions": max(0, self.policy.max_actions - len(history)),
            },
        }
        raw = self._decide(envelope)
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise PlannerError("planner returned invalid JSON") from exc
        if not isinstance(raw, dict) or not isinstance(raw.get("action"), dict):
            raise PlannerError("planner response must contain an action object")
        item = raw["action"]
        kind = item.get("kind")
        if kind not in {"tool", "workflow", "ask_user", "finish"}:
            raise PlannerError(f"unsupported action kind: {kind}")
        args = item.get("args") or {}
        if not isinstance(args, dict):
            raise PlannerError("action args must be an object")
        action = Action(kind=kind, name=str(item.get("name") or kind), args=args,
                        reason=str(raw.get("reason") or ""))
        result: GuardResult = self.guard.validate(action, state)
        if not result.allowed:
            raise PlannerError(result.reason)
        action_id = digest({"kind": action.kind, "name": action.name, "args": action.args})
        repeated = sum(1 for entry in history if entry.get("actionId") == action_id)
        if repeated >= self.policy.max_repeated_actions:
            action = Action(
                kind="ask_user", name="ask_user",
                args={"question": "同一个动作已重复执行，请确认下一步操作。"},
                reason="planner stopped repeated action loop",
            )
            raw = {"action": {"kind": action.kind, "name": action.name, "args": action.args},
                   "reason": action.reason}
        elif _safe_int(values.get("tool_error_count")) >= self.policy.max_tool_errors:
            action = Action(
                kind="ask_user", name="ask_user",
                args={"question": "工具连续失败，请检查数据源或调整任务。"},
                reason="planner stopped after repeated tool failures",
            )
            raw = {"action": {"kind": action.kind, "name": action.name, "args": action.args},
                   "reason": action.reason}
        return self._decision(
            action, raw=raw,
            budget_remaining=min(
                self.policy.max_turns - turn - 1,
                self.policy.max_actions - len(history) - 1,
            ),
        )

    @staticmethod
    def _decision(action: Action, *, raw: dict[str, Any] | None = None,
                  reason: str | None = None, budget_remaining: int | None = None) -> PlannerDecision:
        payload = dict(raw or {"action": {
            "kind": action.kind, "name": action.name, "args": action.args,
        }, "reason": reason or action.reason})
        action_id = digest({"kind": action.kind, "name": action.name, "args": action.args})
        payload.setdefault("actionId", action_id)
        return PlannerDecision(action=action, raw=payload, action_id=action_id,
                                budget_remaining=budget_remaining)


def _safe_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


__all__ = ["DynamicPlanner", "PlannerDecision", "PlannerError", "PlannerPolicy"]
