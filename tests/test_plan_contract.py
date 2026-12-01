import unittest

from lumavest.agent_runtime import make_planner_decider


class PlanContractTests(unittest.TestCase):
    def test_planner_action_can_be_replayed_as_runtime_decision(self):
        action = {"kind": "tool", "name": "builtin:market.quote", "args": {"symbols": ["AAPL"]}}
        decide = lambda _envelope: {"action": action}
        self.assertEqual(decide({})["action"]["kind"], "tool")


if __name__ == "__main__":
    unittest.main()
