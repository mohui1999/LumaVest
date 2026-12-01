"""Runtime bridge for the bidirectional App Server.

The protocol server owns commands and events; this module owns the boundary to
the canonical HybridRuntime.  It deliberately accepts an injected stream
factory so tests, local hosts and a future durable worker can share the same
control contract without making the protocol package depend on FastAPI.
"""

from __future__ import annotations

import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator

from .protocol import ProtocolError
from .store import TaskRecord


RuntimeStream = Callable[..., Iterator[tuple[str, dict[str, Any]]]]
EventSink = Callable[[str, dict[str, Any]], None]
CancelHook = Callable[[str], bool]
RuntimeCancelHook = Callable[[str, Any], bool]
SteerHook = Callable[[str, str, str], Any]
RunFactory = Callable[[str, str], str]
LeaseClaimHook = Callable[[str, str, float], bool]
LeaseRenewHook = Callable[[str, str, float], bool]
LeaseReleaseHook = Callable[[str, str], bool]


class RuntimeLeaseBusy(RuntimeError):
    """Another worker currently owns the durable runtime lease."""


def _default_stream_factory(query: str, **kwargs: Any) -> Iterator[tuple[str, dict[str, Any]]]:
    """Load the production runtime lazily to keep protocol imports cheap."""

    from lumavest.orchestrator.runtime import stream_run

    return stream_run(query, **kwargs)


def _default_cancel_hook(run_id: str) -> bool:
    from lumavest.orchestrator import control

    return bool(control.cancel(run_id))


def _default_steer_hook(run_id: str, input_id: str, message: str) -> Any:
    from lumavest.db import agent_store

    return agent_store.enqueue_run_input(run_id, input_id, "user_steering", {"message": message})


def _default_runtime_cancel_hook(run_id: str, runtime_store: Any) -> bool:
    """Cancel a durable async execution referenced by the canonical checkpoint."""

    from lumavest.orchestrator.hybrid_entry import cancel_persisted_execution

    return bool(cancel_persisted_execution(run_id, runtime_store))


@dataclass
class RuntimeHandle:
    """Observable state for one controller-managed runtime invocation."""

    task_id: str
    run_id: str
    cancel_event: threading.Event
    status: str = "starting"
    started_at: float = field(default_factory=time.monotonic)
    finished_at: float | None = None
    thread: threading.Thread | None = None
    heartbeat_stop: threading.Event = field(default_factory=threading.Event)
    heartbeat_thread: threading.Thread | None = None
    event_sink: EventSink | None = None
    error: str | None = None

    @property
    def done(self) -> bool:
        return self.status in {
            "completed", "failed", "cancelled", "timeout", "interrupted", "resume_blocked",
        }


