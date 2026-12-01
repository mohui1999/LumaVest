import json
import multiprocessing
import threading
import tempfile
import unittest
from pathlib import Path
from io import StringIO
from unittest.mock import patch

from lumavest.app_server import (
    AppServer as _AppServer,
    Envelope,
    InMemoryProtocolStore,
    JsonlConnection,
    LegacyCommandAdapter,
    ProtocolError,
    RuntimeController,
    SqliteProtocolStore,
    decode_line,
)


def _test_intent_stage(_payload):
    return {"capability": "research", "route": "test"}


def AppServer(*args, **kwargs):
    """Keep runtime-bridge protocol tests explicit about server classification."""
    if kwargs.get("runtime_controller") is not None:
        kwargs.setdefault("intent_stage", _test_intent_stage)
    return _AppServer(*args, **kwargs)


def _claim_command_in_process(db_path, command_id, owner_id, timeout_sec, ready):
    store = SqliteProtocolStore(db_path, command_claim_timeout_sec=timeout_sec)
    state, _ = store.claim_command(command_id, owner_id)
    ready.put(state)
    if state == "claimed":
        from time import sleep
        sleep(timeout_sec * 2)


def _claim_run_lease_in_process(db_path, run_id, worker_id, lease_sec, result):
    store = SqliteProtocolStore(db_path)
    result.put(store.claim_run_lease(run_id, worker_id, lease_sec))


def _append_events_in_process(db_path, task_id, worker_id, count, result):
    store = SqliteProtocolStore(db_path)
    sequences = []
    for index in range(count):
        event = store.append_event(
            task_id,
            "node.progress",
            {"worker": worker_id, "index": index},
        )
        sequences.append(event.sequence)
    result.put(sequences)


