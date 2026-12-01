import unittest
from lumavest.agent_runtime import (CheckpointEnvelope, RunState, transition_id,
                                    validate_dependency_versions, validate_graph_version)

class CheckpointEnvelopeTests(unittest.TestCase):
    def test_round_trip_preserves_execution_cursor(self):
        state = RunState(values={"query": "AAPL", "last_action": {"kind": "tool"}},
                         active_workflow="research", current_node="evidence_gate")
        envelope = CheckpointEnvelope.from_run_state(state, run_id="r1", graph_version="2", node_attempt=3)
        restored = envelope.to_run_state()
        self.assertEqual(envelope.to_dict()["graph_version"], "2")
        self.assertEqual(envelope.node_attempt, 3)
        self.assertEqual(restored.current_node, "evidence_gate")
        self.assertEqual(restored.values["last_action"]["kind"], "tool")
        self.assertEqual(restored.values["node_attempt"], 3)

    def test_matching_graph_version_is_accepted(self):
        validate_graph_version(CheckpointEnvelope(run_id="r", graph_version="2"), "2")

    def test_round_trip_preserves_approval_request(self):
        state = RunState(values={"approval_request": {
            "tool": "portfolio.write", "actionId": "sha256:a", "argsDigest": "sha256:b",
        }})
        restored = CheckpointEnvelope.from_run_state(state, run_id="r").to_run_state()
        self.assertEqual(restored.values["approval_request"]["tool"], "portfolio.write")

    def test_round_trip_preserves_execution_task(self):
        state = RunState(values={"execution_task": {
            "task_id": "task-1", "environment_id": "remote-worker", "status": "running",
        }})
        envelope = CheckpointEnvelope.from_run_state(state, run_id="run-1")
        restored = envelope.to_run_state()
        self.assertEqual(restored.values["execution_task"]["task_id"], "task-1")

    def test_round_trip_preserves_side_effect_identity_and_status(self):
        state = RunState(values={"side_effect": {
            "effectId": "effect-1", "decisionId": "pd-1",
            "actionId": "action-1", "status": "unknown",
        }})
        envelope = CheckpointEnvelope.from_run_state(state, run_id="run-1")
        self.assertEqual(envelope.side_effect["effectId"], "effect-1")
        restored = envelope.to_run_state()
        self.assertEqual(restored.values["side_effect"]["status"], "unknown")

    def test_dependency_version_mismatch_is_rejected(self):
        state = RunState(values={"runtime_metadata": {"tools": {"versions": {"mcp:feed.quote": "1"}}}})
        envelope = CheckpointEnvelope.from_run_state(state, run_id="r")
        with self.assertRaisesRegex(ValueError, "dependency version mismatch"):
            validate_dependency_versions(envelope, {"toolVersions": {"mcp:feed.quote": "2"}})

    def test_transition_id_is_stable_and_round_trips(self):
        transition = {"workflow": "research", "fromNode": "a", "toNode": "b",
                      "attempt": 1, "status": "completed"}
        state = RunState(values={"last_transition": transition})
        envelope = CheckpointEnvelope.from_run_state(state, run_id="r")
        expected = transition_id(transition)
        self.assertEqual(envelope.transition_id, expected)
        self.assertEqual(envelope.last_transition["transitionId"], expected)
        restored = envelope.to_run_state()
        self.assertEqual(restored.values["transition_id"], expected)
        self.assertEqual(restored.values["last_transition"]["transitionId"], expected)

if __name__ == "__main__": unittest.main()
