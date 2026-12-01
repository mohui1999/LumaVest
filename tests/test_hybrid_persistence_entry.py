import unittest
import os
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path

from lumavest.agent_runtime import RunState, AgentStoreAdapter, SqliteAsyncExecutionEnvironment
from lumavest.app_server import InMemoryProtocolStore, ProtocolRuntimeStore, SqliteProtocolStore
from lumavest.db import store as db_store
from lumavest.orchestrator.hybrid_entry import cancel_persisted_execution, stream_hybrid_run


def _blocking_async_task(_state):
    time.sleep(2)
    return RunState()


class HybridPersistenceEntryTests(unittest.TestCase):
    def test_cancel_persisted_execution_updates_runtime_checkpoint(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "cancel-execution.db"
            db_store.init_db(db_path)
            runtime_store = ProtocolRuntimeStore(SqliteProtocolStore(db_path))
            with patch.dict(os.environ, {"LUMAVEST_DB_PATH": str(db_path)}):
                execution = SqliteAsyncExecutionEnvironment(db_path)
                task = execution.submit(
                    _blocking_async_task,
                    RunState(values={"run_id": "run-cancel-execution"}),
                    timeout_sec=10,
                )
                state = RunState(values={
                    "run_id": "run-cancel-execution",
                    "execution_task": task.to_dict(),
                }, status="awaiting_execution")
                adapter = AgentStoreAdapter(
                    "run-cancel-execution", checkpoint_store=runtime_store,
                )
                adapter.checkpoint(state)

                self.assertTrue(cancel_persisted_execution("run-cancel-execution", runtime_store))
                self.assertEqual(
                    SqliteAsyncExecutionEnvironment(db_path).poll(task.task_id).status,
                    "cancelled",
                )
                _envelope, restored = adapter.load()
                self.assertEqual(restored.status, "cancelled")
                self.assertEqual(restored.values["execution_task"]["status"], "cancelled")

    def test_persisted_hybrid_run_emits_run_end(self):
        with patch("lumavest.orchestrator.hybrid_entry.AgentStoreAdapter") as adapter_cls, \
             patch("lumavest.orchestrator.hybrid_entry.store.finish_run") as finish, \
             patch("lumavest.orchestrator.hybrid_entry.agent_store.recall", return_value=[]), \
             patch("lumavest.orchestrator.hybrid_entry.SqliteAsyncExecutionEnvironment"):
            adapter = adapter_cls.return_value
            events = list(stream_hybrid_run(
                "完成", run_id="run-1", persist=True,
                planner_decide=lambda _envelope: {"action": {"kind": "finish", "name": "finish"}},
            ))
        # ``run.end`` closes execution; ``run.finalized`` is the durable
        # publication barrier and is therefore the final canonical event.
        self.assertEqual([name for name, _payload in events[-2:]], ["run.end", "run.finalized"])
        finish.assert_called_once()
        self.assertGreaterEqual(adapter.event.call_count, 3)

    def test_app_server_sink_disables_legacy_event_and_trace_writes(self):
        persisted = []
        runtime_store = ProtocolRuntimeStore(InMemoryProtocolStore())
        with patch("lumavest.orchestrator.hybrid_entry.AgentStoreAdapter") as adapter_cls, \
             patch("lumavest.orchestrator.hybrid_entry.store.finish_run") as finish, \
             patch("lumavest.orchestrator.hybrid_entry.agent_store.recall", return_value=[]), \
             patch("lumavest.orchestrator.hybrid_entry.SqliteAsyncExecutionEnvironment"):
            adapter = adapter_cls.return_value
            events = list(stream_hybrid_run(
                "完成", run_id="run-app-server", persist=True,
                planner_decide=lambda _envelope: {"action": {"kind": "finish", "name": "finish"}},
                runtime_event_sink=lambda event_type, payload: persisted.append((event_type, payload)),
                runtime_store=runtime_store,
            ))

        self.assertEqual([name for name, _payload in events[-2:]], ["run.end", "run.finalized"])
        finish.assert_not_called()
        adapter.event.assert_not_called()
        adapter.trace.assert_not_called()
        self.assertTrue(any(name == "trace.span" for name, _payload in persisted))

    def test_native_runtime_does_not_write_legacy_transcript_or_claims(self):
        runtime_store = ProtocolRuntimeStore(InMemoryProtocolStore())
        with patch("lumavest.orchestrator.hybrid_entry.AgentStoreAdapter") as adapter_cls, \
             patch("lumavest.orchestrator.hybrid_entry.store.add_message") as add_message, \
             patch("lumavest.orchestrator.hybrid_entry.store.finish_run") as finish, \
             patch("lumavest.orchestrator.hybrid_entry.SqliteAsyncExecutionEnvironment"), \
             patch("lumavest.orchestrator.hybrid_entry.assemble_session_context", return_value={
                 "messages": [], "digest": None, "token_est": 0, "truncated": False,
             }), \
             patch("lumavest.orchestrator.hybrid_entry.ensure_session_user_message") as ensure_user, \
             patch("lumavest.orchestrator.hybrid_entry.agent_store.recall", return_value=[]):
            adapter = adapter_cls.return_value
            list(stream_hybrid_run(
                "完成", run_id="run-native-source", session_id="session-native-source",
                persist=True,
                planner_decide=lambda _envelope: {"action": {"kind": "finish", "name": "finish"}},
                runtime_event_sink=lambda *_args: None,
                runtime_store=runtime_store,
            ))

        ensure_user.assert_called_once()
        add_message.assert_not_called()
        finish.assert_not_called()
        adapter.event.assert_not_called()

    def test_resume_planner_reads_runtime_store_checkpoint(self):
        state = RunState(values={"query": "继续研究"})
        runtime_store = SimpleNamespace(
            load_checkpoint=lambda _run_id: ({
                "state": {"plan_decision": {
                    "action": {"kind": "finish", "name": "finish"},
                }},
            }, "running"),
        )
        with patch("lumavest.orchestrator.hybrid_entry.AgentStoreAdapter") as adapter_cls, \
             patch("lumavest.orchestrator.hybrid_entry.agent_store.load_checkpoint",
                   side_effect=AssertionError("legacy checkpoint read")), \
             patch("lumavest.orchestrator.hybrid_entry.agent_store.recall", return_value=[]), \
             patch("lumavest.orchestrator.hybrid_entry.build_lumavest_runtime") as build_runtime, \
             patch("lumavest.orchestrator.hybrid_entry.SqliteAsyncExecutionEnvironment"):
            adapter_cls.return_value.load.return_value = (None, state)
            runtime = SimpleNamespace(run_until_pause_stream=lambda _state: iter(()))
            build_runtime.return_value = runtime

            events = list(stream_hybrid_run(
                "继续研究", resume_run_id="run-runtime-checkpoint",
                runtime_store=runtime_store,
            ))

        self.assertEqual(events, [])
        build_runtime.assert_called_once()
        decide = build_runtime.call_args.kwargs["planner_decide"]
        self.assertEqual(
            decide({"state": {}}),
            {"action": {"kind": "finish", "name": "finish"}},
        )


if __name__ == "__main__":
    unittest.main()
