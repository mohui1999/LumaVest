import unittest

from lumavest.agent_api import _validate_pending_policy_binding
from lumavest.tools import args_digest


class PolicyApprovalBindingTests(unittest.TestCase):
    def test_approval_requires_matching_decision_and_args(self):
        action = {"kind": "tool", "name": "portfolio.write", "args": {"value": 1}}
        action_id = args_digest(action)
        args_hash = args_digest(action["args"])
        pending = {
            "actionId": action_id, "argsDigest": args_hash,
            "policyDecision": {
                "decisionId": "pd-1", "allowed": True,
                "policyVersion": "policy-v1",
                "action": {"actionId": action_id, "argsDigest": args_hash},
            },
        }
        decision = _validate_pending_policy_binding({}, pending, action, action_id)
        self.assertEqual(decision["decisionId"], "pd-1")

        with self.assertRaisesRegex(ValueError, "参数不一致"):
            _validate_pending_policy_binding(
                {}, pending, {**action, "args": {"value": 2}}, action_id,
            )

    def test_denied_or_unidentified_decision_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "没有允许"):
            _validate_pending_policy_binding(
                {}, {"policyDecision": {"decisionId": "pd-1", "allowed": False}},
                {"args": {}}, "action-1",
            )


if __name__ == "__main__":
    unittest.main()
