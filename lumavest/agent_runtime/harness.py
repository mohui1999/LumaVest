"""Canonical lifecycle identities and transition rules for the Agent Harness.

This module is deliberately dependency-free.  App Server, runtime and store
adapters use the same small contract so a transport cannot invent a second
Session/Task/Run state machine.
"""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Any


class LifecycleError(ValueError):
    """Raised when a lifecycle identity or transition is invalid."""


SESSION_STATUSES = frozenset({"active", "closed", "archived"})
TASK_STATUSES = frozenset({
    "accepted", "running", "awaiting_approval", "interrupted",
    "completed", "failed", "cancelled", "timeout", "expired", "cloned",
})
RUN_STATUSES = frozenset({
    "starting", "running", "awaiting_approval", "resume_blocked",
    "completed", "failed", "cancelled", "timeout", "unknown",
})
APPROVAL_STATUSES = frozenset({
    "requested", "approved", "rejected", "expired", "recovery_required",
})

_TRANSITIONS: dict[str, dict[str, frozenset[str]]] = {
    "session": {
        "active": frozenset({"closed", "archived"}),
        "archived": frozenset({"active"}),
        "closed": frozenset(),
    },
    "task": {
        "accepted": frozenset({"running", "awaiting_approval", "cloned", "cancelled"}),
        "running": frozenset({"awaiting_approval", "completed", "failed", "cancelled", "timeout", "interrupted"}),
        "awaiting_approval": frozenset({"running", "failed", "expired", "cancelled"}),
        "interrupted": frozenset({"running", "cancelled", "failed"}),
        "cloned": frozenset({"accepted", "running", "cancelled"}),
        "completed": frozenset(),
        "failed": frozenset(),
        "cancelled": frozenset(),
        "timeout": frozenset(),
        "expired": frozenset(),
    },
    "run": {
        "starting": frozenset({"running", "awaiting_approval", "failed", "cancelled"}),
        "running": frozenset({"awaiting_approval", "resume_blocked", "completed", "failed", "cancelled", "timeout", "unknown"}),
        "awaiting_approval": frozenset({"running", "failed", "cancelled", "unknown"}),
        "resume_blocked": frozenset({"running", "failed", "cancelled"}),
        "unknown": frozenset({"running", "failed", "cancelled"}),
        "completed": frozenset(),
        "failed": frozenset(),
        "cancelled": frozenset(),
        "timeout": frozenset(),
    },
    "approval": {
        "requested": frozenset({"approved", "rejected", "expired", "recovery_required"}),
        "recovery_required": frozenset({"approved", "rejected", "expired"}),
        "approved": frozenset(),
        "rejected": frozenset(),
        "expired": frozenset(),
    },
}


def transition(kind: str, current: str, target: str) -> str:
    """Validate and return one lifecycle transition."""

    try:
        allowed = _TRANSITIONS[kind][current]
    except KeyError as exc:
        raise LifecycleError(f"unknown {kind} lifecycle state: {current}") from exc
    if target not in _TRANSITIONS[kind]:
        raise LifecycleError(f"unknown {kind} lifecycle state: {target}")
    if target != current and target not in allowed:
        raise LifecycleError(f"invalid {kind} transition: {current} -> {target}")
    return target


def digest_action(*, tool: str, args: Any, action_id: str | None = None) -> str:
    """Return a stable digest for approval and side-effect fencing."""

    payload = {"tool": str(tool), "args": args, "actionId": action_id or ""}
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + sha256(encoded.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class RunAttempt:
    run_id: str
    task_id: str
    session_id: str
    attempt: int = 1
    status: str = "starting"
    graph_version: str = "1"
    policy_version: str = ""
    side_effect_state: str = "none"
    successor_of: str | None = None
    reason: str = ""

    def __post_init__(self) -> None:
        for value, name in ((self.run_id, "runId"), (self.task_id, "taskId"), (self.session_id, "sessionId")):
            if not str(value).strip():
                raise LifecycleError(f"{name} is required")
        if self.attempt < 1:
            raise LifecycleError("attempt must be positive")
        if self.status not in RUN_STATUSES:
            raise LifecycleError(f"unknown run lifecycle state: {self.status}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "runId": self.run_id, "taskId": self.task_id, "sessionId": self.session_id,
            "attempt": self.attempt, "status": self.status,
            "graphVersion": self.graph_version, "policyVersion": self.policy_version,
            "sideEffectState": self.side_effect_state, "successorOf": self.successor_of,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class ApprovalRecord:
    approval_id: str
    run_id: str
    action_id: str
    args_digest: str
    policy_version: str = ""
    status: str = "requested"
    tool: str = ""
    decided_by: str | None = None
    expires_at: str | None = None

    def __post_init__(self) -> None:
        for value, name in ((self.approval_id, "approvalId"), (self.run_id, "runId"), (self.action_id, "actionId"), (self.args_digest, "argsDigest")):
            if not str(value).strip():
                raise LifecycleError(f"{name} is required")
        if self.status not in APPROVAL_STATUSES:
            raise LifecycleError(f"unknown approval status: {self.status}")

    def matches(self, *, run_id: str, action_id: str, args_digest: str, policy_version: str | None = None) -> bool:
        return (
            self.run_id == run_id and self.action_id == action_id
            and self.args_digest == args_digest
            and (policy_version is None or self.policy_version == policy_version)
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "approvalId": self.approval_id, "runId": self.run_id,
            "actionId": self.action_id, "argsDigest": self.args_digest,
            "policyVersion": self.policy_version, "status": self.status,
            "tool": self.tool, "decidedBy": self.decided_by,
            "expiresAt": self.expires_at,
        }


__all__ = [
    "ApprovalRecord", "APPROVAL_STATUSES", "LifecycleError", "RunAttempt",
    "RUN_STATUSES", "SESSION_STATUSES", "TASK_STATUSES", "digest_action",
    "transition",
]
