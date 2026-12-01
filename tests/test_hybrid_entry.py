import unittest
from unittest.mock import patch

from lumavest.orchestrator.hybrid_entry import stream_hybrid_run


class HybridEntryTests(unittest.TestCase):
    def test_bridge_preserves_sse_tuple_shape(self):
        with patch("lumavest.orchestrator.hybrid_entry.agent_store.recall", return_value=[]):
            events = list(stream_hybrid_run(
                "查看 AAPL", run_id="run-test",
                planner_decide=lambda envelope: {"action": {"kind": "finish", "name": "finish"}},
            ))
        self.assertEqual(events[-1][0], "run.completed")
        self.assertEqual(events[-1][1]["runId"], "run-test")

    def test_trace_is_sent_to_internal_runtime_sink_not_live_items(self):
        persisted = []
        with patch("lumavest.orchestrator.hybrid_entry.agent_store.recall", return_value=[]):
            events = list(stream_hybrid_run(
                "查看 AAPL", run_id="run-trace",
                planner_decide=lambda envelope: {"action": {"kind": "finish", "name": "finish"}},
                runtime_event_sink=lambda event_type, payload: persisted.append((event_type, payload)),
            ))

        self.assertTrue(persisted)
        self.assertEqual(persisted[0][0], "trace.span")
        self.assertEqual(persisted[0][1]["runId"], "run-trace")
        self.assertTrue(any(payload["kind"] == "run" for _name, payload in persisted))
        self.assertFalse(any(name == "trace.span" for name, _payload in events))


if __name__ == "__main__":
    unittest.main()
