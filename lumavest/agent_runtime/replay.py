"""从 agent_store 事件重建可审查的动态执行轨迹。"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Iterable
from .trace import digest


def _span_field(payload: dict[str, Any], camel: str, snake: str, default: Any = None) -> Any:
    """Read persisted spans from DB, worker envelopes, or OTLP-normalized rows."""
    return payload.get(camel, payload.get(snake, default))

@dataclass
class ReplaySpan:
    span_id: str
    parent_span_id: str | None
    kind: str
    name: str
    status: str
    duration_ms: int
    metadata: dict[str, Any] = field(default_factory=dict)
    children: list["ReplaySpan"] = field(default_factory=list)


@dataclass
class ExecutionReplay:
    """不执行副作用，只重建并验证一次 production runtime 轨迹。"""
    actions: list[dict[str, Any]] = field(default_factory=list)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    tool_results: list[dict[str, Any]] = field(default_factory=list)
    approvals: list[dict[str, Any]] = field(default_factory=list)
    transitions: list[dict[str, Any]] = field(default_factory=list)
    retries: list[dict[str, Any]] = field(default_factory=list)
    status: str | None = None
    failures: list[str] = field(default_factory=list)
    execution_tasks: list[dict[str, Any]] = field(default_factory=list)
    interrupted_nodes: list[dict[str, Any]] = field(default_factory=list)
    interrupted_tools: list[dict[str, Any]] = field(default_factory=list)
    policy_decisions: list[dict[str, Any]] = field(default_factory=list)
    recovery_decisions: list[dict[str, Any]] = field(default_factory=list)
    resumes: list[dict[str, Any]] = field(default_factory=list)
    checkpoint_events: list[dict[str, Any]] = field(default_factory=list)
    execution_statuses: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.failures


@dataclass
class ProductionReplay:
    """完整生产轨迹的只读重放结果。"""
    roots: list[ReplaySpan] = field(default_factory=list)
    execution: ExecutionReplay = field(default_factory=ExecutionReplay)
    event_names: list[str] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return not self.failures and self.execution.passed


def _otlp_attribute_map(attributes: Any) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for item in attributes if isinstance(attributes, list) else ():
        if not isinstance(item, dict) or not item.get("key"):
            continue
        value = item.get("value") or {}
        if not isinstance(value, dict):
            continue
        result[str(item["key"])] = next(iter(value.values()), None)
    return result


def normalize_otlp_spans(payload: dict[str, Any] | Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Convert OTLP/HTTP JSON spans into the durable ``trace.span`` event shape."""
    payloads = [payload] if isinstance(payload, dict) else list(payload)
    events: list[dict[str, Any]] = []
    for batch in payloads:
        for resource in batch.get("resourceSpans", []) if isinstance(batch, dict) else ():
            resource_attrs = _otlp_attribute_map((resource.get("resource") or {}).get("attributes"))
            for scope in resource.get("scopeSpans", []) if isinstance(resource, dict) else ():
                for span in scope.get("spans", []) if isinstance(scope, dict) else ():
                    if not isinstance(span, dict) or not span.get("spanId"):
                        continue
                    start = int(span.get("startTimeUnixNano") or 0)
                    end = int(span.get("endTimeUnixNano") or start)
                    status = (span.get("status") or {}).get("code") if isinstance(span.get("status"), dict) else None
                    events.append({"event": "trace.span", "data": {
                        "traceId": span.get("traceId", ""),
                        "spanId": span.get("spanId", ""),
                        "parentSpanId": span.get("parentSpanId") or None,
                        "kind": "run" if not span.get("parentSpanId") else "external",
                        "name": span.get("name", ""),
                        "durationMs": max(0, (end - start) // 1_000_000),
                        "status": "error" if status == "STATUS_CODE_ERROR" else "ok",
                        "metadata": {**resource_attrs, **_otlp_attribute_map(span.get("attributes"))},
                    }})
    return events


def replay_execution(events: Iterable[dict[str, Any]], *, checkpoint: dict[str, Any] | None = None) -> ExecutionReplay:
    """从持久化事件重放控制流，绝不重新调用模型、工具或写操作。"""
    report = ExecutionReplay()
    pending_tool: dict[str, Any] | None = None
    pending_approval: dict[str, Any] | None = None
    trace_spans: dict[str, dict[str, Any]] = {}
    event_nodes: set[str] = set()
    event_tools: set[str] = set()
    active_nodes: dict[str, dict[str, Any]] = {}
    has_planner_event = False
    has_run_event = False
    decisions_by_id: dict[str, dict[str, Any]] = {}
    pending_action: dict[str, Any] | None = None
    submitted_tasks: dict[str, dict[str, Any]] = {}
    for item in events:
        event = item.get("event") or item.get("name")
        payload = item.get("data") or item.get("payload") or {}
        if not isinstance(payload, dict):
            report.failures.append(f"event {event} payload is not an object")
            continue
        if event == "trace.span":
            span_id = str(_span_field(payload, "spanId", "span_id") or "")
            if not span_id:
                report.failures.append("trace.span missing spanId")
            elif span_id in trace_spans:
                report.failures.append(f"duplicate trace span: {span_id}")
            else:
                trace_spans[span_id] = payload
            continue
        if event == "planner.action":
            has_planner_event = True
        if event and (str(event).startswith("run.") or event == "session.start"):
            has_run_event = True
        if event and str(event).startswith("workflow.node.") and payload.get("node"):
            event_nodes.add(str(payload["node"]))
        if event in {"tool.call", "tool.result"} and payload.get("tool"):
            event_tools.add(str(payload["tool"]))
        if event == "planner.action":
            action = {key: payload.get(key) for key in ("kind", "name", "args", "reason")}
            action["args"] = action.get("args") or {}
            action_id = digest({"kind": action.get("kind"), "name": action.get("name"),
                                "args": action["args"]})
            declared_action_id = str(payload.get("actionId") or "")
            if declared_action_id and declared_action_id != action_id:
                report.failures.append("planner actionId does not match action payload")
            action["actionId"] = declared_action_id or action_id
            report.actions.append(action)
            pending_action = action
        elif event == "policy.combined":
            report.policy_decisions.append(dict(payload))
            decision_id = str(payload.get("decisionId") or payload.get("decision_id") or "")
            if decision_id:
                decisions_by_id[decision_id] = payload
        elif event == "node.execution_resolved":
            report.recovery_decisions.append(dict(payload))
        elif event in {"execution.recovered", "execution.recovery_applied"}:
            report.recovery_decisions.append({"event": event, **payload})
        elif event == "workflow.node.started":
            node = str(payload.get("node") or "")
            if node:
                active_nodes[node] = payload
            event_nodes.add(node)
        elif event == "tool.call":
            if pending_tool is not None:
                report.failures.append("tool.call occurred before previous tool.result")
            if not payload.get("tool") or not payload.get("argsDigest"):
                report.failures.append("tool.call missing tool or argsDigest")
            if pending_approval is not None:
                report.failures.append("tool.call occurred before approval was resolved")
            if pending_action and pending_action.get("kind") == "tool":
                declared = str(payload.get("actionId") or "")
                expected = str(pending_action.get("actionId") or "")
                if declared and expected and declared != expected:
                    report.failures.append("tool.call actionId does not match planner action")
            pending_tool = payload
            report.tool_calls.append(payload)
        elif event == "tool.result":
            if pending_tool is None:
                report.failures.append("tool.result has no preceding tool.call")
            decision = payload.get("policyDecision") or payload.get("policy_decision") or {}
            if decision.get("allowed") is False:
                report.failures.append("denied policy produced a tool.result")
            if pending_tool is not None:
                for key in ("callId", "actionId", "tool"):
                    if payload.get(key) and pending_tool.get(key) and payload[key] != pending_tool[key]:
                        report.failures.append(f"tool.result {key} does not match tool.call")
            report.tool_results.append(payload)
            pending_tool = None
            pending_action = None
        elif event in {"side_effect.started", "side_effect.completed", "side_effect.failed"}:
            decision_id = str(payload.get("decisionId") or payload.get("decision_id") or "")
            decision = decisions_by_id.get(decision_id)
            if event == "side_effect.completed" and (not decision or decision.get("allowed") is not True):
                report.failures.append("side effect completed without an allowed policy decision")
        elif event == "approval.request":
            if pending_approval is not None:
                report.failures.append("approval.request occurred before previous approval resolved")
            pending_approval = payload
            report.approvals.append({"event": "request", **payload})
        elif event == "approval.granted":
            if pending_approval is None or payload.get("tool") != pending_approval.get("tool"):
                report.failures.append("approval.granted does not match pending approval")
            if pending_approval and payload.get("actionId") and pending_approval.get("actionId") \
                    and payload["actionId"] != pending_approval["actionId"]:
                report.failures.append("approval.granted actionId does not match request")
            report.approvals.append({"event": "granted", **payload})
            pending_approval = None
        elif event == "approval.rejected":
            if pending_approval is None or payload.get("tool") != pending_approval.get("tool"):
                report.failures.append("approval.rejected does not match pending approval")
            report.approvals.append({"event": "rejected", **payload})
            pending_approval = None
        elif event in {"action.resumed", "run.resumed", "checkpoint.resumed"}:
            report.resumes.append({"event": event, **payload})
        elif event.startswith("checkpoint."):
            report.checkpoint_events.append({"event": event, **payload})
        elif event in {"execution.submitted", "execution.completed", "execution.failed", "execution.cancelled", "execution.timed_out", "execution.lost"}:
            report.execution_tasks.append({"event": event, **payload})
            status = str(payload.get("status") or event.removeprefix("execution.") or "")
            report.execution_statuses.append(status)
            task_id = str(payload.get("taskId") or payload.get("task_id") or "")
            if event == "execution.submitted":
                if task_id:
                    submitted_tasks[task_id] = payload
            elif task_id and task_id not in submitted_tasks and event != "execution.lost":
                report.failures.append(f"{event} has no preceding execution.submitted: {task_id}")
        elif event.startswith("workflow.node."):
            if event == "workflow.node.recovery_blocked":
                report.recovery_decisions.append({"event": event, **payload})
            if event == "workflow.node.retrying":
                report.retries.append(payload)
            if event == "workflow.node.retry_exhausted":
                report.retries.append({"exhausted": True, **payload})
            if event in {"workflow.node.completed", "workflow.node.paused", "workflow.node.cancelled",
                         "workflow.node.failed", "workflow.node.timed_out"}:
                node = str(payload.get("node") or "")
                active_nodes.pop(node, None)
                report.transitions.append({"event": event, **payload})
        elif event in {"run.end", "run.completed", "run.error", "run.cancelled", "run.timeout"}:
            report.status = payload.get("status") or ("completed" if event == "run.completed" else None)
    checkpoint_state = checkpoint.get("state") if isinstance(checkpoint, dict) else None
    recovery = checkpoint_state.get("tool_execution_recovery") \
        if isinstance(checkpoint_state, dict) else None
    if pending_tool is not None:
        recovery_matches = isinstance(recovery, dict) and (
            recovery.get("callId") == pending_tool.get("callId")
            or recovery.get("idempotencyKey") == pending_tool.get("idempotencyKey")
        )
        if recovery_matches:
            report.interrupted_tools.append({**pending_tool, "recovery": recovery})
        else:
            report.failures.append("trace ended with an unfinished tool.call")
    if pending_approval is not None:
        report.failures.append("trace ended with an unresolved approval request")
    if active_nodes:
        task = checkpoint.get("execution_task") if isinstance(checkpoint, dict) else None
        resumable_task = isinstance(task, dict) and str(task.get("status") or "") in {"pending", "running"}
        for node, started in active_nodes.items():
            if resumable_task and str(task.get("node") or "") == node:
                report.interrupted_nodes.append({**started, "executionTask": task})
            else:
                report.failures.append(f"trace ended with unfinished workflow node: {node}")
    if trace_spans:
        roots = [span for span in trace_spans.values()
                 if not _span_field(span, "parentSpanId", "parent_span_id")]
        if len(roots) != 1:
            report.failures.append(f"trace has {len(roots)} root spans")
        for span_id, span in trace_spans.items():
            parent = _span_field(span, "parentSpanId", "parent_span_id")
            if parent and parent not in trace_spans:
                report.failures.append(f"trace span {span_id} has missing parent {parent}")
            if int(_span_field(span, "durationMs", "duration_ms", 0) or 0) < 0:
                report.failures.append(f"trace span {span_id} has negative duration")
        for start in trace_spans:
            seen: set[str] = set()
            current = start
            while current:
                if current in seen:
                    report.failures.append(f"trace span cycle detected at {current}")
                    break
                seen.add(current)
                parent = _span_field(trace_spans.get(current, {}), "parentSpanId", "parent_span_id")
                current = str(parent) if parent else ""
        for span in trace_spans.values():
            kind = str(_span_field(span, "kind", "kind") or "")
            name = str(_span_field(span, "name", "name") or "")
            if kind == "node" and name not in event_nodes:
                report.failures.append(f"node span has no matching event: {name}")
            if kind == "tool" and name not in event_tools:
                report.failures.append(f"tool span has no matching event: {name}")
            if kind == "planner" and not has_planner_event:
                report.failures.append("planner span has no matching planner.action event")
            if kind == "run" and not has_run_event:
                report.failures.append("run span has no matching run lifecycle event")
    if checkpoint:
        action = checkpoint.get("last_action") or {}
        action_id = checkpoint.get("last_action_id")
        if action_id and action:
            actual = digest({"kind": action.get("kind"), "name": action.get("name"),
                             "args": action.get("args") or {}})
            if actual != action_id:
                report.failures.append("checkpoint last_action_id does not match last_action")
        checkpoint_action = checkpoint.get("action") or (checkpoint.get("state") or {}).get("last_action")
        checkpoint_id = checkpoint.get("action_id") or checkpoint.get("last_action_id")
        if checkpoint_action and checkpoint_id:
            expected = digest({"kind": checkpoint_action.get("kind"),
                               "name": checkpoint_action.get("name"),
                               "args": checkpoint_action.get("args") or {}})
            if expected != checkpoint_id:
                report.failures.append("checkpoint action_id does not match action")
    return report

def replay_trace(events: Iterable[dict[str, Any]]) -> list[ReplaySpan]:
    spans: dict[str, ReplaySpan] = {}
    ordered: list[ReplaySpan] = []
    for item in events:
        if item.get("event") != "trace.span":
            continue
        data = item.get("data") or item.get("payload") or {}
        span = ReplaySpan(str(_span_field(data, "spanId", "span_id", "")),
                          _span_field(data, "parentSpanId", "parent_span_id"),
                          str(_span_field(data, "kind", "kind", "")),
                          str(_span_field(data, "name", "name", "")),
                          str(_span_field(data, "status", "status", "ok")),
                          int(_span_field(data, "durationMs", "duration_ms", 0) or 0),
                          data.get("metadata") or {})
        spans[span.span_id] = span
        ordered.append(span)
    roots: list[ReplaySpan] = []
    for span in ordered:
        if span.parent_span_id and span.parent_span_id in spans:
            spans[span.parent_span_id].children.append(span)
        else:
            roots.append(span)
    return roots


def replay_production(events: Iterable[dict[str, Any]], *, checkpoint: dict[str, Any] | None = None,
                      collector_spans: dict[str, Any] | Iterable[dict[str, Any]] | None = None) -> ProductionReplay:
    """统一重放生产 trace 树和 runtime 控制流，不调用模型、工具或副作用。"""
    items = list(events)
    if collector_spans is not None:
        existing_span_ids = {
            str(_span_field(item.get("data") or item.get("payload") or {}, "spanId", "span_id") or "")
            for item in items if item.get("event") == "trace.span"
        }
        items.extend(item for item in normalize_otlp_spans(collector_spans)
                     if str((item.get("data") or {}).get("spanId") or "") not in existing_span_ids)
    execution = replay_execution(items, checkpoint=checkpoint)
    roots = replay_trace(items)
    event_names = [str(item.get("event") or item.get("name") or "") for item in items]
    failures = list(execution.failures)
    trace_items = [item.get("data") or item.get("payload") or {}
                   for item in items if item.get("event") == "trace.span"]
    trace_ids = {str(item.get("traceId") or item.get("trace_id") or "")
                 for item in trace_items}
    trace_ids.discard("")
    if len(trace_ids) > 1:
        failures.append("production trace contains multiple trace ids")
    return ProductionReplay(roots=roots, execution=execution,
                            event_names=event_names, failures=failures)
