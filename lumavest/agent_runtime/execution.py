"""可插拔的节点执行环境端口。

NodeExecutor 只负责生命周期策略；真正的执行载体由环境实现决定。当前支持
本地线程和隔离进程，未来可替换为 sandbox、容器或 remote worker，而不改变
workflow/runtime 契约。
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import asdict, dataclass, is_dataclass
import multiprocessing
import json
import sqlite3
import threading
import uuid
import time
import traceback
from typing import Any, Callable, Mapping, Protocol, TypeVar
from urllib.request import Request, urlopen
import json as _json

from .protocol import AgentEvent, NodeResult, RunState

T = TypeVar("T")


def _durable_value(value: object) -> object:
    """Convert task results to values that can cross the checkpoint boundary."""
    if is_dataclass(value):
        return _durable_value(asdict(value))
    if isinstance(value, dict):
        return {str(key): _durable_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_durable_value(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _restore_task_result(value: object) -> object:
    """Restore a serialized NodeResult returned by a remote worker."""
    if not isinstance(value, dict) or "state_patch" not in value:
        return value
    events = [
        AgentEvent(str(item.get("event") or ""), dict(item.get("payload") or {}))
        for item in value.get("events") or [] if isinstance(item, dict)
    ]
    return NodeResult(
        state_patch=dict(value.get("state_patch") or {}), events=events,
        next_node=value.get("next_node"), status=str(value.get("status") or "completed"),
    )


@dataclass
class ExecutionTask:
    task_id: str
    environment_id: str
    status: str = "pending"
    result: object = None
    error: str | None = None
    timeout_at: float | None = None
    attempt: int = 1
    revision: int = 0
    lease_id: str | None = None
    worker_id: str | None = None
    heartbeat_at: float | None = None
    lease_expires_at: float | None = None
    run_id: str | None = None
    task_spec: dict[str, object] | None = None

    def to_dict(self) -> dict[str, object]:
        payload = _durable_value(asdict(self))
        payload["event_id"] = f"{self.task_id}:{self.revision}:{self.status}"
        return payload  # type: ignore[return-value]


def normalize_worker_task_spec(spec: dict[str, object] | None) -> dict[str, object] | None:
    """Validate the durable, non-executable contract sent to remote workers."""
    if spec is None:
        return None
    operation = str(spec.get("operation") or "").strip()
    if operation != "workflow.node":
        raise ValueError("unsupported worker task operation")
    workflow = str(spec.get("workflow") or "").strip()
    node = str(spec.get("node") or "").strip()
    run_id = str(spec.get("runId") or spec.get("run_id") or "").strip()
    graph_version = str(spec.get("graphVersion") or spec.get("graph_version") or "").strip()
    if not all((workflow, node, run_id, graph_version)):
        raise ValueError("worker task spec requires workflow, node, runId and graphVersion")
    return {
        "version": str(spec.get("version") or "1"), "operation": operation,
        "workflow": workflow, "node": node, "runId": run_id,
        "graphVersion": graph_version,
    }


def execution_task_from_dict(payload: dict[str, object]) -> ExecutionTask:
    """Decode the stable task envelope returned by local or HTTP workers."""
    return ExecutionTask(
        task_id=str(payload.get("task_id") or payload.get("taskId") or ""),
        environment_id=str(payload.get("environment_id") or payload.get("environmentId") or ""),
        status=str(payload.get("status") or "pending"),
        result=payload.get("result"), error=payload.get("error"),
        timeout_at=payload.get("timeout_at") or payload.get("timeoutAt"),
        attempt=int(payload.get("attempt") or 1), revision=int(payload.get("revision") or 0),
        lease_id=payload.get("lease_id") or payload.get("leaseId"),
        worker_id=payload.get("worker_id") or payload.get("workerId"),
        heartbeat_at=payload.get("heartbeat_at") or payload.get("heartbeatAt"),
        lease_expires_at=payload.get("lease_expires_at") or payload.get("leaseExpiresAt"),
        run_id=payload.get("run_id") or payload.get("runId"),
        task_spec=normalize_worker_task_spec(payload.get("task_spec") or payload.get("taskSpec")),
    )


class AsyncExecutionEnvironment(Protocol):
    id: str
    version: str

    def submit(self, handler: Callable[[RunState], T], state: RunState,
               timeout_sec: float, task_spec: dict[str, object] | None = None) -> ExecutionTask: ...
    def poll(self, task_id: str) -> ExecutionTask: ...
    def cancel(self, task_id: str) -> ExecutionTask: ...
    def heartbeat(self, task_id: str, worker_id: str, lease_sec: float) -> ExecutionTask: ...


def recover_execution_task(environment: AsyncExecutionEnvironment,
                           checkpoint: dict[str, object]) -> ExecutionTask:
    """Poll an existing task handle; never submit a duplicate task on resume."""
    task_id = str(checkpoint.get("task_id") or checkpoint.get("taskId") or "")
    if not task_id:
        raise ValueError("execution checkpoint is missing task_id")
    expected_environment = str(checkpoint.get("environment_id") or
                               checkpoint.get("environmentId") or "")
    if expected_environment and expected_environment != environment.id:
        raise ValueError(
            f"execution task environment mismatch: {expected_environment} != {environment.id}"
        )
    try:
        return environment.poll(task_id)
    except KeyError as exc:
        return ExecutionTask(task_id, environment.id, "lost", error=str(exc))


def cancel_execution_task(environment: AsyncExecutionEnvironment,
                          checkpoint: dict[str, object]) -> ExecutionTask:
    """Cancel an existing task idempotently and return its resulting state."""
    task = recover_execution_task(environment, checkpoint)
    if task.status not in {"completed", "failed", "cancelled", "timed_out", "lost"}:
        environment.cancel(task.task_id)
        task = environment.poll(task.task_id)
    return task


class AsyncTaskCoordinator:
    """Synchronize async task handles with runtime events and checkpoints."""

    def __init__(self, environment: AsyncExecutionEnvironment, *,
                 save_checkpoint: Callable[[dict[str, object]], None] | None = None,
                 emit_event: Callable[[str, dict[str, object]], None] | None = None) -> None:
        self.environment = environment
        self.save_checkpoint = save_checkpoint
        self.emit_event = emit_event
        self._last_status: dict[str, str] = {}
        self.worker_id = f"worker-{uuid.uuid4().hex}"

    def _record(self, task: ExecutionTask, event: str) -> ExecutionTask:
        payload = task.to_dict()
        self._last_status[task.task_id] = task.status
        if self.save_checkpoint:
            self.save_checkpoint(payload)
        if self.emit_event:
            self.emit_event(event, payload)
        return task

    def submit(self, handler: Callable[[RunState], T], state: RunState,
               timeout_sec: float, task_spec: dict[str, object] | None = None) -> ExecutionTask:
        task = self.environment.submit(handler, state, timeout_sec, task_spec)
        claim = getattr(self.environment, "claim", None)
        if claim is not None and getattr(self.environment, "claim_on_submit", True):
            task = claim(task.task_id, self.worker_id)
            task.worker_id = self.worker_id
            task.lease_id = task.lease_id or uuid.uuid4().hex
            task.heartbeat_at = time.time()
        elif claim is None:
            task.worker_id = self.worker_id
            task.lease_id = task.lease_id or uuid.uuid4().hex
            task.heartbeat_at = time.time()
        return self._record(task, "execution.submitted")

    def poll(self, checkpoint: dict[str, object]) -> ExecutionTask:
        task = recover_execution_task(self.environment, checkpoint)
        event = {
            "completed": "execution.completed", "failed": "execution.failed",
            "cancelled": "execution.cancelled", "timed_out": "execution.timed_out",
            "lost": "execution.lost",
        }.get(task.status)
        event_id = str(task.to_dict().get("event_id") or "")
        if event and self._last_status.get(task.task_id) != task.status \
                and event_id != str(checkpoint.get("event_id") or ""):
            return self._record(task, event)
        return task

    def heartbeat(self, checkpoint: dict[str, object], *, lease_sec: float = 30) -> ExecutionTask:
        """Renew a task lease without emitting a terminal transition."""
        task_id = str(checkpoint.get("task_id") or checkpoint.get("taskId") or "")
        heartbeat = getattr(self.environment, "heartbeat", None)
        if not task_id or heartbeat is None:
            raise RuntimeError("async environment does not support leases")
        return heartbeat(task_id, self.worker_id, lease_sec)

    def cancel(self, checkpoint: dict[str, object]) -> ExecutionTask:
        task = cancel_execution_task(self.environment, checkpoint)
        event = {
            "cancelled": "execution.cancelled", "timed_out": "execution.timed_out",
            "lost": "execution.lost", "completed": "execution.completed",
        }.get(task.status, "execution.failed")
        return self._record(task, event)

    def reconcile_expired_leases(self) -> list[ExecutionTask]:
        """Fence expired durable leases and emit one event per lost task.

        A supervisor may call this before scanning checkpoints.  The operation
        is intentionally optional because local/in-memory environments do not
        necessarily expose a durable reaper; recovery of an individual
        checkpoint still goes through :meth:`poll`.
        """
        reaper = getattr(self.environment, "reap_expired_leases", None)
        if not callable(reaper):
            return []
        lost_tasks = list(reaper())
        for task in lost_tasks:
            self._record(task, "execution.lost")
        return lost_tasks


class SqliteAsyncExecutionEnvironment:
    """SQLite-backed task state with safe process-restart semantics."""

    id = "sqlite-async"
    version = "v1"
    claim_on_submit = True

    def __init__(self, db_path: str | None = None, *, max_workers: int = 4,
                 lease_sec: float = 30) -> None:
        self.db_path = db_path
        self.lease_sec = max(0.01, lease_sec)
        self._tasks: dict[str, tuple[ExecutionTask, object]] = {}
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="agent-async")
        self._ensure_schema()

    def _with_connection(self):
        if self.db_path:
            return sqlite3.connect(self.db_path, timeout=15)
        from lumavest.db import store
        return store.connect()

    def _ensure_schema(self) -> None:
        with self._with_connection() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS agent_execution_tasks (
                task_id TEXT PRIMARY KEY, environment_id TEXT NOT NULL,
                status TEXT NOT NULL, result_json TEXT, error TEXT,
                    timeout_at REAL, attempt INTEGER NOT NULL DEFAULT 1,
                    revision INTEGER NOT NULL DEFAULT 1, lease_id TEXT,
                    worker_id TEXT, heartbeat_at REAL, lease_expires_at REAL,
                run_id TEXT, task_spec_json TEXT,
                    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
                )
            """)
            columns = {str(row[1]) for row in conn.execute(
                "PRAGMA table_info(agent_execution_tasks)"
            ).fetchall()}
            if "run_id" not in columns:
                conn.execute("ALTER TABLE agent_execution_tasks ADD COLUMN run_id TEXT")
            if "task_spec_json" not in columns:
                conn.execute("ALTER TABLE agent_execution_tasks ADD COLUMN task_spec_json TEXT")

    @staticmethod
    def _from_row(row: sqlite3.Row) -> ExecutionTask:
        return ExecutionTask(
            task_id=str(row["task_id"]), environment_id=str(row["environment_id"]),
            status=str(row["status"]),
            result=_restore_task_result(json.loads(row["result_json"])) if row["result_json"] else None,
            error=row["error"], timeout_at=row["timeout_at"],
            attempt=int(row["attempt"] or 1), revision=int(row["revision"] or 1),
            lease_id=row["lease_id"], worker_id=row["worker_id"],
            heartbeat_at=row["heartbeat_at"], lease_expires_at=row["lease_expires_at"],
            run_id=row["run_id"] if "run_id" in row.keys() else None,
            task_spec=(normalize_worker_task_spec(json.loads(row["task_spec_json"]))
                       if "task_spec_json" in row.keys() and row["task_spec_json"] else None),
        )

    def _read_task(self, task_id: str) -> ExecutionTask:
        with self._with_connection() as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM agent_execution_tasks WHERE task_id=?", (task_id,)
            ).fetchone()
        if row is None:
            raise KeyError(f"unknown execution task: {task_id}")
        return self._from_row(row)

    def _replace_local_task(self, task: ExecutionTask) -> None:
        """Refresh a local handle after another worker fenced its lease."""
        with self._lock:
            item = self._tasks.get(task.task_id)
            if item is None:
                return
            local_task, _future = item
            if (local_task.lease_id, local_task.worker_id) != (task.lease_id, task.worker_id):
                # Never copy a successor lease onto the old Future.  The old
                # handler may still finish after takeover and must remain
                # fenced from committing its result.
                return
            local_task.status = task.status
            local_task.result = task.result
            local_task.error = task.error
            local_task.timeout_at = task.timeout_at
            local_task.attempt = task.attempt
            local_task.revision = task.revision
            local_task.lease_id = task.lease_id
            local_task.worker_id = task.worker_id
            local_task.heartbeat_at = task.heartbeat_at
            local_task.lease_expires_at = task.lease_expires_at
            local_task.run_id = task.run_id
            local_task.task_spec = task.task_spec

    def _save(self, task: ExecutionTask) -> bool:
        """Persist only when this handle still owns the durable lease.

        The local ThreadPool future may finish after a different worker has
        taken over the task.  A plain upsert would let that stale future
        overwrite the successor's state.  Lease and worker identity therefore
        fence every local write, not only terminal worker API writes.
        """
        result = _durable_value(task.result)
        with self._with_connection() as conn:
            updated = conn.execute("""
                INSERT INTO agent_execution_tasks
                (task_id, environment_id, status, result_json, error, timeout_at,
                 attempt, revision, lease_id, worker_id, heartbeat_at, lease_expires_at,
                 run_id, task_spec_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                  status=excluded.status, result_json=excluded.result_json,
                  error=excluded.error, timeout_at=excluded.timeout_at,
                  attempt=excluded.attempt, revision=excluded.revision,
                  lease_id=excluded.lease_id, worker_id=excluded.worker_id,
                  heartbeat_at=excluded.heartbeat_at,
                  lease_expires_at=excluded.lease_expires_at,
                  run_id=excluded.run_id, task_spec_json=excluded.task_spec_json,
                  updated_at=datetime('now')
                WHERE (agent_execution_tasks.lease_id = excluded.lease_id
                       AND agent_execution_tasks.worker_id = excluded.worker_id)
                   OR (agent_execution_tasks.lease_id IS NULL
                       AND excluded.lease_id IS NULL
                       AND agent_execution_tasks.worker_id IS NULL
                       AND excluded.worker_id IS NULL
                       AND agent_execution_tasks.status = 'pending')
            """, (task.task_id, task.environment_id, task.status,
                   json.dumps(result, ensure_ascii=False) if result is not None else None,
                   task.error, task.timeout_at, task.attempt, task.revision,
                   task.lease_id, task.worker_id, task.heartbeat_at,
                   task.lease_expires_at, task.run_id,
                   json.dumps(task.task_spec, ensure_ascii=False) if task.task_spec else None))
        return bool(updated.rowcount)

    def submit(self, handler: Callable[[RunState], T], state: RunState,
               timeout_sec: float, task_spec: dict[str, object] | None = None) -> ExecutionTask:
        task = ExecutionTask(uuid.uuid4().hex, self.id, "running",
                             timeout_at=time.time() + max(0.01, timeout_sec),
                             revision=1, lease_id=uuid.uuid4().hex,
                             worker_id="unclaimed", heartbeat_at=time.time(),
                             lease_expires_at=time.time() + self.lease_sec,
                             run_id=str(state.values.get("run_id") or "") or None,
                             task_spec=normalize_worker_task_spec(task_spec))
        future = self._pool.submit(handler, state)
        with self._lock:
            self._tasks[task.task_id] = (task, future)
        self._save(task)
        return task

    def claim(self, task_id: str, worker_id: str, lease_sec: float = 30) -> ExecutionTask:
        now = time.time()
        lease_id = uuid.uuid4().hex
        with self._with_connection() as conn:
            conn.row_factory = sqlite3.Row
            updated = conn.execute("""
                UPDATE agent_execution_tasks
                   SET status='running', worker_id=?, lease_id=?, heartbeat_at=?, lease_expires_at=?,
                       revision=revision+1,
                       updated_at=datetime('now')
                 WHERE task_id=? AND status IN ('pending', 'running')
                   AND (worker_id IS NULL OR worker_id='unclaimed'
                        OR worker_id=? OR COALESCE(lease_expires_at, 0) <= ?)
            """, (worker_id, lease_id, now, now + max(0.01, lease_sec),
                   task_id, worker_id, now))
            row = conn.execute("SELECT * FROM agent_execution_tasks WHERE task_id=?", (task_id,)).fetchone()
        if row is None:
            raise KeyError(f"unknown execution task: {task_id}")
        if not updated.rowcount and row["worker_id"] != worker_id:
            raise RuntimeError("execution task lease is owned by another worker")
        task = self._from_row(row)
        return task

    def claim_next(self, worker_id: str, lease_sec: float = 30,
                   *, environment_id: str | None = None) -> ExecutionTask | None:
        """Atomically lease the oldest queued task for a remote worker."""
        now = time.time()
        lease_id = uuid.uuid4().hex
        clauses = ["status='pending'", "(timeout_at IS NULL OR timeout_at > ?)"]
        values: list[object] = [time.time()]
        if environment_id:
            clauses.append("environment_id=?")
            values.append(environment_id)
        where = " AND ".join(clauses)
        with self._with_connection() as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                f"SELECT task_id FROM agent_execution_tasks WHERE {where} "
                "ORDER BY updated_at, task_id LIMIT 1", values,
            ).fetchone()
            if row is None:
                return None
            updated = conn.execute("""
                UPDATE agent_execution_tasks
                   SET status='running', worker_id=?, lease_id=?, heartbeat_at=?, lease_expires_at=?,
                       revision=revision+1, updated_at=datetime('now')
                 WHERE task_id=? AND status='pending'
            """, (worker_id, lease_id, now, now + max(0.01, lease_sec), row["task_id"]))
            if not updated.rowcount:
                return None
            claimed = conn.execute(
                "SELECT * FROM agent_execution_tasks WHERE task_id=?", (row["task_id"],)
            ).fetchone()
        return self._from_row(claimed) if claimed is not None else None

    def poll(self, task_id: str) -> ExecutionTask:
        with self._lock:
            item = self._tasks.get(task_id)
        if item is not None:
            task, future = item
            persisted = self._read_task(task_id)
            if (persisted.lease_id, persisted.worker_id) != (task.lease_id, task.worker_id):
                return persisted
            if persisted.status != task.status or persisted.revision != task.revision:
                self._replace_local_task(persisted)
                task = persisted
            if task.status == "running" and task.timeout_at is not None and time.time() >= task.timeout_at:
                future.cancel(); task.status = "timed_out"; task.error = "async execution timeout"; task.revision += 1
                if not self._save(task):
                    return self._read_task(task_id)
            elif task.status == "running" and task.lease_expires_at is not None \
                    and task.lease_expires_at <= time.time():
                # A local runtime can also miss its lease heartbeat (for
                # example during a process pause). Fence it before looking at
                # the Future so a late result cannot be mistaken for success.
                future.cancel()
                previous_lease_id, previous_worker_id = task.lease_id, task.worker_id
                recovery_lease_id = uuid.uuid4().hex
                with self._with_connection() as conn:
                    updated = conn.execute(
                        "UPDATE agent_execution_tasks SET status='lost', "
                        "error=?, revision=revision+1, lease_id=?, worker_id=?, "
                        "updated_at=datetime('now') WHERE task_id=? AND status='running' "
                        "AND lease_id IS ? AND worker_id IS ? AND lease_expires_at IS NOT NULL "
                        "AND lease_expires_at <= ?",
                        ("worker lease expired before task completion", recovery_lease_id,
                         "recovery", task.task_id, previous_lease_id, previous_worker_id,
                         time.time()),
                    )
                if updated.rowcount:
                    task.status = "lost"
                    task.error = "worker lease expired before task completion"
                    task.revision += 1
                    task.lease_id = recovery_lease_id
                    task.worker_id = "recovery"
                else:
                    task = self._read_task(task_id)
                    self._replace_local_task(task)
            elif task.status == "running" and future.done():
                try:
                    task.result = future.result(); task.status = "completed"
                except Exception as exc:  # noqa: BLE001 - task status contract
                    task.status = "failed"; task.error = f"{type(exc).__name__}: {exc}"
                task.revision += 1
                if not self._save(task):
                    return self._read_task(task_id)
            elif task.status == "running":
                task.heartbeat_at = time.time(); self._save(task)
            return task
        task = self._read_task(task_id)
        if task.status in {"pending", "running"} and task.timeout_at is not None \
                and time.time() >= task.timeout_at:
            task.status = "timed_out"; task.error = "async execution timeout"; task.revision += 1
            self._save(task)
        elif task.status == "running" and task.lease_expires_at is not None \
                and task.lease_expires_at <= time.time():
            task.status = "lost"; task.error = "worker lease expired before task completion"
            task.revision += 1; task.lease_id = uuid.uuid4().hex; task.worker_id = "recovery"
            self._save(task)
        return task

    def cancel(self, task_id: str) -> ExecutionTask:
        task = self.poll(task_id)
        if task.status in {"completed", "failed", "cancelled", "timed_out", "lost"}:
            return task
        with self._lock:
            item = self._tasks.get(task_id)
        if item:
            item[1].cancel()
        task.status = "cancelled"; task.revision += 1; self._save(task)
        return task

    def heartbeat(self, task_id: str, worker_id: str, lease_sec: float) -> ExecutionTask:
        task = self.poll(task_id)
        if task.status in {"completed", "failed", "cancelled", "timed_out", "lost"}:
            return task
        if task.worker_id != worker_id:
            raise RuntimeError("execution task lease is owned by another worker")
        task.heartbeat_at = time.time(); task.lease_expires_at = time.time() + max(0.01, lease_sec)
        self._save(task)
        return task

    def reap_expired_leases(self, now: float | None = None) -> list[ExecutionTask]:
        """Fence every expired running task and return the lost transitions."""
        now = time.time() if now is None else now
        with self._with_connection() as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                "SELECT * FROM agent_execution_tasks WHERE status='running' "
                "AND lease_expires_at IS NOT NULL AND lease_expires_at <= ?", (now,)
            ).fetchall()
        lost: list[ExecutionTask] = []
        for row in rows:
            task = self._from_row(row)
            previous_lease_id = task.lease_id
            task.lease_id = uuid.uuid4().hex
            task.worker_id = "reaper"
            with self._with_connection() as conn:
                updated = conn.execute(
                    "UPDATE agent_execution_tasks SET status='lost', "
                    "error=?, revision=revision+1, lease_id=?, worker_id=?, "
                    "updated_at=datetime('now') WHERE task_id=? AND status='running' "
                    "AND lease_id IS ? AND lease_expires_at IS NOT NULL AND lease_expires_at <= ?",
                    ("worker lease expired before task completion", task.lease_id,
                     task.worker_id, task.task_id, previous_lease_id, now),
                )
                if not updated.rowcount:
                    continue
                conn.row_factory = sqlite3.Row
                refreshed = conn.execute(
                    "SELECT * FROM agent_execution_tasks WHERE task_id=?", (task.task_id,)
                ).fetchone()
            if refreshed is None:
                continue
            task = self._from_row(refreshed)
            lost.append(task)
        return lost

    def _complete(self, task_id: str, worker_id: str, lease_id: str,
                  status: str, *, result: object = None, error: str | None = None) -> ExecutionTask:
        with self._with_connection() as conn:
            conn.row_factory = sqlite3.Row
            updated = conn.execute("""
                UPDATE agent_execution_tasks
                   SET status=?, result_json=?, error=?, revision=revision+1,
                       updated_at=datetime('now')
                 WHERE task_id=? AND status IN ('pending', 'running')
                   AND worker_id=? AND lease_id=?
                   AND COALESCE(lease_expires_at, 0) > ?
            """, (status, json.dumps(_durable_value(result), ensure_ascii=False)
                   if result is not None else None, error, task_id, worker_id,
                   lease_id, time.time()))
            row = conn.execute("SELECT * FROM agent_execution_tasks WHERE task_id=?", (task_id,)).fetchone()
        if row is None:
            raise KeyError(f"unknown execution task: {task_id}")
        if not updated.rowcount:
            if (row["worker_id"], row["lease_id"]) != (worker_id, lease_id):
                raise RuntimeError("execution task lease is no longer valid")
            if row["status"] == status:
                # A retry of the same settlement is a successful no-op; the
                # first terminal result remains authoritative.
                return self._from_row(row)
            if row["status"] not in {"pending", "running"}:
                raise RuntimeError(f"execution task already settled as {row['status']}")
            expires_at = row["lease_expires_at"]
            if expires_at is not None and float(expires_at) <= time.time():
                raise RuntimeError("execution task lease expired")
            raise RuntimeError("execution task settlement was not applied")
        return self._from_row(row)

    def complete(self, task_id: str, worker_id: str, lease_id: str, result: object = None) -> ExecutionTask:
        return self._complete(task_id, worker_id, lease_id, "completed", result=result)

    def fail(self, task_id: str, worker_id: str, lease_id: str, error: str) -> ExecutionTask:
        return self._complete(task_id, worker_id, lease_id, "failed", error=error)


