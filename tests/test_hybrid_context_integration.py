import unittest
from unittest.mock import patch
from lumavest.orchestrator import runtime

class HybridContextIntegrationTests(unittest.TestCase):
    def test_hybrid_branch_uses_normalized_context(self):
        with patch("lumavest.orchestrator.hybrid_entry.stream_hybrid_run", return_value=iter([("run.completed", {})])) as bridge:
            result = list(runtime.stream_run("AAPL", image_refs=["a.png"], selected_agents=["risk"]))
        self.assertEqual(result, [("run.completed", {})])
        self.assertEqual(bridge.call_args.kwargs["images"], ["a.png"])
        self.assertEqual(bridge.call_args.kwargs["selected_agents"], ["risk"])

if __name__ == "__main__": unittest.main()
