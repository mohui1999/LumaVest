"""Runtime composition point for cross-cutting policy decisions."""
from __future__ import annotations

from typing import Any
from pathlib import Path

from lumavest.policy import PolicyDecision
from lumavest.tools.process_policy import ProcessExecutionPolicy
from .approval import ApprovalPolicy
from .financial_audit_gate import FinancialAuditGate, default_financial_audit_gate
from .protocol import Action, RunState
from .trace import digest


class PolicyDecisionEngine:
    """Compose policy contributors and bind the result to one action.

    Fixed order (fail-closed):
    binding → financial audit gate → approval → execution(sandbox/network/credential)
    """

    def __init__(self, approval_policy: ApprovalPolicy, *, policy_version: str = "policy-v1",
                 execution_policy: ProcessExecutionPolicy | None = None,
                 financial_gate: FinancialAuditGate | None = None) -> None:
        self.approval_policy = approval_policy
        self.policy_version = policy_version
        self.execution_policy = execution_policy
        self.financial_gate = financial_gate or default_financial_audit_gate()

    def evaluate_node(self, workflow: str, node: str, state: RunState) -> PolicyDecision:
        if not str(workflow or "").strip() or not str(node or "").strip():
            return PolicyDecision(False, reason="workflow node identity is required",
                                  policy="workflow", policy_version=self.policy_version)
        action = {
            "kind": "workflow.node", "name": f"{workflow}.{node}",
            "actionId": f"workflow:{workflow}:{node}",
        }
        ceiling = state.values.get("active_node_permission_ceiling")
        workflow_decision = PolicyDecision(
            allowed=True,
            permission_context={"nodeCeiling": ceiling, "workflow": workflow, "node": node},
            controls={"execution": state.values.get("execution_environment") or "local"},
            policy="workflow",
        ).bind_action(action=action, policy_version=self.policy_version)
        financial = self.financial_gate.evaluate_node(
            workflow=workflow, node=node, state=state.values,
        )
        # Node-level MUTATE (ingest.commit) 必须通过金融阶梯；CONFIRM/DISCLOSE 只标注风险
        return PolicyDecision.combine(
            [financial, workflow_decision], action=action, policy_version=self.policy_version,
        )

    def evaluate_tool(self, action: Action, spec: Any, state: RunState) -> PolicyDecision:
        expected_action_id = digest({"kind": action.kind, "name": action.name,
                                     "args": action.args or {}})
        # ``last_action_id`` identifies the previous planner action and is not
        # a binding for the tool currently being evaluated.  Only explicit
        # approval/policy bindings constrain the candidate action.
        approved_action = state.values.get("approved_action") or {}
        policy_binding = state.values.get("policy_action_id")
        bound_action_id = str(
            (approved_action.get("actionId") if isinstance(approved_action, dict) else "")
            or policy_binding or ""
        )
        if bound_action_id and bound_action_id != expected_action_id:
            return PolicyDecision(
                False, reason="tool action binding does not match runtime state",
                permission_context={"expectedActionId": expected_action_id,
                                     "runtimeActionId": bound_action_id},
                policy="binding", policy_version=self.policy_version,
            ).bind_action(action={"kind": action.kind, "name": action.name,
                                  "actionId": expected_action_id},
                          policy_version=self.policy_version)
        action_id = expected_action_id
        action_payload = {
            "kind": action.kind, "name": action.name, "argsDigest": _args_digest(action.args),
            "actionId": action_id,
        }
        permission = str(getattr(spec, "permission", None) or "read")
        financial = self.financial_gate.evaluate_tool(
            tool_id=str(getattr(spec, "id", None) or action.name),
            permission=permission, state=state.values, action=action_payload,
        )
        approval = self.approval_policy.evaluate(spec, state.values)
        contributors = [financial, approval]
        if self.execution_policy and _requires_process_policy(spec):
            credential_source = "manifest" if str(getattr(spec, "source", "")) == "mcp" else "none"
            requested_permission = (
                "network" if _can_reach_network(spec)
                else permission
            )
            contributors.append(self.execution_policy.evaluate(
                requested_permission=requested_permission,
                credential_access=credential_source == "manifest",
                credential_source=credential_source,
            ))
        return PolicyDecision.combine(
            contributors, action=action_payload, policy_version=self.policy_version,
        )


def _args_digest(args: dict[str, Any]) -> str:
    # Importing the runtime trace module here would create a policy/runtime
    # dependency cycle; the digest only needs to be stable and non-sensitive.
    import hashlib
    import json
    canonical = json.dumps(args or {}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _requires_process_policy(spec: Any) -> bool:
    source = str(getattr(spec, "source", "") or "")
    tool_id = str(getattr(spec, "id", "") or "")
    return source == "mcp" or tool_id in {"builtin:shell.run", "builtin:analysis.python"}


def _can_reach_network(spec: Any) -> bool:
    source = str(getattr(spec, "source", "") or "")
    tool_id = str(getattr(spec, "id", "") or "")
    return source == "mcp" or tool_id in {"builtin:shell.run", "builtin:analysis.python"}


__all__ = ["PolicyDecisionEngine"]