class QueuedSqliteAsyncExecutionEnvironment(SqliteAsyncExecutionEnvironment):
    """Durable queue backend: enqueue locally and execute only on a worker."""

    id = "sqlite-queued"
    version = "v1"
    claim_on_submit = False

    def submit(self, handler: Callable[[RunState], T], state: RunState,
               timeout_sec: float, task_spec: dict[str, object] | None = None) -> ExecutionTask:
        del handler  # The callable deliberately never crosses the queue boundary.
        task = ExecutionTask(
            uuid.uuid4().hex, self.id, "pending",
            timeout_at=time.time() + max(0.01, timeout_sec), revision=1,
            run_id=str(state.values.get("run_id") or "") or None,
            task_spec=normalize_worker_task_spec(task_spec),
        )
        self._save(task)
        return task


class DurableTaskWorker:
    """唯一的 worker-side facade for claim, lease renewal and terminal writes."""

    def __init__(self, environment: object, *, worker_id: str | None = None,
                 lease_sec: float = 30) -> None:
        self.environment = environment
        self.worker_id = worker_id or f"worker-{uuid.uuid4().hex}"
        self.lease_sec = max(0.01, lease_sec)

    def claim(self, task_id: str) -> ExecutionTask:
        claim = getattr(self.environment, "claim", None)
        if claim is None:
            raise RuntimeError("async environment does not support worker claims")
        return claim(task_id, self.worker_id, self.lease_sec)

    def heartbeat(self, task: ExecutionTask) -> ExecutionTask:
        heartbeat = getattr(self.environment, "heartbeat", None)
        if heartbeat is None or not task.lease_id:
            raise RuntimeError("async environment does not support worker heartbeats")
        return heartbeat(task.task_id, self.worker_id, self.lease_sec)

    def complete(self, task: ExecutionTask, result: object = None) -> ExecutionTask:
        complete = getattr(self.environment, "complete", None)
        if complete is None or not task.lease_id:
            raise RuntimeError("async environment does not support worker completion")
        return complete(task.task_id, self.worker_id, task.lease_id, result)

    def fail(self, task: ExecutionTask, error: str) -> ExecutionTask:
        fail = getattr(self.environment, "fail", None)
        if fail is None or not task.lease_id:
            raise RuntimeError("async environment does not support worker failure")
        return fail(task.task_id, self.worker_id, task.lease_id, error)


