"""SQLite-backed LASP state using the application's existing database.

The protocol tables are intentionally separate from ``agent_runs`` and
``run_events``.  The latter remain the canonical execution/audit records while
these tables store the App Server's Session/Task/Event contract and command
idempotency.  A task may point at an existing durable ``run_id``.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from datetime import timedelta
from time import time
from typing import Any

from lumavest.db import store as db_store

from .protocol import Envelope, ProtocolError, new_id
from .governance import (
    audit_record_hash,
    decode_audit_cursor,
    verify_audit_chain,
)
from .audit_archive import (
    AuditArchiveSink,
    LocalJsonlAuditArchiveSink,
    load_local_jsonl_archive,
)
from .store import InMemoryProtocolStore, PendingRequest, SessionRecord, TaskRecord, _terminal_status


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class SqliteProtocolStore(InMemoryProtocolStore):
    """Durable implementation of the App Server store contract."""

    def __init__(self, db_path: Path | None = None, *, command_claim_timeout_sec: float = 60.0) -> None:
        # Keep the parent initialization for the lock and API shape. State is
        # read from SQLite on every operation so multiple app processes see the
        # same task/event cursor.
        super().__init__(command_claim_timeout_sec=command_claim_timeout_sec)
        self.db_path = db_path
        if command_claim_timeout_sec <= 0:
            raise ValueError("command_claim_timeout_sec must be positive")
        self.command_claim_timeout_sec = float(command_claim_timeout_sec)
        self.ensure_schema()

    def _connect(self):
        return db_store.connect(self.db_path)

    def health(self) -> dict[str, int]:
        with self._connect() as conn:
            sessions = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]
            tasks = conn.execute("SELECT COUNT(*) FROM lasp_tasks").fetchone()[0]
            run_attempts = conn.execute("SELECT COUNT(*) FROM lasp_run_attempts").fetchone()[0]
            events = conn.execute("SELECT COUNT(*) FROM lasp_events").fetchone()[0]
            pending = conn.execute(
                "SELECT COUNT(*) FROM lasp_pending_requests WHERE status = 'pending'"
            ).fetchone()[0]
            status_rows = conn.execute(
                "SELECT status, COUNT(*) FROM lasp_tasks GROUP BY status"
            ).fetchall()
            audit_records = conn.execute(
                "SELECT COUNT(*) FROM lasp_authorization_audit"
            ).fetchone()[0]
        return {
            "sessions": int(sessions),
            "tasks": int(tasks),
            "runAttempts": int(run_attempts),
            "events": int(events),
            "pendingRequests": int(pending),
            "taskStatusCounts": {str(row[0]): int(row[1]) for row in status_rows},
            "authorizationAuditRecords": int(audit_records),
        }

    def ensure_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS lasp_tasks (
                    task_id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
                    run_id TEXT,
                    status TEXT NOT NULL DEFAULT 'accepted',
                    input_json TEXT NOT NULL,
                    event_cursor INTEGER NOT NULL DEFAULT 0,
                    pending_request_id TEXT,
                    run_attempt INTEGER NOT NULL DEFAULT 0,
                    parent_task_id TEXT,
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
                );
                CREATE INDEX IF NOT EXISTS idx_lasp_tasks_session
                    ON lasp_tasks(session_id, created_at);
                CREATE INDEX IF NOT EXISTS idx_lasp_tasks_run
                    ON lasp_tasks(run_id);
                CREATE TABLE IF NOT EXISTS lasp_run_attempts (
                    run_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL REFERENCES lasp_tasks(task_id) ON DELETE CASCADE,
                    session_id TEXT NOT NULL,
                    attempt INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    reason TEXT NOT NULL DEFAULT '',
                    successor_of TEXT,
                    graph_version TEXT NOT NULL DEFAULT '1',
                    policy_version TEXT NOT NULL DEFAULT '',
                    side_effect_state TEXT NOT NULL DEFAULT 'none',
                    worker_id TEXT,
                    lease_expires_at REAL,
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
                );
                CREATE INDEX IF NOT EXISTS idx_lasp_run_attempts_task
                    ON lasp_run_attempts(task_id, attempt);
                CREATE TABLE IF NOT EXISTS lasp_events (
                    task_id TEXT NOT NULL REFERENCES lasp_tasks(task_id) ON DELETE CASCADE,
                    sequence INTEGER NOT NULL,
                    message_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    correlation_id TEXT,
                    causation_id TEXT,
                    source_sequence INTEGER,
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    PRIMARY KEY (task_id, sequence)
                );
                CREATE TABLE IF NOT EXISTS lasp_event_outbox (
                    outbox_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL REFERENCES lasp_tasks(task_id) ON DELETE CASCADE,
                    sequence INTEGER NOT NULL,
                    message_id TEXT NOT NULL UNIQUE,
                    event_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    attempts INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    delivered_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_lasp_event_outbox_pending
                    ON lasp_event_outbox(status, created_at);
                CREATE TABLE IF NOT EXISTS lasp_checkpoints (
                    run_id TEXT PRIMARY KEY,
                    task_id TEXT,
                    status TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
                );
                CREATE INDEX IF NOT EXISTS idx_lasp_checkpoints_task
                    ON lasp_checkpoints(task_id);
                CREATE TABLE IF NOT EXISTS lasp_runtime_claims (
                    run_id TEXT NOT NULL,
                    claim_kind TEXT NOT NULL,
                    claim_key TEXT NOT NULL,
                    status TEXT NOT NULL,
                    claim_token TEXT,
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    result_json TEXT,
                    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                    PRIMARY KEY (run_id, claim_kind, claim_key)
                );
                CREATE INDEX IF NOT EXISTS idx_lasp_runtime_claims_run
                    ON lasp_runtime_claims(run_id, claim_kind, status);
                CREATE TABLE IF NOT EXISTS lasp_widgets (
                    run_id TEXT NOT NULL,
                    widget_id TEXT NOT NULL,
                    spec_json TEXT NOT NULL,
                    state TEXT NOT NULL DEFAULT 'ready',
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                    PRIMARY KEY (run_id, widget_id)
                );
                CREATE INDEX IF NOT EXISTS idx_lasp_widgets_run
                    ON lasp_widgets(run_id, created_at);
                CREATE TABLE IF NOT EXISTS lasp_run_inputs (
                    run_id TEXT NOT NULL,
                    input_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    claim_token TEXT,
                    claimed_at TEXT,
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    applied_at TEXT,
                    PRIMARY KEY (run_id, input_id)
                );
                CREATE INDEX IF NOT EXISTS idx_lasp_run_inputs_pending
                    ON lasp_run_inputs(run_id, status, created_at);
                CREATE TABLE IF NOT EXISTS lasp_command_results (
                    command_id TEXT PRIMARY KEY,
                    messages_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'completed',
                    claim_owner TEXT,
                    claimed_at TEXT,
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                );
                CREATE TABLE IF NOT EXISTS lasp_pending_requests (
                    request_id TEXT PRIMARY KEY,
                    request_type TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    task_id TEXT NOT NULL REFERENCES lasp_tasks(task_id) ON DELETE CASCADE,
                    payload_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    response_json TEXT,
                    created_at TEXT NOT NULL DEFAULT (datetime('now')),
                    expires_at TEXT
                );
                CREATE TABLE IF NOT EXISTS lasp_authorization_audit (
                    audit_id TEXT PRIMARY KEY,
                    occurred_at TEXT NOT NULL,
                    tenant_id TEXT NOT NULL,
                    principal_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    session_id TEXT,
                    task_id TEXT,
                    command_id TEXT,
                    previous_hash TEXT NOT NULL DEFAULT '',
                    record_hash TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_lasp_auth_audit_tenant_time
                    ON lasp_authorization_audit(tenant_id, occurred_at);
                """
            )
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(lasp_events)")}
            if "source_sequence" not in columns:
                conn.execute("ALTER TABLE lasp_events ADD COLUMN source_sequence INTEGER")
            conn.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_lasp_events_source "
                "ON lasp_events(task_id, source_sequence) WHERE source_sequence IS NOT NULL"
            )
            task_columns = {row["name"] for row in conn.execute("PRAGMA table_info(lasp_tasks)")}
            if "run_attempt" not in task_columns:
                conn.execute("ALTER TABLE lasp_tasks ADD COLUMN run_attempt INTEGER NOT NULL DEFAULT 0")
            if "parent_task_id" not in task_columns:
                conn.execute("ALTER TABLE lasp_tasks ADD COLUMN parent_task_id TEXT")
            attempt_columns = {row["name"] for row in conn.execute("PRAGMA table_info(lasp_run_attempts)")}
            if "worker_id" not in attempt_columns:
                conn.execute("ALTER TABLE lasp_run_attempts ADD COLUMN worker_id TEXT")
            if "lease_expires_at" not in attempt_columns:
                conn.execute("ALTER TABLE lasp_run_attempts ADD COLUMN lease_expires_at REAL")
            command_columns = {row["name"] for row in conn.execute("PRAGMA table_info(lasp_command_results)")}
            if "status" not in command_columns:
                conn.execute(
                    "ALTER TABLE lasp_command_results ADD COLUMN status TEXT NOT NULL DEFAULT 'completed'"
                )
            if "claim_owner" not in command_columns:
                conn.execute("ALTER TABLE lasp_command_results ADD COLUMN claim_owner TEXT")
            if "claimed_at" not in command_columns:
                conn.execute("ALTER TABLE lasp_command_results ADD COLUMN claimed_at TEXT")
            audit_columns = {row["name"] for row in conn.execute("PRAGMA table_info(lasp_authorization_audit)")}
            if "previous_hash" not in audit_columns:
                conn.execute(
                    "ALTER TABLE lasp_authorization_audit ADD COLUMN previous_hash TEXT NOT NULL DEFAULT ''"
                )
            if "record_hash" not in audit_columns:
                conn.execute(
                    "ALTER TABLE lasp_authorization_audit ADD COLUMN record_hash TEXT NOT NULL DEFAULT ''"
                )
            audit_rows = conn.execute(
                "SELECT rowid, * FROM lasp_authorization_audit ORDER BY rowid ASC"
            ).fetchall()
            if audit_rows and any(not str(row["record_hash"] or "") for row in audit_rows):
                previous_hash = ""
                for row in audit_rows:
                    record = self._audit_row_to_dict(row)
                    record_hash = audit_record_hash(record, previous_hash)
                    conn.execute(
                        "UPDATE lasp_authorization_audit SET previous_hash=?, record_hash=? WHERE audit_id=?",
                        (previous_hash, record_hash, row["audit_id"]),
                    )
                    previous_hash = record_hash

    def get_command_result(self, command_id: str) -> list[Envelope] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT messages_json,status FROM lasp_command_results WHERE command_id=?",
                (command_id,),
            ).fetchone()
        if row is None or str(row["status"] or "completed") != "completed":
            return None
        return [Envelope.from_dict(item) for item in json.loads(row["messages_json"])]

    def save_command_result(self, command_id: str, messages: list[Envelope]) -> None:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO lasp_command_results(command_id,messages_json,status,claim_owner,claimed_at) VALUES(?,?, 'completed', NULL, NULL)",
                (command_id, json.dumps([item.to_dict() for item in messages], ensure_ascii=False)),
            )

    def claim_command(self, command_id: str, owner_id: str) -> tuple[str, list[Envelope] | None]:
        if not command_id or not owner_id:
            raise ProtocolError("command claim requires commandId and ownerId")
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT status,messages_json,claim_owner,claimed_at FROM lasp_command_results WHERE command_id=?",
                (command_id,),
            ).fetchone()
            if row is not None and str(row["status"] or "completed") == "completed":
                return "completed", [Envelope.from_dict(item) for item in json.loads(row["messages_json"])]
            if row is not None and str(row["status"] or "") == "running":
                if str(row["claim_owner"] or "") == owner_id:
                    return "claimed", None
                try:
                    age = time() - float(row["claimed_at"] or 0.0)
                except (TypeError, ValueError):
                    # Read claims written by older versions that used a
                    # SQLite datetime string rather than an epoch value.
                    age = conn.execute(
                        "SELECT COALESCE((julianday('now') - julianday(?)) * 86400.0, 0.0)",
                        (row["claimed_at"],),
                    ).fetchone()[0]
                if float(age or 0.0) < self.command_claim_timeout_sec:
                    return "in_progress", None
                conn.execute(
                    "UPDATE lasp_command_results SET claim_owner=?,claimed_at=? WHERE command_id=? AND status='running'",
                    (owner_id, str(time()), command_id),
                )
                return "claimed", None
            if row is None:
                conn.execute(
                    "INSERT INTO lasp_command_results(command_id,messages_json,status,claim_owner,claimed_at) VALUES(?, '[]', 'running', ?, ?)",
                    (command_id, owner_id, str(time())),
                )
            else:
                conn.execute(
                    "UPDATE lasp_command_results SET status='running',claim_owner=?,claimed_at=? WHERE command_id=?",
                    (owner_id, str(time()), command_id),
                )
            return "claimed", None

    def complete_command(self, command_id: str, owner_id: str, messages: list[Envelope]) -> None:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            result = conn.execute(
                "UPDATE lasp_command_results SET messages_json=?,status='completed',claim_owner=NULL,claimed_at=NULL WHERE command_id=? AND status='running' AND claim_owner=?",
                (json.dumps([item.to_dict() for item in messages], ensure_ascii=False), command_id, owner_id),
            )
            if result.rowcount != 1:
                raise ProtocolError("command claim is not owned by this dispatcher")

    def release_command(self, command_id: str, owner_id: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "DELETE FROM lasp_command_results WHERE command_id=? AND status='running' AND claim_owner=?",
                (command_id, owner_id),
            )

    def append_authorization_audit(self, record: dict[str, Any]) -> None:
        if not isinstance(record, dict):
            raise ProtocolError("authorization audit record must be an object")
        with self._connect() as conn:
            previous_row = conn.execute(
                "SELECT record_hash FROM lasp_authorization_audit ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
            previous_hash = str(previous_row[0] or "") if previous_row else ""
            record = dict(record)
            record["previousHash"] = previous_hash
            record["recordHash"] = audit_record_hash(record, previous_hash)
            conn.execute(
                "INSERT INTO lasp_authorization_audit "
                "(audit_id,occurred_at,tenant_id,principal_id,action,decision,reason,session_id,task_id,command_id,previous_hash,record_hash) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    str(record.get("auditId") or new_id("audit")),
                    str(record.get("occurredAt") or _now()),
                    str(record.get("tenantId") or "global"),
                    str(record.get("principalId") or "anonymous"),
                    str(record.get("action") or "unknown"),
                    str(record.get("decision") or "unknown"),
                    str(record.get("reason") or ""),
                    record.get("sessionId"),
                    record.get("taskId"),
                    record.get("commandId"),
                    record["previousHash"],
                    record["recordHash"],
                ),
            )

    def list_authorization_audit(
        self,
        *,
        tenant_id: str | None = None,
        limit: int = 100,
        cursor: str | None = None,
    ) -> list[dict[str, Any]]:
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
            raise ProtocolError("authorization audit limit must be positive")
        clauses = []
        values: list[Any] = []
        if tenant_id is not None:
            clauses.append("tenant_id=?")
            values.append(tenant_id)
        if cursor:
            try:
                    cursor_time, cursor_id, cursor_sequence = decode_audit_cursor(cursor)
            except ValueError as exc:
                raise ProtocolError(str(exc)) from exc
            if cursor_sequence is not None:
                clauses.append("(occurred_at < ? OR (occurred_at = ? AND rowid < ?))")
                values.extend((cursor_time, cursor_time, cursor_sequence))
            else:
                clauses.append("(occurred_at < ? OR (occurred_at = ? AND audit_id < ?))")
                values.extend((cursor_time, cursor_time, cursor_id))
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT rowid AS audit_sequence, * FROM lasp_authorization_audit"
                + where + " ORDER BY occurred_at DESC, rowid DESC LIMIT ?",
                (*values, limit),
            ).fetchall()
        return [
            {
                "auditId": row["audit_id"],
                "occurredAt": row["occurred_at"],
                "tenantId": row["tenant_id"],
                "principalId": row["principal_id"],
                "action": row["action"],
                "decision": row["decision"],
                "reason": row["reason"],
                "sessionId": row["session_id"],
                "taskId": row["task_id"],
                "commandId": row["command_id"],
                "auditSequence": row["audit_sequence"] if "audit_sequence" in row.keys() else None,
                "previousHash": row["previous_hash"],
                "recordHash": row["record_hash"],
            }
            for row in rows
        ]

    @staticmethod
    def _audit_row_to_dict(row: Any) -> dict[str, Any]:
        return {
            "auditId": row["audit_id"],
            "occurredAt": row["occurred_at"],
            "tenantId": row["tenant_id"],
            "principalId": row["principal_id"],
            "action": row["action"],
            "decision": row["decision"],
            "reason": row["reason"],
            "sessionId": row["session_id"],
            "taskId": row["task_id"],
            "commandId": row["command_id"],
            "auditSequence": row["audit_sequence"] if "audit_sequence" in row.keys() else row["rowid"],
            "previousHash": row["previous_hash"],
            "recordHash": row["record_hash"],
        }

    def verify_authorization_audit_integrity(
        self,
        *,
        archive_path: str | Path | None = None,
    ) -> dict[str, Any]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT rowid AS audit_sequence, * FROM lasp_authorization_audit ORDER BY rowid ASC"
            ).fetchall()
        active_records = [self._audit_row_to_dict(row) for row in rows]
        if not archive_path:
            return verify_audit_chain(active_records)
        path = Path(archive_path)
        try:
            archived_records = load_local_jsonl_archive(path) if path.exists() else []
        except ProtocolError as exc:
            return {
                "ok": False,
                "records": len(active_records),
                "archiveRecords": 0,
                "activeRecords": len(active_records),
                "archivePath": str(path),
                "reason": str(exc),
            }
        if not path.exists() and active_records and active_records[0].get("previousHash"):
            return {
                "ok": False,
                "records": len(active_records),
                "archiveRecords": 0,
                "activeRecords": len(active_records),
                "archivePath": str(path),
                "reason": "archive_missing_for_active_chain_anchor",
            }
        result = verify_audit_chain([*archived_records, *active_records])
        return {
            **result,
            "archivePath": str(path),
            "archiveRecords": len(archived_records),
            "activeRecords": len(active_records),
        }

    def archive_authorization_audit(
        self,
        *,
        retention_days: int,
        archive_path: str | Path,
        archive_sink: AuditArchiveSink | None = None,
    ) -> dict[str, Any]:
        """Append old records durably, then purge SQLite rows after acknowledgement."""
        if not isinstance(retention_days, int) or isinstance(retention_days, bool) or retention_days < 1:
            raise ProtocolError("authorization audit retention_days must be positive")
        path = Path(archive_path) if archive_path else None
        cutoff = (datetime.now(UTC) - timedelta(days=retention_days)).isoformat(timespec="milliseconds")
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT rowid AS audit_sequence, * FROM lasp_authorization_audit WHERE occurred_at < ? ORDER BY rowid ASC",
                (cutoff,),
            ).fetchall()
        records = [self._audit_row_to_dict(row) for row in rows]
        if not records:
            return {"archived": 0, "purged": 0, "path": str(path) if path else ""}
        sink = archive_sink or LocalJsonlAuditArchiveSink(path)
        receipt = sink.append(records)
        if not receipt.accepted or receipt.accepted_count < len(records):
            raise ProtocolError("authorization audit archive did not acknowledge the complete batch")
        with self._connect() as conn:
            conn.executemany(
                "DELETE FROM lasp_authorization_audit WHERE audit_id=?",
                [(record["auditId"],) for record in records],
            )
        return {
            "archived": len(records),
            "purged": len(records),
            "path": str(path) if path else "",
            "archive": receipt.to_dict(),
        }

    def create_session(self, *, session_id: str | None = None, title: str = "",
                       workspace_id: str = "", metadata: dict[str, Any] | None = None) -> SessionRecord:
        session_id = session_id or new_id("session")
        with self._connect() as conn:
            if conn.execute("SELECT 1 FROM sessions WHERE id=?", (session_id,)).fetchone():
                raise ProtocolError("session already exists")
            conn.execute(
                "INSERT INTO sessions(id,title,status,meta_json) VALUES(?,?,?,?)",
                (session_id, title[:120], "active", json.dumps({
                    **(metadata or {}), "workspaceId": workspace_id,
                }, ensure_ascii=False)),
            )
        return self.get_session(session_id)  # type: ignore[return-value]

    def get_session(self, session_id: str) -> SessionRecord | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        if row is None:
            return None
        return self._session_from_row(row)

    def list_sessions(
        self,
        *,
        include_closed: bool = False,
        limit: int = 100,
    ) -> list[SessionRecord]:
        capped = max(1, min(int(limit or 1), 500))
        where = "" if include_closed else "WHERE status != 'closed'"
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM sessions {where} ORDER BY updated_at DESC, id DESC LIMIT ?",
                (capped,),
            ).fetchall()
        return [self._session_from_row(row) for row in rows]

    def rename_session(self, session_id: str, title: str) -> SessionRecord:
        cleaned = str(title or "").strip()[:120]
        if not cleaned:
            raise ProtocolError("session title cannot be empty")
        if self.get_session(session_id) is None:
            raise ProtocolError("session does not exist")
        with self._connect() as conn:
            conn.execute(
                "UPDATE sessions SET title=?, updated_at=datetime('now') WHERE id=?",
                (cleaned, session_id),
            )
        return self.get_session(session_id)  # type: ignore[return-value]

    def close_session(self, session_id: str) -> SessionRecord:
        if self.get_session(session_id) is None:
            raise ProtocolError("session does not exist")
        with self._connect() as conn:
            conn.execute("UPDATE sessions SET status='closed',updated_at=datetime('now') WHERE id=?", (session_id,))
        return self.get_session(session_id)  # type: ignore[return-value]

    def archive_session(self, session_id: str) -> SessionRecord:
        session = self.get_session(session_id)
        if session is None:
            raise ProtocolError("session does not exist")
        if session.status == "closed":
            raise ProtocolError("closed session cannot be archived")
        with self._connect() as conn:
            conn.execute(
                "UPDATE sessions SET status='archived',updated_at=datetime('now') WHERE id=?",
                (session_id,),
            )
        return self.get_session(session_id)  # type: ignore[return-value]

    @staticmethod
    def _session_from_row(row: sqlite3.Row) -> SessionRecord:
        try:
            metadata = json.loads(row["meta_json"] or "{}")
        except (TypeError, ValueError):
            metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}
        workspace_id = str(metadata.pop("workspaceId", "") or "")
        return SessionRecord(
            session_id=row["id"], title=row["title"] or "", workspace_id=workspace_id,
            status=row["status"], metadata=metadata,
            created_at=row["created_at"], updated_at=row["updated_at"],
        )

    def resume_session(self, session_id: str) -> SessionRecord:
        if self.get_session(session_id) is None:
            raise ProtocolError("session does not exist")
        with self._connect() as conn:
            conn.execute(
                "UPDATE sessions SET status='active',updated_at=datetime('now') WHERE id=?",
                (session_id,),
            )
        return self.get_session(session_id)  # type: ignore[return-value]

    def create_task(self, session_id: str, input_payload: dict[str, Any], *, task_id: str | None = None) -> TaskRecord:
        session = self.get_session(session_id)
        if session is None:
            raise ProtocolError("session does not exist")
        task_id = task_id or new_id("task")
        run_id = str(input_payload.get("runId") or "")
        with self._connect() as conn:
            try:
                conn.execute(
                    "INSERT INTO lasp_tasks(task_id,session_id,run_id,input_json,parent_task_id) VALUES(?,?,?,?,?)",
                    (task_id, session_id, run_id, json.dumps(input_payload, ensure_ascii=False),
                     input_payload.get("parentTaskId")),
                )
            except sqlite3.IntegrityError as exc:
                raise ProtocolError("task already exists") from exc
        return self.get_task(task_id)  # type: ignore[return-value]

    def get_task(self, task_id: str) -> TaskRecord | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM lasp_tasks WHERE task_id=?", (task_id,)).fetchone()
        return self._task_from_row(row) if row is not None else None

    def list_tasks(self, session_id: str) -> list[TaskRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM lasp_tasks WHERE session_id=? ORDER BY created_at,task_id",
                (session_id,),
            ).fetchall()
        return [self._task_from_row(row) for row in rows]

    def list_nonterminal_tasks(self) -> list[TaskRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM lasp_tasks WHERE status NOT IN "
                "('completed','failed','cancelled','timeout','expired') "
                "ORDER BY created_at,task_id"
            ).fetchall()
        return [self._task_from_row(row) for row in rows]

    def update_task_status(self, task_id: str, status: str) -> TaskRecord:
        current = self.get_task(task_id)
        if current is None:
            raise ProtocolError("task does not exist")
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            current_status = conn.execute(
                "SELECT status FROM lasp_tasks WHERE task_id=?", (task_id,)
            ).fetchone()
            if current_status is not None and _terminal_status(str(current_status[0] or "")):
                return current
            conn.execute(
                "UPDATE lasp_tasks SET status=?,updated_at=datetime('now') WHERE task_id=?",
                (status, task_id),
            )
        return self.get_task(task_id)  # type: ignore[return-value]

    def assign_task_run(self, task_id: str, run_id: str) -> TaskRecord:
        if not isinstance(run_id, str) or not run_id.strip():
            raise ProtocolError("runId must be a non-empty string")
        if self.get_task(task_id) is None:
            raise ProtocolError("task does not exist")
        with self._connect() as conn:
            conn.execute(
                "UPDATE lasp_tasks SET run_id=?,run_attempt=run_attempt+1,updated_at=datetime('now') WHERE task_id=?",
                (run_id, task_id),
            )
        return self.get_task(task_id)  # type: ignore[return-value]

    def register_run_attempt(
        self, task_id: str, run_id: str, *, status: str = "starting",
        reason: str = "", successor_of: str | None = None,
        graph_version: str = "1", policy_version: str = "",
    ) -> dict[str, Any]:
        task = self.get_task(task_id)
        if task is None:
            raise ProtocolError("task does not exist")
        attempt = max(1, task.run_attempt or 1)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT OR IGNORE INTO lasp_run_attempts(run_id,task_id,session_id,attempt,status,reason,successor_of,graph_version,policy_version) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (run_id, task_id, task.session_id, attempt, status, reason, successor_of,
                 graph_version, policy_version),
            )
        return self.get_run_attempt(run_id)  # type: ignore[return-value]

    def get_run_attempt(self, run_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM lasp_run_attempts WHERE run_id=?", (run_id,)).fetchone()
        return self._run_attempt_from_row(row) if row is not None else None

    def update_run_attempt(self, run_id: str, *, status: str | None = None,
                           side_effect_state: str | None = None,
                           reason: str | None = None) -> dict[str, Any]:
        current = self.get_run_attempt(run_id)
        if current is None:
            raise ProtocolError("run attempt does not exist")
        fields, values = [], []
        for column, value in (("status", status), ("side_effect_state", side_effect_state), ("reason", reason)):
            if value is not None:
                if column == "status" and _terminal_status(str(current.get("status") or "")):
                    continue
                fields.append(f"{column}=?")
                values.append(value)
        if fields:
            values.append(run_id)
            with self._connect() as conn:
                conn.execute(
                    "UPDATE lasp_run_attempts SET " + ",".join(fields) + ",updated_at=datetime('now') WHERE run_id=?",
                    tuple(values),
                )
        return self.get_run_attempt(run_id)  # type: ignore[return-value]

    def claim_run_lease(self, run_id: str, worker_id: str, lease_sec: float = 60.0) -> bool:
        if not run_id or not worker_id or lease_sec <= 0:
            raise ProtocolError("run lease parameters are invalid")
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT worker_id,lease_expires_at FROM lasp_run_attempts WHERE run_id=?",
                (run_id,),
            ).fetchone()
            if row is None:
                raise ProtocolError("run attempt does not exist")
            owner = str(row["worker_id"] or "")
            expires = float(row["lease_expires_at"] or 0.0)
            now = time()
            if owner and owner != worker_id and expires > now:
                return False
            conn.execute(
                "UPDATE lasp_run_attempts SET worker_id=?,lease_expires_at=?,updated_at=datetime('now') WHERE run_id=?",
                (worker_id, now + float(lease_sec), run_id),
            )
            return True

    def renew_run_lease(self, run_id: str, worker_id: str, lease_sec: float = 60.0) -> bool:
        if not run_id or not worker_id or lease_sec <= 0:
            raise ProtocolError("run lease parameters are invalid")
        with self._connect() as conn:
            result = conn.execute(
                "UPDATE lasp_run_attempts SET lease_expires_at=?,updated_at=datetime('now') "
                "WHERE run_id=? AND worker_id=? AND lease_expires_at>?",
                (time() + float(lease_sec), run_id, worker_id, time()),
            )
            return result.rowcount == 1

    def release_run_lease(self, run_id: str, worker_id: str) -> bool:
        with self._connect() as conn:
            result = conn.execute(
                "UPDATE lasp_run_attempts SET worker_id=NULL,lease_expires_at=NULL,updated_at=datetime('now') "
                "WHERE run_id=? AND worker_id=?",
                (run_id, worker_id),
            )
            return result.rowcount == 1

    def task_id_for_run(self, run_id: str) -> str | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT task_id FROM lasp_tasks WHERE run_id=? ORDER BY created_at DESC LIMIT 1",
                (run_id,),
            ).fetchone()
        return str(row[0]) if row is not None else None

    def save_checkpoint(self, run_id: str, payload: dict[str, Any], status: str) -> None:
        if not run_id or not isinstance(payload, dict):
            raise ProtocolError("checkpoint parameters are invalid")
        task_id = self.task_id_for_run(run_id)
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO lasp_checkpoints(run_id,task_id,status,payload_json) VALUES(?,?,?,?) "
                "ON CONFLICT(run_id) DO UPDATE SET task_id=excluded.task_id,status=excluded.status,"
                "payload_json=excluded.payload_json,updated_at=datetime('now')",
                (run_id, task_id, str(status or "running"),
                 json.dumps(payload, ensure_ascii=False)),
            )

    def load_checkpoint(self, run_id: str) -> tuple[dict[str, Any], str]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT payload_json,status FROM lasp_checkpoints WHERE run_id=?",
                (run_id,),
            ).fetchone()
        if row is None:
            raise ValueError("checkpoint does not exist")
        try:
            payload = json.loads(row["payload_json"])
        except (TypeError, ValueError) as exc:
            raise ValueError("checkpoint payload is invalid") from exc
        if not isinstance(payload, dict):
            raise ValueError("checkpoint payload is invalid")
        return payload, str(row["status"] or "running")

    @staticmethod
    def _runtime_record_from_row(row: Any) -> dict[str, Any]:
        try:
            metadata = json.loads(row["metadata_json"] or "{}")
        except (TypeError, ValueError):
            metadata = {}
        try:
            result = json.loads(row["result_json"]) if row["result_json"] else None
        except (TypeError, ValueError):
            result = None
        return {
            "runId": row["run_id"], "kind": row["claim_kind"],
            "key": row["claim_key"], "status": row["status"],
            "claimToken": row["claim_token"], "metadata": metadata,
            "result": result,
        }

    def ensure_runtime_record(
        self, run_id: str, kind: str, key: str, *, status: str = "requested",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO lasp_runtime_claims(run_id,claim_kind,claim_key,status,metadata_json) "
                "VALUES(?,?,?,?,?)",
                (str(run_id), str(kind), str(key), str(status),
                 json.dumps(metadata or {}, ensure_ascii=False)),
            )
            row = conn.execute(
                "SELECT * FROM lasp_runtime_claims WHERE run_id=? AND claim_kind=? AND claim_key=?",
                (str(run_id), str(kind), str(key)),
            ).fetchone()
        return self._runtime_record_from_row(row)

    def claim_runtime_record(
        self, run_id: str, kind: str, key: str, *,
        metadata: dict[str, Any] | None = None, reclaim_failed: bool = False,
    ) -> dict[str, Any]:
        token = new_id("claim")
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM lasp_runtime_claims WHERE run_id=? AND claim_kind=? AND claim_key=?",
                (str(run_id), str(kind), str(key)),
            ).fetchone()
            if row is None:
                conn.execute(
                    "INSERT INTO lasp_runtime_claims(run_id,claim_kind,claim_key,status,claim_token,metadata_json) "
                    "VALUES(?,?,?,?,?,?)",
                    (str(run_id), str(kind), str(key), "claimed", token,
                     json.dumps(metadata or {}, ensure_ascii=False)),
                )
            else:
                status = str(row["status"] or "")
                if status in {"succeeded", "approved", "rejected", "expired"}:
                    return self._runtime_record_from_row(row)
                if status == "failed" and reclaim_failed:
                    conn.execute(
                        "UPDATE lasp_runtime_claims SET status='claimed',claim_token=?,result_json=NULL,"
                        "metadata_json=?,updated_at=datetime('now') WHERE run_id=? AND claim_kind=? AND claim_key=?",
                        (token, json.dumps(metadata or {}, ensure_ascii=False), str(run_id), str(kind), str(key)),
                    )
                elif status == "requested":
                    conn.execute(
                        "UPDATE lasp_runtime_claims SET status='claimed',claim_token=?,metadata_json=?,"
                        "updated_at=datetime('now') WHERE run_id=? AND claim_kind=? AND claim_key=?",
                        (token, json.dumps(metadata or {}, ensure_ascii=False), str(run_id), str(kind), str(key)),
                    )
                else:
                    return {**self._runtime_record_from_row(row), "status": "unknown", "claimToken": None}
            row = conn.execute(
                "SELECT * FROM lasp_runtime_claims WHERE run_id=? AND claim_kind=? AND claim_key=?",
                (str(run_id), str(kind), str(key)),
            ).fetchone()
        return self._runtime_record_from_row(row)

    def complete_runtime_record(
        self, run_id: str, kind: str, key: str, claim_token: str, *,
        status: str, result: dict[str, Any] | None = None,
    ) -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE lasp_runtime_claims SET status=?,result_json=?,updated_at=datetime('now') "
                "WHERE run_id=? AND claim_kind=? AND claim_key=? AND claim_token=? AND status='claimed'",
                (str(status), json.dumps(result or {}, ensure_ascii=False), str(run_id), str(kind), str(key), claim_token),
            )
        return cur.rowcount

    def delete_runtime_record(self, run_id: str, kind: str, key: str, *, status: str = "claimed") -> int:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM lasp_runtime_claims WHERE run_id=? AND claim_kind=? AND claim_key=? AND status=?",
                (str(run_id), str(kind), str(key), str(status)),
            )
        return cur.rowcount

    def upsert_runtime_record(
        self, run_id: str, kind: str, key: str, *, status: str,
        metadata: dict[str, Any] | None = None, result: dict[str, Any] | None = None,
    ) -> int:
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO lasp_runtime_claims(run_id,claim_kind,claim_key,status,metadata_json,result_json) "
                "VALUES(?,?,?,?,?,?) ON CONFLICT(run_id,claim_kind,claim_key) DO UPDATE SET "
                "status=excluded.status,claim_token=NULL,metadata_json=excluded.metadata_json,"
                "result_json=excluded.result_json,updated_at=datetime('now')",
                (str(run_id), str(kind), str(key), str(status),
                 json.dumps(metadata or {}, ensure_ascii=False),
                 json.dumps(result or {}, ensure_ascii=False)),
            )
        return 1

    def save_widget(self, run_id: str, spec: dict[str, Any]) -> str:
        if not run_id or not isinstance(spec, dict):
            raise ProtocolError("widget parameters are invalid")
        with self._connect() as conn:
            return self._save_widget_conn(conn, run_id, spec)

    def patch_widget(
        self, run_id: str, widget_id: str, data_path: str,
        value: Any, state: str | None = None,
    ) -> bool:
        with self._connect() as conn:
            return self._patch_widget_conn(conn, run_id, widget_id, data_path, value, state)

    def _save_widget_conn(self, conn: sqlite3.Connection, run_id: str, spec: dict[str, Any]) -> str:
        widget_id = str(spec.get("id") or new_id("widget"))
        widget_id = widget_id.removeprefix(f"{run_id}:")
        stored = dict(spec)
        stored["id"] = widget_id
        conn.execute(
            "INSERT INTO lasp_widgets(run_id,widget_id,spec_json,state) VALUES(?,?,?,?) "
            "ON CONFLICT(run_id,widget_id) DO UPDATE SET spec_json=excluded.spec_json,"
            "state=excluded.state,updated_at=datetime('now')",
            (str(run_id), widget_id, json.dumps(stored, ensure_ascii=False),
             str(stored.get("state") or "ready")),
        )
        return f"{run_id}:{widget_id}"

    def _patch_widget_conn(
        self, conn: sqlite3.Connection, run_id: str, widget_id: str,
        data_path: str, value: Any, state: str | None = None,
    ) -> bool:
        short_id = str(widget_id).removeprefix(f"{run_id}:")
        row = conn.execute(
            "SELECT spec_json,state FROM lasp_widgets WHERE run_id=? AND widget_id=?",
            (str(run_id), short_id),
        ).fetchone()
        if row is None:
            return False
        try:
            spec = json.loads(row["spec_json"] or "{}")
        except (TypeError, ValueError):
            spec = {}
        if not isinstance(spec, dict):
            spec = {}
        payload = spec.setdefault("data", {})
        if not isinstance(payload, dict):
            payload = {}
            spec["data"] = payload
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
            spec["state"] = state
        conn.execute(
            "UPDATE lasp_widgets SET spec_json=?,state=?,updated_at=datetime('now') "
            "WHERE run_id=? AND widget_id=?",
            (json.dumps(spec, ensure_ascii=False), str(spec.get("state") or row["state"]),
             str(run_id), short_id),
        )
        return True

    def list_widgets(self, run_id: str) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT spec_json FROM lasp_widgets WHERE run_id=? ORDER BY created_at,widget_id",
                (str(run_id),),
            ).fetchall()
        widgets = []
        for row in rows:
            try:
                spec = json.loads(row["spec_json"] or "{}")
            except (TypeError, ValueError):
                continue
            if isinstance(spec, dict):
                widgets.append(spec)
        return widgets

    def enqueue_run_input(
        self, run_id: str, input_id: str, kind: str, payload: dict[str, Any],
    ) -> None:
        if kind not in {"user_steering", "user_message", "widget_feedback"}:
            raise ValueError("无效的运行输入类型")
        if not isinstance(input_id, str) or not 1 <= len(input_id) <= 128:
            raise ValueError("运行输入 inputId 必须为 1–128 个字符")
        if not isinstance(payload, dict):
            raise ValueError("运行输入必须是对象")
        with self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO lasp_run_inputs(run_id,input_id,kind,payload_json) "
                "VALUES(?,?,?,?)",
                (str(run_id), input_id, kind, json.dumps(payload, ensure_ascii=False)),
            )

    def consume_run_inputs(self, run_id: str) -> list[dict[str, Any]]:
        claim_token = new_id("input-claim")
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT input_id,kind,payload_json FROM lasp_run_inputs "
                "WHERE run_id=? AND (status='pending' OR "
                "(status='claimed' AND claimed_at <= datetime('now','-120 seconds'))) "
                "ORDER BY created_at,input_id",
                (str(run_id),),
            ).fetchall()
            if rows:
                conn.executemany(
                    "UPDATE lasp_run_inputs SET status='claimed',claim_token=?,claimed_at=datetime('now') "
                    "WHERE run_id=? AND input_id=? AND "
                    "(status='pending' OR (status='claimed' AND claimed_at <= datetime('now','-120 seconds')))" ,
                    [(claim_token, str(run_id), row["input_id"]) for row in rows],
                )
        result = []
        for row in rows:
            try:
                payload = json.loads(row["payload_json"] or "{}")
            except (TypeError, ValueError):
                payload = {}
            result.append({
                "inputId": row["input_id"], "kind": row["kind"],
                "claimToken": claim_token, "payload": payload,
            })
        return result

    def finalize_run_inputs(
        self, run_id: str, claim_token: str, input_ids: list[str], status: str = "applied",
    ) -> int:
        if status not in {"applied", "failed"}:
            raise ValueError("无效的运行输入最终状态")
        ids = [item for item in input_ids if isinstance(item, str)]
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        with self._connect() as conn:
            result = conn.execute(
                "UPDATE lasp_run_inputs SET status=?,applied_at=datetime('now') "
                "WHERE run_id=? AND claim_token=? AND input_id IN (" + placeholders + ") "
                "AND status='claimed'",
                [status, str(run_id), claim_token, *ids],
            )
        return result.rowcount

    def append_event(self, task_id: str, event_type: str, payload: dict[str, Any] | None = None,
                     *, correlation_id: str | None = None, causation_id: str | None = None,
                     source_sequence: int | None = None) -> Envelope:
        task = self.get_task(task_id)
        if task is None:
            raise ProtocolError("task does not exist")
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if source_sequence is not None:
                existing = conn.execute(
                    "SELECT * FROM lasp_events WHERE task_id=? AND source_sequence=?",
                    (task_id, source_sequence),
                ).fetchone()
                if existing is not None:
                    return self._event_from_row(existing)
            row = conn.execute(
                "SELECT COALESCE(MAX(sequence),0)+1 FROM lasp_events WHERE task_id=?",
                (task_id,),
            ).fetchone()
            sequence = int(row[0])
            event = Envelope.event(
                event_type, payload, session_id=task.session_id, task_id=task_id,
                sequence=sequence, correlation_id=correlation_id or task_id,
                causation_id=causation_id,
            )
            conn.execute(
                "INSERT INTO lasp_events(task_id,sequence,message_id,event_type,payload_json,session_id,correlation_id,causation_id,source_sequence) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (task_id, sequence, event.message_id, event_type,
                 json.dumps(event.payload, ensure_ascii=False), task.session_id,
                 event.correlation_id, event.causation_id, source_sequence),
            )
            conn.execute(
                "INSERT INTO lasp_event_outbox(outbox_id,task_id,sequence,message_id,event_json) "
                "VALUES(?,?,?,?,?)",
                (event.message_id, task_id, sequence, event.message_id,
                 json.dumps(event.to_dict(), ensure_ascii=False)),
            )
            conn.execute(
                "UPDATE lasp_tasks SET event_cursor=?,updated_at=datetime('now') WHERE task_id=?",
                (sequence, task_id),
            )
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
        """Append an event and widget projection in the same SQLite transaction."""
        task = self.get_task(task_id)
        if task is None:
            raise ProtocolError("task does not exist")
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if source_sequence is not None:
                existing = conn.execute(
                    "SELECT * FROM lasp_events WHERE task_id=? AND source_sequence=?",
                    (task_id, source_sequence),
                ).fetchone()
                if existing is not None:
                    return self._event_from_row(existing)
            row = conn.execute(
                "SELECT COALESCE(MAX(sequence),0)+1 FROM lasp_events WHERE task_id=?",
                (task_id,),
            ).fetchone()
            sequence = int(row[0])
            event = Envelope.event(
                event_type, payload, session_id=task.session_id, task_id=task_id,
                sequence=sequence, correlation_id=correlation_id or task_id,
                causation_id=causation_id,
            )
            conn.execute(
                "INSERT INTO lasp_events(task_id,sequence,message_id,event_type,payload_json,session_id,correlation_id,causation_id,source_sequence) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (task_id, sequence, event.message_id, event_type,
                 json.dumps(event.payload, ensure_ascii=False), task.session_id,
                 event.correlation_id, event.causation_id, source_sequence),
            )
            conn.execute(
                "INSERT INTO lasp_event_outbox(outbox_id,task_id,sequence,message_id,event_json) "
                "VALUES(?,?,?,?,?)",
                (event.message_id, task_id, sequence, event.message_id,
                 json.dumps(event.to_dict(), ensure_ascii=False)),
            )
            conn.execute(
                "UPDATE lasp_tasks SET event_cursor=?,updated_at=datetime('now') WHERE task_id=?",
                (sequence, task_id),
            )
            event_payload = event.payload if isinstance(event.payload, dict) else {}
            run_id = str(event_payload.get("runId") or task.run_id or "")
            if event_type == "widget.emit" and isinstance(event_payload.get("widget"), dict):
                self._save_widget_conn(conn, run_id, event_payload["widget"])
            elif event_type == "widget.patch":
                self._patch_widget_conn(
                    conn,
                    run_id,
                    str(event_payload.get("id") or ""),
                    str(event_payload.get("dataPath") or ""),
                    event_payload.get("value"),
                    event_payload.get("state"),
                )
        return event

    def ensure_event_outbox(self, event: Envelope) -> None:
        """Backfill the outbox row for an event created before the bridge."""
        if not event.task_id or event.sequence is None:
            return
        with self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO lasp_event_outbox(outbox_id,task_id,sequence,message_id,event_json) "
                "VALUES(?,?,?,?,?)",
                (event.message_id, event.task_id, int(event.sequence), event.message_id,
                 json.dumps(event.to_dict(), ensure_ascii=False)),
            )

    def pending_event_outbox(self, limit: int = 100) -> list[dict[str, Any]]:
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
            raise ProtocolError("outbox limit must be positive")
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM lasp_event_outbox WHERE status='pending' "
                "ORDER BY created_at,outbox_id LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {
                "outboxId": row["outbox_id"], "taskId": row["task_id"],
                "messageId": row["message_id"], "status": row["status"],
                "attempts": int(row["attempts"] or 0),
                "event": json.loads(row["event_json"]),
            }
            for row in rows
        ]

    def mark_event_outbox_delivered(self, message_id: str) -> bool:
        with self._connect() as conn:
            result = conn.execute(
                "UPDATE lasp_event_outbox SET status='delivered',delivered_at=datetime('now') "
                "WHERE message_id=?",
                (message_id,),
            )
        return result.rowcount == 1

    def mark_event_outbox_failed(self, message_id: str, reason: str = "") -> bool:
        with self._connect() as conn:
            result = conn.execute(
                "UPDATE lasp_event_outbox SET attempts=attempts+1,last_error=? WHERE message_id=?",
                (str(reason or "")[:500], message_id),
            )
        return result.rowcount == 1

    def replay_events(self, task_id: str, after_sequence: int = 0) -> list[Envelope]:
        if not isinstance(after_sequence, int) or isinstance(after_sequence, bool) or after_sequence < 0:
            raise ProtocolError("afterSequence must be a non-negative integer")
        if self.get_task(task_id) is None:
            raise ProtocolError("task does not exist")
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM lasp_events WHERE task_id=? AND sequence>? ORDER BY sequence",
                (task_id, after_sequence),
            ).fetchall()
        return [self._event_from_row(row) for row in rows]

    def event_bounds(self, task_id: str) -> tuple[int | None, int | None]:
        """Return the retained event sequence range for a task."""

        if self.get_task(task_id) is None:
            raise ProtocolError("task does not exist")
        with self._connect() as conn:
            row = conn.execute(
                "SELECT MIN(sequence) AS first_sequence, MAX(sequence) AS last_sequence "
                "FROM lasp_events WHERE task_id=?",
                (task_id,),
            ).fetchone()
        if row is None or row["first_sequence"] is None:
            return None, None
        return int(row["first_sequence"]), int(row["last_sequence"])

    def save_pending_request(self, request: PendingRequest) -> None:
        if self.get_task(request.task_id) is None:
            raise ProtocolError("task does not exist")
        with self._connect() as conn:
            try:
                conn.execute(
                    "INSERT INTO lasp_pending_requests(request_id,request_type,session_id,task_id,payload_json,expires_at) VALUES(?,?,?,?,?,?)",
                    (request.request_id, request.request_type, request.session_id, request.task_id,
                     json.dumps(request.payload, ensure_ascii=False), request.expires_at),
                )
                conn.execute(
                    "UPDATE lasp_tasks SET pending_request_id=?,status='awaiting_approval',updated_at=datetime('now') WHERE task_id=?",
                    (request.request_id, request.task_id),
                )
            except sqlite3.IntegrityError as exc:
                raise ProtocolError("server request already exists") from exc

    def get_pending_request(self, request_id: str) -> PendingRequest | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM lasp_pending_requests WHERE request_id=?", (request_id,)
            ).fetchone()
        return self._pending_from_row(row) if row is not None else None

    def list_pending_requests(
        self,
        *,
        session_id: str | None = None,
        task_id: str | None = None,
    ) -> list[PendingRequest]:
        clauses = ["status='pending'"]
        values: list[str] = []
        if session_id is not None:
            clauses.append("session_id=?")
            values.append(session_id)
        if task_id is not None:
            clauses.append("task_id=?")
            values.append(task_id)
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM lasp_pending_requests WHERE " + " AND ".join(clauses)
                + " ORDER BY created_at,request_id",
                tuple(values),
            ).fetchall()
        return [self._pending_from_row(row) for row in rows]

    def resolve_pending_request(self, request_id: str, response: dict[str, Any]) -> PendingRequest:
        request = self.get_pending_request(request_id)
        if request is None:
            raise ProtocolError("server request does not exist")
        if request.status != "pending":
            return request
        with self._connect() as conn:
            conn.execute(
                "UPDATE lasp_pending_requests SET status='resolved',response_json=? WHERE request_id=?",
                (json.dumps(response, ensure_ascii=False), request_id),
            )
            conn.execute(
                "UPDATE lasp_tasks SET pending_request_id=NULL,status='accepted',updated_at=datetime('now') WHERE task_id=?",
                (request.task_id,),
            )
        return self.get_pending_request(request_id)  # type: ignore[return-value]

    def begin_pending_request_resolution(
        self, request_id: str, response: dict[str, Any]
    ) -> PendingRequest:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM lasp_pending_requests WHERE request_id=?", (request_id,)
            ).fetchone()
            if row is None:
                raise ProtocolError("server request does not exist")
            status = str(row["status"] or "")
            if status in {"resolved", "resuming"}:
                return self._pending_from_row(row)
            if status != "pending":
                raise ProtocolError("server request is not actionable")
            conn.execute(
                "UPDATE lasp_pending_requests SET status='resuming',response_json=? WHERE request_id=?",
                (json.dumps(response, ensure_ascii=False), request_id),
            )
            conn.execute(
                "UPDATE lasp_tasks SET status=CASE WHEN status='awaiting_approval' THEN 'resuming' ELSE status END,updated_at=datetime('now') "
                "WHERE task_id=?",
                (row["task_id"],),
            )
        return self.get_pending_request(request_id)  # type: ignore[return-value]

    def complete_pending_request(self, request_id: str) -> PendingRequest:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM lasp_pending_requests WHERE request_id=?", (request_id,)
            ).fetchone()
            if row is None:
                raise ProtocolError("server request does not exist")
            if row["status"] == "resolved":
                return self._pending_from_row(row)
            if row["status"] != "resuming":
                raise ProtocolError("server request is not resuming")
            conn.execute(
                "UPDATE lasp_pending_requests SET status='resolved' WHERE request_id=?",
                (request_id,),
            )
            conn.execute(
                "UPDATE lasp_tasks SET pending_request_id=NULL,"
                "status=CASE WHEN status IN ('resuming','awaiting_approval') THEN 'accepted' ELSE status END,"
                "updated_at=datetime('now') WHERE task_id=?",
                (row["task_id"],),
            )
        return self.get_pending_request(request_id)  # type: ignore[return-value]

    def fail_pending_request_resume(self, request_id: str, reason: str) -> PendingRequest:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM lasp_pending_requests WHERE request_id=?", (request_id,)
            ).fetchone()
            if row is None:
                raise ProtocolError("server request does not exist")
            if row["status"] == "resolved":
                return self._pending_from_row(row)
            response = json.loads(row["response_json"] or "{}")
            if not isinstance(response, dict):
                response = {}
            response["resumeError"] = str(reason)[:500]
            conn.execute(
                "UPDATE lasp_pending_requests SET status='pending',response_json=? WHERE request_id=?",
                (json.dumps(response, ensure_ascii=False), request_id),
            )
            conn.execute(
                "UPDATE lasp_tasks SET status=CASE WHEN status NOT IN ('completed','failed','cancelled','timeout','expired') THEN 'awaiting_approval' ELSE status END,"
                "updated_at=datetime('now') WHERE task_id=?",
                (row["task_id"],),
            )
        return self.get_pending_request(request_id)  # type: ignore[return-value]

    @staticmethod
    def _task_from_row(row: sqlite3.Row) -> TaskRecord:
        try:
            payload = json.loads(row["input_json"])
        except (TypeError, ValueError):
            payload = {}
        return TaskRecord(
            task_id=row["task_id"], session_id=row["session_id"], input_payload=payload,
            status=row["status"], run_id=row["run_id"] or "",
            run_attempt=int(row["run_attempt"] or 0) if "run_attempt" in row.keys() else 0,
            parent_task_id=row["parent_task_id"] if "parent_task_id" in row.keys() else None,
            event_cursor=int(row["event_cursor"] or 0),
            pending_request_id=row["pending_request_id"],
            created_at=row["created_at"], updated_at=row["updated_at"],
        )

    @staticmethod
    def _event_from_row(row: sqlite3.Row) -> Envelope:
        return Envelope(
            message_type="event", message_id=row["message_id"],
            event_type=row["event_type"], session_id=row["session_id"],
            task_id=row["task_id"], sequence=int(row["sequence"]),
            correlation_id=row["correlation_id"], causation_id=row["causation_id"],
            payload=json.loads(row["payload_json"]),
        )

    @staticmethod
    def _pending_from_row(row: sqlite3.Row) -> PendingRequest:
        response = json.loads(row["response_json"]) if row["response_json"] else None
        return PendingRequest(
            request_id=row["request_id"], request_type=row["request_type"],
            session_id=row["session_id"], task_id=row["task_id"],
            payload=json.loads(row["payload_json"]), status=row["status"],
            response=response, created_at=row["created_at"], expires_at=row["expires_at"],
        )

    @staticmethod
    def _run_attempt_from_row(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "runId": row["run_id"], "taskId": row["task_id"], "sessionId": row["session_id"],
            "attempt": int(row["attempt"]), "status": row["status"], "reason": row["reason"],
            "successorOf": row["successor_of"], "graphVersion": row["graph_version"],
            "policyVersion": row["policy_version"], "sideEffectState": row["side_effect_state"],
            "workerId": row["worker_id"] if "worker_id" in row.keys() else None,
            "leaseExpiresAt": (
                float(row["lease_expires_at"])
                if "lease_expires_at" in row.keys() and row["lease_expires_at"] is not None
                else None
            ),
            "createdAt": row["created_at"], "updatedAt": row["updated_at"],
        }


__all__ = ["SqliteProtocolStore"]
