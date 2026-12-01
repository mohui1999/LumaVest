"""Runtime-owned persistence boundary for events, checkpoints and claims.

The protocol store is now the authoritative App Server path for new runtime
events, checkpoints and idempotency claims.  Legacy AgentStore functions are
kept only for non-App-Server compatibility and migration reads.
"""

from __future__ import annotations

from typing import Any, Callable, Protocol

from .protocol import Envelope


class RuntimeStore(Protocol):
    """Minimal durable store contract used by the runtime event boundary."""

    def append_runtime_event(
        self,
        task_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
        *,
        correlation_id: str | None = None,
        causation_id: str | None = None,
        source_sequence: int | None = None,
    ) -> Envelope:
        ...

    def append_runtime_event_with_projection(
        self,
        task_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
        *,
        correlation_id: str | None = None,
        causation_id: str | None = None,
        source_sequence: int | None = None,
    ) -> Envelope:
        ...

    def save_checkpoint(self, run_id: str, payload: dict[str, Any], status: str) -> None:
        ...

    def load_checkpoint(self, run_id: str) -> tuple[dict[str, Any], str]:
        ...

    def claim_tool_execution(self, run_id: str, idempotency_key: str, call_id: str, tool: str, permission: str = "read") -> dict[str, Any]:
        ...

    def complete_tool_execution(self, run_id: str, idempotency_key: str, claim_token: str, result: dict[str, Any]) -> int:
        ...

    def resolve_tool_execution(
        self,
        run_id: str,
        idempotency_key: str,
        decision: str,
        result: dict[str, Any] | None = None,
    ) -> int:
        ...

    def claim_node_execution(self, run_id: str, node_key: str, attempt: int) -> dict[str, Any]:
        ...

    def complete_node_execution(self, run_id: str, node_key: str, attempt: int, claim_token: str, result: dict[str, Any]) -> int:
        ...

    def fail_node_execution(self, run_id: str, node_key: str, attempt: int, claim_token: str) -> int:
        ...

    def claim_approval(self, run_id: str, approval_id: str, action_id: str, tool: str) -> dict[str, Any]:
        ...

    def complete_approval(self, run_id: str, approval_id: str, claim_token: str, decision: str, reason: str = "") -> int:
        ...

    def claim_transition(self, run_id: str, transition_key: str) -> dict[str, Any]:
        ...

    def complete_transition(self, run_id: str, transition_key: str, claim_token: str, result: dict[str, Any]) -> int:
        ...

    def record_side_effect(self, run_id: str, effect_id: str, status: str, payload: dict[str, Any] | None = None) -> int:
        ...

    def save_widget(self, run_id: str, spec: dict[str, Any]) -> str:
        ...

    def patch_widget(self, run_id: str, widget_id: str, data_path: str, value: Any, state: str | None = None) -> bool:
        ...

    def list_widgets(self, run_id: str) -> list[dict[str, Any]]:
        ...

    def enqueue_run_input(
        self, run_id: str, input_id: str, kind: str, payload: dict[str, Any],
    ) -> None:
        ...

    def consume_run_inputs(self, run_id: str) -> list[dict[str, Any]]:
        ...

    def finalize_run_inputs(
        self, run_id: str, claim_token: str, input_ids: list[str], status: str = "applied",
    ) -> int:
        ...