class HttpDurableTaskWorker(DurableTaskWorker):
    """HTTP worker-side facade for the durable execution task API."""

    def __init__(self, base_url: str, *, worker_id: str | None = None,
                 lease_sec: float = 30, timeout: float = 10,
                 bearer_token: str | None = None,
                 opener: Callable[..., object] = urlopen) -> None:
        self.base_url = str(base_url).rstrip("/")
        if not self.base_url:
            raise ValueError("worker base_url is required")
        self.worker_id = worker_id or f"worker-{uuid.uuid4().hex}"
        self.lease_sec = max(0.01, float(lease_sec))
        self.timeout = max(0.1, float(timeout))
        self.bearer_token = bearer_token
        self.opener = opener

    def _post_json(self, path: str, payload: dict[str, object], *,
                   allow_no_content: bool = False) -> dict[str, object] | None:
        body = _json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.bearer_token:
            headers["Authorization"] = f"Bearer {self.bearer_token}"
        request = Request(
            f"{self.base_url}{path}",
            data=body, headers=headers, method="POST",
        )
        response = self.opener(request, timeout=self.timeout)
        try:
            status = int(getattr(response, "status", 200) or 200)
            if status == 204 and allow_no_content:
                return None
            raw = response.read() if hasattr(response, "read") else b"{}"
            if status >= 400:
                raise RuntimeError(f"worker API returned HTTP {status}")
            data = _json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
            if not isinstance(data, dict):
                raise RuntimeError("worker API returned an invalid response")
            return data
        finally:
            close = getattr(response, "close", None)
            if callable(close):
                close()

    def _request_payload(self, task_id: str, operation: str,
                         payload: dict[str, object]) -> dict[str, object]:
        data = self._post_json(f"/execution/tasks/{task_id}/{operation}", payload)
        if data is None:  # pragma: no cover - operation endpoints never return 204
            raise RuntimeError("worker API returned an empty response")
        return data

    def _request(self, task_id: str, operation: str,
                 payload: dict[str, object]) -> ExecutionTask:
        return execution_task_from_dict(self._request_payload(task_id, operation, payload))

    def claim(self, task_id: str) -> ExecutionTask:
        return self._request(task_id, "claim", {
            "workerId": self.worker_id, "leaseSec": self.lease_sec,
        })

    def claim_next(self) -> ExecutionTask | None:
        data = self._post_json("/execution/claim-next", {
            "workerId": self.worker_id, "leaseSec": self.lease_sec,
        }, allow_no_content=True)
        return execution_task_from_dict(data) if data is not None else None

    def heartbeat(self, task: ExecutionTask) -> ExecutionTask:
        if not task.lease_id:
            raise RuntimeError("task lease is required")
        return self._request(task.task_id, "heartbeat", {
            "workerId": self.worker_id, "leaseId": task.lease_id,
            "leaseSec": self.lease_sec,
        })

    def complete(self, task: ExecutionTask, result: object = None) -> ExecutionTask:
        if not task.lease_id:
            raise RuntimeError("task lease is required")
        return self._request(task.task_id, "complete", {
            "workerId": self.worker_id, "leaseId": task.lease_id,
            "result": _durable_value(result),
        })

    def fail(self, task: ExecutionTask, error: str) -> ExecutionTask:
        if not task.lease_id:
            raise RuntimeError("task lease is required")
        return self._request(task.task_id, "fail", {
            "workerId": self.worker_id, "leaseId": task.lease_id,
            "error": str(error)[:1000],
        })

    def load_dispatch(self, task: ExecutionTask) -> "WorkerDispatch":
        if not task.lease_id:
            raise RuntimeError("task lease is required")
        data = self._request_payload(task.task_id, "dispatch", {
            "workerId": self.worker_id, "leaseId": task.lease_id,
        })
        task_payload = data.get("task")
        state_payload = data.get("runState")
        if not isinstance(task_payload, dict) or not isinstance(state_payload, dict):
            raise RuntimeError("worker API returned an invalid dispatch envelope")
        return WorkerDispatch(
            task=execution_task_from_dict(task_payload),
            state=RunState(
                values=dict(state_payload.get("values") or {}),
                active_workflow=state_payload.get("activeWorkflow"),
                current_node=state_payload.get("currentNode"),
                status=str(state_payload.get("status") or "running"),
            ),
            graph_version=str(data.get("graphVersion") or ""),
        )


