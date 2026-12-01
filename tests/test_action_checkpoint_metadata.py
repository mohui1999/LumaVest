import unittest

from lumavest.agent_runtime import Action, DynamicPlanner, HybridRuntime, PlannerGuard, RunState


class ActionCheckpointMetadataTests(unittest.TestCase):
    def test_planner_action_history_contains_graph_and_raw_decision(self):
        planner = DynamicPlanner(
            lambda _envelope: {"action": {"kind": "finish", "name": "finish"}, "reason": "done"},
            PlannerGuard(),
        )
        state = RunState()
        HybridRuntime(planner, {}, lambda _action, _state: None, graph_version="v2").run_once(state)
        action = state.values["action_history"][0]
        self.assertEqual(action["graphVersion"], "v2")
        self.assertEqual(action["decision"]["reason"], "done")


if __name__ == "__main__":
    unittest.main()
