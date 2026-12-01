import unittest

from lumavest.agent_runtime import DynamicPlanner, PlannerError, PlannerGuard, RunState


class DynamicPlannerTests(unittest.TestCase):
    def test_planner_can_choose_tool_from_exposed_actions(self):
        planner = DynamicPlanner(
            lambda envelope: {"action": {"kind": "tool", "name": "market.quote", "args": {"symbols": ["AAPL"]}}},
            PlannerGuard(tools={"market.quote"}),
        )
        decision = planner.decide(RunState(), tools={"market.quote"})
        self.assertEqual(decision.action.name, "market.quote")
        self.assertEqual(decision.action.args["symbols"], ["AAPL"])

    def test_planner_cannot_finish_inside_workflow(self):
        planner = DynamicPlanner(
            lambda envelope: {"action": {"kind": "finish", "name": "finish"}},
            PlannerGuard(),
        )
        state = RunState(active_workflow="ingest", current_node="preview")
        with self.assertRaises(PlannerError):
            planner.decide(state)

    def test_planner_rejects_malformed_json(self):
        planner = DynamicPlanner(lambda envelope: "not-json", PlannerGuard())
        with self.assertRaises(PlannerError):
            planner.decide(RunState())


if __name__ == "__main__":
    unittest.main()
