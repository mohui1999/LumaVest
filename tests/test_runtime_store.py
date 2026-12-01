import unittest
import tempfile
from pathlib import Path

from lumavest.app_server import InMemoryProtocolStore, ProtocolRuntimeStore, SqliteProtocolStore
from lumavest.agent_runtime import RunState
from lumavest.agent_runtime.agent_store_adapter import AgentStoreAdapter


class LegacyStore:
    def event(self, *_args):
        return 1


class RuntimeStoreTests(unittest.TestCase):
    def test_runtime_event_boundary_persists_and_publishes_once(self):
        store = InMemoryProtocolStore()
        store.create_session(session_id="session-1")
        task = store.create_task("session-1", {"text": "研究"})
        published = []
        runtime_store = ProtocolRuntimeStore(store, publish=published.append)

        event = runtime_store.append_runtime_event(
            task.task_id,
            "trace.span",
            {"spanId": "span-1"},
            source_sequence=7,
        )

        self.assertEqual(event.event_type, "trace.span")
        self.assertEqual(published, [event])
        self.assertEqual(store.replay_events(task.task_id), [event])

    def test_duplicate_source_sequence_reuses_durable_event(self):
        store = InMemoryProtocolStore()
        store.create_session(session_id="session-1")
        task = store.create_task("session-1", {"text": "研究"})
        runtime_store = ProtocolRuntimeStore(store)

        first = runtime_store.append_runtime_event(
            task.task_id, "runtime.event", {"value": 1}, source_sequence=3,
        )
        second = runtime_store.append_runtime_event(
            task.task_id, "runtime.event", {"value": 2}, source_sequence=3,
        )

        self.assertEqual(first.message_id, second.message_id)
        self.assertEqual(store.replay_events(task.task_id), [first])

    def test_failed_publish_remains_replayable_from_outbox(self):
        store = InMemoryProtocolStore()
        store.create_session(session_id="session-1")
        task = store.create_task("session-1", {"text": "研究"})

        def fail(_event):
            raise RuntimeError("broker unavailable")

        with self.assertRaisesRegex(RuntimeError, "broker unavailable"):
            ProtocolRuntimeStore(store, publish=fail).append_runtime_event(
                task.task_id, "run.end", {"status": "completed"},
            )
        self.assertEqual(len(store.pending_event_outbox()), 1)
        delivered = []
        recovered = ProtocolRuntimeStore(
            store, publish=lambda event: delivered.append(event) or True,
        )

        self.assertEqual(recovered.drain_pending(), 1)
        self.assertEqual([event.event_type for event in delivered], ["run.end"])
        self.assertEqual(store.pending_event_outbox(), [])

    def test_sqlite_event_and_outbox_commit_together(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "lasp.sqlite"
            from lumavest.db import store as db_store
            db_store.init_db(db_path)
            store = SqliteProtocolStore(db_path)
            session = store.create_session(session_id="session-sqlite")
            task = store.create_task(session.session_id, {"text": "研究"})
            published = []
            runtime_store = ProtocolRuntimeStore(
                store, publish=lambda event: published.append(event) or True,
            )

            event = runtime_store.append_runtime_event(
                task.task_id, "trace.span", {"spanId": "span-sqlite"},
            )

            self.assertEqual(published, [event])
            self.assertEqual(store.pending_event_outbox(), [])
            reopened = SqliteProtocolStore(db_path)
            self.assertEqual(reopened.replay_events(task.task_id), [event])

    def test_event_and_widget_projection_commit_together_in_memory(self):
        store = InMemoryProtocolStore()
        store.create_session(session_id="session-widget")
        task = store.create_task("session-widget", {"text": "研究"})
        store.assign_task_run(task.task_id, "run-widget-atomic")
        published = []
        runtime_store = ProtocolRuntimeStore(
            store, publish=lambda event: published.append(event) or True,
        )

        event = runtime_store.append_runtime_event_with_projection(
            task.task_id,
            "widget.emit",
            {
                "runId": "run-widget-atomic",
                "widget": {"id": "summary", "type": "MarkdownSummary", "data": {"text": "ready"}},
            },
        )
        patch_event = runtime_store.append_runtime_event_with_projection(
            task.task_id,
            "widget.patch",
            {
                "runId": "run-widget-atomic",
                "id": "summary",
                "dataPath": "text",
                "value": "patched",
            },
        )

        self.assertEqual(store.replay_events(task.task_id), [event, patch_event])
        self.assertEqual(runtime_store.list_widgets("run-widget-atomic")[0]["data"]["text"], "patched")
        self.assertEqual(published, [event, patch_event])

    def test_sqlite_event_and_widget_projection_survive_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "atomic-widget.sqlite"
            from lumavest.db import store as db_store
            db_store.init_db(db_path)
            store = SqliteProtocolStore(db_path)
            session = store.create_session(session_id="session-atomic-widget")
            task = store.create_task(session.session_id, {"text": "研究"})
            store.assign_task_run(task.task_id, "run-widget-atomic")
            runtime_store = ProtocolRuntimeStore(store)

            event = runtime_store.append_runtime_event_with_projection(
                task.task_id,
                "widget.emit",
                {
                    "runId": "run-widget-atomic",
                    "widget": {"id": "summary", "type": "MarkdownSummary", "data": {"text": "ready"}},
                },
            )
            patch_event = runtime_store.append_runtime_event_with_projection(
                task.task_id,
                "widget.patch",
                {
                    "runId": "run-widget-atomic",
                    "id": "summary",
                    "dataPath": "text",
                    "value": "patched",
                },
            )

            reopened = ProtocolRuntimeStore(SqliteProtocolStore(db_path))
            self.assertEqual(reopened.store.replay_events(task.task_id), [event, patch_event])
            self.assertEqual(reopened.list_widgets("run-widget-atomic")[0]["data"]["text"], "patched")
            pending = reopened.store.pending_event_outbox()
            self.assertEqual(len(pending), 2)
            pending_by_sequence = {
                int(item["event"]["sequence"]): item["messageId"]
                for item in pending
            }
            self.assertEqual(
                pending_by_sequence,
                {event.sequence: event.message_id, patch_event.sequence: patch_event.message_id},
            )

    def test_sqlite_runtime_claim_is_shared_across_store_instances(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "claims.sqlite"
            from lumavest.db import store as db_store
            db_store.init_db(db_path)
            first_store = ProtocolRuntimeStore(SqliteProtocolStore(db_path))
            first = first_store.claim_tool_execution(
                "run-shared", "idem-shared", "call-1", "quote",
            )
            second_store = ProtocolRuntimeStore(SqliteProtocolStore(db_path))
            second = second_store.claim_tool_execution(
                "run-shared", "idem-shared", "call-1", "quote",
            )

            self.assertEqual(first["status"], "claimed")
            self.assertEqual(second["status"], "unknown")
            self.assertEqual(
                first_store.complete_tool_execution(
                    "run-shared", "idem-shared", first["claimToken"], {"ok": True},
                ),
                1,
            )
            self.assertEqual(
                second_store.claim_tool_execution(
                    "run-shared", "idem-shared", "call-1", "quote",
                )["status"],
                "succeeded",
            )

    def test_widget_projection_is_persisted_and_patchable(self):
        store = InMemoryProtocolStore()
        runtime_store = ProtocolRuntimeStore(store)
        widget_id = runtime_store.save_widget(
            "run-widget",
            {"id": "summary", "type": "MarkdownSummary", "data": {"text": "old"}},
        )

        self.assertEqual(widget_id, "run-widget:summary")
        self.assertTrue(runtime_store.patch_widget("run-widget", "summary", "text", "new", "ready"))
        self.assertEqual(runtime_store.list_widgets("run-widget")[0]["data"]["text"], "new")

    def test_sqlite_widget_projection_survives_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "widgets.sqlite"
            from lumavest.db import store as db_store
            db_store.init_db(db_path)
            runtime_store = ProtocolRuntimeStore(SqliteProtocolStore(db_path))
            runtime_store.save_widget(
                "run-widget",
                {"id": "summary", "type": "MarkdownSummary", "data": {"text": "old"}},
            )
            self.assertTrue(runtime_store.patch_widget("run-widget", "summary", "text", "new"))
            reopened = ProtocolRuntimeStore(SqliteProtocolStore(db_path))
            self.assertEqual(reopened.list_widgets("run-widget")[0]["data"]["text"], "new")

    def test_runtime_input_queue_is_idempotent_and_claimable(self):
        store = InMemoryProtocolStore()
        runtime_store = ProtocolRuntimeStore(store)
        runtime_store.enqueue_run_input(
            "run-input", "input-1", "user_steering", {"message": "补充风险"},
        )
        runtime_store.enqueue_run_input(
            "run-input", "input-1", "user_steering", {"message": "重复输入"},
        )

        claimed = runtime_store.consume_run_inputs("run-input")
        self.assertEqual(len(claimed), 1)
        self.assertEqual(claimed[0]["payload"]["message"], "补充风险")
        self.assertEqual(runtime_store.consume_run_inputs("run-input"), [])
        self.assertEqual(
            runtime_store.finalize_run_inputs(
                "run-input", "wrong-claim", ["input-1"],
            ),
            0,
        )
        self.assertEqual(
            runtime_store.finalize_run_inputs(
                "run-input", claimed[0]["claimToken"], ["input-1"],
            ),
            1,
        )
        self.assertEqual(runtime_store.consume_run_inputs("run-input"), [])

    def test_sqlite_runtime_input_queue_survives_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "runtime-inputs.sqlite"
            from lumavest.db import store as db_store
            db_store.init_db(db_path)
            first = ProtocolRuntimeStore(SqliteProtocolStore(db_path))
            first.enqueue_run_input(
                "run-input", "input-1", "user_steering", {"message": "补充估值"},
            )

            second = ProtocolRuntimeStore(SqliteProtocolStore(db_path))
            claimed = second.consume_run_inputs("run-input")
            self.assertEqual(claimed[0]["payload"]["message"], "补充估值")
            self.assertEqual(
                second.finalize_run_inputs(
                    "run-input", claimed[0]["claimToken"], ["input-1"],
                ),
                1,
            )
            self.assertEqual(
                ProtocolRuntimeStore(SqliteProtocolStore(db_path)).consume_run_inputs("run-input"),
                [],
            )

    def test_checkpoint_uses_runtime_store_as_authoritative_path(self):
        store = InMemoryProtocolStore()
        runtime_store = ProtocolRuntimeStore(store)
        adapter = AgentStoreAdapter(
            "run-checkpoint",
            checkpoint_store=runtime_store,
            store_module=LegacyStore(),
        )
        state = RunState(values={"run_id": "run-checkpoint"}, current_node="research")

        adapter.checkpoint(state)

        payload, status = runtime_store.load_checkpoint("run-checkpoint")
        self.assertEqual(status, "running")
        self.assertEqual(payload["run_id"], "run-checkpoint")
        envelope, restored = adapter.load()
        self.assertEqual(envelope.current_node, "research")
        self.assertEqual(restored.current_node, "research")

    def test_runtime_claims_share_idempotent_state_machine(self):
        store = InMemoryProtocolStore()
        runtime_store = ProtocolRuntimeStore(store)

        first_tool = runtime_store.claim_tool_execution(
            "run-claims", "idem-1", "call-1", "portfolio.write", "write",
        )
        second_tool = runtime_store.claim_tool_execution(
            "run-claims", "idem-1", "call-1", "portfolio.write", "write",
        )
        self.assertEqual(first_tool["status"], "claimed")
        self.assertEqual(second_tool["status"], "unknown")
        self.assertEqual(
            runtime_store.complete_tool_execution(
                "run-claims", "idem-1", first_tool["claimToken"], {"ok": True, "data": 7},
            ),
            1,
        )
        self.assertEqual(
            runtime_store.claim_tool_execution("run-claims", "idem-1", "call-1", "portfolio.write")["result"]["data"],
            7,
        )

        node = runtime_store.claim_node_execution("run-claims", "research", 1)
        self.assertEqual(node["status"], "claimed")
        self.assertEqual(
            runtime_store.fail_node_execution("run-claims", "research", 1, node["claimToken"]),
            1,
        )
        self.assertEqual(runtime_store.claim_node_execution("run-claims", "research", 1)["status"], "claimed")

        approval = runtime_store.claim_approval("run-claims", "approval-1", "action-1", "portfolio.write")
        self.assertEqual(approval["status"], "claimed")
        self.assertEqual(
            runtime_store.complete_approval(
                "run-claims", "approval-1", approval["claimToken"], "approved", "用户确认",
            ),
            1,
        )
        self.assertEqual(runtime_store.claim_approval("run-claims", "approval-1", "action-1", "portfolio.write")["status"], "approved")

        transition = runtime_store.claim_transition("run-claims", "research:evidence")
        self.assertEqual(transition["status"], "claimed")
        self.assertEqual(
            runtime_store.complete_transition(
                "run-claims", "research:evidence", transition["claimToken"], {"to": "risk"},
            ),
            1,
        )
        self.assertEqual(runtime_store.claim_transition("run-claims", "research:evidence")["result"]["to"], "risk")
        self.assertEqual(runtime_store.record_side_effect("run-claims", "effect-1", "unknown", {"reason": "timeout"}), 1)


if __name__ == "__main__":
    unittest.main()
