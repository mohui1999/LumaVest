"""In-memory protocol state for the first App Server migration phase."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from copy import deepcopy
from threading import RLock
from time import time
from typing import Any

from .protocol import Envelope, ProtocolError, new_id
from .governance import audit_record_hash, decode_audit_cursor, encode_audit_cursor, verify_audit_chain


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


_TERMINAL_TASK_STATUSES = frozenset({"completed", "failed", "cancelled", "timeout", "expired"})


def _terminal_status(status: str) -> bool:
    return str(status or "") in _TERMINAL_TASK_STATUSES


_CLONE_EXCLUDED_KEYS = frozenset({
    "token", "access_token", "refresh_token", "cookie", "password",
    "secret", "api_key", "apikey", "credential", "authorization",
    "pending_request_id", "pendingRequestId", "approval", "approvalId",
    "runid", "run_id", "runattempt", "run_attempt", "activerunid",
})


def _clone_payload(value: Any) -> Any:
    """Copy user-visible input while excluding secret and live-control fields."""
    if isinstance(value, dict):
        return {
            key: _clone_payload(item)
            for key, item in value.items()
            if str(key).lower() not in _CLONE_EXCLUDED_KEYS
            and not any(fragment in str(key).lower() for fragment in ("secret", "password", "cookie", "token"))
        }
    if isinstance(value, list):
        return [_clone_payload(item) for item in value]
    return value


@dataclass
class SessionRecord:
    session_id: str
    title: str = ""
    workspace_id: str = ""
    status: str = "active"
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "sessionId": self.session_id,
            "title": self.title,
            "workspaceId": self.workspace_id,
            "status": self.status,
            "metadata": dict(self.metadata),
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
        }


@dataclass
class TaskRecord:
    task_id: str
    session_id: str
    input_payload: dict[str, Any]
    status: str = "accepted"
    run_id: str = ""
    run_attempt: int = 0
    parent_task_id: str | None = None
    event_cursor: int = 0
    pending_request_id: str | None = None
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "taskId": self.task_id,
            "sessionId": self.session_id,
            "status": self.status,
            "runId": self.run_id or None,
            "runAttempt": self.run_attempt or None,
            "parentTaskId": self.parent_task_id,
            "input": dict(self.input_payload),
            "eventCursor": self.event_cursor,
            "pendingRequestId": self.pending_request_id,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
        }


@dataclass
class PendingRequest:
    request_id: str
    request_type: str
    session_id: str
    task_id: str
    payload: dict[str, Any]
    status: str = "pending"
    response: dict[str, Any] | None = None
    created_at: str = field(default_factory=_now)
    expires_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "requestId": self.request_id,
            "requestType": self.request_type,
            "sessionId": self.session_id,
            "taskId": self.task_id,
            "payload": dict(self.payload),
            "status": self.status,
            "response": self.response,
            "createdAt": self.created_at,
            "expiresAt": self.expires_at,
        }


class InMemoryProtocolStore:
    """Thread-safe store with durable-shaped APIs for the first phase.

    The API intentionally mirrors the future SQLite-backed store. It provides
    deterministic command idempotency and event cursors without coupling the
    App Server implementation to the existing runtime database yet.
    """

    def __init__(self, *, command_claim_timeout_sec: float = 60.0) -> None:
        if command_claim_timeout_sec <= 0:
            raise ValueError("command_claim_timeout_sec must be positive")
        self._lock = RLock()
        self.sessions: dict[str, SessionRecord] = {}
        self.tasks: dict[str, TaskRecord] = {}
        self.events: dict[str, list[Envelope]] = {}
        self._source_events: dict[tuple[str, int], Envelope] = {}
        self._event_outbox: dict[str, dict[str, Any]] = {}
        self.checkpoints: dict[str, tuple[dict[str, Any], str]] = {}
        self.runtime_claims: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.widgets: dict[tuple[str, str], dict[str, Any]] = {}
        self.run_inputs: dict[tuple[str, str], dict[str, Any]] = {}
        self.pending_requests: dict[str, PendingRequest] = {}
        self.run_attempts: dict[str, dict[str, Any]] = {}
        self.command_results: dict[str, list[dict[str, Any]]] = {}
        self._command_claims: dict[str, tuple[str, float]] = {}
        self.command_claim_timeout_sec = float(command_claim_timeout_sec)
        self.authorization_audit: list[dict[str, Any]] = []
        self._authorization_audit_head = ""
        self._authorization_audit_sequence = 0

    def get_command_result(self, command_id: str) -> list[Envelope] | None:
        with self._lock:
            raw = self.command_results.get(command_id)
            if raw is None:
                return None
            return [Envelope.from_dict(item) for item in raw]

    def save_command_result(self, command_id: str, messages: list[Envelope]) -> None:
        with self._lock:
            self.command_results[command_id] = [message.to_dict() for message in messages]

    def claim_command(self, command_id: str, owner_id: str) -> tuple[str, list[Envelope] | None]:
        """Claim a command before dispatching its side effects.

        The in-memory implementation mirrors the SQLite claim contract so
        tests and embedded hosts exercise the same duplicate-command states.
        """
        if not command_id or not owner_id:
            raise ProtocolError("command claim requires commandId and ownerId")
        with self._lock:
            raw = self.command_results.get(command_id)
            if raw is not None:
                return "completed", [Envelope.from_dict(item) for item in raw]
            current_claim = self._command_claims.get(command_id)
            if current_claim is not None:
                current_owner, claimed_at = current_claim
                if current_owner != owner_id and time() - claimed_at < self.command_claim_timeout_sec:
                    return "in_progress", None
            self._command_claims[command_id] = (owner_id, time())
            return "claimed", None

    def complete_command(self, command_id: str, owner_id: str, messages: list[Envelope]) -> None:
        with self._lock:
            current_claim = self._command_claims.get(command_id)
            if current_claim is None or current_claim[0] != owner_id:
                raise ProtocolError("command claim is not owned by this dispatcher")
            self.command_results[command_id] = [message.to_dict() for message in messages]
            self._command_claims.pop(command_id, None)

    def release_command(self, command_id: str, owner_id: str) -> None:
        with self._lock:
            current_claim = self._command_claims.get(command_id)
            if current_claim is not None and current_claim[0] == owner_id:
                self._command_claims.pop(command_id, None)

    def health(self) -> dict[str, int]:
        """Return small, non-sensitive durable-state gauges for health views."""
        with self._lock:
            status_counts: dict[str, int] = {}
            for task in self.tasks.values():
                status_counts[task.status] = status_counts.get(task.status, 0) + 1
            return {
                "sessions": len(self.sessions),
                "tasks": len(self.tasks),
                "runAttempts": len(self.run_attempts),
                "events": sum(len(items) for items in self.events.values()),
                "pendingRequests": sum(
                    request.status == "pending" for request in self.pending_requests.values()
                ),
                "taskStatusCounts": status_counts,
                "authorizationAuditRecords": len(self.authorization_audit),
            }

    def append_authorization_audit(self, record: dict[str, Any]) -> None:
        """Persist one sanitized App Server authorization decision."""

        if not isinstance(record, dict):
            raise ProtocolError("authorization audit record must be an object")
        with self._lock:
            enriched = dict(record)
            self._authorization_audit_sequence += 1
            enriched["auditSequence"] = self._authorization_audit_sequence
            enriched["previousHash"] = self._authorization_audit_head
            enriched["recordHash"] = audit_record_hash(enriched, self._authorization_audit_head)
            self.authorization_audit.append(enriched)
            self._authorization_audit_head = enriched["recordHash"]

    def list_authorization_audit(
        self,
        *,
        tenant_id: str | None = None,
        limit: int = 100,
        cursor: str | None = None,
    ) -> list[dict[str, Any]]:
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
            raise ProtocolError("authorization audit limit must be positive")
        with self._lock:
            records = [
                dict(record)
                for record in sorted(
                    self.authorization_audit,
                    key=lambda item: (
                        str(item.get("occurredAt") or ""),
                        int(item.get("auditSequence") or 0),
                    ),
                    reverse=True,
                )
                if tenant_id is None or record.get("tenantId") == tenant_id
            ]
            if cursor:
                try:
                    cursor_time, cursor_id, cursor_sequence = decode_audit_cursor(cursor)
                except ValueError as exc:
                    raise ProtocolError(str(exc)) from exc
                records = [
                    record for record in records
                    if (
                        int(record.get("auditSequence") or 0) < cursor_sequence
                        if cursor_sequence is not None
                        else (
                        str(record.get("occurredAt") or "") < cursor_time
                        or (
                            str(record.get("occurredAt") or "") == cursor_time
                            and str(record.get("auditId") or "") < cursor_id
                        )
                        )
                    )
                ]
            return records[:limit]

    def verify_authorization_audit_integrity(
        self,
        *,
        archive_path: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            records = list(self.authorization_audit)
        result = verify_audit_chain(records)
        if archive_path:
            result["archivePath"] = str(archive_path)
            result["archiveVerification"] = "not_supported_for_in_memory_store"
        return result

    def create_session(
        self,
        *,
        session_id: str | None = None,
        title: str = "",
        workspace_id: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> SessionRecord:
        session_id = session_id or new_id("session")
        with self._lock:
            if session_id in self.sessions:
                raise ProtocolError("session already exists")
            record = SessionRecord(
                session_id=session_id,
                title=title[:120],
                workspace_id=workspace_id,
                metadata=dict(metadata or {}),
            )
            self.sessions[session_id] = record
            return record

    def get_session(self, session_id: str) -> SessionRecord | None:
        with self._lock:
            return self.sessions.get(session_id)

    def list_sessions(
        self,
        *,
        include_closed: bool = False,
        limit: int = 100,
    ) -> list[SessionRecord]:
        """Return sessions ordered by most recently updated first."""
        capped = max(1, min(int(limit or 1), 500))
        with self._lock:
            records = list(self.sessions.values())
        if not include_closed:
            records = [item for item in records if item.status != "closed"]
        records.sort(key=lambda item: (item.updated_at, item.session_id), reverse=True)
        return records[:capped]

    def rename_session(self, session_id: str, title: str) -> SessionRecord:
        cleaned = str(title or "").strip()[:120]
        if not cleaned:
            raise ProtocolError("session title cannot be empty")
        with self._lock:
            session = self._require_session(session_id)
            session.title = cleaned
            session.updated_at = _now()
            return session

    def close_session(self, session_id: str) -> SessionRecord:
        with self._lock:
            session = self._require_session(session_id)
            session.status = "closed"
            session.updated_at = _now()
            return session

    def archive_session(self, session_id: str) -> SessionRecord:
        with self._lock:
            session = self._require_session(session_id)
            if session.status == "closed":
                raise ProtocolError("closed session cannot be archived")
            session.status = "archived"
            session.updated_at = _now()
            return session

    def resume_session(self, session_id: str) -> SessionRecord:
        with self._lock:
            session = self._require_session(session_id)
            session.status = "active"
            session.updated_at = _now()
            return session

    def clone_session(
        self,
        session_id: str,
        *,
        new_session_id: str | None = None,
        title: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> tuple[SessionRecord, list[TaskRecord]]:
        """Create a safe session snapshot without reusing runtime runs.

        Cloned tasks retain their input and provenance but never reuse the
        source ``run_id`` or pending approval.  They are explicit snapshots,
        not a second worker lease for the original task.
        """

        source = self.get_session(session_id)
        if source is None:
            raise ProtocolError("session does not exist")
        cloned = self.create_session(
            session_id=new_session_id,
            title=title or f"{source.title} (复制)",
            workspace_id=source.workspace_id,
            metadata={
                **_clone_payload(source.metadata),
                **_clone_payload(metadata or {}),
                "clonedFromSessionId": source.session_id,
                "snapshotEventCursor": max(
                    (task.event_cursor for task in self.list_tasks(session_id)), default=0,
                ),
            },
        )
        cloned_tasks: list[TaskRecord] = []
        for source_task in self.list_tasks(session_id):
            input_payload = {
                **_clone_payload(source_task.input_payload),
                "clonedFromTaskId": source_task.task_id,
                "parentTaskId": source_task.task_id,
            }
            task = self.create_task(cloned.session_id, input_payload)
            task = self.update_task_status(task.task_id, "cloned")
            self.append_event(
                task.task_id,
                "task.cloned",
                {
                    "sourceTaskId": source_task.task_id,
                    "sourceStatus": source_task.status,
                    "sourceEventCursor": source_task.event_cursor,
                },
                correlation_id=task.task_id,
            )
            cloned_tasks.append(task)
        return cloned, cloned_tasks

    def create_task(
        self,
        session_id: str,
        input_payload: dict[str, Any],
        *,
        task_id: str | None = None,
    ) -> TaskRecord:
        with self._lock:
            self._require_session(session_id)
            task_id = task_id or new_id("task")
            if task_id in self.tasks:
                raise ProtocolError("task already exists")
            task = TaskRecord(
                task_id=task_id,
                session_id=session_id,
                input_payload=dict(input_payload),
                run_id=str(input_payload.get("runId") or ""),
                parent_task_id=(str(input_payload.get("parentTaskId"))
                                if input_payload.get("parentTaskId") else None),
            )
            self.tasks[task_id] = task
            self.events[task_id] = []
            return task

    def get_task(self, task_id: str) -> TaskRecord | None:
        with self._lock:
            return self.tasks.get(task_id)

    def list_tasks(self, session_id: str) -> list[TaskRecord]:
        with self._lock:
            return [task for task in self.tasks.values() if task.session_id == session_id]

    def list_nonterminal_tasks(self) -> list[TaskRecord]:
        """Return tasks that may need runtime reconciliation after restart."""
        with self._lock:
            return [
                task for task in self.tasks.values()
                if not _terminal_status(task.status)
            ]

    def update_task_status(self, task_id: str, status: str) -> TaskRecord:
        with self._lock:
            task = self._require_task(task_id)
            if _terminal_status(task.status):
                return task
            task.status = status
            task.updated_at = _now()
            return task

    def assign_task_run(self, task_id: str, run_id: str) -> TaskRecord:
        if not isinstance(run_id, str) or not run_id.strip():
            raise ProtocolError("runId must be a non-empty string")
        with self._lock:
            task = self._require_task(task_id)
            task.run_id = run_id
            task.run_attempt = max(1, task.run_attempt + 1)
            task.updated_at = _now()
            return task

    def register_run_attempt(
        self, task_id: str, run_id: str, *, status: str = "starting",
        reason: str = "", successor_of: str | None = None,
        graph_version: str = "1", policy_version: str = "",
    ) -> dict[str, Any]:
        with self._lock:
            task = self._require_task(task_id)
            existing = self.run_attempts.get(run_id)
            if existing is not None:
                return dict(existing)
            attempt = max(1, task.run_attempt or 1)
            now = _now()
            record = {
                "runId": run_id, "taskId": task_id, "sessionId": task.session_id,
                "attempt": attempt, "status": status, "reason": reason,
                "successorOf": successor_of, "graphVersion": graph_version,
                "policyVersion": policy_version, "sideEffectState": "none",
                "workerId": None, "leaseExpiresAt": None,
                "createdAt": now, "updatedAt": now,
            }
            self.run_attempts[run_id] = record
            return dict(record)

    def get_run_attempt(self, run_id: str) -> dict[str, Any] | None:
        with self._lock:
            value = self.run_attempts.get(run_id)
            return dict(value) if value else None

    def update_run_attempt(self, run_id: str, *, status: str | None = None,
                           side_effect_state: str | None = None,
                           reason: str | None = None) -> dict[str, Any]:
        with self._lock:
            record = self.run_attempts.get(run_id)
            if record is None:
                raise ProtocolError("run attempt does not exist")
            if status is not None:
                if not _terminal_status(str(record.get("status") or "")):
                    record["status"] = status
            if side_effect_state is not None:
                record["sideEffectState"] = side_effect_state
            if reason is not None:
                record["reason"] = reason
            record["updatedAt"] = _now()
            return dict(record)

    def claim_run_lease(self, run_id: str, worker_id: str, lease_sec: float = 60.0) -> bool:
        if not run_id or not worker_id or lease_sec <= 0:
            raise ProtocolError("run lease parameters are invalid")
        with self._lock:
            record = self.run_attempts.get(run_id)
            if record is None:
                raise ProtocolError("run attempt does not exist")
            now = time()
            owner = record.get("workerId")
            expires = float(record.get("leaseExpiresAt") or 0.0)
            if owner and owner != worker_id and expires > now:
                return False
            record["workerId"] = worker_id
            record["leaseExpiresAt"] = now + float(lease_sec)
            record["updatedAt"] = _now()
            return True

    def renew_run_lease(self, run_id: str, worker_id: str, lease_sec: float = 60.0) -> bool:
        if not run_id or not worker_id or lease_sec <= 0:
            raise ProtocolError("run lease parameters are invalid")
        with self._lock:
            record = self.run_attempts.get(run_id)
            if record is None or record.get("workerId") != worker_id:
                return False
            if float(record.get("leaseExpiresAt") or 0.0) <= time():
                return False
            record["leaseExpiresAt"] = time() + float(lease_sec)
            record["updatedAt"] = _now()
            return True

    def release_run_lease(self, run_id: str, worker_id: str) -> bool:
        with self._lock:
            record = self.run_attempts.get(run_id)
            if record is None or record.get("workerId") != worker_id:
                return False
            record["workerId"] = None
            record["leaseExpiresAt"] = None
            record["updatedAt"] = _now()
            return True

    def append_event(
        self,
        task_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
        *,
        correlation_id: str | None = None,
        causation_id: str | None = None,
        source_sequence: int | None = None,
    ) -> Envelope:
        with self._lock:
            task = self._require_task(task_id)
            if source_sequence is not None:
                existing = self._source_events.get((task_id, int(source_sequence)))
                if existing is not None:
                    return existing
            task.event_cursor += 1
            task.updated_at = _now()
            event = Envelope.event(
                event_type,
                payload,
                session_id=task.session_id,
                task_id=task.task_id,
                sequence=task.event_cursor,
                correlation_id=correlation_id or task.task_id,
                causation_id=causation_id,
            )
            self.events[task_id].append(event)
            self._event_outbox[event.message_id] = {
                "outboxId": event.message_id,
                "taskId": task_id,
                "messageId": event.message_id,
                "status": "pending",
                "attempts": 0,
                "event": event.to_dict(),
            }
            if source_sequence is not None:
                self._source_events[(task_id, int(source_sequence))] = event
            return event

    def append_event_with_projection(
        self,
        task_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
        *,
        correlation_id: str | None = None,
        causation_id: str | None = None,
        source_sequence: int | None = None,
    ) -> Envelope:
        """Append an event and project widget state under one lock."""
        with self._lock:
            event = self.append_event(
                task_id,
                event_type,
                payload,
                correlation_id=correlation_id,
                causation_id=causation_id,
                source_sequence=source_sequence,
            )
            task = self._require_task(task_id)
            event_payload = event.payload if isinstance(event.payload, dict) else {}
            run_id = str(event_payload.get("runId") or task.run_id or "")
            self._project_widget_locked(run_id, event.event_type, event_payload)
            return event

    def ensure_event_outbox(self, event: Envelope) -> None:
        """Backfill the outbox row for an event created before the bridge."""
        with self._lock:
            self._event_outbox.setdefault(event.message_id, {
                "outboxId": event.message_id,
                "taskId": event.task_id,
                "messageId": event.message_id,
                "status": "pending",
                "attempts": 0,
                "event": event.to_dict(),
            })

    def pending_event_outbox(self, limit: int = 100) -> list[dict[str, Any]]:
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
            raise ProtocolError("outbox limit must be positive")
        with self._lock:
            return [
                dict(item)
                for item in list(self._event_outbox.values())
                if item.get("status") == "pending"
            ][:limit]

    def mark_event_outbox_delivered(self, message_id: str) -> bool:
        with self._lock:
            item = self._event_outbox.get(message_id)
            if item is None:
                return False
            item["status"] = "delivered"
            return True

    def mark_event_outbox_failed(self, message_id: str, reason: str = "") -> bool:
        with self._lock:
            item = self._event_outbox.get(message_id)
            if item is None:
                return False
            item["attempts"] = int(item.get("attempts") or 0) + 1
            item["lastError"] = str(reason or "")[:500]
            return True

    def replay_events(self, task_id: str, after_sequence: int = 0) -> list[Envelope]:
        if not isinstance(after_sequence, int) or after_sequence < 0:
            raise ProtocolError("afterSequence must be a non-negative integer")
        with self._lock:
            self._require_task(task_id)
            return [
                event
                for event in self.events[task_id]
                if (event.sequence or 0) > after_sequence
            ]

    def task_id_for_run(self, run_id: str) -> str | None:
        with self._lock:
            for task in self.tasks.values():
                if task.run_id == run_id:
                    return task.task_id
        return None

    def save_checkpoint(self, run_id: str, payload: dict[str, Any], status: str) -> None:
        if not run_id or not isinstance(payload, dict):
            raise ProtocolError("checkpoint parameters are invalid")
        with self._lock:
            self.checkpoints[run_id] = (dict(payload), str(status or "running"))

    def load_checkpoint(self, run_id: str) -> tuple[dict[str, Any], str]:
        with self._lock:
            value = self.checkpoints.get(run_id)
            if value is None:
                raise ValueError("checkpoint does not exist")
            return dict(value[0]), value[1]

    def ensure_runtime_record(
        self,
        run_id: str,
        kind: str,
        key: str,
        *,
        status: str = "requested",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        identity = (str(run_id), str(kind), str(key))
        with self._lock:
            record = self.runtime_claims.get(identity)
            if record is None:
                record = {
                    "runId": str(run_id), "kind": str(kind), "key": str(key),
                    "status": str(status), "claimToken": None,
                    "metadata": dict(metadata or {}), "result": None,
                }
                self.runtime_claims[identity] = record
            return dict(record)

    def claim_runtime_record(
        self,
        run_id: str,
        kind: str,
        key: str,
        *,
        metadata: dict[str, Any] | None = None,
        reclaim_failed: bool = False,
    ) -> dict[str, Any]:
        token = new_id("claim")
        identity = (str(run_id), str(kind), str(key))
        with self._lock:
            record = self.runtime_claims.get(identity)
            if record is None:
                record = {
                    "runId": str(run_id), "kind": str(kind), "key": str(key),
                    "status": "claimed", "claimToken": token,
                    "metadata": dict(metadata or {}), "result": None,
                }
                self.runtime_claims[identity] = record
                return dict(record)
            if record.get("status") in {"succeeded", "approved", "rejected", "expired"}:
                return dict(record)
            if record.get("status") == "failed" and reclaim_failed:
                record.update({"status": "claimed", "claimToken": token,
                               "result": None, "metadata": dict(metadata or record.get("metadata") or {})})
                return dict(record)
            if record.get("status") == "requested":
                record.update({"status": "claimed", "claimToken": token,
                               "metadata": dict(metadata or record.get("metadata") or {})})
                return dict(record)
            return {**record, "status": "unknown", "claimToken": None}

    def complete_runtime_record(
        self,
        run_id: str,
        kind: str,
        key: str,
        claim_token: str,
        *,
        status: str,
        result: dict[str, Any] | None = None,
    ) -> int:
        identity = (str(run_id), str(kind), str(key))
        with self._lock:
            record = self.runtime_claims.get(identity)
            if record is None or record.get("status") != "claimed" or record.get("claimToken") != claim_token:
                return 0
            record.update({"status": str(status), "result": dict(result or {})})
            return 1

    def delete_runtime_record(self, run_id: str, kind: str, key: str, *, status: str = "claimed") -> int:
        identity = (str(run_id), str(kind), str(key))
        with self._lock:
            record = self.runtime_claims.get(identity)
            if record is None or record.get("status") != status:
                return 0
            del self.runtime_claims[identity]
            return 1

    def upsert_runtime_record(
        self,
        run_id: str,
        kind: str,
        key: str,
        *,
        status: str,
        metadata: dict[str, Any] | None = None,
        result: dict[str, Any] | None = None,
    ) -> int:
        identity = (str(run_id), str(kind), str(key))
        with self._lock:
            self.runtime_claims[identity] = {
                "runId": str(run_id), "kind": str(kind), "key": str(key),
                "status": str(status), "claimToken": None,
                "metadata": dict(metadata or {}), "result": dict(result or {}),
            }
            return 1

    def save_widget(self, run_id: str, spec: dict[str, Any]) -> str:
        if not run_id or not isinstance(spec, dict):
            raise ProtocolError("widget parameters are invalid")
        with self._lock:
            return self._save_widget_locked(run_id, spec)

    def patch_widget(
        self, run_id: str, widget_id: str, data_path: str,
        value: Any, state: str | None = None,
    ) -> bool:
        with self._lock:
            return self._patch_widget_locked(run_id, widget_id, data_path, value, state)

    def _save_widget_locked(self, run_id: str, spec: dict[str, Any]) -> str:
        widget_id = str(spec.get("id") or new_id("widget"))
        widget_id = widget_id.removeprefix(f"{run_id}:")
        stored = deepcopy(spec)
        stored["id"] = widget_id
        self.widgets[(str(run_id), widget_id)] = stored
        return f"{run_id}:{widget_id}"

    def _patch_widget_locked(
        self, run_id: str, widget_id: str, data_path: str,
        value: Any, state: str | None = None,
    ) -> bool:
        short_id = str(widget_id).removeprefix(f"{run_id}:")
        widget = self.widgets.get((str(run_id), short_id))
        if widget is None:
            return False
        payload = widget.setdefault("data", {})
        if not isinstance(payload, dict):
            payload = {}
            widget["data"] = payload
        keys = [key for key in str(data_path or "").split(".") if key]
        target = payload
        for key in keys[:-1]:
            child = target.get(key)
            if not isinstance(child, dict):
                child = {}
                target[key] = child
            target = child
        if keys:
            target[keys[-1]] = value
        if state:
            widget["state"] = state
        return True

    def _project_widget_locked(
        self, run_id: str, event_type: str, payload: dict[str, Any],
    ) -> None:
        if not run_id:
            return
        if event_type == "widget.emit" and isinstance(payload.get("widget"), dict):
            self._save_widget_locked(run_id, payload["widget"])
        elif event_type == "widget.patch":
            self._patch_widget_locked(
                run_id,
                str(payload.get("id") or ""),
                str(payload.get("dataPath") or ""),
                payload.get("value"),
                payload.get("state"),
            )

    def list_widgets(self, run_id: str) -> list[dict[str, Any]]:
        with self._lock:
            return [
                deepcopy(widget)
                for (widget_run_id, _widget_id), widget in self.widgets.items()
                if widget_run_id == str(run_id)
            ]

    def enqueue_run_input(
        self, run_id: str, input_id: str, kind: str, payload: dict[str, Any],
    ) -> None:
        if kind not in {"user_steering", "user_message", "widget_feedback"}:
            raise ValueError("无效的运行输入类型")
        if not isinstance(input_id, str) or not 1 <= len(input_id) <= 128:
            raise ValueError("运行输入 inputId 必须为 1–128 个字符")
        if not isinstance(payload, dict):
            raise ValueError("运行输入必须是对象")
        identity = (str(run_id), input_id)
        with self._lock:
            self.run_inputs.setdefault(identity, {
                "runId": str(run_id), "inputId": input_id, "kind": kind,
                "payload": deepcopy(payload), "status": "pending",
                "createdAt": time(), "claimToken": None, "claimedAt": None,
            })

    def consume_run_inputs(self, run_id: str) -> list[dict[str, Any]]:
        claim_token = new_id("input-claim")
        now = time()
        with self._lock:
            rows = [
                item for (item_run_id, _input_id), item in self.run_inputs.items()
                if item_run_id == str(run_id)
                and (
                    item.get("status") == "pending"
                    or (
                        item.get("status") == "claimed"
                        and float(item.get("claimedAt") or 0.0) <= now - 120.0
                    )
                )
            ]
            rows.sort(key=lambda item: (float(item.get("createdAt") or 0.0), item["inputId"]))
            for item in rows:
                item.update({"status": "claimed", "claimToken": claim_token, "claimedAt": now})
            return [
                {
                    "inputId": item["inputId"], "kind": item["kind"],
                    "claimToken": claim_token, "payload": deepcopy(item["payload"]),
                }
                for item in rows
            ]

    def finalize_run_inputs(
        self, run_id: str, claim_token: str, input_ids: list[str], status: str = "applied",
    ) -> int:
        if status not in {"applied", "failed"}:
            raise ValueError("无效的运行输入最终状态")
        ids = {item for item in input_ids if isinstance(item, str)}
        if not ids:
            return 0
        count = 0
        with self._lock:
            for (item_run_id, input_id), item in self.run_inputs.items():
                if (
                    item_run_id == str(run_id) and input_id in ids
                    and item.get("claimToken") == claim_token
                    and item.get("status") == "claimed"
                ):
                    item.update({"status": status, "appliedAt": time()})
                    count += 1
        return count

    def event_bounds(self, task_id: str) -> tuple[int | None, int | None]:
        """Return the retained event sequence range for a task.

        The bounds let a connection distinguish an ordinary empty poll from
        a cursor that points before the retained journal.  SQLite and memory
        stores expose the same method so the coordinator does not need to
        know which persistence backend is active.
        """

        with self._lock:
            self._require_task(task_id)
            events = self.events[task_id]
            if not events:
                return None, None
            return int(events[0].sequence or 0), int(events[-1].sequence or 0)

    def save_pending_request(self, request: PendingRequest) -> None:
        with self._lock:
            if request.request_id in self.pending_requests:
                raise ProtocolError("server request already exists")
            self._require_task(request.task_id)
            self.pending_requests[request.request_id] = request
            task = self.tasks[request.task_id]
            task.pending_request_id = request.request_id
            task.status = "awaiting_approval"
            task.updated_at = _now()

    def get_pending_request(self, request_id: str) -> PendingRequest | None:
        with self._lock:
            return self.pending_requests.get(request_id)

    def list_pending_requests(
        self,
        *,
        session_id: str | None = None,
        task_id: str | None = None,
    ) -> list[PendingRequest]:
        with self._lock:
            return [
                request for request in self.pending_requests.values()
                if request.status == "pending"
                and (session_id is None or request.session_id == session_id)
                and (task_id is None or request.task_id == task_id)
            ]

    def resolve_pending_request(
        self,
        request_id: str,
        response: dict[str, Any],
    ) -> PendingRequest:
        with self._lock:
            request = self.pending_requests.get(request_id)
            if request is None:
                raise ProtocolError("server request does not exist")
            if request.status != "pending":
                return request
            request.status = "resolved"
            request.response = dict(response)
            task = self._require_task(request.task_id)
            if task.pending_request_id == request_id:
                task.pending_request_id = None
            if task.status == "awaiting_approval":
                task.status = "accepted"
            task.updated_at = _now()
            return request

    def begin_pending_request_resolution(
        self, request_id: str, response: dict[str, Any]
    ) -> PendingRequest:
        """Move an approval into the runtime-resume phase atomically."""
        with self._lock:
            request = self.pending_requests.get(request_id)
            if request is None:
                raise ProtocolError("server request does not exist")
            if request.status in {"resolved", "resuming"}:
                return request
            if request.status != "pending":
                raise ProtocolError("server request is not actionable")
            request.status = "resuming"
            request.response = dict(response)
            task = self._require_task(request.task_id)
            if task.status == "awaiting_approval":
                task.status = "resuming"
            task.updated_at = _now()
            return request

    def complete_pending_request(self, request_id: str) -> PendingRequest:
        """Commit a started approval resume without clobbering terminal state."""
        with self._lock:
            request = self.pending_requests.get(request_id)
            if request is None:
                raise ProtocolError("server request does not exist")
            if request.status == "resolved":
                return request
            if request.status != "resuming":
                raise ProtocolError("server request is not resuming")
            request.status = "resolved"
            task = self._require_task(request.task_id)
            if task.pending_request_id == request_id:
                task.pending_request_id = None
            if not _terminal_status(task.status) and task.status in {"resuming", "awaiting_approval"}:
                task.status = "accepted"
            task.updated_at = _now()
            return request

    def fail_pending_request_resume(self, request_id: str, reason: str) -> PendingRequest:
        """Return a failed resume to pending so it can be retried safely."""
        with self._lock:
            request = self.pending_requests.get(request_id)
            if request is None:
                raise ProtocolError("server request does not exist")
            if request.status == "resolved":
                return request
            request.status = "pending"
            request.response = {**(request.response or {}), "resumeError": str(reason)[:500]}
            task = self._require_task(request.task_id)
            if not _terminal_status(task.status):
                task.status = "awaiting_approval"
            task.updated_at = _now()
            return request

    def _require_session(self, session_id: str) -> SessionRecord:
        session = self.sessions.get(session_id)
        if session is None:
            raise ProtocolError("session does not exist")
        return session

    def _require_task(self, task_id: str) -> TaskRecord:
        task = self.tasks.get(task_id)
        if task is None:
            raise ProtocolError("task does not exist")
        return task
