"""Cross-cutting policy decision contract."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import json
from typing import Any, Iterable


@dataclass(frozen=True)
class PolicyDecision:
    """One serializable policy result shared by runtime adapters."""

    allowed: bool
    requires_approval: bool = False
    reason: str = ""
    permission_context: dict[str, Any] = field(default_factory=dict)
    controls: dict[str, Any] = field(default_factory=dict)
    policy: str = "runtime"
    decision_id: str = ""
    policy_version: str = "policy-v1"
    action: dict[str, Any] = field(default_factory=dict)
    contributors: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        # Keep the existing Python-facing snake_case fields while exposing
        # stable wire aliases for durable events and API consumers.
        payload.update({
            "decisionId": self.decision_id,
            "requiresApproval": self.requires_approval,
            "permissionContext": dict(self.permission_context),
            "policyVersion": self.policy_version,
            "contributors": [dict(item) for item in self.contributors],
        })
        return payload

    def bind_action(self, *, action: dict[str, Any], action_id: str = "",
                    policy_version: str | None = None) -> "PolicyDecision":
        """Bind this result to an action without changing its allow/deny semantics."""
        bound_action = dict(action)
        stable_action_id = str(action_id or bound_action.get("actionId") or "")
        if stable_action_id:
            bound_action["actionId"] = stable_action_id
        version = str(policy_version or self.policy_version or "policy-v1")
        decision_id = self.decision_id or _decision_id(
            bound_action, version, self.policy, self.permission_context,
        )
        return type(self)(
            allowed=self.allowed,
            requires_approval=self.requires_approval,
            reason=self.reason,
            permission_context=dict(self.permission_context),
            controls=dict(self.controls),
            policy=self.policy,
            decision_id=decision_id,
            policy_version=version,
            action=bound_action,
            contributors=tuple(dict(item) for item in self.contributors),
        )

    @classmethod
    def combine(cls, decisions: Iterable["PolicyDecision"], *,
                action: dict[str, Any] | None = None,
                policy_version: str = "policy-v1") -> "PolicyDecision":
        """Combine checks with fail-closed semantics."""
        items = list(decisions)
        if not items:
            return cls(allowed=True, policy_version=policy_version,
                       action=dict(action or {}))
        denied = next((item for item in items if not item.allowed), None)
        combined = cls(
            allowed=denied is None,
            requires_approval=denied is None and any(item.requires_approval for item in items),
            reason=denied.reason if denied else next(
                (item.reason for item in items if item.reason), ""
            ),
            permission_context={item.policy: dict(item.permission_context)
                                for item in items if item.permission_context},
            controls={item.policy: dict(item.controls) for item in items if item.controls},
            policy="composite",
            policy_version=policy_version,
            action=dict(action or next((item.action for item in items if item.action), {})),
            contributors=tuple({
                "policy": item.policy, "allowed": item.allowed,
                "requiresApproval": item.requires_approval,
                "reason": item.reason,
            } for item in items),
        )
        if combined.action:
            return combined.bind_action(action=combined.action, policy_version=policy_version)
        return combined


def _decision_id(action: dict[str, Any], policy_version: str, policy: str,
                 permission_context: dict[str, Any]) -> str:
    canonical = json.dumps({
        "action": action, "policyVersion": policy_version, "policy": policy,
        "permissionContext": permission_context,
    }, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "pd_" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]


__all__ = ["PolicyDecision"]