class ProtocolRuntimeStore:
    """Adapt the protocol store to the canonical runtime event contract."""

    def __init__(
        self,
        store: Any,
        *,
        publish: Callable[[Envelope], None] | None = None,
    ) -> None:
        self.store = store
        self.publish = publish

    def append_runtime_event(
        self,
        task_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
        *,
        correlation_id: str | None = None,
        causation_id: str | None = None,
        source_sequence: int | None = None,
    ) -> Envelope:
        event = self.store.append_event(
            task_id,
            event_type,
            payload,
            correlation_id=correlation_id,
            causation_id=causation_id,
            source_sequence=source_sequence,
        )
        self._publish_event(event)
        return event

    def append_runtime_event_with_projection(
        self,
        task_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
        *,
        correlation_id: str | None = None,
        causation_id: str | None = None,
        source_sequence: int | None = None,
    ) -> Envelope:
        """Append an event and its widget projection in one store operation.

        Protocol stores implement this as one SQLite transaction (or one
        in-memory lock scope).  The fallback keeps third-party stores usable
        during migration, but production stores are expected to expose the
        atomic primitive.
        """
        append = getattr(self.store, "append_event_with_projection", None)
        if callable(append):
            event = append(
                task_id,
                event_type,
                payload,
                correlation_id=correlation_id,
                causation_id=causation_id,
                source_sequence=source_sequence,
            )
        else:
            event = self.store.append_event(
                task_id,
                event_type,
                payload,
                correlation_id=correlation_id,
                causation_id=causation_id,
                source_sequence=source_sequence,
            )
            self._project_widget(event)
        self._publish_event(event)
        return event

    def drain_pending(self, limit: int = 100) -> int:
        """Replay committed events left pending by a broker/process failure."""
        pending = getattr(self.store, "pending_event_outbox", None)
        if not callable(pending) or self.publish is None:
            return 0
        delivered = 0
        for item in pending(limit):
            event = Envelope.from_dict(item["event"])
            try:
                published = self.publish(event)
            except Exception as exc:
                self._mark_outbox_failed(event, str(exc))
                continue
            if published is False:
                self._mark_outbox_failed(event, "publisher returned false")
                continue
            self._mark_outbox_delivered(event)
            delivered += 1
        return delivered

    def save_checkpoint(self, run_id: str, payload: dict[str, Any], status: str) -> None:
        self.store.save_checkpoint(run_id, payload, status)

    def load_checkpoint(self, run_id: str) -> tuple[dict[str, Any], str]:
        return self.store.load_checkpoint(run_id)

    def claim_tool_execution(self, run_id: str, idempotency_key: str, call_id: str, tool: str, permission: str = "read") -> dict[str, Any]:
        record = self.store.claim_runtime_record(
            run_id, "tool", idempotency_key,
            metadata={"callId": call_id, "tool": tool, "permission": permission},
        )
        if record["status"] == "succeeded":
            return {"status": "succeeded", "result": record.get("result") or {}}
        if record["status"] == "claimed":
            return {"status": "claimed", "claimToken": record.get("claimToken")}
        if record["status"] == "unknown":
            return {"status": "unknown", **(record.get("metadata") or {})}
        return {"status": record["status"]}

    def complete_tool_execution(self, run_id: str, idempotency_key: str, claim_token: str, result: dict[str, Any]) -> int:
        if not isinstance(result, dict):
            raise ValueError("工具结果必须是对象")
        return self.store.complete_runtime_record(
            run_id, "tool", idempotency_key, claim_token,
            status="succeeded" if result.get("ok") else "failed", result=result,
        )

    def resolve_tool_execution(self, run_id: str, idempotency_key: str, decision: str, result: dict[str, Any] | None = None) -> int:
        if decision not in {"mark_succeeded", "allow_retry"}:
            raise ValueError("无效的工具恢复决策")
        if decision == "allow_retry":
            return self.store.delete_runtime_record(run_id, "tool", idempotency_key)
        return self.store.upsert_runtime_record(
            run_id, "tool", idempotency_key,
            status="succeeded", result=result or {"ok": True, "data": None},
        )

    def claim_node_execution(self, run_id: str, node_key: str, attempt: int) -> dict[str, Any]:
        record = self.store.claim_runtime_record(
            run_id, "node", f"{node_key}:{int(attempt)}",
            metadata={"nodeKey": node_key, "attempt": int(attempt)}, reclaim_failed=True,
        )
        if record["status"] == "succeeded":
            return {"status": "succeeded", "result": record.get("result") or {}}
        if record["status"] == "claimed":
            return {"status": "claimed", "claimToken": record.get("claimToken")}
        return {"status": record["status"]}

    def complete_node_execution(self, run_id: str, node_key: str, attempt: int, claim_token: str, result: dict[str, Any]) -> int:
        return self.store.complete_runtime_record(
            run_id, "node", f"{node_key}:{int(attempt)}", claim_token,
            status="succeeded", result=result,
        )

    def fail_node_execution(self, run_id: str, node_key: str, attempt: int, claim_token: str) -> int:
        return self.store.complete_runtime_record(
            run_id, "node", f"{node_key}:{int(attempt)}", claim_token,
            status="failed", result={},
        )

    def claim_approval(self, run_id: str, approval_id: str, action_id: str, tool: str) -> dict[str, Any]:
        self.store.ensure_runtime_record(
            run_id, "approval", approval_id, status="requested",
            metadata={"actionId": action_id, "tool": tool},
        )
        record = self.store.claim_runtime_record(run_id, "approval", approval_id)
        if record["status"] in {"approved", "rejected", "expired"}:
            return {"status": record["status"], "reason": (record.get("result") or {}).get("reason", "")}
        if record["status"] == "claimed":
            return {"status": "claimed", "claimToken": record.get("claimToken")}
        return {"status": record["status"]}

    def complete_approval(self, run_id: str, approval_id: str, claim_token: str, decision: str, reason: str = "") -> int:
        if decision not in {"approved", "rejected", "expired"}:
            raise ValueError("无效的审批决定")
        return self.store.complete_runtime_record(
            run_id, "approval", approval_id, claim_token,
            status=decision, result={"reason": str(reason or "")},
        )

    def claim_transition(self, run_id: str, transition_key: str) -> dict[str, Any]:
        record = self.store.claim_runtime_record(run_id, "transition", transition_key)
        if record["status"] == "succeeded":
            return {"status": "succeeded", "result": record.get("result") or {}}
        if record["status"] == "claimed":
            return {"status": "claimed", "claimToken": record.get("claimToken")}
        return {"status": record["status"]}

    def complete_transition(self, run_id: str, transition_key: str, claim_token: str, result: dict[str, Any]) -> int:
        return self.store.complete_runtime_record(
            run_id, "transition", transition_key, claim_token,
            status="succeeded", result=result,
        )

    def record_side_effect(self, run_id: str, effect_id: str, status: str, payload: dict[str, Any] | None = None) -> int:
        return self.store.upsert_runtime_record(
            run_id, "effect", effect_id, status=status,
            result=payload or {},
        )

    def save_widget(self, run_id: str, spec: dict[str, Any]) -> str:
        return self.store.save_widget(run_id, spec)

    def patch_widget(self, run_id: str, widget_id: str, data_path: str, value: Any, state: str | None = None) -> bool:
        return self.store.patch_widget(run_id, widget_id, data_path, value, state)

    def list_widgets(self, run_id: str) -> list[dict[str, Any]]:
        return self.store.list_widgets(run_id)

    def enqueue_run_input(
        self, run_id: str, input_id: str, kind: str, payload: dict[str, Any],
    ) -> None:
        self.store.enqueue_run_input(run_id, input_id, kind, payload)

    def consume_run_inputs(self, run_id: str) -> list[dict[str, Any]]:
        return self.store.consume_run_inputs(run_id)

    def finalize_run_inputs(
        self, run_id: str, claim_token: str, input_ids: list[str], status: str = "applied",
    ) -> int:
        return self.store.finalize_run_inputs(run_id, claim_token, input_ids, status)

    def _project_widget(self, event: Envelope) -> None:
        payload = event.payload if isinstance(event.payload, dict) else {}
        run_id = str(payload.get("runId") or "")
        if not run_id:
            return
        if event.event_type == "widget.emit" and isinstance(payload.get("widget"), dict):
            self.store.save_widget(run_id, payload["widget"])
        elif event.event_type == "widget.patch":
            self.store.patch_widget(
                run_id,
                str(payload.get("id") or ""),
                str(payload.get("dataPath") or ""),
                payload.get("value"),
                payload.get("state"),
            )

    def _publish_event(self, event: Envelope) -> None:
        self._ensure_event_outbox(event)
        if self.publish is None:
            return
        try:
            published = self.publish(event)
        except Exception as exc:
            self._mark_outbox_failed(event, str(exc))
            raise
        if published is False:
            self._mark_outbox_failed(event, "publisher returned false")
        else:
            self._mark_outbox_delivered(event)

    def _ensure_event_outbox(self, event: Envelope) -> None:
        ensure = getattr(self.store, "ensure_event_outbox", None)
        if callable(ensure):
            ensure(event)

    def _mark_outbox_delivered(self, event: Envelope) -> None:
        mark = getattr(self.store, "mark_event_outbox_delivered", None)
        if callable(mark):
            mark(event.message_id)

    def _mark_outbox_failed(self, event: Envelope, reason: str) -> None:
        mark = getattr(self.store, "mark_event_outbox_failed", None)
        if callable(mark):
            mark(event.message_id, reason)


__all__ = ["ProtocolRuntimeStore", "RuntimeStore"]
