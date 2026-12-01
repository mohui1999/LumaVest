"""Canonical, transactional commit for an approved ingest preview.

Public write paths:

* ``gated_ledger_commit`` — REST / human confirm: seal ladder + write + MUTATE seal
* ``commit_preview`` — only after the financial ladder is already sealed
  (``financial_gate_passed=True`` or seals present in run checkpoint)

Raw ledger mutation without the gate is intentionally not exported.
"""

from __future__ import annotations

import json
from typing import Any

from lumavest.db import agent_store, store
from lumavest.tools import ToolError

from .financial_audit_gate import (
    FinancialAuditGateError,
    FinancialOpClass,
    default_financial_audit_gate,
)
from .ingest_validation import validate_payload


def _write_preview_ledger(args: dict[str, Any], ctx: Any = None) -> dict[str, Any]:
    """Transactional ledger write. Callers must already pass the financial gate."""
    preview = args.get("preview") or {}
    preview_id = str(args.get("previewId") or preview.get("id") or "").strip()
    if not preview_id:
        raise ToolError("invalid_preview", "缺少预览 ID")
    revision = args.get("revision", preview.get("revision"))
    if revision is None:
        raise ToolError("invalid_preview", "缺少预览版本")

    with store.atomic() as conn:
        saved = agent_store.preview(preview_id)
        if ctx is not None and getattr(ctx, "run_id", None) != saved["run_id"]:
            raise ToolError("wrong_run", "预览不属于当前运行")
        if saved["revision"] != revision:
            raise ToolError("stale_preview", "预览版本已改变")
        if saved["status"] == "confirmed":
            return saved["result"]
        if saved["status"] != "pending":
            raise ToolError("invalid_preview", "预览已取消")

        clean = validate_payload(saved["payload"])
        resource = clean.get("resource", "holdings")
        market = clean.get("market", "us")
        source = f"preview:{preview_id}"

        from lumavest.adapters.ingest import import_rows
        if resource in ("holdings", "trades"):
            for row in clean["rows"]:
                broker_name = str(row.get("brokerName") or "").strip()
                if not broker_name:
                    continue
                broker = conn.execute(
                    "SELECT id FROM brokers WHERE market=? AND name=?",
                    (market, broker_name),
                ).fetchone()
                if broker is None:
                    broker_result = import_rows(
                        "brokers", [{"market": market, "code": broker_name,
                                     "name": broker_name, "currency": row.get("currency", "USD")}],
                        market=market, source=source,
                    )
                    if not broker_result.ok:
                        raise ValueError("券商保存失败")

        if resource == "holdings":
            result = import_rows(
                "holdings", clean["rows"], market=market, source=source,
                snapshot_date=clean.get("snapshotDate"),
            ).to_public()
        elif resource == "trades":
            result = import_rows(
                "trades", clean["rows"], market=market, source=source,
            ).to_public()
        else:
            result = import_rows(
                "dividends", clean["rows"], market=market, source=source,
            ).to_public()

        if isinstance(result, dict) and not result.get("ok"):
            raise ValueError(f"{resource}校验失败，已撤销整批写入")
        conn.execute(
            "UPDATE agent_previews SET status='confirmed',result_json=? WHERE id=?",
            (json.dumps(result, ensure_ascii=False, default=str), preview_id),
        )
    return result


def _hydrate_audit_state(run_id: str, *, runtime_store: Any = None) -> dict[str, Any]:
    state: dict[str, Any] = {"run_id": run_id}
    keys = (
        "financial_audit_seals", "financial_audit_chain", "financial_audit_head",
        "financial_rejected_digests", "financial_confirm_actor", "policy_decision",
        "last_action_id", "preview_id", "preview_revision", "validated_payload",
        "confirmed",
    )
    # Prefer LASP RuntimeStore, then legacy AgentStore.
    for loader in (_load_runtime_values, _load_agent_values):
        values = loader(run_id, runtime_store=runtime_store)
        if not values:
            continue
        for key in keys:
            if key in values and key not in state:
                state[key] = values[key]
            elif key in values and key.startswith("financial_"):
                state[key] = values[key]
    return state


