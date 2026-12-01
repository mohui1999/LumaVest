"""节点级 timeout/retry/cancel 生命周期控制。"""
from __future__ import annotations
from dataclasses import dataclass
from threading import Event, Thread, current_thread
import time
from typing import Callable
from .protocol import AgentEvent, NodeResult, RunState
from .execution import (ExecutionEnvironment, ExecutionError, ExecutionTimeout,
                        LocalExecutionEnvironment, build_execution_environment,
                        ExecutionEnvironmentRegistry)

@dataclass(frozen=True)
class NodePolicy:
    timeout_sec: float = 60
    max_attempts: int = 1
    retryable_errors: tuple[str, ...] = ()
    retry_backoff_sec: float = 0.0
    idempotent: bool = True
    cancellable: bool = True
    permission_ceiling: str | None = None
    requires_hard_timeout: bool = False
    requires_hard_cancel: bool = False
    execution_environment: str | None = None
    heartbeat_interval_sec: float = 5.0

class NodeCancelled(RuntimeError): pass
class NodeTimedOut(RuntimeError): pass

class NodeExecutor:
    def __init__(self, cancel_requested: Callable[[], bool] | None = None,
                 environment: ExecutionEnvironment | None = None,
                 environment_registry: ExecutionEnvironmentRegistry | None = None) -> None:
        self.cancel_requested = cancel_requested or (lambda: False)
        self.environment = environment or LocalExecutionEnvironment()
        self.environment_registry = environment_registry
        self.last_attempt = 0
        self.retry_attempts: list[int] = []
        self.retry_details: list[dict[str, object]] = []

    def _wait_for_retry(self, policy: NodePolicy, attempt: int) -> float:
        delay = max(0.0, float(policy.retry_backoff_sec)) * (2 ** max(0, attempt - 1))
        if delay <= 0:
            return 0.0
        deadline = time.monotonic() + delay
        while True:
            if policy.cancellable and self.cancel_requested():
                raise NodeCancelled("node cancelled during retry backoff")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return delay
            time.sleep(min(0.05, remaining))

    def _resolve_environment(self, policy: NodePolicy) -> ExecutionEnvironment:
        """Select an environment that can satisfy hard-cancel/timeout, fail-closed."""
        if policy.execution_environment:
            return build_execution_environment(
                policy.execution_environment, self.environment_registry,
            )
        environment = self.environment
        needs_hard = policy.requires_hard_timeout or policy.requires_hard_cancel
        if not needs_hard:
            return environment
        capabilities = set(getattr(environment, "capabilities", ()))
        missing = (
            (policy.requires_hard_timeout and "hard-timeout" not in capabilities)
            or (policy.requires_hard_cancel and "hard-cancel" not in capabilities)
        )
        if not missing:
            return environment
        # Policy asked for a hard boundary but the default env is cooperative —
        # promote to the isolated process environment when available.
        return build_execution_environment("isolated-process", self.environment_registry)

    def execute(self, handler: Callable[[RunState], NodeResult], state: RunState,
                policy: NodePolicy, *, attempt_offset: int = 0,
                emit_event: Callable[[AgentEvent], None] | None = None,
                workflow_id: str = "", node_id: str = "") -> tuple[NodeResult, int]:
        try:
            environment = self._resolve_environment(policy)
        except ValueError as exc:
            raise ExecutionError(str(exc)) from exc
        capabilities = set(getattr(environment, "capabilities", ()))
        if policy.requires_hard_timeout and "hard-timeout" not in capabilities:
            raise ExecutionError(f"execution environment {environment.id} lacks hard-timeout")
        if policy.requires_hard_cancel and "hard-cancel" not in capabilities:
            raise ExecutionError(f"execution environment {environment.id} lacks hard-cancel")
        offset = max(0, int(attempt_offset))
        attempts = max(1, policy.max_attempts - offset)
        self.retry_attempts = []
        if not policy.idempotent and offset == 0:
            attempts = 1
        self.retry_details = []
        heartbeat_stop = Event()
        heartbeat_thread: Thread | None = None
        heartbeat_interval = max(0.0, float(policy.heartbeat_interval_sec))
        if emit_event is not None and heartbeat_interval > 0:
            started_at = time.monotonic()

            def emit_heartbeat() -> None:
                while not heartbeat_stop.wait(heartbeat_interval):
                    try:
                        emit_event(AgentEvent("workflow.node.heartbeat", {
                            "workflow": workflow_id,
                            "node": node_id,
                            "attempt": self.last_attempt,
                            "elapsedMs": int((time.monotonic() - started_at) * 1000),
                            "status": "running",
                        }))
                    except Exception:
                        # Progress telemetry must not change node execution.
                        continue

            heartbeat_thread = Thread(
                target=emit_heartbeat,
                name=f"agent-node-heartbeat-{node_id or 'unknown'}",
                daemon=True,
            )
            heartbeat_thread.start()
        try:
            for local_attempt in range(1, attempts + 1):
                attempt = offset + local_attempt
                self.last_attempt = attempt
                if policy.cancellable and self.cancel_requested():
                    raise NodeCancelled("node cancelled")
                try:
                    run_with_cancel = getattr(environment, "run_with_cancel", None)
                    if callable(run_with_cancel):
                        result = run_with_cancel(
                            handler, state, policy.timeout_sec,
                            cancel_requested=self.cancel_requested,
                        )
                    else:
                        result = environment.run(handler, state, policy.timeout_sec)
                    if policy.cancellable and self.cancel_requested():
                        raise NodeCancelled("node cancelled")
                    if result.status == "tool_error" and local_attempt < attempts:
                        self.retry_attempts.append(attempt)
                        backoff = self._wait_for_retry(policy, attempt)
                        self.retry_details.append({
                            "attempt": attempt, "nextAttempt": attempt + 1,
                            "reason": "tool_error", "backoffMs": int(backoff * 1000),
                        })
                        continue
                    return result, attempt
                except ExecutionTimeout as exc:
                    if local_attempt == attempts:
                        raise NodeTimedOut("node timeout") from exc
                    self.retry_attempts.append(attempt)
                    backoff = self._wait_for_retry(policy, attempt)
                    self.retry_details.append({
                        "attempt": attempt, "nextAttempt": attempt + 1,
                        "reason": "timeout", "backoffMs": int(backoff * 1000),
                    })
                except Exception as exc:
                    if policy.cancellable and self.cancel_requested():
                        raise NodeCancelled("node cancelled") from exc
                    if local_attempt == attempts or type(exc).__name__ not in policy.retryable_errors:
                        raise
                    self.retry_attempts.append(attempt)
                    backoff = self._wait_for_retry(policy, attempt)
                    self.retry_details.append({
                        "attempt": attempt, "nextAttempt": attempt + 1,
                        "reason": type(exc).__name__, "backoffMs": int(backoff * 1000),
                    })
            raise RuntimeError("node execution exhausted")
        finally:
            heartbeat_stop.set()
            if heartbeat_thread is not None and heartbeat_thread is not current_thread():
                heartbeat_thread.join(timeout=max(0.01, heartbeat_interval))