class AppServerTests(unittest.TestCase):
    def setUp(self):
        self.server = AppServer(InMemoryProtocolStore())
        self.session_id = self._open_session()

    def _open_session(self):
        messages = self.server.handle(
            Envelope.make_command("session.open", {"title": "研究测试", "workspaceId": "test"}).to_dict()
        )
        self.assertEqual(messages[0]["messageType"], "ack")
        return messages[0]["payload"]["session"]["sessionId"]

    def _submit_task(self):
        messages = self.server.handle(
            Envelope.make_command(
                "task.submit",
                {"text": "分析 AAPL 风险", "capability": "analyze"},
                session_id=self.session_id,
            ).to_dict()
        )
        self.assertEqual(messages[0]["payload"]["status"], "accepted")
        return messages[0]["payload"]["task"]["taskId"], messages

    def test_initialize_negotiates_capabilities(self):
        messages = self.server.handle(
            Envelope.make_command(
                "initialize",
                {"capabilities": {"resume": True, "approval": True}},
            ).to_dict()
        )
        self.assertEqual(messages[0]["payload"]["status"], "ready")
        self.assertIn("task.submit", messages[0]["payload"]["capabilities"]["commands"])
        self.assertEqual(
            messages[0]["payload"]["clientCapabilitiesAccepted"], ["approval", "resume"]
        )

    def test_initialize_rejects_unsupported_client_capabilities(self):
        messages = self.server.handle(
            Envelope.make_command(
                "initialize",
                {"capabilities": {"resume": True, "futureFeature": True, "disabled": False}},
            ).to_dict()
        )
        payload = messages[0]["payload"]
        self.assertEqual(payload["clientCapabilitiesAccepted"], ["resume"])
        self.assertEqual(payload["clientCapabilitiesRejected"], ["futureFeature"])

    def test_health_exposes_non_sensitive_store_gauges(self):
        task_id, _ = self._submit_task()
        health = self.server.health()
        self.assertTrue(health["ok"])
        self.assertEqual(health["store"]["sessions"], 1)
        self.assertEqual(health["store"]["tasks"], 1)
        self.assertEqual(health["store"]["events"], 1)
        self.assertEqual(health["store"]["pendingRequests"], 0)
        self.assertEqual(health["store"]["taskStatusCounts"], {"accepted": 1})
        self.assertNotIn(task_id, health["store"])

    def test_task_submit_emits_ordered_event(self):
        task_id, messages = self._submit_task()

        self.assertEqual(messages[1]["messageType"], "event")
        self.assertEqual(messages[1]["eventType"], "task.accepted")
        self.assertEqual(messages[1]["taskId"], task_id)
        self.assertEqual(messages[1]["sequence"], 1)

    def test_duplicate_command_returns_same_result(self):
        command = Envelope.make_command(
            "task.submit",
            {"text": "只创建一次"},
            command_id="cmd-deduplicated",
            session_id=self.session_id,
        )
        first = self.server.handle(command)
        second = self.server.handle(command.to_dict())

        self.assertEqual(first, second)

    def test_concurrent_duplicate_command_cannot_create_two_tasks(self):
        command = Envelope.make_command(
            "task.submit",
            {"text": "并发只执行一次"},
            command_id="concurrent-submit",
            session_id=self.session_id,
        )
        responses = []
        threads = [
            threading.Thread(
                target=lambda: responses.append(self.server.handle(command.to_dict())),
            )
            for _ in range(2)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(1)
        self.assertEqual(len(responses), 2)
        self.assertEqual(len(self.server.store.list_tasks(self.session_id)), 1)
        self.assertEqual(responses[0][0]["taskId"], responses[1][0]["taskId"])
        self.assertEqual(len(self.server.store.tasks), 1)

    def test_task_submit_replay_reuses_stable_task_after_dispatch_crash(self):
        envelope = Envelope.make_command(
            "task.submit", {"text": "dispatch crash recovery"}, session_id=self.session_id,
        )
        first = self.server._dispatch(envelope)
        second = self.server._dispatch(envelope)
        tasks = self.server.store.list_tasks(self.session_id)
        self.assertEqual(len(tasks), 1)
        self.assertEqual(first[0].payload["task"]["taskId"], second[0].payload["task"]["taskId"])
        accepted_events = [
            event for event in self.server.store.replay_events(tasks[0].task_id)
            if event.event_type == "task.accepted"
        ]
        self.assertEqual(len(accepted_events), 1)

    def test_inmemory_command_claim_can_be_recovered_after_timeout(self):
        from time import sleep

        store = InMemoryProtocolStore(command_claim_timeout_sec=0.01)
        self.assertEqual(store.claim_command("crashed-command", "worker-a")[0], "claimed")
        sleep(0.03)
        self.assertEqual(store.claim_command("crashed-command", "worker-b")[0], "claimed")

    def test_session_archive_resume_and_clone_are_safe(self):
        task_id, _ = self._submit_task()
        archived = self.server.handle(
            Envelope.make_command(
                "session.archive", session_id=self.session_id,
            ).to_dict()
        )
        self.assertEqual(archived[0]["payload"]["session"]["status"], "archived")
        rejected = self.server.handle(
            Envelope.make_command(
                "task.submit", {"text": "归档后不应创建"}, session_id=self.session_id,
            ).to_dict()
        )
        self.assertEqual(rejected[0]["payload"]["status"], "rejected")

        resumed = self.server.handle(
            Envelope.make_command("session.resume", session_id=self.session_id).to_dict()
        )
        self.assertEqual(resumed[0]["payload"]["session"]["status"], "active")
        cloned = self.server.handle(
            Envelope.make_command(
                "session.clone",
                {"title": "研究分支"},
                session_id=self.session_id,
            ).to_dict()
        )
        clone_session = cloned[0]["payload"]["session"]
        clone_tasks = cloned[0]["payload"]["tasks"]
        self.assertNotEqual(clone_session["sessionId"], self.session_id)
        self.assertEqual(clone_session["metadata"]["clonedFromSessionId"], self.session_id)
        self.assertEqual(len(clone_tasks), 1)
        self.assertEqual(clone_tasks[0]["status"], "cloned")
        self.assertIsNone(clone_tasks[0]["runId"])
        self.assertEqual(clone_tasks[0]["input"]["clonedFromTaskId"], task_id)
        self.assertEqual(
            self.server.store.replay_events(clone_tasks[0]["taskId"])[0].event_type,
            "task.cloned",
        )

    def test_event_replay_uses_cursor(self):
        task_id, _ = self._submit_task()
        self.server.handle(
            Envelope.make_command(
                "task.steer",
                {"instruction": "补充估值风险"},
                session_id=self.session_id,
                task_id=task_id,
            ).to_dict()
        )

        replay = self.server.handle(
            Envelope.make_command(
                "task.events.replay",
                {"afterSequence": 1},
                session_id=self.session_id,
                task_id=task_id,
            ).to_dict()
        )
        self.assertEqual(replay[0]["payload"]["count"], 1)
        self.assertEqual(replay[1]["eventType"], "task.steered")
        self.assertEqual(replay[1]["sequence"], 2)

    def test_server_request_round_trip_is_idempotent(self):
        task_id, _ = self._submit_task()
        request_messages = self.server.request_approval(
            session_id=self.session_id,
            task_id=task_id,
            action_id="action-1",
            permission="portfolio.write",
            reason="写入模拟组合",
        )
        request = request_messages[1]
        self.assertEqual(request["messageType"], "server_request")

        response = Envelope.make_command(
            "approval.respond",
            {
                "requestId": request["requestId"],
                "decision": "approved",
            },
            command_id="cmd-approval",
            session_id=self.session_id,
            task_id=task_id,
        )
        first = self.server.handle(response)
        second = self.server.handle(response.to_dict())

        self.assertEqual(first, second)
        self.assertEqual(first[1]["eventType"], "approval.resolved")
        self.assertEqual(first[1]["payload"]["decision"], "approved")

    def test_runtime_approval_is_projected_to_server_request(self):
        task_id, _ = self._submit_task()
        messages = self.server.record_runtime_event(
            task_id,
            "approval.request",
            {
                "approvalId": "approval:runtime:1",
                "actionId": "action-runtime-1",
                "tool": "portfolio.write",
                "permission": "write",
                "reason": "写入模拟组合",
            },
        )
        self.assertEqual(messages[0]["eventType"], "approval.requested")
        self.assertEqual(messages[1]["messageType"], "server_request")
        request_id = messages[1]["requestId"]
        response = self.server.handle(
            Envelope.make_command(
                "approval.respond",
                {"requestId": request_id, "decision": "rejected", "reason": "稍后处理"},
                session_id=self.session_id,
                task_id=task_id,
            ).to_dict()
        )
        self.assertEqual(response[0]["payload"]["request"]["status"], "resolved")
        self.assertEqual(self.server.store.get_pending_request(request_id).status, "resolved")

    def test_invalid_command_returns_structured_error(self):
        messages = self.server.handle(
            Envelope.make_command(
                "unknown.command",
                session_id=self.session_id,
            ).to_dict()
        )
        self.assertEqual(messages[0]["payload"]["status"], "rejected")
        self.assertEqual(messages[0]["error"]["code"], "invalid_request")


    def test_runtime_event_source_sequence_is_idempotent(self):
        task_id, _ = self._submit_task()
        first = self.server.record_runtime_event(
            task_id, "node.started", {"node": "research", "sequence": 7}
        )
        duplicate = self.server.record_runtime_event(
            task_id, "node.started", {"node": "research", "sequence": 7}
        )
        events = self.server.store.replay_events(task_id)
        self.assertEqual(first[0]["sequence"], duplicate[0]["sequence"])
        self.assertEqual([event.event_type for event in events], [
            "task.accepted", "node.started",
        ])

    def test_late_runtime_terminal_event_cannot_overwrite_cancelled_task(self):
        submit = self.server.handle(
            Envelope.make_command(
                "task.submit", {"text": "迟到终态", "runId": "run-late-terminal"},
                session_id=self.session_id,
            ).to_dict()
        )
        task_id = submit[0]["taskId"]
        self.server.handle(
            Envelope.make_command(
                "task.interrupt", {"reason": "用户停止"},
                session_id=self.session_id, task_id=task_id,
            ).to_dict()
        )
        self.server.record_runtime_event(task_id, "run.end", {"status": "completed"})
        self.assertEqual(self.server.store.get_task(task_id).status, "cancelled")
        self.assertEqual(
            self.server.store.get_run_attempt("run-late-terminal")["status"],
            "cancelled",
        )

    def test_approval_resume_failure_keeps_request_recoverable(self):
        class FailingResumeController:
            def start(self, task, **_kwargs):
                class Handle:
                    run_id = task.run_id or "run-approval-failure"
                    status = "running"
                    done = False
                return Handle()

            def resume(self, *_args, **_kwargs):
                raise RuntimeError("worker unavailable")

        server = AppServer(
            InMemoryProtocolStore(),
            runtime_controller=FailingResumeController(),
            approval_resolver=lambda *_args: None,
        )
        session_id = server.handle(
            Envelope.make_command("session.open").to_dict()
        )[0]["payload"]["session"]["sessionId"]
        task_id = server.handle(
            Envelope.make_command(
                "task.submit", {"text": "等待审批", "runId": "run-approval-failure"},
                session_id=session_id,
            ).to_dict()
        )[0]["taskId"]
        request = server.request_runtime_approval(task_id, {
            "approvalId": "approval-failure",
            "actionId": "action-failure",
            "reason": "需要确认",
        })
        request_id = request[1]["requestId"]
        response = server.handle(
            Envelope.make_command(
                "approval.respond",
                {"requestId": request_id, "decision": "approved"},
                session_id=session_id, task_id=task_id,
            ).to_dict()
        )
        self.assertEqual(response[0]["error"]["code"], "invalid_request")
        self.assertEqual(server.store.get_pending_request(request_id).status, "resuming")
        self.assertEqual(server.store.get_task(task_id).status, "resume_blocked")

    def test_runtime_reconciler_resumes_orphaned_task_after_restart(self):
        server = AppServer(InMemoryProtocolStore())
        session_id = server.handle(
            Envelope.make_command("session.open").to_dict()
        )[0]["payload"]["session"]["sessionId"]
        task_id = server.handle(
            Envelope.make_command(
                "task.submit", {"text": "重启恢复", "runId": "run-reconcile"},
                session_id=session_id,
            ).to_dict()
        )[0]["taskId"]

        def stream(_query, **_kwargs):
            yield "run.end", {"runId": "run-reconcile", "status": "completed"}

        server.runtime_controller = RuntimeController(stream)
        self.assertEqual(
            server.reconcile_runtime_tasks(),
            [{"taskId": task_id, "status": "resume_required", "runId": "run-reconcile"}],
        )
        outcomes = server.reconcile_runtime_tasks(resume_orphans=True)
        self.assertEqual(outcomes[0]["status"], "resumed")
        self.assertTrue(server.runtime_controller.wait(task_id, 1))
        self.assertEqual(server.store.get_task(task_id).status, "completed")

    def test_inmemory_run_lease_is_exclusive_and_releasable(self):
        store = InMemoryProtocolStore()
        session = store.create_session(title="lease-test")
        task = store.create_task(session.session_id, {"text": "lease"})
        store.assign_task_run(task.task_id, "run-lease")
        store.register_run_attempt(task.task_id, "run-lease")
        self.assertTrue(store.claim_run_lease("run-lease", "worker-a", 60))
        self.assertFalse(store.claim_run_lease("run-lease", "worker-b", 60))
        self.assertTrue(store.renew_run_lease("run-lease", "worker-a", 60))
        self.assertTrue(store.release_run_lease("run-lease", "worker-a"))
        self.assertTrue(store.claim_run_lease("run-lease", "worker-b", 60))

    def test_reconciler_does_not_resume_run_owned_by_another_worker(self):
        store = InMemoryProtocolStore()
        session = store.create_session(title="active-elsewhere")
        task = store.create_task(session.session_id, {"text": "active", "runId": "run-active"})
        store.assign_task_run(task.task_id, "run-active")
        store.register_run_attempt(task.task_id, "run-active", status="running")
        store.update_task_status(task.task_id, "running")
        self.assertTrue(store.claim_run_lease("run-active", "worker-a", 60))

        def stream(_query, **_kwargs):
            yield "run.end", {"runId": "run-active", "status": "completed"}

        controller = RuntimeController(stream, worker_id="worker-b")
        server = AppServer(store, runtime_controller=controller)
        outcomes = server.reconcile_runtime_tasks(resume_orphans=True)
        self.assertEqual(outcomes[0]["status"], "active_elsewhere")
        self.assertIsNone(controller.get(task.task_id))

    def test_runtime_stops_when_lease_renewal_expires(self):
        from time import sleep

        store = InMemoryProtocolStore()
        session = store.create_session(title="lease-loss")
        task = store.create_task(session.session_id, {"text": "lease-loss"})
        store.assign_task_run(task.task_id, "run-lease-loss")
        store.register_run_attempt(task.task_id, "run-lease-loss", status="running")

        def stream(_query, cancel_event, **_kwargs):
            while not cancel_event.is_set():
                sleep(0.01)
            return
            yield "never", {}

        controller = RuntimeController(
            stream, worker_id="worker-a", lease_sec=0.1,
        )
        server = AppServer(store, runtime_controller=controller)
        handle = controller.start(
            task,
            runtime_kwargs={"run_id": "run-lease-loss"},
            event_sink=lambda event_type, payload: server._runtime_event_sink(
                task.task_id, event_type, payload,
            ),
        )
        self.assertTrue(controller.wait(task.task_id, 2))
        self.assertEqual(handle.status, "interrupted")
        self.assertEqual(store.get_task(task.task_id).status, "interrupted")
        self.assertIsNone(store.get_run_attempt("run-lease-loss")["workerId"])

    def test_lasp_facade_retries_blocked_startup_reconciliation(self):
        import lumavest.agent_api as agent_api

        class Store:
            def __init__(self):
                self.schema_calls = 0

            def ensure_schema(self):
                self.schema_calls += 1

        class Server:
            def __init__(self):
                self.store = Store()
                self.reconcile_calls = 0

            def reconcile_runtime_tasks(self, *, resume_orphans):
                self.assert_resume_orphans = resume_orphans
                self.reconcile_calls += 1
                return ([{"status": "resume_blocked"}] if self.reconcile_calls == 1 else [])

        original_server = agent_api._LASP_PROTOCOL_SERVER
        original_done = agent_api._LASP_PROTOCOL_RECOVERY_DONE
        fake = Server()
        try:
            agent_api._LASP_PROTOCOL_SERVER = fake
            agent_api._LASP_PROTOCOL_RECOVERY_DONE = False
            self.assertIs(agent_api._lasp_server(), fake)
            self.assertFalse(agent_api._LASP_PROTOCOL_RECOVERY_DONE)
            self.assertIs(agent_api._lasp_server(), fake)
            self.assertTrue(agent_api._LASP_PROTOCOL_RECOVERY_DONE)
            self.assertEqual(fake.reconcile_calls, 2)
            self.assertEqual(fake.store.schema_calls, 2)
        finally:
            agent_api._LASP_PROTOCOL_SERVER = original_server
            agent_api._LASP_PROTOCOL_RECOVERY_DONE = original_done


class JsonlConnectionTests(unittest.TestCase):
    def test_jsonl_round_trip_and_stdio_loop(self):
        server = AppServer()
        connection = JsonlConnection(server)
        line = json.dumps(
            Envelope.make_command("session.open", {"title": "JSONL"}).to_dict(),
            ensure_ascii=False,
        )
        response = connection.handle_line(line)
        decoded = decode_line(response)
        self.assertEqual(decoded.message_type, "ack")
        self.assertEqual(decoded.payload["session"]["title"], "JSONL")

        reader = StringIO(line + "\n")
        writer = StringIO()
        connection.serve(reader, writer)
        self.assertEqual(len(writer.getvalue().splitlines()), 1)

    def test_invalid_json_is_rejected_without_raising(self):
        response = JsonlConnection(AppServer()).handle_line("{")
        self.assertIn("invalid_message", response)


class ProtocolEnvelopeTests(unittest.TestCase):
    def test_message_type_specific_fields_are_required(self):
        with self.assertRaises(ProtocolError):
            Envelope.from_dict({"messageType": "command", "messageId": "m"})
        with self.assertRaises(ProtocolError):
            Envelope.from_dict({"messageType": "event", "messageId": "m"})


class RuntimeControllerTests(unittest.TestCase):
    def test_native_approval_response_resumes_paused_runtime(self):
        phases = []
        resolved = []

        def fake_stream(_query, **kwargs):
            if kwargs.get("resume_run_id"):
                phases.append("resumed")
                yield "run.end", {"runId": kwargs["run_id"], "status": "completed"}
                return
            phases.append("initial")
            yield "approval.request", {
                "approvalId": "approval:native:1", "actionId": "action-native-1",
                "tool": "portfolio.write", "permission": "write", "reason": "写入组合",
            }

        controller = RuntimeController(fake_stream)
        server = AppServer(
            InMemoryProtocolStore(),
            runtime_controller=controller,
            approval_resolver=lambda request, decision, reason: resolved.append(
                (request.request_id, decision, reason)
            ),
        )
        session_id = server.handle(Envelope.make_command("session.open").to_dict())[0]["payload"]["session"]["sessionId"]
        submit = server.handle(Envelope.make_command(
            "task.submit", {"text": "需要审批", "runId": "run-native-approval"},
            session_id=session_id,
        ).to_dict())[0]
        task_id = submit["taskId"]
        self.assertTrue(controller.wait(task_id, 1))
        request = server.store.list_pending_requests(task_id=task_id)[0]
        response = server.handle(Envelope.make_command(
            "approval.respond", {"requestId": request.request_id, "decision": "approved"},
            session_id=session_id, task_id=task_id,
        ).to_dict())
        self.assertEqual(response[0]["payload"]["request"]["status"], "resolved")
        self.assertTrue(controller.wait(task_id, 1))
        self.assertEqual(phases, ["initial", "resumed"])
        self.assertEqual(resolved, [(request.request_id, "approved", None)])
        self.assertEqual(server.store.get_task(task_id).status, "completed")

    def test_native_tool_recovery_response_resumes_paused_runtime(self):
        phases = []
        resolved = []

        def fake_stream(_query, **kwargs):
            if kwargs.get("resume_run_id"):
                phases.append("resumed")
                yield "run.end", {"runId": kwargs["run_id"], "status": "completed"}
                return
            phases.append("initial")
            yield "approval.request", {
                "approvalId": "recovery:native:1", "kind": "tool_execution_unknown",
                "actionId": "action-recovery-1", "callId": "call-1",
                "idempotencyKey": "idem-1", "tool": "portfolio.write",
                "reason": "工具调用结果未知，可能已经产生外部副作用",
                "options": ["mark_succeeded", "allow_retry"],
            }

        controller = RuntimeController(fake_stream)
        server = AppServer(
            InMemoryProtocolStore(),
            runtime_controller=controller,
            approval_resolver=lambda request, decision, reason: resolved.append(
                (request.request_id, decision, reason)
            ),
        )
        session_id = server.handle(Envelope.make_command("session.open").to_dict())[0]["payload"]["session"]["sessionId"]
        submit = server.handle(Envelope.make_command(
            "task.submit", {"text": "恢复未知工具调用", "runId": "run-native-recovery"},
            session_id=session_id,
        ).to_dict())[0]
        task_id = submit["taskId"]
        self.assertTrue(controller.wait(task_id, 1))
        request = server.store.list_pending_requests(task_id=task_id)[0]
        response = server.handle(Envelope.make_command(
            "approval.respond", {
                "requestId": request.request_id, "decision": "allow_retry",
            }, session_id=session_id, task_id=task_id,
        ).to_dict())
        self.assertEqual(response[0]["payload"]["request"]["status"], "resolved")
        self.assertTrue(controller.wait(task_id, 1))
        self.assertEqual(phases, ["initial", "resumed"])
        self.assertEqual(resolved, [(request.request_id, "allow_retry", None)])
        self.assertEqual(server.store.get_task(task_id).status, "completed")

    def test_native_tool_recovery_rejects_normal_approval_decision(self):
        server = AppServer(InMemoryProtocolStore())
        session_id = server.handle(Envelope.make_command("session.open").to_dict())[0]["payload"]["session"]["sessionId"]
        task_id = server.handle(Envelope.make_command(
            "task.submit", {"text": "恢复未知工具调用"}, session_id=session_id,
        ).to_dict())[0]["taskId"]
        request = server.request_runtime_approval(task_id, {
            "approvalId": "recovery:invalid:1", "kind": "tool_execution_unknown",
            "tool": "portfolio.write", "options": ["mark_succeeded", "allow_retry"],
        })[1]
        response = server.handle(Envelope.make_command(
            "approval.respond", {
                "requestId": request["requestId"], "decision": "approved",
            }, session_id=session_id, task_id=task_id,
        ).to_dict())
        self.assertEqual(response[0]["payload"]["status"], "rejected")
        self.assertIn("mark_succeeded", response[0]["error"]["message"])

    def test_native_node_recovery_accepts_only_execution_recovery_decisions(self):
        resolved = []
        server = AppServer(
            InMemoryProtocolStore(),
            approval_resolver=lambda request, decision, reason: resolved.append(
                (request.request_id, decision, reason)
            ),
        )
        session_id = server.handle(Envelope.make_command("session.open").to_dict())[0]["payload"]["session"]["sessionId"]
        submit = server.handle(Envelope.make_command(
            "task.submit", {"text": "恢复未知节点", "runId": "run-node-recovery"},
            session_id=session_id,
        ).to_dict())[0]
        task_id = submit["taskId"]
        request = server.request_runtime_approval(task_id, {
            "approvalId": "recovery:node:1", "kind": "node_execution_unknown",
            "actionId": "node:research:persist:lost-task-1", "node": "persist",
            "taskId": "lost-task-1", "options": ["mark_succeeded", "allow_retry"],
        })[1]
        response = server.handle(Envelope.make_command(
            "approval.respond", {
                "requestId": request["requestId"], "decision": "mark_succeeded",
                "result": {"statePatch": {"manually_confirmed": True}},
            }, session_id=session_id, task_id=task_id,
        ).to_dict())
        self.assertEqual(response[0]["payload"]["request"]["status"], "resolved")
        self.assertEqual(resolved, [(request["requestId"], "mark_succeeded", None)])
        self.assertEqual(
            response[0]["payload"]["request"]["response"]["result"]["statePatch"]["manually_confirmed"],
            True,
        )

    def test_controller_can_create_durable_run_for_native_task(self):
        created = []
        observed = []

        def fake_stream(_query, **kwargs):
            self.assertEqual(kwargs["run_id"], "run-created")
            task = server.store.list_tasks(session_id)[0]
            observed.append((task.run_id, server.store.get_run_attempt("run-created")["status"]))
            yield "run.end", {"runId": "run-created", "status": "completed"}

        controller = RuntimeController(
            fake_stream,
            run_factory=lambda query, session_id: created.append((query, session_id)) or "run-created",
        )
        server = AppServer(InMemoryProtocolStore(), runtime_controller=controller)
        session_id = server.handle(Envelope.make_command("session.open").to_dict())[0]["payload"]["session"]["sessionId"]
        submit = server.handle(
            Envelope.make_command("task.submit", {"text": "创建运行"}, session_id=session_id).to_dict()
        )[0]
        task_id = submit["taskId"]
        self.assertTrue(controller.wait(task_id, 1))
        self.assertEqual(created, [("创建运行", session_id)])
        self.assertEqual(server.store.get_task(task_id).run_id, "run-created")
        self.assertEqual(observed, [("run-created", "running")])

    def test_legacy_stream_task_is_rejected_without_starting_controller(self):
        started = []

        controller = RuntimeController(
            lambda *_args, **_kwargs: started.append(True),
            run_factory=lambda *_args: "run-legacy",
        )
        server = AppServer(InMemoryProtocolStore(), runtime_controller=controller)
        session_id = server.handle(Envelope.make_command("session.open").to_dict())[0]["payload"]["session"]["sessionId"]
        response = server.handle(Envelope.make_command(
            "task.submit", {"text": "旧路径", "legacyRoute": "/api/agent/stream"},
            session_id=session_id,
        ).to_dict())
        self.assertEqual(response[0]["payload"]["status"], "rejected")
        self.assertEqual(started, [])

    def test_controller_projects_runtime_events_into_task_journal(self):
        emitted = []

        def fake_stream(query, **kwargs):
            self.assertEqual(query, "计算收益")
            self.assertIsNotNone(kwargs["cancel_event"])
            self.assertIs(kwargs["runtime_store"], server.runtime_store)
            kwargs["runtime_event_sink"](
                "trace.span",
                {"traceId": "trace-1", "spanId": "span-1", "kind": "run"},
            )
            yield "node.started", {"node": "analysis"}
            yield "widget.emit", {
                "runId": "run-test",
                "widget": {
                    "id": "summary",
                    "type": "MarkdownSummary",
                    "data": {"text": "完成"},
                },
            }
            yield "run.end", {"runId": "run-test", "status": "completed"}

        controller = RuntimeController(
            fake_stream,
            cancel_hook=lambda _run_id: True,
            steer_hook=lambda *_args: None,
        )
        server = AppServer(InMemoryProtocolStore(), runtime_controller=controller)
        session = server.handle(Envelope.make_command("session.open").to_dict())[0]
        session_id = session["payload"]["session"]["sessionId"]
        messages = server.handle(
            Envelope.make_command(
                "task.submit", {"text": "计算收益", "runId": "run-test"}, session_id=session_id
            ).to_dict()
        )
        task_id = messages[0]["taskId"]
        self.assertTrue(controller.wait(task_id, 1))
        task = server.store.get_task(task_id)
        self.assertEqual(task.status, "completed")
        self.assertEqual(task.run_id, "run-test")
        events = server.store.replay_events(task_id)
        self.assertEqual([event.event_type for event in events], [
            "task.accepted", "intent.completed", "trace.span", "node.started",
            "widget.emit", "run.end",
        ])
        self.assertEqual(
            server.runtime_store.list_widgets("run-test")[0]["data"]["text"],
            "完成",
        )

    def test_controller_preserves_awaiting_execution_pause(self):
        def fake_stream(_query, **_kwargs):
            yield "run.end", {"runId": "run-awaiting", "status": "awaiting_execution"}

        controller = RuntimeController(fake_stream)
        server = AppServer(InMemoryProtocolStore(), runtime_controller=controller)
        session_id = server.handle(Envelope.make_command("session.open").to_dict())[0]["payload"]["session"]["sessionId"]
        submit = server.handle(
            Envelope.make_command(
                "task.submit", {"text": "异步节点", "runId": "run-awaiting"},
                session_id=session_id,
            ).to_dict()
        )[0]
        task_id = submit["taskId"]
        self.assertTrue(controller.wait(task_id, 1))
        handle = controller.get(task_id)
        self.assertEqual(handle.status, "awaiting_execution")
        self.assertFalse(handle.done)
        self.assertEqual(server.store.get_task(task_id).status, "awaiting_execution")
        self.assertEqual(server.store.get_run_attempt("run-awaiting")["status"], "awaiting_execution")

    def test_task_resume_restarts_runtime_paused_for_external_execution(self):
        phases = []

        def fake_stream(_query, **kwargs):
            if kwargs.get("resume_run_id"):
                phases.append("resumed")
                yield "run.end", {"runId": kwargs["run_id"], "status": "completed"}
                return
            phases.append("initial")
            yield "run.end", {"runId": kwargs["run_id"], "status": "awaiting_execution"}

        controller = RuntimeController(fake_stream)
        server = AppServer(InMemoryProtocolStore(), runtime_controller=controller)
        session_id = server.handle(Envelope.make_command("session.open").to_dict())[0]["payload"]["session"]["sessionId"]
        submit = server.handle(Envelope.make_command(
            "task.submit", {"text": "远程执行节点", "runId": "run-external-worker"},
            session_id=session_id,
        ).to_dict())[0]
        task_id = submit["taskId"]
        self.assertTrue(controller.wait(task_id, 1))
        self.assertEqual(server.store.get_task(task_id).status, "awaiting_execution")

        resumed = server.handle(Envelope.make_command(
            "task.resume", {"reason": "execution_task_completed"},
            session_id=session_id, task_id=task_id,
        ).to_dict())[0]

        self.assertIsNone(resumed.get("error"))
        self.assertTrue(controller.wait(task_id, 1))
        self.assertEqual(phases, ["initial", "resumed"])
        self.assertEqual(server.store.get_task(task_id).status, "completed")

    def test_controller_cancel_and_steer_use_injected_hooks(self):
        cancel_calls = []
        steer_calls = []
        started = threading.Event()
        release = threading.Event()

        def fake_stream(_query, **kwargs):
            started.set()
            release.wait(1)
            yield "run.end", {"status": "cancelled"}

        controller = RuntimeController(
            fake_stream,
            cancel_hook=lambda run_id: cancel_calls.append(run_id) or True,
            steer_hook=lambda run_id, input_id, message: steer_calls.append(
                (run_id, input_id, message)
            ),
        )
        server = AppServer(InMemoryProtocolStore(), runtime_controller=controller)
        session_id = server.handle(Envelope.make_command("session.open").to_dict())[0]["payload"]["session"]["sessionId"]
        submit = server.handle(
            Envelope.make_command(
                "task.submit", {"text": "等待", "runId": "run-cancel"}, session_id=session_id
            ).to_dict()
        )[0]
        task_id = submit["taskId"]
        self.assertTrue(started.wait(1))
        self.assertEqual(
            server.handle(
                Envelope.make_command(
                    "task.steer", {"message": "补充风险", "inputId": "input-1"},
                    session_id=session_id, task_id=task_id,
                ).to_dict()
            )[0]["payload"]["status"],
            "accepted",
        )
        interrupted = server.handle(
            Envelope.make_command(
                "task.interrupt", {"reason": "用户停止"},
                session_id=session_id, task_id=task_id,
            ).to_dict()
        )
        release.set()
        controller.wait(task_id, 1)
        self.assertEqual(interrupted[0]["payload"]["status"], "completed")
        self.assertEqual(cancel_calls, ["run-cancel"])
        self.assertEqual(steer_calls[0][0], "run-cancel")
        self.assertEqual(steer_calls[0][2], "补充风险")

    def test_controller_cancel_invokes_durable_runtime_cancel_hook(self):
        cancelled = []
        events = []
        started = threading.Event()
        release = threading.Event()

        def fake_stream(_query, **_kwargs):
            started.set()
            release.wait(1)
            yield "run.end", {"status": "cancelled"}

        controller = RuntimeController(
            fake_stream,
            cancel_hook=lambda _run_id: True,
            runtime_cancel_hook=lambda run_id, _store: cancelled.append(run_id) or True,
        )
        server = AppServer(InMemoryProtocolStore(), runtime_controller=controller)
        session_id = server.handle(Envelope.make_command("session.open").to_dict())[0]["payload"]["session"]["sessionId"]
        submit = server.handle(
            Envelope.make_command(
                "task.submit", {"text": "取消异步任务", "runId": "run-durable-cancel"},
                session_id=session_id,
            ).to_dict()
        )[0]
        task_id = submit["taskId"]
        self.assertTrue(started.wait(1))
        handle = controller.get(task_id)
        handle.event_sink = lambda event_type, payload: events.append((event_type, payload))
        self.assertTrue(controller.cancel(task_id))
        release.set()
        self.assertTrue(controller.wait(task_id, 1))
        self.assertEqual(cancelled, ["run-durable-cancel"])
        self.assertEqual(events[0][0], "execution.cancelled")

    def test_native_controller_does_not_call_legacy_control_cancel(self):
        import lumavest.orchestrator.control as legacy_control

        started = threading.Event()
        stopped = threading.Event()

        def fake_stream(_query, **kwargs):
            started.set()
            kwargs["cancel_event"].wait(1)
            stopped.set()
            yield "run.end", {"status": "cancelled"}

        controller = RuntimeController(fake_stream)
        server = AppServer(InMemoryProtocolStore(), runtime_controller=controller)
        session_id = server.handle(Envelope.make_command("session.open").to_dict())[0]["payload"]["session"]["sessionId"]
        with patch.object(legacy_control, "cancel", side_effect=AssertionError("legacy cancel path")):
            submit = server.handle(Envelope.make_command(
                "task.submit", {"text": "停止", "runId": "run-native-cancel"},
                session_id=session_id,
            ).to_dict())[0]
            task_id = submit["taskId"]
            self.assertTrue(started.wait(1))
            self.assertTrue(controller.cancel(task_id))
            self.assertTrue(controller.wait(task_id, 1))
        self.assertTrue(stopped.is_set())

    def test_controller_default_steer_uses_bound_runtime_store(self):
        started = threading.Event()

        def fake_stream(_query, **kwargs):
            started.set()
            cancel_event = kwargs["cancel_event"]
            while not cancel_event.wait(0.01):
                pass
            yield "run.end", {"status": "cancelled"}

        controller = RuntimeController(
            fake_stream,
            cancel_hook=lambda _run_id: True,
        )
        server = AppServer(InMemoryProtocolStore(), runtime_controller=controller)
        session_id = server.handle(Envelope.make_command("session.open").to_dict())[0]["payload"]["session"]["sessionId"]
        submit = server.handle(
            Envelope.make_command(
                "task.submit", {"text": "等待", "runId": "run-runtime-store"},
                session_id=session_id,
            ).to_dict()
        )[0]
        task_id = submit["taskId"]
        self.assertTrue(started.wait(1))

        accepted = server.handle(
            Envelope.make_command(
                "task.steer", {"message": "补充估值", "inputId": "input-runtime-store"},
                session_id=session_id, task_id=task_id,
            ).to_dict()
        )[0]
        self.assertEqual(accepted["payload"]["status"], "accepted")
        claimed = server.runtime_store.consume_run_inputs("run-runtime-store")
        self.assertEqual(claimed[0]["payload"]["message"], "补充估值")
        server.runtime_store.finalize_run_inputs(
            "run-runtime-store", claimed[0]["claimToken"], ["input-runtime-store"],
        )

        server.handle(
            Envelope.make_command(
                "task.interrupt", {"reason": "测试结束"},
                session_id=session_id, task_id=task_id,
            ).to_dict()
        )
        self.assertTrue(controller.wait(task_id, 1))


class LegacyCommandAdapterTests(unittest.TestCase):
    def test_legacy_control_routes_are_pure_lasp_commands(self):
        adapter = LegacyCommandAdapter(lambda run_id: f"task-for-{run_id}")
        cancel = adapter.cancel("run-1")
        self.assertEqual(cancel.command, "task.interrupt")
        self.assertEqual(cancel.task_id, "task-for-run-1")
        self.assertEqual(cancel.payload["legacyRunId"], "run-1")

        steer = adapter.steer("run-1", {"message": "继续估值"})
        self.assertEqual(steer.command, "task.steer")
        self.assertEqual(steer.payload["message"], "继续估值")

        replay = adapter.replay("run-1", after_sequence=3)
        self.assertEqual(replay.command, "task.events.replay")
        self.assertEqual(replay.payload["afterSequence"], 3)


class SqliteProtocolStoreTests(unittest.TestCase):
    def test_sqlite_command_claim_is_shared_across_store_instances(self):
        from lumavest.db import store as db_store

        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "command-claim.db"
            db_store.init_db(db_path)
            first = SqliteProtocolStore(db_path)
            second = SqliteProtocolStore(db_path)
            state, cached = first.claim_command("command-1", "worker-a")
            self.assertEqual((state, cached), ("claimed", None))
            state, cached = second.claim_command("command-1", "worker-b")
            self.assertEqual((state, cached), ("in_progress", None))
            result = [
                Envelope.ack("command-1", "initialize", {"ok": True}),
            ]
            first.complete_command("command-1", "worker-a", result)
            state, cached = second.claim_command("command-1", "worker-b")
            self.assertEqual(state, "completed")
            self.assertEqual(cached, result)

    def test_sqlite_command_claim_timeout_uses_subsecond_precision(self):
        from time import sleep
        from lumavest.db import store as db_store

        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "command-claim-timeout.db"
            db_store.init_db(db_path)
            first = SqliteProtocolStore(db_path, command_claim_timeout_sec=0.01)
            second = SqliteProtocolStore(db_path, command_claim_timeout_sec=0.01)
            self.assertEqual(first.claim_command("crashed-command", "worker-a")[0], "claimed")
            sleep(0.03)
            self.assertEqual(second.claim_command("crashed-command", "worker-b")[0], "claimed")

    def test_sqlite_command_claim_is_exclusive_across_processes(self):
        from lumavest.db import store as db_store

        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "command-claim-process.db"
            db_store.init_db(db_path)
            context = multiprocessing.get_context("fork")
            ready = context.Queue()
            first = context.Process(
                target=_claim_command_in_process,
                args=(db_path, "process-command", "worker-a", 0.2, ready),
            )
            first.start()
            self.assertEqual(ready.get(timeout=2), "claimed")
            second = context.Process(
                target=_claim_command_in_process,
                args=(db_path, "process-command", "worker-b", 0.2, ready),
            )
            second.start()
            self.assertEqual(ready.get(timeout=2), "in_progress")
            second.join(2)
            first.join(2)
            self.assertEqual((first.exitcode, second.exitcode), (0, 0))

    def test_sqlite_run_lease_is_exclusive_across_processes(self):
        from lumavest.db import store as db_store

        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "run-lease-process.db"
            db_store.init_db(db_path)
            store = SqliteProtocolStore(db_path)
            session = store.create_session(title="lease-process")
            task = store.create_task(session.session_id, {"text": "lease-process"})
            store.assign_task_run(task.task_id, "run-process-lease")
            store.register_run_attempt(task.task_id, "run-process-lease")
            context = multiprocessing.get_context("fork")
            results = context.Queue()
            first = context.Process(
                target=_claim_run_lease_in_process,
                args=(db_path, "run-process-lease", "worker-a", 0.2, results),
            )
            first.start()
            self.assertTrue(results.get(timeout=2))
            second = context.Process(
                target=_claim_run_lease_in_process,
                args=(db_path, "run-process-lease", "worker-b", 0.2, results),
            )
            second.start()
            self.assertFalse(results.get(timeout=2))
            second.join(2)
            first.join(2)
            self.assertEqual((first.exitcode, second.exitcode), (0, 0))

    def test_sqlite_event_sequence_is_unique_across_processes(self):
        from lumavest.db import store as db_store

        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "event-sequence-process.db"
            db_store.init_db(db_path)
            store = SqliteProtocolStore(db_path)
            session = store.create_session(title="event-process")
            task = store.create_task(session.session_id, {"text": "events"})
            context = multiprocessing.get_context("fork")
            results = context.Queue()
            workers = [
                context.Process(
                    target=_append_events_in_process,
                    args=(db_path, task.task_id, f"worker-{index}", 10, results),
                )
                for index in range(2)
            ]
            for worker in workers:
                worker.start()
            sequences = [results.get(timeout=3) for _ in workers]
            for worker in workers:
                worker.join(3)
            self.assertEqual([worker.exitcode for worker in workers], [0, 0])
            flattened = [sequence for batch in sequences for sequence in batch]
            self.assertEqual(sorted(flattened), list(range(1, 21)))
            self.assertEqual(len(store.replay_events(task.task_id)), 20)

    def test_sqlite_run_lease_is_exclusive_and_recoverable(self):
        from lumavest.db import store as db_store

        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "run-lease.db"
            db_store.init_db(db_path)
            first = SqliteProtocolStore(db_path)
            second = SqliteProtocolStore(db_path)
            session = first.create_session(title="lease-test")
            task = first.create_task(session.session_id, {"text": "lease"})
            first.assign_task_run(task.task_id, "run-lease")
            first.register_run_attempt(task.task_id, "run-lease")
            self.assertTrue(first.claim_run_lease("run-lease", "worker-a", 60))
            self.assertFalse(second.claim_run_lease("run-lease", "worker-b", 60))
            self.assertTrue(first.renew_run_lease("run-lease", "worker-a", 60))
            self.assertTrue(first.release_run_lease("run-lease", "worker-a"))
            self.assertTrue(second.claim_run_lease("run-lease", "worker-b", 60))

    def test_sqlite_run_attempt_registration_is_atomic(self):
        from lumavest.db import store as db_store

        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "run-attempt-race.db"
            db_store.init_db(db_path)
            first = SqliteProtocolStore(db_path)
            second = SqliteProtocolStore(db_path)
            session = first.create_session(title="attempt-race")
            task = first.create_task(session.session_id, {"text": "race"})
            first.assign_task_run(task.task_id, "run-race")
            barrier = threading.Barrier(2)
            results = []
            errors = []

            def register(store):
                try:
                    barrier.wait()
                    results.append(store.register_run_attempt(task.task_id, "run-race"))
                except Exception as exc:  # pragma: no cover - assertion below reports it
                    errors.append(exc)

            threads = [threading.Thread(target=register, args=(store,)) for store in (first, second)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(errors, [])
            self.assertEqual(len(results), 2)
            self.assertEqual({result["runId"] for result in results}, {"run-race"})

    def test_sqlite_task_submit_replay_reuses_task_after_claim_crash(self):
        from lumavest.db import store as db_store

        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "task-submit-crash.db"
            db_store.init_db(db_path)
            first = AppServer(SqliteProtocolStore(db_path))
            session_id = first.handle(Envelope.make_command("session.open").to_dict())[0]["payload"]["session"]["sessionId"]
            command = Envelope.make_command(
                "task.submit", {"text": "sqlite crash recovery"},
                command_id="sqlite-crash-command", session_id=session_id,
            )
            # Simulate a worker dying after dispatch but before command result
            # completion by bypassing the outer handle/complete boundary.
            first._dispatch(command)
            second = AppServer(SqliteProtocolStore(db_path))
            replay = second._dispatch(command)
            tasks = second.store.list_tasks(session_id)
            self.assertEqual(len(tasks), 1)
            self.assertEqual(replay[0].payload["task"]["taskId"], tasks[0].task_id)
            self.assertEqual(
                len([event for event in second.store.replay_events(tasks[0].task_id)
                     if event.event_type == "task.accepted"]),
                1,
            )

    def test_sqlite_approval_resume_survives_runtime_restart(self):
        from lumavest.db import store as db_store

        class Handle:
            def __init__(self, run_id):
                self.run_id = run_id
                self.status = "running"
                self.done = False

        class RestartableController:
            def __init__(self, fail_resume):
                self.fail_resume = fail_resume

            def start(self, task, **_kwargs):
                return Handle(task.run_id or "run-approval-restart")

            def resume(self, task, **_kwargs):
                if self.fail_resume:
                    raise RuntimeError("worker restarted before resume")
                return Handle(task.run_id)

        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "approval-restart.db"
            db_store.init_db(db_path)
            first = AppServer(
                SqliteProtocolStore(db_path),
                runtime_controller=RestartableController(fail_resume=True),
                approval_resolver=lambda *_args: None,
            )
            session_id = first.handle(Envelope.make_command("session.open").to_dict())[0]["payload"]["session"]["sessionId"]
            task_id = first.handle(Envelope.make_command(
                "task.submit", {"text": "approval restart", "runId": "run-approval-restart"},
                session_id=session_id,
            ).to_dict())[0]["taskId"]
            request = first.request_runtime_approval(task_id, {
                "approvalId": "approval-restart",
                "actionId": "action-restart",
                "reason": "需要恢复",
            })[1]
            response = first.handle(Envelope.make_command(
                "approval.respond",
                {"requestId": request["requestId"], "decision": "approved"},
                session_id=session_id, task_id=task_id,
            ).to_dict())
            self.assertEqual(response[0]["error"]["code"], "invalid_request")
            self.assertEqual(first.store.get_pending_request(request["requestId"]).status, "resuming")

            second = AppServer(
                SqliteProtocolStore(db_path),
                runtime_controller=RestartableController(fail_resume=False),
                approval_resolver=lambda *_args: None,
            )
            resumed = second.handle(Envelope.make_command(
                "task.resume", {"reason": "process_restart"},
                session_id=session_id, task_id=task_id,
            ).to_dict())
            self.assertEqual(resumed[0]["messageType"], "ack")
            self.assertEqual(second.store.get_pending_request(request["requestId"]).status, "resolved")

    def test_session_lifecycle_survives_sqlite_store(self):
        from lumavest.db import store as db_store

        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "session-lifecycle.db"
            db_store.init_db(db_path)
            first = AppServer(SqliteProtocolStore(db_path))
            session_id = first.handle(
                Envelope.make_command("session.open", {"title": "SQLite 生命周期"}).to_dict()
            )[0]["payload"]["session"]["sessionId"]
            first.handle(
                Envelope.make_command(
                    "task.submit", {"text": "克隆输入", "runId": "run-source"},
                    session_id=session_id,
                ).to_dict()
            )
            first.handle(
                Envelope.make_command("session.archive", session_id=session_id).to_dict()
            )
            clone = first.handle(
                Envelope.make_command("session.clone", session_id=session_id).to_dict()
            )[0]["payload"]
            self.assertEqual(clone["session"]["status"], "active")
            self.assertEqual(clone["tasks"][0]["status"], "cloned")

            second = AppServer(SqliteProtocolStore(db_path))
            resumed = second.handle(
                Envelope.make_command("session.resume", session_id=session_id).to_dict()
            )
            self.assertEqual(resumed[0]["payload"]["session"]["status"], "active")
            self.assertEqual(len(second.store.list_tasks(clone["session"]["sessionId"])), 1)

    def test_protocol_state_survives_store_reconstruction(self):
        from lumavest.db import store as db_store

        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "protocol.db"
            db_store.init_db(db_path)
            first = AppServer(SqliteProtocolStore(db_path))
            session_id = first.handle(
                Envelope.make_command("session.open", {"title": "持久化测试"}).to_dict()
            )[0]["payload"]["session"]["sessionId"]
            submitted = first.handle(
                Envelope.make_command(
                    "task.submit", {"text": "持久化", "runId": "run-persisted"},
                    session_id=session_id,
                ).to_dict()
            )
            task_id = submitted[0]["taskId"]
            first.handle(
                Envelope.make_command(
                    "task.steer", {"message": "补充", "inputId": "input-persisted"},
                    session_id=session_id, task_id=task_id,
                ).to_dict()
            )

            second = AppServer(SqliteProtocolStore(db_path))
            resumed = second.handle(
                Envelope.make_command(
                    "session.resume", session_id=session_id,
                ).to_dict()
            )
            self.assertEqual(resumed[0]["payload"]["tasks"][0]["runId"], "run-persisted")
            replay = second.handle(
                Envelope.make_command(
                    "task.events.replay", {"afterSequence": 1},
                    session_id=session_id, task_id=task_id,
                ).to_dict()
            )
            self.assertEqual(replay[0]["payload"]["count"], 1)
            self.assertEqual(replay[1]["eventType"], "task.steered")

            second.record_replayed_event(
                task_id, "run.end", {"runId": "run-persisted", "status": "done"},
                source_sequence=99,
            )
            second.record_replayed_event(
                task_id, "run.end", {"runId": "run-persisted", "status": "done"},
                source_sequence=99,
            )
            all_events = second.store.replay_events(task_id)
            self.assertEqual([event.event_type for event in all_events].count("run.end"), 1)