@dataclass(frozen=True)
class WorkerDispatch:
    """A claimed task plus the smallest state snapshot needed to run it."""

    task: ExecutionTask
    state: RunState
    graph_version: str


class WorkerOperationRegistry:
    """Allowlist dispatch for remotely executed canonical workflow nodes."""

    def __init__(self) -> None:
        self._workflow_nodes: dict[tuple[str, str], Callable[[RunState], NodeResult]] = {}

    def register_workflow_node(self, workflow: str, node: str,
                               handler: Callable[[RunState], NodeResult]) -> None:
        key = (str(workflow).strip(), str(node).strip())
        if not all(key):
            raise ValueError("worker operation requires workflow and node")
        self._workflow_nodes[key] = handler

    def register_async_workflows(self, workflows: Mapping[str, Any]) -> int:
        """Register only explicit async node handlers from a local workflow graph."""
        registered = 0
        for workflow_name, workflow in workflows.items():
            for node_name, node in getattr(workflow, "nodes", {}).items():
                handler = getattr(node, "async_handler", None)
                if callable(handler):
                    self.register_workflow_node(str(workflow_name), str(node_name), handler)
                    registered += 1
        return registered

    @property
    def registered_operations(self) -> tuple[tuple[str, str], ...]:
        """Stable inventory for startup validation and diagnostics."""
        return tuple(sorted(self._workflow_nodes))

    def dispatch(self, dispatch: WorkerDispatch) -> NodeResult:
        spec = normalize_worker_task_spec(dispatch.task.task_spec)
        if spec is None:
            raise ValueError("worker task has no task spec")
        if str(spec["graphVersion"]) != dispatch.graph_version:
            raise ValueError("worker task graph version mismatch")
        if str(spec["runId"]) != str(dispatch.state.values.get("run_id") or ""):
            raise ValueError("worker task run id mismatch")
        key = (str(spec["workflow"]), str(spec["node"]))
        handler = self._workflow_nodes.get(key)
        if handler is None:
            raise ValueError(f"worker operation is not registered: {key[0]}.{key[1]}")
        return handler(dispatch.state)


