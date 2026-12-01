"""金融操作审计门控（与通用 ApprovalPolicy 解耦）。

通用权限只回答 "read/network/write 够不够"。金融 Agent 还要回答：

1. 这一步属于哪类账本动作（观察 / 研判 / 披露 / 确认 / 写入 / 导出 / 管理 / 交易）
2. 写入前是否已经完成「披露 → 人工确认」阶梯
3. 确认人是否与规划/执行 Agent 职责分离
4. 预览 revision / decisionId 是否仍绑定当前载荷
5. 被拒绝后的同摘要载荷是否进入隔离期
6. 每一步是否留下可哈希链接的审计事实（不含密钥与原始凭据）

本模块是 PolicyDecision 的 **financial** contributor，也是 ingest.commit 等
副作用执行前的 fail-closed 检查器。它不替代 ApprovalPolicy / ExecutionPolicy。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import hashlib
import json
import time
from typing import Any, Mapping

from lumavest.policy import PolicyDecision


class FinancialOpClass(str, Enum):
    """金融操作审计阶梯上的步骤类别。"""

    OBSERVE = "observe"       # 只读行情/持仓
    ANALYZE = "analyze"       # 研报/辩论/组件产出
    DISCLOSE = "disclose"     # 向用户展示将写入的预览差分
    CONFIRM = "confirm"       # 人工确认（职责分离）
    MUTATE = "mutate"         # 账本写入（持仓/成交/股息/确认式写工具）
    EXPORT = "export"         # 数据离机
    ADMIN = "admin"           # 配置/扩展/凭据/进程
    TRADE = "trade"           # 永久拒绝


# 阶梯：MUTATE/EXPORT 前必须已密封的前置步骤
_REQUIRED_BEFORE_MUTATE = (FinancialOpClass.DISCLOSE, FinancialOpClass.CONFIRM)
_REQUIRED_BEFORE_EXPORT = (FinancialOpClass.DISCLOSE, FinancialOpClass.CONFIRM)

# Agent 身份不得充当 MUTATE/EXPORT 的确认主体
_AGENT_ACTOR_PREFIXES = ("agent:", "cio", "planner", "runtime", "system:")

_FABRICATED_ACCOUNTING = frozenset({
    "avgCost", "avg_cost", "currentPrice", "current_price",
    "marketValue", "market_value", "pnl", "pnlPct", "pnl_pct",
})

_MUTATE_TOOLS = frozenset({
    "builtin:ingest.holdings",
    "builtin:ingest.trades",
    "builtin:ingest.dividends",
})
_EXPORT_TOOLS = frozenset({
    "builtin:portfolio.export",
    "builtin:export.csv",
})
_ADMIN_TOOLS = frozenset({
    "builtin:shell.run",
    "builtin:analysis.python",
})
_OBSERVE_PREFIXES = (
    "builtin:portfolio.",
    "builtin:market.",
    "builtin:quote",
    "builtin:local.sql",
)


@dataclass(frozen=True)
class FinancialAuditStep:
    """一次可序列化的金融审计步骤事实。"""

    step_id: str
    op_class: FinancialOpClass
    run_id: str
    action_id: str
    decision_id: str
    actor: str
    status: str  # sealed | denied | consumed | rejected
    args_digest: str = ""
    preview_id: str = ""
    revision: str = ""
    previous_hash: str = ""
    record_hash: str = ""
    reason: str = ""
    sealed_at: float = 0.0
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "stepId": self.step_id,
            "opClass": self.op_class.value,
            "runId": self.run_id,
            "actionId": self.action_id,
            "decisionId": self.decision_id,
            "actor": self.actor,
            "status": self.status,
            "argsDigest": self.args_digest,
            "previewId": self.preview_id,
            "revision": self.revision,
            "previousHash": self.previous_hash,
            "recordHash": self.record_hash,
            "reason": self.reason,
            "sealedAt": self.sealed_at,
            "meta": dict(self.meta),
        }


@dataclass(frozen=True)
class FinancialAuditGate:
    """金融操作审计门控：分类 + 阶梯密封 + 职责分离 + 拒绝隔离。"""

    policy_version: str = "financial-audit-v1"
    require_human_confirm_for_mutate: bool = True
    require_disclose_before_mutate: bool = True
    quarantine_rejected_digests: bool = True

    # ---- classification -------------------------------------------------

    def classify_tool(self, tool_id: str, permission: str = "read") -> FinancialOpClass:
        tid = str(tool_id or "")
        perm = str(permission or "read")
        if perm == "trade" or tid.endswith(".trade") or "trade.execute" in tid:
            return FinancialOpClass.TRADE
        if tid in _EXPORT_TOOLS:
            return FinancialOpClass.EXPORT
        if tid in _ADMIN_TOOLS:
            return FinancialOpClass.ADMIN
        if tid in _MUTATE_TOOLS or perm == "write":
            return FinancialOpClass.MUTATE
        if tid.startswith("mcp:"):
            # MCP 可能触网或写本地；write 抬到 ADMIN，其余按研判边界并由执行策略收紧
            return FinancialOpClass.ADMIN if perm == "write" else FinancialOpClass.ANALYZE
        if any(tid.startswith(prefix) for prefix in _OBSERVE_PREFIXES):
            return FinancialOpClass.OBSERVE
        return FinancialOpClass.ANALYZE

    def classify_node(self, workflow: str, node: str) -> FinancialOpClass:
        wf = str(workflow or "")
        nd = str(node or "")
        if wf == "ingest":
            if nd in {"recognize_image", "normalize_positions", "validate_payload", "preview"}:
                return FinancialOpClass.DISCLOSE
            if nd == "approval_required":
                return FinancialOpClass.CONFIRM
            if nd in {"commit", "refresh_snapshot"}:
                return FinancialOpClass.MUTATE if nd == "commit" else FinancialOpClass.OBSERVE
        if wf == "research":
            return FinancialOpClass.ANALYZE
        return FinancialOpClass.ANALYZE

    # ---- policy contributor ---------------------------------------------

    def evaluate_tool(self, *, tool_id: str, permission: str, state: Mapping[str, Any],
                      action: Mapping[str, Any] | None = None) -> PolicyDecision:
        op = self.classify_tool(tool_id, permission)
        return self._evaluate_op(op, state=state, action=action or {
            "kind": "tool", "name": tool_id,
        }, subject=tool_id)

    def evaluate_node(self, *, workflow: str, node: str,
                      state: Mapping[str, Any]) -> PolicyDecision:
        op = self.classify_node(workflow, node)
        return self._evaluate_op(op, state=state, action={
            "kind": "workflow.node", "name": f"{workflow}.{node}",
            "actionId": f"workflow:{workflow}:{node}",
        }, subject=f"{workflow}.{node}")

    def _evaluate_op(self, op: FinancialOpClass, *, state: Mapping[str, Any],
                     action: Mapping[str, Any], subject: str) -> PolicyDecision:
        context = {
            "financialOpClass": op.value,
            "subject": subject,
            "ladder": [c.value for c in FinancialOpClass],
            "seals": _seal_summary(state),
        }
        if op is FinancialOpClass.TRADE:
            return PolicyDecision(
                False, reason="financial audit gate: trade is permanently denied",
                permission_context=context, policy="financial",
                policy_version=self.policy_version,
            ).bind_action(action=dict(action), policy_version=self.policy_version)

        if op is FinancialOpClass.MUTATE:
            ready = self.mutate_readiness(state)
            # 工具 / 工作流 / 副作用统一 fail-closed：未密封阶梯一律硬拒绝，
            # 禁止「只点工具批准」绕过 disclose→confirm。
            if not ready.allowed:
                return PolicyDecision(
                    False, reason=ready.reason,
                    permission_context={**context, **ready.detail, "ladderIncomplete": True},
                    policy="financial", policy_version=self.policy_version,
                ).bind_action(action=dict(action), policy_version=self.policy_version)
            return PolicyDecision(
                True, reason="financial audit ladder sealed for mutate",
                permission_context=context, policy="financial",
                policy_version=self.policy_version,
            ).bind_action(action=dict(action), policy_version=self.policy_version)

        if op is FinancialOpClass.EXPORT:
            ready = self.export_readiness(state)
            if not ready.allowed:
                return PolicyDecision(
                    False, reason=ready.reason, permission_context={**context, **ready.detail},
                    policy="financial", policy_version=self.policy_version,
                ).bind_action(action=dict(action), policy_version=self.policy_version)

        if op is FinancialOpClass.CONFIRM:
            # CONFIRM 本身允许进入 awaiting，但执行密封时再验职责分离
            return PolicyDecision(
                True, requires_approval=True,
                reason="financial audit gate: human confirm required",
                permission_context=context, policy="financial",
                policy_version=self.policy_version,
            ).bind_action(action=dict(action), policy_version=self.policy_version)

        if op is FinancialOpClass.ADMIN:
            return PolicyDecision(
                True, requires_approval=True,
                reason="financial audit gate: admin/process actions require explicit approval",
                permission_context=context, policy="financial",
                policy_version=self.policy_version,
            ).bind_action(action=dict(action), policy_version=self.policy_version)

        # OBSERVE / ANALYZE / DISCLOSE：允许推进，DISCLOSE 由 seal API 落账
        return PolicyDecision(
            True, reason=f"financial audit gate: {op.value} allowed",
            permission_context=context, policy="financial",
            policy_version=self.policy_version,
        ).bind_action(action=dict(action), policy_version=self.policy_version)

    # ---- ladder readiness -----------------------------------------------

    def mutate_readiness(self, state: Mapping[str, Any]) -> "GateReadiness":
        return self._ladder_readiness(state, required=_REQUIRED_BEFORE_MUTATE, label="mutate")

    def export_readiness(self, state: Mapping[str, Any]) -> "GateReadiness":
        return self._ladder_readiness(state, required=_REQUIRED_BEFORE_EXPORT, label="export")

    def _ladder_readiness(self, state: Mapping[str, Any], *,
                          required: tuple[FinancialOpClass, ...],
                          label: str) -> "GateReadiness":
        detail: dict[str, Any] = {"ladderTarget": label}
        if self.quarantine_rejected_digests:
            digest = str(state.get("financial_args_digest") or state.get("args_digest") or "")
            quarantine = set(state.get("financial_rejected_digests") or [])
            if digest and digest in quarantine:
                return GateReadiness(
                    False,
                    "financial audit gate: args digest is quarantined after rejection; "
                    "create a new preview revision",
                    {**detail, "argsDigest": digest},
                )

        seals = _seals(state)
        if self.require_disclose_before_mutate:
            for need in required:
                seal = seals.get(need.value)
                if not seal or seal.get("status") not in {"sealed", "consumed"}:
                    if not self.require_human_confirm_for_mutate and need is FinancialOpClass.CONFIRM:
                        continue
                    return GateReadiness(
                        False,
                        f"financial audit gate: missing sealed {need.value} before {label}",
                        {**detail, "missing": need.value, "seals": _seal_summary(state)},
                    )

        if self.require_human_confirm_for_mutate:
            confirm = seals.get(FinancialOpClass.CONFIRM.value) or {}
            actor = str(confirm.get("actor") or state.get("financial_confirm_actor") or "")
            if not actor or _is_agent_actor(actor):
                return GateReadiness(
                    False,
                    "financial audit gate: mutate requires a human confirmer "
                    "(separation of duties)",
                    {**detail, "actor": actor or None},
                )
            preview_id = str(confirm.get("previewId") or "")
            revision = str(confirm.get("revision") or "")
            current_preview = str(state.get("preview_id") or state.get("previewId") or "")
            current_revision = str(
                state.get("preview_revision") or state.get("revision") or ""
            )
            if preview_id and current_preview and preview_id != current_preview:
                return GateReadiness(
                    False, "financial audit gate: confirm previewId does not match payload",
                    {**detail, "confirmPreviewId": preview_id, "payloadPreviewId": current_preview},
                )
            if revision and current_revision and str(revision) != str(current_revision):
                return GateReadiness(
                    False, "financial audit gate: confirm revision is stale",
                    {**detail, "confirmRevision": revision, "payloadRevision": current_revision},
                )

        # 会计字段完整性：MUTATE 载荷不得夹带模型编造的盈亏口径
        payload = state.get("validated_payload") or state.get("normalized_payload") or {}
        fabricated = _find_fabricated_accounting(payload)
        if fabricated:
            return GateReadiness(
                False,
                "financial audit gate: fabricated accounting fields are forbidden on mutate",
                {**detail, "fabricatedFields": fabricated},
            )
        return GateReadiness(True, "ladder ready", detail)

    # ---- sealing --------------------------------------------------------

    def seal(self, state: dict[str, Any], *, op_class: FinancialOpClass,
             actor: str, action_id: str = "", decision_id: str = "",
             args_digest: str = "", preview_id: str = "", revision: str = "",
             reason: str = "", meta: dict[str, Any] | None = None,
             status: str = "sealed") -> FinancialAuditStep:
        """Seal one ladder step into run state (hash-chained)."""
        if op_class is FinancialOpClass.TRADE:
            raise FinancialAuditGateError("cannot seal a permanently denied trade step")
        if status not in {"sealed", "rejected", "consumed", "denied"}:
            raise FinancialAuditGateError(f"invalid audit step status: {status}")
        if op_class is FinancialOpClass.CONFIRM and status == "sealed" and _is_agent_actor(actor):
            raise FinancialAuditGateError(
                "confirm seal requires a human actor (separation of duties)"
            )
        if (op_class is FinancialOpClass.CONFIRM and status == "sealed"
                and not (preview_id and revision)):
            # 允许无 preview 的 ADMIN 确认用 action_id 代替，但账本 MUTATE 必须带 revision
            if str((meta or {}).get("kind") or "") != "admin":
                raise FinancialAuditGateError(
                    "confirm seal requires previewId and revision for ledger mutations"
                )

        seals = dict(_seals(state))
        previous_hash = ""
        chain = list(state.get("financial_audit_chain") or [])
        if chain:
            previous_hash = str(chain[-1].get("recordHash") or "")

        sealed_at = time.time()
        run_id = str(state.get("run_id") or "")
        step_id = _step_id(run_id, op_class.value, action_id, args_digest, sealed_at)
        draft = {
            "stepId": step_id, "opClass": op_class.value, "runId": run_id,
            "actionId": action_id, "decisionId": decision_id, "actor": actor,
            "status": status, "argsDigest": args_digest, "previewId": preview_id,
            "revision": str(revision), "previousHash": previous_hash,
            "reason": reason, "sealedAt": sealed_at,
            "meta": _redact_meta(meta or {}),
        }
        record_hash = _record_hash(draft, previous_hash)
        step = FinancialAuditStep(
            step_id=step_id, op_class=op_class, run_id=run_id, action_id=action_id,
            decision_id=decision_id, actor=actor, status=status,
            args_digest=args_digest, preview_id=preview_id, revision=str(revision),
            previous_hash=previous_hash, record_hash=record_hash, reason=reason,
            sealed_at=sealed_at, meta=_redact_meta(meta or {}),
        )
        seals[op_class.value] = step.to_dict()
        state["financial_audit_seals"] = seals
        chain.append(step.to_dict())
        state["financial_audit_chain"] = chain
        state["financial_audit_head"] = record_hash
        if op_class is FinancialOpClass.CONFIRM and status == "sealed":
            state["financial_confirm_actor"] = actor
            if preview_id:
                state["preview_id"] = preview_id
            if revision:
                state["preview_revision"] = str(revision)
        return step

    def reject(self, state: dict[str, Any], *, actor: str, args_digest: str = "",
               reason: str = "rejected by human") -> FinancialAuditStep:
        """Record a rejection and quarantine the args digest."""
        digest = args_digest or str(state.get("financial_args_digest") or "")
        if digest:
            rejected = set(state.get("financial_rejected_digests") or [])
            rejected.add(digest)
            state["financial_rejected_digests"] = sorted(rejected)
        return self.seal(
            state, op_class=FinancialOpClass.CONFIRM, actor=actor,
            action_id=str(state.get("last_action_id") or ""),
            decision_id=str((state.get("policy_decision") or {}).get("decisionId") or ""),
            args_digest=digest, preview_id=str(state.get("preview_id") or ""),
            revision=str(state.get("preview_revision") or "rejected"),
            reason=reason, meta={"kind": "reject"}, status="rejected",
        )

    def consume_confirm(self, state: dict[str, Any]) -> None:
        """One-shot: mark CONFIRM as consumed when MUTATE starts."""
        seals = dict(_seals(state))
        confirm = dict(seals.get(FinancialOpClass.CONFIRM.value) or {})
        if not confirm:
            raise FinancialAuditGateError("no confirm seal to consume")
        if confirm.get("status") == "consumed":
            raise FinancialAuditGateError("confirm seal already consumed")
        confirm["status"] = "consumed"
        seals[FinancialOpClass.CONFIRM.value] = confirm
        state["financial_audit_seals"] = seals

    def authorize_mutate_side_effect(self, state: Mapping[str, Any]) -> PolicyDecision:
        """Fail-closed check used by ingest.commit before authorize_side_effect."""
        ready = self.mutate_readiness(state)
        action = {
            "kind": "side_effect", "name": "ingest.commit",
            "actionId": str((state.get("policy_decision") or {}).get("action", {}).get("actionId")
                            or state.get("last_action_id") or "ingest.commit"),
        }
        if not ready.allowed:
            return PolicyDecision(
                False, reason=ready.reason, permission_context=ready.detail,
                policy="financial", policy_version=self.policy_version,
            ).bind_action(action=action, policy_version=self.policy_version)
        return PolicyDecision(
            True, reason="financial mutate authorized",
            permission_context={"financialOpClass": FinancialOpClass.MUTATE.value, **ready.detail},
            policy="financial", policy_version=self.policy_version,
        ).bind_action(action=action, policy_version=self.policy_version)


@dataclass(frozen=True)
class GateReadiness:
    allowed: bool
    reason: str
    detail: dict[str, Any] = field(default_factory=dict)


class FinancialAuditGateError(RuntimeError):
    """Raised when a seal/consume operation violates financial audit rules."""


def default_financial_audit_gate() -> FinancialAuditGate:
    return FinancialAuditGate()


# ---- helpers ------------------------------------------------------------

def _seals(state: Mapping[str, Any]) -> dict[str, Any]:
    raw = state.get("financial_audit_seals") or {}
    return dict(raw) if isinstance(raw, dict) else {}


def _seal_summary(state: Mapping[str, Any]) -> dict[str, str]:
    return {
        key: str(value.get("status") or "")
        for key, value in _seals(state).items()
        if isinstance(value, dict)
    }


def _is_agent_actor(actor: str) -> bool:
    value = str(actor or "").strip().lower()
    if not value:
        return True
    if value in {"user", "human", "operator", "owner"}:
        return False
    return any(value.startswith(prefix) for prefix in _AGENT_ACTOR_PREFIXES) or value in {
        "host", "cio", "evidence", "bull", "bear",
    }


def _find_fabricated_accounting(payload: Any) -> list[str]:
    found: list[str] = []
    if not isinstance(payload, dict):
        return found
    resource = str(payload.get("resource") or "")
    # holdings 允许 avgCost（券商给定）；trades/dividends 禁止夹带会计派生字段
    if resource in {"trades", "dividends", "trade", "dividend"}:
        for row in payload.get("rows") or []:
            if not isinstance(row, dict):
                continue
            for key in row:
                if key in _FABRICATED_ACCOUNTING and key not in found:
                    found.append(key)
    return found


def _redact_meta(meta: dict[str, Any]) -> dict[str, Any]:
    blocked = {"api_key", "token", "password", "authorization", "secret", "credential"}
    out: dict[str, Any] = {}
    for key, value in meta.items():
        if str(key).lower() in blocked:
            out[key] = "[redacted]"
        elif isinstance(value, dict):
            out[key] = _redact_meta(value)
        else:
            out[key] = value
    return out


def _step_id(run_id: str, op_class: str, action_id: str, args_digest: str,
             sealed_at: float) -> str:
    raw = f"{run_id}:{op_class}:{action_id}:{args_digest}:{sealed_at:.6f}"
    return "fas_" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _record_hash(draft: Mapping[str, Any], previous_hash: str) -> str:
    payload = {
        "previousHash": previous_hash,
        "stepId": draft.get("stepId"),
        "opClass": draft.get("opClass"),
        "runId": draft.get("runId"),
        "actionId": draft.get("actionId"),
        "decisionId": draft.get("decisionId"),
        "actor": draft.get("actor"),
        "status": draft.get("status"),
        "argsDigest": draft.get("argsDigest"),
        "previewId": draft.get("previewId"),
        "revision": draft.get("revision"),
        "sealedAt": draft.get("sealedAt"),
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


__all__ = [
    "FinancialOpClass", "FinancialAuditStep", "FinancialAuditGate",
    "FinancialAuditGateError", "GateReadiness", "default_financial_audit_gate",
]
