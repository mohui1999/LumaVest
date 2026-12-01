import threading
import unittest

from lumavest.agent_runtime import CheckpointEnvelope, RunState


class CheckpointDurableBoundaryTests(unittest.TestCase):
    def test_process_local_handles_are_not_persisted(self):
        state = RunState(values={"query": "AAPL", "gateway": threading.Lock(), "tool_context": object(),
                                 "claim_node_execution": lambda *_args: None,
                                 "complete_node_execution": lambda *_args: None,
                                 "fail_node_execution": lambda *_args: None,
                                 "claim_approval": lambda *_args: None,
                                 "complete_approval": lambda *_args: None})
        envelope = CheckpointEnvelope.from_run_state(state, run_id="run-1")
        self.assertEqual(envelope.state, {"query": "AAPL"})


if __name__ == "__main__":
    unittest.main()