class HttpWorkerRunner:
    """Claim, hydrate, allowlist-dispatch and settle one durable remote task."""

    def __init__(self, worker: HttpDurableTaskWorker,
                 operations: WorkerOperationRegistry) -> None:
        self.worker = worker
        self.operations = operations

    def execute(self, task_id: str) -> ExecutionTask:
        task = self.worker.claim(task_id)
        return self._execute_claimed(task)

    def run_once(self) -> ExecutionTask | None:
        """Claim and execute one queued task, or return ``None`` when idle."""
        task = self.worker.claim_next()
        return self._execute_claimed(task) if task is not None else None

    def run_forever(self, *, stop_requested: Callable[[], bool],
                    idle_sleep_sec: float = 1.0,
                    on_error: Callable[[Exception], None] | None = None) -> int:
        """Run a worker service loop until the supplied stop signal is set."""
        completed = 0
        while not stop_requested():
            try:
                task = self.run_once()
            except Exception as error:
                if on_error is None:
                    raise
                on_error(error)
                continue
            if task is None:
                time.sleep(max(0.01, idle_sleep_sec))
            else:
                completed += 1
        return completed

    def _execute_claimed(self, task: ExecutionTask) -> ExecutionTask:
        stop_heartbeat = threading.Event()
        heartbeat_errors: list[Exception] = []

        def renew_lease() -> None:
            interval = max(0.01, min(self.worker.lease_sec / 3, 5.0))
            while not stop_heartbeat.wait(interval):
                try:
                    renewed = self.worker.heartbeat(task)
                    if renewed.status in {"cancelled", "timed_out", "lost", "failed", "completed"}:
                        heartbeat_errors.append(
                            RuntimeError(f"worker task became {renewed.status} during execution")
                        )
                        return
                except Exception as error:  # noqa: BLE001 - surface after handler settles
                    heartbeat_errors.append(error)
                    return

        heartbeat_thread = threading.Thread(
            target=renew_lease, name=f"worker-heartbeat-{task.task_id}", daemon=True,
        )
        heartbeat_thread.start()
        try:
            result = self.operations.dispatch(self.worker.load_dispatch(task))
            if heartbeat_errors:
                raise RuntimeError(f"worker lease renewal failed: {heartbeat_errors[0]}")
            return self.worker.complete(task, result)
        except Exception as exc:
            self.worker.fail(task, f"{type(exc).__name__}: {exc}")
            raise
        finally:
            stop_heartbeat.set()
            heartbeat_thread.join(timeout=max(0.1, self.worker.timeout))


