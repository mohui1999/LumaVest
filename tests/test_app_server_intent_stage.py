import unittest

from lumavest.app_server import AppServer, Envelope, InMemoryProtocolStore


class IntentStageTests(unittest.TestCase):
    def test_runtime_enabled_server_requires_stage_and_cannot_disable_it(self):
        with self.assertRaisesRegex(ValueError, "requires a server-owned IntentStage"):
            AppServer(InMemoryProtocolStore(), runtime_controller=object())
        with self.assertRaisesRegex(ValueError, "cannot disable its IntentStage"):
            AppServer(
                InMemoryProtocolStore(),
                runtime_controller=object(),
                intent_stage=lambda _payload: {"capability": "research"},
                require_intent_stage=False,
            )

    def _open_session(self, server):
        response = server.handle(
            Envelope.make_command(
                "session.open",
                {"title": "intent stage regression", "workspaceId": "test"},
            ).to_dict()
        )
        return response[0]["payload"]["session"]["sessionId"]

    def test_new_task_submit_calls_intent_stage_and_persists_server_decision(self):
        calls = []
        decision = {"capability": "research", "route": "server-selected"}

        def intent_stage(payload):
            calls.append(payload)
            return decision

        store = InMemoryProtocolStore()
        server = AppServer(store, intent_stage=intent_stage)
        session_id = self._open_session(server)

        response = server.handle(
            Envelope.make_command(
                "task.submit",
                {"text": "分析 AAPL", "capability": "analyze"},
                command_id="intent-submit",
                session_id=session_id,
            ).to_dict()
        )

        task_id = response[0]["payload"]["task"]["taskId"]
        task = store.get_task(task_id)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["sessionId"], session_id)
        self.assertEqual(task.input_payload["intentDecision"], decision)
        self.assertEqual(task.input_payload["intentStage"], "server")
        self.assertEqual(response[0]["payload"]["task"]["input"], task.input_payload)
        self.assertEqual(response[2]["eventType"], "intent.completed")
        self.assertEqual(response[2]["payload"]["intentDecision"], decision)

    def test_duplicate_command_id_reuses_persisted_decision_without_reinvoking_stage(self):
        calls = []
        decision = {"capability": "research", "route": "first-server-decision"}

        def intent_stage(payload):
            calls.append(payload)
            return decision

        store = InMemoryProtocolStore()
        server = AppServer(store, intent_stage=intent_stage)
        session_id = self._open_session(server)
        first_command = Envelope.make_command(
            "task.submit",
            {"text": "重复提交", "intentDecision": {"capability": "client-forged"}},
            command_id="duplicate-intent-submit",
            session_id=session_id,
        )

        # Simulate a crash after the task row/events are durable but before
        # the outer command result is completed.
        first = server._dispatch(first_command)
        second = server.handle(
            Envelope.make_command(
                "task.submit",
                {"text": "重复提交", "intentDecision": {"capability": "client-changed"}},
                command_id="duplicate-intent-submit",
                session_id=session_id,
            ).to_dict()
        )

        task = store.get_task(first[0].payload["task"]["taskId"])
        self.assertEqual(second[0]["taskId"], task.task_id)
        self.assertEqual(len(calls), 1)
        self.assertEqual(task.input_payload["intentDecision"], decision)
        self.assertEqual(second[0]["payload"]["task"]["input"]["intentDecision"], decision)

        # A retry after task persistence but before command-result persistence
        # must still use the durable decision rather than the new client value.
        store.command_results.pop("duplicate-intent-submit")
        recovered = server.handle(
            Envelope.make_command(
                "task.submit",
                {"text": "重复提交", "intentDecision": {"capability": "client-recovered"}},
                command_id="duplicate-intent-submit",
                session_id=session_id,
            ).to_dict()
        )
        self.assertEqual(len(calls), 1)
        self.assertEqual(recovered[0]["payload"]["task"]["input"]["intentDecision"], decision)

    def test_intent_stage_failure_returns_protocol_error_without_starting_runtime(self):
        started = []

        class RecordingRuntimeController:
            def start(self, *_args, **_kwargs):
                started.append(True)
                raise AssertionError("runtime must not start after intent failure")

        def intent_stage(_payload):
            raise RuntimeError("classifier unavailable")

        store = InMemoryProtocolStore()
        server = AppServer(
            store,
            runtime_controller=RecordingRuntimeController(),
            intent_stage=intent_stage,
        )
        session_id = self._open_session(server)

        response = server.handle(
            Envelope.make_command(
                "task.submit",
                {"text": "失败时不启动"},
                command_id="failed-intent-submit",
                session_id=session_id,
            ).to_dict()
        )

        self.assertEqual(response[0]["payload"]["status"], "rejected")
        self.assertEqual(response[0]["error"]["code"], "invalid_request")
        self.assertIn("server intent stage failed", response[0]["error"]["message"])
        self.assertEqual(started, [])
        self.assertEqual(store.list_tasks(session_id), [])

    def test_client_intent_decision_is_overwritten_by_server_decision(self):
        client_decision = {"capability": "client-forged", "route": "unsafe"}
        server_decision = {"capability": "research", "route": "approved"}

        def intent_stage(_payload):
            return server_decision

        store = InMemoryProtocolStore()
        server = AppServer(store, intent_stage=intent_stage)
        session_id = self._open_session(server)

        response = server.handle(
            Envelope.make_command(
                "task.submit",
                {"text": "服务端覆盖", "intentDecision": client_decision},
                command_id="forged-intent-submit",
                session_id=session_id,
            ).to_dict()
        )

        task_id = response[0]["payload"]["task"]["taskId"]
        persisted_decision = store.get_task(task_id).input_payload["intentDecision"]
        self.assertEqual(persisted_decision, server_decision)
        self.assertNotEqual(persisted_decision, client_decision)
        self.assertEqual(response[0]["payload"]["task"]["input"]["intentDecision"], server_decision)


if __name__ == "__main__":
    unittest.main()
