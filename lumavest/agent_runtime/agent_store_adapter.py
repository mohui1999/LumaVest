"""把新 checkpoint/event 契约接到现有 agent_store。"""
from __future__ import annotations
from typing import Any
from .checkpoint import (CheckpointEnvelope, to_persisted_status, to_runtime_status,
                         validate_checkpoint_contract, validate_dependency_versions,
                         validate_graph_version)
from .protocol import AgentEvent, RunState, event_to_item
from .trace import TraceSpan
from .contracts import CONTRACT_VERSION, EVENT_SCHEMA_VERSION
from .workflows import CANONICAL_GRAPH_CONTENT_HASH, CANONICAL_GRAPH_VERSION

_EVENT_META = {
    "session.start": ("lifecycle", "session"),
    "intent.start": ("planning", "intent"), "intent.end": ("planning", "intent"),
    "planner.action": ("planning", "planner"), "agent.selection": ("planning", "planner"),
    "agent.spawn": ("execution", "agent"), "agent.status": ("execution", "agent"),
    "workflow.node.started": ("execution", "workflow"),
    "workflow.node.completed": ("execution", "workflow"),
    "workflow.node.paused": ("approval", "workflow"),
    "workflow.node.failed": ("execution", "workflow"),
    "workflow.node.recovery_blocked": ("recovery", "workflow"),
    "execution.recovered": ("recovery", "execution"),
    "execution.recovery_applied": ("recovery", "execution"),
    "node.execution_resolved": ("recovery", "execution"),
    "tool.call": ("execution", "tool"), "tool.result": ("execution", "tool"),
    "approval.request": ("approval", "approval"), "approval.granted": ("approval", "approval"),
    "widget.emit": ("result", "result"), "widget.patch": ("result", "result"),
    "run.verdict": ("result", "result"), "run.finalized": ("result", "result"),
    "run.end": ("terminal", "lifecycle"), "run.error": ("terminal", "error"),
    "run.cancelled": ("terminal", "lifecycle"), "run.timeout": ("terminal", "error"),
    "trace.span": ("telemetry", "trace"),
    "policy.combined": ("approval", "policy"),
    "side_effect.started": ("execution", "side_effect"),
    "side_effect.completed": ("execution", "side_effect"),
    "side_effect.failed": ("execution", "side_effect"),
    "side_effect.denied": ("approval", "side_effect"),
}


def trace_span_payload(
    span: TraceSpan,
    *,
    run_id: str | None = None,
    graph_id: str = "lumavest",
    graph_version: str = "1",
    graph_content_hash: str = "",
) -> dict[str, Any]:
    """Return the canonical trace event payload shared by all projections."""

    payload: dict[str, Any] = {
        "traceId": span.trace_id,
        "spanId": span.span_id,
        "parentSpanId": span.parent_span_id,
        "kind": span.kind,
        "name": span.name,
        "durationMs": span.duration_ms,
        "schemaVersion": span.schema_version,
        "contractVersion": CONTRACT_VERSION,
        "status": span.status,
        "metadata": span.metadata,
        "inputDigest": span.input_digest,
        "outputDigest": span.output_digest,
    }
    if run_id:
        payload["runId"] = run_id
    if graph_id:
        payload["graphId"] = graph_id
    if graph_version:
        payload["graphVersion"] = graph_version
    if graph_content_hash:
        payload["graphContentHash"] = graph_content_hash
    return payload