class ExecutionEnvironment(Protocol):
    id: str
    version: str
    capabilities: tuple[str, ...]

    def run(self, handler: Callable[[RunState], T], state: RunState, timeout_sec: float) -> T:
        """在环境中执行一个可超时的节点调用。"""


class WorkerExecutionEnvironment:
    """Synchronous node adapter backed by a durable async worker protocol.

    The runtime keeps its simple ``run`` contract while the backend may be a
    local SQLite queue, a remote worker API, or a container scheduler.
    """

    def __init__(self, backend: AsyncExecutionEnvironment, *,
                 environment_id: str = "remote-worker", version: str = "v1",
                 capabilities: tuple[str, ...] = ("durable-task", "lease", "cancel"),
                 poll_interval_sec: float = 0.02,
                 cancel_requested: Callable[[], bool] | None = None) -> None:
        self.backend = backend
        self.id = environment_id
        self.version = version
        self.capabilities = capabilities
        self.poll_interval_sec = max(0.001, float(poll_interval_sec))
        self.cancel_requested = cancel_requested or (lambda: False)

    def run(self, handler: Callable[[RunState], T], state: RunState,
            timeout_sec: float) -> T:
        task = self.backend.submit(handler, state, timeout_sec)
        claim = getattr(self.backend, "claim", None)
        worker_id = f"runtime-{uuid.uuid4().hex}"
        if callable(claim):
            task = claim(task.task_id, worker_id)
        deadline = time.monotonic() + max(0.01, timeout_sec)
        while True:
            if self.cancel_requested():
                self.backend.cancel(task.task_id)
                raise ExecutionError("worker execution cancelled")
            task = self.backend.poll(task.task_id)
            if task.status == "completed":
                return task.result  # type: ignore[return-value]
            if task.status in {"failed", "lost"}:
                raise ExecutionError(task.error or f"worker task {task.status}")
            if task.status in {"cancelled", "timed_out"}:
                raise ExecutionTimeout(task.error or "worker execution timeout")
            if time.monotonic() >= deadline:
                self.backend.cancel(task.task_id)
                raise ExecutionTimeout("worker execution timeout")
            heartbeat = getattr(self.backend, "heartbeat", None)
            if callable(heartbeat) and task.worker_id:
                heartbeat(task.task_id, task.worker_id, max(1.0, timeout_sec))
            time.sleep(self.poll_interval_sec)


