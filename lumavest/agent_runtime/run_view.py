"""Canonical read-only projection of a persisted agent run."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Iterable

from .checkpoint import to_persisted_status
from .protocol import AgentEvent, event_to_item
from .replay import replay_production


@dataclass(frozen=True)
class RunView:
    """Single view contract shared by replay/API/UI adapters."""

    run_id: str
    status: str
    phase: str
    current_node: str | None = None
    active_workflow: str | None = None
    action: dict[str, Any] | None = None
    approval: dict[str, Any] | None = None
    items: list[dict[str, Any]] = field(default_factory=list)
    execution_replay: dict[str, Any] = field(default_factory=dict)
    attempt: int = 1
    policy_version: str = ""
    side_effect_state: str = "none"

    @classmethod
    def from_persisted(cls, run_id: str, events: Iterable[dict[str, Any]],
                       checkpoint: dict[str, Any] | None = None, *,
                       items: Iterable[dict[str, Any]] = ()) -> "RunView":
        event_items = list(events)
        checkpoint = checkpoint or {}
        replay = replay_production(event_items, checkpoint=checkpoint)
        state = checkpoint.get("state") or {}
        status = to_persisted_status(str(checkpoint.get("status") or replay.execution.status or "running"))
        action = checkpoint.get("last_action") or state.get("last_action")
        return cls(
            run_id=str(run_id), status=status,
            attempt=max(1, int(checkpoint.get("attempt") or state.get("run_attempt") or 1)),
            policy_version=str(checkpoint.get("policy_version") or state.get("policy_version") or ""),
            side_effect_state=str(checkpoint.get("side_effect_state") or state.get("side_effect_state") or "none"),
            phase=str(state.get("phase") or status),
            current_node=checkpoint.get("current_node") or state.get("current_node"),
            active_workflow=checkpoint.get("active_workflow") or state.get("active_workflow"),
            action=dict(action) if isinstance(action, dict) else None,
            approval=checkpoint.get("approval_request") or state.get("approval_request")
                     or state.get("pending_approval"),
            items=list(items),
            execution_replay=asdict(replay.execution),
        )

    @staticmethod
    def items_from_events(run_id: str, events: Iterable[dict[str, Any]],
                          turn_id: str = "") -> list[dict[str, Any]]:
        """Normalize durable event rows into the canonical protocol item list."""
        items = []
        for row in events:
            data = row.get("data") if isinstance(row, dict) else {}
            data = data if isinstance(data, dict) else {}
            item = data.get("item")
            if not isinstance(item, dict):
                item = event_to_item(
                    AgentEvent(str(row.get("event") or "event"), data),
                    run_id=run_id, turn_id=turn_id,
                    sequence=int(row.get("sequence") or 0),
                ).to_dict()
            items.append(item)
        return items

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_api_dict(self) -> dict[str, Any]:
        """Serialize the canonical view using the public API field names."""
        return {
            "runId": self.run_id, "status": self.status, "phase": self.phase,
            "attempt": self.attempt, "policyVersion": self.policy_version,
            "sideEffectState": self.side_effect_state,
            "currentNode": self.current_node, "activeWorkflow": self.active_workflow,
            "action": self.action, "approval": self.approval, "items": self.items,
            "executionReplay": self.execution_replay,
        }


__all__ = ["RunView"]
