import unittest
from lumavest.agent_runtime import AgentEvent, RunState
from lumavest.agent_runtime.agent_store_adapter import AgentStoreAdapter

class FakeStore:
    def checkpoint(self, *args): self.saved = args
    def event(self, *args):
        self.events = args
        return 7
    def load_checkpoint(self, run_id): return self.saved[1], self.saved[2]

class AgentStoreAdapterTests(unittest.TestCase):
    def test_checkpoint_and_event_include_runtime_metadata(self):
        store = FakeStore(); adapter = AgentStoreAdapter("r1", graph_version="3", store_module=store)
        state = RunState(values={"query": "AAPL"}, active_workflow="research", current_node="evidence_gate")
        state.values["node_attempt"] = 2
        adapter.checkpoint(state)
        event = AgentEvent("node.completed")
        adapter.event(state, event)
        self.assertEqual(store.saved[1]["graph_version"], "3")
        self.assertEqual(store.saved[1]["current_node"], "evidence_gate")
        self.assertEqual(store.events[2]["graphVersion"], "3")
        self.assertEqual(store.events[2]["phase"], "execution")
        self.assertEqual(store.events[2]["itemType"], "event")
        self.assertEqual(store.events[2]["sequence"], 7)
        self.assertEqual(adapter.store.events[2]["event"], "node.completed")
        self.assertEqual(adapter.store.events[2]["phase"], "execution")
        self.assertEqual(adapter.store.events[2]["itemType"], "event")
        self.assertEqual(adapter.store.events[2]["sequence"], 7)
        self.assertEqual(adapter.store.events[2]["graphId"], "lumavest")
        self.assertEqual(event.payload["sequence"], 7)
        self.assertEqual(event.payload["phase"], "execution")
        self.assertEqual(event.payload["itemType"], "event")
        self.assertEqual(event.payload["protocolVersion"], 1)
        self.assertEqual(event.payload["item"]["runId"], "r1")
        self.assertEqual(event.payload["item"]["sequence"], 7)
        envelope, restored = adapter.load()
        self.assertEqual(envelope.node_attempt, 2)
        self.assertEqual(restored.current_node, "evidence_gate")

    def test_completed_status_has_one_durable_name(self):
        store = FakeStore(); adapter = AgentStoreAdapter("r1", store_module=store)
        state = RunState(values={}, status="completed")
        adapter.checkpoint(state)
        self.assertEqual(store.saved[1]["status"], "done")
        self.assertEqual(store.saved[2], "done")
        envelope, restored = adapter.load()
        self.assertEqual(envelope.status, "completed")
        self.assertEqual(restored.status, "completed")

if __name__ == "__main__": unittest.main()