class RuntimeController:
    """Run and control a canonical runtime through one narrow interface.

    The controller is opt-in on :class:`~lumavest.app_server.server.AppServer`.
    Hosts that already create durable database runs should inject their
    ``run_id`` and a stream factory; the in-memory protocol server must not
    silently create database state just because a task was submitted.
    """

    def __init__(
        self,
        stream_factory: RuntimeStream | None = None,
        *,
        cancel_hook: CancelHook | None = None,
        runtime_cancel_hook: RuntimeCancelHook | None = None,
        steer_hook: SteerHook | None = None,
        run_factory: RunFactory | None = None,
        thread_name_prefix: str = "lumavest-runtime",
        worker_id: str | None = None,
        lease_sec: float = 60.0,
    ) -> None:
        self.stream_factory = stream_factory or _default_stream_factory
        self._cancel_hook_injected = cancel_hook is not None
        self.cancel_hook = cancel_hook or _default_cancel_hook
        self._runtime_cancel_hook_injected = runtime_cancel_hook is not None
        self.runtime_cancel_hook = runtime_cancel_hook
        self._steer_hook_injected = steer_hook is not None
        self.steer_hook = steer_hook or _default_steer_hook
        self.run_factory = run_factory
        self.thread_name_prefix = thread_name_prefix
        self.worker_id = worker_id or f"worker-{uuid.uuid4().hex}"
        if lease_sec <= 0:
            raise ValueError("lease_sec must be positive")
        self.lease_sec = float(lease_sec)
        self._lease_claim_hook: LeaseClaimHook | None = None
        self._lease_renew_hook: LeaseRenewHook | None = None
        self._lease_release_hook: LeaseReleaseHook | None = None
        self._lock = threading.RLock()
        self._handles: dict[str, RuntimeHandle] = {}
        self.runtime_store: Any = None

    def bind_runtime_store(self, runtime_store: Any) -> None:
        """Bind the App Server's canonical RuntimeStore to new executions."""
        self.runtime_store = runtime_store
        # Native AppServer runs already have a cooperative cancel event and a
        # RuntimeStore-backed durable cancellation hook. Calling the legacy
        # control registry here would create a second lifecycle writer. Keep
        # the old hook only for controllers explicitly constructed for the
        # legacy REST/process worker boundary.
        if not self._cancel_hook_injected:
            self.cancel_hook = lambda _run_id: False
        if not self._runtime_cancel_hook_injected:
            self.runtime_cancel_hook = _default_runtime_cancel_hook
        if not self._steer_hook_injected:
            enqueue = getattr(runtime_store, "enqueue_run_input", None)
            if callable(enqueue):
                self.steer_hook = lambda run_id, input_id, message: enqueue(
                    run_id, input_id, "user_steering", {"message": message},
                )

    def bind_lease_hooks(
        self,
        *,
        claim: LeaseClaimHook | None = None,
        renew: LeaseRenewHook | None = None,
        release: LeaseReleaseHook | None = None,
        lease_sec: float | None = None,
    ) -> None:
        """Bind durable run-attempt lease operations from the App Server Store."""
        if lease_sec is not None:
            if lease_sec <= 0:
                raise ValueError("lease_sec must be positive")
            self.lease_sec = float(lease_sec)
        self._lease_claim_hook = claim
        self._lease_renew_hook = renew
        self._lease_release_hook = release

    def start(
        self,
        task: TaskRecord,
        *,
        runtime_kwargs: dict[str, Any] | None = None,
        event_sink: EventSink | None = None,
    ) -> RuntimeHandle:
        """Start one task and return immediately with its control handle."""

        with self._lock:
            current = self._handles.get(task.task_id)
            if current is not None and not current.done and current.status not in {
                "awaiting_confirmation", "awaiting_user", "awaiting_execution",
            }:
                raise RuntimeError("task runtime is already active")

            kwargs = self.prepare_run(task, runtime_kwargs)
            run_id = str(kwargs.get("run_id") or task.run_id or task.task_id)
            if self._lease_claim_hook is not None:
                try:
                    claimed = self._lease_claim_hook(run_id, self.worker_id, self.lease_sec)
                except ProtocolError as exc:
                    # A run_factory-created run has not been persisted by the
                    # App Server yet.  The submit boundary registers it and
                    # claims the lease immediately after start returns.
                    if str(exc) != "run attempt does not exist":
                        raise
                    claimed = True
                if not claimed:
                    raise RuntimeLeaseBusy(f"runtime lease is held for {run_id}")
            handle = RuntimeHandle(
                task_id=task.task_id,
                run_id=run_id,
                cancel_event=threading.Event(),
                event_sink=event_sink,
            )
            self._handles[task.task_id] = handle

        thread = threading.Thread(
            target=self._run,
            args=(handle, kwargs, event_sink),
            name=f"{self.thread_name_prefix}-{task.task_id}",
            daemon=True,
        )
        handle.thread = thread
        thread.start()
        if self._lease_renew_hook is not None:
            heartbeat = threading.Thread(
                target=self._heartbeat,
                args=(handle,),
                name=f"{self.thread_name_prefix}-lease-{task.task_id}",
                daemon=True,
            )
            handle.heartbeat_thread = heartbeat
            heartbeat.start()
        return handle

    def prepare_run(
        self,
        task: TaskRecord,
        runtime_kwargs: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Resolve and, when needed, durably-create the run identity.

        App Server submit uses this before starting the worker so the Task and
        Run attempt are linked before any runtime side effect can begin.
        Direct controller callers may still pass the returned kwargs to
        :meth:`start` without changing behavior.
        """
        kwargs = self._runtime_kwargs(task, runtime_kwargs)
        if self.run_factory is not None and not task.run_id:
            if kwargs.get("resume_run_id"):
                kwargs["run_id"] = str(kwargs["resume_run_id"])
            else:
                kwargs["run_id"] = self.run_factory(
                    str(kwargs.get("query") or ""), task.session_id,
                )
        return kwargs

    def _heartbeat(self, handle: RuntimeHandle) -> None:
        interval = max(0.5, self.lease_sec / 3.0)
        while not handle.heartbeat_stop.wait(interval):
            try:
                if self._lease_renew_hook is None or not self._lease_renew_hook(
                    handle.run_id, self.worker_id, self.lease_sec,
                ):
                    self._mark_lease_lost(handle)
                    return
            except Exception:
                self._mark_lease_lost(handle)
                return

    def _mark_lease_lost(self, handle: RuntimeHandle) -> None:
        if handle.done:
            return
        handle.error = "runtime lease lost"
        handle.cancel_event.set()
        try:
            self.cancel_hook(handle.run_id)
        except Exception:
            pass

    def resume(
        self,
        task: TaskRecord,
        *,
        event_sink: EventSink | None = None,
    ) -> RuntimeHandle:
        """Resume a paused task from its durable checkpoint after approval."""

        if not task.run_id:
            raise ValueError("cannot resume a task without a durable run")
        return self.start(
            task,
            runtime_kwargs={"run_id": task.run_id, "resume_run_id": task.run_id},
            event_sink=event_sink,
        )

    def get(self, task_id: str) -> RuntimeHandle | None:
        with self._lock:
            return self._handles.get(task_id)

    def cancel(self, task_id: str) -> bool:
        """Signal local cancellation and notify the existing runtime control path."""

        handle = self.get(task_id)
        if handle is None:
            return False
        if handle.done:
            return False
        handle.cancel_event.set()
        runtime_cancelled = False
        if callable(self.runtime_cancel_hook):
            try:
                runtime_cancelled = bool(
                    self.runtime_cancel_hook(handle.run_id, self.runtime_store)
                )
            except Exception:
                # The local signal and the normal runtime control hook remain
                # authoritative if checkpoint recovery cannot reach the task.
                runtime_cancelled = False
        try:
            self.cancel_hook(handle.run_id)
        except Exception:
            # The local event is still authoritative; a host worker may not be
            # registered in the legacy control registry.
            pass
        if runtime_cancelled and handle.event_sink is not None:
            handle.event_sink(
                "execution.cancelled",
                {
                    "runId": handle.run_id,
                    "taskId": handle.task_id,
                    "status": "cancelled",
                    "reason": "task_interrupt",
                },
            )
        return True

    def steer(self, task_id: str, message: str, *, input_id: str | None = None) -> str:
        handle = self.get(task_id)
        if handle is None:
            raise ValueError("task runtime is not active")
        if handle.done:
            raise ValueError("task runtime is already terminal")
        steer_id = input_id or f"input-{uuid.uuid4().hex}"
        self.steer_hook(handle.run_id, steer_id, message)
        return steer_id

    def wait(self, task_id: str, timeout: float | None = None) -> bool:
        handle = self.get(task_id)
        if handle is None or handle.thread is None:
            return True
        handle.thread.join(timeout)
        return not handle.thread.is_alive()

    def _run(
        self,
        handle: RuntimeHandle,
        kwargs: dict[str, Any],
        event_sink: EventSink | None,
    ) -> None:
        handle.status = "running"
        try:
            stream = self.stream_factory(
                str(kwargs.pop("query", "")),
                **kwargs,
                cancel_event=handle.cancel_event,
                runtime_event_sink=event_sink,
                runtime_store=self.runtime_store,
            )
            for event_name, payload in stream:
                safe_payload = dict(payload or {})
                if event_sink is not None:
                    event_sink(event_name, safe_payload)
                if event_name == "approval.request":
                    handle.status = "awaiting_confirmation"
                elif event_name == "clarify.request":
                    handle.status = "awaiting_user"
                if event_name == "run.end":
                    handle.status = self._status_from_payload(safe_payload)
            if handle.error == "runtime lease lost":
                handle.status = "interrupted"
                if event_sink is not None:
                    event_sink(
                        "run.interrupted",
                        {
                            "runId": handle.run_id,
                            "taskId": handle.task_id,
                            "reason": "runtime_lease_lost",
                        },
                    )
            elif handle.cancel_event.is_set() and not handle.done:
                handle.status = "cancelled"
            elif handle.status not in {
                "awaiting_confirmation", "awaiting_user", "awaiting_execution",
                "resume_blocked",
            } and not handle.done:
                handle.status = "completed"
        except Exception as exc:  # noqa: BLE001 - report failure through protocol
            handle.error = str(exc)[:1000] or type(exc).__name__
            if handle.error == "runtime lease lost":
                handle.status = "interrupted"
            else:
                handle.status = "cancelled" if handle.cancel_event.is_set() else "failed"
            if event_sink is not None:
                event_sink(
                    "run.interrupted" if handle.error == "runtime lease lost" else "run.error",
                    {
                        "runId": handle.run_id,
                        "taskId": handle.task_id,
                        "reason": "runtime_lease_lost" if handle.error == "runtime lease lost" else None,
                        "errorType": type(exc).__name__,
                        "message": handle.error,
                    },
                )
        finally:
            handle.heartbeat_stop.set()
            if self._lease_release_hook is not None:
                try:
                    self._lease_release_hook(handle.run_id, self.worker_id)
                except Exception:
                    pass
            handle.finished_at = time.monotonic()

    @staticmethod
    def _status_from_payload(payload: dict[str, Any]) -> str:
        status = str(payload.get("status") or "completed")
        if status in {"cancelled", "canceled"}:
            return "cancelled"
        if status in {"failed", "error"}:
            return "failed"
        if status in {"timeout", "timed_out"}:
            return "timeout"
        if status in {"awaiting_execution", "awaiting_confirmation", "awaiting_user", "resume_blocked"}:
            return status
        return "completed"

    @staticmethod
    def _runtime_kwargs(task: TaskRecord, supplied: dict[str, Any] | None) -> dict[str, Any]:
        """Normalize public task input to ``orchestrator.runtime.stream_run``."""

        payload = dict(task.input_payload)
        payload.update(supplied or {})
        aliases = {
            "text": "query",
            "selectedAgents": "selected_agents",
            "sessionId": "session_id",
            "imageRefs": "image_refs",
            "providerId": "provider_id",
            "resumeRunId": "resume_run_id",
            "intentDecision": "intent_decision",
            "planDecision": "plan_decision",
            "runId": "run_id",
        }
        normalized: dict[str, Any] = {}
        for key, value in payload.items():
            normalized[aliases.get(key, key)] = value
        normalized.setdefault("session_id", task.session_id)
        if not normalized.get("run_id") and normalized.get("resume_run_id"):
            normalized["run_id"] = normalized["resume_run_id"]
        normalized.setdefault("run_id", task.run_id or task.task_id)
        normalized.setdefault("selected_agents", [])
        normalized.setdefault("image_refs", [])
        return {
            key: value
            for key, value in normalized.items()
            if key in {
                "query", "selected_agents", "session_id", "image_refs", "run_id",
                "resume_run_id", "provider_id", "model", "intent_decision", "plan_decision",
            }
        }


__all__ = ["RuntimeController", "RuntimeHandle", "RuntimeLeaseBusy"]