def _load_runtime_values(run_id: str, *, runtime_store: Any = None) -> dict[str, Any]:
    if not run_id:
        return {}
    target = runtime_store
    if target is None:
        try:
            from lumavest.agent_api import _lasp_server
            target = getattr(_lasp_server(), "runtime_store", None)
        except Exception:  # noqa: BLE001
            target = None
    if target is None:
        return {}
    try:
        payload, _status = target.load_checkpoint(run_id)
    except Exception:  # noqa: BLE001
        return {}
    if not isinstance(payload, dict):
        return {}
    nested = payload.get("state") if isinstance(payload.get("state"), dict) else payload
    values = nested.get("values") if isinstance(nested, dict) else None
    return dict(values) if isinstance(values, dict) else {}


def _load_agent_values(run_id: str, *, runtime_store: Any = None) -> dict[str, Any]:
    del runtime_store
    if not run_id:
        return {}
    try:
        raw_state, _step = agent_store.load_checkpoint(run_id)
    except Exception:  # noqa: BLE001
        return {}
    if isinstance(raw_state, dict) and isinstance(raw_state.get("values"), dict):
        return dict(raw_state["values"])
    if isinstance(raw_state, dict) and isinstance(raw_state.get("state"), dict):
        nested = raw_state["state"]
        if isinstance(nested.get("values"), dict):
            return dict(nested["values"])
    return dict(raw_state) if isinstance(raw_state, dict) else {}


