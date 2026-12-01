"""动态 Planner 与固定 Workflow 的统一执行循环。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterator
import uuid

from .planner import DynamicPlanner
from .protocol import Action, AgentEvent, NodeResult, RunState
from .workflow import Workflow, WorkflowRuntime
from .persistence import PersistenceHooks
from .trace import TraceRecorder
from .trace import digest
from .execution import AsyncTaskCoordinator, ExecutionTask


ToolExecutor = Callable[[Action, RunState], NodeResult]
Checkpoint = Callable[[RunState], None]


@dataclass
class HybridRuntime:
    planner: DynamicPlanner
    workflows: dict[str, Workflow]
    execute_tool: ToolExecutor
    checkpoint: Checkpoint | None = None
    workflow_runtime: WorkflowRuntime | None = None
    persistence: PersistenceHooks | None = None
    graph_id: str = "lumavest"
    graph_version: str = "1"
    tracer: TraceRecorder | None = None
    skill_metadata: tuple[dict[str, str], ...] = ()
    skill_constraints: tuple[dict[str, Any], ...] = ()
    skills: tuple[Any, ...] = ()
    available_tools: frozenset[str] = frozenset()
    runtime_metadata: dict[str, Any] = None  # type: ignore[assignment]
    max_planner_turns: int = 32
    async_tasks: AsyncTaskCoordinator | None = None

    def __post_init__(self) -> None:
        if self.runtime_metadata is None:
            self.runtime_metadata = {}
        if self.workflow_runtime is None:
            self.workflow_runtime = WorkflowRuntime(
                tracer=self.tracer, async_tasks=self.async_tasks,
            )
        elif self.workflow_runtime.async_tasks is None and self.async_tasks is not None:
            # Keep the public runtime boundary authoritative for manually
            # assembled runtimes as well as the configured builder path.
            self.workflow_runtime.async_tasks = self.async_tasks

    def _activate_skills(self, state: RunState) -> list[Any]:
        """按 query / 显式 skillId 激活本轮 Skill；未命中则不加硬约束。"""
        from lumavest.extensions.skills import activate, skill_id_from_state

        catalog = list(self.skills) if self.skills else []
        if not catalog:
            return []
        query = str(state.values.get("query") or "")
        return activate(catalog, query, skill_id=skill_id_from_state(state.values))

    def run_once(self, state: RunState, *, tools: set[str] | None = None) -> list[AgentEvent]:
        """推进一次：workflow 优先继续，否则请求 Planner 选择 Action。"""
        events: list[AgentEvent] = []
        if state.status != "running":
            return events
        state.values["planner_turns"] = int(state.values.get("planner_turns") or 0) + 1
        load_inputs = state.values.get("load_pending_inputs")
        claimed_inputs = []
        if callable(load_inputs):
            for item in load_inputs():
                input_id = item.get("inputId", "")
                applied_ids = state.values.setdefault("applied_input_ids", [])
                if input_id in applied_ids:
                    claimed_inputs.append(item)
                    events.append(AgentEvent("run.steering_replayed", {
                        "runId": state.values.get("run_id", ""),
                        "inputId": input_id, "kind": item.get("kind", ""),
                    }))
                    continue
                payload = item.get("payload") or {}
                kind = str(item.get("kind") or "")
                state.values.setdefault("steering_inputs", []).append(payload)
                state.values["latest_steering_input"] = payload
                if kind == "widget_feedback" or payload.get("kind") == "widget_feedback":
                    state.values["planner_feedback"] = {
                        "type": "widget_feedback",
                        "stance": payload.get("stance") or "disagree",
                        "message": payload.get("message") or "",
                        "widgetId": payload.get("widgetId") or "",
                        "widgetType": payload.get("widgetType") or "",
                        "topicKey": payload.get("topicKey") or "",
                        "title": payload.get("title") or "",
                    }
                applied_ids.append(input_id)
                events.append(AgentEvent("run.steering_applied", {
                    "runId": state.values.get("run_id", ""),
                    "inputId": input_id, "kind": kind,
                }))
                claimed_inputs.append(item)
        state.values["graph_id"] = self.graph_id
        state.values["graph_version"] = self.graph_version
        state.values["runtime_metadata"] = dict(self.runtime_metadata)
        state.values["skill_ids"] = [item["id"] for item in self.skill_metadata]
        state.values["skill_versions"] = {item["id"]: item.get("version", "") for item in self.skill_metadata}
        # Hard constraints only for skills activated this turn (query / skillId).
        # skill_metadata above stays the full enabled catalog for version/trace.
        from lumavest.extensions.skills import (
            combined_prompt_addon, constraint_dicts, preferred_grid_recipe,
        )
        active_skills = self._activate_skills(state)
        if active_skills:
            state.values["skill_constraints"] = constraint_dicts(active_skills)
            state.values["active_skill_ids"] = [
                str(getattr(skill, "id", "")) for skill in active_skills if getattr(skill, "id", "")
            ]
            state.values["skill_prompt_addon"] = combined_prompt_addon(active_skills)
            recipe = preferred_grid_recipe(active_skills)
            if recipe and not (state.values.get("grid_recipe") or state.values.get("gridRecipe")):
                state.values["grid_recipe"] = recipe
        else:
            # Explicit empty list — do not fall back to the construction-time catalog.
            state.values["skill_constraints"] = []
            state.values["active_skill_ids"] = []
            state.values["skill_prompt_addon"] = ""

        if state.active_workflow:
            workflow = self.workflows.get(state.active_workflow)
            if workflow is None:
                raise ValueError(f"unknown active workflow: {state.active_workflow}")
            events.extend(self.workflow_runtime.step(workflow, state))
        else:
            approved_payload = state.values.get("approved_action")
            span = None
            if approved_payload:
                action = Action(
                    kind=str(approved_payload.get("kind") or "tool"),
                    name=str(approved_payload.get("name") or ""),
                    args=dict(approved_payload.get("args") or {}),
                    reason=str(approved_payload.get("reason") or ""),
                )
                action_id = digest({"kind": action.kind, "name": action.name, "args": action.args})
                if action.kind != "tool" or action_id != approved_payload.get("actionId"):
                    raise ValueError("approved action binding is invalid")
                guard_result = self.planner.guard.validate(action, state)
                if not guard_result.allowed:
                    raise ValueError(f"approved action is no longer allowed: {guard_result.reason}")
                decision_raw = {
                    "action": {"kind": action.kind, "name": action.name, "args": action.args},
                    "reason": action.reason, "source": "approval",
                }
                events.append(AgentEvent("action.resumed", {"actionId": action_id, "tool": action.name}))
            else:
                span = self.tracer.start(
                    "planner", "decide", parent_span_id=state.values.get("current_span_id"),
                    input_value=state.values, metadata=dict(self.runtime_metadata),
                ) if self.tracer else None
                visible_tools = tools if tools is not None else self.available_tools
                try:
                    decision = self.planner.decide(state, tools=visible_tools, workflows=self.workflows)
                except Exception as error:
                    if span and self.tracer:
                        self.tracer.finish(span, output_value={
                            "errorType": type(error).__name__, "error": str(error),
                        }, status="error")
                    raise
                if span and self.tracer: self.tracer.finish(span, output_value=decision.raw)
                action = decision.action
                decision_raw = decision.raw
            action_id = digest({"kind": action.kind, "name": action.name, "args": action.args})
            state.values["turn_id"] = f"turn-{state.values['planner_turns']}"
            if state.values.get("last_action_id") != action_id:
                state.values["tool_call_id"] = f"call-{uuid.uuid4().hex}"
            state.values["last_action"] = {
                "kind": action.kind, "name": action.name,
                "args": action.args, "reason": action.reason,
            }
            history = state.values.setdefault("action_history", [])
            history.append({
                "turn": state.values["planner_turns"],
                "graphVersion": self.graph_version,
                "actionId": action_id,
                "kind": action.kind, "name": action.name,
                "args": action.args, "reason": action.reason,
                "decision": decision_raw,
            })
            state.values["last_action_id"] = action_id
            state.values["last_action_status"] = "started"
            events.append(AgentEvent("planner.action", {
                "kind": action.kind, "name": action.name, "args": action.args,
                "reason": action.reason or decision_raw.get("reason", ""),
                "actionId": action_id,
                "budgetRemaining": decision.budget_remaining if not approved_payload else None,
            }))
            if action.kind == "workflow":
                workflow = self.workflows[action.name]
                events.extend(self.workflow_runtime.start(workflow, state))
                state.values["last_action_status"] = "completed" if state.status == "completed" else "started"
            elif action.kind == "tool":
                resolution = state.values.get("tool_execution_resolution") or {}
                if resolution.get("decision") == "mark_succeeded" and resolution.get("actionId") == action_id:
                    state.values.pop("tool_execution_resolution", None)
                    state.values.pop("approved_action", None)
                    state.values["last_action_status"] = "completed"
                    events.append(AgentEvent("action.replayed", {
                        "actionId": action_id, "tool": action.name, "source": "manual_resolution",
                    }))
                    if state.status == "awaiting_confirmation":
                        state.status = "running"
                    return self._finish_turn(state, events)
                recovery_id = state.values.get("recovery_action_id")
                if recovery_id and recovery_id == action_id:
                    state.values.pop("recovery_action_id", None)
                    state.values["last_action_status"] = "completed"
                    events.append(AgentEvent("action.replayed", {"actionId": action_id, "tool": action.name}))
                else:
                    state.values.pop("recovery_action_id", None)
                    previous_span_id = state.values.get("current_span_id")
                    if span:
                        state.values["current_span_id"] = span.span_id
                    try:
                        result = self.execute_tool(action, state)
                    finally:
                        state.values["current_span_id"] = previous_span_id
                    state.patch(result.state_patch)
                    if result.status == "awaiting_confirmation":
                        state.status = "awaiting_confirmation"
                    state.values["last_action_status"] = (
                        "pending_approval" if result.status == "awaiting_confirmation"
                        else "completed" if result.status != "tool_error" else "failed"
                    )
                    if result.status == "tool_error":
                        state.values["tool_error_count"] = int(state.values.get("tool_error_count") or 0) + 1
                        state.values["planner_feedback"] = {
                            "type": "tool_error", "tool": action.name,
                            "result": state.values.get("last_tool_result") or {},
                        }
                    else:
                        state.values["tool_error_count"] = 0
                        state.values["planner_feedback"] = {
                            "type": "tool_success", "tool": action.name,
                        }
                    state.values["last_action_result"] = dict(result.state_patch)
                    if approved_payload:
                        state.values.pop("approved_action", None)
                    events.extend(result.events)
            elif action.kind == "ask_user":
                state.status = "awaiting_user"
                events.append(AgentEvent("approval.request", {"question": action.args.get("question", "")}))
            else:
                state.status = "completed"
                reply = str((action.args or {}).get("reply") or "").strip()
                if not reply:
                    intent = state.values.get("intent_decision") or {}
                    if isinstance(intent, dict):
                        reply = str(intent.get("reply") or "").strip()
                if reply:
                    state.values["verdict"] = {"verdict": {"summary": reply, "verdict": "回复"}}
                    events.append(AgentEvent("widget.emit", {
                        "widget": {
                            "id": "conversation-reply",
                            "type": "NoteBlock",
                            "version": "1.0",
                            "agent": "host",
                            "topicKey": "conversation-reply",
                            "title": "助手",
                            "layout": {"zone": "hero", "span": 12, "order": 0},
                            "state": "ready",
                            "data": {"text": reply},
                        },
                    }))
                events.append(AgentEvent("run.completed", {
                    "reason": action.reason,
                    **({"reply": reply} if reply else {}),
                }))

        if self.checkpoint:
            self.checkpoint(state)
        finalize_inputs = state.values.get("finalize_pending_inputs")
        if callable(finalize_inputs) and claimed_inputs:
            batches = {}
            for item in claimed_inputs:
                batches.setdefault(item.get("claimToken"), []).append(item.get("inputId"))
            for token, input_ids in batches.items():
                if token:
                    finalize_inputs(token, input_ids, "applied")
        if self.persistence:
            for event in events:
                self.persistence.event(state, event)
        return events

    def _finish_turn(self, state: RunState, events: list[AgentEvent]) -> list[AgentEvent]:
        if self.checkpoint:
            self.checkpoint(state)
        if self.persistence:
            for event in events:
                self.persistence.event(state, event)
        return events

    def submit_async_task(self, state: RunState, handler: Callable[[RunState], Any],
                          *, timeout_sec: float = 60) -> list[AgentEvent]:
        """Submit an external task through the canonical runtime boundary."""
        if self.async_tasks is None:
            raise RuntimeError("async execution coordinator is not configured")
        events: list[AgentEvent] = []
        task = self.async_tasks.submit(
            handler, state, timeout_sec,
        )
        state.values["execution_task"] = task.to_dict()
        if self.checkpoint:
            self.checkpoint(state)
        event = AgentEvent("execution.submitted", task.to_dict())
        events.append(event)
        if self.persistence:
            self.persistence.event(state, event)
        return events

    def poll_async_task(self, state: RunState) -> list[AgentEvent]:
        if self.async_tasks is None:
            raise RuntimeError("async execution coordinator is not configured")
        checkpoint = state.values.get("execution_task") or {}
        previous_event_id = str(checkpoint.get("event_id") or "")
        emitted: list[tuple[str, dict[str, object]]] = []
        task = self.async_tasks.poll(checkpoint)
        task_payload = task.to_dict()
        state.values["execution_task"] = task_payload
        if (task.status in {"completed", "failed", "cancelled", "timed_out", "lost"}
                and str(task_payload.get("event_id") or "") != previous_event_id):
            event_name = {
                "completed": "execution.completed", "failed": "execution.failed",
                "cancelled": "execution.cancelled",
                "timed_out": "execution.timed_out", "lost": "execution.lost",
            }[task.status]
            emitted.append((event_name, task_payload))
            if self.checkpoint:
                self.checkpoint(state)
        events = [AgentEvent(name, payload) for name, payload in emitted]
        if self.persistence:
            for event in events:
                self.persistence.event(state, event)
        return events

    def cancel_async_task(self, state: RunState) -> list[AgentEvent]:
        if self.async_tasks is None:
            raise RuntimeError("async execution coordinator is not configured")
        checkpoint = state.values.get("execution_task") or {}
        task = self.async_tasks.cancel(checkpoint)
        state.values["execution_task"] = task.to_dict()
        event_name = {
            "completed": "execution.completed", "failed": "execution.failed",
            "cancelled": "execution.cancelled", "timed_out": "execution.timed_out",
            "lost": "execution.lost",
        }.get(task.status, "execution.failed")
        event = AgentEvent(event_name, task.to_dict())
        if self.checkpoint:
            self.checkpoint(state)
        if self.persistence:
            self.persistence.event(state, event)
        return [event]

    def run_until_pause(self, state: RunState, *, tools: set[str] | None = None,
                        max_turns: int | None = None) -> list[AgentEvent]:
        return list(self.run_until_pause_stream(
            state, tools=tools, max_turns=max_turns,
        ))

    def run_until_pause_stream(
        self, state: RunState, *, tools: set[str] | None = None,
        max_turns: int | None = None,
    ) -> Iterator[AgentEvent]:
        """Yield runtime events after each completed execution turn.

        The legacy list API remains a small adapter over this generator.  The
        production App Server must consume this method so it can fan out
        events while the run is still active instead of materializing the
        complete execution result first.
        """
        turn_limit = max_turns or self.max_planner_turns
        trace_context = state.values.get("trace_context") or {}
        if self.tracer and trace_context.get("traceId"):
            self.tracer.trace_id = str(trace_context["traceId"])
        root_parent = (trace_context.get("rootSpanId") or
                       state.values.get("trace_root_span_id"))
        root = self.tracer.start(
            "run", "agent.run" if not root_parent else "agent.run.continuation",
            parent_span_id=root_parent,
            input_value=state.values,
            metadata={"graphId": self.graph_id, "graphVersion": self.graph_version,
                      "rootSpanId": root_parent or "", **self.runtime_metadata},
        ) if self.tracer else None
        if root:
            if not root_parent:
                state.values["trace_root_span_id"] = root.span_id
                state.values["trace_context"] = {
                    "traceId": root.trace_id, "rootSpanId": root.span_id,
                }
            state.values["current_span_id"] = root.span_id
        try:
            for _ in range(turn_limit):
                if state.status != "running":
                    break
                before = (state.active_workflow, state.current_node, len(state.completed_nodes), state.values.get("planner_turns"))
                turn_events = self.run_once(state, tools=tools)
                after = (state.active_workflow, state.current_node, len(state.completed_nodes), state.values.get("planner_turns"))
                if before == after and state.status == "running":
                    raise RuntimeError("runtime made no progress")
                yield from turn_events
            else:
                raise RuntimeError("runtime turn limit exceeded")
        except Exception:
            if root and self.tracer:
                self.tracer.finish(root, output_value={"status": "failed"}, status="error")
            raise
        else:
            if root and self.tracer:
                self.tracer.finish(root, output_value={"status": state.status}, status=state.status)
        finally:
            state.values.pop("current_span_id", None)

    def resume_stream(
        self, state: RunState, *, tools: set[str] | None = None,
        max_turns: int | None = None,
    ) -> Iterator[AgentEvent]:
        """Resume a paused run without buffering the resumed event sequence."""
        if state.status in {"failed", "cancelled", "resume_blocked", "awaiting_execution"} and state.active_workflow:
            workflow = self.workflows.get(state.active_workflow)
            if workflow is None:
                raise ValueError(f"unknown active workflow: {state.active_workflow}")
            events = self.workflow_runtime.resume(workflow, state)
            if self.checkpoint:
                self.checkpoint(state)
            if self.persistence:
                for event in events:
                    self.persistence.event(state, event)
            yield from events
            if state.status == "running":
                yield from self.run_until_pause_stream(
                    state, tools=tools, max_turns=max_turns,
                )
            return
        if state.status in {"awaiting_user", "awaiting_confirmation"}:
            state.status = "running"
            yield from self.run_until_pause_stream(
                state, tools=tools, max_turns=max_turns,
            )
            return
        raise ValueError(f"run is not resumable: {state.status}")

    def resume(self, state: RunState, *, tools: set[str] | None = None,
               max_turns: int | None = None) -> list[AgentEvent]:
        """Resume a failed or paused run from its checkpointed node."""
        return list(self.resume_stream(state, tools=tools, max_turns=max_turns))


__all__ = ["HybridRuntime"]
