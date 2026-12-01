"""Canonical nodes for the protected ingest workflow."""

from __future__ import annotations

from typing import Any, Callable

from .dependencies import RuntimeDependencies
from .financial_audit_gate import (
    FinancialAuditGateError,
    FinancialOpClass,
    default_financial_audit_gate,
)
from .protocol import AgentEvent, NodeResult, RunState
from .side_effects import SideEffectPolicyError, authorize_side_effect


def _persist_audit_step(step: Any, state: RunState) -> None:
    try:
        from lumavest.db import store
        store.record_financial_audit_step(
            step_id=step.step_id,
            run_id=step.run_id or str(state.values.get("run_id") or ""),
            session_id=str(state.values.get("session_id") or ""),
            op_class=step.op_class.value,
            action_id=step.action_id,
            decision_id=step.decision_id,
            actor=step.actor,
            status=step.status,
            args_digest=step.args_digest,
            preview_id=step.preview_id,
            revision=step.revision,
            previous_hash=step.previous_hash,
            record_hash=step.record_hash,
            reason=step.reason,
            meta=step.meta,
            sealed_at=step.sealed_at,
        )
    except Exception:  # noqa: BLE001 - 审计落库失败不阻断主路径，但会留在 run state 链上
        return


def make_ingest_nodes(deps: RuntimeDependencies) -> dict[str, Callable[[RunState], NodeResult]]:
    gate = default_financial_audit_gate()

    def recognize(state: RunState) -> NodeResult:
        preview = deps.require("recognize_preview")(
            state.values.get("gateway"), state.values.get("query"),
            state.values.get("images", []), state.values.get("run_id"),
            state.values.get("session_id"),
        )
        return NodeResult({"preview": preview})

    def normalize(state: RunState) -> NodeResult:
        preview = state.values.get("preview") or {}
        payload = preview.get("payload", preview) if isinstance(preview, dict) else preview
        return NodeResult({"normalized_payload": payload})

    def validate(state: RunState) -> NodeResult:
        return NodeResult({"validated_payload": deps.require("validate_payload")(
            state.values.get("normalized_payload"))})

    def preview(state: RunState) -> NodeResult:
        preview_obj = state.values.get("preview") or {}
        preview_id = str(
            preview_obj.get("id") or preview_obj.get("previewId")
            or state.values.get("preview_id") or state.values.get("run_id") or ""
        )
        revision = str(
            preview_obj.get("revision") or state.values.get("preview_revision") or "1"
        )
        state.values["preview_id"] = preview_id
        state.values["preview_revision"] = revision
        decision = state.values.get("policy_decision") or {}
        step = gate.seal(
            state.values,
            op_class=FinancialOpClass.DISCLOSE,
            actor=str(state.values.get("agent") or "agent:ingest"),
            action_id=str(decision.get("action", {}).get("actionId") or "ingest.preview"),
            decision_id=str(decision.get("decisionId") or ""),
            preview_id=preview_id,
            revision=revision,
            reason="ingest preview disclosed to user",
            meta={"resource": (state.values.get("validated_payload") or {}).get("resource")},
        )
        _persist_audit_step(step, state)
        return NodeResult({
            "preview_ready": True,
            "preview_id": preview_id,
            "preview_revision": revision,
            "financial_audit_step": step.to_dict(),
        }, events=[AgentEvent("financial.audit.sealed", step.to_dict())])

    def approval(state: RunState) -> NodeResult:
        preview_obj = state.values.get("preview") if isinstance(state.values.get("preview"), dict) else {}
        preview_id = str(
            state.values.get("preview_id")
            or preview_obj.get("id")
            or preview_obj.get("previewId")
            or ""
        )
        preview_body = (
            preview_obj.get("payload")
            if isinstance(preview_obj.get("payload"), dict) else preview_obj
        )
        ready_event = AgentEvent("ingest.preview.ready", {
            "previewId": preview_id,
            "previewRevision": str(
                state.values.get("preview_revision") or preview_obj.get("revision") or ""
            ),
            "preview": preview_obj or None,
            "resource": preview_body.get("resource") if isinstance(preview_body, dict) else None,
        })
        if not state.values.get("confirmed"):
            # LLM already recognized rows into a preview; pause for human check
            # before gated_ledger_commit / builtin:ingest.holdings writes.
            return NodeResult(status="awaiting_confirmation", events=[ready_event])
        # 确认密封应由人工 API 先行写入；若已有 human confirm seal 则放行。
        seals = state.values.get("financial_audit_seals") or {}
        confirm = seals.get(FinancialOpClass.CONFIRM.value) if isinstance(seals, dict) else None
        if not isinstance(confirm, dict) or confirm.get("status") != "sealed":
            return NodeResult(
                {"commit_result": {"ok": False, "error": "financial_confirm_missing"}},
                events=[ready_event, AgentEvent("financial.audit.denied", {
                    "reason": "ingest commit requires a human confirm seal",
                })],
                status="awaiting_confirmation",
            )
        return NodeResult()

    def commit(state: RunState) -> NodeResult:
        if state.values.get("dry_run"):
            return NodeResult({"commit_result": {"ok": False, "error": "dry_run_denied"}})

        financial = gate.authorize_mutate_side_effect(state.values)
        state.values["policy_decision"] = _merge_financial_decision(state, financial)
        if not financial.allowed:
            result = {"ok": False, "error": "financial_audit_denied", "message": financial.reason}
            return NodeResult({"commit_result": result, "side_effect": {
                "effectKind": "ingest.commit", "status": "denied",
            }}, events=[
                AgentEvent("policy.combined", financial.to_dict()),
                AgentEvent("side_effect.denied", result),
            ], status="tool_error")

        try:
            gate.consume_confirm(state.values)
        except FinancialAuditGateError as exc:
            result = {"ok": False, "error": "financial_confirm_consumed", "message": str(exc)}
            return NodeResult({"commit_result": result}, events=[
                AgentEvent("side_effect.denied", result),
            ], status="tool_error")

        try:
            effect = authorize_side_effect(
                state, effect_kind="ingest.commit",
                args={"preview": state.values.get("preview"),
                      "validated_payload": state.values.get("validated_payload")},
            )
        except SideEffectPolicyError as exc:
            result = {"ok": False, "error": "policy_denied", "message": str(exc)}
            return NodeResult({"commit_result": result, "side_effect": {
                "effectKind": "ingest.commit", "status": "denied",
            }}, events=[
                AgentEvent("side_effect.denied", result),
            ], status="tool_error")
        started = AgentEvent("side_effect.started", effect.to_dict())
        request = effect.to_dict()
        payload = {"side_effect": {**request, "status": "started"}}
        record_effect = state.values.get("record_side_effect")
        if callable(record_effect):
            # The identity must be durable before the external write starts;
            # otherwise a worker crash can make a retry indistinguishable from
            # a first execution.
            record_effect(
                str(state.values.get("run_id") or ""),
                effect.effect_id,
                "started",
                request,
            )
        try:
            result = deps.require("commit_preview")(
                {"preview": state.values.get("preview"),
                 "previewId": str(state.values.get("preview_id")
                                  or (state.values.get("preview") or {}).get("id") or ""),
                 "revision": state.values.get("preview_revision")
                             or (state.values.get("preview") or {}).get("revision"),
                 "validated_payload": state.values.get("validated_payload"),
                 "confirmed": True,
                 "financial_gate_passed": True,
                 "financial_audit_state": dict(state.values)},
                state.values.get("tool_context"))
        except Exception as exc:
            unknown = {**request, "status": "unknown", "errorType": type(exc).__name__,
                       "message": str(exc)}
            if callable(record_effect):
                record_effect(
                    str(state.values.get("run_id") or ""),
                    effect.effect_id,
                    "unknown",
                    unknown,
                )
            return NodeResult({**payload, "side_effect": unknown}, events=[
                started, AgentEvent("side_effect.failed", unknown),
            ], status="tool_error")
        mutate_step = gate.seal(
            state.values,
            op_class=FinancialOpClass.MUTATE,
            actor=str(state.values.get("financial_confirm_actor") or "user"),
            action_id=effect.action_id,
            decision_id=effect.decision_id,
            args_digest=effect.args_digest,
            preview_id=str(state.values.get("preview_id") or ""),
            revision=str(state.values.get("preview_revision") or ""),
            reason="ingest ledger mutate completed",
            meta={"effectId": effect.effect_id},
        )
        _persist_audit_step(mutate_step, state)
        completed = AgentEvent("side_effect.completed", {
            **effect.to_dict(), "ok": bool(result.get("ok", True)) if isinstance(result, dict) else True,
        })
        if callable(record_effect):
            record_effect(
                str(state.values.get("run_id") or ""),
                effect.effect_id,
                "succeeded",
                completed.payload,
            )
        return NodeResult({"commit_result": result,
                           "side_effect": {**request, "status": "succeeded"},
                           "financial_audit_step": mutate_step.to_dict()},
                          events=[started, completed,
                                  AgentEvent("financial.audit.sealed", mutate_step.to_dict())])

    def refresh(_state: RunState) -> NodeResult:
        return NodeResult({"snapshot_refreshed": True})

    return {
        "recognize_image": recognize, "normalize_positions": normalize,
        "validate_payload": validate, "preview": preview,
        "approval_required": approval, "commit": commit,
        "refresh_snapshot": refresh,
    }


def _merge_financial_decision(state: RunState, financial: Any) -> dict[str, Any]:
    """Keep prior composite decision identity when financial mutate check runs."""
    existing = dict(state.values.get("policy_decision") or {})
    payload = financial.to_dict()
    if existing.get("decisionId") and not payload.get("decisionId"):
        payload["decisionId"] = existing["decisionId"]
    if existing.get("action") and not payload.get("action"):
        payload["action"] = existing["action"]
    # authorize_side_effect 需要 allowed + decisionId + actionId
    if financial.allowed:
        payload["allowed"] = True
        action = dict(payload.get("action") or existing.get("action") or {})
        if not action.get("actionId"):
            action["actionId"] = str(state.values.get("last_action_id") or "ingest.commit")
        payload["action"] = action
        if not payload.get("decisionId"):
            payload["decisionId"] = str(existing.get("decisionId") or f"pd_ingest_{action['actionId']}")
    return payload


__all__ = ["make_ingest_nodes"]
