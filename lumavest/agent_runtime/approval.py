"""统一的 runtime 权限与审批决策。"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from lumavest.tools import ToolSpec
from lumavest.policy import PolicyDecision

_LEVELS = {"read": 0, "network": 1, "write": 2, "trade": 3}
_PERMISSION_ALIASES = {
    "read_only": "read",
    "readonly": "read",
    "read": "read",
    "network": "network",
    "external_network": "network",
    "write": "write",
    "database_write": "write",
    "trade": "trade",
}


def normalize_permission(value: Any, *, default: str | None = None) -> str | None:
    """Normalize manifest/runtime permission names to the canonical four levels."""

    normalized = _PERMISSION_ALIASES.get(str(value or "").strip().lower())
    return normalized if normalized is not None else default


# Backward-compatible name for callers that still import the old contract.
ApprovalDecision = PolicyDecision


@dataclass(frozen=True)
class ApprovalPolicy:
    max_permission: str = "network"
    deny_trade: bool = True
    approval_timeout_sec: float = 900.0

    def evaluate(self, spec: ToolSpec, state: dict[str, Any]) -> ApprovalDecision:
        # Registry adapters may expose a minimal spec in tests or remote
        # registries; an omitted permission is safely treated as read-only.
        spec_id = str(getattr(spec, "id", None) or getattr(spec, "name", None) or "")
        raw_permission = getattr(spec, "permission", None)
        permission = normalize_permission(raw_permission, default="read")
        if raw_permission not in (None, "") and permission is None:
            return ApprovalDecision(False, reason="unknown tool permission",
                                    permission_context={"toolId": spec_id,
                                                         "requested": str(raw_permission)},
                                    policy="approval")
        node_ceiling = normalize_permission(state.get("active_node_permission_ceiling"))
        runtime_ceiling = normalize_permission(self.max_permission, default="read") or "read"
        matched_skill_ids: list[str] = []
        skill_limits: list[str] = []
        for skill in state.get("skill_constraints") or []:
            if not isinstance(skill, dict):
                return ApprovalDecision(False, reason="malformed skill permission constraint",
                                        permission_context={"toolId": spec_id},
                                        policy="approval")
            if not spec_id or spec_id not in (skill.get("tools") or []):
                continue
            matched_skill_ids.append(str(skill.get("id") or ""))
            declared_levels = [
                normalized for declared in skill.get("permissions") or []
                if (normalized := normalize_permission(declared)) is not None
            ]
            if declared_levels:
                # Permissions inside one Skill form its declared capability
                # set, so that Skill takes its highest declared level. Every
                # matching Skill is then a separate constraint and the final
                # merge intersects those per-Skill ceilings.
                skill_limits.append(max(declared_levels, key=lambda level: _LEVELS[level]))
        skill_ceiling = (
            min(skill_limits, key=lambda level: _LEVELS[level])
            if skill_limits else None
        )
        ceilings = [runtime_ceiling]
        if node_ceiling:
            ceilings.append(node_ceiling)
        if skill_ceiling:
            ceilings.append(skill_ceiling)
        effective_ceiling = min(ceilings, key=lambda level: _LEVELS[level])
        context = {
            "requested": permission,
            "runtimeCeiling": runtime_ceiling,
            "nodeCeiling": node_ceiling,
            "skillCeiling": skill_ceiling,
            "effectiveCeiling": effective_ceiling,
            "matchedSkillIds": [item for item in matched_skill_ids if item],
            "toolId": spec_id,
            "toolSource": str(getattr(spec, "source", "") or ""),
            "toolVersion": str(getattr(spec, "version", "") or ""),
        }
        if self.deny_trade and permission == "trade":
            return ApprovalDecision(False, reason="trade actions are permanently disabled",
                                    permission_context=context, policy="approval")
        if skill_ceiling and _LEVELS[permission] > _LEVELS[skill_ceiling]:
            return ApprovalDecision(False, reason="tool exceeds matched skill permission",
                                    permission_context=context, policy="approval")

        # Node and Skill ceilings are hard boundaries. The runtime ceiling can
        # still permit a user approval for write, preserving the existing
        # write-confirmation flow while never allowing a node/Skill escalation.
        approved = set(state.get("approved_tools") or [])
        needs_approval = bool(getattr(spec, "requires_confirm", False)) or permission == "write"
        exceeds_hard_ceiling = any(
            ceiling is not None and _LEVELS[permission] > _LEVELS[ceiling]
            for ceiling in (node_ceiling, skill_ceiling)
        )
        if exceeds_hard_ceiling or (
            _LEVELS[permission] > _LEVELS[runtime_ceiling]
            and not (permission == "write" and needs_approval)
        ):
            return ApprovalDecision(
                False,
                reason=f"permission exceeds effective ceiling: {permission} > {effective_ceiling}",
                permission_context=context,
                policy="approval",
            )
        if needs_approval and spec.id not in approved:
            context["approvalRequired"] = True
            return ApprovalDecision(True, requires_approval=True,
                                    reason="explicit user approval required",
                                    permission_context=context, policy="approval")
        context["approvalRequired"] = False
        return ApprovalDecision(True, permission_context=context, policy="approval")


__all__ = ["ApprovalDecision", "ApprovalPolicy", "normalize_permission"]