class AgentStoreAdapter:
    def __init__(self, run_id: str, *, graph_id: str = "lumavest", graph_version: str = "1",
                 graph_content_hash: str | None = None,
                 expected_dependency_versions: dict[str, Any] | None = None,
                 checkpoint_store: Any = None,
                 store_module: Any = None) -> None:
        if store_module is None:
            from lumavest.db import agent_store as store_module
        self.run_id, self.graph_id, self.graph_version, self.store = run_id, graph_id, graph_version, store_module
        self.graph_content_hash = graph_content_hash or (
            CANONICAL_GRAPH_CONTENT_HASH
            if graph_id == "lumavest" and graph_version == CANONICAL_GRAPH_VERSION
            else ""
        )
        self.expected_dependency_versions = dict(expected_dependency_versions or {})
        self.checkpoint_store = checkpoint_store

    def checkpoint(self, state: RunState, *, attempt: int | None = None) -> None:
        if attempt is None:
            attempt = int(state.values.get("node_attempt") or 0)
        envelope = CheckpointEnvelope.from_run_state(
            state, run_id=self.run_id, graph_id=self.graph_id,
            graph_version=self.graph_version,
            graph_content_hash=self.graph_content_hash,
            node_attempt=attempt,
        )
        persisted_status = to_persisted_status(state.status)
        envelope.status = persisted_status
        target = self.checkpoint_store or self.store
        save_checkpoint = getattr(target, "save_checkpoint", None)
        if callable(save_checkpoint):
            save_checkpoint(self.run_id, envelope.to_dict(), persisted_status)
        else:
            target.checkpoint(self.run_id, envelope.to_dict(), persisted_status)

    def event(self, state: RunState, event: AgentEvent) -> None:
        phase, item_type = _EVENT_META.get(event.event, ("execution", "event"))
        payload = {"graphId": self.graph_id, "graphVersion": self.graph_version,
                   "graphContentHash": self.graph_content_hash,
                   "workflow": state.active_workflow, "node": state.current_node,
                   "event": event.event, "phase": phase, "itemType": item_type,
                   "protocolVersion": 1, "eventSchemaVersion": EVENT_SCHEMA_VERSION,
                   "contractVersion": CONTRACT_VERSION, **event.payload}
        sequence = self.store.event(self.run_id, event.event, payload)
        if sequence is not None:
            payload["sequence"] = sequence
            item = event_to_item(
                AgentEvent(event.event, payload), run_id=self.run_id,
                turn_id=str(state.values.get("turn_id") or ""), sequence=sequence,
            ).to_dict()
            payload["item"] = item
            if isinstance(event.payload, dict):
                event.payload.setdefault("sequence", sequence)
                event.payload.setdefault("phase", phase)
                event.payload.setdefault("itemType", item_type)
                event.payload.setdefault("protocolVersion", 1)
                event.payload.setdefault("item", item)

    def trace(self, span: TraceSpan) -> None:
        self.store.event(
            self.run_id,
            "trace.span",
            trace_span_payload(
                span,
                run_id=self.run_id,
                graph_id=self.graph_id,
                graph_version=self.graph_version,
                graph_content_hash=self.graph_content_hash,
            ),
        )

    def load(self) -> tuple[CheckpointEnvelope, RunState]:
        target = self.checkpoint_store or self.store
        payload, status = target.load_checkpoint(self.run_id)
        if not isinstance(payload, dict) or not isinstance(payload.get("state"), dict):
            raise ValueError("checkpoint is not a canonical envelope")
        envelope = CheckpointEnvelope(
            run_id=str(payload.get("run_id") or self.run_id),
            graph_id=str(payload.get("graph_id") or self.graph_id),
            graph_version=str(payload.get("graph_version") or self.graph_version),
            graph_content_hash=str(payload.get("graph_content_hash") or ""),
            schema_version=str(payload.get("schema_version") or "lumavest.checkpoint/1"),
            contract_version=str(payload.get("contract_version") or CONTRACT_VERSION),
            attempt=max(1, int(payload.get("attempt") or 1)),
            policy_version=str(payload.get("policy_version") or ""),
            side_effect_state=str(payload.get("side_effect_state") or "none"),
            current_node=payload.get("current_node"),
            active_workflow=payload.get("active_workflow"),
            node_attempt=int(payload.get("node_attempt") or 0),
            last_action=payload.get("last_action"),
            last_action_id=payload.get("last_action_id"),
            last_action_status=payload.get("last_action_status"),
            last_transition=payload.get("last_transition"),
            approval_request=payload.get("approval_request"),
            execution_task=payload.get("execution_task"),
            policy_decision=payload.get("policy_decision"),
            side_effect=payload.get("side_effect"),
            status=to_runtime_status(str(payload.get("status") or status)),
            state=dict(payload["state"]),
            created_at=str(payload.get("created_at") or ""),
        )
        validate_graph_version(envelope, self.graph_version)
        validate_checkpoint_contract(
            envelope,
            expected_graph_content_hash=self.graph_content_hash or None,
        )
        validate_dependency_versions(envelope, self.expected_dependency_versions)
        restored = envelope.to_run_state()
        if envelope.last_action_id and envelope.last_action_status == "completed":
            action = envelope.last_action or {}
            if action.get("kind") == "tool":
                restored.values["recovery_action_id"] = envelope.last_action_id
        return envelope, restored
