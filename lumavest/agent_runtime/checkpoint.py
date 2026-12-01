"""统一 checkpoint envelope。"""
from __future__ import annotations
from dataclasses import asdict, dataclass, field
import hashlib
import json
from datetime import datetime, timezone
from typing import Any
from .protocol import RunState
from .contracts import (
    CHECKPOINT_SCHEMA_VERSION, CONTRACT_VERSION, validate_contract_version,
)

_NON_DURABLE_STATE_KEYS = frozenset({
    "gateway", "tool_context", "registry", "current_span_id", "load_pending_inputs",
    "emit_runtime_event",
    "claim_tool_execution", "complete_tool_execution", "claim_node_execution",
    "complete_node_execution", "fail_node_execution", "persist_tool_results",
    "claim_approval", "complete_approval",
    "claim_transition", "complete_transition",
    "resolve_tool_execution", "record_side_effect",
    "finalize_pending_inputs",
})

_RUNTIME_TO_PERSISTED_STATUS = {"completed": "done"}
_PERSISTED_TO_RUNTIME_STATUS = {"done": "completed"}


def to_persisted_status(status: str) -> str:
    """Convert an internal RuntimeState status to the durable/API contract."""
    return _RUNTIME_TO_PERSISTED_STATUS.get(str(status), str(status))


def to_runtime_status(status: str) -> str:
    """Convert a durable/API status back to the RuntimeState contract."""
    return _PERSISTED_TO_RUNTIME_STATUS.get(str(status), str(status))


def _durable_state(values: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in values.items() if key not in _NON_DURABLE_STATE_KEYS}


def transition_id(transition: dict[str, Any] | None) -> str | None:
    """Return a stable identity for a logical workflow transition."""
    if not transition:
        return None
    explicit = transition.get("transitionId")
    if explicit:
        return str(explicit)
    canonical = json.dumps(transition, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]

@dataclass
class CheckpointEnvelope:
    run_id: str
    graph_id: str = "lumavest"
    graph_version: str = "1"
    graph_content_hash: str = ""
    schema_version: str = CHECKPOINT_SCHEMA_VERSION
    contract_version: str = CONTRACT_VERSION
    attempt: int = 1
    policy_version: str = ""
    side_effect_state: str = "none"
    current_node: str | None = None
    active_workflow: str | None = None
    node_attempt: int = 0
    last_action: dict[str, Any] | None = None
    last_action_id: str | None = None
    last_action_status: str | None = None
    last_transition: dict[str, Any] | None = None
    transition_id: str | None = None
    approval_request: dict[str, Any] | None = None
    execution_task: dict[str, Any] | None = None
    policy_decision: dict[str, Any] | None = None
    side_effect: dict[str, Any] | None = None
    status: str = "running"
    state: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_run_state(cls, state: RunState, *, run_id: str, graph_id: str = "lumavest",
                       graph_version: str = "1", graph_content_hash: str = "",
                       node_attempt: int = 0) -> "CheckpointEnvelope":
        last_transition = state.values.get("last_transition")
        transition_key = transition_id(last_transition)
        if last_transition and "transitionId" not in last_transition:
            last_transition = dict(last_transition)
            last_transition["transitionId"] = transition_key
        return cls(
            run_id=run_id, graph_id=graph_id, graph_version=graph_version,
            graph_content_hash=graph_content_hash or str(
                state.values.get("graph_content_hash") or ""
            ),
            attempt=max(1, int(state.values.get("run_attempt") or 1)),
            policy_version=str(state.values.get("policy_version") or ""),
            side_effect_state=str(state.values.get("side_effect_state") or "none"),
            current_node=state.current_node, active_workflow=state.active_workflow,
            node_attempt=node_attempt, last_action=state.values.get("last_action"),
            last_action_id=state.values.get("last_action_id"),
            last_action_status=state.values.get("last_action_status"),
            last_transition=last_transition, transition_id=transition_key,
            approval_request=state.values.get("approval_request") or state.values.get("pending_approval"),
            execution_task=state.values.get("execution_task"),
            policy_decision=state.values.get("policy_decision"),
            side_effect=state.values.get("side_effect"),
            status=state.status, state=_durable_state(state.values),
        )

    def to_run_state(self) -> RunState:
        values = dict(self.state)
        values["node_attempt"] = self.node_attempt
        values["graph_id"] = self.graph_id
        values["graph_version"] = self.graph_version
        values["graph_content_hash"] = self.graph_content_hash
        values["run_attempt"] = self.attempt
        values["policy_version"] = self.policy_version
        values["side_effect_state"] = self.side_effect_state
        if self.last_action is not None:
            values["last_action"] = self.last_action
        if self.last_action_id is not None:
            values["last_action_id"] = self.last_action_id
        if self.last_action_status is not None:
            values["last_action_status"] = self.last_action_status
        if self.last_transition is not None:
            values["last_transition"] = self.last_transition
        if self.transition_id is not None:
            values["transition_id"] = self.transition_id
        if self.approval_request is not None:
            values["approval_request"] = self.approval_request
        if self.execution_task is not None:
            values["execution_task"] = self.execution_task
        if self.policy_decision is not None:
            values["policy_decision"] = self.policy_decision
        if self.side_effect is not None:
            values["side_effect"] = self.side_effect
        return RunState(values=values, active_workflow=self.active_workflow,
                        current_node=self.current_node, status=self.status)


def validate_graph_version(envelope: CheckpointEnvelope, expected: str) -> None:
    if envelope.graph_version != expected:
        raise ValueError(f"checkpoint graph version mismatch: {envelope.graph_version} != {expected}")


def validate_checkpoint_contract(
    envelope: CheckpointEnvelope,
    *,
    expected_graph_content_hash: str | None = None,
    expected_contract_version: str = CONTRACT_VERSION,
) -> None:
    """Validate the frozen W0 contract before a checkpoint is resumed."""
    if envelope.schema_version != CHECKPOINT_SCHEMA_VERSION:
        raise ValueError(
            f"checkpoint schema version mismatch: {envelope.schema_version} != "
            f"{CHECKPOINT_SCHEMA_VERSION}"
        )
    try:
        validate_contract_version(envelope.contract_version, expected_contract_version)
    except ValueError as exc:
        raise ValueError(str(exc)) from exc
    if expected_graph_content_hash and envelope.graph_content_hash != expected_graph_content_hash:
        raise ValueError(
            "checkpoint graph content hash mismatch: "
            f"{envelope.graph_content_hash} != {expected_graph_content_hash}"
        )


def validate_dependency_versions(envelope: CheckpointEnvelope,
                                 expected: dict[str, Any] | None = None) -> None:
    """严格校验恢复所依赖的 Skill/MCP 版本快照。"""
    if not expected:
        return
    actual = (envelope.state.get("runtime_metadata") or {})
    for key, wanted in expected.items():
        if key == "toolVersions":
            found = (actual.get("tools") or {}).get("versions")
        elif key == "skillVersions":
            found = (actual.get("skills") or {}).get("versions")
        else:
            found = actual.get(key)
        if found != wanted:
            raise ValueError(
                f"checkpoint dependency version mismatch: {key}: {found!r} != {wanted!r}"
            )
