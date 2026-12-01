import unittest

from lumavest.agent_runtime import (
    Action, ActionEnvelope, CANONICAL_GRAPH_CONTENT_HASH, CheckpointEnvelope,
    ContractError, RunState, action_identity, validate_checkpoint_contract,
)
from lumavest.orchestrator.graph import graph_contract


class RuntimeContractTests(unittest.TestCase):
    def test_action_identity_is_stable_and_action_envelope_is_versioned(self):
        action = Action("tool", "market.quote", {"symbol": "AAPL"}, "quote")
        action_id = action_identity(action.kind, action.name, action.args)
        envelope = ActionEnvelope.from_action(
            action, graph_version="1",
            graph_content_hash=CANONICAL_GRAPH_CONTENT_HASH,
        )
        self.assertEqual(envelope.action_id, action_id)
        self.assertEqual(envelope.idempotency_key, action_id)
        self.assertEqual(envelope.to_dict()["schemaVersion"], "lumavest.action/1")
        self.assertEqual(envelope.to_dict()["graphContentHash"], CANONICAL_GRAPH_CONTENT_HASH)

    def test_action_identity_rejects_unknown_kind(self):
        with self.assertRaises(ContractError):
            action_identity("unknown", "x", {})

    def test_canonical_graph_has_stable_content_hash(self):
        contract = graph_contract()
        self.assertEqual(contract["contentHash"], CANONICAL_GRAPH_CONTENT_HASH)
        self.assertEqual(len(CANONICAL_GRAPH_CONTENT_HASH), 71)
        self.assertEqual(contract["schemaVersion"], "lumavest.graph/1")

    def test_checkpoint_contract_rejects_graph_content_change(self):
        envelope = CheckpointEnvelope(
            run_id="run-1",
            graph_version="1",
            graph_content_hash=CANONICAL_GRAPH_CONTENT_HASH,
        )
        validate_checkpoint_contract(
            envelope,
            expected_graph_content_hash=CANONICAL_GRAPH_CONTENT_HASH,
        )
        with self.assertRaisesRegex(ValueError, "content hash mismatch"):
            validate_checkpoint_contract(
                envelope,
                expected_graph_content_hash="sha256:" + "0" * 64,
            )

    def test_checkpoint_round_trip_preserves_graph_content_hash(self):
        state = RunState(values={})
        envelope = CheckpointEnvelope.from_run_state(
            state, run_id="run-1", graph_content_hash=CANONICAL_GRAPH_CONTENT_HASH,
        )
        restored = envelope.to_run_state()
        self.assertEqual(
            restored.values["graph_content_hash"],
            CANONICAL_GRAPH_CONTENT_HASH,
        )


if __name__ == "__main__":
    unittest.main()

