import unittest

from lumavest.agent_runtime import Action, DynamicPlanner, HybridRuntime, PlannerGuard, RunState


class PlannerToolVisibilityTests(unittest.TestCase):
    def test_runtime_exposes_registered_tools_when_tools_are_not_explicitly_passed(self):
        seen = []
        planner = DynamicPlanner(
            lambda envelope: seen.append(envelope) or {"action": {"kind": "finish", "name": "finish"}},
            PlannerGuard(tools={"builtin:market.quote"}, workflows=set()),
        )
        runtime = HybridRuntime(planner, {}, lambda action, state: None,
                                available_tools=frozenset({"builtin:market.quote"}))
        runtime.run_once(RunState())
        self.assertEqual(seen[0]["actions"]["tools"], ["builtin:market.quote"])


if __name__ == "__main__":
    unittest.main()
