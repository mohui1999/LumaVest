"""HybridRuntime 动态轨迹评估。"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Iterable
import json
from pathlib import Path
from .protocol import RunState
from .replay import ExecutionReplay, replay_execution, replay_production
from .checkpoint import to_runtime_status

@dataclass(frozen=True)
class TrajectoryCase:
    name: str
    must_visit: tuple[str, ...] = ()
    must_not_visit: tuple[str, ...] = ()
    max_tool_calls: int = 999
    expected_status: str | None = None
    planner_actions: tuple[dict[str, Any], ...] = ()
    expected_tool_calls: tuple[dict[str, Any], ...] = ()
    expected_tool_results: tuple[dict[str, Any], ...] = ()
    expected_approval_events: tuple[str, ...] = ()
    expected_trace_kinds: tuple[str, ...] = ()
    required_checkpoint_fields: tuple[str, ...] = ()
    expected_event_sequence: tuple[str, ...] = ()
    expected_execution_statuses: tuple[str, ...] = ()
    expected_retry_nodes: tuple[str, ...] = ()
    expected_approval: dict[str, Any] | None = None
    expected_checkpoint_status: str | None = None
    require_resume_event: bool = False
    min_planner_score: float | None = None
    expected_recovery_decisions: tuple[str, ...] = ()
    expected_resume_events: tuple[str, ...] = ()
    expected_execution_events: tuple[str, ...] = ()
    expected_policy_decisions: tuple[str, ...] = ()
    required_trace_metadata: tuple[str, ...] = ()
    expected_checkpoint_values: dict[str, Any] | None = None

@dataclass
class TrajectoryReport:
    case: str
    passed: bool
    failures: list[str] = field(default_factory=list)
    visited: list[str] = field(default_factory=list)
    tool_calls: int = 0
    actions: list[dict[str, Any]] = field(default_factory=list)
    approvals: list[str] = field(default_factory=list)
    planner_score: float = 1.0
    recovery_decisions: list[str] = field(default_factory=list)
    resume_events: list[str] = field(default_factory=list)
    execution_events: list[str] = field(default_factory=list)
    policy_decisions: list[str] = field(default_factory=list)

@dataclass
class EvalSummary:
    total: int
    passed: int
    failed: int
    reports: list[TrajectoryReport] = field(default_factory=list)

    @property
    def pass_rate(self) -> float:
        return self.passed / self.total if self.total else 1.0

def _trace_value(span: Any, key: str, default: Any = None) -> Any:
    if isinstance(span, dict):
        if key in span:
            return span[key]
        aliases = {
            "trace_id": "traceId", "span_id": "spanId", "parent_span_id": "parentSpanId",
            "duration_ms": "durationMs",
        }
        return span.get(aliases.get(key, key), default)
    return getattr(span, key, default)


def _nested_value(value: Any, path: str, default: Any = None) -> Any:
    """Read dotted metadata paths while accepting wire-style camelCase keys."""
    current = value
    for part in str(path).split("."):
        if not isinstance(current, dict):
            return default
        if part in current:
            current = current[part]
            continue
        camel = part.split("_")[0] + "".join(piece.title() for piece in part.split("_")[1:])
        if camel not in current:
            return default
        current = current[camel]
    return current


def evaluate_trajectory(case: TrajectoryCase, events: Iterable[dict[str, Any]], *, status: str | None = None,
                       trace: Iterable[Any] | None = None, checkpoint: dict[str, Any] | None = None,
                       execution_replay: ExecutionReplay | None = None) -> TrajectoryReport:
    visited, tools = [], 0
    planner_actions, tool_calls, tool_results = [], [], []
    approval_events, transitions, recovery_decisions = [], [], []
    resume_events, policy_decisions = [], []
    recovery_decision_keys: set[tuple[str, str, str]] = set()
    event_items = list(events)
    event_names = [str(item.get("event") or item.get("name") or "") for item in event_items]
    for item in event_items:
        event = item.get("event") or item.get("name")
        payload = item.get("data") or item.get("payload") or {}
        node = payload.get("node")
        if node: visited.append(str(node))
        if event in {"tool.call", "tool.span"} or (event == "trace.span" and payload.get("kind") == "tool"):
            tools += 1
        if event == "planner.action":
            planner_actions.append({key: payload.get(key) for key in ("kind", "name", "args")})
        elif event == "tool.call":
            tool_calls.append(payload)
        elif event == "tool.result":
            tool_results.append(payload)
        elif event == "approval.request":
            approval_events.append("requested")
        elif event == "approval.granted":
            approval_events.append("approved")
        elif event == "approval.rejected":
            approval_events.append("rejected")
        elif event in {"action.resumed", "run.resumed", "checkpoint.resumed"}:
            resume_events.append(str(event))
        elif event == "policy.combined":
            policy = payload.get("policy") or ""
            if policy:
                policy_decisions.append(str(policy))
        elif event in {"node.execution_resolved", "execution.recovered", "execution.recovery_applied"}:
            decision = payload.get("decision")
            if decision:
                recovery_key = (
                    str(payload.get("taskId") or payload.get("task_id") or ""),
                    str(payload.get("node") or ""),
                    str(decision),
                )
                if recovery_key not in recovery_decision_keys:
                    recovery_decision_keys.add(recovery_key)
                    recovery_decisions.append(str(decision))
        if event and event.startswith("workflow.node.") and payload.get("transitionId"):
            transitions.append(payload["transitionId"])
    failures = [f"missing required node: {node}" for node in case.must_visit if node not in visited]
    failures.extend(f"forbidden node visited: {node}" for node in case.must_not_visit if node in visited)
    if tools > case.max_tool_calls: failures.append(f"tool calls {tools} exceed limit {case.max_tool_calls}")
    if case.expected_status and status != case.expected_status:
        failures.append(f"status {status!r} != expected {case.expected_status!r}")
    planner_score = 1.0
    if case.planner_actions:
        expected = []
        for action in case.planner_actions:
            wanted = {key: action.get(key) for key in ("kind", "name")}
            if "args" in action:
                wanted["args"] = action.get("args")
            expected.append(wanted)
        compared = min(len(planner_actions), len(expected))
        matches = 0
        for actual, wanted in zip(planner_actions[:compared], expected[:compared]):
            fields = ("kind", "name") + (("args",) if "args" in wanted else ())
            if all(actual.get(field) == wanted.get(field) for field in fields):
                matches += 1
        planner_score = matches / max(len(expected), len(planner_actions), 1)
        shape_matches = len(planner_actions) == len(expected) and all(
            all(actual.get(field) == wanted.get(field)
                for field in (("kind", "name") + (("args",) if "args" in wanted else ())))
            for actual, wanted in zip(planner_actions, expected)
        )
        if not shape_matches:
            failures.append(f"planner actions {planner_actions!r} != expected {expected!r}")
        if len(planner_actions) > 1:
            repeated = sum(left == right for left, right in zip(planner_actions, planner_actions[1:]))
            planner_score = max(0.0, planner_score - repeated / len(planner_actions))
    if case.min_planner_score is not None and planner_score < case.min_planner_score:
        failures.append(
            f"planner score {planner_score:.3f} < minimum {case.min_planner_score:.3f}"
        )
    if case.expected_tool_calls:
        for index, expected_call in enumerate(case.expected_tool_calls):
            if index >= len(tool_calls):
                failures.append(f"missing expected tool call {index}")
                continue
            actual_call = tool_calls[index]
            for key in ("tool", "args", "argsDigest", "callId", "actionId"):
                if key in expected_call and actual_call.get(key) != expected_call[key]:
                    failures.append(
                        f"tool call {index} {key} {actual_call.get(key)!r} != {expected_call[key]!r}"
                    )
    if case.expected_tool_results:
        for index, expected_result in enumerate(case.expected_tool_results):
            if index >= len(tool_results):
                failures.append(f"missing expected tool result {index}")
                continue
            for key in ("ok", "tool", "status", "callId", "actionId", "output", "error"):
                if key in expected_result and tool_results[index].get(key) != expected_result[key]:
                    failures.append(
                        f"tool result {index} {key} {tool_results[index].get(key)!r} != {expected_result[key]!r}"
                    )
    if case.expected_approval_events and approval_events != list(case.expected_approval_events):
        failures.append(f"approval events {approval_events!r} != expected {list(case.expected_approval_events)!r}")
    if case.expected_recovery_decisions and recovery_decisions != list(case.expected_recovery_decisions):
        failures.append(
            f"recovery decisions {recovery_decisions!r} != expected {list(case.expected_recovery_decisions)!r}"
        )
    if case.expected_resume_events and resume_events != list(case.expected_resume_events):
        failures.append(f"resume events {resume_events!r} != expected {list(case.expected_resume_events)!r}")
    if case.expected_policy_decisions and policy_decisions != list(case.expected_policy_decisions):
        failures.append(
            f"policy decisions {policy_decisions!r} != expected {list(case.expected_policy_decisions)!r}"
        )
    if case.expected_approval:
        requests = [
            item.get("data") or item.get("payload") or {}
            for item in event_items if (item.get("event") or item.get("name")) == "approval.request"
        ]
        if not requests:
            failures.append("missing approval request for expected approval contract")
        else:
            for key, expected_value in case.expected_approval.items():
                if requests[0].get(key) != expected_value:
                    failures.append(
                        f"approval {key} {requests[0].get(key)!r} != expected {expected_value!r}"
                    )
    if case.require_resume_event and "action.resumed" not in event_names:
        failures.append("missing action.resumed event")
    if case.expected_event_sequence:
        cursor = 0
        for expected_event in case.expected_event_sequence:
            try:
                cursor = event_names.index(expected_event, cursor) + 1
            except ValueError:
                failures.append(f"missing event in expected sequence: {expected_event}")
                break
    execution_statuses = [
        str((item.get("data") or item.get("payload") or {}).get("status") or "")
        for item in event_items
        if str(item.get("event") or item.get("name") or "").startswith("execution.")
    ]
    if case.expected_execution_statuses and execution_statuses != list(case.expected_execution_statuses):
        failures.append(f"execution statuses {execution_statuses!r} != expected {list(case.expected_execution_statuses)!r}")
    execution_events = [str(item.get("event") or item.get("name") or "")
                        for item in event_items
                        if str(item.get("event") or item.get("name") or "").startswith("execution.")]
    if case.expected_execution_events and execution_events != list(case.expected_execution_events):
        failures.append(
            f"execution events {execution_events!r} != expected {list(case.expected_execution_events)!r}"
        )
    retry_nodes = [
        str((item.get("data") or item.get("payload") or {}).get("node") or "")
        for item in event_items
        if (item.get("event") or item.get("name")) == "workflow.node.retrying"
    ]
    if case.expected_retry_nodes and retry_nodes != list(case.expected_retry_nodes):
        failures.append(f"retry nodes {retry_nodes!r} != expected {list(case.expected_retry_nodes)!r}")
    for index, call in enumerate(tool_calls):
        if not call.get("tool") or not call.get("argsDigest"):
            failures.append(f"tool call {index} is missing tool or argsDigest")
    for index, result in enumerate(tool_results):
        if "ok" not in result:
            failures.append(f"tool result {index} is missing ok status")
    if trace is not None:
        spans = list(trace)
        roots = [span for span in spans if not _trace_value(span, "parent_span_id")]
        if not spans:
            failures.append("production trace is empty")
        elif len(roots) != 1:
            failures.append(f"production trace has {len(roots)} root spans")
        elif not all(_trace_value(span, "trace_id") == _trace_value(roots[0], "trace_id") for span in spans):
            failures.append("production trace contains multiple trace ids")
        if any(_trace_value(span, "duration_ms", -1) < 0 for span in spans):
            failures.append("production trace contains invalid duration")
        if case.expected_trace_kinds:
            actual_kinds = [str(_trace_value(span, "kind", "")) for span in spans]
            for kind in case.expected_trace_kinds:
                if kind not in actual_kinds:
                    failures.append(f"production trace missing span kind: {kind}")
        for span in spans:
            metadata = _trace_value(span, "metadata", {}) or {}
            if not isinstance(metadata, dict):
                failures.append("production trace span metadata is not an object")
        for field_name in case.required_trace_metadata:
            if not any(_nested_value(_trace_value(span, "metadata", {}) or {}, field_name) is not None
                       for span in spans):
                failures.append(f"production trace missing metadata: {field_name}")
    if checkpoint is not None and checkpoint.get("graph_version") is None:
        failures.append("checkpoint is missing graph_version")
    if checkpoint is not None:
        if case.expected_checkpoint_status:
            actual_status = checkpoint.get("status") or checkpoint.get("step")
            if actual_status != case.expected_checkpoint_status:
                failures.append(
                    f"checkpoint status {actual_status!r} != expected {case.expected_checkpoint_status!r}"
                )
        for field_name in case.required_checkpoint_fields:
            if field_name not in checkpoint and field_name not in (checkpoint.get("state") or {}):
                failures.append(f"checkpoint missing required field: {field_name}")
        for field_name, expected_value in (case.expected_checkpoint_values or {}).items():
            actual_value = checkpoint.get(field_name)
            if actual_value is None:
                actual_value = (checkpoint.get("state") or {}).get(field_name)
            if actual_value != expected_value:
                failures.append(
                    f"checkpoint {field_name} {actual_value!r} != expected {expected_value!r}"
                )
        transition = checkpoint.get("last_transition") or (checkpoint.get("state") or {}).get("last_transition")
        if transition is not None and not transition.get("transitionId"):
            failures.append("checkpoint last_transition is missing transitionId")
    if execution_replay is None and (trace is not None or checkpoint is not None):
        execution_replay = replay_execution(event_items, checkpoint=checkpoint)
    if execution_replay is not None:
        failures.extend(f"execution replay: {failure}" for failure in execution_replay.failures)
    return TrajectoryReport(case.name, not failures, failures, visited, tools,
                            planner_actions, approval_events, planner_score, recovery_decisions,
                            resume_events, execution_events, policy_decisions)

def load_trajectory_cases(path: str | Path) -> list[TrajectoryCase]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, list): raise ValueError("eval cases must be a list")
    return [TrajectoryCase(
        str(item["name"]), tuple(item.get("must_visit", ())), tuple(item.get("must_not_visit", ())),
        int(item.get("max_tool_calls", 999)), item.get("expected_status"),
        tuple(item.get("planner_actions", ())), tuple(item.get("expected_tool_calls", ())),
        tuple(item.get("expected_tool_results", ())), tuple(item.get("expected_approval_events", ())),
        tuple(item.get("expected_trace_kinds", ())), tuple(item.get("required_checkpoint_fields", ())),
        tuple(item.get("expected_event_sequence", ())), tuple(item.get("expected_execution_statuses", ())),
        tuple(item.get("expected_retry_nodes", ())),
        item.get("expected_approval"), item.get("expected_checkpoint_status"),
        bool(item.get("require_resume_event", False)), item.get("min_planner_score"),
        tuple(item.get("expected_recovery_decisions", ())),
        tuple(item.get("expected_resume_events", ())),
        tuple(item.get("expected_execution_events", ())),
        tuple(item.get("expected_policy_decisions", ())),
        tuple(item.get("required_trace_metadata", ())),
        item.get("expected_checkpoint_values"),
    ) for item in data if isinstance(item, dict) and item.get("name")]

class ScriptedPlanner:
    """Eval 用确定性 Planner，按场景顺序重放 Action。"""
    def __init__(self, actions: Iterable[dict[str, Any]]) -> None:
        self.actions = iter(actions)
    def __call__(self, _envelope: dict[str, Any]) -> dict[str, Any]:
        try: return {"action": next(self.actions)}
        except StopIteration: return {"action": {"kind": "finish", "name": "finish"}}

def run_trajectory_case(case: TrajectoryCase, runtime: Any, state: RunState, *, tools: set[str] | None = None) -> TrajectoryReport:
    events = runtime.run_until_pause(state, tools=tools)
    serialized = [{"event": event.event, "data": event.payload} for event in events]
    replay = replay_execution(serialized, checkpoint={"graph_version": state.values.get("graph_version")}
                              if state.values else None)
    return evaluate_trajectory(case, serialized, status=state.status,
                               trace=runtime.tracer.spans if getattr(runtime, "tracer", None) else None,
                               checkpoint={"graph_version": state.values.get("graph_version")} if state.values else None,
                               execution_replay=replay)


def evaluate_production_run(case: TrajectoryCase, run_id: str, *, store_module: Any = None,
                            collector_spans: dict[str, Any] | Iterable[dict[str, Any]] | None = None) -> TrajectoryReport:
    """Evaluate a persisted run using only its durable events/checkpoint."""
    if store_module is None:
        from lumavest.db import agent_store as store_module
    events = list(store_module.replay(run_id))
    checkpoint, persisted_status = store_module.load_checkpoint(run_id)
    production_replay = replay_production(events, checkpoint=checkpoint,
                                           collector_spans=collector_spans)
    trace = [item.get("data") or {} for item in events if item.get("event") == "trace.span"]
    for failure in production_replay.failures:
        if failure not in production_replay.execution.failures:
            production_replay.execution.failures.append(failure)
    return evaluate_trajectory(
        case, events, status=to_runtime_status(str(persisted_status)), trace=trace or None,
        checkpoint=checkpoint, execution_replay=production_replay.execution,
    )

def run_eval_suite(cases: Iterable[TrajectoryCase], runtime_factory: Any, *, tools: set[str] | None = None) -> EvalSummary:
    reports = []
    for case in cases:
        runtime, state = runtime_factory(case)
        reports.append(run_trajectory_case(case, runtime, state, tools=tools))
    passed = sum(report.passed for report in reports)
    return EvalSummary(len(reports), passed, len(reports) - passed, reports)

def run_eval_file(path: str | Path, runtime_factory: Any, *, tools: set[str] | None = None) -> EvalSummary:
    """加载 JSON 场景并批量执行；factory 可接收 (case, planner)。"""
    cases = load_trajectory_cases(path)
    def factory(case: TrajectoryCase):
        try:
            return runtime_factory(case, ScriptedPlanner(case.planner_actions))
        except TypeError:
            return runtime_factory(case)
    return run_eval_suite(cases, factory, tools=tools)