def _persist_audit_step(step: Any, *, session_id: str = "") -> None:
    try:
        store.record_financial_audit_step(
            step_id=step.step_id,
            run_id=step.run_id,
            session_id=session_id,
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
    except Exception:  # noqa: BLE001
        return


def _write_back_checkpoints(run_id: str, audit_state: dict[str, Any],
                            *, runtime_store: Any = None) -> None:
    if not run_id:
        return
    patch = {
        "financial_audit_seals": audit_state.get("financial_audit_seals"),
        "financial_audit_chain": audit_state.get("financial_audit_chain"),
        "financial_audit_head": audit_state.get("financial_audit_head"),
        "financial_confirm_actor": audit_state.get("financial_confirm_actor"),
        "financial_rejected_digests": audit_state.get("financial_rejected_digests"),
        "preview_id": audit_state.get("preview_id"),
        "preview_revision": audit_state.get("preview_revision"),
        "confirmed": True,
    }
    # LASP RuntimeStore first
    try:
        target = runtime_store
        if target is None:
            from lumavest.agent_api import _lasp_server
            target = getattr(_lasp_server(), "runtime_store", None)
        if target is not None:
            from lumavest.agent_runtime.agent_store_adapter import AgentStoreAdapter
            adapter = AgentStoreAdapter(
                run_id, checkpoint_store=target, store_module=agent_store,
            )
            _envelope, run_state = adapter.load()
            run_state.values.update(patch)
            adapter.checkpoint(run_state)
    except Exception:  # noqa: BLE001
        pass
    # Legacy AgentStore mirror for drain/compat
    try:
        from lumavest.agent_runtime.agent_store_adapter import AgentStoreAdapter
        adapter = AgentStoreAdapter(run_id, store_module=agent_store)
        _envelope, run_state = adapter.load()
        run_state.values.update(patch)
        adapter.checkpoint(run_state)
    except Exception:  # noqa: BLE001
        return


def _ensure_ladder_or_raise(audit_state: dict[str, Any]) -> Any:
    gate = default_financial_audit_gate()
    ready = gate.mutate_readiness(audit_state)
    if not ready.allowed:
        raise ToolError("financial_audit_denied", ready.reason)
    return gate


def commit_preview(args: dict[str, Any], ctx: Any = None) -> dict[str, Any]:
    """Write a preview only when the financial audit ladder is already sealed.

    Pass ``financial_gate_passed=True`` after an in-process gate check (workflow
    node), or ensure seals exist on the run checkpoint (tool / resume).
    """
    preview = args.get("preview") or {}
    preview_id = str(args.get("previewId") or preview.get("id") or "").strip()
    revision = args.get("revision", preview.get("revision"))
    if not preview_id:
        raise ToolError("invalid_preview", "缺少预览 ID")
    if revision is None:
        raise ToolError("invalid_preview", "缺少预览版本")
    run_id = str(
        getattr(ctx, "run_id", None)
        or args.get("runId")
        or (preview.get("run_id") if isinstance(preview, dict) else "")
        or ""
    )
    audit_state = dict(args.get("financial_audit_state") or {})
    if not audit_state and run_id:
        audit_state = _hydrate_audit_state(run_id, runtime_store=args.get("runtime_store"))
    audit_state.setdefault("run_id", run_id)
    audit_state.setdefault("preview_id", preview_id)
    audit_state.setdefault("preview_revision", str(revision))

    if not args.get("financial_gate_passed"):
        _ensure_ladder_or_raise(audit_state)

    return _write_preview_ledger(args, ctx)


def gated_ledger_commit(
    *,
    preview_id: str,
    revision: Any,
    actor: str = "user",
    run_id: str = "",
    session_id: str = "",
    decision_id: str = "",
    runtime_store: Any = None,
    ctx: Any = None,
) -> dict[str, Any]:
    """Human confirm path: seal DISCLOSE/CONFIRM → consume → write → MUTATE seal."""
    from .financial_confirm import seal_human_ledger_confirm

    preview_id = str(preview_id or "").strip()
    if not preview_id:
        raise ToolError("invalid_preview", "缺少预览 ID")
    if revision is None:
        raise ToolError("invalid_preview", "缺少预览版本")

    saved = agent_store.preview(preview_id)
    run_id = str(run_id or saved.get("run_id") or getattr(ctx, "run_id", "") or "")
    session_id = str(session_id or saved.get("session_id") or "")

    confirm_step = seal_human_ledger_confirm(
        run_id=run_id,
        preview_id=preview_id,
        revision=revision,
        actor=actor,
        decision_id=decision_id,
        session_id=session_id,
        runtime_store=runtime_store,
    )

    audit_state = _hydrate_audit_state(run_id, runtime_store=runtime_store)
    audit_state["run_id"] = run_id
    audit_state["preview_id"] = preview_id
    audit_state["preview_revision"] = str(revision)
    # Prefer the in-memory seals returned by seal_human (covers cases where
    # checkpoint write-back is unavailable in tests or drain-only hosts).
    if isinstance(confirm_step, dict):
        if isinstance(confirm_step.get("seals"), dict) and confirm_step["seals"]:
            audit_state["financial_audit_seals"] = dict(confirm_step["seals"])
        else:
            seals = dict(audit_state.get("financial_audit_seals") or {})
            seals[FinancialOpClass.CONFIRM.value] = confirm_step
            audit_state["financial_audit_seals"] = seals
        if confirm_step.get("auditHead"):
            audit_state["financial_audit_head"] = confirm_step["auditHead"]
        actor_name = confirm_step.get("confirmActor") or confirm_step.get("actor") or actor
        if confirm_step.get("status") == "sealed":
            audit_state["financial_confirm_actor"] = actor_name
        if confirm_step.get("rejectedDigests"):
            audit_state["financial_rejected_digests"] = list(confirm_step["rejectedDigests"])

    refreshed = _hydrate_audit_state(run_id, runtime_store=runtime_store)
    for key, value in refreshed.items():
        if value is not None and key not in {
            "financial_audit_seals", "financial_confirm_actor", "financial_audit_head",
        }:
            audit_state[key] = value
        elif key == "financial_audit_seals" and value and not audit_state.get("financial_audit_seals"):
            audit_state[key] = value
    audit_state["preview_id"] = preview_id
    audit_state["preview_revision"] = str(revision)

    gate = _ensure_ladder_or_raise(audit_state)
    try:
        gate.consume_confirm(audit_state)
    except FinancialAuditGateError as exc:
        raise ToolError("financial_confirm_consumed", str(exc)) from exc

    result = _write_preview_ledger(
        {"previewId": preview_id, "revision": revision},
        ctx or type("Ctx", (), {"run_id": run_id})(),
    )

    decision = audit_state.get("policy_decision") or {}
    mutate_step = gate.seal(
        audit_state,
        op_class=FinancialOpClass.MUTATE,
        actor=str(audit_state.get("financial_confirm_actor") or actor),
        action_id="ingest.commit",
        decision_id=str(decision.get("decisionId") or decision_id or ""),
        args_digest=f"preview:{preview_id}:{revision}",
        preview_id=preview_id,
        revision=str(revision),
        reason="gated ledger mutate completed",
        meta={"source": "gated_ledger_commit"},
    )
    _persist_audit_step(mutate_step, session_id=session_id)
    _write_back_checkpoints(run_id, audit_state, runtime_store=runtime_store)

    return {
        "ok": True,
        "data": result,
        "runId": run_id,
        "financialAudit": {
            "confirm": confirm_step,
            "mutate": mutate_step.to_dict(),
            "head": audit_state.get("financial_audit_head"),
        },
    }


__all__ = ["commit_preview", "gated_ledger_commit"]
