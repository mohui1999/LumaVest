"""固定 workflow 的最小执行器，支持动态进入但不允许跳过节点。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from .protocol import AgentEvent, NodeResult, RunState
from .lifecycle import NodeCancelled, NodeExecutor, NodePolicy, NodeTimedOut
from .trace import TraceRecorder
from .execution import AsyncTaskCoordinator, ExecutionError
from .checkpoint import transition_id
from .policy_engine import PolicyDecisionEngine

NodeHandler = Callable[[RunState], NodeResult]


def _restore_node_result(value: object) -> NodeResult:
    if not isinstance(value, dict):
        raise ExecutionError("节点 checkpoint 缺少可恢复结果")
    events = [
        AgentEvent(str(item.get("event") or ""), dict(item.get("payload") or {}))
        for item in value.get("events") or [] if isinstance(item, dict)
    ]
    return NodeResult(
        state_patch=dict(value.get("state_patch") or {}), events=events,
        next_node=value.get("next_node"), status=str(value.get("status") or "completed"),
    )


@dataclass(frozen=True)
class WorkflowNode:
    id: str
    handler: NodeHandler
    next_nodes: tuple[str, ...] = ()
    required: bool = True
    async_handler: NodeHandler | None = None


@dataclass
class Workflow:
    id: str
    entry_node: str
    nodes: dict[str, WorkflowNode] = field(default_factory=dict)
    terminal_nodes: set[str] = field(default_factory=set)

    def add_node(self, node: WorkflowNode) -> None:
        if node.id in self.nodes:
            raise ValueError(f"duplicate workflow node: {node.id}")
        self.nodes[node.id] = node


class WorkflowRuntime:
    def __init__(self, *, policies: dict[str, NodePolicy] | None = None,
                 executor: NodeExecutor | None = None, tracer: TraceRecorder | None = None,
                 async_tasks: AsyncTaskCoordinator | None = None,
                 policy_engine: PolicyDecisionEngine | None = None) -> None:
        self.policies = policies or {}
        self.executor = executor or NodeExecutor()
        self.tracer = tracer
        self.async_tasks = async_tasks
        self.policy_engine = policy_engine

    def start(self, workflow: Workflow, state: RunState) -> list[AgentEvent]:
        if workflow.entry_node not in workflow.nodes:
            raise ValueError(f"missing workflow entry node: {workflow.entry_node}")
        state.active_workflow = workflow.id
        state.current_node = state.current_node or workflow.entry_node
        return self.step(workflow, state)

    def resume(self, workflow: Workflow, state: RunState) -> list[AgentEvent]:
        """Resume a failed or paused workflow at its checkpointed node."""
        if state.status not in {"failed", "cancelled", "resume_blocked", "awaiting_user", "awaiting_confirmation", "awaiting_execution"}:
            raise ValueError(f"workflow is not resumable: {state.status}")
        if not state.current_node:
            raise ValueError("checkpoint has no current workflow node")
        blocked_recovery = state.status == "resume_blocked"
        state.status = "running"
        state.active_workflow = workflow.id
        if not blocked_recovery:
            state.values.pop("node_error", None)
        return self.step(workflow, state)

    def step(self, workflow: Workflow, state: RunState) -> list[AgentEvent]:
        node_id = state.current_node
        if node_id is None or node_id not in workflow.nodes:
            raise ValueError(f"invalid workflow node: {node_id}")
        node = workflow.nodes[node_id]
        policy = self.policies.get(node.id, NodePolicy())
        previous_permission_ceiling = state.values.get("active_node_permission_ceiling")
        state.values["active_node_permission_ceiling"] = policy.permission_ceiling
        policy_decision = (self.policy_engine.evaluate_node(workflow.id, node.id, state)
                           if self.policy_engine else None)
        if policy_decision:
            state.values["policy_decision"] = policy_decision.to_dict()
        prior_attempt = 0
        if (state.values.get("node_error") and state.values.get("current_node") == node.id):
            prior_attempt = int(state.values.get("node_attempt") or 0)
        started_event = AgentEvent("workflow.node.started", {
            "workflow": workflow.id, "node": node.id, "attempt": prior_attempt + 1,
        })
        if policy_decision:
            started_event = AgentEvent("workflow.node.started", {
                **started_event.payload,
                "decisionId": policy_decision.decision_id,
                "policyDecision": policy_decision.to_dict(),
            })
            # 金融/复合策略硬拒绝时 fail-closed：不进入节点 handler，避免绕过审计阶梯。
            if not policy_decision.allowed:
                state.status = "failed"
                state.values["node_error"] = {
                    "type": "PolicyDenied",
                    "message": policy_decision.reason or "policy denied",
                    "decisionId": policy_decision.decision_id,
                }
                denied = AgentEvent("workflow.node.failed", {
                    "workflow": workflow.id, "node": node.id,
                    "error": state.values["node_error"],
                    "decisionId": policy_decision.decision_id,
                    "policyDecision": policy_decision.to_dict(),
                })
                return [
                    AgentEvent("policy.combined", policy_decision.to_dict()),
                    started_event,
                    denied,
                ]
        recovery_resolution = state.values.get("execution_recovery_resolution") or {}
        resumed_span_id = state.values.get("execution_span_id")
        span_metadata = dict(state.values.get("runtime_metadata") or {})
        if resumed_span_id:
            span_metadata["resumesSpanId"] = resumed_span_id
        if recovery_resolution:
            span_metadata.update({
                "recoveryDecision": recovery_resolution.get("decision", ""),
                "recoveryTaskId": recovery_resolution.get("taskId", ""),
            })
        span = self.tracer.start(
            "node", node.id, parent_span_id=state.values.get("current_span_id"),
            input_value=state.values,
            metadata=span_metadata,
        ) if self.tracer else None
        previous_span_id = state.values.get("current_span_id")
        if span:
            state.values["current_span_id"] = span.span_id
        execution_events: list[AgentEvent] = []
        task_payload: dict[str, object] = state.values.get("execution_task") or {}
        recovery_blocked = False
        node_claim_token: str | None = None
        node_claim_attempt: int | None = None

        def set_transition(to_node: str | None, attempt: int, status: str) -> dict[str, object]:
            transition = {
                "workflow": workflow.id, "fromNode": node.id,
                "toNode": to_node, "attempt": attempt, "status": status,
            }
            transition["transitionId"] = transition_id(transition)
            state.values["last_transition"] = transition
            return transition

        def finish_pause(output: dict[str, object] | None = None) -> None:
            if span and self.tracer:
                self.tracer.finish(span, output_value=output, status="paused")
            if span:
                state.values["current_span_id"] = previous_span_id
            if previous_permission_ceiling is None:
                state.values.pop("active_node_permission_ceiling", None)
            else:
                state.values["active_node_permission_ceiling"] = previous_permission_ceiling

        def worker_task_spec() -> dict[str, object] | None:
            run_id = str(state.values.get("run_id") or "").strip()
            if not run_id:
                return None
            return {
                "version": "1", "operation": "workflow.node",
                "workflow": workflow.id, "node": node.id, "runId": run_id,
                "graphVersion": str(state.values.get("graph_version") or "1"),
            }

        def emit_live_event(event: AgentEvent) -> None:
            callback = state.values.get("emit_runtime_event")
            if callable(callback):
                callback(event)

        try:
            if node.async_handler:
                if self.async_tasks is None:
                    raise ExecutionError("async workflow node has no coordinator")
                checkpoint_task = state.values.get("execution_task") or {}
                manual_mark_succeeded = False
                if recovery_resolution:
                    if recovery_resolution.get("node") != node.id:
                        raise ExecutionError("node recovery resolution does not match current node")
                    if recovery_resolution.get("taskId") != checkpoint_task.get("task_id"):
                        raise ExecutionError("node recovery resolution does not match lost task")
                    decision = str(recovery_resolution.get("decision") or "")
                    if decision == "mark_succeeded":
                        manual_result = recovery_resolution.get("result") or {}
                        if not isinstance(manual_result, dict):
                            raise ExecutionError("manual node recovery result must be an object")
                        result = NodeResult(
                            state_patch=dict(manual_result.get("statePatch")
                                              or manual_result.get("state_patch") or {}),
                            next_node=manual_result.get("nextNode")
                                      or manual_result.get("next_node"),
                            status=str(manual_result.get("status") or "completed"),
                        )
                        manual_mark_succeeded = True
                        attempt = int(checkpoint_task.get("attempt") or prior_attempt or 1)
                        state.values.pop("execution_recovery_resolution", None)
                        state.values.pop("execution_task", None)
                        state.values.pop("execution_span_id", None)
                        execution_events.append(AgentEvent("execution.recovered", {
                            "taskId": checkpoint_task.get("task_id"),
                            "node": node.id, "decision": decision,
                            "attempt": attempt,
                        }))
                    elif decision == "allow_retry":
                        execution_events.append(AgentEvent("execution.recovery_applied", {
                            "taskId": checkpoint_task.get("task_id"),
                            "node": node.id, "decision": decision,
                            "attempt": int(checkpoint_task.get("attempt") or prior_attempt or 1),
                        }))
                        state.values.pop("execution_recovery_resolution", None)
                        state.values.pop("execution_task", None)
                        checkpoint_task = {}
                    else:
                        raise ExecutionError("unsupported node recovery decision")
                if manual_mark_succeeded:
                    pass
                elif checkpoint_task.get("node") == node.id:
                    task = self.async_tasks.poll(checkpoint_task)
                    task_payload = task.to_dict()
                    task_payload.update({key: checkpoint_task[key] for key in ("node", "spanId", "attempt")
                                         if key in checkpoint_task})
                    state.values["execution_task"] = task_payload
                    state.values["node_attempt"] = int(task_payload.get("attempt") or prior_attempt + 1)
                    if span:
                        span.metadata.update({
                            "executionTaskId": task.task_id,
                            "executionAttempt": state.values["node_attempt"],
                        })
                    if task.status in {"pending", "running"}:
                        state.status = "awaiting_execution"
                        finish_pause(task_payload)
                        return [started_event]
                    if task.status != "completed" or not isinstance(task.result, NodeResult):
                        attempt = int(checkpoint_task.get("attempt") or prior_attempt + 1)
                        error_name = str(task.error or "").split(":", 1)[0]
                        retryable = (
                            task.status in {"timed_out", "lost"}
                            or error_name in policy.retryable_errors
                        )
                        if (task.status != "cancelled" and policy.idempotent and retryable
                                and attempt < policy.max_attempts):
                            state.values["node_attempt"] = attempt
                            state.values.pop("execution_task", None)
                            retry_task = self.async_tasks.submit(
                                node.async_handler, state, policy.timeout_sec, worker_task_spec(),
                            )
                            retry_payload = retry_task.to_dict()
                            retry_payload.update({"node": node.id, "attempt": attempt + 1})
                            state.values["execution_task"] = retry_payload
                            state.values["node_attempt"] = attempt + 1
                            state.values["node_error"] = {
                                "type": task.status, "message": task.error or "async task failed",
                            }
                            retry_reason = (
                                "worker_lease_lost" if task.status == "lost"
                                else task.status
                            )
                            finish_pause(retry_payload)
                            state.status = "awaiting_execution"
                            return [
                                started_event,
                                *execution_events,
                                AgentEvent("execution." + task.status, task.to_dict()),
                                AgentEvent("workflow.node.retrying", {
                                    "workflow": workflow.id, "node": node.id,
                                    "attempt": attempt, "nextAttempt": attempt + 1,
                                    "reason": retry_reason,
                                    "backoffMs": 0,
                                }),
                                AgentEvent("execution.submitted", retry_payload),
                            ]
                        if task.status == "cancelled":
                            raise NodeCancelled(task.error or "async workflow task cancelled")
                        if task.status == "timed_out":
                            raise NodeTimedOut(task.error or "async workflow task timed out")
                        if task.status == "lost":
                            state.values["execution_recovery"] = {
                                "decision": "blocked",
                                "reason": "worker_lease_expired",
                                "taskId": task.task_id,
                                "safeToRetry": bool(policy.idempotent),
                            }
                            raise ExecutionError(task.error or "async workflow task lost")
                        state.values["node_attempt"] = attempt
                        state.values["node_error"] = {
                            "type": task.status, "message": task.error or "async task failed",
                        }
                        raise ExecutionError(task.error or "async workflow task failed")
                    state.values.pop("execution_task", None)
                    state.values.pop("execution_span_id", None)
                    result, attempt = task.result, max(1, prior_attempt + 1)
                    execution_events.append(AgentEvent("execution.completed", task.to_dict()))
                else:
                    task = self.async_tasks.submit(
                        node.async_handler, state, policy.timeout_sec, worker_task_spec(),
                    )
                    task_payload = task.to_dict(); task_payload.update({
                        "node": node.id, "attempt": prior_attempt + 1,
                    })
                    state.values["execution_task"] = task_payload
                    state.values["node_attempt"] = int(task_payload["attempt"])
                    if span:
                        span.metadata.update({
                            "executionTaskId": task.task_id,
                            "executionAttempt": task_payload["attempt"],
                        })
                        state.values["execution_span_id"] = span.span_id
                        task_payload["spanId"] = span.span_id
                    state.status = "awaiting_execution"
                    finish_pause(task_payload)
                    return [started_event, *execution_events, AgentEvent("execution.submitted", task_payload)]
            else:
                claim_node = state.values.get("claim_node_execution")
                complete_node = state.values.get("complete_node_execution")
                fail_node = state.values.get("fail_node_execution")
                claim_key = f"{workflow.id}:{node.id}"
                claim_attempt = prior_attempt + 1
                claimed_result = None
                if callable(claim_node) and callable(complete_node):
                    claim = claim_node(state.values.get("run_id", ""), claim_key, claim_attempt)
                    if claim.get("status") == "unknown":
                        raise ExecutionError(
                            f"node execution status is unknown: {claim_key} attempt {claim_attempt}"
                        )
                    if claim.get("status") == "succeeded":
                        claimed_result = _restore_node_result(claim.get("result"))
                        result, attempt = claimed_result, claim_attempt
                    else:
                        node_claim_token = str(claim.get("claimToken") or "")
                        node_claim_attempt = claim_attempt
                if claimed_result is None:
                    result, attempt = self.executor.execute(
                        node.handler, state, policy, attempt_offset=prior_attempt,
                        emit_event=emit_live_event,
                        workflow_id=workflow.id, node_id=node.id,
                    )
                    if node_claim_token:
                        complete_node(
                            state.values.get("run_id", ""), claim_key, node_claim_attempt,
                            node_claim_token, asdict(result),
                        )
        except Exception as error:
            if node_claim_token and callable(state.values.get("fail_node_execution")):
                state.values["fail_node_execution"](
                    state.values.get("run_id", ""), f"{workflow.id}:{node.id}",
                    node_claim_attempt, node_claim_token,
                )
            if span and self.tracer:
                task_payload = state.values.get("execution_task") or {}
                if task_payload:
                    span.metadata.update({
                        "executionTaskId": task_payload.get("task_id", ""),
                        "executionAttempt": task_payload.get("attempt", 0),
                        "executionStatus": task_payload.get("status", ""),
                    })
                    if recovery_blocked:
                        span.metadata.update({
                            "recoveryRequired": True,
                            "recoveryTaskId": task_payload.get("task_id", ""),
                            "recoveryReason": "worker_lease_expired",
                        })
                self.tracer.finish(span, status="error", output_value={
                    "error": str(error), "executionTask": task_payload,
                })
            if span:
                state.values["current_span_id"] = previous_span_id
            if previous_permission_ceiling is None:
                state.values.pop("active_node_permission_ceiling", None)
            else:
                state.values["active_node_permission_ceiling"] = previous_permission_ceiling
            recovery_blocked = (
                task_payload.get("status") == "lost" and not policy.idempotent
            )
            state.status = (
                "cancelled" if isinstance(error, NodeCancelled)
                else "resume_blocked" if recovery_blocked
                else "failed"
            )
            state.values["current_node"] = node.id
            state.values["node_attempt"] = max(
                1,
                int(task_payload.get("attempt") or
                    getattr(self.executor, "last_attempt", 0) or 0),
            )
            state.values["node_error"] = {
                "type": "ExecutionRecoveryRequired" if recovery_blocked else type(error).__name__,
                "message": str(error),
            }
            set_transition(
                node.id, state.values["node_attempt"],
                "cancelled" if isinstance(error, NodeCancelled) else "failed",
            )
            event_name = "workflow.node.cancelled" if isinstance(error, NodeCancelled) else (
                "workflow.node.timed_out" if isinstance(error, NodeTimedOut) else "workflow.node.failed"
            )
            task_payload = state.values.get("execution_task") or {}
            execution_event = None
            if task_payload.get("status") in {"failed", "cancelled", "timed_out", "lost"}:
                execution_event = AgentEvent(
                    "execution." + str(task_payload["status"]), task_payload
                )
            exhausted_event = None
            if (task_payload.get("status") in {"failed", "timed_out", "lost"}
                    and int(task_payload.get("attempt") or 1) >= policy.max_attempts):
                exhausted_event = AgentEvent("workflow.node.retry_exhausted", {
                    "workflow": workflow.id, "node": node.id,
                    "attempt": task_payload.get("attempt", 1),
                    "maxAttempts": policy.max_attempts,
                    "reason": task_payload.get("error", ""),
                })
            recovery_blocked_event = None
            recovery_request = None
            if recovery_blocked:
                recovery_blocked_event = AgentEvent("workflow.node.recovery_blocked", {
                    "workflow": workflow.id, "node": node.id,
                    "attempt": state.values["node_attempt"],
                    "reason": "worker_lease_expired",
                    "message": "non-idempotent execution may have side effects; manual resolution required",
                })
                recovery_request = AgentEvent("approval.request", {
                    "kind": "node_execution_unknown",
                    "approvalId": f"recovery:node:{task_payload.get('task_id')}",
                    "actionId": f"node:{workflow.id}:{node.id}:{task_payload.get('task_id')}",
                    "node": node.id, "taskId": task_payload.get("task_id"),
                    "permission": "write",
                    "reason": "节点 worker lease 已过期，外部副作用结果未知",
                    "options": ["mark_succeeded", "allow_retry"],
                })
            retry_events = []
            if not node.async_handler:
                retry_events = [AgentEvent("workflow.node.retrying", {
                    "workflow": workflow.id, "node": node.id, **detail,
                }) for detail in getattr(self.executor, "retry_details", [])]
            return [started_event, *retry_events, *([execution_event] if execution_event else []),
                    *([exhausted_event] if exhausted_event else []),
                    *([recovery_blocked_event] if recovery_blocked_event else []),
                    *([recovery_request] if recovery_request else []), AgentEvent(event_name, {
                "workflow": workflow.id, "node": node.id,
                "errorType": type(error).__name__, "message": str(error),
                "attempt": state.values["node_attempt"],
            })]
        retry_events = [AgentEvent("workflow.node.retrying", {
            "workflow": workflow.id, "node": node.id, **detail,
        }) for detail in getattr(self.executor, "retry_details", [])]
        if span and self.tracer: self.tracer.finish(span, output_value=result.state_patch, status=result.status)
        if span:
            state.values["current_span_id"] = previous_span_id
        if previous_permission_ceiling is None:
            state.values.pop("active_node_permission_ceiling", None)
        else:
            state.values["active_node_permission_ceiling"] = previous_permission_ceiling
        state.values["node_attempt"] = attempt
        state.values["current_node"] = node.id
        if result.status == "awaiting_confirmation":
            state.status = "awaiting_confirmation"
            set_transition(node.id, attempt, "paused")
            state.patch(result.state_patch)
            preview_obj = state.values.get("preview")
            preview_id = str(
                state.values.get("preview_id")
                or (preview_obj or {}).get("id")
                or (preview_obj or {}).get("previewId")
                or ""
            )
            paused_payload: dict[str, Any] = {
                "workflow": workflow.id, "node": node.id, "attempt": attempt,
                "fromNode": node.id, "toNode": node.id,
            }
            if preview_id:
                paused_payload["previewId"] = preview_id
                paused_payload["previewRevision"] = str(
                    state.values.get("preview_revision")
                    or (preview_obj or {}).get("revision")
                    or ""
                )
            # Surface the LLM-recognized ledger preview so the UI can confirm
            # before the ingest write tool / gated commit runs.
            if isinstance(preview_obj, dict) and preview_obj:
                paused_payload["preview"] = preview_obj
            return [*([AgentEvent("policy.combined", policy_decision.to_dict())]
                      if policy_decision else []), started_event, *retry_events,
                    *execution_events, AgentEvent("workflow.node.paused", paused_payload),
                    *result.events]
        if policy.cancellable and self.executor.cancel_requested():
            state.status = "cancelled"
            state.values["current_node"] = node.id
            state.values["node_attempt"] = attempt
            set_transition(node.id, attempt, "cancelled_before_transition")
            return [started_event, *retry_events, *execution_events, AgentEvent("workflow.node.cancelled", {
                "workflow": workflow.id, "node": node.id, "attempt": attempt,
                "fromNode": node.id, "toNode": node.id,
                "errorType": "NodeCancelled", "message": "node cancelled before transition",
            }), *result.events]
        next_node = result.next_node or (node.next_nodes[0] if node.next_nodes else None)
        transition = set_transition(next_node, attempt, result.status)
        claim_transition = state.values.get("claim_transition")
        complete_transition = state.values.get("complete_transition")
        transition_replay = None
        if callable(claim_transition) and callable(complete_transition):
            transition_claim = claim_transition(
                state.values.get("run_id", ""), str(transition["transitionId"]),
            )
            if transition_claim.get("status") == "unknown":
                raise ExecutionError(
                    f"transition status is unknown: {transition['transitionId']}"
                )
            if transition_claim.get("status") == "succeeded":
                transition_replay = transition_claim.get("result") or {}
            else:
                if complete_transition(
                    state.values.get("run_id", ""), str(transition["transitionId"]),
                    transition_claim["claimToken"], {
                        "statePatch": result.state_patch,
                        "nextNode": next_node,
                        "status": result.status,
                    },
                ) != 1:
                    raise ExecutionError("transition commit failed")
        if isinstance(transition_replay, dict):
            state.patch(dict(transition_replay.get("statePatch") or {}))
            next_node = transition_replay.get("nextNode")
            result_status = str(transition_replay.get("status") or result.status)
        else:
            state.patch(result.state_patch)
            result_status = result.status
        if node.id not in state.completed_nodes:
            state.completed_nodes.append(node.id)
        state.current_node = next_node
        if node.id in workflow.terminal_nodes or state.current_node is None:
            state.active_workflow = None
            state.status = "completed"
        return [*([AgentEvent("policy.combined", policy_decision.to_dict())]
                  if policy_decision else []), started_event, *retry_events,
                *execution_events, AgentEvent("workflow.node.completed", {
            "workflow": workflow.id, "node": node.id, "attempt": attempt,
            "fromNode": node.id, "toNode": state.current_node, "status": result_status,
        }), *result.events]
