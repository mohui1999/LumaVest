import unittest

from lumavest.agent_runtime import RunState, SideEffectPolicyError, authorize_side_effect


class SideEffectTests(unittest.TestCase):
    def test_side_effect_requires_allowed_decision_and_has_stable_identity(self):
        state = RunState(values={
            "run_id": "run-1",
            "policy_decision": {
                "decisionId": "pd-1", "allowed": True,
                "action": {"actionId": "action-1"},
            },
        })
        first = authorize_side_effect(state, effect_kind="ingest.commit", args={"id": "p1"})
        second = authorize_side_effect(state, effect_kind="ingest.commit", args={"id": "p1"})
        self.assertEqual(first.effect_id, second.effect_id)
        self.assertEqual(first.to_dict()["decisionId"], "pd-1")

    def test_side_effect_without_allowed_decision_fails_closed(self):
        with self.assertRaises(SideEffectPolicyError):
            authorize_side_effect(RunState(), effect_kind="ingest.commit")

    def test_authorization_does_not_mutate_state_before_execution(self):
        state = RunState(values={
            "policy_decision": {"decisionId": "pd-1", "allowed": True,
                                 "action": {"actionId": "action-1"}},
        })
        authorize_side_effect(state, effect_kind="ingest.commit")
        self.assertNotIn("side_effect", state.values)
