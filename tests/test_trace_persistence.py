import unittest
from lumavest.agent_runtime import TraceRecorder
from lumavest.agent_runtime.agent_store_adapter import AgentStoreAdapter

class FakeTraceStore:
    def event(self, *args): self.last = args

class TracePersistenceTests(unittest.TestCase):
    def test_trace_span_is_saved_as_sanitized_event(self):
        store = FakeTraceStore(); adapter = AgentStoreAdapter("run-1", store_module=store)
        recorder = TraceRecorder(); span = recorder.start("tool", "market.quote", input_value={"token": "secret"})
        adapter.trace(recorder.finish(span, output_value={"price": 1}))
        self.assertEqual(store.last[1], "trace.span")
        self.assertEqual(store.last[2]["kind"], "tool")
        self.assertEqual(store.last[2]["schemaVersion"], "lumavest.trace/1")
        self.assertEqual(store.last[2]["contractVersion"], "lumavest.contract/1")
        self.assertNotIn("secret", str(store.last[2]))

if __name__ == "__main__": unittest.main()