EnvironmentFactory = Callable[[], ExecutionEnvironment]


class ExecutionEnvironmentRegistry:
    """唯一的 execution environment composition boundary."""

    def __init__(self, factories: dict[str, EnvironmentFactory] | None = None) -> None:
        self._factories: dict[str, EnvironmentFactory] = {}
        for name, factory in (factories or {}).items():
            self.register(name, factory)

    def register(self, name: str, factory: EnvironmentFactory) -> None:
        key = str(name).strip().lower().replace("_", "-")
        if not key:
            raise ValueError("execution environment name is required")
        self._factories[key] = factory

    def build(self, name: str | None = None) -> ExecutionEnvironment:
        key = str(name or "local").strip().lower().replace("_", "-")
        factory = self._factories.get(key)
        if factory is None:
            raise ValueError(f"unsupported execution environment: {name}")
        environment = factory()
        if not getattr(environment, "id", None) or not getattr(environment, "version", None):
            raise ValueError(f"execution environment {key} has incomplete identity")
        return environment

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._factories))


class ExecutionTimeout(TimeoutError):
    """执行环境无法在指定时间内返回。"""


class ExecutionError(RuntimeError):
    """隔离执行环境中的 handler 无法启动或返回。"""


@dataclass(frozen=True)
class LocalExecutionEnvironment:
    """Cooperative thread environment — timeout/cancel only stop waiting."""

    id: str = "local-process"
    version: str = "v1"
    # Intentionally omits hard-timeout / hard-cancel / process-isolation.
    capabilities: tuple[str, ...] = ("timeout-observe", "cancel-stop-wait")

    def run(self, handler: Callable[[RunState], T], state: RunState, timeout_sec: float) -> T:
        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="agent-node")
        try:
            try:
                return pool.submit(handler, state).result(timeout=max(0.01, timeout_sec))
            except FutureTimeout as exc:
                raise ExecutionTimeout("execution environment timeout") from exc
        finally:
            # Python threads cannot be forcefully interrupted; the lifecycle
            # layer stops waiting and records timeout while the worker drains.
            pool.shutdown(wait=False)


