import unittest
import tempfile
import time
from threading import Event, Timer
from unittest.mock import patch
from lumavest.agent_runtime import (AgentEvent, NodeExecutor, NodePolicy, NodeTimedOut,
                                    NodeResult, RunState, ProcessExecutionEnvironment,
                                    InMemoryAsyncExecutionEnvironment, recover_execution_task,
                                    cancel_execution_task, AsyncTaskCoordinator)
from lumavest.agent_runtime import (SqliteAsyncExecutionEnvironment,
                                    QueuedSqliteAsyncExecutionEnvironment,
                                    DurableTaskWorker, HttpDurableTaskWorker, ExecutionTask)
from lumavest.agent_runtime import HttpWorkerRunner, WorkerOperationRegistry


def isolated_sleep(_state):
    import time
    time.sleep(1)

def completed_node(_state):
    return NodeResult()

class NodeLifecycleTests(unittest.TestCase):
    def test_retryable_tool_error_retries(self):
        calls = []
        def handler(state):
            calls.append(1)
            return NodeResult(status="tool_error" if len(calls) == 1 else "completed")
        executor = NodeExecutor()
        result, attempts = executor.execute(
            handler, RunState(), NodePolicy(max_attempts=2, retry_backoff_sec=0.01),
        )
        self.assertEqual(attempts, 2); self.assertEqual(len(calls), 2); self.assertEqual(result.status, "completed")
        self.assertEqual(executor.retry_details[0]["reason"], "tool_error")
        self.assertEqual(executor.retry_details[0]["backoffMs"], 10)

    def test_retry_backoff_is_interruptible_by_cancel(self):
        cancelled = False

        def handler(_state):
            return NodeResult(status="tool_error")

        def is_cancelled():
            return cancelled

        executor = NodeExecutor(cancel_requested=is_cancelled)
        def cancel():
            nonlocal cancelled
            cancelled = True
        timer = Timer(0.02, cancel)
        timer.start()
        try:
            with self.assertRaisesRegex(RuntimeError, "cancelled"):
                executor.execute(
                    handler, RunState(),
                    NodePolicy(max_attempts=2, retry_backoff_sec=0.5),
                )
        finally:
            timer.join(1)

    def test_timeout_is_node_level(self):
        def handler(state):
            import time; time.sleep(0.05); return NodeResult()
        with self.assertRaises(NodeTimedOut):
            NodeExecutor().execute(handler, RunState(), NodePolicy(timeout_sec=0.01))

    def test_execution_environment_is_replaceable(self):
        class FakeEnvironment:
            id = "fake-sandbox"
            version = "v2"

            def run(self, handler, state, timeout_sec):
                return handler(state)

        result, attempts = NodeExecutor(environment=FakeEnvironment()).execute(
            lambda _state: NodeResult({"environment": "fake"}), RunState(), NodePolicy()
        )
        self.assertEqual(attempts, 1)
        self.assertEqual(result.state_patch["environment"], "fake")

    def test_cancel_is_checked_after_environment_returns(self):
        cancelled = False

        class FakeEnvironment:
            def run(self, handler, state, timeout_sec):
                nonlocal cancelled
                result = handler(state)
                cancelled = True
                return result

        executor = NodeExecutor(cancel_requested=lambda: cancelled, environment=FakeEnvironment())
        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            executor.execute(lambda _state: NodeResult(), RunState(), NodePolicy())

    def test_node_heartbeat_is_emitted_while_handler_runs(self):
        events = []

        def handler(_state):
            time.sleep(0.04)
            return NodeResult()

        NodeExecutor().execute(
            handler,
            RunState(),
            NodePolicy(heartbeat_interval_sec=0.01),
            emit_event=events.append,
            workflow_id="research",
            node_id="fanout_analysts",
        )
        self.assertTrue(events)
        self.assertEqual(events[0].event, "workflow.node.heartbeat")
        self.assertEqual(events[0].payload["node"], "fanout_analysts")

    def test_resume_attempt_offset_preserves_total_budget(self):
        calls = []
        def handler(_state):
            calls.append(1)
            return NodeResult(status="tool_error")
        executor = NodeExecutor()
        result, attempt = executor.execute(handler, RunState(), NodePolicy(max_attempts=3), attempt_offset=2)
        self.assertEqual(len(calls), 1)
        self.assertEqual(attempt, 3)
        self.assertEqual(result.status, "tool_error")

    def test_process_environment_hard_kills_timed_out_node(self):
        with self.assertRaises(NodeTimedOut):
            NodeExecutor(environment=ProcessExecutionEnvironment()).execute(
                isolated_sleep, RunState(), NodePolicy(timeout_sec=0.05)
            )

    def test_process_environment_hard_cancels_before_timeout(self):
        cancelled = Event()
        timer = Timer(0.05, cancelled.set)
        started = time.monotonic()
        timer.start()
        try:
            with self.assertRaisesRegex(RuntimeError, "cancelled"):
                NodeExecutor(
                    environment=ProcessExecutionEnvironment(),
                    cancel_requested=cancelled.is_set,
                ).execute(
                    isolated_sleep, RunState(), NodePolicy(timeout_sec=5),
                )
        finally:
            timer.join(1)
        self.assertLess(time.monotonic() - started, 1.5)

    def test_policy_rejects_missing_hard_environment_capability(self):
        # Explicit cooperative env + hard requirement must fail-closed, never degrade.
        executor = NodeExecutor()
        with self.assertRaisesRegex(Exception, "lacks hard-timeout"):
            executor.execute(lambda _state: NodeResult(), RunState(),
                             NodePolicy(requires_hard_timeout=True,
                                        execution_environment="local"))
        with self.assertRaisesRegex(Exception, "lacks hard-cancel"):
            executor.execute(lambda _state: NodeResult(), RunState(),
                             NodePolicy(requires_hard_cancel=True,
                                        execution_environment="local"))

    def test_policy_accepts_hard_capabilities_in_isolated_environment(self):
        executor = NodeExecutor(environment=ProcessExecutionEnvironment())
        result, attempt = executor.execute(completed_node, RunState(),
                                            NodePolicy(requires_hard_timeout=True,
                                                       requires_hard_cancel=True))
        self.assertEqual((result.status, attempt), ("completed", 1))

    def test_requires_hard_cancel_auto_wires_isolated_environment(self):
        # Default local env is cooperative; hard-cancel policy promotes to process.
        result, attempt = NodeExecutor().execute(
            completed_node, RunState(),
            NodePolicy(requires_hard_cancel=True, requires_hard_timeout=True),
        )
        self.assertEqual((result.status, attempt), ("completed", 1))

    def test_process_environment_timeout_fences_child_dead(self):
        from lumavest.agent_runtime.execution import ProcessExecutionEnvironment as Env
        env = Env()
        with self.assertRaisesRegex(Exception, "timeout"):
            env.run(isolated_sleep, RunState(), 0.05)
        # Hard-stop must complete without leaving a hung child; covered by join fencing.

    def test_node_policy_can_select_isolated_environment(self):
        result, attempt = NodeExecutor().execute(
            completed_node, RunState(), NodePolicy(execution_environment="isolated-process")
        )
        self.assertEqual((result.status, attempt), ("completed", 1))

    def test_async_environment_exposes_task_handle_lifecycle(self):
        environment = InMemoryAsyncExecutionEnvironment()
        task = environment.submit(completed_node, RunState(), 1)
        for _ in range(20):
            current = environment.poll(task.task_id)
            if current.status == "completed":
                break
        self.assertEqual(current.status, "completed")
        self.assertIsInstance(current.result, NodeResult)

    def test_async_task_recovery_polls_existing_handle_without_resubmit(self):
        environment = InMemoryAsyncExecutionEnvironment()
        task = environment.submit(completed_node, RunState(), 1)
        checkpoint = {"task_id": task.task_id, "environment_id": environment.id}
        recovered = recover_execution_task(environment, checkpoint)
        self.assertEqual(recovered.task_id, task.task_id)
        with self.assertRaisesRegex(ValueError, "environment mismatch"):
            recover_execution_task(environment, {"task_id": task.task_id, "environment_id": "other"})

    def test_async_task_cancel_is_idempotent_after_completion(self):
        environment = InMemoryAsyncExecutionEnvironment()
        task = environment.submit(completed_node, RunState(), 1)
        for _ in range(20):
            if environment.poll(task.task_id).status == "completed":
                break
        cancelled = cancel_execution_task(environment, {"task_id": task.task_id})
        self.assertEqual(cancelled.status, "completed")

    def test_unknown_task_is_recovered_as_lost_without_resubmit(self):
        environment = InMemoryAsyncExecutionEnvironment()
        recovered = recover_execution_task(
            environment, {"task_id": "missing", "environment_id": environment.id}
        )
        self.assertEqual(recovered.status, "lost")

    def test_async_coordinator_persists_and_emits_task_lifecycle(self):
        environment = InMemoryAsyncExecutionEnvironment()
        checkpoints, events = [], []
        coordinator = AsyncTaskCoordinator(
            environment, save_checkpoint=checkpoints.append,
            emit_event=lambda name, payload: events.append((name, payload)),
        )
        task = coordinator.submit(completed_node, RunState(), 1)
        checkpoint = checkpoints[-1]
        for _ in range(20):
            current = coordinator.poll(checkpoint)
            if current.status == "completed":
                break
        self.assertEqual(events[0][0], "execution.submitted")
        self.assertEqual(events[-1][0], "execution.completed")
        self.assertEqual(checkpoint["task_id"], task.task_id)

    def test_sqlite_async_environment_recovers_terminal_task_across_instances(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = f"{directory}/tasks.db"
            first = SqliteAsyncExecutionEnvironment(db_path)
            spec = {"operation": "workflow.node", "workflow": "research", "node": "evidence",
                    "runId": "run-1", "graphVersion": "1"}
            task = first.submit(completed_node, RunState(), 1, spec)
            for _ in range(20):
                current = first.poll(task.task_id)
                if current.status == "completed":
                    break
            second = SqliteAsyncExecutionEnvironment(db_path)
            recovered = second.poll(task.task_id)
            self.assertEqual(recovered.status, "completed")
            self.assertIsInstance(recovered.result, NodeResult)
            self.assertEqual(recovered.result.status, "completed")
            self.assertEqual(recovered.task_spec, {"version": "1", **spec})

    def test_sqlite_async_environment_restores_node_result_events(self):
        with tempfile.TemporaryDirectory() as directory:
            env = SqliteAsyncExecutionEnvironment(f"{directory}/tasks.db")
            result = NodeResult(events=[AgentEvent("worker.progress", {"step": 1})])
            task = env.submit(lambda _state: result, RunState(), 1)
            for _ in range(20):
                current = env.poll(task.task_id)
                if current.status == "completed":
                    break
            recovered = SqliteAsyncExecutionEnvironment(f"{directory}/tasks.db").poll(task.task_id)
            self.assertEqual(recovered.result.events[0].event, "worker.progress")

    def test_sqlite_async_environment_marks_running_task_lost_after_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = f"{directory}/tasks.db"
            first = SqliteAsyncExecutionEnvironment(db_path, lease_sec=0.01)
            task = first.submit(isolated_sleep, RunState(), 5)
            second = SqliteAsyncExecutionEnvironment(db_path)
            time.sleep(0.02)
            recovered = second.poll(task.task_id)
            self.assertEqual(recovered.status, "lost")
            time.sleep(0.02)
            self.assertEqual(second.poll(task.task_id).status, "lost")

    def test_sqlite_async_poll_fences_expired_local_lease_before_future_result(self):
        with tempfile.TemporaryDirectory() as directory:
            env = SqliteAsyncExecutionEnvironment(f"{directory}/tasks.db", lease_sec=0.01)
            task = env.submit(isolated_sleep, RunState(), 5)
            time.sleep(0.02)
            recovered = env.poll(task.task_id)
            self.assertEqual(recovered.status, "lost")
            self.assertEqual(recovered.worker_id, "recovery")

    def test_sqlite_takeover_fences_late_local_future_result(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = f"{directory}/tasks.db"
            release = Event()
            finished = Event()

            def late_node(_state):
                release.wait(1)
                finished.set()
                return NodeResult({"source": "old-worker"})

            first = SqliteAsyncExecutionEnvironment(db_path, lease_sec=0.01)
            task = first.submit(late_node, RunState(), 5)
            old_lease = task.lease_id
            time.sleep(0.02)
            second = SqliteAsyncExecutionEnvironment(db_path)
            takeover = second.claim(task.task_id, "worker-new", lease_sec=1)
            self.assertEqual((takeover.status, takeover.worker_id), ("running", "worker-new"))

            release.set()
            self.assertTrue(finished.wait(1))
            observed = first.poll(task.task_id)
            self.assertEqual((observed.status, observed.worker_id), ("running", "worker-new"))
            durable = second.poll(task.task_id)
            self.assertEqual((durable.status, durable.worker_id), ("running", "worker-new"))
            with self.assertRaisesRegex(RuntimeError, "lease"):
                first.complete(task.task_id, "unclaimed", old_lease, {"source": "stale"})

    def test_sqlite_persisted_timeout_uses_wall_clock(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = f"{directory}/tasks.db"
            with patch("lumavest.agent_runtime.execution.time.monotonic", return_value=0):
                environment = QueuedSqliteAsyncExecutionEnvironment(db_path)
                task = environment.submit(lambda _state: NodeResult(), RunState(), 0.01)
            time.sleep(0.03)
            with patch("lumavest.agent_runtime.execution.time.monotonic", return_value=0):
                recovered = SqliteAsyncExecutionEnvironment(db_path).poll(task.task_id)
            self.assertEqual(recovered.status, "timed_out")

    def test_async_coordinator_reconciles_expired_leases_once(self):
        with tempfile.TemporaryDirectory() as directory:
            env = SqliteAsyncExecutionEnvironment(f"{directory}/tasks.db", lease_sec=0.01)
            task = env.submit(isolated_sleep, RunState(), 5)
            time.sleep(0.02)
            coordinator = AsyncTaskCoordinator(env)
            lost = coordinator.reconcile_expired_leases()
            self.assertEqual([item.task_id for item in lost], [task.task_id])
            self.assertEqual(coordinator.reconcile_expired_leases(), [])

    def test_durable_worker_uses_lease_for_terminal_write(self):
        with tempfile.TemporaryDirectory() as directory:
            env = SqliteAsyncExecutionEnvironment(f"{directory}/tasks.db", lease_sec=1)
            task = env.submit(isolated_sleep, RunState(), 5)
            worker = DurableTaskWorker(env, worker_id="remote-1", lease_sec=1)
            claimed = worker.claim(task.task_id)
            self.assertEqual(claimed.worker_id, "remote-1")
            worker.heartbeat(claimed)
            completed = worker.complete(claimed, {"ok": True})
            self.assertEqual(completed.status, "completed")
            with self.assertRaisesRegex(RuntimeError, "lease"):
                DurableTaskWorker(env, worker_id="remote-2").fail(
                    ExecutionTask(task.task_id, env.id, lease_id=claimed.lease_id,
                    worker_id="remote-2"), "stale worker"
                )

    def test_worker_settlement_is_idempotent_but_rejects_conflicting_terminal_state(self):
        with tempfile.TemporaryDirectory() as directory:
            env = SqliteAsyncExecutionEnvironment(f"{directory}/tasks.db", lease_sec=1)
            task = env.submit(isolated_sleep, RunState(), 5)
            claimed = env.claim(task.task_id, "remote-1", lease_sec=1)
            first = env.complete(task.task_id, "remote-1", claimed.lease_id, {"ok": True})
            duplicate = env.complete(task.task_id, "remote-1", claimed.lease_id, {"ignored": True})

            self.assertEqual(duplicate.status, "completed")
            self.assertEqual(duplicate.revision, first.revision)
            with self.assertRaisesRegex(RuntimeError, "already settled"):
                env.fail(task.task_id, "remote-1", claimed.lease_id, "conflict")

    def test_worker_settlement_rejects_expired_lease_before_reaper(self):
        with tempfile.TemporaryDirectory() as directory:
            env = SqliteAsyncExecutionEnvironment(f"{directory}/tasks.db", lease_sec=0.01)
            task = env.submit(isolated_sleep, RunState(), 5)
            claimed = env.claim(task.task_id, "remote-1", lease_sec=0.01)
            time.sleep(0.02)

            with self.assertRaisesRegex(RuntimeError, "lease expired"):
                env.complete(task.task_id, "remote-1", claimed.lease_id, {"ok": True})

    def test_http_durable_worker_uses_stable_task_api_contract(self):
        requests = []
        payloads = [
            {"task_id": "t1", "environment_id": "sqlite-async", "status": "running",
             "lease_id": "lease-1", "worker_id": "remote-http"},
            {"task_id": "t1", "environment_id": "sqlite-async", "status": "running",
             "lease_id": "lease-1", "worker_id": "remote-http"},
            {"task_id": "t1", "environment_id": "sqlite-async", "status": "completed",
             "lease_id": "lease-1", "worker_id": "remote-http", "result": {"ok": True}},
        ]

        class Response:
            status = 200
            def __init__(self, payload): self.payload = payload
            def read(self):
                import json
                return json.dumps(self.payload).encode("utf-8")
            def close(self): pass

        def opener(request, timeout):
            requests.append((request, timeout))
            return Response(payloads.pop(0))

        worker = HttpDurableTaskWorker(
            "https://worker.example/api", worker_id="remote-http", bearer_token="secret",
            opener=opener,
        )
        task = worker.claim("t1")
        worker.heartbeat(task)
        completed = worker.complete(task, {"ok": True})
        self.assertEqual(completed.status, "completed")
        self.assertEqual([item[0].full_url for item in requests], [
            "https://worker.example/api/execution/tasks/t1/claim",
            "https://worker.example/api/execution/tasks/t1/heartbeat",
            "https://worker.example/api/execution/tasks/t1/complete",
        ])
        self.assertEqual(requests[0][0].headers["Authorization"], "Bearer secret")

    def test_http_worker_runner_dispatches_only_registered_workflow_node(self):
        requests = []
        spec = {"version": "1", "operation": "workflow.node", "workflow": "research",
                "node": "evidence", "runId": "run-1", "graphVersion": "1"}
        task = {"task_id": "t1", "environment_id": "sqlite-async", "status": "running",
                "lease_id": "lease-1", "worker_id": "remote-http", "run_id": "run-1",
                "task_spec": spec}
        payloads = [
            task,
            {"task": task, "graphVersion": "1", "runState": {
                "values": {"run_id": "run-1"}, "activeWorkflow": "research",
                "currentNode": "evidence", "status": "awaiting_execution",
            }},
            {**task, "status": "completed", "result": {"state_patch": {"ok": True}}},
        ]

        class Response:
            status = 200
            def __init__(self, payload): self.payload = payload
            def read(self):
                import json
                return json.dumps(self.payload).encode("utf-8")
            def close(self): pass

        def opener(request, timeout):
            requests.append(request)
            return Response(payloads.pop(0))

        worker = HttpDurableTaskWorker("https://worker.example/api", worker_id="remote-http", opener=opener)
        operations = WorkerOperationRegistry()
        operations.register_workflow_node("research", "evidence", lambda _state: NodeResult({"ok": True}))
        completed = HttpWorkerRunner(worker, operations).execute("t1")
        self.assertEqual(completed.status, "completed")
        self.assertEqual([request.full_url for request in requests], [
            "https://worker.example/api/execution/tasks/t1/claim",
            "https://worker.example/api/execution/tasks/t1/dispatch",
            "https://worker.example/api/execution/tasks/t1/complete",
        ])

    def test_http_worker_runner_claims_and_executes_next_queued_task(self):
        requests = []
        spec = {"version": "1", "operation": "workflow.node", "workflow": "research",
                "node": "evidence", "runId": "run-1", "graphVersion": "1"}
        task = {"task_id": "t1", "environment_id": "sqlite-queued", "status": "running",
                "lease_id": "lease-1", "worker_id": "remote-http", "run_id": "run-1",
                "task_spec": spec}
        payloads = [
            task,
            {"task": task, "graphVersion": "1", "runState": {
                "values": {"run_id": "run-1"}, "activeWorkflow": "research",
                "currentNode": "evidence", "status": "awaiting_execution",
            }},
            {**task, "status": "completed", "result": {"state_patch": {"ok": True}}},
        ]

        class Response:
            status = 200
            def __init__(self, payload): self.payload = payload
            def read(self):
                import json
                return json.dumps(self.payload).encode("utf-8")
            def close(self): pass

        def opener(request, timeout):
            requests.append(request)
            return Response(payloads.pop(0))

        worker = HttpDurableTaskWorker("https://worker.example/api", worker_id="remote-http", opener=opener)
        operations = WorkerOperationRegistry()
        operations.register_workflow_node("research", "evidence", lambda _state: NodeResult({"ok": True}))
        self.assertEqual(HttpWorkerRunner(worker, operations).run_once().status, "completed")
        self.assertEqual([request.full_url for request in requests], [
            "https://worker.example/api/execution/claim-next",
            "https://worker.example/api/execution/tasks/t1/dispatch",
            "https://worker.example/api/execution/tasks/t1/complete",
        ])

    def test_http_worker_runner_renews_lease_during_long_node(self):
        import time
        requests = []
        spec = {"version": "1", "operation": "workflow.node", "workflow": "research",
                "node": "evidence", "runId": "run-1", "graphVersion": "1"}
        task = {"task_id": "t1", "environment_id": "sqlite-queued", "status": "running",
                "lease_id": "lease-1", "worker_id": "remote-http", "run_id": "run-1",
                "task_spec": spec}
        dispatch = {"task": task, "graphVersion": "1", "runState": {
            "values": {"run_id": "run-1"}, "activeWorkflow": "research",
            "currentNode": "evidence", "status": "awaiting_execution",
        }}
        class Response:
            status = 200
            def __init__(self, payload): self.payload = payload
            def read(self):
                import json
                return json.dumps(self.payload).encode("utf-8")
            def close(self): pass

        def opener(request, timeout):
            requests.append(request)
            if request.full_url.endswith("/claim-next"):
                return Response(task)
            if request.full_url.endswith("/dispatch"):
                return Response(dispatch)
            if request.full_url.endswith("/complete"):
                return Response({**task, "status": "completed"})
            return Response(task)

        worker = HttpDurableTaskWorker(
            "https://worker.example/api", worker_id="remote-http", lease_sec=0.03,
            opener=opener,
        )
        operations = WorkerOperationRegistry()
        def slow_node(_state):
            time.sleep(0.06)
            return NodeResult({"ok": True})
        operations.register_workflow_node("research", "evidence", slow_node)
        self.assertEqual(HttpWorkerRunner(worker, operations).run_once().status, "completed")
        self.assertTrue(any(request.full_url.endswith("/execution/tasks/t1/heartbeat")
                            for request in requests))

    def test_http_worker_runner_does_not_complete_after_remote_cancel(self):
        import time
        requests = []
        task = {"task_id": "t1", "environment_id": "sqlite-queued", "status": "running",
                "lease_id": "lease-1", "worker_id": "remote-http", "run_id": "run-1",
                "task_spec": {"version": "1", "operation": "workflow.node", "workflow": "research",
                               "node": "evidence", "runId": "run-1", "graphVersion": "1"}}
        dispatch = {"task": task, "graphVersion": "1", "runState": {
            "values": {"run_id": "run-1"}, "activeWorkflow": "research",
            "currentNode": "evidence", "status": "awaiting_execution",
        }}

        class Response:
            status = 200
            def __init__(self, payload): self.payload = payload
            def read(self):
                import json
                return json.dumps(self.payload).encode("utf-8")
            def close(self): pass

        def opener(request, timeout):
            requests.append(request)
            if request.full_url.endswith("/claim-next"): return Response(task)
            if request.full_url.endswith("/dispatch"): return Response(dispatch)
            if request.full_url.endswith("/heartbeat"): return Response({**task, "status": "cancelled"})
            if request.full_url.endswith("/fail"): return Response({**task, "status": "cancelled"})
            return Response({**task, "status": "completed"})

        worker = HttpDurableTaskWorker("https://worker.example/api", worker_id="remote-http",
                                       lease_sec=0.03, opener=opener)
        operations = WorkerOperationRegistry()
        operations.register_workflow_node("research", "evidence",
                                           lambda _state: (time.sleep(0.05) or NodeResult()))
        with self.assertRaisesRegex(RuntimeError, "became cancelled"):
            HttpWorkerRunner(worker, operations).run_once()
        self.assertFalse(any(request.full_url.endswith("/complete") for request in requests))

    def test_queued_sqlite_environment_defers_execution_until_worker_claims(self):
        with tempfile.TemporaryDirectory() as directory:
            calls = []
            env = QueuedSqliteAsyncExecutionEnvironment(f"{directory}/tasks.db")
            spec = {"operation": "workflow.node", "workflow": "research", "node": "evidence",
                    "runId": "run-1", "graphVersion": "1"}
            task = env.submit(lambda _state: calls.append("local"), RunState(values={"run_id": "run-1"}), 1, spec)
            self.assertEqual((task.status, calls), ("pending", []))
            claimed = env.claim_next("remote-1", environment_id=env.id)
            self.assertEqual((claimed.status, claimed.worker_id), ("running", "remote-1"))
            self.assertEqual(calls, [])
            self.assertEqual(env.complete(claimed.task_id, "remote-1", claimed.lease_id, NodeResult()).status,
                             "completed")

    def test_sqlite_environment_reaps_expired_leases(self):
        with tempfile.TemporaryDirectory() as directory:
            env = SqliteAsyncExecutionEnvironment(f"{directory}/tasks.db", lease_sec=0.01)
            task = env.submit(isolated_sleep, RunState(), 5)
            time.sleep(0.02)
            lost = env.reap_expired_leases()
            self.assertEqual([item.task_id for item in lost], [task.task_id])
            self.assertEqual(env.poll(task.task_id).status, "lost")

    def test_sqlite_task_persists_run_id_for_background_resume(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = f"{directory}/tasks.db"
            env = SqliteAsyncExecutionEnvironment(db_path, lease_sec=1)
            task = env.submit(completed_node, RunState(values={"run_id": "run-42"}), 1)
            restored = SqliteAsyncExecutionEnvironment(db_path).poll(task.task_id)
            self.assertEqual(restored.run_id, "run-42")

if __name__ == "__main__": unittest.main()
