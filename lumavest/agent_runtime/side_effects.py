"""Durable identity and authorization boundary for workflow side effects."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
from typing import Any

from .protocol import RunState


@dataclass(frozen=True)
class SideEffectRequest:
    effect_id: str
    effect_kind: str
    decision_id: str
    action_id: str
    run_id: str
    args_digest: str

    def to_dict(self) -> dict[str, str]:
        payload = asdict(self)
        payload.update({
            "effectId": self.effect_id, "effectKind": self.effect_kind,
            "decisionId": self.decision_id, "actionId": self.action_id,
            "runId": self.run_id, "argsDigest": self.args_digest,
        })
        return payload


class SideEffectPolicyError(RuntimeError):
    """Raised when a workflow side effect has no valid allowed decision."""


def authorize_side_effect(state: RunState, *, effect_kind: str,
                          args: dict[str, Any] | None = None) -> SideEffectRequest:
    decision = state.values.get("policy_decision") or {}
    if not isinstance(decision, dict) or decision.get("allowed") is not True:
        raise SideEffectPolicyError("side effect requires an allowed policy decision")
    decision_id = str(decision.get("decisionId") or decision.get("decision_id") or "")
    action = decision.get("action") or {}
    action_id = str(action.get("actionId") or state.values.get("last_action_id") or "")
    if not decision_id or not action_id:
        raise SideEffectPolicyError("side effect policy decision is missing identity")
    args_digest = _digest(args or {})
    effect_id = "effect_" + hashlib.sha256(
        f"{decision_id}:{effect_kind}:{args_digest}".encode("utf-8")
    ).hexdigest()[:32]
    return SideEffectRequest(
        effect_id=effect_id, effect_kind=effect_kind,
        decision_id=decision_id, action_id=action_id,
        run_id=str(state.values.get("run_id") or ""), args_digest=args_digest,
    )


def _digest(value: Any) -> str:
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


__all__ = ["SideEffectPolicyError", "SideEffectRequest", "authorize_side_effect"]
