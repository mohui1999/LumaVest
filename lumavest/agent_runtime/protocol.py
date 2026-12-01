"""动态编排与固定工作流共用的运行时数据契约。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal
import uuid
from .contracts import (
    EVENT_SCHEMA_VERSION, ITEM_SCHEMA_VERSION,
    TOOL_CALL_SCHEMA_VERSION, TOOL_RESULT_SCHEMA_VERSION,
)

ActionKind = Literal["tool", "workflow", "ask_user", "finish"]


class ProtocolError(ValueError):
    """Raised when a wire-level Agent Protocol object is malformed."""


def _required(value: Any, name: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ProtocolError(f"{name} 不能为空")
    return text


@dataclass(frozen=True)
class Action:
    kind: ActionKind
    name: str
    args: dict[str, Any] = field(default_factory=dict)
    reason: str = ""


@dataclass(frozen=True)
class ToolCallEnvelope:
    """Stable identity for one model-requested tool call."""

    call_id: str
    action_id: str
    tool: str
    args_digest: str
    turn_id: str = ""
    response_id: str | None = None
    attempt: int = 1
    idempotency_key: str = ""
    schema_version: str = TOOL_CALL_SCHEMA_VERSION

    @classmethod
    def create(cls, *, action_id: str, tool: str, args_digest: str,
               turn_id: str = "", response_id: str | None = None,
               attempt: int = 1, call_id: str | None = None) -> "ToolCallEnvelope":
        return cls(
            call_id=call_id or f"call-{uuid.uuid4().hex}", action_id=action_id,
            tool=tool, args_digest=args_digest, turn_id=turn_id,
            response_id=response_id, attempt=max(1, int(attempt)),
            idempotency_key=action_id,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "callId": self.call_id, "actionId": self.action_id,
            "tool": self.tool, "argsDigest": self.args_digest,
            "turnId": self.turn_id, "responseId": self.response_id,
            "attempt": self.attempt, "idempotencyKey": self.idempotency_key,
            "schemaVersion": self.schema_version,
        }


@dataclass(frozen=True)
class ToolResultEnvelope:
    """Stable result identity used by resume, replay and eval."""

    call_id: str
    action_id: str
    tool: str
    status: str
    ok: bool
    output: Any = None
    error: dict[str, Any] | None = None
    schema_version: str = TOOL_RESULT_SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "callId": self.call_id, "actionId": self.action_id,
            "tool": self.tool, "status": self.status, "ok": self.ok,
            "output": self.output, "error": self.error,
            "schemaVersion": self.schema_version,
        }


@dataclass(frozen=True)
class AgentEvent:
    event: str
    payload: dict[str, Any] = field(default_factory=dict)
    schema_version: str = EVENT_SCHEMA_VERSION


@dataclass(frozen=True)
class Item:
    """A durable, bidirectional unit carried by HTTP/SSE adapters."""

    id: str
    item_type: str
    status: str = "updated"
    run_id: str = ""
    turn_id: str = ""
    sequence: int = 0
    payload: dict[str, Any] = field(default_factory=dict)
    schema_version: str = ITEM_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _required(self.id, "item.id")
        _required(self.item_type, "item.item_type")
        if self.sequence < 0:
            raise ProtocolError("item.sequence 不能为负数")

    def to_dict(self) -> dict[str, Any]:
        return {"schemaVersion": self.schema_version, "id": self.id,
                "itemType": self.item_type, "status": self.status,
                "runId": self.run_id, "turnId": self.turn_id,
                "sequence": self.sequence, "payload": self.payload}


@dataclass(frozen=True)
class Approval:
    """Stable approval identity shared by request, decision and resume."""

    id: str
    run_id: str
    action_id: str
    status: Literal["requested", "approved", "rejected", "expired"] = "requested"
    tool: str = ""
    args_digest: str = ""
    reason: str = ""

    def __post_init__(self) -> None:
        for value, name in ((self.id, "approval.id"), (self.run_id, "approval.run_id"),
                            (self.action_id, "approval.action_id")):
            _required(value, name)

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "runId": self.run_id, "actionId": self.action_id,
                "status": self.status, "tool": self.tool,
                "argsDigest": self.args_digest, "reason": self.reason}


@dataclass(frozen=True)
class Run:
    """Run envelope; transport adapters must not invent lifecycle fields."""

    id: str
    status: Literal["running", "awaiting_confirmation", "completed", "failed", "cancelled", "timeout"] = "running"
    graph_id: str = "lumavest"
    graph_version: str = "1"
    turn_id: str = ""
    task_id: str = ""
    session_id: str = ""
    attempt: int = 1
    policy_version: str = ""
    side_effect_state: str = "none"
    current_node: str | None = None
    resumable: bool = False

    def __post_init__(self) -> None:
        _required(self.id, "run.id")
        _required(self.graph_id, "run.graph_id")
        _required(self.graph_version, "run.graph_version")
        if self.attempt < 1:
            raise ProtocolError("run.attempt 不能小于 1")

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "status": self.status, "graphId": self.graph_id,
                "graphVersion": self.graph_version, "turnId": self.turn_id,
                "taskId": self.task_id, "sessionId": self.session_id,
                "attempt": self.attempt, "policyVersion": self.policy_version,
                "sideEffectState": self.side_effect_state,
                "currentNode": self.current_node, "resumable": self.resumable}


@dataclass(frozen=True)
class Turn:
    """A user input and its associated run/item stream."""

    id: str
    session_id: str = ""
    query: str = ""
    status: str = "running"
    run_id: str = ""
    items: tuple[Item, ...] = ()

    def __post_init__(self) -> None:
        _required(self.id, "turn.id")

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "sessionId": self.session_id, "query": self.query,
                "status": self.status, "runId": self.run_id,
                "items": [item.to_dict() for item in self.items]}


@dataclass(frozen=True)
class CommandAck:
    """Response envelope for a client command sent to a live run."""

    command_id: str
    run_id: str
    command: str
    accepted: bool
    status: str = "accepted"
    error: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        _required(self.command_id, "commandAck.command_id")
        _required(self.run_id, "commandAck.run_id")
        _required(self.command, "commandAck.command")

    def to_dict(self) -> dict[str, Any]:
        return {"commandId": self.command_id, "runId": self.run_id,
                "command": self.command, "accepted": self.accepted,
                "status": self.status, "error": self.error}


def event_to_item(event: AgentEvent, *, run_id: str = "", turn_id: str = "",
                  sequence: int = 0) -> Item:
    """Project an internal event into the stable Item wire contract."""
    payload = dict(event.payload or {})
    payload.setdefault("eventSchemaVersion", event.schema_version)
    return Item(
        id=str(payload.get("itemId") or payload.get("id") or
               f"{run_id}:{sequence}:{event.event}"),
        item_type=str(payload.get("itemType") or event.event),
        status=str(payload.get("status") or "updated"), run_id=run_id,
        turn_id=turn_id, sequence=sequence, payload=payload,
    )


@dataclass
class NodeResult:
    state_patch: dict[str, Any] = field(default_factory=dict)
    events: list[AgentEvent] = field(default_factory=list)
    next_node: str | None = None
    status: str = "completed"


@dataclass
class RunState:
    values: dict[str, Any] = field(default_factory=dict)
    active_workflow: str | None = None
    current_node: str | None = None
    completed_nodes: list[str] = field(default_factory=list)
    status: str = "running"

    def patch(self, values: dict[str, Any]) -> None:
        self.values.update(values)
