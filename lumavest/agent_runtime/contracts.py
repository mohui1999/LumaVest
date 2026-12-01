"""LumaVest Agent runtime 的版本化契约和稳定 identity。

W0 只冻结可跨模块共享的 contract，不改变执行拓扑。后续 Runtime、
App Server、Store 和 Eval 都应复用这里的 schema/version/hash 规则。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from typing import Any, Mapping


CONTRACT_VERSION = "lumavest.contract/1"
ACTION_SCHEMA_VERSION = "lumavest.action/1"
EVENT_SCHEMA_VERSION = "lumavest.event/1"
ITEM_SCHEMA_VERSION = "lumavest.item/1"
TOOL_CALL_SCHEMA_VERSION = "lumavest.tool_call/1"
TOOL_RESULT_SCHEMA_VERSION = "lumavest.tool_result/1"
CHECKPOINT_SCHEMA_VERSION = "lumavest.checkpoint/1"
TRACE_SCHEMA_VERSION = "lumavest.trace/1"
GRAPH_SCHEMA_VERSION = "lumavest.graph/1"

ACTION_KINDS = frozenset({"tool", "workflow", "ask_user", "finish"})


class ContractError(ValueError):
    """Raised when a versioned runtime contract is malformed."""


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), default=str)


def content_hash(value: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def action_identity(kind: str, name: str, args: Mapping[str, Any] | None = None) -> str:
    """Return the stable identity used by planner, checkpoint and replay."""
    kind_text = str(kind or "").strip()
    name_text = str(name or "").strip()
    if kind_text not in ACTION_KINDS:
        raise ContractError(f"unsupported action kind: {kind_text}")
    if not name_text:
        raise ContractError("action name is required")
    if args is not None and not isinstance(args, Mapping):
        raise ContractError("action args must be an object")
    return content_hash({"kind": kind_text, "name": name_text, "args": dict(args or {})})[:71]


def graph_content_hash(
    graph_id: str,
    graph_version: str,
    contract: Mapping[str, Any],
    *,
    dependency_versions: Mapping[str, Any] | None = None,
) -> str:
    """Hash topology plus dependency manifests for checkpoint compatibility."""
    graph_id_text = str(graph_id or "").strip()
    graph_version_text = str(graph_version or "").strip()
    if not graph_id_text or not graph_version_text:
        raise ContractError("graph id and graph version are required")
    return content_hash({
        "schemaVersion": GRAPH_SCHEMA_VERSION,
        "graphId": graph_id_text,
        "graphVersion": graph_version_text,
        "contract": contract,
        "dependencies": dict(dependency_versions or {}),
    })


@dataclass(frozen=True)
class ActionEnvelope:
    """Versioned action contract shared by Planner, Workflow and replay."""

    action_id: str
    kind: str
    name: str
    args: dict[str, Any] = field(default_factory=dict)
    reason: str = ""
    parent_action_id: str | None = None
    attempt: int = 1
    idempotency_key: str = ""
    graph_version: str = ""
    graph_content_hash: str = ""
    schema_version: str = ACTION_SCHEMA_VERSION
    contract_version: str = CONTRACT_VERSION

    def __post_init__(self) -> None:
        if not str(self.action_id).strip():
            raise ContractError("actionId is required")
        if self.kind not in ACTION_KINDS:
            raise ContractError(f"unsupported action kind: {self.kind}")
        if not str(self.name).strip():
            raise ContractError("action name is required")
        if not isinstance(self.args, dict):
            raise ContractError("action args must be an object")
        if isinstance(self.attempt, bool) or int(self.attempt) < 1:
            raise ContractError("action attempt must be positive")
        if not self.idempotency_key:
            object.__setattr__(self, "idempotency_key", self.action_id)

    @classmethod
    def from_action(
        cls,
        action: Any,
        *,
        action_id: str | None = None,
        parent_action_id: str | None = None,
        attempt: int = 1,
        graph_version: str = "",
        graph_content_hash: str = "",
    ) -> "ActionEnvelope":
        kind = str(getattr(action, "kind", "") or "")
        name = str(getattr(action, "name", "") or "")
        args = dict(getattr(action, "args", {}) or {})
        reason = str(getattr(action, "reason", "") or "")
        return cls(
            action_id=action_id or action_identity(kind, name, args),
            kind=kind,
            name=name,
            args=args,
            reason=reason,
            parent_action_id=parent_action_id,
            attempt=attempt,
            graph_version=graph_version,
            graph_content_hash=graph_content_hash,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schemaVersion": self.schema_version,
            "contractVersion": self.contract_version,
            "actionId": self.action_id,
            "parentActionId": self.parent_action_id,
            "kind": self.kind,
            "name": self.name,
            "args": dict(self.args),
            "reason": self.reason,
            "attempt": self.attempt,
            "idempotencyKey": self.idempotency_key,
            "graphVersion": self.graph_version,
            "graphContentHash": self.graph_content_hash,
        }


def validate_contract_version(actual: str, expected: str = CONTRACT_VERSION) -> None:
    if str(actual or "") != str(expected):
        raise ContractError(f"contract version mismatch: {actual!r} != {expected!r}")


__all__ = [
    "ACTION_KINDS", "ACTION_SCHEMA_VERSION", "ActionEnvelope", "CHECKPOINT_SCHEMA_VERSION",
    "CONTRACT_VERSION", "ContractError", "EVENT_SCHEMA_VERSION", "GRAPH_SCHEMA_VERSION",
    "ITEM_SCHEMA_VERSION", "TOOL_CALL_SCHEMA_VERSION", "TOOL_RESULT_SCHEMA_VERSION",
    "TRACE_SCHEMA_VERSION", "action_identity", "canonical_json", "content_hash",
    "graph_content_hash", "validate_contract_version",
]

