import unittest

from lumavest.agent_runtime import DynamicPlanner, PlannerGuard, PlannerPolicy, RunState


class PlannerPolicyTests(unittest.TestCase):
    def test_repeated_action_degrades_to_user_question(self):
        planner = DynamicPlanner(
            lambda _envelope: {"action": {"kind": "tool", "name": "quote", "args": {"symbol": "AAPL"}}},
            PlannerGuard(tools={"quote"}), PlannerPolicy(max_repeated_actions=1),
        )
        state = RunState(values={"action_history": [{"actionId": "sha256:unused"}]})
        first = planner.decide(state, tools={"quote"})
        self.assertEqual(first.action.kind, "tool")
        from lumavest.agent_runtime.trace import digest
        state.values["action_history"] = [{"actionId": digest({"kind": "tool", "name": "quote", "args": {"symbol": "AAPL"}})}]
        second = planner.decide(state, tools={"quote"})
        self.assertEqual(second.action.kind, "ask_user")

    def test_tool_error_budget_degrades_to_user_question(self):
        planner = DynamicPlanner(
            lambda _envelope: {"action": {"kind": "tool", "name": "quote"}},
            PlannerGuard(tools={"quote"}), PlannerPolicy(max_tool_errors=1),
        )
        state = RunState(values={"tool_error_count": 1})
        decision = planner.decide(state, tools={"quote"})
        self.assertEqual(decision.action.kind, "ask_user")


if __name__ == "__main__":
    unittest.main()