class InMemoryAsyncExecutionEnvironment:
    """Reference async task contract for tests and local orchestration.

    It models a remote task handle but intentionally does not claim durable
    delivery: production workers must provide the same methods backed by a
    durable queue and persist task state in their own store.
    """

    id = "local-async"
    version = "v1"

    def __init__(self) -> None:
        self._tasks: dict[str, tuple[ExecutionTask, object]] = {}
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="agent-async")

    def submit(self, handler: Callable[[RunState], T], state: RunState,
               timeout_sec: float, task_spec: dict[str, object] | None = None) -> ExecutionTask:
        task = ExecutionTask(uuid.uuid4().hex, self.id, "running",
                            timeout_at=time.time() + max(0.01, timeout_sec),
                            revision=1, lease_id=uuid.uuid4().hex,
                            worker_id="local-async", heartbeat_at=time.time(),
                            task_spec=normalize_worker_task_spec(task_spec))
        future = self._pool.submit(handler, state)
        with self._lock:
            self._tasks[task.task_id] = (task, future)
        return task

    def poll(self, task_id: str) -> ExecutionTask:
        with self._lock:
            item = self._tasks.get(task_id)
        if item is None:
            raise KeyError(f"unknown execution task: {task_id}")
        task, future = item
        if task.status == "running" and task.timeout_at is not None and time.time() >= task.timeout_at:
            future.cancel()
            task.status = "timed_out"
            task.error = "async execution timeout"
            task.revision += 1
            return task
        if task.status == "running" and future.done():
            try:
                task.result = future.result()
                task.status = "completed"
            except Exception as exc:  # noqa: BLE001 - task status contract
                task.status = "failed"
                task.error = f"{type(exc).__name__}: {exc}"
            task.revision += 1
        if task.status == "running":
            task.heartbeat_at = time.time()
        return task

    def cancel(self, task_id: str) -> ExecutionTask:
        with self._lock:
            item = self._tasks.get(task_id)
        if item is None:
            raise KeyError(f"unknown execution task: {task_id}")
        task, future = item
        if task.status in {"completed", "failed", "cancelled", "timed_out"}:
            return task
        future.cancel()
        task.status = "cancelled"
        task.revision += 1
        return task

    def heartbeat(self, task_id: str, worker_id: str, lease_sec: float) -> ExecutionTask:
        with self._lock:
            item = self._tasks.get(task_id)
        if item is None:
            raise KeyError(f"unknown execution task: {task_id}")
        task, _future = item
        if task.status in {"completed", "failed", "cancelled", "timed_out"}:
            return task
        if task.worker_id and task.worker_id != worker_id:
            raise RuntimeError("execution task lease is owned by another worker")
        task.worker_id = worker_id
        task.lease_id = task.lease_id or uuid.uuid4().hex
        task.heartbeat_at = time.time()
        return task


def _process_entry(conn: Any, handler: Callable[[RunState], T], state: RunState) -> None:
    try:
        conn.send((True, handler(state)))
    except BaseException as exc:  # pragma: no cover - runs in child process
        conn.send((False, (type(exc).__name__, str(exc), traceback.format_exc(limit=5))))
    finally:
        conn.close()


def _hard_stop_process(process: Any, *, join_timeout_sec: float = 1.0) -> bool:
    """Cross-platform hard stop via multiprocessing terminate/kill (no killpg)."""
    if process is None:
        return True
    try:
        alive = bool(process.is_alive())
    except Exception:  # noqa: BLE001 - process may already be closed
        return True
    if not alive:
        return True
    try:
        process.terminate()
    except Exception:  # noqa: BLE001 - best-effort stop
        pass
    process.join(timeout=max(0.01, join_timeout_sec))
    try:
        if not process.is_alive():
            return True
    except Exception:  # noqa: BLE001
        return True
    try:
        process.kill()
    except Exception:  # noqa: BLE001 - best-effort stop
        pass
    process.join(timeout=max(0.01, join_timeout_sec))
    try:
        return not bool(process.is_alive())
    except Exception:  # noqa: BLE001
        return True


@dataclass(frozen=True)
class ProcessExecutionEnvironment:
    """可硬终止的进程环境，适用于必须强制回收的节点。"""

    id: str = "isolated-process"
    version: str = "v1"
    capabilities: tuple[str, ...] = (
        "hard-timeout", "hard-cancel", "process-isolation", "pickle-handler",
    )

    def run(self, handler: Callable[[RunState], T], state: RunState, timeout_sec: float) -> T:
        return self.run_with_cancel(handler, state, timeout_sec)

    def run_with_cancel(
        self, handler: Callable[[RunState], T], state: RunState, timeout_sec: float,
        *, cancel_requested: Callable[[], bool] | None = None,
    ) -> T:
        ctx = multiprocessing.get_context("spawn")
        parent, child = ctx.Pipe(duplex=False)
        process = ctx.Process(target=_process_entry, args=(child, handler, state), daemon=True)
        try:
            process.start()
        except Exception as exc:
            child.close(); parent.close()
            raise ExecutionError(f"unable to start isolated execution: {exc}") from exc
        child.close()
        try:
            deadline = time.monotonic() + max(0.01, timeout_sec)
            while True:
                if cancel_requested is not None and cancel_requested():
                    if not _hard_stop_process(process):
                        raise ExecutionError("isolated execution cancelled but child still alive")
                    raise ExecutionError("isolated execution cancelled")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    if not _hard_stop_process(process):
                        raise ExecutionTimeout("isolated execution timeout; child still alive")
                    raise ExecutionTimeout("isolated execution timeout")
                if parent.poll(min(0.05, remaining)):
                    break
            ok, value = parent.recv()
            if ok:
                return value
            name, message, _trace = value
            raise ExecutionError(f"{name}: {message}")
        finally:
            parent.close()
            _hard_stop_process(process)


def default_execution_environment_registry() -> ExecutionEnvironmentRegistry:
    registry = ExecutionEnvironmentRegistry()
    for alias in ("local", "local-process", "thread"):
        registry.register(alias, LocalExecutionEnvironment)
    for alias in ("isolated", "isolated-process", "process"):
        registry.register(alias, ProcessExecutionEnvironment)
    return registry


def build_execution_environment(name: str | None = None,
                                registry: ExecutionEnvironmentRegistry | None = None
                                ) -> ExecutionEnvironment:
    """Build through the injectable environment registry."""
    return (registry or default_execution_environment_registry()).build(name)


__all__ = ["ExecutionEnvironment", "ExecutionEnvironmentRegistry",
           "default_execution_environment_registry", "ExecutionError", "ExecutionTimeout",
           "WorkerExecutionEnvironment",
           "LocalExecutionEnvironment", "ProcessExecutionEnvironment",
           "AsyncExecutionEnvironment", "ExecutionTask",
           "InMemoryAsyncExecutionEnvironment", "recover_execution_task",
           "cancel_execution_task", "AsyncTaskCoordinator",
           "SqliteAsyncExecutionEnvironment",
           "DurableTaskWorker", "HttpDurableTaskWorker", "HttpWorkerRunner",
           "WorkerDispatch", "WorkerOperationRegistry", "execution_task_from_dict",
           "normalize_worker_task_spec",
           "build_execution_environment"]
