"""Human confirm sealing helpers for ledger mutations (REST + workflow)."""

from __future__ import annotations

from typing import Any

from lumavest.db import agent_store, store

from .financial_audit_gate import (
    FinancialAuditGateError,
    FinancialOpClass,
    default_financial_audit_gate,
)


def seal_human_ledger_confirm(
    *,
    run_id: str,
    preview_id: str,
    revision: Any,
    actor: str = "user",
    decision_id: str = "",
    session_id: str = "",
    reject: bool = False,
    reason: str = "",
    runtime_store: Any = None,
) -> dict[str, Any]:
    """Seal DISCLOSE+CONFIRM (or rejection) onto LASP + legacy checkpoints."""
    gate = default_financial_audit_gate()
    state: dict[str, Any] = {
        "run_id": run_id,
        "session_id": session_id,
        "preview_id": preview_id,
        "preview_revision": str(revision),
    }

    from .ingest_commit import _hydrate_audit_state, _persist_audit_step, _write_back_checkpoints
    hydrated = _hydrate_audit_state(run_id, runtime_store=runtime_store)
    state.update({k: v for k, v in hydrated.items() if v is not None})
    state["preview_id"] = preview_id
    state["preview_revision"] = str(revision)

    seals = state.get("financial_audit_seals") or {}
    if not isinstance(seals, dict) or FinancialOpClass.DISCLOSE.value not in seals:
        disclose = gate.seal(
            state,
            op_class=FinancialOpClass.DISCLOSE,
            actor="agent:ingest",
            action_id="ingest.preview",
            decision_id=decision_id or str((state.get("policy_decision") or {}).get("decisionId") or ""),
            preview_id=preview_id,
            revision=str(revision),
            reason="preview disclosed at human confirm boundary",
        )
        _persist_audit_step(disclose, session_id=session_id)

    if reject:
        step = gate.reject(
            state, actor=actor,
            args_digest=f"preview:{preview_id}:{revision}",
            reason=reason or "preview rejected by human",
        )
        _persist_audit_step(step, session_id=session_id)
        _write_back_checkpoints(run_id, state, runtime_store=runtime_store)
        return _step_payload(step, state)

    try:
        step = gate.seal(
            state,
            op_class=FinancialOpClass.CONFIRM,
            actor=actor,
            action_id="ingest.confirm",
            decision_id=decision_id or str((state.get("policy_decision") or {}).get("decisionId") or ""),
            preview_id=preview_id,
            revision=str(revision),
            reason=reason or "human confirmed ledger preview",
            meta={"kind": "ledger"},
        )
    except FinancialAuditGateError:
        raise
    _persist_audit_step(step, session_id=session_id)
    _write_back_checkpoints(run_id, state, runtime_store=runtime_store)
    return _step_payload(step, state)


def _step_payload(step: Any, state: dict[str, Any]) -> dict[str, Any]:
    payload = step.to_dict()
    payload["seals"] = dict(state.get("financial_audit_seals") or {})
    payload["auditHead"] = state.get("financial_audit_head")
    payload["confirmActor"] = state.get("financial_confirm_actor")
    payload["rejectedDigests"] = list(state.get("financial_rejected_digests") or [])
    return payload


# Re-export helpers used by older call sites / tests that imported private names.
def _persist(step: Any, *, session_id: str = "") -> None:
    from .ingest_commit import _persist_audit_step
    _persist_audit_step(step, session_id=session_id)


def _write_back_checkpoint(run_id: str, state: dict[str, Any], envelope: Any = None) -> None:
    del envelope
    from .ingest_commit import _write_back_checkpoints
    _write_back_checkpoints(run_id, state)


__all__ = ["seal_human_ledger_confirm"]
